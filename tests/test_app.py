import copy
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mini-app"))
import app as m  # noqa: E402

CAREER = {"title": "외부 기관 연동", "place": "업무용 소프트웨어 회사", "period": "2022.01 ~ 현재",
          "lines": ["외부 기관 연동 정책 설계 업무를 담당함, test@example.com 010-1234-5678"], "result": "", "team": True}
POST = {"company": "(주)가나다", "title": "금융 서비스 기획자", "url": "https://example.com/1", "source": "잡코리아",
        "requirements": ["금융 서비스 기획 경험", "외부 시스템 연동 정책 설계"], "preferred": ["서비스 기획 8년 이상"]}

SUM = {"good": "연동 경험이 있어요", "gap": "금융 경험이 안 보여요", "todo": "연동 결과를 더하세요"}


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return m.app.test_client()


def ok(r, code=200):
    assert r.status_code == code, r.get_json()
    return r.get_json()


def ask(c, kind, data, pid=None, code=200, **h):
    ok(c.post("/api/request", json={"type": kind, "posting_id": pid}, **h))
    req = ok(c.get("/api/agent/next", **h))["request"]
    assert req["type"] == kind and req["guide"]
    return ok(c.post("/api/agent/result", json={"request_id": req["request_id"], "data": data}, **h), code)


def ready(c):
    ask(c, "read_resume", {"jobs": ["PM"], "level": "경력", "years": 7, "careers": [CAREER]})
    p = ok(c.get("/api/state"))["profile"]
    ok(c.post("/api/profile", json=p))
    ask(c, "find", {"final": True, "postings": [POST]})
    s = ok(c.get("/api/state"))
    return s["postings"][0]["id"], s["profile"]["careers"][0]


def test_resume_file_is_deleted_and_contacts_removed(c, tmp_path):
    ok(c.post("/api/upload", data={"kind": "resume", "file": (io.BytesIO(b"%PDF-1.4 x"), "a.pdf")}))
    assert len(list((tmp_path / "files").iterdir())) == 1
    _, career = ready(c)
    assert not list((tmp_path / "files").iterdir())
    assert "example.com" not in career["lines"][0] and "1234" not in career["lines"][0]


def test_same_posting_is_not_added_twice(c):
    ready(c)
    r = ask(c, "find", {"final": True, "postings": [{**POST, "company": "가나다 주식회사", "url": "https://other.example/9"}]})
    assert r["added"] == 0


def test_nothing_to_do_without_user_request(c):
    assert ok(c.get("/api/agent/next"))["request"] is None
    ok(c.post("/api/agent/result", json={"request_id": "none", "data": {}}), 409)


def test_compare_needs_original_text_and_evidence(c):
    pid, career = ready(c)
    bad = ask(c, "compare", {"items": [{"requirement": "없는 요건", "group": "must", "verdict": "met"}]}, pid, 422)
    assert len(bad["problems"]) == 5
    ask(c, "compare", {"summary": SUM, "items": [{"requirement": "금융 서비스 기획 경험", "group": "must", "key": True, "verdict": "unwritten", "gap": "experience"}]}, pid)
    assert ok(c.get("/api/state"))["postings"][0]["comparison"]["items"][0]["key"]


def test_edit_rejects_made_up_numbers_and_unknown_lines(c):
    pid, career = ready(c)
    line, req = career["lines"][0], "외부 시스템 연동 정책 설계"
    base = {"career_id": career["id"], "requirement": req, "before": line, "reason": "이유"}
    r = ask(c, "edit", {"resume": [{**base, "after": "연동 정책 단독 설계, 문의 40% 감소"}, {**base, "before": "없는 문장", "after": "x"}]}, pid, 422)
    assert len(r["problems"]) == 3
    ok(c.post("/api/postings/update", json={"id": pid, "action": "answer", "requirement": req, "answer": "문의가 40% 줄었음"}))
    ask(c, "edit", {"resume": [{**base, "after": "연동 정책을 함께 설계해 문의 40% 감소"}]}, pid)


def test_history_and_changed_original(c):
    pid, _ = ready(c)
    ok(c.post("/api/postings/update", json={"id": pid, "action": "applied"}))
    ok(c.post("/api/postings/update", json={"id": pid, "action": "result", "result": "서류 탈락", "note": "금융 경험 부족"}))
    ask(c, "find", {"final": True, "postings": [{**POST, "title": "플랫폼 기획자", "url": "https://example.com/2"}]})
    new = next(p for p in ok(c.get("/api/state"))["postings"] if p["title"] == "플랫폼 기획자")
    assert new["history"][0]["result_note"] == "금융 경험 부족" and new["check"] == "copy"
    ask(c, "verify", {"open": False}, new["id"])


def test_users_are_separate(c):
    ready(c)
    other = {"headers": {"X-User": "someone"}}
    assert ok(c.get("/api/state", **other))["postings"] == []
    ok(c.post("/api/request", json={"type": "read_resume"}, **other))
    ok(c.post("/api/request", json={"type": "find"}))
    ok(c.get("/api/agent/next"), 409)
    assert ok(c.get("/api/agent/next", **other))["request"]["type"] == "read_resume"


def test_reset(c, tmp_path):
    ready(c)
    ok(c.post("/api/upload", data={"kind": "portfolio", "file": (io.BytesIO(b"%PDF-1.4 x"), "p.pdf")}))
    ok(c.post("/api/reset", json={"sure": True}))
    s = ok(c.get("/api/state"))
    assert s["profile"] is None and not s["postings"] and not list((tmp_path / "files").iterdir())


def test_failed_request_is_not_reported_as_done(c):
    ok(c.post("/api/request", json={"type": "read_resume"}))
    rid = ok(c.get("/api/agent/next"))["request"]["request_id"]
    ok(c.post("/api/agent/result", json={"request_id": rid, "failed": True, "reason": "파일을 열 수 없음"}))
    s = ok(c.get("/api/state"))
    assert s["waiting"] == [] and s["recent"][0]["status"] == "failed" and s["recent"][0]["info"]["reason"] == "파일을 열 수 없음"


def fit_of(items=None, cond=None, info=None, profile=None, **p):
    post = {"company": "가", "location": "서울", "info": info or {}, **p}
    if items:
        post["comparison"] = {"items": items}
    return m.fit(post, {"years": 7, "domains": ["업무용 소프트웨어"], "careers": [], **(profile or {})}, {**m.DEFAULT_CONDITIONS, **(cond or {})})


def item(v, key=False, g="must", **more):
    return {"verdict": v, "key": key, "group": g, "gap": None if v == "met" else "experience", **more}


HOME = {"domain": "업무용 소프트웨어", "years_min": 5, "biz": [], "years_max": None}


def test_score_comes_from_judgements_and_key_gap_caps_it():
    assert fit_of([item("met", True), item("met")], info=HOME)["score"] == 100
    assert fit_of([item("met", True), item("partial")], info=HOME)["score"] == 90
    assert fit_of([item("unwritten", True)] + [item("met")] * 9, info=HOME)["score"] == 55
    parts = fit_of([item("met")], info={**HOME, "domain": "금융", "years_min": 10})["parts"]
    assert {x["name"]: x["got"] for x in parts} == {"공고 조건": 60, "분야": 12, "연차": 0, "내가 고른 조건": 10}


def test_same_domain_rises_and_changing_domain_flips_it():
    same = lambda c, d: fit_of([item("partial")], cond=c, info={**HOME, "domain": d})["raw"]
    stay = {"domain_mode": "same", "domains": ["업무용 소프트웨어"]}
    move = {"domain_mode": "new", "domains": ["금융"]}
    assert same(stay, "업무용 소프트웨어") > same(stay, "금융")
    assert same(move, "금융") > same(move, "업무용 소프트웨어")
    # 분야를 바꾸려는 사람에게 분야 경험이 없는 것은 당연하므로 55점으로 묶지 않는다
    items = [item("unwritten", True, about_domain=True)] + [item("met")] * 9
    assert fit_of(items, cond=move, info={**HOME, "domain": "금융"})["score"] > 55
    assert fit_of(items, cond=stay, info={**HOME, "domain": "금융"})["score"] == 55


def test_without_resume_score_uses_only_chosen_conditions():
    f = fit_of(info={**HOME, "domain": "금융"}, cond={"domain_mode": "same", "domains": ["금융"]})
    assert f["score"] == 100 and sum(x["max"] for x in f["parts"]) == 100
    assert fit_of() is None  # 아는 것이 없으면 점수를 만들지 않는다


def test_summary_cannot_promise_a_pass(c):
    pid, _ = ready(c)
    items = [{"requirement": "서비스 기획 8년 이상", "group": "nice", "verdict": "short", "gap": "experience"}]
    ask(c, "compare", {"summary": {**SUM, "good": "합격할 수 있어요"}, "items": items}, pid, 422)


def test_progress_moves_only_when_reported(c):
    ready(c)
    ok(c.post("/api/request", json={"type": "find"}))
    now = lambda: ok(c.get("/api/state"))["waiting"][0]
    assert now()["step"] == 0 and len(now()["steps"]) == 5
    rid = ok(c.get("/api/agent/next"))["request"]["request_id"]
    assert now()["step"] == 1
    ok(c.post("/api/agent/progress", json={"request_id": rid, "step": 2, "note": "3개 봤어요"}))
    assert now()["step"] == 2 and now()["note"] == "3개 봤어요"
    ok(c.post("/api/agent/progress", json={"request_id": rid, "step": 9}), 400)


def test_link_only_posting_gets_its_name_from_the_original(c):
    ready(c)
    pid = ok(c.post("/api/postings", json={"raw": "https://www.example.com/job/7"}))["id"]
    ok(c.post("/api/postings", json={"raw": "https://www.example.com/job/8"}))
    ask(c, "verify", {"open": True}, pid, 422)
    ask(c, "verify", {"open": True, "company": "라마바", "title": "PM", "requirements": ["기획 경험"]}, pid)
    p = next(x for x in ok(c.get("/api/state"))["postings"] if x["id"] == pid)
    assert p["company"] == "라마바" and "link_only" not in p and p["check"] == "live"


def test_pasted_resume_and_text_to_chat(c, tmp_path):
    ok(c.post("/api/upload/text", json={"text": "정책 설계와 화면 기획을 맡았습니다\ntest@example.com 010-1234-5678"}))
    saved = next((tmp_path / "files").iterdir()).read_text("utf-8")
    assert "정책" in saved and "example.com" not in saved and "1234" not in saved
    pid, _ = ready(c)
    ok(c.post("/api/request", json={"type": "link", "posting_id": pid, "text": "복사할 글"}))
    ok(c.post("/api/request", json={"type": "link", "posting_id": pid}))
    assert ok(c.get("/api/agent/next"))["request"]["text"] == "복사할 글"


def test_company_needs_sources_and_is_shared_by_company(c):
    pid, _ = ready(c)
    fact = {"topic": "규모", "kind": "fact", "text": "직원이 300명이에요", "source": "회사 홈페이지", "url": "https://example.com"}
    summary = {"good": "", "worry": "", "ask": "기획팀은 몇 명인가요?"}
    bad = ask(c, "company", {"summary": summary, "items": [{**fact, "url": ""}, {**fact, "kind": "rumor"}]}, pid, 422)
    assert len(bad["problems"]) == 2
    ask(c, "company", {"summary": summary, "items": [fact], "unknown": ["기획 조직"]}, pid)
    ok(c.post("/api/postings", json={"company": "가나다", "title": "PO", "raw": "다른 공고"}))
    assert all(p["about"]["items"][0]["source"] == "회사 홈페이지" for p in ok(c.get("/api/state"))["postings"])
    ok(c.post("/api/reset", json={"sure": True}))
    ready(c)
    assert ok(c.get("/api/state"))["postings"][0]["about"] is None


def test_review_does_three_jobs_in_one_send(c):
    pid, _ = ready(c)
    cmp = {"summary": SUM, "items": [{"requirement": "커머스 기획", "group": "must", "verdict": "unwritten", "gap": "experience"}]}
    firm = {"summary": {"ask": "팀은 몇 명인가요?"}, "items": [{"topic": "규모", "kind": "fact", "text": "300명", "source": "공시", "url": "https://e.com"}]}
    ask(c, "review", {"verify": {"open": True, "requirements": ["커머스 기획"]}, "company": firm}, pid, 400)
    assert ok(c.get("/api/state"))["postings"][0]["check"] == "copy"  # 일부만 저장되지 않는다
    ask(c, "review", {"verify": {"open": True, "requirements": ["커머스 기획"]}, "compare": cmp, "company": firm}, pid)
    p = ok(c.get("/api/state"))["postings"][0]
    assert p["check"] == "live" and p["fit"]["parts"][0]["got"] == 0 and p["about"]
    ask(c, "review", {"verify": {"open": False}}, pid)
    assert ok(c.get("/api/state"))["postings"][0]["check"] == "closed"


def test_checkup_uses_only_what_is_in_the_resume(c):
    pid, career = ready(c)
    top = m.CHECKS["check_resume"]
    good = {"summary": SUM, "scores": [{"name": k, "score": v // 2, "why": "이유"} for k, v in top.items()],
            "items": [{"where": "외부 기관 연동", "problem": "결과가 없어요", "before": career["lines"][0], "question": "무엇이 달라졌나요?"}]}
    ask(c, "check_resume", {**good, "items": [{**good["items"][0], "before": "없는 문장", "after": "40% 감소"}]}, code=422)
    ask(c, "check_resume", {**good, "scores": [{"name": "변화와 결정", "score": 99}]}, code=422)
    ask(c, "check_resume", good)
    assert ok(c.get("/api/state"))["checks"]["check_resume"]["score"] == sum(v // 2 for v in top.values())
    ok(c.post("/api/request", json={"type": "check_portfolio"}), 400)


def test_each_job_gets_its_know_how_and_past_reasons(c):
    pid, _ = ready(c)
    ok(c.post("/api/postings/update", json={"id": pid, "action": "decide", "decision": "제외", "reasons": ["연차가 안 맞아요"]}))
    for kind, word in (("review", "공고 읽는 법"), ("edit", "이력서 쓰는 법"), ("check_resume", "AI가 쓴 티")):
        ok(c.post("/api/request", json={"type": kind, "posting_id": pid}))
        req = ok(c.get("/api/agent/next"))["request"]
        assert word in req["guide"]
        if kind == "review":
            assert req["my_reasons"] == [{"reason": "연차가 안 맞아요", "count": 1}] and req["history"] == []
        ok(c.post("/api/request/cancel", json={"id": req["request_id"]}))


def test_usage_summary_has_counts_but_no_content(c, monkeypatch):
    pid, career = ready(c)
    ok(c.post("/api/postings/update", json={"id": pid, "action": "decide", "decision": "보류"}))
    ok(c.post("/api/usage", json={"name": "copy_blocked"}))
    ok(c.post("/api/usage", json={"name": "아무거나"}), 400)
    text = ok(c.get("/api/usage"))["text"]
    assert "공고 찾기: 1번" in text and "보류 1" in text and "막힘 1" in text and "가장 멀리 간 곳: 결정" in text
    assert not any(w in text for w in ("가나다", "금융", career["title"]))
    ok(c.post("/api/request", json={"type": "link", "text": text}))
    assert ok(c.get("/api/agent/next"))["request"]["text"] == text
    ok(c.post("/api/reset", json={"sure": True}))
    assert "시작만 함" in ok(c.get("/api/usage"))["text"]


def test_hope_counts_only_what_wording_can_fix(c):
    pid, _ = ready(c)
    items = [{"requirement": "금융 서비스 기획 경험", "group": "must", "key": True, "verdict": "unwritten", "gap": "experience"},
             {"requirement": "외부 시스템 연동 정책 설계", "group": "must", "verdict": "unwritten", "gap": "result"}]
    ask(c, "compare", {"summary": SUM, "items": items}, pid)
    p = ok(c.get("/api/state"))["postings"][0]
    assert p["comparison"]["fixable"] == 1 and p["fit"]["potential"] - p["fit"]["score"] in (20, 25)


def test_one_send_brings_postings_with_scores(c):
    ready(c)
    good = {"summary": SUM, "items": [{"requirement": "외부 시스템 연동 정책 설계", "group": "must", "verdict": "partial", "gap": "result", "about_years": True}]}
    a, b = ({**POST, "company": n, "title": "PM", "url": f"https://e.com/{n}"} for n in "가나")
    r = ask(c, "find", {"postings": [{**a, "compare": good}, {**b, "compare": {}}]}, code=422)
    assert all(x.startswith("나 compare.") for x in r["problems"])
    assert len(ok(c.get("/api/state"))["postings"]) == 1  # 고칠 기회를 주는 동안에는 저장하지 않는다
    rid = ok(c.get("/api/agent/next"))["request"]["request_id"]
    ok(c.post("/api/agent/result", json={"request_id": rid, "data": {"final": True, "postings": [{**a, "compare": good}, {**b, "compare": {}}]}}))
    s = ok(c.get("/api/state"))
    got = {p["company"]: p for p in s["postings"]}
    assert got["가"]["fit"]["score"] and "comparison" not in got["나"]
    assert s["daily"]["found_on"] == s["daily"]["date"] and s["daily"]["added"] == 2


def test_daily_numbers(c):
    ready(c)
    ok(c.post("/api/usage", json={"name": "finish", "seconds": 150}))
    ok(c.post("/api/usage", json={"name": "day_good"}))
    text = ok(c.get("/api/usage"))["text"]
    assert "연 날: 1일" in text and "평균 2분 30초" in text and "네 1" in text


def many(names, verdicts):
    out = []
    for n, v in zip(names, verdicts):
        it = {"requirement": "외부 시스템 연동 정책 설계", "group": "must", "verdict": v, "about_years": True}
        out.append({**POST, "company": n, "title": "PM", "url": f"https://e.com/{n}", "compare": {"summary": SUM, "items": [it if v == "met" else {**it, "gap": "experience"}]}})
    return out


def test_only_best_ones_are_shown_and_the_rest_wait(c):
    ready(c)
    ok(c.post("/api/conditions", json={"count": 1}))
    r = ask(c, "find", {"looked": 42, "postings": many("가나다", ["partial", "met", "unwritten"])})
    s = ok(c.get("/api/state"))
    assert r["added"] == 1 and s["daily"]["looked"] == 42
    assert [p["company"] for p in s["postings"]].count("나") == 1 and len(s["postings"]) == 2  # ready의 공고와 1등만
    ask(c, "find", {"postings": []})  # 다음 날 새 공고가 없으면 어제의 2등이 나온다
    assert "가" in [p["company"] for p in ok(c.get("/api/state"))["postings"]]
    ask(c, "find", {"postings": []})  # 맞지 않는 공고로는 채우지 않는다
    assert "다" not in [p["company"] for p in ok(c.get("/api/state"))["postings"]]


def test_companies_to_add_and_exclude(c):
    ready(c)
    ok(c.post("/api/companies", json={"side": "exclude", "names": "나회사, 다회사"}))
    cond = ok(c.post("/api/companies", json={"side": "add", "names": "토스\n새회사\n다회사"}))["conditions"]
    assert cond["exclude"] == ["나회사"] and [a["status"] for a in cond["add"]] == ["ok", "new", "new"]
    r = ask(c, "find", {"postings": many(["(주)나회사", "라회사"], ["met", "met"])})
    assert r["added"] == 1 and any("제외한 회사" in x for x in r["skipped"])
    ask(c, "check_site", {"sites": [{"name": "모르는곳", "status": "ok", "url": "https://x.com"}]}, code=422)
    rid = ok(c.get("/api/agent/next"))["request"]["request_id"]
    sites = [{"name": "새회사", "status": "ok", "url": "https://new.example/jobs"}, {"name": "다회사", "status": "no", "note": "로그인이 필요해요"}]
    ok(c.post("/api/agent/result", json={"request_id": rid, "data": {"sites": sites}}))
    assert [a["status"] for a in ok(c.get("/api/state"))["conditions"]["add"]] == ["ok", "ok", "no"]
    ok(c.post("/api/request", json={"type": "find"}))
    q = ok(c.get("/api/agent/next"))["request"]
    assert [p["name"] for p in q["career_pages"]] == ["토스", "새회사"]


def test_big_seven_uses_their_own_pages(c):
    ready(c)
    ok(c.post("/api/conditions", json={"types": [m.BIG7]}))
    ok(c.post("/api/companies", json={"side": "exclude", "names": "쿠팡"}))
    ok(c.post("/api/request", json={"type": "find"}))
    q = ok(c.get("/api/agent/next"))["request"]
    assert q["sites"] == [] and len(q["career_pages"]) == 6 and "쿠팡" not in [p["name"] for p in q["career_pages"]]


def test_resume_fills_domain_condition(c):
    ask(c, "read_resume", {"jobs": ["PM"], "level": "경력", "years": 7, "domains": ["금융", "없는 분야"], "careers": [CAREER]})
    s = ok(c.get("/api/state"))
    assert s["profile"]["domains"] == ["금융"] and s["conditions"]["domains"] == ["금융"] and s["conditions"]["domain_mode"] == "same"


def test_pasting_a_hidden_or_excluded_one_shows_it(c):
    ready(c)
    ask(c, "find", {"postings": many(["다회사"], ["unwritten"])})
    ok(c.post("/api/companies", json={"side": "exclude", "names": "다회사"}))
    names = lambda: [p["company"] for p in ok(c.get("/api/state"))["postings"]]
    assert "다회사" not in names()
    ok(c.post("/api/postings", json={"company": "다회사", "title": "PM", "raw": "자격 요건 PM 5년"}))
    assert "다회사" in names()


def test_company_basics_need_source_and_keep_order(c):
    pid = ready(c)[0]
    b = lambda n, v, **k: {"name": n, "value": v, "source": "회사 공시", "url": "https://a.example", "date": "2026-03", **k}
    base = {"summary": {"good": "정책까지 정해요"}, "items": []}
    ask(c, "company", {**base, "basics": [b("직원 수", "약 450명", url="")]}, pid=pid, code=422)
    rid = ok(c.get("/api/agent/next"))["request"]["request_id"]
    ok(c.post("/api/agent/result", json={"request_id": rid, "data": {**base, "basics": [b("설립", "2015년"), b("직원 수", "약 450명")]}}))
    got = ok(c.get("/api/state"))["postings"][0]["about"]["basics"]
    assert [x["name"] for x in got] == ["직원 수", "설립"]


def test_returning_user_sees_what_is_left(c):
    ready(c)
    ok(c.post("/api/conditions", json={"count": 1}))
    ask(c, "find", {"looked": 42, "postings": many("가나다", ["met", "partial", "unwritten"])})
    daily = ok(c.get("/api/state"))["daily"]
    assert daily["week_looked"] == 43 and daily["next"] == 1  # ready에서 본 1개를 더한다. 점수가 낮은 공고는 후보로 세지 않는다


def test_edit_time_changes_only_when_career_changes(c):
    ready(c)
    p = ok(c.get("/api/state"))["profile"]
    ok(c.post("/api/profile", json=p))
    p = ok(c.get("/api/state"))["profile"]
    assert p["careers"][0]["edited"] == ""
    p["careers"][0]["result"] = "처리 시간 30% 단축"
    ok(c.post("/api/profile", json=p))
    assert ok(c.get("/api/state"))["profile"]["careers"][0]["edited"]


RESUME = {"jobs": ["PM"], "level": "경력", "years": 7, "careers": [CAREER]}


def bring(c, resume=RESUME, portfolio=None, text='{"site": "리멤버", "portfolio": true}'):
    ok(c.post("/api/request", json={"type": "import_docs", "text": text}))
    q = ok(c.get("/api/agent/next"))["request"]
    data = {"updated": "2026-11-20", "resume": copy.deepcopy(resume), "portfolio": portfolio or {}}
    return q, ok(c.post("/api/agent/result", json={"request_id": q["request_id"], "data": data}))


def test_import_uses_one_site_and_can_bring_portfolio(c):
    ok(c.post("/api/request", json={"type": "import_docs"}), 400)
    q, r = bring(c, portfolio={"name": "포트폴리오.pdf", "text": "1쪽 예약 화면을 고친 이야기 010-1234-5678 " * 5})
    assert q["site"] == "리멤버" and q["portfolio"] is True and "포트폴리오 가져오기" in q["steps"] and "비밀번호" in q["guide"]
    s = ok(c.get("/api/state"))
    assert r["portfolio"] == "ok" and s["files"]["portfolio"] == "포트폴리오.pdf" and s["profile"]["source"]["name"] == "리멤버"
    ok(c.post("/api/request", json={"type": "check_portfolio"}))
    assert "010-1234" not in open(ok(c.get("/api/agent/next"))["request"]["file"], encoding="utf-8").read()


def suggest(c, pid, career):
    before, after = career["lines"][0], career["lines"][0] + "하고 기준을 문서로 정함"
    fix = {"career_id": career["id"], "requirement": POST["requirements"][0], "before": before, "after": after}
    ask(c, "edit", {"resume": [fix]}, pid=pid)
    e = ok(c.get("/api/state"))["postings"][0]["edits"]["items"][0]
    ok(c.post("/api/postings/update", json={"id": pid, "action": "choose", "edit_id": e["id"], "choice": "use"}))
    return e, before, after


def lines_now(c):
    return ok(c.get("/api/state"))["profile"]["careers"][0]["lines"]


def test_suggestion_changes_resume_only_after_user_moved_it(c):
    pid, career = ready(c)
    e, before, after = suggest(c, pid, career)
    move = lambda to: ok(c.post("/api/moved", json={"id": pid, "edit_id": e["id"], "to": to}))
    assert lines_now(c)[0] == before  # 고른 것만으로는 바뀌지 않는다
    move("copy")
    assert lines_now(c)[0] == before
    move("mine")
    assert lines_now(c)[0] == after
    move(None)
    assert lines_now(c)[0] == before


def test_reimport_checks_what_really_moved_and_can_go_back(c):
    pid, career = ready(c)
    e, before, after = suggest(c, pid, career)
    ok(c.post("/api/moved", json={"id": pid, "edit_id": e["id"], "to": "mine"}))
    _, r = bring(c)  # 옮겼다고 했지만 실제 이력서에는 아직 없다
    moved = lambda: ok(c.get("/api/state"))["postings"][0]["edits"]["items"][0]["moved"]
    assert r["again"] and r["left"] == 1 and moved() is None and lines_now(c)[0] == before
    _, r = bring(c, {**RESUME, "careers": [{**CAREER, "lines": [after, *CAREER["lines"][1:]]}]})
    s = ok(c.get("/api/state"))
    assert r["seen"] == 1 and moved() == "seen" and s["profile"]["careers"][0]["id"] == career["id"] and s["profile"]["confirmed"]
    ok(c.post("/api/resume/restore", json={"id": s["old_resumes"][0]["id"]}))
    assert lines_now(c)[0] == before


def test_recompare_after_resume_changed(c):
    ready(c)
    ask(c, "find", {"postings": many(["가회사"], ["partial"])})
    assert ok(c.get("/api/state"))["stale"] == []
    ok(c.post("/api/request", json={"type": "recompare"}), 400)
    p = ok(c.get("/api/state"))["profile"]
    p["careers"][0]["lines"].append("연동 기준을 정하고 문의를 줄임")
    ok(c.post("/api/profile", json=p))
    pid = ok(c.get("/api/state"))["stale"][0]
    better = many(["가회사"], ["met"])[0]["compare"]
    better["items"][0].update(career_id=p["careers"][0]["id"])
    ask(c, "recompare", {"results": []}, code=422)
    q = ok(c.get("/api/agent/next"))["request"]
    assert [x["id"] for x in q["postings"]] == [pid]
    r = ok(c.post("/api/agent/result", json={"request_id": q["request_id"], "data": {"results": [{"posting_id": pid, "compare": better}]}}))
    s = ok(c.get("/api/state"))
    x = next(x for x in s["postings"] if x["id"] == pid)
    assert r["up"] == 1 and x["fit"]["score"] > x["was"] and s["stale"] == []


def test_user_chooses_what_matters(c):
    items = [item("unwritten", True)] + [item("met")] * 2
    assert [x["max"] for x in fit_of(items, info=HOME)["parts"]] == [60, 20, 10, 10]
    flat = fit_of(items, info=HOME, cond={"rank": {k: "보통" for k in m.RANK}})
    assert [x["max"] for x in flat["parts"]] == [25] * 4 and flat["score"] <= 55
    assert fit_of(items, info=HOME, cond={"rank": {**m.RANK, "need": "낮음", "domain": "높음"}})["score"] > 55
    cond = ok(c.post("/api/conditions", json={"rank": {"domain": "높음", "years": "아주 높음"}}))["conditions"]
    assert cond["rank"] == {**m.RANK, "domain": "높음"}


def test_feedback_is_kept_and_shown_before_sending(c):
    r = ok(c.post("/api/feedback", json={"kind": "불편한 점이 있어요", "text": "버튼이 안 보여요 010-1234-5678", "screen": "오늘"}))
    assert "버튼이 안 보여요" in r["text"] and "010" not in r["text"] and r["url"] == ""


def test_setup_can_turn_import_off(c, monkeypatch, tmp_path):
    (tmp_path / "config.json").write_text('{"import_sites": ["리멤버", "없는 곳"]}', "utf-8")
    monkeypatch.setattr(m, "HERE", tmp_path)
    assert m.config() == {"import_sites": ["리멤버"], "feedback_url": "", "can_apply": False}


def test_recompare_leaves_untouched_requirements_alone(c):
    pid, career = ready(c)
    base = {"group": "must", "gap": None}
    a, b = POST["requirements"]
    other = {**CAREER, "title": "예약 화면", "period": "2020", "lines": ["예약 화면을 고침"]}
    p = ok(c.get("/api/state"))["profile"]
    p["careers"].append(other)
    ok(c.post("/api/profile", json=p))
    one, two = ok(c.get("/api/state"))["profile"]["careers"]
    ask(c, "compare", {"summary": SUM, "items": [{**base, "requirement": a, "verdict": "met", "career_id": two["id"]}, {**base, "requirement": b, "verdict": "partial", "gap": "result", "career_id": one["id"]}]}, pid=pid)
    p = ok(c.get("/api/state"))["profile"]
    p["careers"][0]["result"] = "문의 감소"
    ok(c.post("/api/profile", json=p))
    worse = {**base, "requirement": a, "verdict": "partial", "gap": "result", "career_id": two["id"]}  # 고치지 않은 경력의 판정을 흔든다
    better = {**base, "requirement": b, "verdict": "met", "career_id": one["id"]}
    ask(c, "recompare", {"results": [{"posting_id": pid, "compare": {"summary": SUM, "items": [worse, better]}}]})
    assert [i["verdict"] for i in ok(c.get("/api/state"))["postings"][0]["comparison"]["items"]] == ["met", "met"]


def test_first_visit_needs_only_one_send(c):
    look = {"seen": "연동을 오래 맡은 기획자로 보여요", "strong": "외부 기관과 일한 경험이 분명해요", "weak": "무엇을 정했는지 안 보여요"}
    line = "외부 기관 연동 정책 설계 업무를 담당함"
    fix = {"before": line, "after": "외부 기관 연동 정책을 직접 설계"}
    ok(c.post("/api/conditions", json={"domain_mode": "new", "domains": ["금융"]}))
    _, r = bring(c, {**RESUME, "domains": ["여행"], "look": {**look, "fix": fix}}, text='{"site": "원티드", "auto": true}')
    s = ok(c.get("/api/state"))
    assert r["next"] and s["profile"]["look"]["fix"]["after"] == fix["after"] and s["waiting"][0]["auto"]
    assert s["conditions"]["domains"] == ["금융"]  # 옮기고 싶은 분야를 이력서가 덮어쓰지 않는다
    q = ok(c.get("/api/agent/next"))["request"]
    assert q["type"] == "find" and q["profile"]["careers"]
    ok(c.post("/api/agent/result", json={"request_id": q["request_id"], "data": {"final": True, "looked": 9, "postings": [POST]}}))
    ok(c.post("/api/profile", json=s["profile"]))
    s = ok(c.get("/api/state"))
    assert s["postings"] and s["profile"]["look"] and not s["waiting"]
    _, r = bring(c, text='{"site": "원티드", "auto": true}')  # 다시 가져올 때는 공고를 찾지 않는다
    assert "next" not in r


def test_first_look_drops_made_up_numbers(c):
    p = {"careers": [{"title": "예약", "period": "", "result": "", "team": False, "lines": ["예약 화면을 고침"]}]}
    look = {"seen": "예약을 맡은 기획자예요", "strong": "화면을 고친 일이 보여요", "weak": "결과가 안 보여요", "fix": {"before": "예약 화면을 고침", "after": "예약률 30% 상승"}}
    assert "fix" not in m.clean_look(p, look)
    assert m.clean_look(p, {**look, "strong": "합격할 만해요"}) is None


def test_apply_stops_before_submit_until_user_checks(c, monkeypatch):
    monkeypatch.setattr(m, "config", lambda: {"import_sites": ["원티드"], "feedback_url": "", "can_apply": True})
    pid, _ = ready(c)
    up = lambda code=200, **k: ok(c.post("/api/postings/update", json={"id": pid, **k}), code)
    post = lambda: ok(c.get("/api/state"))["postings"][0]
    up(action="decide", decision="지원")
    ok(c.post("/api/request", json={"type": "submit", "posting_id": pid}), 409)  # 채우지 않고 제출할 수 없다
    form = {"site": "원티드", "resume": "12월 이력서", "filled": [{"name": "연락처", "value": "010-1234-5678"}],
            "ask": [{"question": "희망 연봉"}, {"question": "추천인", "required": False}], "agree": [{"text": "개인정보 동의"}]}
    r = ok(c.post("/api/request", json={"type": "apply", "posting_id": pid}))["id"]
    ok(c.post("/api/agent/result", json={"request_id": r, "data": {**form, "submitted": True}}), 400)
    ok(c.post("/api/agent/result", json={"request_id": r, "data": form}))
    a = post()["apply"]
    assert a["filled"][0]["value"] == "채웠어요" and not a["agree"][0]["ok"] and not post().get("applied_at")
    up(action="apply_answer", i=0, answer="면접에서 이야기할게요")
    ok(c.post("/api/request", json={"type": "submit", "posting_id": pid}), 409)  # 동의가 남았다
    up(action="apply_agree", ok=True)
    ask(c, "submit", {"submitted": None, "note": "화면이 멈춤"}, pid)
    assert post()["apply"]["status"] == "unsure" and not post().get("applied_at")
    ok(c.post("/api/request", json={"type": "submit", "posting_id": pid}), 409)  # 모르면 다시 제출하지 않는다
    up(action="apply_back")
    ask(c, "apply", {**form, "agree": [], "ask": [{"question": "희망 연봉"}]}, pid)
    assert not post()["apply"]["ask"][0]["answer"]  # 되돌리면 그 공고의 답은 지운다
    up(action="apply_answer", i=0, answer="협의")
    ask(c, "submit", {"submitted": True, "proof": "완료 화면"}, pid)
    assert post()["applied_at"] and post()["result"] == "기다리는 중"
    ok(c.post("/api/request", json={"type": "apply", "posting_id": pid}), 409)


def test_rejected_reason_is_used_next_time(c):
    pid, _ = ready(c)
    for k in ({"action": "applied"}, {"action": "result", "result": "서류 탈락", "note": "분야 경험이 부족했어요"}):
        ok(c.post("/api/postings/update", json={"id": pid, **k}))
    ok(c.post("/api/request", json={"type": "find"}))
    assert ok(c.get("/api/agent/next"))["request"]["my_reasons"][0]["reason"] == "분야 경험이 부족했어요"


def test_interest_in_a_coming_feature_is_counted(c):
    for k in ("mock_open", "mock_yes"):
        ok(c.post("/api/usage", json={"name": k}))
    assert "모의면접: 눌러 봄 1, 쓰고 싶음 1, 없어도 됨 0" in ok(c.get("/api/usage"))["text"]


def example(name):
    """안내서에 적힌 보낼 내용 예시. 피클은 이것을 보고 만들기 때문에 앱이 받는 모양과 같아야 한다."""
    import json, re
    t = (Path(m.__file__).parent / "guides" / f"{name}.md").read_text("utf-8")
    return json.loads(re.findall(r"```json\n(.*?)```", t, re.S)[-1])


def test_examples_in_guides_are_accepted(c, monkeypatch):
    """안내서의 예시를 그대로 보내도 칸 이름과 모양 때문에 막히지 않는다."""
    monkeypatch.setattr(m, "config", lambda: {"import_sites": ["리멤버"], "feedback_url": "", "can_apply": True})
    imp = example("import_docs")
    imp["resume"] = example("read_resume")
    imp["resume"]["careers"][0]["title"] = CAREER["title"]
    line = imp["resume"]["careers"][0]["lines"][0]
    imp["resume"]["look"]["fix"]["before"] = line
    imp["portfolio"]["text"] *= 5
    ask_text = '{"site": "리멤버", "portfolio": true, "auto": true}'
    ok(c.post("/api/request", json={"type": "import_docs", "text": ask_text}))
    got = ok(c.get("/api/agent/next"))
    assert list(got["request"])[:4] == ["request_id", "type", "rules", "guide"] and got["end"]
    r = ok(c.post("/api/agent/result", json={"request_id": got["request"]["request_id"], "data": imp}))
    assert r["next"] and r["portfolio"] == "ok"
    s = ok(c.get("/api/state"))["profile"]
    assert s["look"]["seen"]
    ok(c.post("/api/profile", json=s))
    cid = s["careers"][0]["id"]
    comp = example("compare")
    comp["items"][0]["career_id"] = None
    p = {**example("find")["postings"][0], "company": "가나다", "title": "기획자", "url": "https://example.com/1", "deadline": "", "compare": comp,
         "requirements": [i["requirement"] for i in comp["items"]]}
    q = ok(c.get("/api/agent/next"))["request"]
    assert q["type"] == "find" and "다섯 눈" in q["guide"] and "공고 읽는 법" in q["guide"]
    f = {**example("find"), "postings": [p], "missed": ["원티드", "없는 곳"]}
    ok(c.post("/api/agent/result", json={"request_id": q["request_id"], "data": f}))
    s = ok(c.get("/api/state"))
    assert s["daily"]["missed"] == ["원티드"]
    pid, req = s["postings"][0]["id"], p["requirements"][0]
    ask(c, "review", {"verify": {**example("verify"), "deadline": ""}, "compare": comp, "company": example("company")}, pid)
    ed = example("edit")
    ed["resume"][0].update(career_id=cid, before=line, requirement=req)
    ed["portfolio"][0].update(before="지금", after="바꿈", requirement=req)
    ask(c, "edit", ed, pid)
    ask(c, "apply", example("apply"), pid)
    a = ok(c.get("/api/state"))["postings"][0]["apply"]
    assert a["resume"] and a["ask"][0]["required"] and a["agree"][0]["text"]
    for k in ("check_resume", "check_portfolio"):
        d = example(k)
        if k == "check_portfolio":
            d["readers"] = [{**d["readers"][0], "name": n} for n in m.PF_READERS]
            d["items"][0].pop("basis")
        d["summary"] = SUM
        d["scores"] = [{"name": n, "score": top // 2, "why": "이유"} for n, top in m.CHECKS[k].items() if n != "화면이 간결함"]
        assert example(k)["scores"][0]["name"] in m.CHECKS[k]
        d["items"][0].update(problem="문제", before=line, after="고친 문장")
        ask(c, k, d)
    ok(c.post("/api/companies", json={"side": "add", "names": "라마바"}))
    d = example("check_site")
    d["sites"][0].update(name="라마바", url="https://example.com/jobs")
    ask(c, "check_site", d)


def test_answer_from_last_application_is_reused(c, monkeypatch):
    monkeypatch.setattr(m, "config", lambda: {"import_sites": [], "feedback_url": "", "can_apply": True})
    pid, _ = ready(c)
    other = ok(c.post("/api/postings", json={**POST, "company": "다른 곳", "url": "https://example.com/2", "raw": "글"}))["id"]
    form = {"site": "원티드", "resume": "이력서", "ask": [{"question": "희망 연봉은?"}]}
    ask(c, "apply", form, pid)
    ok(c.post("/api/postings/update", json={"id": pid, "action": "apply_answer", "i": 0, "answer": "협의"}))
    ask(c, "apply", form, other)
    q = next(p for p in ok(c.get("/api/state"))["postings"] if p["id"] == other)["apply"]["ask"][0]
    assert q["answer"] == "협의" and q["again"]


def test_every_button_has_a_message_and_a_guide():
    """화면의 버튼마다 피클에게 보낼 말, 안내서, 결과를 받는 함수가 모두 있다."""
    import re
    from urllib.parse import unquote
    html = (Path(m.__file__).parent / "index.html").read_text("utf-8")
    links = dict(re.findall(r'data-ask="(\w+)" href="prompt:([^"]+)"', html))
    assert set(links) == m.TYPES
    assert set(re.findall(r'ask:\["(\w+)"', html)) <= m.TYPES
    for k, v in links.items():
        assert "GET api/agent/next" in unquote(v) and m.guide(k) and callable(getattr(m, "result_" + k))


def folio(**k):
    d = example("check_portfolio")
    d["readers"] = [{**d["readers"][0], "name": n} for n in m.PF_READERS]
    d["scores"] = [{"name": n, "score": top // 2, "why": "이유"} for n, top in m.CHECKS["check_portfolio"].items()]
    return {**d, **k}


def test_portfolio_analysis_only_for_uploaders_and_keeps_its_rules(c):
    ready(c)
    ok(c.post("/api/request", json={"type": "check_portfolio"}), 400)  # 올리지 않으면 쓸 수 없다
    put = lambda: ok(c.post("/api/upload", data={"kind": "portfolio", "file": (io.BytesIO(b"%PDF-1.4 x"), "p.pdf")}))
    put()
    ok(c.post("/api/request", json={"type": "check_portfolio"}))
    q = ok(c.get("/api/agent/next"))["request"]
    assert q["can_see"] and q["readers"] == m.PF_READERS and "이야기의 연결" in q["guide"]
    send = lambda d, code=200: ok(c.post("/api/agent/result", json={"request_id": q["request_id"], "data": d}), code)
    high = [{**x, "score": 20} if x["name"] == "목적과 내 역할" else x for x in folio()["scores"]]
    assert "13점" in str(send(folio(scores=high), 422)["problems"])  # 끊긴 고리가 있는데 높은 점수
    assert "합격" in str(send(folio(seen="합격할 기획자로 보여요"), 422)["problems"])
    bad = {**folio()["items"][0], "basis": ""}
    assert "basis" in str(send(folio(items=[bad]), 422)["problems"])  # 근거 없는 숫자
    assert "readers" in str(send(folio(readers=[]), 422)["problems"])
    send(folio())
    s = ok(c.get("/api/state"))
    one = s["checks"]["check_portfolio"]
    assert not s["portfolio_new"] and one["score"] == 49 and one["last"] is None
    ok(c.post("/api/moved", json={"check": "check_portfolio", "edit_id": one["items"][0]["id"], "to": "copy"}))
    put()
    assert ok(c.get("/api/state"))["portfolio_new"]
    ok(c.post("/api/request", json={"type": "check_portfolio"}))
    q = ok(c.get("/api/agent/next"))["request"]
    assert q["last_items"][0]["id"] == one["items"][0]["id"]
    send(folio(resolved=[one["items"][0]["id"], "없는 것"]))
    assert ok(c.get("/api/state"))["checks"]["check_portfolio"]["last"] == {"score": 49, "at": one["at"], "items": 1, "fixed": 1}


def test_text_only_portfolio_is_not_judged_by_looks(c):
    bring(c, portfolio={"name": "p", "text": "예약 화면을 고친 이야기 " * 10})
    ok(c.post("/api/profile", json=ok(c.get("/api/state"))["profile"]))
    d = folio()
    d["scores"] = [x for x in d["scores"] if x["name"] != "화면이 간결함"]
    ask(c, "check_portfolio", d)
    got = ok(c.get("/api/state"))["checks"]["check_portfolio"]
    assert not got["can_see"] and got["score"] == round(100 * 44 / 90)
