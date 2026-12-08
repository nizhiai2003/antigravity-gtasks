"""Zero-dependency Google OAuth 2.0 (Desktop / Installed App + PKCE) for Google Tasks.

Credentials and tokens are stored outside the repository under:
  - POSIX:   ~/.config/gtasks-plugin/
  - Windows: %APPDATA%/gtasks-plugin/
  - Custom:  $GTASKS_CONFIG_DIR

Never commit credentials.json or token.json to version control.
"""

from __future__ import annotations

import base64
import hashlib
import html
import http.server
import json
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
DEFAULT_SCOPE = "https://www.googleapis.com/auth/tasks"

SYSTEM_CA_CANDIDATES = (
    "/etc/ssl/cert.pem",  # macOS / FreeBSD / Alpine
    "/etc/ssl/certs/ca-certificates.crt",  # Debian / Ubuntu / Arch
    "/etc/pki/tls/certs/ca-bundle.crt",  # RHEL / Fedora / CentOS
    "/etc/ssl/ca-bundle.pem",  # openSUSE
)


class AuthError(RuntimeError):
    """Raised when OAuth credentials or tokens are missing or invalid."""


def build_ssl_context() -> ssl.SSLContext:
    """Create a default SSL context with zero-dep system CA fallback (especially for macOS python.org builds)."""
    ctx = ssl.create_default_context()
    if ctx.get_ca_certs():
        return ctx

    # 1) Optional certifi if present in user's Python environment
    try:
        import certifi  # type: ignore

        ctx.load_verify_locations(cafile=certifi.where())
        if ctx.get_ca_certs():
            return ctx
    except Exception:
        pass

    # 2) Standard OS CA bundle paths
    for candidate in SYSTEM_CA_CANDIDATES:
        if os.path.isfile(candidate):
            try:
                ctx.load_verify_locations(cafile=candidate)
                if ctx.get_ca_certs():
                    break
            except Exception:
                continue

    # 3) On macOS, also load System Keychain roots (handles custom/corporate roots and older macOS)
    if sys.platform == "darwin":
        keychains = ["/Library/Keychains/System.keychain"]
        if not ctx.get_ca_certs():
            keychains.insert(0, "/System/Library/Keychains/SystemRootCertificates.keychain")
        try:
            pem = subprocess.check_output(
                ["security", "find-certificate", "-a", "-p", *keychains],
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).decode("ascii", errors="ignore")
            if "BEGIN CERTIFICATE" in pem:
                ctx.load_verify_locations(cadata=pem)
        except Exception:
            pass

    return ctx


def get_config_dir() -> Path:
    """Return the user-private configuration directory for credentials and tokens."""
    override = os.environ.get("GTASKS_CONFIG_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "gtasks-plugin"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "gtasks-plugin"


def get_credentials_path() -> Path:
    override = os.environ.get("GTASKS_CREDENTIALS_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return get_config_dir() / "credentials.json"


def get_token_path() -> Path:
    override = os.environ.get("GTASKS_TOKEN_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return get_config_dir() / "token.json"


def _write_private_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    raw = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if os.name != "nt":
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
        os.chmod(tmp, 0o600)
    else:
        tmp.write_text(raw, encoding="utf-8")
    os.replace(tmp, path)


def import_credentials_file(source_path: str | Path) -> Path:
    """Validate and copy a Google Cloud OAuth Desktop credentials JSON to private config."""
    src = Path(source_path).expanduser().resolve()
    if not src.is_file():
        raise AuthError(f"Credentials file not found: {src}")
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except Exception as exc:
        raise AuthError(f"Invalid JSON in {src}: {exc}") from exc
    _extract_client_info(data)  # validate structure
    dest = get_credentials_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    if os.name != "nt":
        os.chmod(dest, 0o600)
    return dest


def _extract_client_info(data: dict[str, Any]) -> dict[str, str]:
    section = data.get("installed") or data.get("web") or data
    client_id = section.get("client_id", "").strip()
    client_secret = section.get("client_secret", "").strip()
    token_uri = section.get("token_uri", TOKEN_ENDPOINT).strip() or TOKEN_ENDPOINT
    auth_uri = section.get("auth_uri", AUTH_ENDPOINT).strip() or AUTH_ENDPOINT
    if not client_id:
        raise AuthError(
            "OAuth credentials JSON is missing 'client_id'. "
            "Download a Desktop App OAuth 2.0 Client JSON from Google Cloud Console."
        )
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "token_uri": token_uri,
        "auth_uri": auth_uri,
    }


def load_client_config() -> dict[str, str]:
    """Load OAuth client ID/secret from environment variables or credentials.json."""
    env_id = os.environ.get("GTASKS_CLIENT_ID", "").strip()
    env_secret = os.environ.get("GTASKS_CLIENT_SECRET", "").strip()
    if env_id:
        return {
            "client_id": env_id,
            "client_secret": env_secret,
            "token_uri": TOKEN_ENDPOINT,
            "auth_uri": AUTH_ENDPOINT,
        }

    cred_path = get_credentials_path()
    if not cred_path.is_file():
        raise AuthError(
            f"OAuth credentials not found at {cred_path}.\n"
            "Setup steps:\n"
            "1. Open Google Cloud Console -> APIs & Services -> Enable 'Google Tasks API'.\n"
            "2. Configure OAuth consent screen (External) and add your Gmail as a Test User.\n"
            "3. Create OAuth client ID (Application type: Desktop app) and download JSON.\n"
            f"4. Save it to {cred_path} (or run: python3 src/cli.py auth import-credentials <path>).\n"
            "5. Run: python3 src/cli.py auth login"
        )
    try:
        data = json.loads(cred_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise AuthError(f"Failed to parse {cred_path}: {exc}") from exc
    return _extract_client_info(data)


def generate_pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) using RFC 7636 S256."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _post_token_form(token_uri: str, form: dict[str, str], timeout: float = 20.0) -> dict[str, Any]:
    encoded = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        token_uri,
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=build_ssl_context()) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        code = exc.code
        exc.close()
        raise AuthError(f"Google OAuth token exchange failed (HTTP {code}): {body}") from exc
    except urllib.error.URLError as exc:
        raise AuthError(f"Network error contacting Google OAuth server: {exc}") from exc


def login_interactive(
    open_browser: bool = True,
    timeout_seconds: int = 300,
    scope: str = DEFAULT_SCOPE,
) -> dict[str, Any]:
    """Run OAuth 2.0 Authorization Code flow with PKCE via localhost loopback."""
    cfg = load_client_config()
    verifier, challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(24)

    result_box: dict[str, str | None] = {"code": None, "error": None}
    done_event = threading.Event()

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return

            params = urllib.parse.parse_qs(parsed.query)
            recv_state = (params.get("state") or [""])[0]
            error = (params.get("error") or [""])[0]
            code = (params.get("code") or [""])[0]

            if error:
                result_box["error"] = f"OAuth error: {error}"
                title = "Authorization Failed / 授权失败"
                msg = f"Google returned error: {html.escape(error)}. You can close this window."
                status_code = 400
            elif recv_state != state:
                result_box["error"] = "OAuth state mismatch (possible CSRF)."
                title = "State Mismatch / 状态校验失败"
                msg = "Invalid OAuth state parameter. Please retry login."
                status_code = 400
            elif not code:
                result_box["error"] = "Missing authorization code."
                title = "Missing Code / 缺少授权码"
                msg = "No authorization code was returned. Please retry login."
                status_code = 400
            else:
                result_box["code"] = code
                title = "Authorization Successful / 授权成功"
                msg = "Google Tasks plugin is now connected! You can close this tab and return to Antigravity."
                status_code = 200

            body = (
                "<!doctype html><html><head><meta charset='utf-8'>"
                f"<title>{title}</title>"
                "<style>body{font-family:system-ui,-apple-system,sans-serif;max-width:520px;"
                "margin:80px auto;padding:24px;line-height:1.6;color:#1f2937}"
                "h1{font-size:22px;margin-bottom:12px}</style></head>"
                f"<body><h1>{title}</h1><p>{msg}</p></body></html>"
            ).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done_event.set()

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"

    query = urllib.parse.urlencode(
        {
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    auth_url = f"{cfg['auth_uri']}?{query}"

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        print(f"Open this URL in your browser to authorize Google Tasks:\n{auth_url}", file=sys.stderr)
        if open_browser:
            try:
                webbrowser.open(auth_url)
            except Exception:
                pass

        if not done_event.wait(timeout=timeout_seconds):
            raise AuthError(f"Timed out waiting for OAuth callback after {timeout_seconds}s.")
        if result_box["error"]:
            raise AuthError(result_box["error"])
        code = result_box["code"]
        assert code is not None
    finally:
        server.shutdown()
        server.server_close()

    form = {
        "code": code,
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }
    if cfg["client_secret"]:
        form["client_secret"] = cfg["client_secret"]

    tok = _post_token_form(cfg["token_uri"], form)
    now = int(time.time())
    expires_in = int(tok.get("expires_in", 3600))
    stored = {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token", ""),
        "token_type": tok.get("token_type", "Bearer"),
        "scope": tok.get("scope", scope),
        "expires_at": now + expires_in,
        "updated_at": now,
    }
    token_path = get_token_path()
    _write_private_json(token_path, stored)
    return stored


def refresh_access_token(refresh_token: str) -> dict[str, Any]:
    """Exchange a refresh_token for a fresh access_token."""
    cfg = load_client_config()
    form = {
        "client_id": cfg["client_id"],
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if cfg["client_secret"]:
        form["client_secret"] = cfg["client_secret"]

    tok = _post_token_form(cfg["token_uri"], form)
    now = int(time.time())
    expires_in = int(tok.get("expires_in", 3600))
    stored = {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token") or refresh_token,
        "token_type": tok.get("token_type", "Bearer"),
        "scope": tok.get("scope", DEFAULT_SCOPE),
        "expires_at": now + expires_in,
        "updated_at": now,
    }
    if not os.environ.get("GTASKS_REFRESH_TOKEN"):
        _write_private_json(get_token_path(), stored)
    return stored


def get_valid_access_token(force_refresh: bool = False) -> str:
    """Return a valid OAuth access token, refreshing automatically if expired."""
    # Direct access token override (mainly for CI / testing)
    env_access = os.environ.get("GTASKS_ACCESS_TOKEN", "").strip()
    if env_access and not force_refresh:
        return env_access

    # Headless env-var refresh token mode
    env_refresh = os.environ.get("GTASKS_REFRESH_TOKEN", "").strip()
    token_path = get_token_path()
    token_data: dict[str, Any] | None = None

    if token_path.is_file():
        try:
            token_data = json.loads(token_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise AuthError(f"Corrupted token file at {token_path}: {exc}") from exc

    now = int(time.time())
    if (
        token_data
        and not force_refresh
        and token_data.get("access_token")
        and int(token_data.get("expires_at", 0)) > now + 60
    ):
        return str(token_data["access_token"])

    refresh_tok = (token_data or {}).get("refresh_token") or env_refresh
    if refresh_tok:
        refreshed = refresh_access_token(str(refresh_tok))
        return str(refreshed["access_token"])

    raise AuthError(
        f"Not signed in to Google Tasks (token file missing at {token_path}). "
        "Run `python3 src/cli.py auth login` inside the gtasks plugin directory to authorize."
    )


def logout() -> bool:
    """Remove stored OAuth token file (keeps credentials.json)."""
    token_path = get_token_path()
    if token_path.is_file():
        token_path.unlink()
        return True
    return False


def get_auth_status() -> dict[str, Any]:
    """Return non-sensitive diagnostic info about auth configuration."""
    cred_path = get_credentials_path()
    token_path = get_token_path()
    has_env_client = bool(os.environ.get("GTASKS_CLIENT_ID", "").strip())
    has_cred_file = cred_path.is_file()
    has_token_file = token_path.is_file()
    has_env_refresh = bool(os.environ.get("GTASKS_REFRESH_TOKEN", "").strip())
    has_env_access = bool(os.environ.get("GTASKS_ACCESS_TOKEN", "").strip())

    token_info: dict[str, Any] = {}
    if has_token_file:
        try:
            raw = json.loads(token_path.read_text(encoding="utf-8"))
            expires_at = int(raw.get("expires_at", 0))
            token_info = {
                "has_refresh_token": bool(raw.get("refresh_token")),
                "scope": raw.get("scope", ""),
                "expires_at": expires_at,
                "is_expired": expires_at <= int(time.time()) + 60,
            }
        except Exception as exc:
            token_info = {"parse_error": str(exc)}

    ready = (has_env_access) or ((has_cred_file or has_env_client) and (has_token_file or has_env_refresh))
    return {
        "ready": ready,
        "config_dir": str(get_config_dir()),
        "credentials_path": str(cred_path),
        "credentials_present": has_cred_file or has_env_client,
        "token_path": str(token_path),
        "token_present": has_token_file or has_env_refresh or has_env_access,
        "token_info": token_info,
    }
