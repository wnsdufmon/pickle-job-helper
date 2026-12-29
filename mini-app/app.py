"""채용 AI 비서 - 피클 미니앱 백엔드.

원칙
- AI가 필요한 일은 사용자가 버튼을 눌러 만든 요청(requests)이 있을 때만 한다.
- 피클이 넣는 결과는 저장하기 전에 코드로 점검한다. 이력서에 없는 문장이나 숫자는 받지 않는다.
- 밖으로 나가는 통신은 없다. 모든 데이터는 DATA_DIR 안에만 있다.
"""
import copy
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, jsonify, request, send_file

app = Flask(__name__, static_folder=None)
app.json.ensure_ascii = False  # 한글이 부호로 바뀌면 글이 세 배로 길어져 잘리기 쉽다
app.json.sort_keys = False  # 피클이 규칙과 안내부터 읽게 넣은 순서대로 보낸다
app.config["MAX_CONTENT_LENGTH"] = 32 * 1024 * 1024

HERE = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
JOBS = ["IT 서비스 기획", "PM", "PO"]
DECISIONS = ["지원", "보류", "제외"]
RESULTS = ["기다리는 중", "서류 합격", "서류 탈락", "최종 합격", "면접 탈락"]
NEEDS_POSTING = {"verify", "compare", "edit", "company", "review", "apply", "submit"}
BASICS = ["하는 일", "기업 형태", "직원 수", "매출", "투자", "설립", "위치"]
PF_READERS = ["인사 담당자", "실무 리더", "면접관", "분야 전문가", "임원"]  # 포트폴리오를 읽는 사람
PF_CHAIN = ["문제", "근거", "선택", "역할", "결과", "배움"]  # 프로젝트마다 이어져야 하는 이야기
PF_ROLES = ["서비스 기획", "PO", "PM", "플랫폼 기획", "AI 기획", "운영 기획", "사업 기획", "프로젝트 관리"]
TOPICS = ["하는 일", "규모", "최근 소식", "일하는 방식", "보상과 복지", "기획 조직"]
CHECKS = {
    "check_resume": {"변화와 결정": 25, "사실과 역할": 20, "누구나 이해": 20, "매력": 20, "형식과 말투": 15},
    "check_portfolio": {"목적과 내 역할": 20, "사실과 역할": 20, "이해하기 쉬움": 20, "말투": 15, "앞뒤가 맞음": 15, "화면이 간결함": 10}}
DOMAINS = ["금융", "결제", "커머스", "물류", "여행", "헬스케어", "교육", "콘텐츠", "게임", "광고", "모빌리티", "부동산", "채용", "업무용 소프트웨어", "AI", "공공"]
BIZ = ["B2B", "B2C"]
IMPORT_SITES = ["리멤버", "잡코리아", "사람인", "원티드", "구글 드라이브"]
LEVELS = {"낮음": 10, "보통": 20, "높음": 60}  # 추천 비중. 고른 값을 더해 100점으로 나눈다
RANK = {"need": "높음", "domain": "보통", "years": "낮음", "prefs": "낮음"}  # 처음 비중은 60, 20, 10, 10
RANK_NAMES = {"need": "공고 조건", "domain": "분야", "years": "연차", "prefs": "내가 고른 조건"}
BIG7 = "네카라쿠배당토"
CAREER_PAGES = {  # 회사가 직접 올리는 채용 페이지. 2026년 12월에 브라우저로 열리는 것을 확인했다
    "네이버": ("https://recruit.navercorp.com/rcrt/list.do", "직군 필터에서 Service & Business를 고른다. 공고를 눌러야 상세가 열린다."),
    "카카오": ("https://careers.kakao.com/jobs", "처음에는 테크 탭이 열린다. 서비스비즈 탭으로 바꾼다."),
    "라인": ("https://careers.linecorp.com/ko/jobs/?ca=Planning&ci=Gwacheon,Bundang,Seoul&co=East%20Asia", "기획 직군과 한국 지역이 걸린 주소다."),
    "쿠팡": ("https://www.coupang.jobs/kr/jobs/", "공고가 많다. 검색어 Product와 기획으로 좁히고 근무지가 한국인 것만 본다."),
    "배달의민족": ("https://career.woowahan.com/recruitment/", "화면이 다 그려질 때까지 기다린 뒤 읽는다. 회사 이름은 우아한형제들이다."),
    "당근": ("https://careers.daangn.com/jobs/", "제목에 Product Manager가 있는 공고를 본다. 당근페이도 함께 있다."),
    "토스": ("https://toss.im/career/jobs?job_category=product", "프로덕트 직군 주소다. 토스뱅크, 토스증권 같은 계열사도 함께 있다."),
}
MIN_FIT = 40  # 이보다 낮으면 개수가 모자라도 보여주지 않는다
TYPES = {"import_docs", "read_resume", "recompare", "find", "link", "check_site", *CHECKS} | NEEDS_POSTING
KNOW = {"read_resume": ["resume", "words"], "import_docs": ["resume", "words"], "compare": ["posting"], "review": ["posting"], "recompare": ["posting"], "edit": ["resume", "words"],  # 일마다 필요한 노하우만 준다
        "check_resume": ["resume", "words"], "check_portfolio": ["portfolio", "words"]}
VERDICTS = {"met", "partial", "short", "unwritten"}
GAPS = {"wording", "result", "experience"}
SENT = "피클에게 전달"  # 피클이 요청을 읽는 순간 끝난다. 나머지는 피클이 알려 줄 때만 끝난 것으로 보인다.
STEPS = {"import_docs": ["로그인 확인", "최신 이력서 찾기", "경력별로 나누기"], "recompare": ["고친 이력서 읽기", "공고와 다시 맞춰 보기"], "read_resume": ["이력서 읽기", "경력별로 나누기"], "verify": ["원문 열기", "모집 중인지 확인"],
         "compare": ["중요한 조건 고르기", "내 경력과 맞춰 보기"], "edit": ["고칠 문장 고르기", "문장 다듬기"], "link": ["채팅으로 보내기"], "apply": ["지원 화면 열기", "이력서 고르기", "칸 채우기"], "submit": ["채운 내용 다시 보기", "제출하기"], "check_site": ["채용 페이지 찾기", "공고가 열리는지 보기"],
         "check_resume": ["소개와 경력 읽기", "고칠 곳 고르기"], "check_portfolio": ["처음부터 끝까지 읽기", "숫자와 역할 맞춰 보기", "다섯 사람 눈으로 보기", "고칠 곳 고르기"],
         "review": ["원문 열기", "내 경력과 비교", "회사 알아보기"],
         "company": ["회사 정보 찾기", "최근 소식 찾기", "일해 본 사람들의 말 찾기"]}
LINK_ONLY = re.compile(r"https?://\S+")
DEFAULT_CONDITIONS = {
    "set": False, "picked": False, "area": "서울", "types": ["전체"], "hire": "정규직", "count": 5,
    "sources": ["리멤버", "원티드", "잡코리아"], "skip_applied": True, "skip_english": False,
    "pay": "상관없음", "remote": "상관없음",
    "domain_mode": "any", "domains": [], "biz": [], "add": [], "exclude": [], "rank": RANK,  # 분야: same 이어가기, new 바꾸기, any 상관없음
}


VERSION = "1.8"


def config():
    """설치하기 전에 피클이 확인한 결과. SETUP.md를 보고 config.json만 고친다."""
    c = {"import_sites": [], "feedback_url": "", "can_apply": False}
    try:
        c.update(json.loads((HERE / "config.json").read_text("utf-8")))
    except (OSError, ValueError):
        pass
    c["import_sites"] = [x for x in c["import_sites"] if x in IMPORT_SITES] if isinstance(c["import_sites"], list) else []
    c["can_apply"] = c["can_apply"] is True
    return c


JOB_NAMES = {"import_docs": "이력서 가져오기", "recompare": "다시 분석", "read_resume": "이력서 읽기", "find": "공고 찾기", "review": "공고 알아보기", "company": "회사만 알아보기", "verify": "모집 확인",
             "edit": "서류 첨삭", "apply": "지원서 채우기", "submit": "지원서 제출", "check_resume": "이력서 점검", "check_portfolio": "포트폴리오 분석", "check_site": "채용 페이지 확인"}
SCREEN_EVENTS = {"copy_ok", "copy_blocked", "paste_ok", "paste_blocked", "day_good", "day_bad", "finish", "mock_open", "mock_yes", "mock_no"}


class Bad(Exception):
    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


@app.errorhandler(Bad)
def bad(e):
    return jsonify(ok=False, error=e.message, **e.extra), e.status


@app.errorhandler(TypeError)
def wrong_shape(_):
    return jsonify(ok=False, error="보낸 값의 모양이 안내와 달라요."), 400


@app.errorhandler(413)
def too_big(_):
    return jsonify(ok=False, error="파일이 너무 커요. 30MB보다 작은 파일을 올려 주세요."), 413


# ---------- 저장소 ----------
def data_dir():
    d = Path(os.environ.get("DATA_DIR") or HERE / ".data")
    (d / "files").mkdir(parents=True, exist_ok=True)
    return d


def db():
    con = sqlite3.connect(data_dir() / "job-helper.db", timeout=10)
    con.row_factory = sqlite3.Row
    con.executescript("""
    create table if not exists users(user text primary key, profile text, conditions text);
    create table if not exists postings(id text primary key, user text not null, body text not null, created text not null);
    create table if not exists requests(id text primary key, user text not null, type text not null, posting_id text,
        status text not null, created text not null, info text not null default '{}',
        payload text not null default '', step integer not null default 0, note text not null default '', started integer not null default 0);
    create table if not exists usage(user text not null, name text not null, n integer not null, primary key(user, name));
    create table if not exists checks(user text not null, kind text not null, body text not null, primary key(user, kind));
    create table if not exists companies(user text not null, name text not null, body text not null, primary key(user, name));
    create table if not exists resumes(id text primary key, user text not null, body text not null, source text not null, created text not null);
    create table if not exists feedback(id text primary key, user text not null, kind text not null, body text not null, screen text not null, created text not null);
    create table if not exists files(id text primary key, user text not null, kind text not null, name text not null, path text not null);
    """)
    return con


def now():
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M")


def me():
    raw = request.headers.get("X-User")
    return "u:" + hashlib.sha256(raw.encode()).hexdigest()[:24] if raw else "local"


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise Bad("JSON 형식으로 보내 주세요.")
    return data


def text(v, limit=300):
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()[:limit]


def lines(v, limit=60):
    if isinstance(v, str):
        v = v.split("\n")
    if not isinstance(v, list):
        return []
    return [t for t in (text(x, 500) for x in v[:limit]) if t]


def mask(s):
    """이메일과 전화번호는 저장하지 않는다."""
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "", s)
    return re.sub(r"(?:\+82[-\s]?)?0?1[016789][-\s.]?\d{3,4}[-\s.]?\d{4}", "", s).strip(" ,")


def norm(s):
    return re.sub(r"[^0-9a-z가-힣]", "", str(s).lower())


def company_key(s):
    return norm(re.sub(r"주식회사|\(주\)|㈜", "", str(s)))


def count(con, user, name, n=1):
    """횟수만 센다. 이력서, 회사, 공고 내용은 남기지 않고 밖으로 보내지도 않는다."""
    con.execute("insert into usage values(?,?,?) on conflict(user,name) do update set n=n+excluded.n", (user, name, n))


def where(cond):
    """찾을 곳. 네카라쿠배당토만 고르면 그 회사들의 채용 페이지만 본다."""
    pages = [{"name": k, "url": u, "how": how} for k, (u, how) in CAREER_PAGES.items() if BIG7 in cond["types"]]
    pages += [{"name": c["name"], "url": c.get("url", ""), "how": ""} for c in cond["add"] if c.get("status") != "no" and c["name"] not in {p["name"] for p in pages}]
    pages = [p for p in pages if not excluded(p["name"], cond)]
    return ([] if cond["types"] == [BIG7] and pages else cond["sources"]), pages


def excluded(company, cond):
    key = company_key(company)
    return any(key.startswith(company_key(x)) for x in cond["exclude"] if company_key(x))


def steps_of(kind, cond, profile=None, payload=""):
    if kind == "import_docs" and wants(payload)["portfolio"]:
        return [SENT, *STEPS[kind], "포트폴리오 가져오기"]
    if kind == "find":
        sites, pages = where(cond)
        return [SENT, *[f"{s}에서 찾기" for s in sites], *([f"회사 채용 페이지 {len(pages)}곳 보기"] if pages else []), "점수로 고르기"]
    return [SENT, *STEPS[kind]]


def wants(payload):
    """가져오기에서 사용자가 고른 것: 어디에서, 포트폴리오도 함께인지."""
    try:
        d = json.loads(payload)
    except ValueError:
        d = {}
    return {"site": d.get("site") if d.get("site") in IMPORT_SITES else None, "portfolio": bool(d.get("portfolio")), "auto": bool(d.get("auto"))} if isinstance(d, dict) else {"site": None, "portfolio": False, "auto": False}


def load_user(con, user):
    row = con.execute("select * from users where user=?", (user,)).fetchone()
    profile = json.loads(row["profile"]) if row and row["profile"] else None
    cond = copy.deepcopy(DEFAULT_CONDITIONS)  # 목록을 여러 사용자가 함께 쓰지 않게 복사한다
    if row and row["conditions"]:
        cond.update(json.loads(row["conditions"]))
    for k in ("domains", "biz"):
        if profile:
            profile.setdefault(k, [])
    return profile, cond


def save_user(con, user, profile=None, conditions=None):
    con.execute("insert or ignore into users(user) values(?)", (user,))
    if profile is not None:
        con.execute("update users set profile=? where user=?", (json.dumps(profile, ensure_ascii=False), user))
    if conditions is not None:
        con.execute("update users set conditions=? where user=?", (json.dumps(conditions, ensure_ascii=False), user))


def get_posting(con, user, pid):
    row = con.execute("select * from postings where id=? and user=?", (str(pid or ""), user)).fetchone()
    if not row:
        raise Bad("공고를 찾을 수 없어요.", 404)
    return {**json.loads(row["body"]), "id": row["id"], "created": row["created"]}


def put_posting(con, user, p):
    pid = p.get("id") or uuid.uuid4().hex[:12]
    created = p.get("created") or now()
    saved = {k: v for k, v in p.items() if k not in ("id", "created", "history", "about", "fit")}
    con.execute("insert into postings(id,user,body,created) values(?,?,?,?) on conflict(id) do update set body=excluded.body",
                (pid, user, json.dumps(saved, ensure_ascii=False), created))
    return pid


def all_postings(con, user):
    rows = con.execute("select * from postings where user=? order by created desc, rowid desc", (user,)).fetchall()
    out = [{**json.loads(r["body"]), "id": r["id"], "created": r["created"]} for r in rows]
    about = {r["name"]: json.loads(r["body"]) for r in con.execute("select * from companies where user=?", (user,))}
    profile, cond = load_user(con, user)
    for p in out:  # 점수는 저장하지 않고 볼 때마다 계산한다. 조건을 바꾸면 순서도 바로 바뀐다
        p["fit"] = fit(p, profile, cond)
    for p in out:  # 회사 정보는 회사마다 한 번만 찾고 같은 회사 공고에서 함께 쓴다
        p["about"] = about.get(company_key(p["company"]))
    for p in out:  # 같은 회사에 남긴 기록을 AI 없이 바로 보여준다
        p["history"] = [
            {"title": o["title"], "decision": o.get("decision"), "reason": reason_text(o),
             "applied_at": o.get("applied_at"), "result": o.get("result"), "result_note": o.get("result_note")}
            for o in out
            if o["id"] != p["id"] and company_key(o["company"]) == company_key(p["company"]) and o.get("decision")]
    return out


def reason_text(p):
    return ", ".join([*p.get("reasons", []), *([p["memo"]] if p.get("memo") else [])])


def drop_files(con, user, kind=None):
    q, a = "select * from files where user=?", [user]
    if kind:
        q, a = q + " and kind=?", a + [kind]
    for f in con.execute(q, a).fetchall():
        Path(f["path"]).unlink(missing_ok=True)
        con.execute("delete from files where id=?", (f["id"],))


# ---------- 화면이 쓰는 주소 ----------
@app.get("/")
def index():
    return send_file(HERE / "index.html")


@app.get("/api/state")
def state():
    user = me()
    with db() as con:
        profile, cond = load_user(con, user)
        rows = con.execute("select * from files where user=?", (user,)).fetchall()
        files, ids = {f["kind"]: f["name"] for f in rows}, {f["kind"]: f["id"] for f in rows}
        waiting = [dict(r) for r in con.execute(
            "select id,type,posting_id,step,note,started,payload from requests where user=? and status='waiting'", (user,))]
        for w in waiting:
            w["auto"] = w["type"] == "find" and wants(w["payload"])["auto"]
            w["steps"] = steps_of(w["type"], cond, profile, w.pop("payload"))
            w["seconds"] = max(0, int(time.time()) - w.pop("started"))
        recent = [{**dict(r), "info": json.loads(r["info"])} for r in con.execute(
            "select id,type,posting_id,status,info from requests where user=? and status in ('done','failed') order by rowid desc limit 5", (user,))]
        checks = {r["kind"]: json.loads(r["body"]) for r in con.execute("select * from checks where user=?", (user,))}
        last = con.execute("select created,info from requests where user=? and type='find' and status='done' order by rowid desc limit 1", (user,)).fetchone()
        daily = {"date": now()[:10], "found_on": last["created"][:10] if last else None, "added": json.loads(last["info"]).get("added", 0) if last else 0,
                 "looked": json.loads(last["info"]).get("looked", 0) if last else 0, "missed": json.loads(last["info"]).get("missed", []) if last else []}
        everything = all_postings(con, user)
        found = con.execute("select info from requests where user=? and type='find' and status='done' and created>=?", (user, days_ago(6))).fetchall()
        daily["week_looked"] = sum(json.loads(r["info"]).get("looked", 0) for r in found)
        daily["next"] = sum(1 for o in everything if profile and o.get("reserve") and o["created"] >= days_ago(14) and worth_showing(o, profile, cond))
        con.execute("insert or ignore into usage values(?,?,1)", (user, "day:" + daily["date"]))
        return jsonify(ok=True, daily=daily, checks=checks, portfolio_new=bool(ids.get("portfolio")) and checks.get("check_portfolio", {}).get("file") != ids["portfolio"], recent=recent, profile=profile, conditions=cond, config=config(), stale=[p["id"] for p in stale(everything, profile)],
                       old_resumes=[{"id": x["id"], "source": x["source"], "created": x["created"]} for x in con.execute("select * from resumes where user=? order by rowid desc", (user,))],
                       domains=DOMAINS, pages=list(CAREER_PAGES),
                       postings=[p for p in everything if not p.get("reserve") and (p.get("decision") or p.get("own") or not excluded(p["company"], cond))],
                       files=files, waiting=waiting)


def clean_careers(raw, old=()):
    known = {c["id"]: c for c in old}
    out = []
    for c in (raw if isinstance(raw, list) else [])[:40]:
        if not isinstance(c, dict):
            continue
        ls = [m for m in (mask(x) for x in lines(c.get("lines"))) if m]
        title = mask(text(c.get("title"), 120))
        if not title and not ls:
            continue
        cid = c.get("id") if c.get("id") in known else uuid.uuid4().hex[:8]
        out.append({"id": cid, "title": title, "place": mask(text(c.get("place"), 80)), "period": text(c.get("period"), 40),
                    "lines": ls, "result": mask(text(c.get("result"), 300)), "team": bool(c.get("team"))})
        was = known.get(cid)  # 고친 시각을 남겨, 고치기 전에 한 비교로 같은 말을 되풀이하지 않는다
        out[-1]["edited"] = "" if not was else now() if any(was.get(k) != out[-1][k] for k in ("title", "lines", "result")) else was.get("edited", "")
    return out


def stale(postings, profile):
    """이력서를 고치기 전에 비교한 공고. 아직 지원하지 않은 것만 다시 본다."""
    changed = (profile or {}).get("changed", 0)
    alive = lambda p: not (re.match(r"\d{4}-\d{2}-\d{2}", p.get("deadline") or "") and p["deadline"][:10] < now()[:10]) and p.get("check") != "closed"
    out = [p for p in postings if not p.get("reserve") and p.get("comparison") and p["comparison"].get("ts", 0) < changed
           and not p.get("applied_at") and p.get("decision") != "제외" and alive(p)]
    return sorted(out, key=lambda p: (p.get("decision") != "지원", -(p["fit"]["raw"] if p.get("fit") else 0)))[:5]


def touch(old, new):
    """경력이 달라졌으면 그 시각을 남긴다. 이 시각보다 먼저 한 비교는 다시 볼 대상이 된다."""
    keep = lambda p: [p.get("years"), p.get("intro"), [[c.get(k) for k in ("title", "lines", "result")] for c in p.get("careers", [])]]
    was = {c["id"]: c for c in (old or {}).get("careers", [])}
    same = lambda a, b: all(a.get(k) == b.get(k) for k in ("title", "lines", "result"))
    for c in new.get("careers", []):
        o = was.get(c["id"])
        c["ts"] = o.get("ts", 0) if o and same(o, c) else time.time()
    new["changed"] = old.get("changed", 0) if old and keep(old) == keep(new) else time.time()
    return new


def keep_old_resume(con, user, profile):
    """바꾸기 전 이력서를 다섯 개까지 남겨, 잘못 바꿨을 때 되돌린다."""
    if not profile or not profile.get("careers"):
        return
    con.execute("insert into resumes values(?,?,?,?,?)", (uuid.uuid4().hex[:10], user, json.dumps(profile, ensure_ascii=False), (profile.get("source") or {}).get("name", "직접 입력"), now()))
    con.execute("delete from resumes where user=? and id not in (select id from resumes where user=? order by rowid desc limit 5)", (user, user))


def pick_names(v, allowed):
    out = []
    for x in v if isinstance(v, list) else []:
        x = x.get("name") if isinstance(x, dict) else x
        if x in allowed and x not in out:
            out.append(x)
    return out


def follow_profile(cond, profile):
    """이력서에서 읽은 분야와 고객을 찾기 조건으로 미리 골라 둔다."""
    if cond["domain_mode"] == "new":  # 옮기고 싶은 분야를 먼저 골랐으면 그대로 둔다
        return
    cond.update(domains=profile["domains"], domain_mode="same" if profile["domains"] else "any", biz=[])


def clean_profile(d, old=None):
    old = old or {}
    jobs = JOBS if any(j in JOBS for j in d.get("jobs") or []) else []  # 이름만 다른 같은 일이라 셋을 함께 찾는다
    level = d.get("level")
    if level not in ("신입", "경력"):
        raise Bad("신입 또는 경력을 골라 주세요.")
    years = None
    if level == "경력":
        try:
            years = max(0, min(50, int(d.get("years"))))
        except (TypeError, ValueError):
            raise Bad("경력 연차를 숫자로 보내 주세요.")
    careers = clean_careers(d["careers"], old.get("careers", [])) if "careers" in d else old.get("careers", [])
    intro = [m for m in (mask(x) for x in lines(d["intro"], 12)) if m] if "intro" in d else old.get("intro", [])
    domains = pick_names(d["domains"], DOMAINS)[:4] if "domains" in d else old.get("domains", [])
    biz = pick_names(d["biz"], BIZ) if "biz" in d else old.get("biz", [])
    return {"jobs": jobs, "level": level, "years": years, "domains": domains, "biz": biz, "intro": intro, "careers": careers}


@app.post("/api/profile")
def set_profile():
    d, user = body(), me()
    with db() as con:
        old, cond = load_user(con, user)
        p = clean_profile(d, old)
        if not old and p["domains"]:
            follow_profile(cond, p)
            save_user(con, user, conditions=cond)
        p["jobs"] = JOBS
        p["confirmed"] = True
        p["look"] = (old or {}).get("look")
        p["source"] = (old or {}).get("source") or {"name": "직접 입력", "at": now()[:10], "updated": ""}
        touch(old, p)
        if not old or not old.get("confirmed"):
            count(con, user, "profile")
        save_user(con, user, profile=p)
    return jsonify(ok=True)


@app.post("/api/conditions")
def set_conditions():
    d, user = body(), me()
    with db() as con:
        _, cond = load_user(con, user)
        for k in DEFAULT_CONDITIONS:
            if k in d and k not in ("add", "exclude", "rank") and type(d[k]) is type(DEFAULT_CONDITIONS[k]):
                cond[k] = d[k]
        if isinstance(d.get("rank"), dict):
            cond["rank"] = {k: d["rank"][k] if d["rank"].get(k) in LEVELS else cond["rank"].get(k, v) for k, v in RANK.items()}
        cond["count"] = max(1, min(10, cond["count"]))
        cond["domains"], cond["biz"] = pick_names(cond["domains"], DOMAINS), pick_names(cond["biz"], BIZ)
        if cond["domain_mode"] not in ("same", "new", "any"):
            cond["domain_mode"] = "any"
        cond["sources"] = [s for s in cond["sources"] if s in DEFAULT_CONDITIONS["sources"]] or DEFAULT_CONDITIONS["sources"]
        save_user(con, user, conditions=cond)
    return jsonify(ok=True, conditions=cond)


@app.post("/api/companies")
def set_companies():
    """추가할 회사와 뺄 회사. 한 회사는 둘 중 한쪽에만 있다."""
    d, user = body(), me()
    side = d.get("side")
    if side not in ("add", "exclude"):
        raise Bad("추가인지 제외인지 골라 주세요.")
    names = [text(x, 30) for x in re.split(r"[,\n]", str(d.get("names") or ""))]
    names = [x for x in dict.fromkeys(names) if company_key(x)][:30]
    with db() as con:
        _, cond = load_user(con, user)
        for x in names:
            key = company_key(x)
            cond["add"] = [c for c in cond["add"] if company_key(c["name"]) != key]
            cond["exclude"] = [c for c in cond["exclude"] if company_key(c) != key]
            if d.get("remove"):
                continue
            if side == "exclude":
                cond["exclude"].append(x)
            else:
                known = CAREER_PAGES.get(x)
                cond["add"].append({"name": x, "status": "ok" if known else "new", "url": known[0] if known else "", "note": ""})
        save_user(con, user, conditions=cond)
    return jsonify(ok=True, conditions=cond)


def save_sites(cond, sites):
    """피클이 직접 열어 본 채용 페이지 결과를 적는다."""
    done = 0
    for x in sites if isinstance(sites, list) else []:
        x = x if isinstance(x, dict) else {}
        c = next((c for c in cond["add"] if company_key(c["name"]) == company_key(x.get("name"))), None)
        url = text(x.get("url"), 600)
        if not c or x.get("status") not in ("ok", "no") or (x["status"] == "ok" and not re.match(r"https?://", url)):
            continue
        c.update(status=x["status"], url=url, note=text(x.get("note"), 60), at=now()[:10])
        done += 1
    return done


@app.post("/api/upload")
def upload():
    user, kind, f = me(), request.form.get("kind"), request.files.get("file")
    if kind not in ("resume", "portfolio") or not f:
        raise Bad("올릴 파일을 골라 주세요.")
    data = f.read()
    if not data.startswith(b"%PDF"):
        raise Bad("PDF 파일만 올릴 수 있어요.")
    fid = uuid.uuid4().hex
    path = data_dir() / "files" / (fid + ".pdf")
    path.write_bytes(data)
    with db() as con:
        drop_files(con, user, kind)
        con.execute("insert into files values(?,?,?,?,?)", (fid, user, kind, text(f.filename, 120) or "파일.pdf", str(path)))
    return jsonify(ok=True)


@app.post("/api/upload/text")
def upload_text():
    """PDF가 없을 때 이력서 글을 붙여넣는다. 연락처는 저장하기 전에 지운다."""
    raw, user = str(body().get("text") or "")[:30000], me()
    if len(raw.strip()) < 20:
        raise Bad("이력서 글이 너무 짧아요.")
    fid = uuid.uuid4().hex
    path = data_dir() / "files" / (fid + ".txt")
    path.write_text("\n".join(mask(x) for x in raw.splitlines()), "utf-8")
    with db() as con:
        drop_files(con, user, "resume")
        con.execute("insert into files values(?,?,?,?,?)", (fid, user, "resume", "붙여넣은 이력서", str(path)))
    return jsonify(ok=True)


@app.post("/api/upload/delete")
def upload_delete():
    kind = body().get("kind")
    if kind not in ("resume", "portfolio"):
        raise Bad("지울 파일을 골라 주세요.")
    with db() as con:
        drop_files(con, me(), kind)
    return jsonify(ok=True)


@app.post("/api/request")
def make_request():
    d, user = body(), me()
    kind, pid = d.get("type"), d.get("posting_id")
    if kind not in TYPES:
        raise Bad("알 수 없는 요청이에요.")
    with db() as con:
        profile, _ = load_user(con, user)
        if kind in NEEDS_POSTING:
            get_posting(con, user, pid)
        else:
            pid = None
        if kind not in ("read_resume", "import_docs") and not profile:
            raise Bad("내 정보를 먼저 저장해 주세요.")
        if kind == "check_portfolio" and not con.execute("select 1 from files where user=? and kind='portfolio'", (user,)).fetchone():
            raise Bad("포트폴리오를 먼저 올려 주세요.")
        if kind in ("compare", "edit", "check_resume") and not profile["careers"]:
            raise Bad("비교할 경력이 없어요. 내 정보에 경력을 추가해 주세요.")
        if kind == "import_docs" and not wants(str(d.get("text") or ""))["site"] and not con.execute("select 1 from requests where user=? and type=? and status='waiting'", (user, kind)).fetchone():
            raise Bad("어디에서 가져올지 골라 주세요.")
        if kind in ("apply", "submit"):
            p = get_posting(con, user, pid)
            if not config()["can_apply"] or not p.get("url"):
                raise Bad("이 공고는 직접 지원해 주세요.")
            if p.get("applied_at"):
                raise Bad("이미 지원한 공고예요.", 409)
            if (p.get("apply") or {}).get("status") == "unsure":
                raise Bad("채용 사이트에서 지원 내역을 먼저 확인해 주세요.", 409)
            if kind == "submit" and not ready_to_submit(p):
                raise Bad("내용을 모두 확인한 뒤에 제출할 수 있어요.", 409)
        if kind == "recompare" and not stale(all_postings(con, user), profile):
            raise Bad("다시 볼 공고가 없어요.")
        if kind == "check_site":
            _, cond = load_user(con, user)
            again = company_key(d.get("name"))
            for c in cond["add"]:
                if again and company_key(c["name"]) == again:
                    c["status"] = "new"
            if not any(c["status"] == "new" for c in cond["add"]):
                raise Bad("확인할 회사가 없어요.")
            save_user(con, user, conditions=cond)
        old = con.execute("select payload from requests where user=? and type=? and status='waiting'", (user, kind)).fetchone()
        payload = str(d.get("text") or (old["payload"] if old else ""))[:12000]  # 다시 보낼 때는 앞의 글을 쓴다
        if kind == "link" and not payload.strip():
            raise Bad("채팅으로 보낼 글이 없어요.")
        con.execute("delete from requests where user=? and type=? and status='waiting'", (user, kind))
        rid = uuid.uuid4().hex[:10]
        con.execute("insert into requests(id,user,type,posting_id,status,created,payload,started) values(?,?,?,?,?,?,?,?)",
                    (rid, user, kind, pid, "waiting", now(), payload, int(time.time())))
    return jsonify(ok=True, id=rid)


def ready_to_submit(p):
    """사용자가 채운 내용을 보고, 필요한 답과 동의를 모두 마쳤는지."""
    a = p.get("apply") or {}
    return a.get("status") == "filled" and all(q["answer"] or not q["required"] for q in a["ask"]) and all(g["ok"] or not g["required"] for g in a["agree"])


@app.post("/api/request/cancel")
def cancel_request():
    with db() as con:
        row = con.execute("select type from requests where user=? and id=? and status='waiting'", (me(), str(body().get("id")))).fetchone()
        if row:
            count(con, me(), "cancel_" + row["type"])
        con.execute("update requests set status='canceled' where user=? and id=? and status='waiting'", (me(), str(body().get("id"))))
    return jsonify(ok=True)


def put_info(p, v):
    """점수에 쓰는 공고 정보. 모르는 값은 비워 두고, 비어 있으면 절반만 맞은 것으로 센다."""
    if not isinstance(v, dict):
        return
    year = lambda k: v[k] if type(v.get(k)) is int and 0 <= v[k] <= 40 else None
    p["info"] = {"domain": v.get("domain") if v.get("domain") in DOMAINS else "기타" if text(v.get("domain")) else None,
                 "biz": pick_names(v.get("biz"), BIZ), "company_type": text(v.get("company_type"), 20),
                 "years_min": year("years_min"), "years_max": year("years_max")}


def clean_posting(d):
    p = {"company": text(d.get("company"), 80), "title": text(d.get("title"), 120)}
    if not p["company"] or not p["title"]:
        raise Bad("회사 이름과 공고 이름이 필요해요.")
    url = text(d.get("url"), 600)
    p.update(url=url if re.match(r"https?://", url) else "", source=text(d.get("source"), 20) or "직접 추가",
             years=text(d.get("years"), 40), location=text(d.get("location"), 60), hire=text(d.get("hire"), 20),
             pay=text(d.get("pay"), 60), deadline=text(d.get("deadline"), 40),
             tasks=lines(d.get("tasks")), requirements=lines(d.get("requirements")), preferred=lines(d.get("preferred")),
             raw=str(d.get("raw") or "")[:20000].strip())
    put_info(p, d.get("info"))
    return p


def find_same(existing, p):
    for o in existing:
        same_name = not (p.get("link_only") or o.get("link_only")) and company_key(o["company"]) == company_key(p["company"]) and norm(o["title"]) == norm(p["title"])
        if same_name or (p["url"] and o.get("url") == p["url"]):
            return o
    return None


@app.post("/api/postings")
def add_posting():
    d, user = body(), me()
    link = str(d.get("raw") or "").strip()
    link_only = bool(LINK_ONLY.fullmatch(link))
    if link_only:  # 링크만 있으면 회사와 이름은 피클이 원문을 열어 채운다
        d = {"company": re.sub(r"^www\.", "", link.split("/")[2]), "title": "링크로 넣은 공고", "url": link}
    p = clean_posting(d)
    if link_only:
        p["link_only"] = True
    elif not p["raw"]:
        raise Bad("공고 내용을 붙여넣어 주세요.")
    p.update(check="copy" if link_only else "user", checked_at=now(), own=True)
    with db() as con:
        same = find_same(all_postings(con, user), p)
        if same and same.get("reserve"):  # 점수가 낮아 아직 안 보여준 공고. 직접 넣었으니 보여준다
            same.pop("reserve")
            same["own"] = True
            put_posting(con, user, same)
            return jsonify(ok=True, id=same["id"])
        if same:
            raise Bad("이미 목록에 있는 공고예요.", 409)
        pid = put_posting(con, user, p)
        count(con, user, "add_own")
    return jsonify(ok=True, id=pid)


@app.post("/api/postings/update")
def update_posting():
    d, user = body(), me()
    with db() as con:
        p, act = get_posting(con, user, d.get("id")), d.get("action")
        if act == "decide":
            if d.get("decision") not in DECISIONS:
                raise Bad("지원, 보류, 제외 중에 골라 주세요.")
            count(con, user, "decide_" + d["decision"])
            p.update(decision=d["decision"], reasons=lines(d.get("reasons"), 6), memo=text(d.get("memo"), 300), decided_at=now())
        elif act == "undecide":
            for k in ("decision", "reasons", "memo", "decided_at", "applied_at", "result", "result_note", "apply"):
                p.pop(k, None)
        elif act == "applied":
            count(con, user, "applied")
            p.update(decision="지원", applied_at=now()[:10], result="기다리는 중")
        elif act == "result":
            if not p.get("applied_at") or d.get("result") not in RESULTS:
                raise Bad("지원한 공고의 결과를 골라 주세요.")
            p.update(result=d["result"], result_note=text(d.get("note"), 300), result_at=now()[:10])
        elif act == "choose":
            item = next((e for e in p.get("edits", {}).get("items", []) if e["id"] == d.get("edit_id")), None)
            if not item or d.get("choice") not in ("use", "keep", None):
                raise Bad("수정안을 찾을 수 없어요.", 404)
            if d.get("choice") and item["choice"] != d["choice"]:
                count(con, user, "edit_" + d["choice"])
            item["choice"] = d.get("choice")
        elif act == "answer":
            p.setdefault("answers", {})[text(d.get("requirement"), 500)] = mask(text(d.get("answer"), 600))
        elif act in ("apply_answer", "apply_agree"):
            a, i = p.get("apply") or {}, d.get("i")
            if a.get("status") != "filled" or act == "apply_answer" and (type(i) is not int or not 0 <= i < len(a["ask"])):
                raise Bad("지원서 내용을 찾을 수 없어요.", 404)
            if act == "apply_answer":
                a["ask"][i]["answer"] = mask(text(d.get("answer"), 1000))
            for g in a["agree"] if act == "apply_agree" else []:  # 필수만 한 번에 동의한다. 선택 동의는 하지 않는다
                g["ok"] = g["required"] and d.get("ok") is True
        elif act == "apply_back":  # 제출이 안 된 것을 사용자가 사이트에서 직접 확인했다. 처음부터 다시 채운다
            p.pop("apply", None)
        elif act == "lesson":
            p["lesson"] = mask(text(d.get("text"), 500))
        elif act == "opened":
            p.update(check="user", checked_at=now())
        elif act == "delete":
            con.execute("delete from postings where id=? and user=?", (p["id"], user))
            con.execute("delete from requests where posting_id=? and user=?", (p["id"], user))
            return jsonify(ok=True)
        else:
            raise Bad("알 수 없는 동작이에요.")
        put_posting(con, user, p)
    return jsonify(ok=True)


def swap_line(profile, before, after):
    for c in profile["careers"]:
        if before in c["lines"]:
            c["lines"] = [after if x == before else x for x in c["lines"]]
            c["edited"] = now()
            return True
    return False


@app.post("/api/moved")
def set_moved():
    """제안한 문장을 실제 이력서에 옮겼는지. 앱은 실제 이력서를 고칠 수 없어, 사용자가 옮겼다고 할 때만 저장된 이력서를 바꾼다."""
    d, user = body(), me()
    to = d.get("to")
    if to not in ("mine", "copy", None):
        raise Bad("어디에 옮겼는지 골라 주세요.")
    with db() as con:
        profile, _ = load_user(con, user)
        if d.get("id"):
            home = get_posting(con, user, d["id"])
            items = home.get("edits", {}).get("items", [])
        else:
            kind = "check_portfolio" if d.get("check") == "check_portfolio" else "check_resume"
            row = con.execute("select body from checks where user=? and kind=?", (user, kind)).fetchone()
            home = json.loads(row["body"]) if row else {}
            items = home.get("items", [])
        e = next((x for x in items if x["id"] == d.get("edit_id")), None)
        file_only = e and (e.get("doc") == "portfolio" or d.get("check") == "check_portfolio")  # 포트폴리오는 고쳤다는 표시만 한다
        if not e or not profile or not file_only and (not e.get("before") or not e.get("after")):
            raise Bad("문장을 찾을 수 없어요.", 404)
        if not file_only:
            old = copy.deepcopy(profile)
            if e.get("moved") in ("mine", "seen") and to != "mine":
                swap_line(profile, e["after"], e["before"])
            elif to == "mine" and e.get("moved") not in ("mine", "seen"):
                swap_line(profile, e["before"], e["after"])
            save_user(con, user, profile=touch(old, profile))
        e["moved"] = to
        if to:
            count(con, user, "moved")
        if d.get("id"):
            put_posting(con, user, home)
        else:
            con.execute("update checks set body=? where user=? and kind=?", (json.dumps(home, ensure_ascii=False), user, kind))
    return jsonify(ok=True)


@app.post("/api/resume/restore")
def restore_resume():
    user = me()
    with db() as con:
        row = con.execute("select * from resumes where user=? and id=?", (user, str(body().get("id")))).fetchone()
        if not row:
            raise Bad("지난 이력서를 찾을 수 없어요.", 404)
        profile, _ = load_user(con, user)
        keep_old_resume(con, user, profile)
        con.execute("delete from resumes where id=?", (row["id"],))
        save_user(con, user, profile=touch(profile, json.loads(row["body"])))
    return jsonify(ok=True)


@app.post("/api/feedback")
def add_feedback():
    """의견은 먼저 앱 안에 남긴다. 만든 사람에게는 사용자가 직접 보낼 때만 나간다."""
    d, user = body(), me()
    kind, words = text(d.get("kind"), 20), mask(text(d.get("text"), 500))
    if not kind:
        raise Bad("어떤 의견인지 골라 주세요.")
    with db() as con:
        con.execute("insert into feedback values(?,?,?,?,?,?)", (uuid.uuid4().hex[:10], user, kind, words, text(d.get("screen"), 20), now()))
        n = {r["name"]: r["n"] for r in con.execute("select * from usage where user=?", (user,))}
    return jsonify(ok=True, text="\n".join(x for x in [f"의견: {kind}", words, f"화면: {text(d.get('screen'), 20)}", "", usage_text(n)] if x is not None), url=config()["feedback_url"])


def usage_text(n):
    """보내기 전에 사용자가 그대로 읽는 글. 여기에 없는 것은 나가지 않는다."""
    reached = [("서류 첨삭", n.get("done_edit")), ("결정", sum(v for k, v in n.items() if k.startswith("decide_"))),
               ("공고 알아보기", n.get("done_review")), ("공고 받기", n.get("done_find", 0) + n.get("add_own", 0)), ("내 정보 저장", n.get("profile"))]
    far = "지원" if n.get("applied") else next((k for k, v in reached if v), "시작만 함")
    out = [f"채용 AI 비서 사용 요약 (버전 {VERSION})", f"가장 멀리 간 곳: {far}", f"연 날: {sum(k.startswith('day:') for k in n)}일"]
    if n.get("finish"):
        sec = n["sec_finish"] // n["finish"]
        out.append(f"그날 공고를 다 정한 날: {n['finish']}번, 평균 " + (f"{sec // 60}분 {sec % 60}초" if sec >= 60 else f"{sec}초"))
    if n.get("day_good") or n.get("day_bad"):
        out.append(f"공고가 볼 만했나: 네 {n.get('day_good', 0)}, 아니요 {n.get('day_bad', 0)}")
    for k, name in JOB_NAMES.items():
        done, fail, stop = (n.get(f"{x}_{k}", 0) for x in ("done", "fail", "cancel"))
        if done or fail or stop:
            sec = n.get(f"sec_{k}", 0) // done if done else 0
            out.append(f"{name}: {done}번" + ((f", 평균 {sec // 60}분 {sec % 60}초" if sec >= 60 else f", 평균 {sec}초") if done else "") + (f", 실패 {fail}번" if fail else "") + (f", 취소 {stop}번" if stop else ""))
    if n.get("add_own"):
        out.append(f"직접 넣은 공고: {n['add_own']}개")
    if any(n.get("decide_" + d) for d in DECISIONS):
        out.append("결정: " + ", ".join(f"{d} {n.get('decide_' + d, 0)}" for d in DECISIONS))
    if n.get("edit_use") or n.get("edit_keep"):
        out.append(f"첨삭: 쓸 문장 {n.get('edit_use', 0)}, 지금대로 {n.get('edit_keep', 0)}, 실제로 옮김 {n.get('moved', 0)}")
    if n.get("applied"):
        out.append(f"지원: {n['applied']}번")
    if n.get("mock_open"):
        out.append(f"모의면접: 눌러 봄 {n['mock_open']}, 쓰고 싶음 {n.get('mock_yes', 0)}, 없어도 됨 {n.get('mock_no', 0)}")
    for k, name in (("copy", "복사"), ("paste", "붙여넣기 버튼")):
        if n.get(k + "_ok") or n.get(k + "_blocked"):
            out.append(f"{name}: 됨 {n.get(k + '_ok', 0)}, 막힘 {n.get(k + '_blocked', 0)}")
    return "\n".join(out)


@app.get("/api/usage")
def get_usage():
    with db() as con:
        n = {r["name"]: r["n"] for r in con.execute("select * from usage where user=?", (me(),))}
    return jsonify(ok=True, text=usage_text(n), url=config()["feedback_url"])


@app.post("/api/usage")
def add_usage():
    name = body().get("name")
    if name not in SCREEN_EVENTS:
        raise Bad("셀 수 없는 항목이에요.")
    with db() as con:
        count(con, me(), name)
        if name == "finish":
            sec = body().get("seconds")
            count(con, me(), "sec_finish", min(3600, max(0, sec)) if type(sec) is int else 0)
    return jsonify(ok=True)


@app.post("/api/reset")
def reset():
    if body().get("sure") is not True:
        raise Bad("한 번 더 확인해 주세요.")
    user = me()
    with db() as con:
        drop_files(con, user)
        for t in ("resumes", "feedback", "users", "postings", "requests", "companies", "checks", "usage"):
            con.execute(f"delete from {t} where user=?", (user,))
    return jsonify(ok=True)


# ---------- 피클이 쓰는 주소 ----------
def waiting_for_agent(con, rid=None):
    """머리말로 사용자를 알 수 없으면, 기다리는 사용자가 한 명일 때만 요청을 넘긴다."""
    q, a = "select rowid,* from requests where status='waiting'", []
    if request.headers.get("X-User"):
        q, a = q + " and user=?", a + [me()]
    rows = con.execute(q + " order by created, rowid", a).fetchall()
    if rid:
        rows = [r for r in rows if r["id"] == rid]
        if not rows:
            raise Bad("이미 끝났거나 취소된 요청이에요. 다시 하지 마세요.", 409)
    elif len({r["user"] for r in rows}) > 1:
        raise Bad("여러 사람의 요청이 있어 누구의 것인지 알 수 없어요. 처리하지 말고 사용자에게 알려 주세요.", 409)
    return rows


def slim(p, *extra):
    keys = ("id", "link_only", "company", "title", "url", "source", "years", "location", "hire", "deadline", "tasks", "requirements", "preferred", "raw")
    return {k: p.get(k) for k in keys + extra if p.get(k)}


def my_reasons(postings):
    """사용자가 보류하거나 제외한 이유, 서류에서 떨어진 이유를 많은 순으로 센다. 다음 판단의 참고 자료가 된다."""
    n = Counter(x for p in postings if p.get("decision") in ("보류", "제외") for x in p.get("reasons", []))
    n.update(p["result_note"] for p in postings if p.get("result") == "서류 탈락" and p.get("result_note"))
    return [{"reason": k, "count": v} for k, v in n.most_common(5)]


def repeated_gaps(postings):
    """여러 공고와 비교하며 문장이나 결과가 부족하다고 나온 조건. 이력서 점검에 쓴다."""
    out = [{"requirement": i["requirement"], "gap": i["gap"], "key": i["key"]}
           for p in postings for i in p.get("comparison", {}).get("items", []) if i["gap"] in ("wording", "result")]
    return sorted(out, key=lambda x: not x["key"])[:12]


def guide(kind):
    names = {"review": ["review", "verify", "compare", "company"], "import_docs": ["import_docs", "read_resume"], "recompare": ["recompare", "compare"]}.get(kind, [kind])
    names += [f"know_{k}" for k in KNOW.get(kind, [])]
    return "\n\n".join((HERE / "guides" / f"{n}.md").read_text("utf-8") for n in names)


@app.get("/api/agent/next")
def agent_next():
    with db() as con:
        rows = waiting_for_agent(con)
        if not rows:
            return jsonify(ok=True, request=None, message="기다리는 요청이 없어요. 아무것도 하지 마세요.")
        r = rows[0]
        user, kind = r["user"], r["type"]
        profile, cond = load_user(con, user)
        files = {f["kind"]: f["path"] for f in con.execute("select * from files where user=?", (user,))}
        con.execute("update requests set step=max(step,1) where id=?", (r["id"],))
        out = {"request_id": r["id"], "type": kind, "rules": (HERE / "guides" / "common.md").read_text("utf-8"), "guide": guide(kind),
               "steps": steps_of(kind, cond, profile, r["payload"]),
               **({"domain_names": DOMAINS} if kind in ("read_resume", "import_docs", "compare", "recompare", "review") else {})}
        if kind == "read_resume":
            out["file"] = files.get("resume")
        elif kind == "import_docs":
            out.update(wants(r["payload"]))
        elif kind == "recompare":
            out["profile"] = profile
            out["postings"] = [{**slim(p, "answers"), "last": p["comparison"]["items"], "last_summary": p["comparison"]["summary"],
                                "changed_careers": sorted(fresh_careers(p, profile))} for p in stale(all_postings(con, user), profile)]
        elif kind == "find":
            out["profile"] = {k: profile[k] for k in ("jobs", "level", "years")}
            if profile["careers"]:  # 찾으면서 바로 비교해, 아침에 전송 한 번으로 끝나게 한다
                out["profile"]["careers"] = profile["careers"]
                out["guide"] += "\n\n" + guide("compare")
            sites, pages = where(cond)
            out["conditions"] = {k: v for k, v in cond.items() if k not in ("set", "picked", "add", "sources")}
            out["profile"].update(domains=profile["domains"], biz=profile["biz"])
            out["sites"], out["career_pages"] = sites, pages
            out["domain_names"], out["open_limit"] = DOMAINS, cond["count"] * 2
            out["my_reasons"] = my_reasons(all_postings(con, user))
            out["already_have"] = [{"company": p["company"], "title": p["title"], "url": p.get("url", "")} for p in all_postings(con, user)]
        elif kind == "link":
            out["text"] = r["payload"]
        elif kind == "check_site":
            out["companies"] = [c["name"] for c in cond["add"] if c["status"] == "new"]
        elif kind in CHECKS:
            out["profile"], out["score_names"] = profile, CHECKS[kind]
            if kind == "check_portfolio":
                out["file"], out["can_see"] = files.get("portfolio"), str(files.get("portfolio")).endswith(".pdf")
                out.update(readers=PF_READERS, chain=PF_CHAIN, roles=PF_ROLES)
                last = saved_check(con, user, kind)
                out["last_items"] = [{k: x.get(k) for k in ("id", "where", "problem", "after")} for x in last.get("items", [])]
            else:
                out["gaps"] = repeated_gaps(all_postings(con, user))
        else:
            p = get_posting(con, user, r["posting_id"])
            if kind == "company":
                out["company"] = {k: p.get(k) for k in ("company", "title", "url")}
                return handed(out, rows)
            out["posting"] = slim(p)
            if kind in ("apply", "submit"):
                out["resume_site"] = (profile.get("source") or {}).get("name")
                out["portfolio_file"] = files.get("portfolio")
                out["apply"] = p.get("apply")
            if kind in ("compare", "edit", "review"):
                out["profile"] = profile
                out["answers"] = p.get("answers", {})
            if kind in ("compare", "review"):
                mine = all_postings(con, user)
                out["my_reasons"] = my_reasons(mine)
                out["history"] = next(x["history"] for x in mine if x["id"] == p["id"])
            if kind == "review":
                known = con.execute("select body from companies where user=? and name=?", (user, company_key(p["company"]))).fetchone()
                fresh = (datetime.now(KST) - timedelta(days=30)).strftime("%Y-%m-%d")
                out["company_known"] = bool(known) and json.loads(known["body"])["at"] >= fresh
            if kind == "edit":
                out["comparison"] = p.get("comparison")
                out["history"] = next(x["history"] for x in all_postings(con, user) if x["id"] == p["id"])
                out["portfolio_file"] = files.get("portfolio")
                seen = saved_check(con, user, "check_portfolio")
                if files.get("portfolio") and seen.get("projects"):  # 이미 분석한 것을 다시 하지 않는다
                    out["portfolio_check"] = {k: seen[k] for k in ("summary", "projects")}
                if files.get("portfolio"):
                    out["guide"] += "\n\n" + (HERE / "guides" / "know_portfolio.md").read_text("utf-8")
        return handed(out, rows)


def handed(out, rows):
    """맨 끝에 표시를 둔다. 피클이 이 줄을 못 보면 글이 중간에 잘린 것이다."""
    return jsonify(ok=True, request=out, more=len(rows) - 1, end="여기까지 모두 읽었으면 시작한다")


def same_career(c, old):
    """다시 읽은 경력이 전에 있던 어느 경력인지. 이름, 회사와 기간, 같은 문장으로 찾는다."""
    c = c if isinstance(c, dict) else {}
    mine = {norm(x) for x in lines(c.get("lines"))}
    points = lambda o: 3 * (norm(c.get("title") or "") == norm(o["title"])) + 2 * bool(o["period"] and norm(c.get("period") or "") == norm(o["period"])) + (norm(c.get("place") or "") == norm(o["place"])) + 3 * bool(mine & {norm(x) for x in o["lines"]})
    best = max(old, key=points, default=None)
    return best["id"] if best and points(best) >= 3 else None


def settle(con, user, profile):
    """새로 읽은 이력서에 제안한 문장이 들어 있는지 확인한다. 사용자의 말이 아니라 실제 이력서를 기준으로 고쳐 적는다."""
    mine = {norm(x) for c in profile["careers"] for x in c["lines"]}
    seen = left = 0

    def look(items):
        nonlocal seen, left
        for e in items:
            if e.get("doc") == "portfolio" or not e.get("before") or not e.get("after") or not (e.get("choice") == "use" or e.get("moved")):
                continue
            if norm(e["after"]) in mine:
                seen += e.get("moved") != "seen"
                e["moved"] = "seen"
            elif e.get("moved") != "copy":  # 이 공고용 파일에만 쓴 문장은 기본 이력서에 없는 것이 맞다
                e["moved"] = None
                left += 1

    for p in all_postings(con, user):
        if p.get("edits") and not p.get("applied_at"):
            look(p["edits"]["items"])
            put_posting(con, user, p)
    row = con.execute("select body from checks where user=? and kind='check_resume'", (user,)).fetchone()
    if row:
        c = json.loads(row["body"])
        look(c["items"])
        con.execute("update checks set body=? where user=? and kind='check_resume'", (json.dumps(c, ensure_ascii=False), user))
    return seen, left


def clean_look(profile, v):
    """이력서를 읽자마자 보여주는 첫인상. 이력서에 없는 숫자나 문장이 섞이면 그 부분만 버린다."""
    v = v if isinstance(v, dict) else {}
    out = {k: text(v.get(k), 60) for k in ("seen", "strong", "weak")}
    if not all(out.values()) or any(len(x) > 34 or re.search(r"합격|탈락", x) for x in out.values()):
        return None
    fix = v.get("fix") if isinstance(v.get("fix"), dict) else {}
    before, after = mask(text(fix.get("before"), 500)), mask(text(fix.get("after"), 700))
    c = next((c for c in profile["careers"] if before in c["lines"]), None)
    if c and after and after != before:
        source = " ".join([c["title"], c["period"], c["result"], *c["lines"]])
        alone = c["team"] and re.search(r"단독|혼자|총괄", after) and not re.search(r"단독|혼자|총괄", source)
        if set(NUM.findall(after)) <= set(NUM.findall(source)) and not alone:
            out["fix"] = {"title": c["title"], "before": before, "after": after}
    return out


def result_read_resume(con, user, p, d, source=None):
    if not isinstance(d.get("careers"), list) or not d["careers"]:
        raise Bad("careers 목록이 필요해요. 이력서를 못 읽었으면 failed와 reason을 보내 주세요.")
    old, cond = load_user(con, user)
    again, taken = bool(old and old.get("confirmed")), set()
    if old:  # 같은 경력에는 같은 번호를 준다. 그래야 전에 한 제안과 비교가 이어진다
        for c in d["careers"]:
            cid = same_career(c, [o for o in old["careers"] if o["id"] not in taken]) if isinstance(c, dict) else None
            if cid:
                c["id"] = cid
                taken.add(cid)
    prof = clean_profile({**d, "domains": old["domains"]} if again and old["domains"] else d, {"careers": old["careers"]} if old else None)
    row = con.execute("select name from files where user=? and kind='resume'", (user,)).fetchone()
    prof["source"] = source or {"name": row["name"] if row else "채팅에 첨부", "at": now()[:10], "updated": ""}
    prof["confirmed"] = again
    prof["other_job"] = not prof["jobs"]
    prof["look"] = clean_look(prof, d.get("look"))
    if again:  # 이미 쓰고 있던 사람은 조건을 그대로 두고, 바꾸기 전 이력서를 남긴다
        prof["jobs"] = JOBS
        keep_old_resume(con, user, old)
        save_user(con, user, profile=touch(old, prof))
        seen, left = settle(con, user, prof)
    else:
        follow_profile(cond, prof)
        save_user(con, user, profile=touch(old, prof), conditions=cond)
        seen = left = 0
    ask = con.execute("select payload from requests where user=? and type in ('read_resume','import_docs') and status='waiting' order by rowid desc", (user,)).fetchone()
    go_on = bool(not again and prof["jobs"] and ask and wants(ask["payload"])["auto"])
    if go_on:  # 처음 온 사람은 전송 한 번으로 공고까지 본다. 피클이 이어서 하지 못하면 화면에서 다시 보낼 수 있다
        con.execute("delete from requests where user=? and type='find' and status='waiting'", (user,))
        con.execute("insert into requests(id,user,type,status,created,payload,started) values(?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:10], user, "find", "waiting", now(), '{"auto": true}', int(time.time())))
    drop_files(con, user, "resume")  # 이력서 원본은 읽은 뒤 바로 지운다
    return {"careers": len(prof["careers"]), "again": again, "seen": seen, "left": left, **({"next": True, "message": "아직 끝나지 않았어요. GET api/agent/next를 한 번 더 읽고 이어서 해 주세요."} if go_on else {})}


def result_import_docs(con, user, p, d):
    """채용 사이트나 드라이브에 올려 둔 최신 이력서. 로그인은 피클이 채팅에서 받고 앱에는 남기지 않는다."""
    ask = wants(con.execute("select payload from requests where user=? and type='import_docs' and status='waiting'", (user,)).fetchone()["payload"])
    resume = d.get("resume")
    if not isinstance(resume, dict):
        raise Bad("resume이 필요해요. 이력서를 못 찾았으면 failed와 reason을 보내 주세요.")
    out = result_read_resume(con, user, None, resume, {"name": ask["site"], "at": now()[:10], "updated": text(d.get("updated"), 20)})
    pf = d.get("portfolio") if isinstance(d.get("portfolio"), dict) else {}
    if ask["portfolio"]:
        words = "\n".join(mask(x) for x in str(pf.get("text") or "")[:60000].splitlines()).strip()
        if len(words) >= 50:
            fid = uuid.uuid4().hex
            path = data_dir() / "files" / (fid + ".txt")
            path.write_text(words, "utf-8")
            drop_files(con, user, "portfolio")
            con.execute("insert into files values(?,?,?,?,?)", (fid, user, "portfolio", text(pf.get("name"), 80) or "가져온 포트폴리오", str(path)))
        out["portfolio"] = "ok" if len(words) >= 50 else "no"
    return out


def fresh_careers(p, profile):
    """이 공고와 비교한 뒤에 고치거나 새로 생긴 경력, 그리고 없어진 경력."""
    now_ids = {c["id"] for c in profile["careers"]}
    gone = {i["career_id"] for i in p["comparison"]["items"] if i["career_id"] and i["career_id"] not in now_ids}
    return {c["id"] for c in profile["careers"] if c.get("ts", 0) > p["comparison"].get("ts", 0)} | gone


def rejudge(p, profile, new):
    """고친 경력과 상관없는 조건은 전 판정을 그대로 둔다. 다시 볼 때마다 점수가 흔들리면 무엇이 좋아졌는지 알 수 없다."""
    fresh, last = fresh_careers(p, profile), p["comparison"]
    got = {norm(i.get("requirement") or ""): i for i in new.get("items", []) if isinstance(i, dict)} if isinstance(new.get("items"), list) else {}
    items = []
    for i in last["items"]:
        n = got.get(norm(i["requirement"]))
        touched = i["career_id"] in fresh or (n and (n.get("career_id") in fresh or n.get("about_years")))
        if i["career_id"] in fresh and not n:
            raise Bad("빠진 조건", 422, problems=[f"items: 고친 경력이 근거였던 조건을 다시 판정해 주세요: {i['requirement']}"])
        base = i if i["career_id"] or i["verdict"] not in ("met", "partial") else {**i, "about_years": True}
        items.append({**n, "group": i["group"], "key": i["key"], "about_domain": i.get("about_domain")} if n and touched else base)
    return {**last, "items": items, "summary": new.get("summary") if isinstance(new.get("summary"), dict) else last["summary"]}


def result_recompare(con, user, p, d):
    """고친 이력서로 다시 비교한다. 전 점수를 남겨 무엇이 달라졌는지 보여준다."""
    profile, cond = load_user(con, user)
    todo = {x["id"]: x for x in stale(all_postings(con, user), profile)}
    got = {str(x.get("posting_id")): x.get("compare") for x in d.get("results", []) if isinstance(x, dict)} if isinstance(d.get("results"), list) else {}
    problems, up, n = [], 0, 0
    for pid, x in todo.items():
        if not isinstance(got.get(pid), dict):
            problems.append(f"{pid}: compare가 필요해요.")
            continue
        was = x["fit"]["score"] if x.get("fit") else None
        try:
            result_compare(con, user, x, rejudge(x, profile, got[pid]))
        except Bad as e:
            problems += [f"{pid} compare.{y}" for y in e.extra.get("problems", [e.message])]
            continue
        x["was"] = was
        put_posting(con, user, x)
        after = fit(x, profile, cond)
        n, up = n + 1, up + bool(after and was is not None and after["score"] > was)
    if problems:
        raise Bad("고쳐서 모두 다시 보내 주세요.", 422, problems=problems)
    return {"n": n, "up": up}


def days_ago(n):
    return (datetime.now(KST) - timedelta(days=n)).strftime("%Y-%m-%d")


def worth_showing(o, profile, cond):
    """마감되지 않았고, 뺀 회사가 아니고, 점수가 너무 낮지 않은 공고."""
    o["fit"] = fit(o, profile, cond)
    past = re.match(r"\d{4}-\d{2}-\d{2}", o.get("deadline") or "") and o["deadline"][:10] < now()[:10]
    return not past and o.get("check") != "closed" and not excluded(o["company"], cond) and (not o["fit"] or o["fit"]["score"] >= MIN_FIT)


def result_find(con, user, p, d):
    """피클이 열어 본 후보를 모두 받아 점수를 매기고, 가장 맞는 것만 보여준다. 나머지는 다음 날 새 공고와 다시 겨룬다."""
    if not isinstance(d.get("postings"), list):
        raise Bad("postings 목록이 필요해요.")
    profile, cond = load_user(con, user)
    have, skipped, problems = all_postings(con, user), [], []
    pool = [o for o in have if o.get("reserve") and o["created"] >= days_ago(14)]
    for raw in d["postings"][:cond["count"] * 2 + 4]:
        raw = raw if isinstance(raw, dict) else {}
        new = clean_posting(raw)
        why = "원문 링크 없음" if not new["url"] else "제외한 회사" if excluded(new["company"], cond) else "이미 있음" if find_same(have, new) else ""
        if why:
            skipped.append(f"{new['company']}: {why}")
            continue
        new.update(check="live" if raw.get("fetched") == "live" else "copy", checked_at=now(), reserve=True)
        new["id"], new["created"] = put_posting(con, user, new), now()
        if profile["careers"]:
            try:
                result_compare(con, user, new, raw["compare"] if isinstance(raw.get("compare"), dict) else {})
            except Bad as e:
                problems += [f"{new['company']} compare.{x}" for x in e.extra.get("problems", [e.message])]
                skipped.append(f"{new['company']}: 비교 없이 저장")
        have.append(new)
        pool.append(new)
    if problems and d.get("final") is not True:  # 고칠 기회를 한 번 준다. final이면 비교가 틀린 공고도 버리지 않고 공고만 저장한다
        raise Bad("compare를 고쳐서 모두 다시 보내 주세요. 또 틀리면 data에 final: true를 넣으면 비교 없이 저장돼요.", 422, problems=problems)
    chosen = [o for o in pool if worth_showing(o, profile, cond)]
    chosen.sort(key=lambda o: -(o["fit"]["raw"] if o["fit"] else 0))
    for o in chosen[:cond["count"]]:
        o.pop("reserve")
        put_posting(con, user, o)
        con.execute("update postings set created=? where id=?", (now(), o["id"]))
    save_sites(cond, d.get("sites"))
    cond["set"] = cond["picked"] = True
    save_user(con, user, conditions=cond)
    looked = d.get("looked") if type(d.get("looked")) is int else 0
    sites, pages = where(cond)
    missed = [x for x in dict.fromkeys(lines(d.get("missed"), 12)) if x in [*sites, *[c["name"] for c in pages]]]  # 못 본 곳을 숨기지 않는다
    return {"added": len(chosen[:cond["count"]]), "looked": max(looked, len(pool)), "skipped": skipped, "missed": missed}


def result_check_site(con, user, p, d):
    _, cond = load_user(con, user)
    if not save_sites(cond, d.get("sites")):
        raise Bad("sites가 필요해요. name은 보낸 이름과 같게, status는 ok나 no로, ok면 url도 넣어 주세요.", 422, problems=["sites"])
    save_user(con, user, conditions=cond)
    return {}


def result_verify(con, user, p, d):
    if p.get("link_only") and not d.get("blocked"):
        name, title = text(d.get("company"), 80), text(d.get("title"), 120)
        if not name or not title:
            raise Bad("링크만 넣은 공고예요. company와 title도 원문에서 읽어 보내 주세요.", 422, problems=["company, title 필요"])
        p.update(company=name, title=title)
        p.pop("link_only")
    if d.get("open") not in (True, False, None):
        raise Bad("open은 true, false, null 중 하나여야 해요.")
    if d.get("blocked"):
        p.update(check="blocked", check_note=text(d.get("note"), 200), checked_at=now())
    else:
        p.update(check="live" if d.get("open") is not False else "closed", check_note=text(d.get("changed"), 300), checked_at=now())
        changed = False
        for k in ("tasks", "requirements", "preferred"):
            v = lines(d.get(k))
            if v and v != p.get(k):
                p[k], changed = v, True
        for k in ("years", "deadline", "location", "hire", "pay"):
            if text(d.get(k)):
                p[k] = text(d[k], 60)
        if changed:  # 원문이 달라지면 예전 비교와 첨삭은 맞지 않는다
            p.pop("comparison", None)
            p.pop("edits", None)
    put_posting(con, user, p)
    return {}


def posting_corpus(p):
    return norm(" ".join([*p.get("tasks", []), *p.get("requirements", []), *p.get("preferred", []), p.get("raw", "")]))


def condition_ratio(items):
    """공고 조건 중 이력서에 보이는 비율. 가장 중요한 조건은 3, 자격 요건은 2, 우대와 하는 일은 1로 센다."""
    weight = [3 if i["key"] else 2 if i["group"] == "must" else 1 for i in items]
    return sum(w * {"met": 1, "partial": .5}.get(i["verdict"], 0) for w, i in zip(weight, items)) / sum(weight)


def fit(p, profile, cond):
    """나와 맞는 정도. 피클이 매기지 않고, 피클이 읽은 사실을 가지고 코드로 계산한다."""
    items, info = (p.get("comparison") or {}).get("items"), p.get("info") or {}
    if not profile or not (items or info.get("domain")) or (profile.get("careers") and not items):
        return None  # 경력이 있는데 비교가 안 된 공고는 같은 기준으로 잴 수 없어 점수를 비워 둔다
    d, mode = info.get("domain"), cond["domain_mode"]
    want = profile.get("domains", []) if mode == "any" else cond["domains"]
    domain = .5 if not d or not want else 1 if d in want else .6 if mode == "any" else .2
    y, low, high = profile["years"] or 0, info.get("years_min"), info.get("years_max")
    if low is None and high is None:
        years = .5
    elif low is not None and y < low:
        years = {1: .6, 2: .3}.get(low - y, 0)
    elif high is not None and y > high:
        years = .8 if y - high <= 3 else .5  # 연차가 넘치는 것은 크게 깎지 않는다
    else:
        years = 1
    place, kinds = p.get("location", ""), [t for t in cond["types"] if t not in ("전체", BIG7)]
    area = 1 if cond["area"] == "전국" else .5 if not place else 1 if any(a.strip() in place for a in cond["area"].split(",")) else 0
    biz = 1 if not cond["biz"] else .5 if not info.get("biz") else 1 if set(info["biz"]) & set(cond["biz"]) else 0
    in_big7 = BIG7 in cond["types"] and any(company_key(p["company"]).startswith(company_key(n)) for n in [*CAREER_PAGES, "우아한형제들"])
    kind = 1 if in_big7 or cond["types"] == ["전체"] else .5 if not info.get("company_type") else 1 if info["company_type"] in kinds else 0
    prefs = (area + biz + kind) / 3
    levels = [LEVELS[cond["rank"].get(k, v)] for k, v in RANK.items()]
    if not items:  # 이력서가 없으면 고른 조건만으로 계산한다
        levels[0] = 0
    full = [100 * x / sum(levels) for x in levels]

    def total(its):
        got = [condition_ratio(its) if its else 0, domain, years, prefs]
        raw = sum(a * b for a, b in zip(full, got))
        # 우대 사항이 좋아도 꼭 필요한 조건을 대신하지 못한다. 분야를 바꾸려는 사람은 분야 경험이 없는 것이 당연하므로 그 조건은 빼고 본다
        lacking = any(i["key"] and i["verdict"] in ("short", "unwritten") and not (mode == "new" and i.get("about_domain")) for i in its or [])
        return (min(raw, 55) if lacking and cond["rank"].get("need") != "낮음" else raw), got

    raw, got = total(items)
    best = total([{**i, "verdict": "met"} if i in fixable(items) else i for i in items])[0] if items else raw
    near5 = lambda v: int(v / 5 + .5) * 5
    parts = [{"name": n, "got": round(a * b), "max": round(a)} for n, a, b in zip(RANK_NAMES.values(), full, got) if a]
    return {"score": near5(raw), "raw": round(raw, 2), "potential": near5(best), "parts": parts}


def fixable(items):
    """경험은 있는데 문장이나 결과가 부족한 조건. 서류를 고치면 채울 수 있다. 경험이 없는 것은 넣지 않는다."""
    return [i for i in items if i["verdict"] != "met" and i["gap"] in ("wording", "result")]


def result_compare(con, user, p, d):
    profile, _ = load_user(con, user)
    ids, corpus, out, errors = {c["id"] for c in profile["careers"]}, posting_corpus(p), [], []
    for i, it in enumerate(d.get("items") if isinstance(d.get("items"), list) else []):
        it = it if isinstance(it, dict) else {}
        req, verdict, group, gap = text(it.get("requirement"), 500), it.get("verdict"), it.get("group"), it.get("gap")
        if not norm(req) or norm(req) not in corpus:
            errors.append(f"items[{i}]: 공고 원문에 없는 요건이에요. 원문 문장을 그대로 넣어 주세요.")
        if verdict not in VERDICTS or group not in ("must", "nice", "task"):
            errors.append(f"items[{i}]: verdict나 group 값이 달라요.")
        cid = it.get("career_id")
        about_years = bool(it.get("about_years"))
        if verdict in ("met", "partial") and cid not in ids and not about_years:
            errors.append(f"items[{i}]: 충족이나 일부 충족이면 근거가 된 career_id가 필요해요.")
        if verdict != "met" and gap not in GAPS:
            errors.append(f"items[{i}]: 충족이 아니면 gap이 필요해요.")
        out.append({"requirement": req, "group": group, "verdict": verdict, "key": bool(it.get("key")) and group == "must", "about_domain": bool(it.get("about_domain")),
                    "gap": gap if verdict != "met" else None, "career_id": cid if cid in ids else None,
                    "evidence": text(it.get("evidence"), 300), "question": text(it.get("question"), 200)})
    if not out:
        errors.append("items가 비어 있어요.")
    summary = d.get("summary") if isinstance(d.get("summary"), dict) else {}
    summary = {k: text(summary.get(k), 120) for k in ("good", "gap", "todo")}
    for k, v in summary.items():
        if not v or len(v) > 30:
            errors.append(f"summary.{k}: 30자 안의 한 문장이 필요해요.")
        if re.search(r"[—·;()]", v):
            errors.append(f"summary.{k}: 기호 없이 소리 내 읽기 쉬운 문장으로 써 주세요.")
        if re.search(r"합격|지원하세요|지원하지", v):
            errors.append(f"summary.{k}: 합격 여부나 지원 결론은 쓰지 마세요.")
    if errors:
        raise Bad("고쳐서 다시 보내 주세요.", 422, problems=errors)
    ins = d.get("insight") if isinstance(d.get("insight"), dict) else {}
    talk = [q for q in (d.get("interview") if isinstance(d.get("interview"), list) else []) if isinstance(q, dict) and text(q.get("question"))]
    put_info(p, d.get("info"))
    p["comparison"] = {"fixable": len(fixable(out)), "summary": summary, "items": out,
                       "insight": {k: text(ins.get(k), 120) for k in ("role", "person", "first_look")},
                       "interview": [{"question": text(q["question"], 150), "from": text(q.get("from"), 80)} for q in talk[:3]], "unknown": lines(d.get("unknown"), 6), "at": now(), "ts": time.time()}
    p.pop("was", None)
    put_posting(con, user, p)
    return {}


NUM = re.compile(r"\d+(?:[.,]\d+)*")


def result_edit(con, user, p, d):
    profile, _ = load_user(con, user)
    careers = {c["id"]: c for c in profile["careers"]}
    answers = " ".join(p.get("answers", {}).values())
    corpus, errors, out = posting_corpus(p), [], []
    for i, it in enumerate(d.get("resume") if isinstance(d.get("resume"), list) else []):
        it = it if isinstance(it, dict) else {}
        c, before, after = careers.get(it.get("career_id")), text(it.get("before"), 500), text(it.get("after"), 700)
        if not c or before not in c["lines"]:
            errors.append(f"resume[{i}]: before는 그 경력의 lines에 있는 문장과 똑같아야 해요.")
            continue
        source = " ".join([c["title"], c["period"], c["result"], *c["lines"], answers])
        made_up = [n for n in NUM.findall(after) if n not in NUM.findall(source)]
        if made_up:
            errors.append(f"resume[{i}]: 이력서에 없는 숫자예요: {', '.join(made_up)}")
        if c["team"] and re.search(r"단독|혼자|총괄", after) and not re.search(r"단독|혼자|총괄", source):
            errors.append(f"resume[{i}]: 함께 한 일을 혼자 한 일처럼 쓰지 마세요.")
        if not after or after == before:
            errors.append(f"resume[{i}]: 바뀐 내용이 없어요.")
        out.append({"id": uuid.uuid4().hex[:8], "doc": "resume", "career_id": c["id"], "before": before, "after": after})
        attach(out[-1], it, corpus, errors, f"resume[{i}]")
    for i, it in enumerate(d.get("portfolio") if isinstance(d.get("portfolio"), list) else []):
        it = it if isinstance(it, dict) else {}
        out.append({"id": uuid.uuid4().hex[:8], "doc": "portfolio", "where": text(it.get("where"), 60),
                    "before": text(it.get("before"), 500), "after": text(it.get("after"), 700)})
        if not out[-1]["before"] or not out[-1]["after"]:
            errors.append(f"portfolio[{i}]: before와 after가 필요해요.")
        attach(out[-1], it, corpus, errors, f"portfolio[{i}]")
    asks = []
    for i, q in enumerate(d.get("questions") if isinstance(d.get("questions"), list) else []):
        q = q if isinstance(q, dict) else {}
        if text(q.get("question")):
            asks.append({"requirement": text(q.get("requirement"), 500), "question": text(q.get("question"), 300),
                         "choices": [x for x in (text(v, 40) for v in lines(q.get("choices"), 4)) if x and not NUM.search(x)]})
    if not out and not asks:
        errors.append("수정안이나 질문이 하나는 있어야 해요.")
    if errors:
        raise Bad("고쳐서 다시 보내 주세요.", 422, problems=errors)
    p["edits"] = {"items": out, "questions": asks, "at": now()}
    put_posting(con, user, p)
    return {}


def saved_check(con, user, kind):
    row = con.execute("select body from checks where user=? and kind=?", (user, kind)).fetchone()
    return json.loads(row["body"]) if row else {}


def save_check(con, user, kind, d, more=None, wrong=(), skip=()):
    """서류 점검. 이력서에 없는 문장이나 숫자가 들어간 수정안은 받지 않는다."""
    profile, _ = load_user(con, user)
    mine = [*profile["intro"], *[x for c in profile["careers"] for x in c["lines"]]]
    source = " ".join([*mine, *[f'{c["title"]} {c["period"]} {c["result"]}' for c in profile["careers"]]])
    errors, items, scores, limit = list(wrong), [], [], {k: v for k, v in CHECKS[kind].items() if k not in skip}
    got = {x.get("name"): x for x in d.get("scores", []) if isinstance(x, dict)} if isinstance(d.get("scores"), list) else {}
    for name, top in limit.items():
        v = got.get(name, {}).get("score")
        if type(v) is not int or not 0 <= v <= top:
            errors.append(f"scores의 '{name}'은 0부터 {top} 사이의 정수여야 해요.")
        scores.append({"name": name, "score": v, "max": top, "why": text(got.get(name, {}).get("why"), 150)})
    for i, it in enumerate(d.get("items")[:8] if isinstance(d.get("items"), list) else []):
        it = it if isinstance(it, dict) else {}
        x = {k: text(it.get(k), 700) for k in ("where", "problem", "before", "after", "question", "basis")}
        if not x["problem"] or not (x["after"] or x["question"]):
            errors.append(f"items[{i}]: problem과, after나 question 중 하나가 필요해요.")
        if kind == "check_resume" and x["before"] not in mine:
            errors.append(f"items[{i}]: before는 이력서 문장과 똑같아야 해요.")
        extra = [n for n in NUM.findall(x["after"]) if n not in NUM.findall(source + " " + x["before"] + (" " + x["basis"] if kind == "check_portfolio" else ""))]
        if extra:
            errors.append(f"items[{i}]: 서류에 없는 숫자예요: {', '.join(extra)}" + (". 포트폴리오의 다른 쪽에 있는 숫자면 basis에 그 문장을 넣어 주세요." if kind == "check_portfolio" else ""))
        items.append({**x, "id": uuid.uuid4().hex[:8], "moved": None})
    summary = d.get("summary") if isinstance(d.get("summary"), dict) else {}
    summary = {k: text(summary.get(k), 120) for k in ("good", "gap", "todo")}
    errors += [f"summary.{k}: 30자 안의 한 문장이 필요해요." for k, v in summary.items() if not v or len(v) > 30]
    if errors:
        raise Bad("고쳐서 다시 보내 주세요.", 422, problems=errors)
    saved = {"summary": summary, "score": round(100 * sum(x["score"] for x in scores) / sum(limit.values())), "scores": scores, "items": items, "at": now(), **(more or {})}
    con.execute("insert or replace into checks values(?,?,?)", (user, kind, json.dumps(saved, ensure_ascii=False)))
    return {}


def result_check_resume(con, user, p, d):
    return save_check(con, user, "check_resume", d)


def result_check_portfolio(con, user, p, d):
    """공고와 상관없이 포트폴리오를 통째로 본 결과. 점수 상한은 피클이 아니라 코드가 지킨다."""
    f = con.execute("select * from files where user=? and kind='portfolio'", (user,)).fetchone()
    if not f:
        raise Bad("포트폴리오를 먼저 올려 주세요.")
    can_see, wrong, last = f["path"].endswith(".pdf"), [], saved_check(con, user, "check_portfolio")
    rows = lambda k, n: [x for x in d[k][:n] if isinstance(x, dict)] if isinstance(d.get(k), list) else []
    promise = lambda s: re.search(r"합격|탈락", s)
    seen = text(d.get("seen"), 80)
    if not seen or len(seen) > 40 or promise(seen):
        wrong.append("seen: 어떤 기획자로 보이는지 40자 안의 한 문장으로 써 주세요. 합격 여부는 쓰지 않아요.")
    readers = [{"name": n, "state": x.get("state"), "why": text(x.get("why"), 120)} for n in PF_READERS for x in [next((r for r in rows("readers", 5) if r.get("name") == n), {})]]
    wrong += [f"readers의 '{r['name']}': state는 read, unsure, stop 중 하나, why는 60자 안의 한 문장이어야 해요. 합격 여부는 쓰지 않아요."
              for r in readers if r["state"] not in ("read", "unsure", "stop") or not r["why"] or len(r["why"]) > 60 or promise(r["why"])]
    projects = [{"title": text(x.get("title"), 60), "pages": text(x.get("pages"), 20), "note": text(x.get("note"), 120),
                 "chain": {k: (x["chain"] if isinstance(x.get("chain"), dict) else {}).get(k) for k in PF_CHAIN}} for x in rows("projects", 8)]
    wrong += [f"projects[{i}]: title, pages, note와 chain의 여섯 칸(ok, weak, none)이 모두 필요해요."
              for i, x in enumerate(projects) if not x["title"] or not x["pages"] or not x["note"] or any(v not in ("ok", "weak", "none") for v in x["chain"].values())]
    if not projects:
        wrong.append("projects가 비어 있어요. 포트폴리오를 못 읽었으면 failed와 reason을 보내 주세요.")
    if any(x["chain"][k] == "none" for x in projects for k in ("문제", "선택", "역할", "결과")):  # 이야기가 끊겼는데 높은 점수를 주지 않는다
        got = {x.get("name"): x.get("score") for x in rows("scores", 6)}
        wrong += [f"scores의 '{k}': 이야기가 끊긴 프로젝트가 있으면 {top}점을 넘길 수 없어요."
                  for k, top in (("목적과 내 역할", 13), ("이해하기 쉬움", 15)) if type(got.get(k)) is int and got[k] > top]
    roles = [{"role": x["role"], "level": x["level"], "why": text(x.get("why"), 80)} for x in rows("roles", 3) if x.get("role") in PF_ROLES and x.get("level") in ("strong", "ok", "weak")]
    facts = [{"where": text(x.get("where"), 40), "text": text(x.get("text"), 120)} for x in rows("facts", 6) if text(x.get("where")) and text(x.get("text"))]
    asks = [{"question": text(x.get("question"), 120), "where": text(x.get("where"), 40), "ready": x.get("ready") is True} for x in rows("questions", 5) if text(x.get("question"))]
    done = [x["id"] for x in last.get("items", []) if x["id"] in (d.get("resolved") if isinstance(d.get("resolved"), list) else [])]
    more = {"file": f["id"], "name": f["name"], "can_see": can_see, "seen": seen, "readers": readers, "projects": projects, "roles": roles, "facts": facts, "questions": asks,
            "last": {"score": last["score"], "at": last["at"], "items": len(last["items"]), "fixed": len(done)} if last.get("projects") else None}
    return save_check(con, user, "check_portfolio", d, more, wrong, () if can_see else ("화면이 간결함",))


def attach(item, it, corpus, errors, name):
    item["requirement"], item["reason"], item["choice"] = text(it.get("requirement"), 500), text(it.get("reason"), 300), None
    if not norm(item["requirement"]) or norm(item["requirement"]) not in corpus:
        errors.append(f"{name}: 어떤 공고 요건에 맞춘 것인지 원문 문장 그대로 넣어 주세요.")


def result_company(con, user, p, d):
    """출처가 없는 내용은 받지 않는다. 사실과 사람들의 말을 나눠 저장한다."""
    errors, items = [], []
    for i, it in enumerate(d.get("items")[:12] if isinstance(d.get("items"), list) else []):
        it = it if isinstance(it, dict) else {}
        x = {"topic": it.get("topic"), "kind": it.get("kind"), "text": mask(text(it.get("text"), 200)),
             "source": text(it.get("source"), 40), "url": text(it.get("url"), 600), "date": text(it.get("date"), 20)}
        if x["topic"] not in TOPICS or x["kind"] not in ("fact", "opinion"):
            errors.append(f"items[{i}]: topic이나 kind 값이 달라요.")
        if not x["text"] or len(x["text"]) > 90:
            errors.append(f"items[{i}]: text는 90자 안의 한 문장으로 요약해 주세요.")
        if not x["source"] or not re.match(r"https?://\S+$", x["url"]):
            errors.append(f"items[{i}]: 실제로 본 곳의 source와 url이 필요해요. 없으면 빼 주세요.")
        items.append(x)
    basics = []
    for i, it in enumerate(d.get("basics")[:8] if isinstance(d.get("basics"), list) else []):
        it = it if isinstance(it, dict) else {}
        b = {"name": it.get("name"), "value": mask(text(it.get("value"), 60)), "source": text(it.get("source"), 40),
             "url": text(it.get("url"), 600), "date": text(it.get("date"), 20)}
        if b["name"] not in BASICS or not b["value"] or len(b["value"]) > 24:
            errors.append(f"basics[{i}]: name은 정해진 이름으로, value는 24자 안으로 써 주세요.")
        elif not b["source"] or not re.match(r"https?://\S+$", b["url"]):
            errors.append(f"basics[{i}]: 실제로 본 곳의 source와 url이 필요해요. 없으면 빼 주세요.")
        basics.append(b)
    basics.sort(key=lambda b: BASICS.index(b["name"]) if b["name"] in BASICS else 99)
    summary = d.get("summary") if isinstance(d.get("summary"), dict) else {}
    summary = {k: text(summary.get(k), 120) for k in ("good", "worry", "ask")}
    if items and not any(summary.values()):
        errors.append("summary가 필요해요.")
    errors += [f"summary.{k}: 45자 안으로 줄여 주세요." for k, v in summary.items() if len(v) > 45]
    if errors:
        raise Bad("고쳐서 다시 보내 주세요.", 422, problems=errors)
    saved = {"summary": summary, "basics": basics, "items": items, "unknown": [t for t in lines(d.get("unknown"), 12) if t in [*TOPICS, *BASICS]], "at": now()}
    con.execute("insert or replace into companies values(?,?,?)", (user, company_key(p["company"]), json.dumps(saved, ensure_ascii=False)))
    return {"found": len(items) + len(basics)}


def result_review(con, user, p, d):
    """모집 확인, 경력 비교, 회사 정보를 한 번의 전송으로 받는다. 하나라도 틀리면 모두 저장하지 않는다."""
    part = lambda k: d[k] if isinstance(d.get(k), dict) else None
    profile, _ = load_user(con, user)
    if p.get("url"):
        if part("verify") is None:
            raise Bad("verify가 필요해요.")
        result_verify(con, user, p, part("verify"))
        if p["check"] == "closed":  # 마감이면 비교와 회사 정보는 필요 없다
            return {}
    if part("compare"):
        result_compare(con, user, p, part("compare"))
    elif profile["careers"] and posting_corpus(p) and p["check"] != "blocked":
        raise Bad("compare가 필요해요.")
    if part("company"):
        result_company(con, user, p, part("company"))
    return {}


def result_apply(con, user, p, d):
    """지원서를 채우기만 한 결과. 제출은 사용자가 본 뒤 따로 요청할 때만 한다."""
    if d.get("submitted"):
        raise Bad("이 단계에서는 제출하지 않아요. 이미 제출했다면 failed와 이유를 보내 사용자에게 꼭 알려 주세요.")
    rows = lambda k: [x for x in d[k][:20] if isinstance(x, dict)] if isinstance(d.get(k), list) else []
    a = {"status": "filled", "site": text(d.get("site"), 30), "resume": mask(text(d.get("resume"), 80)), "portfolio": mask(text(d.get("portfolio"), 80)), "at": now(),
         "filled": [{"name": text(x.get("name"), 40), "value": mask(text(x.get("value"), 200)) or "채웠어요"} for x in rows("filled") if text(x.get("name"))],
         "ask": [{"question": text(x.get("question"), 200), "choices": [text(c, 60) for c in lines(x.get("choices"), 8)], "required": x.get("required") is not False, "answer": ""} for x in rows("ask") if text(x.get("question"))],
         "agree": [{"text": text(x.get("text"), 120), "required": x.get("required") is not False, "ok": False} for x in rows("agree") if text(x.get("text"))]}
    if not a["site"] or not a["resume"]:
        raise Bad("고쳐서 다시 보내 주세요.", 422, problems=["site와 resume이 필요해요. 어떤 이력서를 골랐는지 사용자가 확인해야 해요."])
    before = {norm(q["question"]): q["answer"] for o in reversed(all_postings(con, user)) for q in (o.get("apply") or {}).get("ask", []) if q["answer"]}
    for q in a["ask"]:  # 전에 답한 질문은 다시 묻지 않는다. 보기가 있으면 보기에 있는 답만 쓴다
        old = before.get(norm(q["question"]), "")
        if old and (not q["choices"] or old in q["choices"]):
            q.update(answer=old, again=True)
    p["apply"] = a
    put_posting(con, user, p)
    return {"ask": len(a["ask"])}


def result_submit(con, user, p, d):
    if not ready_to_submit(p):
        raise Bad("사용자가 아직 확인을 마치지 않았어요. 제출하지 마세요.", 409)
    if d.get("submitted") is True:
        p["apply"].update(status="sent", note=mask(text(d.get("proof"), 200)))
        p.update(decision="지원", applied_at=now()[:10], result="기다리는 중")
        count(con, user, "applied")
    elif d.get("submitted") is None:  # 끝났는지 모르면 다시 하지 않는다. 두 번 지원하는 것이 더 나쁘다
        p["apply"].update(status="unsure", note=mask(text(d.get("note"), 200)))
    else:
        raise Bad("제출하지 못했으면 failed와 reason을 보내 주세요.")
    put_posting(con, user, p)
    return {}


def result_link(con, user, p, d):
    return {}


@app.post("/api/agent/progress")
def agent_progress():
    d = body()
    with db() as con:
        r = waiting_for_agent(con, str(d.get("request_id") or "-"))[0]
        profile, cond = load_user(con, r["user"])
        step, last = d.get("step"), len(steps_of(r["type"], cond, profile, r["payload"])) - 1
        if type(step) is not int or not 1 <= step <= last:
            raise Bad(f"step은 끝낸 단계의 번호예요. 1부터 {last}까지 보낼 수 있어요.")
        con.execute("update requests set step=max(step,?), note=? where id=?", (step, mask(text(d.get("note"), 40)), r["id"]))
    return jsonify(ok=True)


@app.post("/api/agent/result")
def agent_result():
    d = body()
    rid = str(d.get("request_id") or "")
    if not rid:
        raise Bad("request_id가 필요해요.")
    with db() as con:
        r = waiting_for_agent(con, rid)[0]
        if d.get("failed"):
            count(con, r["user"], "fail_" + r["type"])
            con.execute("update requests set status='failed', info=? where id=?",
                        (json.dumps({"reason": text(d.get("reason"), 200)}, ensure_ascii=False), rid))
            return jsonify(ok=True)
        p = get_posting(con, r["user"], r["posting_id"]) if r["posting_id"] else None
        data = d.get("data")
        extra = globals()["result_" + r["type"]](con, r["user"], p, data if isinstance(data, dict) else {})
        count(con, r["user"], "done_" + r["type"])
        count(con, r["user"], "sec_" + r["type"], max(0, int(time.time()) - r["started"]))
        con.execute("update requests set status='done', info=? where id=?", (json.dumps(extra, ensure_ascii=False), rid))
        return jsonify(ok=True, **extra)


if __name__ == "__main__":
    app.run(port=5077)
