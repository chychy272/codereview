---
description: Crucible 리뷰 한 건을 수집하고 이슈 리뷰를 작성한다
argument-hint: CR-1234 [--issue PROJ-123]
allowed-tools: Bash(python3 collect/*), Bash(python3 render.py:*), Read, Grep, Glob, Write
---

리뷰 `$ARGUMENTS` 를 검토한다.

## 1. 자료 수집

```
python3 collect/run_all.py $ARGUMENTS
```

마지막 줄에 `context.md` 경로가 찍힌다. 실패하면 그 자리에서 멈추고 무엇이
실패했는지 보고한다. 수집 없이 추측으로 리뷰를 쓰지 않는다.

이미 수집해 둔 결과가 있으면 수집은 건너뛰되, **SVN 전용 사본 갱신은 매번
반드시 한다.** 사본이 오래되면 다른 코드를 읽고 리뷰하게 된다.

```
python3 collect/svn.py --sync <대상 revision 중 가장 큰 번호>
python3 collect/build_context.py <리뷰 ID>
```

`run_all.py` 를 돌렸을 때도 출력에 `SVN: 전용 사본 -rNNNN 로 update` 가 찍혔는지,
`!! 작업 사본이 rXXXX 입니다` 경고가 없는지 확인한다. 갱신이 실패했으면 분석에
들어가지 말고 멈춰서 보고한다 (`--no-wc` 는 쓰지 않는다).

## 2. 분석

`issue-review` skill 의 절차를 따른다. 패스 0(사전 읽기)부터 빠뜨리지 않는다.

- `checklists/code.md` 의 "지적하기 전에" 절
- `notes/` 중 이번에 바뀐 파일·모듈에 해당하는 것
- `context.md`
- **변경된 파일은 작업 사본에서 전체 소스를 읽는다** (diff 만 보지 않는다)
- SVN 사본에서 못 찾은 심볼은 `python3 collect/gitsearch.py "<심볼>"` 로
  git 쪽도 찾아본다. 일부 모듈이 git 으로 이관 중이다

## 3. 저장 — 반드시 파일로

결과 JSON 을 **Write 도구로 아래 경로에 쓴다.**

```
review-output/<리뷰 ID>/findings.json
```

리뷰 ID 는 인자로 받은 값이다. `--label` 로 돌렸다면 그 이름을 쓴다.

**JSON 을 대화창에 출력하지 않는다.** 찍기만 하면 다음 단계가 읽을 파일이
없어서 결과가 사라진다. 파일을 쓰지 않고 끝내면 이 작업은 실패다.

## 4. 보여주기

```
python3 render.py <리뷰 ID> --html
```

대화창에는 **한 줄만** 쓴다. 예: "P3 2건, P4 3건, P5 1건. review.md 와
review.html 에 저장했습니다." 코멘트 내용을 다시 설명하지 않는다.

아직 Crucible 에 올리지 않는다. 게시는 사람이 확인한 뒤에 한다.
