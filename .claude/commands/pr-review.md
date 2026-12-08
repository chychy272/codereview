---
description: GitHub PR 하나를 수집하고 이슈 리뷰를 작성한다
argument-hint: PR 주소 또는 owner/repo#123
allowed-tools: Bash(python3 collect/*), Bash(python3 render.py:*), Read, Grep, Glob, Write
---

PR `$ARGUMENTS` 를 검토한다.

## 1. 자료 수집

```
python3 collect/run_all.py --pr "$ARGUMENTS"
```

저장소가 여러 개라 PR 주소나 `owner/repo#번호` 를 그대로 넘긴다. 결과는
`review-output/PR-<저장소>-<번호>/` 에 쌓이고, 마지막 줄에 `context.md` 경로와
그 폴더 이름이 찍힌다. **이후 단계에서 쓸 라벨은 그 폴더 이름이다.**

실패하면 그 자리에서 멈추고 무엇이 실패했는지 보고한다.

## 2. 분석

`issue-review` skill 의 절차를 그대로 따른다. 패스 0(사전 읽기)부터 빠뜨리지
않는다. 기준·등급·출력 규칙은 SVN 리뷰와 같다.

**PR 이라서 다른 점만 추가로 본다.**

- 이 변경은 **아직 병합되지 않았다.** 작업 사본(`REVIEW_WC`)은 SVN 쪽이라
  이 코드가 없다. 리뷰 밖 코드를 봐야 하면 PR diff 와 `history/` 안에서
  판단하고, 확실하지 않으면 "확인 못 함"에 적는다.
- 커밋이 여러 개면 **PR 전체의 순효과**를 본다. 중간 커밋에서 생겼다가 뒤
  커밋에서 지워진 것은 지적하지 않는다.
- 브랜치 이름에 이슈 키가 있으면 그것도 이슈 추출에 쓴다.
- **머지 커밋과 리베이스 흔적은 지적 대상이 아니다.**

## 3. 저장 — 반드시 파일로

결과 JSON 을 **Write 도구로** `review-output/<라벨>/findings.json` 에 쓴다.
라벨은 1단계가 찍어 준 폴더 이름이다. 대화창에 JSON 을 출력하지 않는다.
파일을 쓰지 않고 끝내면 실패다.

## 4. 보여주기

```
python3 render.py <라벨> --html
```

대화창에는 몇 건이 나왔는지 한 줄만 쓴다.

아직 PR 에 코멘트를 달지 않는다. 게시는 사람이 확인한 뒤에 한다.
