"""SVN 수집 — revision 별 커밋 메시지와 diff, 파일 과거 이력, 전용 작업 사본.

단독 실행:
    python3 collect/svn.py --review CR-1234 --revs 54531,54564,54571
    python3 collect/svn.py --sync 54571          # 전용 사본만 해당 revision 으로

중요: 평소 작업하는 사본은 건드리지 않습니다. REVIEW_WC 는 반드시 별도
경로여야 하고, 이 스크립트는 거기에만 `svn up -r` 을 겁니다.
과거 이력은 작업 사본 없이 저장소 URL 로 직접 조회합니다.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as c  # noqa: E402

HISTORY_LIMIT = 30


def run(args: list[str], *, check: bool = True) -> str:
    """svn 을 호출하고 stdout 을 돌려준다. 셸은 거치지 않는다."""
    proc = subprocess.run(
        args, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and proc.returncode != 0:
        c.die(f"{' '.join(args[:3])} 실패 (code {proc.returncode})\n{proc.stderr.strip()}")
    return proc.stdout


_REPO_ROOT: str | None = None


def repo_url() -> str:
    return c.env("SVN_REPO_URL").rstrip("/")


def repo_root() -> str:
    """저장소 루트 URL. svn log -v 가 주는 경로는 루트 기준이라 이게 필요하다.

    SVN_REPO_URL 은 보통 .../SEQUOIA/branches/CURRENT 처럼 브랜치까지 들어 있는데,
    svn log -v 의 경로도 /branches/CURRENT/... 로 시작한다. 그대로 이어 붙이면
    branches/CURRENT 가 두 번 들어가 404 가 나고, 이력이 빈 파일로 남는다.
    """
    global _REPO_ROOT
    if _REPO_ROOT is None:
        out = run(["svn", "info", "--show-item", "repos-root-url",
                   "--non-interactive", repo_url()], check=False).strip()
        _REPO_ROOT = out or repo_url()
    return _REPO_ROOT.rstrip("/")


def review_wc() -> Path:
    raw = c.env("REVIEW_WC")
    path = Path(os.path.expanduser(raw)).resolve()
    return path


# ---------------------------------------------------------------- 전용 작업 사본

def ensure_wc(revision: str | None = None) -> Path:
    """리뷰 전용 사본을 준비한다. 없으면 checkout, 있으면 update."""
    path = review_wc()
    target = f"-r{revision}" if revision else "-rHEAD"
    if (path / ".svn").is_dir():
        c.log(f"SVN: 전용 사본 {target} 로 update")
        run(["svn", "update", target, "--non-interactive", str(path)])
    else:
        if path.exists() and any(path.iterdir()):
            c.die(f"{path} 가 비어 있지 않은데 작업 사본도 아닙니다. 다른 경로를 쓰세요.")
        c.log(f"SVN: 전용 사본 신규 checkout → {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        run(["svn", "checkout", target, "--non-interactive", repo_url(), str(path)])
    guard_not_working_copy(path)
    return path


def wc_revision(path: Path | None = None) -> str:
    """작업 사본이 실제로 몇 번 revision 인지. 모르면 빈 문자열."""
    target = path or review_wc()
    if not (target / ".svn").is_dir():
        return ""
    return run(["svn", "info", "--show-item", "revision", "--non-interactive",
                str(target)], check=False).strip()


def guard_not_working_copy(path: Path) -> None:
    """실수로 평소 작업 사본을 가리키고 있으면 멈춘다."""
    status = run(["svn", "status", "--non-interactive", str(path)], check=False)
    dirty = [l for l in status.splitlines() if l[:1] in {"M", "A", "D", "R", "C"}]
    if dirty:
        preview = "\n".join(dirty[:5])
        c.die(
            f"{path} 에 커밋되지 않은 변경이 있습니다. 리뷰 전용 사본이 맞는지 확인하세요.\n{preview}"
        )


# ---------------------------------------------------------------- revision 조회

def log_for_revision(revision: str) -> dict:
    xml = run(["svn", "log", "--xml", "-v", "-r", revision, repo_url()])
    root = ET.fromstring(xml)
    entry = root.find("logentry")
    if entry is None:
        return {"revision": revision, "author": "", "date": "", "message": "", "paths": []}
    paths = []
    for node in entry.findall("./paths/path"):
        paths.append({
            "action": node.get("action", ""),
            "kind": node.get("kind", ""),
            "path": (node.text or "").strip(),
        })
    return {
        "revision": revision,
        "author": (entry.findtext("author") or "").strip(),
        "date": (entry.findtext("date") or "").strip(),
        "message": (entry.findtext("msg") or "").strip(),
        "paths": paths,
    }


def diff_for_revision(revision: str) -> str:
    return run(["svn", "diff", "-c", revision, repo_url()], check=False)


def history_for_path(path: str, limit: int = HISTORY_LIMIT) -> str:
    """파일 하나의 과거 이력. 작업 사본 없이 URL 로 조회한다.

    path 가 / 로 시작하면 저장소 루트 기준(svn log -v 가 주는 형태)이고,
    아니면 SVN_REPO_URL 기준으로 본다.
    """
    url = f"{repo_root()}/{path.lstrip('/')}" if path.startswith("/") \
        else f"{repo_url()}/{path}"
    out = run(["svn", "log", "-v", "-l", str(limit), "--non-interactive", url], check=False)
    if not out.strip():
        return f"(이력을 가져오지 못했습니다: {url})\n"
    return out


# ---------------------------------------------------------------- 수집

def collect(review_id: str, revisions: list[str], paths: list[str] | None = None) -> dict:
    out = c.work_dir(review_id)
    rev_dir = out / "revisions"
    summary = []

    for revision in revisions:
        c.log(f"SVN: r{revision} log/diff")
        entry = log_for_revision(revision)
        text = [
            f"r{entry['revision']} | {entry['author']} | {entry['date'][:19]}",
            "",
            entry["message"] or "(빈 커밋 메시지)",
            "",
            "변경 파일:",
        ]
        text += [f"  {p['action']} {p['path']}" for p in entry["paths"]]
        c.write_text(rev_dir / f"r{revision}.log", "\n".join(text) + "\n")
        c.write_text(rev_dir / f"r{revision}.diff", diff_for_revision(revision))
        summary.append(entry)

    touched = paths or sorted({
        p["path"] for e in summary for p in e["paths"] if p.get("kind") != "dir"
    })
    hist_dir = out / "history"
    for path in touched:
        name = c.safe_name(Path(path).name) + ".log"
        c.log(f"SVN: {path} 이력")
        c.write_text(hist_dir / name, history_for_path(path))

    c.write_json(out / "changes.json", {"source": "svn", "revisions": summary, "paths": touched})
    c.log(f"  → {rev_dir}, {hist_dir}  (revision {len(revisions)}개, 파일 {len(touched)}개)")
    return {"revisions": summary, "paths": touched}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SVN 수집")
    parser.add_argument("--review", help="결과를 둘 리뷰 ID")
    parser.add_argument("--revs", help="쉼표로 구분한 revision 목록")
    parser.add_argument("--sync", metavar="REV", help="전용 작업 사본만 해당 revision 으로")
    args = parser.parse_args(argv)
    c.load_env()

    if args.sync:
        print(ensure_wc(args.sync))
        return 0
    if not (args.review and args.revs):
        parser.error("--review 와 --revs 가 필요합니다 (또는 --sync)")
    revisions = [r.strip().lstrip("r") for r in args.revs.split(",") if r.strip()]
    collect(args.review, revisions)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
