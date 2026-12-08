#!/usr/bin/env python3
"""findings.json 요약을 Slack 채널로 보낸다.

    python3 notify_slack.py CR-1234              # 보낸다
    python3 notify_slack.py CR-1234 --dry-run    # 보내지 않고 메시지 JSON 만 찍는다
    python3 notify_slack.py CR-1234 --top 10     # 주요 지적을 10건까지 나열 (기본 5)

`/issue-review` 와 `render.py` 가 끝나 review.md 를 **사람이 확인한 뒤** 돌린다.
Crucible 에는 아무것도 올리지 않는다. 팀 채널에 "이 리뷰에 AI 초안이
나왔다"는 것과 주요 지적만 알린다.

.env 에 `SLACK_WEBHOOK_URL` (Slack Incoming Webhook 주소) 이 있어야 한다.
만드는 법은 README 의 "Slack 알림" 절을 본다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "collect"))

import common as c  # noqa: E402

PRIORITY_ORDER = {"P1": 1, "P2": 2, "P3": 3, "P4": 4, "P5": 5}
TARGET_LABEL = {
    "issue_body": "이슈 본문",
    "commit_message": "커밋 메시지",
    "test_case": "Test Case",
    "deployment": "Deployment",
}
REVIEW_KEY_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")
WEBHOOK_RE = re.compile(r"^https://hooks\.slack\.com/")

SECTION_LIMIT = 2900   # Slack section text 는 3000자 제한
SUMMARY_LIMIT = 700
ITEM_LIMIT = 220


# ---------------------------------------------------------------- 읽기

def load(review_id: str) -> dict:
    path = c.work_dir(review_id) / "findings.json"
    if not path.exists():
        c.die(
            f"{path} 가 없습니다. 먼저 Claude Code 에서 /issue-review {review_id} 를 돌리세요."
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        c.die(f"{path} 를 읽지 못했습니다: {exc}")
        return {}


# ---------------------------------------------------------------- 메시지

def escape(text: str) -> str:
    """Slack mrkdwn 의 예약 문자만 바꾼다."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def to_mrkdwn(text: str) -> str:
    """findings 본문의 마크다운 굵게(**x**)를 Slack 굵게(*x*)로."""
    return re.sub(r"\*\*([^*]+)\*\*", r"*\1*", escape(text))


def clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def first_paragraph(text: str) -> str:
    return re.split(r"\n\s*\n", (text or "").strip(), maxsplit=1)[0]


def strip_priority_prefix(body: str) -> str:
    """본문 맨 앞의 "[P4] " 는 목록 머리에 이미 있으므로 뺀다."""
    return re.sub(r"^\s*\[P[1-5]\]\s*", "", body or "")


def first_sentence(body: str) -> str:
    body = strip_priority_prefix(body).strip().replace("\n", " ")
    match = re.search(r"(.+?[.다요])(\s|$)", body)
    return match.group(1) if match else body


def location(comment: dict) -> str:
    if comment.get("file"):
        span = comment.get("line_range")
        if span:
            return f"{comment['file']}:{span[0]}-{span[1]}"
        return f"{comment['file']}:{comment.get('line', '?')}"
    label = comment.get("section") or TARGET_LABEL.get(comment.get("target") or "", "")
    if comment.get("revision"):
        label = f"{label} (r{comment['revision']})" if label else f"r{comment['revision']}"
    return label or "전체"


def count_by_priority(comments: list[dict]) -> str:
    counts: dict[str, int] = {}
    for comment in comments:
        priority = comment.get("priority", "P?")
        counts[priority] = counts.get(priority, 0) + 1
    return ", ".join(
        f"{p} {counts[p]}" for p in sorted(counts, key=lambda p: PRIORITY_ORDER.get(p, 9))
    )


def links(review_id: str, issue_key: str | None) -> list[str]:
    out: list[str] = []
    crucible = os.environ.get("CRUCIBLE_URL", "").rstrip("/")
    if crucible and REVIEW_KEY_RE.match(review_id):
        out.append(f"<{crucible}/cru/{review_id}|Crucible {review_id}>")
    browse = (os.environ.get("JIRA_BROWSE_URL") or os.environ.get("JIRA_BASE_URL", "")).rstrip("/")
    if browse and issue_key:
        out.append(f"<{browse}/browse/{issue_key}|Jira {issue_key}>")
    return out


def build_message(review_id: str, data: dict, top: int) -> dict:
    issue_key = data.get("issue_key")
    all_comments = (data.get("line_comments") or []) + (data.get("issue_comments") or [])
    # confidence: low 는 게시 대상이 아니다 — 알림에도 넣지 않는다.
    comments = [cm for cm in all_comments if cm.get("confidence") != "low"]
    hidden = len(all_comments) - len(comments)
    comments.sort(key=lambda cm: (PRIORITY_ORDER.get(cm.get("priority", ""), 9), location(cm)))

    title = f"AI 리뷰 초안 · {review_id}" + (f" · {issue_key}" if issue_key else "")

    meta: list[str] = []
    revs = data.get("revisions") or []
    if revs:
        meta.append("대상 " + ", ".join(f"r{r}" for r in revs))
    counts = count_by_priority(comments)
    meta.append(f"지적 {len(comments)}건" + (f" ({counts})" if counts else ""))
    requirements = data.get("requirements") or []
    if requirements:
        done = sum(1 for r in requirements if r.get("verdict") == "반영")
        meta.append(f"요구사항 {done}/{len(requirements)} 반영")

    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": clip(title, 150)}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": escape(" · ".join(meta))}]},
    ]

    summary = first_paragraph(data.get("summary") or "")
    if summary:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": to_mrkdwn(clip(summary, SUMMARY_LIMIT))},
        })

    if comments:
        lines = []
        for comment in comments[:top]:
            lines.append(
                f"• *{comment.get('priority', 'P?')}* `{escape(location(comment))}` — "
                + to_mrkdwn(clip(first_sentence(comment.get("body", "")), ITEM_LIMIT))
            )
        rest = len(comments) - top
        if rest > 0:
            lines.append(f"_외 {rest}건은 review.md 를 보세요._")
        text = "*주요 지적*\n" + "\n".join(lines)
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": clip(text, SECTION_LIMIT)}})
    else:
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": "*주요 지적* 없음"}})

    footer = links(review_id, issue_key)
    footer.append("사람이 확인하기 전 초안 · Crucible 에는 아직 게시되지 않음")
    if hidden:
        footer.append(f"확신 낮은 지적 {hidden}건 제외")
    model = (data.get("cost") or {}).get("model")
    if model:
        footer.append(escape(model))
    blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": " · ".join(footer)}]})

    # 알림(푸시·미리보기)에 쓰이는 대체 텍스트
    fallback = f"{title} — 지적 {len(comments)}건" + (f" ({counts})" if counts else "")
    return {"text": fallback, "blocks": blocks}


# ---------------------------------------------------------------- 보내기

def send(webhook: str, message: dict) -> None:
    data = json.dumps(message, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        webhook, data=data, headers={"Content-Type": "application/json; charset=utf-8"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace").strip()
        hint = {
            "invalid_payload": "메시지 형식 오류입니다. --dry-run 으로 JSON 을 확인하세요.",
            "no_service": "웹훅이 삭제됐거나 비활성화됐습니다. 새로 발급받으세요.",
            "channel_not_found": "웹훅에 연결된 채널이 없어졌습니다.",
            "action_prohibited": "워크스페이스 관리자가 이 앱의 게시를 막았습니다.",
        }.get(detail, "")
        c.die(f"Slack 이 HTTP {exc.code} 로 거절했습니다: {detail}" + (f"\n  {hint}" if hint else ""))
        return
    except urllib.error.URLError as exc:
        c.die(f"Slack 에 연결하지 못했습니다: {exc.reason}")
        return
    if body != "ok":
        c.die(f"Slack 응답이 예상과 다릅니다: {body[:200]}")


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="findings.json 요약을 Slack 으로 보낸다")
    parser.add_argument("review_id")
    parser.add_argument("--dry-run", action="store_true", help="보내지 않고 메시지 JSON 만 찍는다")
    parser.add_argument("--top", type=int, default=5, help="나열할 주요 지적 수 (기본 5)")
    args = parser.parse_args(argv)
    c.load_env()

    data = load(args.review_id)
    message = build_message(args.review_id, data, max(args.top, 0))

    if args.dry_run:
        print(json.dumps(message, ensure_ascii=False, indent=2))
        print("\n(--dry-run: 보내지 않았습니다. Block Kit Builder 에 붙여 넣으면 모양을 볼 수 있습니다.)",
              file=sys.stderr)
        return 0

    webhook = c.env("SLACK_WEBHOOK_URL")
    if not WEBHOOK_RE.match(webhook):
        c.die("SLACK_WEBHOOK_URL 이 https://hooks.slack.com/ 으로 시작하지 않습니다. .env 를 확인하세요.")
    send(webhook, message)
    print(f"Slack 으로 보냈습니다: {message['text']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
