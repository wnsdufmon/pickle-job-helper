# 지금도 모집 중인지 확인하기

`posting.url`의 **지금 올라와 있는 실제 페이지**를 브라우저로 연다. 저장된 사본으로 대신하지 않는다.

## 보낼 내용
```json
{"open": true, "tasks": [], "requirements": [], "preferred": [], "years": "", "deadline": "", "changed": "마감일이 1월 10일로 바뀜"}
```

- `open`: 모집 중이면 true, 마감이면 false, 알 수 없으면 null.
- 주요 업무, 자격 요건, 우대 사항은 요약하지 말고 원문 문장 그대로 넣는다.
- `changed`: 저장된 내용과 달라진 점을 한 줄로 쓴다. 없으면 비워 둔다.
- 로그인이나 사람 확인에 막히면 우회하지 말고 `{"open": null, "blocked": true, "note": "로그인이 필요함"}`을 보낸다.
- `posting.link_only`가 true면 사용자가 링크만 넣은 공고다. 원문에서 `company`와 `title`도 읽어 함께 보낸다.
