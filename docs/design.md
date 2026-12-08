# 이슈·코드 리뷰 AI — 설계

Crucible 리뷰가 생기면 연결된 Jira 이슈와 SVN 코드 이력을 대조해 리뷰 코멘트를 남기는 파이프라인 설계.

## 1. 왜 하는가

리뷰어를 대체하는 것이 아니라, 리뷰할 때마다 반복되는 대조 작업을 자동으로 끝내 두는 것이 목표다.

**확인하는 것**

1. 이슈 본문에 정의된 요구사항이 코드에 실제로 반영됐는지
2. 커밋 메시지가 해당 revision의 실제 변경과 맞는지
3. 이슈 본문 자체에 빠진 내용·오타·양식 위반이 있는지 (Test Case 누락, 배포 영향 누락 등)

**하지 않는 것**

- 설계가 옳은지에 대한 판단 — 도메인 맥락이 필요해 사람이 본다
- 리뷰 승인·반려 — AI는 코멘트만 남기고 상태는 바꾸지 않는다
- 코드 수정·커밋 — 읽기만 한다
- 테스트 장비에서의 동작 확인 — 실측은 QA 몫. 코드와 이슈 본문만 본다

**성공 기준**: 게시된 지적 중 개발자가 "맞다"고 받아들인 비율 70% 이상, 명백한 오탐 0건. 지적 건수보다 오탐률을 먼저 본다.

## 2. 결정 사항

| 항목 | 결정 |
| --- | --- |
| 대상 범위 | 팀 프로젝트 리뷰 + 본인이 리뷰어인 리뷰. 주 6–7건 가정 |
| 테스트 장비 | 범위에서 제외. 동작 검증은 QA |
| 코멘트 계정 | 개인 토큰으로 시작. 서명 줄로 AI 코멘트 구분. 범위를 넓힐 때 봇 계정 재검토 |
| P1–P5 기준 | 4.4 초안대로 시작하고 돌려 보면서 조정 |
| draft 검토 | 초기에는 전부 사람이 확인. 두 주 연속 지운 코멘트가 없으면 P4·P5부터 자동 게시 |
| 비용 | 건당 $5 목표 / $10 하드 상한. 전용 Console workspace + 월 예산 상한으로 분리 집계 |
| SVN 사본 | 작업용과 별도 경로에 리뷰 전용 checkout |
| 모델 학습 | fine-tuning 쓰지 않음. 필요한 이력을 미리 정리해 두고 읽게 함 |

## 3. 전체 구조

트리거 → 수집 → 분석 → 검증 → 게시 5단계. 수집과 게시는 스크립트, 판단이 필요한 분석·검증만 모델(Claude Code headless)이 돈다. 단계 사이는 전부 파일로 주고받아 한 단계만 따로 돌리거나, 수집 결과는 그대로 두고 리뷰 기준만 고쳐 다시 돌릴 수 있다.

| 단계 | 담당 | 하는 일 | 산출 |
| --- | --- | --- | --- |
| 1. 실행 | 개발자 | `/issue-review CR-1234` 또는 `--revs <r1,r2> --issue <KEY>` | — |
| 2. 수집 | 스크립트 | Crucible·Jira·SVN에서 리뷰 자료를 받아 파일로 정리 | `context.md` 외 |
| 3. 분석 | 모델 (Opus) | 요구사항 대조 → 커밋 메시지 대조 → 이슈 본문 점검 | `findings.json` |
| 4. 검증 | 모델 (Sonnet, 병렬) | 지적마다 결론 없이 반증을 찾게 함 | 판정 |
| 5. 게시 | 스크립트 | 통과한 항목만 Crucible에 draft로 | 코멘트 |

## 4. 단계별 설계

### 4.1 실행 진입점

- 개발자 PC에서 직접 실행으로 시작. 자동 트리거는 리뷰 품질이 정해진 뒤에 붙인다.
- `.claude/commands/issue-review.md` 슬래시 명령이 수집 스크립트를 돌리고, 산출 파일을 읽어 리뷰 skill대로 분석한다.
- Crucible 리뷰가 없어도 revision 범위를 직접 지정해 돌릴 수 있다.

| 전제 조건 | 내용 |
| --- | --- |
| 리뷰 전용 SVN 사본 | 작업 사본과 분리된 경로에 전용 checkout (예: `~/.issue-review/wc`) |
| 환경 변수 | `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `CRUCIBLE_URL`, `CRUCIBLE_TOKEN`, `SVN_REPO_URL`, `REVIEW_WC` |
| 캐시 | `~/.issue-review/cache` (Jira 이슈, svn log) |

**자동화로 가는 경로**: 스크립트는 그대로, 호출만 바꾼다. 서버 cron으로 5분마다 Crucible 리뷰 목록을 폴링하고 처리한 리뷰 ID를 파일에 쌓아 중복을 막는다 (Crucible은 웹훅이 약함). 이때 실행 위치는 빌드 서버로, 토큰은 봇 계정으로 바꾼다.

### 4.2 자료 수집

수집은 전부 스크립트가 한다. 모델에게 시키면 호출이 예측 불가능하게 늘고 비용이 뛴다.

| 소스 | 방식 | 가져오는 것 |
| --- | --- | --- |
| Crucible | REST + 개인 토큰. `GET /{id}/details`, `GET /{id}/reviewitems` | reviewItem·revision, 파일 경로, 변경 전·후, 기존 코멘트 |
| Jira Cloud | REST v3 + Basic(이메일:API 토큰) | 본문, 부모·하위 이슈, 연결 이슈, 댓글, 상태 |
| SVN 저장소 URL | `svn log -v <url>/<path>` | 수정된 파일의 과거 이력 (작업 사본 불필요) |
| 리뷰 전용 사본 | 별도 경로 checkout + `svn up -r` | 리뷰 밖 코드 grep |

- **리뷰 범위 안의 diff는 Crucible REST만으로 충분하다.** 작업 사본이 필요한 유일한 이유는 리뷰 밖 코드 grep이다 (호출처, 같은 조건이 다른 모듈에도 있는지, 리뷰에 없는 파일 영향).
- **쓰던 작업 사본은 쓰지 않는다.** 수정 중 파일이 섞여 있어 `svn up -r` 시 작업이 꼬이고, AI가 커밋 안 된 코드를 리뷰 대상으로 착각한다. 디스크가 부담되면 `svn co --depth`로 필요한 모듈만 받는다.
- **Jira Cloud 주의점**: v3는 `description`을 ADF JSON으로 준다. `expand=renderedFields`로 HTML을 받아 마크다운으로 변환한다 (표 유지). 연결 이슈(`parent`, `subtasks`, `issuelinks`)는 반드시 함께 받는다.

산출 파일 레이아웃 (예시):

```
.issue-review/CR-1234/
  review.json            Crucible 리뷰 메타와 revision 목록
  issues/
    PROJ-100.md          리뷰 대상 이슈 본문 (마크다운 변환)
    PROJ-100.json        원본 필드 (상태, 담당자, 링크)
    PROJ-90.md           부모 이슈
    linked/PROJ-95.md    연결 이슈
  revisions/
    r1001.log            커밋 메시지 + 변경 파일 목록
    r1001.diff           해당 revision의 diff
  history/
    SomeDao.java.log     이 파일을 건든 최근 30개 커밋
  context.md             파일 목록과 읽는 순서 안내 (모델 진입점)
```

### 4.3 분석

리뷰 대상 revision으로 맞춘 전용 사본에서 Claude Code를 headless로 돌린다.

```
svn up -r <rev> ~/.issue-review/wc

claude -p "$(cat .issue-review/CR-1234/context.md)" \
  --output-format json \
  --max-turns 25 \
  --allowedTools "Read,Grep,Glob,Bash(svn log:*),Bash(svn diff:*)" \
  > .issue-review/CR-1234/findings.json
```

세 패스로 나누고 순서를 지킨다. 체크리스트를 먼저 만들지 않으면 모델이 눈에 띄는 것만 지적하고 "요구사항이 반영됐는가"에는 답하지 못한다.

1. **요구사항 대조** — 이슈 본문에서 검증 가능한 요구사항을 체크리스트로 뽑고, 항목마다 근거 위치(파일:줄)를 찾아 반영/미반영/확인 불가 표시. 근거를 못 찾으면 "없다"가 아니라 "확인 못 함"
2. **커밋 메시지 대조** — revision별 메시지와 diff를 나란히 놓고 메시지에 없는 변경·동작 변화 확인
3. **이슈 본문 점검** — 코드에만 있는 동작, 빠진 Test Case, 배포 영향 누락, 양식 위반, 오타

**도구 제한**: Edit·Write는 주지 않는다. Bash는 조회 명령만 허용 목록으로 연다.

### 4.4 리뷰 기준 skill

`.claude/skills/issue-review/SKILL.md`에 둔다. 팀 기준이 바뀌면 스크립트가 아니라 이 문서만 고친다. 리뷰 품질은 대부분 여기서 결정된다.

| 등급 | 기준 | 기대하는 조치 |
| --- | --- | --- |
| P1 | 데이터 유실, 보안 결함, 기능 미동작 | 배포 중단 |
| P2 | 이슈 요구사항 미반영, 예외·종료 경로 누락, 구버전 호환 깨짐 | 이번 빌드 전 수정 |
| P3 | 사용자가 알아차리는 동작 변화인데 문서화 안 됨 | 다음 빌드 전 수정 또는 본문 보완 |
| P4 | 이슈 본문 설명 부족, Test Case 누락, 계약 불명확 | 본문 보완 |
| P5 | 오타, 표기, 커밋 메시지 정리, 팀 관례 | 참고 (선택) |

**이슈 본문 점검표**

- Why / What / How / Test Case / Deployment 절이 모두 있는가
- 하위 작업이면 첫 줄에 부모 이슈 링크가 있는가
- 머리글 레벨이 절마다 일관되는가
- Test Case가 변경된 동작을 전부 덮는가 (특히 실패·종료 경로)
- Deployment가 N/A라면 정말 N/A인가. 짝 이슈가 있으면 같은 빌드 조건을 적었는가
- 본문 용어가 코드의 실제 키·명령 이름과 일치하는가

**코드 점검 항목**

- 이슈 체크리스트의 각 요구사항에 대응하는 코드 위치
- 종료 경로가 여럿이면 전부 같은 처리를 받는가 (삭제, 만료, 사용자 중단)
- 업그레이드 전 데이터와 구버전 클라이언트가 그대로 동작하는가
- 조회 실패·빈 결과의 기본값이 본문 정의와 같은가
- DB 원본을 유지해야 한다면 저장 경로에서 실제로 건드리지 않는가

**출력 작성 규칙**

- 첫 문단에서 확인한 것과 확인하지 못한 것을 갈라 쓴다
- 모든 지적에 근거(파일명:줄 또는 revision)를 붙인다
- 추측은 추측이라고 쓴다
- 칭찬·요약 문장은 넣지 않는다
- 마지막에 서명 줄을 넣는다

### 4.5 출력 스키마

```json
{
  "review_id": "CR-1234",
  "issue_key": "PROJ-100",
  "revisions": [1001, 1002],
  "verified": ["..."],
  "not_verified": ["..."],
  "summary": "...",
  "line_comments": [
    {
      "priority": "P3",
      "file": "src/main/java/.../SomeDao.java",
      "file_revision": 1002,
      "line": 328,
      "line_range": [328, 336],
      "body": "...",
      "evidence": "SomeDao.java:328-336",
      "confidence": "high"
    }
  ],
  "issue_comments": [
    { "priority": "P4", "target": "issue_body", "section": "How", "body": "..." }
  ],
  "cost": { "model": "...", "tokens": 0, "usd": 0 }
}
```

- `verified` / `not_verified`를 분리해야 첫 문단을 기계적으로 조립할 수 있다
- `file_revision`은 Crucible 라인 코멘트에 필수
- `confidence: low`는 게시하지 않고 로그에만 남긴다
- `cost`는 `claude -p --output-format json`의 usage에서 나온다

### 4.6 검증 패스

지적마다 별도 서브에이전트가 반박해 보게 한다. 핵심은 **원래 결론을 주지 않는 것**이다. 주장과 근거 위치만 주고 코드를 직접 읽어 반증을 찾게 한다.

```
주장: "<지적 내용>"
근거: <파일:줄>, <이슈 키> 본문

확인할 것:
  1. 해당 코드가 정말 그 동작을 하는가
  2. 이슈 본문에 정말 없는가 (다른 절에 다른 표현으로 있을 수 있음)
  3. 부모·연결 이슈에 이미 정의돼 있지 않은가
  4. 기존 리뷰 코멘트에 이미 나온 지적이 아닌가

판정: CONFIRMED | PLAUSIBLE | REJECTED + 근거
```

| 판정 | 처리 |
| --- | --- |
| CONFIRMED | 그대로 게시 |
| PLAUSIBLE | 게시하되 "확인 부탁드립니다" 톤으로 |
| REJECTED | 게시하지 않고 로그에만 |

판단보다 대조 작업에 가까워 Sonnet으로 병렬 실행한다.

### 4.7 게시

- 검증을 통과한 항목만 올린다. 초기에는 전부 draft로 저장하고 사람이 확인한 뒤 공개한다.
- 지운 코멘트와 이유가 리뷰 skill을 고치는 재료가 된다.

| 종류 | 엔드포인트 | 내용 |
| --- | --- | --- |
| 전체 코멘트 | `POST /rest-service/reviews-v1/{id}/comments` | 확인·미확인 요약, 이슈 본문·커밋 메시지 지적 |
| 라인 코멘트 | `POST /rest-service/reviews-v1/{id}/reviewitems/{riId}/comments` | 코드 지적 |
| 일괄 공개 | `POST /rest-service/reviews-v1/{id}/publish` | draft 공개 |

엔드포인트는 Crucible 2.4.1 WADL 기준이며 사용하는 서버 버전에서 재확인이 필요하다.

- 게시 순서: 라인 코멘트 → 전체 코멘트(라인 코멘트를 가리킴) → 서명 줄
- 검증 통과 항목이 없으면 아무것도 올리지 않고 실행 로그에만 남긴다.

```
― 이 코멘트는 Claude(AI) 리뷰를 통해 작성되었습니다.
   (model: ... · tokens: ... · cost: ≈$...)
```

## 5. 속도와 비용

이력을 모델에 학습시키지 않는다. 리뷰 한 건에서 읽는 이력은 수정된 파일의 이력뿐이고, 느린 부분은 SVN 서버 반복 조회다.

| 방법 | 효과 |
| --- | --- |
| SVN 로컬 미러 (`svnsync` 또는 `git svn`) | log·blame·diff가 서버 왕복 없이 나옴 |
| 이력 인덱스 (SQLite) | 커밋별 revision·이슈 키·파일·메시지 저장 |
| Jira 캐시 | `updated` 필드로 바뀐 것만 갱신 |
| 팀 지식 문서 (`notes/`) | 반복되는 교훈을 주제별 마크다운으로 |
| 지난 리뷰 기록 | 과거 지적과 수용/반박 여부 저장. 같은 오탐 반복 방지 |
| 프롬프트 캐싱 | 같은 지침·코드 반복 읽기 비용 절감 |
| 모델 분리 | 수집 정리·검증은 Sonnet, 본 분석만 Opus |

**제동 장치**

- `--max-turns 25` — 한 건 폭주 방지
- 일일 누적 상한 — `findings.json`의 cost 합이 넘으면 그날 중단
- diff 크기 필터 — 변경 1,000줄 초과 리뷰는 건너뛰고 알림만
- 같은 리뷰를 Opus/Sonnet으로 각각 돌려 비교해 모델 구성 결정

## 6. 인증과 권한

| 대상 | 인증 | 권한 |
| --- | --- | --- |
| Jira Cloud | `이메일:API 토큰` Basic | 읽기 전용 (scoped token 권장) |
| Crucible | 개인 액세스 토큰 | 리뷰 조회 + 코멘트 작성 |
| SVN | 사본에 설정된 계정 | log, diff, update |

토큰은 환경 변수로만 준다. 저장소에는 `.env.example`만 두고 `.env`는 ignore 처리한다.

## 7. 파일 구조

```
issue-review/
  .claude/
    commands/issue-review.md     슬래시 명령 정의
    skills/issue-review/
      SKILL.md                   리뷰 기준
      checklist-issue-body.md    이슈 본문 점검표
      checklist-code.md          코드 점검 항목
      output-schema.json         출력 스키마
  collect/
    crucible.py                  리뷰·reviewItem·기존 코멘트 조회
    jira.py                      이슈·부모·연결 이슈 조회, ADF→마크다운
    svn.py                       revision별 log·diff, 파일 이력
    build_context.py             위 결과를 context.md로 정리
  verify/verify.py               발견 항목별 반박 검증
  post/crucible_post.py          라인·전체 코멘트 게시 (draft 기본)
  notes/                         팀 지식 문서
  history.db                     커밋 이력 인덱스 (SQLite)
  .env.example
  README.md
```

## 8. 다음 작업

- [ ] 수집 스크립트 3종(crucible / jira / svn) + 리뷰 skill 초안
- [ ] 지난 리뷰 5–10건에 수동 실행해 사람 리뷰와 비교
- [ ] 같은 리뷰를 Opus / Sonnet으로 각각 돌려 건당 실비 측정
- [ ] 사용하는 Crucible 서버 버전의 WADL로 REST 엔드포인트 재확인
