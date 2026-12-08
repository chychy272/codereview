#!/usr/bin/env python3
"""연결 확인 — 뭐가 되고 뭐가 안 되는지 한 번에 본다.

    python3 check.py

각 항목을 독립적으로 확인하고, 실패하면 다음에 뭘 보면 되는지 알려준다.
하나가 실패해도 나머지는 계속 확인한다.
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "collect"))

import common as c  # noqa: E402

OK = "  OK  "
FAIL = " 실패 "
SKIP = " 건너뜀"

results: list[tuple[str, str, str]] = []


def record(name: str, status: str, detail: str = "") -> None:
    results.append((name, status, detail))
    print(f"[{status}] {name}" + (f"\n        {detail}" if detail else ""), flush=True)


@contextlib.contextmanager
def quiet():
    """수집 모듈이 stderr 로 찍는 진행 로그를 여기서는 가린다."""
    with contextlib.redirect_stderr(io.StringIO()):
        yield


# ---------------------------------------------------------------- 1. .env

def check_env() -> bool:
    path = c.REPO_ROOT / ".env"
    if not path.exists():
        record(".env 파일", FAIL, "cp .env.example .env 한 뒤 값을 채우세요.")
        return False
    c.load_env(path)
    missing = [k for k in ("JIRA_BASE_URL", "JIRA_API_TOKEN") if not os.environ.get(k)]
    if missing:
        record(".env 파일", FAIL, f"비어 있는 값: {', '.join(missing)}")
        return False
    record(".env 파일", OK, str(path))
    return True


# ---------------------------------------------------------------- 2. Jira

def probe(url: str) -> str:
    """리다이렉트를 따라가지 않고 한 번만 찔러 본다. 진단용."""
    import urllib.error
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **kw):  # noqa: D102
            return None

    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with opener.open(req, timeout=20) as resp:
            body = resp.read(300).decode("utf-8", "replace").replace("\n", " ").strip()
            ctype = (resp.headers.get("Content-Type") or "?").split(";")[0]
            return f"{resp.status} {ctype} | {body[:90]}"
    except urllib.error.HTTPError as exc:
        location = exc.headers.get("Location") if exc.headers else None
        ctype = (exc.headers.get("Content-Type") or "?").split(";")[0] if exc.headers else "?"
        if location:
            return f"{exc.code} → {location[:110]}"
        return f"{exc.code} {ctype}"
    except Exception as exc:
        return f"{type(exc).__name__}: {str(exc)[:90]}"


def probe_jira(base: str) -> None:
    """어떤 경로가 살아 있는지 보여준다. 여기서 200 application/json 이 나오는
    주소가 진짜 JIRA_BASE_URL 이다."""
    base = base.rstrip("/")
    host = base.split("/")[0] + "//" + base.split("/")[2] if "//" in base else base
    candidates = [f"{base}/rest/api/2/serverInfo", f"{base}/rest/api/3/serverInfo"]
    if host != base:
        candidates.append(f"{host}/rest/api/2/serverInfo")
    print("        ── 경로 진단 (인증 없이) ──")
    good: list[str] = []
    for url in candidates:
        result = probe(url)
        print(f"        {url}\n          {result}")
        if result.startswith("200 application/json"):
            good.append(url)
    if good:
        root = good[0].split("/rest/api/")[0]
        print(f"\n        → JIRA_BASE_URL={root} 로 고치세요.")
        if "atlassian.net" in probe(good[0]):
            print("        → Jira Cloud 입니다. JIRA_EMAIL 을 채우고(Basic 인증),")
            print("          토큰은 https://id.atlassian.com/manage-profile/security/api-tokens 에서 발급하세요.")
        else:
            print("        → Server/DC 로 보입니다. JIRA_EMAIL 은 비우고 PAT 를 쓰세요.")


def probe_auth(url: str, header: str) -> str:
    """인증 헤더를 붙여 한 번 찔러 본다. 어떤 조합이 통하는지 보려는 것."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"Authorization": header, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read(200).decode("utf-8", "replace").replace("\n", " ")
            return f"{resp.status} OK | {body[:80]}"
    except urllib.error.HTTPError as exc:
        body = exc.read(200).decode("utf-8", "replace").replace("\n", " ").strip()
        return f"{exc.code} | {body[:110] or '(본문 없음)'}"
    except Exception as exc:
        return f"{type(exc).__name__}: {str(exc)[:80]}"


def probe_jira_auth(base: str) -> None:
    """401 일 때: 어떤 주소·인증 방식이 통하는지 조합을 돌려 본다."""
    email = os.environ.get("JIRA_EMAIL", "").strip()
    token = os.environ.get("JIRA_API_TOKEN", "").strip()
    base = base.rstrip("/")

    print("        ── 인증 진단 ──")
    print(f"        이메일: {email or '(비어 있음)'}")
    print(f"        토큰: {len(token)}자, {token[:4]}…{token[-4:] if len(token) > 8 else ''}")

    # serverInfo 가 알려 주는 정식 주소도 같이 시도한다 (커스텀 도메인 대비)
    canonical = ""
    try:
        import json as _json
        import urllib.request as _ur

        with _ur.urlopen(f"{base}/rest/api/2/serverInfo", timeout=20) as resp:
            canonical = (_json.loads(resp.read().decode("utf-8")) or {}).get("baseUrl", "")
    except Exception:
        pass

    targets = [base]
    if canonical and canonical.rstrip("/") != base:
        targets.append(canonical.rstrip("/"))

    for target in targets:
        url = f"{target}/rest/api/3/myself"
        if email and token:
            print(f"        Basic  {url}\n          {probe_auth(url, c.basic_auth(email, token))}")
        if token:
            print(f"        Bearer {url}\n          {probe_auth(url, f'Bearer {token}')}")

    print()
    print("        200 이 나온 조합이 있으면 그 주소를 JIRA_BASE_URL 로 쓰세요.")
    print("        전부 401 이면 토큰 문제입니다. id.atlassian.com 에서 새로 발급하되,")
    print("        스코프를 고르는 화면이 나오면 Jira 읽기 권한을 포함해야 합니다.")


def check_jira() -> None:
    import jira

    base = os.environ.get("JIRA_BASE_URL", "")
    if not base:
        record("Jira 연결", SKIP, "JIRA_BASE_URL 이 비어 있습니다.")
        return
    mode = "Basic (이메일:토큰)" if os.environ.get("JIRA_EMAIL") else "Bearer (개인 액세스 토큰)"
    try:
        with quiet():
            me = jira.whoami()
    except c.HttpError as exc:
        hint = {
            401: "토큰이 틀렸거나 만료됐습니다. 인증 방식도 확인하세요 — 현재 " + mode,
            403: "토큰은 맞지만 권한이 없습니다.",
            404: f"경로를 못 찾았습니다. JIRA_BASE_URL 에 컨텍스트 경로까지 넣었나요? 현재: {base}",
        }.get(exc.status, f"HTTP {exc.status}")
        body = (exc.body or "").strip().replace("\n", " ")
        if body:
            hint += f"\n        서버 응답: {body[:200]}"
        record("Jira 연결", FAIL, hint)
        if exc.status in (401, 403):
            probe_jira_auth(base)
        else:
            probe_jira(base)
        return
    except (RuntimeError, SystemExit) as exc:
        record("Jira 연결", FAIL, str(exc) or f"v2/v3 둘 다 응답 없음: {base}")
        probe_jira(base)
        return
    except Exception as exc:  # 네트워크, TLS 등
        record("Jira 연결", FAIL, f"{type(exc).__name__}: {exc}")
        probe_jira(base)
        return
    name = me.get("displayName") or me.get("name") or "?"
    with quiet():
        version = jira.api_version()
    record("Jira 연결", OK, f"{name} · REST v{version} · {mode}")


# ---------------------------------------------------------------- 3. Crucible

def check_crucible() -> None:
    base = os.environ.get("CRUCIBLE_URL", "").rstrip("/")
    creds = (
        os.environ.get("CRUCIBLE_FEAUTH")
        or os.environ.get("CRUCIBLE_TOKEN")
        or (os.environ.get("CRUCIBLE_USER") and os.environ.get("CRUCIBLE_PASSWORD"))
    )
    if not base:
        record(
            "Crucible 연결", SKIP,
            "CRUCIBLE_URL 이 비어 있습니다. 평소 리뷰를 여는 주소에서 /cru/CR-... 앞까지입니다. "
            "이게 없어도 --revs 로 수동 실행은 됩니다.",
        )
        return
    if not creds:
        record(
            "Crucible 연결", SKIP,
            "Crucible 은 토큰 발급 화면이 없습니다. CRUCIBLE_USER/CRUCIBLE_PASSWORD 를 넣거나, "
            "python3 collect/crucible.py --login 으로 FEAUTH 를 받아 CRUCIBLE_FEAUTH 에 넣으세요.",
        )
        return

    import crucible

    try:
        with quiet():
            reviews = crucible.list_reviews("toReview")
    except c.HttpError as exc:
        hint = {
            401: "토큰이 틀렸습니다.",
            403: "권한이 없습니다.",
            404: f"REST 경로가 다릅니다. 브라우저로 {base}/rest-service/reviews-v1/filter/toReview "
                 "를 열어 보고, 안 되면 collect/crucible.py 의 API 상수를 고치세요.",
        }.get(exc.status, f"HTTP {exc.status}")
        record("Crucible 연결", FAIL, hint)
        return
    except Exception as exc:
        record("Crucible 연결", FAIL, f"{type(exc).__name__}: {exc}")
        return
    record("Crucible 연결", OK, f"내가 리뷰어인 리뷰 {len(reviews)}건")


# ---------------------------------------------------------------- 4. SVN

def check_github() -> None:
    if not shutil.which("gh"):
        record(
            "GitHub (gh CLI)", SKIP,
            "gh 가 설치돼 있지 않습니다. PR 리뷰를 쓰려면 https://cli.github.com "
            "설치 후 gh auth login 하세요. SVN 리뷰만 쓸 거면 무시해도 됩니다.",
        )
        return
    env = dict(os.environ)
    host = os.environ.get("GITHUB_HOST", "").replace("https://", "").rstrip("/")
    if host:
        env["GH_HOST"] = host
    proc = subprocess.run(
        ["gh", "auth", "status"], capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        record("GitHub (gh CLI)", FAIL, detail[-1] if detail else "gh auth login 이 필요합니다.")
        return
    who = ""
    for line in (proc.stdout + proc.stderr).splitlines():
        if "Logged in to" in line or "account" in line:
            who = line.strip()
            break
    repo = os.environ.get("GITHUB_REPO")
    tail = f" · 기본 저장소 {repo}" if repo else " · GITHUB_REPO 미설정 (--repo 로 매번 지정)"
    record("GitHub (gh CLI)", OK, (who or "인증됨") + tail)


def check_svn() -> None:
    if not shutil.which("svn"):
        record("svn 명령", FAIL, "svn 이 설치돼 있지 않습니다.")
        return
    url = os.environ.get("SVN_REPO_URL", "").rstrip("/")
    if not url:
        record("SVN 저장소", SKIP, "SVN_REPO_URL 이 비어 있습니다.")
        return
    proc = subprocess.run(
        ["svn", "info", "--non-interactive", url],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        record("SVN 저장소", FAIL, proc.stderr.strip().splitlines()[-1] if proc.stderr else "svn info 실패")
        return
    rev = ""
    for line in proc.stdout.splitlines():
        if line.lower().startswith(("revision:", "리비전:")):
            rev = line.split(":", 1)[1].strip()
    record("SVN 저장소", OK, f"{url} (HEAD r{rev})" if rev else url)


def check_review_wc() -> None:
    raw = os.environ.get("REVIEW_WC", "")
    if not raw:
        record("리뷰 전용 작업 사본", SKIP, "REVIEW_WC 가 비어 있습니다. 리뷰 밖 코드 검색을 못 합니다.")
        return
    path = Path(os.path.expanduser(raw)).resolve()
    if not (path / ".svn").is_dir():
        record(
            "리뷰 전용 작업 사본", SKIP,
            f"{path} 에 아직 없습니다. python3 collect/svn.py --sync HEAD 로 만드세요.",
        )
        return
    proc = subprocess.run(
        ["svn", "status", "--non-interactive", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    dirty = [l for l in proc.stdout.splitlines() if l[:1] in {"M", "A", "D", "R", "C"}]
    if dirty:
        record(
            "리뷰 전용 작업 사본", FAIL,
            f"{path} 에 커밋되지 않은 변경이 {len(dirty)}개 있습니다. "
            "평소 작업하는 사본을 가리키고 있지 않은지 확인하세요.",
        )
        return
    record("리뷰 전용 작업 사본", OK, str(path))


# ---------------------------------------------------------------- 5. 출력 위치

def check_output_dir() -> None:
    root = Path(os.environ.get("ISSUE_REVIEW_WORK", c.DEFAULT_WORK_ROOT))
    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        record("수집 결과 폴더", FAIL, f"{root} 에 쓸 수 없습니다: {exc}")
        return
    record("수집 결과 폴더", OK, f"{root}  — 리뷰별로 하위 폴더가 생깁니다")


# ---------------------------------------------------------------- main

def main() -> int:
    print("issue-review 연결 확인\n")
    if check_env():
        check_jira()
        check_crucible()
        check_github()
        check_svn()
        check_review_wc()
    check_output_dir()

    failed = [name for name, status, _ in results if status == FAIL]
    skipped = [name for name, status, _ in results if status == SKIP]
    print()
    if failed:
        print(f"실패 {len(failed)}건: {', '.join(failed)}")
        print("위의 안내를 따라 고친 뒤 다시 돌리세요.")
        return 1
    if skipped:
        print(f"건너뜀 {len(skipped)}건: {', '.join(skipped)}")
        print("나머지는 정상입니다. 건너뛴 항목 없이도 돌려볼 수는 있습니다.")
        return 0
    print("전부 정상입니다. python3 collect/run_all.py CR-1234 로 수집해 보세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
