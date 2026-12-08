"""리뷰 밖 코드를 찾을 git 클론들을 관리한다.

일부 모듈이 SVN 에서 git 으로 이관 중이라, 리뷰는 Crucible/SVN 에서 나오더라도
호출처나 관련 코드가 git 저장소에 있을 수 있다. 그때 SVN 사본만 뒤지면
"없음" 으로 잘못 판정한다. 그래서 검색 대상에 git 클론도 같이 둔다.

    python3 collect/gitrepos.py --sync     # 클론/갱신
    python3 collect/gitrepos.py --list     # 지금 쓸 수 있는 클론 경로

.env 의 GIT_REPOS 에 쉼표로 적는다. owner/name 또는 전체 URL 둘 다 된다.
    GIT_REPOS=myorg/myrepo, myorg/otherrepo

인증은 git 자격 증명에 맡긴다. gh 를 쓴다면 한 번만:
    gh auth setup-git
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as c  # noqa: E402

DEFAULT_ROOT = "~/.issue-review/git"


def root() -> Path:
    raw = c.env("GIT_ROOT", required=False) or DEFAULT_ROOT
    return Path(os.path.expanduser(raw)).resolve()


def configured() -> list[str]:
    raw = c.env("GIT_REPOS", required=False)
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


def clone_url(spec: str) -> str:
    """owner/name 이면 호스트를 붙여 URL 로 만든다."""
    if "://" in spec or spec.startswith("git@"):
        return spec
    host = (c.env("GITHUB_HOST", required=False) or "github.com")
    host = host.replace("https://", "").replace("http://", "").rstrip("/")
    return f"https://{host}/{spec}.git"


def local_path(spec: str) -> Path:
    name = spec.rstrip("/").split("/")[-1]
    if name.endswith(".git"):
        name = name[:-4]
    return root() / c.safe_name(name)


def run(args: list[str], *, cwd: Path | None = None, check: bool = True) -> tuple[int, str]:
    proc = subprocess.run(
        args, cwd=str(cwd) if cwd else None, capture_output=True,
        text=True, encoding="utf-8", errors="replace",
    )
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        c.die(f"{' '.join(args[:3])} 실패\n{c.redact(detail)[:400]}")
    return proc.returncode, proc.stdout


def sync_one(spec: str) -> tuple[Path, str]:
    """클론이 없으면 받고, 있으면 갱신한다. (경로, 상태) 를 돌려준다."""
    path = local_path(spec)
    if (path / ".git").is_dir():
        code, _ = run(["git", "fetch", "--all", "--prune", "--quiet"], cwd=path, check=False)
        if code != 0:
            return path, "갱신 실패 (기존 클론은 그대로 씁니다)"
        run(["git", "pull", "--ff-only", "--quiet"], cwd=path, check=False)
        return path, "갱신됨"
    path.parent.mkdir(parents=True, exist_ok=True)
    c.log(f"git clone {spec} → {path}")
    code, _ = run(
        ["git", "clone", "--quiet", "--filter=blob:none", clone_url(spec), str(path)],
        check=False,
    )
    if code != 0:
        # blob 필터를 지원하지 않는 서버도 있다
        code, _ = run(["git", "clone", "--quiet", clone_url(spec), str(path)], check=False)
    if code != 0:
        return path, "클론 실패 (인증은 gh auth setup-git 으로 설정합니다)"
    return path, "새로 받음"


def sync_all() -> list[tuple[str, Path, str]]:
    if not shutil.which("git"):
        c.die("git 이 설치돼 있지 않습니다.")
    specs = configured()
    if not specs:
        c.log("미리 받아 둘 git 클론 없음 (GIT_REPOS 비어 있음). "
              "git 검색은 gitsearch.py 로 조직 전체를 봅니다.")
        return []
    results = []
    for spec in specs:
        path, status = sync_one(spec)
        results.append((spec, path, status))
    return results


def available() -> list[tuple[str, Path]]:
    """지금 검색에 쓸 수 있는 클론만."""
    out = []
    for spec in configured():
        path = local_path(spec)
        if (path / ".git").is_dir():
            out.append((spec, path))
    return out


def head_of(path: Path) -> str:
    code, text = run(["git", "log", "-1", "--format=%h %ad %s", "--date=short"],
                     cwd=path, check=False)
    return text.strip() if code == 0 else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="리뷰용 git 클론 관리")
    parser.add_argument("--sync", action="store_true", help="클론/갱신")
    parser.add_argument("--list", action="store_true", help="쓸 수 있는 클론 경로")
    args = parser.parse_args(argv)
    c.load_env()

    if args.sync:
        results = sync_all()
        for spec, path, status in results:
            print(f"{status:<10} {spec:<30} {path}")
        if not results:
            print(".env 의 GIT_REPOS 에 저장소를 적으세요. 예: GIT_REPOS=myorg/myrepo")
        return 0

    repos = available()
    if not repos:
        print("아직 받아 둔 클론이 없습니다. python3 collect/gitrepos.py --sync")
        return 0
    for spec, path in repos:
        print(f"{spec:<30} {path}\n  HEAD {head_of(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
