"""Crucible 수집 — 리뷰 메타, reviewItem·revision, 기존 코멘트.

단독 실행:
    python3 collect/crucible.py --login           # FEAUTH 발급 (비밀번호 대신 쓸 문자열)
    python3 collect/crucible.py --list            # 내가 리뷰어인 리뷰 목록
    python3 collect/crucible.py CR-1234

인증: Fisheye/Crucible 에는 개인 액세스 토큰 발급 화면이 없습니다. 아이디와
비밀번호를 쓰거나, --login 으로 FEAUTH 문자열을 한 번 받아 그걸 씁니다.

엔드포인트는 Crucible 버전마다 조금씩 다릅니다.
사내 서버의 <CRUCIBLE_URL>/rest-service/ 에서 WADL 로 한 번 확인하세요.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as c  # noqa: E402

API = "/rest-service/reviews-v1"
AUTH_API = "/rest-service/auth-v1/login"


def base_url() -> str:
    return c.env("CRUCIBLE_URL").rstrip("/")


def auth() -> tuple[dict[str, str], dict[str, str]]:
    """(헤더, 쿼리 파라미터) 를 돌려준다.

    Fisheye/Crucible 에는 Jira 같은 개인 액세스 토큰이 없다. 두 가지뿐이다.
      1. HTTP Basic — 아이디와 비밀번호를 매 요청에 실어 보낸다
      2. FEAUTH — 로그인 한 번으로 받은 문자열을 ?FEAUTH= 로 붙인다
    비밀번호를 .env 에 두기 싫으면 `--login` 으로 FEAUTH 를 받아 그것만 넣으면 된다.
    """
    feauth = c.env("CRUCIBLE_FEAUTH", required=False) or c.env("CRUCIBLE_TOKEN", required=False)
    if feauth:
        return {}, {"FEAUTH": feauth}
    user = c.env("CRUCIBLE_USER", required=False)
    password = c.env("CRUCIBLE_PASSWORD", required=False)
    if user and password:
        return {"Authorization": c.basic_auth(user, password)}, {}
    c.die(
        "Crucible 인증 정보가 없습니다.\n"
        "  CRUCIBLE_USER 와 CRUCIBLE_PASSWORD 를 넣거나,\n"
        "  python3 collect/crucible.py --login 으로 FEAUTH 를 받아 CRUCIBLE_FEAUTH 에 넣으세요."
    )
    return {}, {}


def get(path: str, params: dict[str, str] | None = None) -> object:
    headers, auth_params = auth()
    merged = dict(params or {})
    merged.update(auth_params)
    return c.request_json(f"{base_url()}{API}{path}", headers=headers, params=merged or None)


def login(user: str, password: str) -> str:
    """FEAUTH 문자열을 받아 온다.

    비밀번호는 POST 본문으로만 보낸다. 쿼리 스트링에 넣으면 서버 접근 로그와
    프록시 로그, 그리고 예외 메시지에까지 평문으로 남는다.
    """
    payload = c.request_json(
        f"{base_url()}{AUTH_API}",
        form={"userName": user, "password": password},
        method="POST",
    )
    if isinstance(payload, dict):
        token = payload.get("token") or payload.get("loginResponse", {}).get("token")
        if token:
            return str(token)
    if isinstance(payload, str) and payload.strip():
        return payload.strip()
    c.die(f"FEAUTH 를 받지 못했습니다. 응답: {str(payload)[:200]}")
    return ""


# ---------------------------------------------------------------- 조회

def list_reviews(filter_name: str = "toReview") -> list[dict]:
    """미리 정의된 필터로 리뷰 목록을 가져온다.

    쓸 만한 필터: toReview(내가 리뷰어), requireMyApproval, outForReview,
    allOpenReviews, drafts.
    """
    payload = get(f"/filter/{filter_name}") or {}
    return payload.get("reviewData", []) if isinstance(payload, dict) else []


def list_reviews_by_state(states: str = "Review", project: str | None = None) -> list[dict]:
    """상태로 조회하고, 프로젝트 키가 주어지면 그걸로 거른다."""
    payload = get("/", params={"state": states}) or {}
    reviews = payload.get("reviewData", []) if isinstance(payload, dict) else []
    if project:
        reviews = [r for r in reviews if r.get("projectKey") == project]
    return reviews


def get_review(review_id: str) -> dict:
    return get(f"/{review_id}/details") or {}


def get_review_items(review_id: str) -> list[dict]:
    payload = get(f"/{review_id}/reviewitems") or {}
    return payload.get("reviewItem", []) if isinstance(payload, dict) else []


def get_comments(review_id: str) -> dict:
    """사람이 이미 남긴 코멘트. 같은 지적을 또 달지 않으려면 필요합니다."""
    try:
        general = get(f"/{review_id}/comments/general") or {}
        versioned = get(f"/{review_id}/comments/versioned") or {}
    except c.HttpError as exc:
        c.log(f"기존 코멘트 조회 실패 ({exc.status}). 빈 값으로 진행합니다.")
        return {"general": [], "versioned": []}
    return {
        "general": general.get("comments", []) if isinstance(general, dict) else [],
        "versioned": versioned.get("comments", []) if isinstance(versioned, dict) else [],
    }


# ---------------------------------------------------------------- 정리

def flatten_revisions(items: list[dict]) -> list[dict]:
    """reviewItem 들에서 (파일 경로, revision, reviewItem id) 를 평평하게 뽑는다.

    라인 코멘트를 달려면 riId 와 파일 revision 이 둘 다 필요합니다.

    expandedRevisions 에는 diff 기준점인 fromRevision 도 들어 있습니다.
    기준점은 리뷰 대상이 아니므로 뺍니다.
    """
    rows: list[dict] = []
    for item in items:
        ri_id = item.get("permId", {}).get("id") or item.get("permaId", {}).get("id")
        path = item.get("toPath") or item.get("fromPath")
        base = str(item.get("fromRevision") or "")
        if base == str(item.get("toRevision") or ""):
            base = ""
        revisions = item.get("expandedRevisions") or item.get("revisions") or []
        if isinstance(revisions, dict):
            revisions = revisions.get("revision", [])
        for rev in revisions:
            if isinstance(rev, dict):
                number = rev.get("revision") or rev.get("rev")
                rev_path = rev.get("path") or path
            else:
                number = rev
                rev_path = path
            if number is None or str(number) == base:
                continue
            rows.append({
                "reviewItemId": ri_id,
                "path": rev_path,
                "revision": str(number),
                "repository": item.get("repositoryName"),
            })
    return rows


def collect(review_id: str) -> dict:
    c.log(f"Crucible: {review_id} 조회")
    review = get_review(review_id)
    items = get_review_items(review_id) or review.get("reviewItems", {}).get("reviewItem", [])
    revisions = flatten_revisions(items)
    comments = get_comments(review_id)

    commit_messages = " ".join(
        str(i.get("commitMessage") or "") for i in items if isinstance(i, dict)
    )
    issue_keys = c.find_issue_keys(
        review.get("jiraIssueKey"),
        review.get("name"),
        review.get("description"),
        commit_messages,
    )

    bundle = {
        "reviewId": review_id,
        "name": review.get("name"),
        "state": review.get("state"),
        "author": (review.get("author") or {}).get("userName"),
        "projectKey": review.get("projectKey"),
        "issueKeys": issue_keys,
        "revisions": sorted({r["revision"] for r in revisions}, key=_as_int),
        "files": revisions,
        "existingComments": comments,
        "raw": {"review": review, "reviewItems": items},
    }

    out = c.work_dir(review_id) / "review.json"
    c.write_json(out, bundle)
    c.log(f"  → {out}  (파일 {len(revisions)}개, 이슈 {issue_keys or '없음'})")
    return bundle


def _as_int(value: str) -> tuple[int, str]:
    try:
        return (0, f"{int(value):012d}")
    except (TypeError, ValueError):
        return (1, str(value))


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crucible 리뷰 수집")
    parser.add_argument("review_id", nargs="?", help="리뷰 ID (예: CR-1234)")
    parser.add_argument("--list", action="store_true", help="리뷰 목록만 출력")
    parser.add_argument("--filter", default="toReview", help="목록 조회에 쓸 필터")
    parser.add_argument("--project", help="--list 와 함께, 프로젝트 키로 거르기")
    parser.add_argument("--login", action="store_true", help="FEAUTH 문자열 발급")
    args = parser.parse_args(argv)

    c.load_env()

    if args.login:
        import getpass

        user = c.env("CRUCIBLE_USER", required=False) or input("Crucible 아이디: ").strip()
        password = c.env("CRUCIBLE_PASSWORD", required=False) or getpass.getpass("비밀번호: ")
        try:
            token = login(user, password)
        except c.HttpError as exc:
            hint = {
                401: "아이디 또는 비밀번호가 틀렸습니다.",
                403: "로그인이 거부됐습니다. 계정이 잠겼거나 CAPTCHA 가 걸렸을 수 있습니다. "
                     "브라우저로 한 번 로그인한 뒤 다시 시도하세요.",
                404: f"로그인 엔드포인트가 없습니다. {base_url()}{AUTH_API} 를 확인하세요.",
            }.get(exc.status, f"HTTP {exc.status}")
            c.die(f"{hint}\n  서버 응답: {exc.body[:200]}")
            return 1
        print("\n.env 에 아래 한 줄을 넣으세요. 비밀번호는 지워도 됩니다.\n")
        print(f"CRUCIBLE_FEAUTH={token}")
        return 0

    if args.list:
        reviews = (
            list_reviews_by_state(project=args.project)
            if args.project
            else list_reviews(args.filter)
        )
        if not reviews:
            print("해당하는 리뷰가 없습니다.")
            return 0
        for r in reviews:
            rid = (r.get("permaId") or {}).get("id", "?")
            print(f"{rid}\t{r.get('state', '?'):<10}\t{r.get('name', '')}")
        return 0

    if not args.review_id:
        parser.error("리뷰 ID 가 필요합니다 (또는 --list)")
    collect(args.review_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
