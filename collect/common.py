"""공통 유틸 — 설정, HTTP, 캐시, 출력 경로.

환경 변수는 저장소 루트의 .env 에서 읽습니다 (.env.example 참고).
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")

REPO_ROOT = Path(__file__).resolve().parent.parent
# 눈에 보이는 이름으로 둔다. 수집 결과를 직접 열어 보는 일이 많다.
DEFAULT_WORK_ROOT = REPO_ROOT / "review-output"
DEFAULT_CACHE_ROOT = REPO_ROOT / "review-output" / "_cache"


# ---------------------------------------------------------------- 설정

def load_env(path: Path | None = None) -> None:
    """.env 를 os.environ 에 올린다. 이미 있는 값은 덮어쓰지 않는다."""
    path = path or (REPO_ROOT / ".env")
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def env(name: str, *, required: bool = True, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if required and not value:
        die(f"환경 변수 {name} 이(가) 없습니다. .env 를 확인하세요.")
    return value or ""


def die(message: str, code: int = 1) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(code)


def log(message: str) -> None:
    print(f"  {message}", file=sys.stderr)


# ---------------------------------------------------------------- 경로

def work_dir(review_id: str) -> Path:
    """리뷰 한 건의 수집 결과가 모이는 디렉터리."""
    root = Path(os.environ.get("ISSUE_REVIEW_WORK", DEFAULT_WORK_ROOT))
    path = root / safe_name(review_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir(kind: str) -> Path:
    root = Path(os.environ.get("ISSUE_REVIEW_CACHE", DEFAULT_CACHE_ROOT))
    path = root / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_name(value: str) -> str:
    """경로에 쓸 수 있게 정리. 경로 이탈 문자를 모두 치환한다."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", value)
    return cleaned.strip("._") or "unnamed"


def write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------- HTTP

_SECRET_PARAM = re.compile(r"(?i)\b(password|passwd|pwd|token|FEAUTH|api_token)=[^&\s]*")


def redact(text: str) -> str:
    """URL 이나 메시지에서 비밀번호·토큰을 가린다. 로그와 예외에 남지 않게."""
    return _SECRET_PARAM.sub(lambda m: f"{m.group(1)}=***", text or "")


class HttpError(RuntimeError):
    def __init__(self, status: int, url: str, body: str):
        super().__init__(f"HTTP {status} {redact(url)}\n{redact(body)[:500]}")
        self.status = status
        self.url = redact(url)
        self.body = redact(body)


class NotJson(RuntimeError):
    """200 은 왔는데 JSON 이 아니다. SSO 로그인 페이지가 돌아올 때 흔하다."""

    def __init__(self, url: str, final_url: str, content_type: str, body: str):
        looks_like = "HTML(로그인 페이지로 보임)" if "<html" in body[:2000].lower() else "JSON 아님"
        detail = f"{looks_like}, Content-Type: {content_type or '없음'}"
        if final_url != url:
            detail += f", 리다이렉트됨 → {redact(final_url)}"
        super().__init__(f"{redact(url)} 응답이 {detail}")
        self.url = redact(url)
        self.final_url = redact(final_url)
        self.content_type = content_type
        self.body = body


def request_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    method: str = "GET",
    body: object | None = None,
    form: dict[str, str] | None = None,
    retries: int = 3,
) -> object:
    """JSON 을 주고받는 최소 HTTP 클라이언트. 5xx 와 429 만 재시도한다.

    `form` 은 x-www-form-urlencoded 본문으로 보낸다. 비밀번호처럼 URL 에
    실리면 안 되는 값은 반드시 이쪽으로 보낸다.
    """
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    data = None
    headers = dict(headers or {})
    headers.setdefault("Accept", "application/json")
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        method = "POST" if method == "GET" else method
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")

    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8", "replace")
                content_type = resp.headers.get("Content-Type", "")
                final_url = resp.geturl()
            if not raw.strip():
                return None
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                raise NotJson(url, final_url, content_type, raw) from None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                wait = 2 ** attempt
                log(f"{exc.code} 받음, {wait}초 후 재시도")
                time.sleep(wait)
                last = exc
                continue
            raise HttpError(exc.code, url, detail) from exc
        except urllib.error.URLError as exc:
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                last = exc
                continue
            raise
    raise last or RuntimeError("unreachable")


def basic_auth(user: str, secret: str) -> str:
    token = base64.b64encode(f"{user}:{secret}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


# ---------------------------------------------------------------- 이슈 키

def find_issue_keys(*texts: str | None) -> list[str]:
    """텍스트들에서 GS-12345 꼴의 이슈 키를 등장 순서대로, 중복 없이."""
    found: list[str] = []
    for text in texts:
        if not text:
            continue
        for key in ISSUE_KEY_RE.findall(text):
            if key not in found:
                found.append(key)
    return found
