#!/usr/bin/env python3
"""findings.json 을 읽을 수 있는 리뷰 문서로 바꾼다.

    python3 render.py CR-1234            # review.md 생성 + 터미널 출력
    python3 render.py CR-1234 --html     # review.html 도 만들고 브라우저로 열기 좋게
    python3 render.py CR-1234 --quiet    # 파일만 만들고 터미널에는 안 찍음

review.md 는 VS Code 미리보기(Ctrl+Shift+V)나 아무 마크다운 뷰어에서 바로
읽힌다. 터미널에서 길게 읽기보다 그쪽이 낫다.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "collect"))

import common as c  # noqa: E402

PRIORITY_ORDER = {"P1": 1, "P2": 2, "P3": 3, "P4": 4, "P5": 5}
VERDICT_MARK = {"반영": "✓", "미반영": "✗", "확인 못 함": "?"}
TARGET_LABEL = {
    "issue_body": "이슈 본문",
    "commit_message": "커밋 메시지",
    "test_case": "Test Case",
    "deployment": "Deployment",
}


def load(review_id: str) -> dict:
    path = c.work_dir(review_id) / "findings.json"
    if not path.exists():
        c.die(
            f"{path} 가 없습니다.\n"
            f"  수집만 끝난 상태입니다. 코멘트를 만들려면 Claude Code 에서:\n"
            f"    claude\n"
            f"    > /issue-review {review_id}"
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        c.die(f"{path} 를 읽지 못했습니다: {exc}")
        return {}


def to_markdown(review_id: str, data: dict) -> str:
    out: list[str] = []
    add = out.append

    key = data.get("issue_key")
    add(f"# {review_id}" + (f" · {key}" if key else ""))
    add("")

    revs = data.get("revisions") or []
    line_comments = data.get("line_comments") or []
    issue_comments = data.get("issue_comments") or []
    counts = _count_by_priority(line_comments + issue_comments)
    meta = []
    if revs:
        meta.append("**대상 revision** " + ", ".join(f"r{r}" for r in revs))
    meta.append(f"**지적** {len(line_comments) + len(issue_comments)}건" + (f" ({counts})" if counts else ""))
    add(" · ".join(meta))
    add("")

    # ---- 요약
    summary = (data.get("summary") or "").strip()
    if summary:
        add("## 요약")
        add("")
        add(summary)
        add("")

    # ---- 요구사항 대조
    requirements = data.get("requirements") or []
    if requirements:
        add("## 요구사항 대조")
        add("")
        add("| | 요구사항 | 근거 |")
        add("| :-: | --- | --- |")
        for item in requirements:
            mark = VERDICT_MARK.get(item.get("verdict", ""), "?")
            text = _cell(item.get("text", ""))
            evidence = item.get("evidence") or "—"
            add(f"| {mark} | {text} | `{_cell(evidence)}` |" if evidence != "—" else f"| {mark} | {text} | — |")
        add("")

    # ---- 라인 코멘트
    add(f"## 코드 — 라인 코멘트 {len(line_comments)}건")
    add("")
    if not line_comments:
        add("없습니다.")
        add("")
    for comment in sorted(line_comments, key=_sort_key):
        span = comment.get("line_range")
        where = comment.get("file", "?")
        location = f"{where}:{span[0]}-{span[1]}" if span else f"{where}:{comment.get('line', '?')}"
        flag = "  ⚠ 확신 낮음" if comment.get("confidence") == "low" else ""
        add(f"### {comment.get('priority', 'P?')} · `{location}`{flag}")
        add("")
        add((comment.get("body") or "").strip())
        add("")

    # ---- 이슈 본문·커밋 메시지
    add(f"## 이슈 본문과 커밋 메시지 — {len(issue_comments)}건")
    add("")
    if not issue_comments:
        add("없습니다.")
        add("")
    for comment in sorted(issue_comments, key=_sort_key):
        label = comment.get("section") or TARGET_LABEL.get(comment.get("target") or "", "")
        head = f"### {comment.get('priority', 'P?')}"
        if label:
            head += f" · {label}"
        if comment.get("revision"):
            head += f" (r{comment['revision']})"
        add(head)
        add("")
        add((comment.get("body") or "").strip())
        add("")

    # ---- 확인 범위
    verified = data.get("verified") or []
    not_verified = data.get("not_verified") or []
    if verified or not_verified:
        add("## 확인 범위")
        add("")
        if verified:
            add("**확인했습니다**")
            add("")
            for item in verified:
                add(f"- {item}")
            add("")
        if not_verified:
            add("**확인하지 못했습니다**")
            add("")
            for item in not_verified:
                add(f"- {item}")
            add("")

    # ---- git 검색 기록 (모델이 정말 git 을 봤는지)
    searches = _git_searches(review_id)
    add("## git 검색 기록")
    add("")
    if searches is None:
        add("기록 파일이 없습니다. git 검색을 한 번도 돌리지 않았습니다.")
    elif not searches:
        add("이번 리뷰 시간대에 돌린 git 검색이 없습니다. "
            "SVN 에서 못 찾은 것을 git 에서 확인하지 않았을 수 있습니다.")
    else:
        add(f"{len(searches)}건 검색했습니다.")
        add("")
        add("| 시각 | 검색어 | 결과 |")
        add("| --- | --- | --- |")
        for stamp, _scope, term, hits in searches:
            add(f"| {stamp[11:]} | `{_cell(term)}` | {hits} |")
    add("")

    # ---- 서명
    cost = data.get("cost") or {}
    bits = []
    if cost.get("model"):
        bits.append(f"model: {cost['model']}")
    if cost.get("tokens"):
        bits.append(f"tokens: {cost['tokens']:,}")
    if cost.get("usd"):
        bits.append(f"cost: ≈${cost['usd']:.2f}")
    add("---")
    add("")
    tail = f" ({' · '.join(bits)})" if bits else ""
    add(f"― 이 코멘트는 Claude(AI) 리뷰를 통해 작성되었습니다.{tail}")
    add("")

    return "\n".join(out)


def _git_searches(review_id: str, window_hours: int = 3) -> list[tuple[str, str, str, str]] | None:
    """findings.json 을 쓴 시각 근처에 돌린 git 검색만 추린다.

    None 이면 기록 파일 자체가 없다는 뜻(= 한 번도 안 돌림).
    """
    import datetime

    root = Path(os.environ.get("ISSUE_REVIEW_WORK", c.DEFAULT_WORK_ROOT))
    log = root / "_gitsearch.log"
    if not log.exists():
        return None

    findings = c.work_dir(review_id) / "findings.json"
    if not findings.exists():
        return []
    end = datetime.datetime.fromtimestamp(findings.stat().st_mtime)
    start = end - datetime.timedelta(hours=window_hours)

    rows = []
    for line in log.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) != 4:
            continue
        try:
            when = datetime.datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if start <= when <= end + datetime.timedelta(minutes=5):
            rows.append(tuple(parts))
    return rows


def _count_by_priority(comments: list[dict]) -> str:
    counts: dict[str, int] = {}
    for comment in comments:
        priority = comment.get("priority", "P?")
        counts[priority] = counts.get(priority, 0) + 1
    return ", ".join(f"{p} {counts[p]}" for p in sorted(counts, key=lambda p: PRIORITY_ORDER.get(p, 9)))


def _sort_key(comment: dict) -> tuple[int, str]:
    return (PRIORITY_ORDER.get(comment.get("priority", ""), 9), comment.get("file", ""))


def _cell(text: str) -> str:
    """표 셀에 들어갈 수 있게 파이프와 줄바꿈을 정리."""
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


# ---------------------------------------------------------------- HTML

HTML_HEAD = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ color-scheme: light dark; --fg:#1a1a1a; --mut:#666; --line:#e2e2e2; --bg:#fff; --code:#f6f6f6; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --fg:#e8e8e8; --mut:#a0a0a0; --line:#333; --bg:#1b1b1b; --code:#262626; }}
  }}
  body {{ max-width: 48rem; margin: 0 auto; padding: 2rem 1rem 6rem;
    font: 16px/1.7 -apple-system, "Apple SD Gothic Neo", "Noto Sans KR", sans-serif;
    color: var(--fg); background: var(--bg); }}
  h1 {{ font-size: 1.6rem; margin: 0 0 .3rem; }}
  h2 {{ font-size: 1.15rem; margin: 2.4rem 0 .8rem; padding-top: .9rem; border-top: 1px solid var(--line); }}
  h3 {{ font-size: 1rem; margin: 1.8rem 0 .5rem; }}
  .meta {{ color: var(--mut); margin-bottom: 1.5rem; }}
  .tag {{ display:inline-block; font-size:.78rem; font-weight:700; padding:.1rem .45rem;
    border-radius:.25rem; margin-right:.4rem; vertical-align:.08em; }}
  .P1,.P2 {{ background:#d93025; color:#fff; }}
  .P3 {{ background:#e8710a; color:#fff; }}
  .P4 {{ background:#1a73e8; color:#fff; }}
  .P5 {{ background:var(--line); color:var(--mut); }}
  table {{ border-collapse: collapse; width: 100%; font-size: .92rem; }}
  th, td {{ border-bottom: 1px solid var(--line); padding: .5rem .4rem; text-align: left; vertical-align: top; }}
  code {{ background: var(--code); padding: .1rem .3rem; border-radius: .2rem; font-size: .88em; }}
  pre {{ background: var(--code); padding: .8rem 1rem; border-radius: .4rem; overflow-x: auto; }}
  pre code {{ background: none; padding: 0; }}
  ul {{ padding-left: 1.2rem; }}
  hr {{ border: none; border-top: 1px solid var(--line); margin: 2.5rem 0 1rem; }}
  footer {{ color: var(--mut); font-size: .85rem; }}
</style></head><body>
"""


def to_html(markdown: str, title: str) -> str:
    """의존성 없는 최소 변환. 이 스크립트가 만드는 마크다운만 다룬다."""
    body: list[str] = []
    lines = markdown.splitlines()
    index = 0
    in_list = False
    in_table = False

    def close_blocks() -> None:
        nonlocal in_list, in_table
        if in_list:
            body.append("</ul>")
            in_list = False
        if in_table:
            body.append("</table>")
            in_table = False

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        if stripped.startswith("```"):
            close_blocks()
            index += 1
            block: list[str] = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                block.append(html.escape(lines[index]))
                index += 1
            body.append("<pre><code>" + "\n".join(block) + "</code></pre>")
            index += 1
            continue

        if not stripped:
            close_blocks()
            index += 1
            continue

        if stripped == "---":
            close_blocks()
            body.append("<hr>")
            index += 1
            continue

        if stripped.startswith("#"):
            close_blocks()
            level = len(stripped) - len(stripped.lstrip("#"))
            text = _inline(stripped[level:].strip())
            text = re.sub(r"^(P[1-5])\b", r'<span class="tag \1">\1</span>', text)
            body.append(f"<h{level}>{text}</h{level}>")
            index += 1
            continue

        if stripped.startswith("|"):
            cells = [cell.strip() for cell in stripped.strip("|").split("|")]
            if all(set(cell) <= set(": -") and cell for cell in cells):
                index += 1
                continue
            if not in_table:
                close_blocks()
                body.append("<table>")
                in_table = True
                body.append("<tr>" + "".join(f"<th>{_inline(cell)}</th>" for cell in cells) + "</tr>")
            else:
                body.append("<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in cells) + "</tr>")
            index += 1
            continue

        if stripped.startswith("- "):
            if in_table:
                close_blocks()
            if not in_list:
                body.append("<ul>")
                in_list = True
            body.append(f"<li>{_inline(stripped[2:])}</li>")
            index += 1
            continue

        close_blocks()
        if stripped.startswith("―"):
            body.append(f"<footer>{_inline(stripped)}</footer>")
        else:
            body.append(f"<p>{_inline(stripped)}</p>")
        index += 1

    close_blocks()
    return HTML_HEAD.format(title=html.escape(title)) + "\n".join(body) + "\n</body></html>\n"


def _inline(text: str) -> str:
    out = html.escape(text)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    return out


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="findings.json → 읽을 수 있는 리뷰 문서")
    parser.add_argument("review_id")
    parser.add_argument("--html", action="store_true", help="review.html 도 만든다")
    parser.add_argument("--quiet", action="store_true", help="터미널에 찍지 않는다")
    args = parser.parse_args(argv)
    c.load_env()

    data = load(args.review_id)
    markdown = to_markdown(args.review_id, data)
    out = c.work_dir(args.review_id)
    md_path = c.write_text(out / "review.md", markdown)

    if not args.quiet:
        print(markdown)

    print(f"\n마크다운: {md_path}", file=sys.stderr)
    if args.html:
        title = f"{args.review_id} 리뷰"
        html_path = c.write_text(out / "review.html", to_html(markdown, title))
        print(f"HTML:     {html_path}", file=sys.stderr)
        print(f"  xdg-open {html_path}", file=sys.stderr)
    else:
        print("  VS Code 에서 열고 Ctrl+Shift+V 로 미리보기 하면 읽기 편합니다.", file=sys.stderr)
        print("  브라우저로 보려면 --html 을 붙이세요.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
