"""git 쪽 코드를 조직 전체에서 찾는다. 클론 없이.

저장소가 많으면 전부 받아 둘 이유가 없다. 검색은 GitHub 에 맡기고, 실제로
읽어야 하는 파일만 내려받는다.

    # 조직 전체에서 심볼 찾기
    python3 collect/gitsearch.py "sumbit_download_url"
    python3 collect/gitsearch.py "LastVerWeekly" --lang python

    # 찾은 파일 하나를 내려받아 읽기
    python3 collect/gitsearch.py --get myorg/myrepo src/ioccreator.py

내려받은 파일은 review-output/_gitfiles/<저장소>/<경로> 에 둔다. 읽기 전용으로
쓰고, 원본을 고치지 않는다.

.env 의 GITHUB_ORG 를 채우면 매번 조직 이름을 안 써도 된다.
인증은 gh CLI 가 맡는다: gh auth login
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as c  # noqa: E402

MAX_RESULTS = 30


def gh(args: list[str], *, check: bool = True) -> str:
    if not shutil.which("gh"):
        c.die("gh CLI 가 없습니다. https://cli.github.com 설치 후 gh auth login 하세요.")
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
        c.die(f"gh {' '.join(args[:2])} 실패\n{c.redact(detail)[:400]}")
    return proc.stdout


def org() -> str:
    value = c.env("GITHUB_ORG", required=False)
    if not value:
        c.die("GITHUB_ORG 가 비어 있습니다. .env 에 조직 이름을 적으세요. 예: GITHUB_ORG=myorg")
    return value


def raw_gh(args: list[str]) -> tuple[int, str, str]:
    """반환 코드까지 그대로 돌려준다. 에러를 삼키지 않기 위해."""
    if not shutil.which("gh"):
        c.die("gh CLI 가 없습니다. https://cli.github.com 설치 후 gh auth login 하세요.")
    env = dict(os.environ)
    host = c.env("GITHUB_HOST", required=False)
    if host:
        env["GH_HOST"] = host.replace("https://", "").replace("http://", "").rstrip("/")
    proc = subprocess.run(
        ["gh", *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def has_repo_scope() -> bool:
    """private 저장소 검색에는 repo 스코프가 필요하다."""
    code, out, err = raw_gh(["auth", "status"])
    return "repo" in (out + err)


def scope_hint() -> str:
    host = c.env("GITHUB_HOST", required=False)
    flag = f" -h {host.replace('https://', '').rstrip('/')}" if host else ""
    return (
        "private 저장소를 검색하려면 토큰에 repo 권한이 필요합니다.\n"
        f"  gh auth refresh{flag} -s repo\n"
        "  (브라우저가 열리고 권한을 추가로 승인하면 됩니다)"
    )


def search(term: str, *, owner: str | None = None, lang: str | None = None,
           repo: str | None = None, limit: int = MAX_RESULTS) -> list[dict]:
    args = ["search", "code", term, "--json", "repository,path,textMatches",
            "--limit", str(limit)]
    if repo:
        args += ["--repo", repo]
    else:
        args += ["--owner", owner or org()]
    if lang:
        args += ["--language", lang]

    code, out, err = raw_gh(args)
    if code != 0:
        detail = (err or out).strip()
        lowered = detail.lower()
        if "403" in detail or "scope" in lowered or "forbidden" in lowered:
            c.die(f"검색이 거부됐습니다.\n{scope_hint()}\n\n서버 응답: {c.redact(detail)[:300]}")
        if "422" in detail or "validation" in lowered:
            c.die(
                "검색어를 GitHub 이 받지 못했습니다. 코드 검색은 너무 짧거나 "
                "특수문자만 있는 단어를 거부합니다.\n"
                f"서버 응답: {c.redact(detail)[:300]}"
            )
        c.die(f"코드 검색 실패\n{c.redact(detail)[:400]}")

    if not out.strip():
        return []
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        c.die(f"검색 결과를 읽지 못했습니다: {out[:200]}")
        return []


def fetch(repo: str, path: str, ref: str | None = None) -> Path:
    """파일 하나를 내려받아 로컬 경로를 돌려준다."""
    endpoint = f"repos/{repo}/contents/{path}"
    args = ["api", endpoint]
    if ref:
        args += ["-f", f"ref={ref}"]
    raw = gh(args)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        c.die(f"{repo}/{path} 을 읽지 못했습니다: {exc}")
        return Path()
    if payload.get("encoding") != "base64" or "content" not in payload:
        c.die(f"{repo}/{path} 은 텍스트 파일이 아닌 것 같습니다.")
    text = base64.b64decode(payload["content"]).decode("utf-8", "replace")

    root = Path(os.environ.get("ISSUE_REVIEW_WORK", c.DEFAULT_WORK_ROOT)) / "_gitfiles"
    out = root / c.safe_name(repo.replace("/", "__")) / path.lstrip("/")
    return c.write_text(out, text)


def log_search(term: str, hits: int, scope: str) -> None:
    """검색한 사실을 남긴다. 나중에 '정말 git 을 봤나' 를 확인하기 위해."""
    try:
        root = Path(os.environ.get("ISSUE_REVIEW_WORK", c.DEFAULT_WORK_ROOT))
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(root / "_gitsearch.log", "a", encoding="utf-8") as fh:
            fh.write(f"{stamp}\t{scope}\t{term}\t{hits}건\n")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="조직 전체 코드 검색 (클론 없이)")
    parser.add_argument("term", nargs="?", help="찾을 문자열")
    parser.add_argument("--owner", help="조직/사용자 (기본: GITHUB_ORG)")
    parser.add_argument("--repo", help="저장소 하나로 한정 (owner/name)")
    parser.add_argument("--lang", help="언어 필터 (python, java ...)")
    parser.add_argument("--limit", type=int, default=MAX_RESULTS)
    parser.add_argument("--get", nargs=2, metavar=("OWNER/REPO", "PATH"),
                        help="파일 하나를 내려받는다")
    parser.add_argument("--ref", help="--get 과 함께, 브랜치나 커밋")
    args = parser.parse_args(argv)
    c.load_env()

    if args.get:
        path = fetch(args.get[0], args.get[1], args.ref)
        print(path)
        return 0

    if not args.term:
        parser.error("찾을 문자열이 필요합니다 (또는 --get)")

    hits = search(args.term, owner=args.owner, lang=args.lang,
                  repo=args.repo, limit=args.limit)
    log_search(args.term, len(hits), args.repo or args.owner or org())
    if not hits:
        print(f"'{args.term}' 을(를) git 쪽에서 찾지 못했습니다.")
        if not has_repo_scope():
            print()
            print("토큰에 repo 권한이 없어 private 저장소가 검색 대상에서 빠졌을 수 있습니다.")
            print(scope_hint())
        else:
            print("찾지 못한 것은 '없음' 이 아니라 '확인 못 함' 입니다.")
            print("정말 없는지 확실히 하려면 해당 저장소를 GIT_REPOS 에 적고")
            print("python3 collect/gitrepos.py --sync 후 직접 grep 하세요.")
        return 0

    for hit in hits:
        repo = (hit.get("repository") or {}).get("nameWithOwner", "?")
        print(f"{repo}  {hit.get('path')}")
        for match in (hit.get("textMatches") or [])[:2]:
            fragment = (match.get("fragment") or "").strip().replace("\n", " ⏎ ")
            if fragment:
                print(f"    {fragment[:160]}")
    print(f"\n{len(hits)}건. 읽으려면: python3 collect/gitsearch.py --get <저장소> <경로>")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
