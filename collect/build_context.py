"""수집 결과를 모델 진입점 문서(context.md)로 정리한다.

큰 diff 를 통째로 넣지 않고, 파일 목록과 크기만 적어 모델이 필요한 것만
읽게 합니다. 이게 건당 비용을 좌우합니다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as c  # noqa: E402

INLINE_DIFF_LIMIT = 40_000  # 이보다 작은 diff 는 context.md 에 바로 넣는다


def human(size: int) -> str:
    return f"{size / 1024:.0f}KB" if size >= 1024 else f"{size}B"


def build(review_id: str) -> Path:
    out = c.work_dir(review_id)
    review = _load_json(out / "review.json")
    changes = _load_json(out / "changes.json") or _load_json(out / "svn.json")

    if not review:
        c.die(
            f"{out / 'review.json'} 가 없습니다. 먼저 수집을 돌리세요.\n"
            f"  SVN/Crucible: python3 collect/run_all.py {review_id}\n"
            f"  GitHub PR:    python3 collect/run_all.py --pr <번호>"
        )

    is_github = review.get("source") == "github"

    lines: list[str] = []
    add = lines.append

    add(f"# 리뷰 {review_id} — 수집 자료")
    add("")
    add(f"- 출처: {'GitHub PR' if is_github else 'Crucible + SVN'}")
    add(f"- 제목: {review.get('name', '?')}")
    add(f"- 작성자: {review.get('author', '?')}")
    add(f"- 상태: {review.get('state', '?')}")
    if is_github:
        branch = review.get("branch") or {}
        add(f"- 브랜치: {branch.get('head', '?')} → {branch.get('base', '?')}")
        if review.get("url"):
            add(f"- URL: {review['url']}")
        add(f"- 커밋: {', '.join(review.get('revisions', [])) or '없음'}")
    else:
        add(f"- 대상 revision: {', '.join(f'r{r}' for r in review.get('revisions', [])) or '없음'}")
    keys = review.get("issueKeys") or []
    add(f"- 이슈: {', '.join(keys) if keys else '찾지 못함'}")
    add("")
    if is_github:
        add("> 아직 병합되지 않은 PR 입니다. 작업 사본에는 이 변경이 없으므로,")
        add("> 리뷰 밖 코드를 볼 때는 base 브랜치 기준이라는 점을 감안하세요.")
        add("")

    # ---- 이슈
    issues_dir = out / "issues"
    if issues_dir.is_dir():
        add("## 이슈 본문")
        add("")
        for path in sorted(issues_dir.glob("*.md")):
            add(f"- `{_rel(path, out)}` — 리뷰 대상 이슈. **먼저 읽으세요.**")
        for path in sorted((issues_dir / "related").glob("*.md")):
            add(f"- `{_rel(path, out)}` — 부모·연결 이슈")
        add("")

    # ---- revision
    add("## 커밋 메시지와 diff" if is_github else "## revision 별 커밋 메시지와 diff")
    add("")
    rev_dir = out / "revisions"
    if rev_dir.is_dir():
        for log_path in sorted(rev_dir.glob("*.log")):
            diff_path = log_path.with_suffix(".diff")
            size = diff_path.stat().st_size if diff_path.exists() else 0
            add(f"### {log_path.stem}")
            add("")
            add("```")
            add(log_path.read_text(encoding="utf-8").strip())
            add("```")
            add("")
            if 0 < size <= INLINE_DIFF_LIMIT:
                add("```diff")
                add(diff_path.read_text(encoding="utf-8").strip())
                add("```")
            else:
                add(f"diff: `{_rel(diff_path, out)}` ({human(size)}) — 필요한 부분만 읽으세요.")
            add("")

    # ---- 변경된 파일과 이력
    paths = (changes or {}).get("paths") or []
    if paths:
        add("## 변경된 파일과 과거 이력")
        add("")
        for path in paths:
            name = c.safe_name(Path(path).name) + ".log"
            hist = out / "history" / name
            if hist.exists() and hist.stat().st_size > 0:
                marker = f" — 이력: `{_rel(hist, out)}`"
            elif hist.exists():
                marker = " — ⚠ 이력 수집 실패 (빈 파일). 작업 사본에서 `svn log` 로 직접 보세요"
            else:
                marker = ""
            add(f"- `{path}`{marker}")
        add("")

    # ---- 기존 코멘트
    existing = review.get("existingComments") or {}
    general = existing.get("general") or []
    versioned = existing.get("versioned") or []
    add("## 이미 달려 있는 코멘트")
    add("")
    if not general and not versioned:
        add("없습니다.")
    else:
        add(f"일반 {len(general)}개, 라인 {len(versioned)}개. **같은 지적을 또 달지 마세요.**")
        add("")
        for comment in (general + versioned)[:40]:
            who = (comment.get("user") or {}).get("userName", "?")
            message = (comment.get("message") or "").strip().replace("\n", " ")
            add(f"- **{who}**: {message[:300]}")
    add("")

    # ---- 코드 검색
    add("## 리뷰 밖 코드 검색")
    add("")
    add("호출처를 찾거나 같은 조건이 다른 모듈에도 있는지 볼 때 아래에서 Grep 하세요.")
    add("**전부 읽기 전용입니다. 수정하면 안 됩니다.**")
    add("")

    wc = c.env("REVIEW_WC", required=False)
    git_repos = _git_clones()

    if wc:
        actual = _wc_revision()
        target = _target_revision(review)
        if actual and target and actual != target:
            add(f"- **SVN** `{wc}` — ⚠ **r{actual} 입니다. 리뷰 대상은 r{target} 입니다.**")
            add(f"  맞추려면: `python3 collect/svn.py --sync {target}`")
            add("  맞추기 전까지는 이 사본의 줄 번호를 그대로 믿으면 안 됩니다.")
        elif actual:
            add(f"- **SVN** `{wc}` — r{actual} (리뷰 대상과 일치)")
        else:
            add(f"- **SVN** `{wc}` — ⚠ revision 을 확인하지 못했습니다")
    for spec, path in git_repos:
        add(f"- **git** `{path}` — {spec}")
    if not wc and not git_repos:
        add("검색할 사본이 없습니다. 리뷰에 포함된 diff 안에서만 판단하세요.")
    add("")

    if wc and git_repos:
        add("일부 모듈이 SVN 에서 git 으로 이관 중입니다. **한쪽에서 못 찾았다고")
        add("\"없다\" 고 판정하지 마세요.** 양쪽을 다 뒤진 뒤에도 못 찾으면")
        add("\"확인 못 함\" 으로 적습니다.")
        add("")
    elif wc and not git_repos:
        add("받아 둔 git 클론은 없습니다. 아래 조직 전체 검색을 쓰세요.")
        add("")

    if c.env("GITHUB_ORG", required=False):
        add("**git 쪽은 클론 없이 조직 전체를 검색할 수 있습니다.**")
        add("")
        add("```")
        add("python3 collect/gitsearch.py \"<찾을 심볼>\"            # 어디 있는지")
        add("python3 collect/gitsearch.py --get <저장소> <경로>      # 그 파일 읽기")
        add("```")
        add("")
        add("SVN 사본에서 못 찾으면 **반드시 이것도 돌려 보세요.** 일부 모듈이")
        add("git 으로 이관 중이라 SVN 에만 없을 수 있습니다. 양쪽 다 뒤지고도")
        add("못 찾으면 그때 \"확인 못 함\" 입니다.")
        add("")

    add("## 할 일")
    add("")
    add("`.claude/skills/issue-review/SKILL.md` 의 절차를 따라 세 패스를 돌리고,")
    add("`output-schema.json` 형식의 JSON 을 표준 출력으로 내보내세요.")
    add("")

    path = c.write_text(out / "context.md", "\n".join(lines))
    c.log(f"  → {path}")
    return path


def _wc_revision() -> str:
    try:
        import svn as svnmod

        return svnmod.wc_revision()
    except Exception:
        return ""


def _target_revision(review: dict) -> str:
    revs = [str(r) for r in (review.get("revisions") or []) if str(r).isdigit()]
    return max(revs, key=int) if revs else ""


def _git_clones() -> list[tuple[str, Path]]:
    """검색에 쓸 수 있는 git 클론. gitrepos 를 못 불러와도 수집은 계속한다."""
    try:
        import gitrepos

        return gitrepos.available()
    except Exception:
        return []


def _rel(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)


def _load_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        c.log(f"{path} 를 읽지 못했습니다.")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="context.md 생성")
    parser.add_argument("review_id")
    args = parser.parse_args(argv)
    c.load_env()
    print(build(args.review_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
