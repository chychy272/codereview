"""GitHub PR 수집 — PR 본문, 커밋, diff, 기존 리뷰 코멘트.

단독 실행:
    python3 collect/github.py 123
    python3 collect/github.py 123 --repo myorg/myrepo
    python3 collect/github.py --list                 # 내가 리뷰어인 PR 목록

SVN 쪽(crucible.py + svn.py)과 같은 레이아웃으로 떨구므로 build_context.py 와
분석 단계는 그대로 쓸 수 있습니다. 결과는 review-output/PR-123/ 에 쌓입니다.

인증은 gh CLI 에 맡깁니다. `gh auth login` 한 번 해 두면 토큰을 .env 에 둘
필요가 없습니다. GitHub Enterprise 면 GITHUB_HOST 를 채우세요.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as c  # noqa: E402

HISTORY_LIMIT = 30
PR_FIELDS = ",".join([
    "number", "title", "body", "state", "isDraft", "url", "author",
    "headRefName", "baseRefName", "commits", "files", "reviews", "comments",
])


def gh(args: list[str], *, check: bool = True) -> str:
    """gh CLI 호출. GITHUB_HOST 가 있으면 그 호스트로 보낸다."""
    if not shutil.which("gh"):
        c.die(
            "gh CLI 가 없습니다. https://cli.github.com 에서 설치한 뒤\n"
            "  gh auth login\n"
            "  (GitHub Enterprise 면 gh auth login --hostname <호스트>)"
        )
    env = dict(os.environ)
    host = c.env("GITHUB_HOST", required=False)
    if host:
        env["GH_HOST"] = host.replace("https://", "").replace("http://", "").rstrip("/")
    proc = subprocess.run(
        ["gh", *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env,
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        c.die(f"gh {' '.join(args[:3])} 실패\n{detail[:500]}")
    return proc.stdout


# GitHub Enterprise 도 받아야 하므로 호스트 이름은 보지 않는다
PR_URL_RE = re.compile(r"https?://[^/]+/([^/]+/[^/]+)/pull/(\d+)", re.I)
PR_SHORT_RE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")


def parse_target(value: str) -> tuple[str | None, str]:
    """PR 지정을 (저장소, 번호) 로 푼다. 저장소가 여러 개라 주소를 그대로 받는다.

    받는 형태:
      https://github.com/myorg/myrepo/pull/123
      myorg/myrepo#123
      123                     (--repo 또는 GITHUB_REPO 필요)
    """
    value = (value or "").strip()
    match = PR_URL_RE.search(value)
    if match:
        return match.group(1), match.group(2)
    match = PR_SHORT_RE.match(value)
    if match:
        return match.group(1), match.group(2)
    if value.isdigit():
        return c.env("GITHUB_REPO", required=False) or None, value
    c.die(
        f"PR 지정을 알아보지 못했습니다: {value}\n"
        "  PR 주소를 그대로 붙여넣거나(https://.../pull/123),\n"
        "  owner/repo#123 또는 번호 + --repo 로 주세요."
    )
    return None, ""


def repo_flag(repo: str | None) -> list[str]:
    return ["--repo", repo] if repo else []


# ---------------------------------------------------------------- 조회

def list_prs() -> list[dict]:
    """내가 리뷰어로 지정된 열린 PR. 저장소를 가리지 않고 전부 찾는다."""
    raw = gh([
        "search", "prs", "--review-requested", "@me", "--state", "open",
        "--json", "number,title,repository,url,author", "--limit", "40",
    ], check=False)
    try:
        return json.loads(raw) if raw.strip() else []
    except json.JSONDecodeError:
        return []


def get_pr(repo: str | None, number: str) -> dict:
    raw = gh(["pr", "view", str(number), "--json", PR_FIELDS] + repo_flag(repo))
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        c.die(f"PR 정보를 읽지 못했습니다: {exc}")
        return {}


def get_diff(repo: str | None, number: str) -> str:
    return gh(["pr", "diff", str(number)] + repo_flag(repo), check=False)


def file_history(repo: str | None, path: str, limit: int = HISTORY_LIMIT) -> str:
    """파일 하나의 과거 커밋. 작업 사본 없이 API 로 조회한다."""
    if not repo:
        return ""
    raw = gh([
        "api", f"repos/{repo}/commits",
        "-X", "GET", "-f", f"path={path}", "-f", f"per_page={limit}",
        "--jq", '.[] | "\\(.sha[0:12]) | \\(.commit.author.name) | '
                '\\(.commit.author.date[0:19])\\n  \\(.commit.message | split("\\n")[0])\\n"',
    ], check=False)
    return raw


# ---------------------------------------------------------------- 수집

def label_for(repo: str | None, number: str) -> str:
    """저장소가 여러 개라 번호만으로는 겹친다. 저장소 이름을 라벨에 넣는다."""
    short = c.safe_name(repo.split("/")[-1]) if repo else "pr"
    return f"PR-{short}-{number}"


def collect(target: str) -> dict:
    repo, number = parse_target(target)
    label = label_for(repo, number)
    out = c.work_dir(label)

    c.log(f"GitHub: {repo or '(기본 저장소)'} #{number} 조회")
    pr = get_pr(repo, number)
    if not pr:
        c.die(f"PR #{number} 을 가져오지 못했습니다.")

    commits = pr.get("commits") or []
    files = pr.get("files") or []
    paths = [f.get("path") for f in files if f.get("path")]

    issue_keys = c.find_issue_keys(
        pr.get("title"),
        pr.get("body"),
        pr.get("headRefName"),
        " ".join(
            f"{com.get('messageHeadline', '')} {com.get('messageBody', '')}"
            for com in commits
        ),
    )

    # ---- 커밋별 메시지
    rev_dir = out / "revisions"
    for com in commits:
        sha = (com.get("oid") or "")[:12]
        if not sha:
            continue
        author = (com.get("authors") or [{}])[0].get("name") or ""
        text = [
            f"{sha} | {author} | {com.get('committedDate', '')[:19]}",
            "",
            com.get("messageHeadline", ""),
            "",
            (com.get("messageBody") or "").strip(),
        ]
        c.write_text(rev_dir / f"{sha}.log", "\n".join(text).rstrip() + "\n")

    # ---- PR 전체 diff (커밋별 diff 는 API 호출이 많아 기본으로는 받지 않는다)
    c.log("GitHub: diff 조회")
    c.write_text(rev_dir / f"pr-{number}.diff", get_diff(repo, number))

    # ---- 파일 이력
    if repo:
        hist_dir = out / "history"
        for path in paths[:40]:
            c.log(f"GitHub: {path} 이력")
            c.write_text(hist_dir / (c.safe_name(Path(path).name) + ".log"), file_history(repo, path))
    else:
        c.log("저장소를 몰라 파일 이력은 건너뜁니다. PR 주소를 쓰면 됩니다.")

    # ---- 기존 리뷰 코멘트
    existing = {
        "general": [
            {"user": {"userName": (r.get("author") or {}).get("login", "?")},
             "message": f"[{r.get('state', '')}] {r.get('body', '')}"}
            for r in (pr.get("reviews") or []) if r.get("body")
        ] + [
            {"user": {"userName": (com.get("author") or {}).get("login", "?")},
             "message": com.get("body", "")}
            for com in (pr.get("comments") or [])
        ],
        "versioned": [],
    }

    bundle = {
        "source": "github",
        "reviewId": label,
        "repo": repo,
        "prNumber": number,
        "name": pr.get("title"),
        "state": "Draft" if pr.get("isDraft") else pr.get("state"),
        "author": (pr.get("author") or {}).get("login"),
        "url": pr.get("url"),
        "branch": {"head": pr.get("headRefName"), "base": pr.get("baseRefName")},
        "issueKeys": issue_keys,
        "revisions": [(com.get("oid") or "")[:12] for com in commits if com.get("oid")],
        "files": [
            {"path": f.get("path"), "additions": f.get("additions"),
             "deletions": f.get("deletions"), "revision": f"PR-{number}"}
            for f in files
        ],
        "existingComments": existing,
        "raw": {"pr": pr},
    }
    c.write_json(out / "review.json", bundle)
    c.write_json(out / "changes.json", {
        "source": "github",
        "revisions": [
            {"revision": (com.get("oid") or "")[:12],
             "author": (com.get("authors") or [{}])[0].get("name", ""),
             "date": com.get("committedDate", ""),
             "message": com.get("messageHeadline", ""),
             "paths": []}
            for com in commits
        ],
        "paths": paths,
    })

    c.log(f"  → {out}  (커밋 {len(commits)}개, 파일 {len(paths)}개, 이슈 {issue_keys or '없음'})")
    return bundle


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GitHub PR 수집")
    parser.add_argument("target", nargs="?",
                        help="PR 주소, owner/repo#123, 또는 번호")
    parser.add_argument("--repo", help="owner/name (번호만 줄 때)")
    parser.add_argument("--list", action="store_true", help="내가 리뷰어인 PR 목록 (전체 저장소)")
    args = parser.parse_args(argv)

    c.load_env()
    if args.repo:
        os.environ["GITHUB_REPO"] = args.repo

    if args.list:
        prs = list_prs()
        if not prs:
            print("리뷰 요청받은 열린 PR 이 없습니다.")
            return 0
        for pr in prs:
            repo = (pr.get("repository") or {}).get("nameWithOwner", "?")
            author = (pr.get("author") or {}).get("login", "?")
            print(f"{repo}#{pr.get('number')}\t{author:<14}\t{pr.get('title', '')}")
        print("\n위 'owner/repo#번호' 를 그대로 넘기면 됩니다.")
        return 0

    if not args.target:
        parser.error("PR 주소나 번호가 필요합니다 (또는 --list)")
    collect(args.target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
