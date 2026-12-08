"""Jira 수집 — 이슈 본문과 부모·하위·연결 이슈. Cloud 와 Server/DC 둘 다.

단독 실행:
    python3 collect/jira.py --whoami            # 연결 확인
    python3 collect/jira.py PROJ-123 --review CR-1234

API 버전은 자동으로 고릅니다. v3(Cloud) 를 먼저 찔러 보고 404 면 v2(Server/DC)
로 떨어집니다. 어느 쪽이든 expand=renderedFields 로 HTML 을 받아 마크다운으로
바꾸기 때문에 Cloud 의 ADF 든 Server 의 wiki 마크업이든 같은 결과가 나옵니다.

인증은 둘 중 하나입니다.
  - JIRA_EMAIL 이 있으면 Basic (이메일:API 토큰) — Cloud 방식
  - JIRA_EMAIL 이 비어 있으면 Bearer (개인 액세스 토큰) — Server/DC 방식
구글 SSO 로 로그인하더라도 둘 다 발급받을 수 있습니다. SETUP.md 참고.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common as c  # noqa: E402

FIELDS = ",".join([
    "summary", "description", "status", "issuetype", "assignee", "reporter",
    "parent", "subtasks", "issuelinks", "comment", "labels", "fixVersions", "updated",
])


_API_VERSION: str | None = None


def auth_headers() -> dict[str, str]:
    token = c.env("JIRA_API_TOKEN")
    email = c.env("JIRA_EMAIL", required=False)
    if email:
        return {"Authorization": c.basic_auth(email, token), "Accept": "application/json"}
    return {"Authorization": f"Bearer {token}", "Accept": "application/json"}


def base_url() -> str:
    return c.env("JIRA_BASE_URL").rstrip("/")


def api_version() -> str:
    """v3(Cloud) 를 먼저 보고, 없으면 v2(Server/DC)."""
    global _API_VERSION
    if _API_VERSION:
        return _API_VERSION
    forced = c.env("JIRA_API_VERSION", required=False)
    if forced:
        _API_VERSION = forced
        return _API_VERSION
    reasons: list[str] = []
    for version in ("3", "2"):
        url = f"{base_url()}/rest/api/{version}/myself"
        try:
            c.request_json(url, headers=auth_headers(), retries=1)
        except c.HttpError as exc:
            if exc.status in (404, 410):
                reasons.append(f"v{version}: HTTP {exc.status} (이 버전 없음)")
                continue
            raise
        except c.NotJson as exc:
            reasons.append(f"v{version}: {exc}")
            continue
        except Exception as exc:
            reasons.append(f"v{version}: {type(exc).__name__}: {exc}")
            continue
        _API_VERSION = version
        c.log(f"Jira REST v{version} 사용")
        return version
    raise RuntimeError("Jira REST v2/v3 둘 다 쓸 수 없습니다.\n  " + "\n  ".join(reasons))


def whoami() -> dict:
    """연결 확인용. 누구로 붙었는지 돌려준다."""
    return c.request_json(
        f"{base_url()}/rest/api/{api_version()}/myself", headers=auth_headers()
    ) or {}


def fetch_issue(key: str) -> dict:
    return c.request_json(
        f"{base_url()}/rest/api/{api_version()}/issue/{key}",
        headers=auth_headers(),
        params={"expand": "renderedFields", "fields": FIELDS},
    ) or {}


def fetch_issue_cached(key: str) -> dict:
    """updated 타임스탬프로 캐시한다. 바뀌지 않았으면 네트워크를 안 탄다."""
    path = c.cache_dir("jira") / f"{c.safe_name(key)}.json"
    if path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cached = None
        if cached:
            head = c.request_json(
                f"{base_url()}/rest/api/{api_version()}/issue/{key}",
                headers=auth_headers(),
                params={"fields": "updated"},
            ) or {}
            if head.get("fields", {}).get("updated") == cached.get("fields", {}).get("updated"):
                c.log(f"Jira: {key} 캐시 사용")
                return cached
    issue = fetch_issue(key)
    c.write_json(path, issue)
    return issue


# ---------------------------------------------------------------- HTML → 마크다운

_BLOCK_END = re.compile(r"</(p|div|tr|li|h[1-6]|blockquote|pre)>", re.I)


def html_to_markdown(source: str | None) -> str:
    """의존성 없는 최소 변환기. 머리글·목록·표·코드만 살린다.

    html2text 가 설치돼 있으면 그쪽을 씁니다 (표를 더 잘 다룹니다).
    """
    if not source:
        return ""
    try:
        import html2text  # type: ignore

        converter = html2text.HTML2Text()
        converter.body_width = 0
        converter.ignore_images = True
        return converter.handle(source).strip()
    except ImportError:
        pass

    text = source
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", text, flags=re.S | re.I)
    for level in range(1, 7):
        text = re.sub(
            rf"<h{level}[^>]*>(.*?)</h{level}>",
            lambda m, lv=level: f"\n{'#' * lv} {m.group(1)}\n",
            text,
            flags=re.S | re.I,
        )
    text = re.sub(r"<li[^>]*>", "\n- ", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<t[hd][^>]*>", " | ", text, flags=re.I)
    text = _BLOCK_END.sub("\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def issue_to_markdown(issue: dict) -> str:
    fields = issue.get("fields", {}) or {}
    rendered = issue.get("renderedFields", {}) or {}
    key = issue.get("key", "?")
    lines = [
        f"# {key} {fields.get('summary', '')}".rstrip(),
        "",
        f"- 상태: {(fields.get('status') or {}).get('name', '?')}",
        f"- 유형: {(fields.get('issuetype') or {}).get('name', '?')}",
        f"- 담당자: {(fields.get('assignee') or {}).get('displayName', '없음')}",
    ]
    parent = fields.get("parent")
    if parent:
        lines.append(f"- 부모 이슈: {parent.get('key')} {parent.get('fields', {}).get('summary', '')}")
    subtasks = fields.get("subtasks") or []
    if subtasks:
        names = ", ".join(s.get("key", "?") for s in subtasks)
        lines.append(f"- 하위 작업: {names}")
    links = describe_links(fields.get("issuelinks") or [])
    if links:
        lines.append(f"- 연결 이슈: {'; '.join(links)}")
    versions = [v.get("name") for v in (fields.get("fixVersions") or []) if v.get("name")]
    if versions:
        lines.append(f"- fixVersion: {', '.join(versions)}")

    lines += ["", "## 본문", ""]
    body = html_to_markdown(rendered.get("description")) or _adf_fallback(fields.get("description"))
    lines.append(body or "(본문 없음)")

    comments = ((fields.get("comment") or {}).get("comments") or [])
    rendered_comments = ((rendered.get("comment") or {}).get("comments") or [])
    if comments:
        lines += ["", "## 댓글", ""]
        for index, comment in enumerate(comments):
            author = (comment.get("author") or {}).get("displayName", "?")
            created = comment.get("created", "")[:10]
            raw = None
            if index < len(rendered_comments):
                raw = rendered_comments[index].get("body")
            text = html_to_markdown(raw) or _adf_fallback(comment.get("body"))
            lines += [f"**{author}** ({created})", "", text or "(빈 댓글)", ""]
    return "\n".join(lines).strip() + "\n"


def describe_links(links: list[dict]) -> list[str]:
    out = []
    for link in links:
        type_info = link.get("type") or {}
        for side, label in (("outwardIssue", "outward"), ("inwardIssue", "inward")):
            issue = link.get(side)
            if issue:
                relation = type_info.get(label) or type_info.get("name") or "관련"
                out.append(f"{relation} {issue.get('key')}")
    return out


def _adf_fallback(node: object) -> str:
    """renderedFields 가 비었을 때 ADF 에서 텍스트만 긁어낸다."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(_adf_fallback(n) for n in node)
    if isinstance(node, dict):
        if node.get("type") == "text":
            return node.get("text", "")
        inner = _adf_fallback(node.get("content"))
        if node.get("type") in {"paragraph", "heading", "listItem", "tableRow"}:
            return inner + "\n"
        return inner
    return ""


# ---------------------------------------------------------------- 수집

def collect(primary_key: str, review_id: str) -> dict:
    out_dir = c.work_dir(review_id) / "issues"
    seen: dict[str, dict] = {}

    c.log(f"Jira: {primary_key} 조회")
    main_issue = fetch_issue_cached(primary_key)
    if not main_issue:
        c.die(f"{primary_key} 를 가져오지 못했습니다.")
    seen[primary_key] = main_issue
    c.write_text(out_dir / f"{primary_key}.md", issue_to_markdown(main_issue))
    c.write_json(out_dir / f"{primary_key}.json", main_issue)

    fields = main_issue.get("fields", {}) or {}
    related: list[str] = []
    parent = fields.get("parent")
    if parent and parent.get("key"):
        related.append(parent["key"])
    for sub in fields.get("subtasks") or []:
        if sub.get("key"):
            related.append(sub["key"])
    for link in fields.get("issuelinks") or []:
        for side in ("outwardIssue", "inwardIssue"):
            issue = link.get(side)
            if issue and issue.get("key"):
                related.append(issue["key"])

    for key in dict.fromkeys(related):
        if key in seen:
            continue
        try:
            issue = fetch_issue_cached(key)
        except c.HttpError as exc:
            c.log(f"{key} 조회 실패 ({exc.status}), 건너뜁니다.")
            continue
        seen[key] = issue
        c.write_text(out_dir / "related" / f"{key}.md", issue_to_markdown(issue))

    c.log(f"  → {out_dir}  (본 이슈 1개, 관련 {len(seen) - 1}개)")
    return {"primary": primary_key, "related": [k for k in seen if k != primary_key]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jira 이슈 수집")
    parser.add_argument("issue_key", nargs="?", help="이슈 키 (예: PROJ-123)")
    parser.add_argument("--review", help="결과를 둘 리뷰 ID")
    parser.add_argument("--whoami", action="store_true", help="연결만 확인")
    args = parser.parse_args(argv)
    c.load_env()

    if args.whoami:
        try:
            me = whoami()
        except RuntimeError as exc:
            c.die(str(exc))
            return 1
        name = me.get("displayName") or me.get("name") or "?"
        mail = me.get("emailAddress") or "(이메일 비공개)"
        print(f"연결 OK — {name} <{mail}>  (REST v{api_version()})")
        return 0

    if not (args.issue_key and args.review):
        parser.error("issue_key 와 --review 가 필요합니다 (또는 --whoami)")
    collect(args.issue_key, args.review)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
