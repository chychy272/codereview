# issue-review

Crucible 리뷰 한 건을 받아, 연결된 Jira 이슈와 코드 이력을 대조해 리뷰 코멘트
초안을 만드는 도구. 1주차 범위는 **수집 스크립트와 리뷰 기준 문서**까지다.
검증 패스와 Crucible 게시는 2주차에 붙인다.

자세한 설치 절차와 막히기 쉬운 곳은 **`SETUP.md`** 를 본다.

## 설치

```
cp .env.example .env     # 값을 채운다
pip install -r requirements.txt   # 선택. 없어도 돌아간다
python3 check.py         # 연결 확인
```

`check.py` 는 .env, Jira, Crucible, SVN, 전용 작업 사본, 출력 폴더를 각각
확인하고 실패한 것만 다음에 뭘 보면 되는지 알려준다.

`.env` 는 커밋하지 않는다. `svn:ignore` 또는 `.gitignore` 에 넣어 둘 것.

### 리뷰 전용 작업 사본

`REVIEW_WC` 는 **평소 작업하는 사본과 반드시 다른 경로**여야 한다.
스크립트가 거기에 `svn up -r` 을 걸기 때문이다. 처음 한 번은 자동으로
checkout 한다.

```
python3 collect/svn.py --sync HEAD
```

커밋되지 않은 변경이 있으면 스크립트가 멈춘다. 작업 사본을 잘못 가리키는
사고를 막기 위한 것이다.

## 사용

```
# 내가 리뷰어로 들어가 있는 리뷰 목록
python3 collect/crucible.py --list

# 리뷰 한 건 수집
python3 collect/run_all.py CR-1234

# Crucible 리뷰가 아직 없을 때 revision 으로 직접
python3 collect/run_all.py --label manual --revs 54531,54571 --issue GS-13526
```

수집이 끝나면 **이 폴더 안의** `review-output/CR-1234/context.md` 가 만들어진다.
숨김 폴더가 아니라 탐색기에서 그냥 열린다. 그 다음 Claude Code 에서:

```
claude
> /issue-review CR-1234
```

## Slack 알림

리뷰 초안을 **사람이 확인한 뒤** 팀 채널에 요약을 보낸다. Crucible 에는
아무것도 올리지 않는다.

```
python3 notify_slack.py CR-1234 --dry-run   # 보낼 메시지만 확인
python3 notify_slack.py CR-1234             # 보낸다
```

보내는 내용은 지적 건수(등급별), summary 첫 문단, 등급 순 주요 지적 5건
(`--top` 으로 조절), Crucible·Jira 링크다. `confidence: low` 지적은 빠진다.

### 웹훅 만들기 (처음 한 번)

1. https://api.slack.com/apps → **Create New App** → From scratch, 워크스페이스 선택
2. **Incoming Webhooks** 를 켜고 **Add New Webhook to Workspace** → 받을 채널 선택
   (워크스페이스에서 앱 설치에 승인이 필요하면 여기서 관리자 승인 요청이 나간다)
3. 나온 `https://hooks.slack.com/services/...` 주소를 `.env` 의 `SLACK_WEBHOOK_URL` 에 넣는다

웹훅은 만들 때 고른 채널 한 곳에만 보낸다. 채널을 바꾸려면 웹훅을 새로 만든다.

## 디렉터리

```
check.py             연결 확인. 막히면 여기부터
collect/
  common.py          설정·HTTP·캐시·경로
  crucible.py        리뷰 메타, reviewItem·revision, 기존 코멘트
  jira.py            이슈 본문과 부모·하위·연결 이슈
  svn.py             revision 별 log·diff, 파일 이력, 전용 작업 사본
  build_context.py   수집 결과 → context.md
  run_all.py         위 넷을 순서대로
notify_slack.py      리뷰 요약을 Slack 으로 보낸다
.claude/
  commands/issue-review.md
  skills/issue-review/
    SKILL.md                  리뷰 기준. 팀이 고쳐 가며 쓰는 파일
    checklist-issue-body.md
    checklist-code.md
    output-schema.json
notes/               모듈별 과거 교훈 (사람이 한 줄씩 추가)
review-output/       리뷰별 수집 결과 (커밋하지 않음)
```

## 1주차에 할 일

1. `.env` 를 채우고 `collect/crucible.py --list` 가 도는지 확인
2. 지난 리뷰 몇 건에 `run_all.py` 를 돌려 `context.md` 가 쓸 만한지 본다
3. `/issue-review` 로 리뷰를 만들어 **사람이 쓴 리뷰와 비교**한다
4. 어긋나는 부분을 `SKILL.md` 와 두 점검표에 반영한다
5. 같은 리뷰를 Opus 와 Sonnet 으로 각각 돌려 건당 실비를 잰다

## 주의

- Crucible REST 엔드포인트는 버전마다 다르다. 사내 서버의
  `<CRUCIBLE_URL>/rest-service/` 에서 WADL 로 한 번 확인할 것.
  `collect/crucible.py` 의 `flatten_revisions` 는 응답 모양에 따라 손봐야 할 수 있다.
- Jira Cloud 의 `description` 은 ADF(JSON)다. `expand=renderedFields` 로 HTML 을
  받아 마크다운으로 바꾼다. `html2text` 가 있으면 표가 더 잘 나온다.
- 작업 사본의 파일은 읽기 전용으로 쓴다. skill 에도 같은 지시가 들어 있다.
