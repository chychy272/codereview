"""리뷰 한 건의 자료를 한 번에 수집한다.

    python3 collect/run_all.py CR-1234
    python3 collect/run_all.py CR-1234 --issue PROJ-123   # 이슈 키 직접 지정
    python3 collect/run_all.py --revs 54531,54571 --issue PROJ-123 --label manual

Crucible → Jira → SVN → context.md 순서로 돌고, 마지막에 context.md 경로를
표준 출력으로 찍습니다. 슬래시 명령이 그 경로를 받아 모델에 넘깁니다.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_context  # noqa: E402
import common as c  # noqa: E402
import crucible  # noqa: E402
import github  # noqa: E402
import gitrepos  # noqa: E402
import jira  # noqa: E402
import svn  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="리뷰 자료 일괄 수집")
    parser.add_argument("review_id", nargs="?", help="Crucible 리뷰 ID (예: CR-1234)")
    parser.add_argument("--pr", help="GitHub PR 주소 / owner-repo#번호 / 번호")
    parser.add_argument("--repo", help="--pr 에 번호만 줄 때 owner/name")
    parser.add_argument("--issue", help="이슈 키를 직접 지정 (자동 추출 실패 시)")
    parser.add_argument("--revs", help="revision 을 직접 지정 (Crucible 없이 돌릴 때)")
    parser.add_argument("--label", help="--revs 만 쓸 때 결과를 둘 디렉터리 이름")
    parser.add_argument("--no-wc", action="store_true", help="전용 작업 사본 동기화 건너뛰기")
    args = parser.parse_args(argv)

    c.load_env()

    # ---- GitHub PR 경로
    if args.pr:
        if args.repo:
            os.environ["GITHUB_REPO"] = args.repo
        bundle = github.collect(args.pr)
        label = bundle["reviewId"]
        issue_keys = [args.issue] if args.issue else (bundle.get("issueKeys") or [])
        if issue_keys:
            jira.collect(issue_keys[0], label)
        else:
            c.log("이슈 키를 찾지 못했습니다. --issue 로 지정하면 본문 점검까지 할 수 있습니다.")
        print(build_context.build(label))
        return 0

    review_id = args.review_id or args.label
    if not review_id:
        parser.error("review_id 또는 --label 이 필요합니다.")

    issue_keys: list[str] = []
    revisions: list[str] = []

    if args.review_id:
        bundle = crucible.collect(args.review_id)
        issue_keys = bundle.get("issueKeys") or []
        revisions = [str(r) for r in bundle.get("revisions") or []]
    if args.revs:
        revisions = [r.strip().lstrip("r") for r in args.revs.split(",") if r.strip()]
    if args.issue:
        issue_keys = [args.issue]

    if not revisions:
        c.die("대상 revision 을 찾지 못했습니다. --revs 로 지정하세요.")

    if issue_keys:
        jira.collect(issue_keys[0], review_id)
        if len(issue_keys) > 1:
            c.log(f"이슈 키가 여러 개입니다({', '.join(issue_keys)}). 첫 번째만 본 이슈로 씁니다.")
    else:
        c.log("이슈 키를 찾지 못했습니다. --issue 로 지정하면 본문 점검까지 할 수 있습니다.")

    svn.collect(review_id, revisions)

    if not args.no_wc:
        target = max(revisions, key=_as_int)
        try:
            svn.ensure_wc(target)
        except SystemExit:
            c.log("!! 전용 작업 사본을 리뷰 revision 으로 맞추지 못했습니다.")
            c.log("!! 사본의 줄 번호가 리뷰와 다를 수 있습니다. context.md 에 경고가 들어갑니다.")
        actual = svn.wc_revision()
        if actual and actual != str(target):
            c.log(f"!! 작업 사본이 r{actual} 입니다 (리뷰 대상 r{target}). 수동 확인이 필요합니다.")
        try:
            for spec, _, status in gitrepos.sync_all():
                c.log(f"git {spec}: {status}")
        except SystemExit:
            c.log("git 클론 갱신에 실패했습니다. 기존 클론으로 진행합니다.")

    print(build_context.build(review_id))
    return 0


def _as_int(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


if __name__ == "__main__":
    raise SystemExit(main())
