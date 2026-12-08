# 설치 — 바로 돌리기 전에

## 1. skill·명령 파일을 `.claude/` 로 옮긴다

원격 도구는 `.claude/` 에 직접 쓸 수 없어서 `claude-config/` 에 두었다.
한 번만 옮기면 된다.

```
cd <이 저장소 경로>
mkdir -p .claude
cp -r claude-config/skills claude-config/commands .claude/
rm -rf claude-config
```

## 2. `.env` 를 채운다

```
cp .env.example .env
$EDITOR .env
```

### Jira

`JIRA_BASE_URL` 은 **브라우저에 치는 주소 그대로**, 컨텍스트 경로까지 넣는다.

```
JIRA_BASE_URL=https://jira.example.com/jira
```

인증은 둘 중 하나다. 구글 계정으로 로그인하더라도 **비밀번호 대신 토큰을
따로 발급**받으면 된다. SSO 라서 못 쓰는 게 아니다.

| 유형 | 토큰 발급처 | `JIRA_EMAIL` |
| --- | --- | --- |
| Server/DC (주소에 `/jira` 같은 경로가 있으면 대개 이쪽) | Jira 우상단 프로필 → **Profile** → **Personal Access Tokens** → Create token | **비워 둔다** |
| Cloud (`*.atlassian.net`) | https://id.atlassian.com/manage-profile/security/api-tokens | 로그인 이메일 |

`JIRA_EMAIL` 을 비우면 Bearer, 채우면 Basic 으로 보낸다. 그게 유일한 차이다.
REST 버전(v2/v3)은 스크립트가 알아서 고른다.

Personal Access Tokens 메뉴가 안 보이면 Jira 가 8.14 보다 낮거나 관리자가
막아 둔 것이다. 그때는 관리자에게 PAT 활성화를 요청하는 편이 빠르다.

### Crucible

주소를 모르면 **평소 리뷰를 여는 URL** 에서 역산한다. 리뷰 경로(`/cru/CR-...`)
앞까지가 `CRUCIBLE_URL` 이다.

```
https://fisheye.example.com/cru/CR-1234          → https://fisheye.example.com
https://tools.example.com/crucible/cru/CR-1234   → https://tools.example.com/crucible
```

**Crucible 에는 토큰 발급 화면이 없다.** Jira 나 Bitbucket 과 달리 개인 액세스
토큰 기능 자체가 없는 제품이다. 아무리 찾아도 안 나오는 게 정상이다.
([Atlassian 문서](https://developer.atlassian.com/server/fisheye-crucible/authenticating-rest-requests/))
쓸 수 있는 건 둘뿐이다.

**[A] 아이디 + 비밀번호** — 평소 Crucible 로그인에 쓰는 것 그대로 `.env` 에 넣는다.

```
CRUCIBLE_USER=<아이디>
CRUCIBLE_PASSWORD=...
```

**[B] FEAUTH** — 비밀번호를 파일에 두기 싫을 때. 한 번 로그인해서 받은
문자열을 대신 쓴다.

```
python3 collect/crucible.py --login
# 찍힌 CRUCIBLE_FEAUTH=... 를 .env 에 넣고 CRUCIBLE_PASSWORD 는 비운다
```

FEAUTH 는 `user:1:...` 꼴의 문자열이고, 서버 설정에 따라 유효 기간이 있다.
만료되면 `--login` 을 다시 돌리면 된다.

SSO 로만 로그인해서 Crucible 비밀번호를 모른다면 관리자에게 물어야 한다.
사내 LDAP/AD 계정을 그대로 쓰는 경우가 많다.

**Crucible 없이도 시작할 수 있다.** 비워 두면 `--revs` 로 revision 을 직접
주고 돌릴 수 있다. 1주차 비교 평가에는 그걸로 충분하다.

```
python3 collect/run_all.py --label test1 --revs 54531,54571 --issue PROJ-123
```

### SVN

`REVIEW_WC` 는 **평소 작업하는 사본과 다른 경로**여야 한다. 스크립트가 거기에
`svn up -r` 를 걸기 때문이다. 커밋되지 않은 변경이 있으면 멈추도록 막아 두었다.

## 3. 확인한다

```
python3 check.py
```

항목별로 OK / 실패 / 건너뜀이 찍히고, 실패한 것은 다음에 뭘 보면 되는지
같이 나온다. 하나가 실패해도 나머지는 계속 확인한다.

## 4. 돌린다

```
# Crucible 이 연결돼 있으면
python3 collect/run_all.py CR-1234

# 아직 아니면 revision 으로 직접
python3 collect/run_all.py --label test1 --revs 54531,54571 --issue PROJ-123
```

결과는 **이 폴더 안의 `review-output/<이름>/`** 에 쌓인다. 숨김 폴더가 아니라
파일 탐색기에서 그냥 열린다.

```
review-output/CR-1234/
  context.md          ← 모델이 읽는 진입점. 먼저 이걸 열어 본다
  review.json         Crucible 원본
  issues/
    PROJ-123.md       이슈 본문 (마크다운)
    related/          부모·연결 이슈
  revisions/
    r54571.log        커밋 메시지 + 변경 파일
    r54571.diff
  history/            수정된 파일의 과거 이력
```

`context.md` 를 눈으로 보고 쓸 만하면 Claude Code 로 넘어간다.

```
claude
> /issue-review CR-1234
```

## 막히기 쉬운 곳

**Jira 401** — 인증 방식이 반대다. `JIRA_EMAIL` 을 채웠는데 Server/DC 면
비우고, 비웠는데 Cloud 면 이메일을 넣는다.

**Jira 404** — `JIRA_BASE_URL` 에 `/jira` 같은 경로가 빠졌다.

**Crucible 404** — 버전마다 REST 경로가 다르다. 브라우저로
`<CRUCIBLE_URL>/rest-service/reviews-v1/filter/toReview` 를 열어 본다. 404 면
`<CRUCIBLE_URL>/rest-service/` 의 WADL 에서 실제 경로를 찾아
`collect/crucible.py` 의 `API` 상수를 고친다.

**`review.json` 의 `files` 가 비어 있음** — `flatten_revisions` 가 응답 모양을
못 맞춘 것이다. `review-output/CR-1234/review.json` 의 `raw.reviewItems` 를 보고
revision 이 어느 키에 있는지 확인해 그 함수를 고친다. 서버 버전을 가장 많이
타는 자리다.

**이슈 본문이 밋밋함** — `pip install html2text` 하면 표가 살아난다.
없어도 머리글 점검에는 지장 없다.

**`svn --sync` 가 느림** — 저장소 전체를 받는다. 리뷰에 걸리는 모듈만 받으려면
`svn checkout --depth immediates` 로 만든 뒤 필요한 디렉터리만
`svn update --set-depth infinity` 한다.
