from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import time
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode, urlparse

import requests


OAUTH_DIR = Path.home() / ".atlassian-tools"
OAUTH_TOKEN_FILE = OAUTH_DIR / "oauth.json"

ATLASSIAN_AUTH_URL = "https://auth.atlassian.com/authorize"
ATLASSIAN_TOKEN_URL = "https://auth.atlassian.com/oauth/token"
ATLASSIAN_RESOURCES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
CALLBACK_PORT = 18274
CALLBACK_PATH = "/callback"
REDIRECT_URI = f"http://localhost:{CALLBACK_PORT}{CALLBACK_PATH}"

EXPIRY_BUFFER_SECONDS = 300


DEFAULT_SCOPES = [
    "read:jira-work",
    "read:jira-user",
    "write:jira-work",
    "read:confluence-content.all",
    "read:confluence-space.summary",
    "write:confluence-content",
    "write:confluence-file",
    "search:confluence",
    "read:page:confluence",
    "write:page:confluence",
    "read:space:confluence",
    "read:attachment:confluence",
    "write:attachment:confluence",
    "read:whiteboard:confluence",
    "write:whiteboard:confluence",
    "delete:whiteboard:confluence",
    "read:database:confluence",
    "write:database:confluence",
    "delete:database:confluence",
    "read:embed:confluence",
    "write:embed:confluence",
    "delete:embed:confluence",
    "read:content.metadata:confluence",
    "read:hierarchical-content:confluence",
    "offline_access",
]


@dataclass(frozen=True)
class Waiting:
    pass


@dataclass(frozen=True)
class Received:
    code: str
    state: str | None


@dataclass(frozen=True)
class Denied:
    error: str


@dataclass(frozen=True)
class NoCode:
    pass


AuthorizationStatus = Waiting | Received | Denied | NoCode


def receive_callback(
    status: AuthorizationStatus, params: dict[str, list[str]]
) -> AuthorizationStatus:
    if not isinstance(status, Waiting):
        raise RuntimeError(f"Authorization already ended: {status}")
    if "error" in params:
        return Denied(params["error"][0])
    code = params.get("code", [None])[0]
    if not code:
        return NoCode()
    return Received(code, params.get("state", [None])[0])


class _CallbackServer(HTTPServer):
    def __init__(self) -> None:
        super().__init__(("localhost", CALLBACK_PORT), _CallbackHandler)
        self.status: AuthorizationStatus = Waiting()


class _CallbackHandler(BaseHTTPRequestHandler):
    server: _CallbackServer

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != CALLBACK_PATH:
            self.send_response(404)
            self.end_headers()
            return

        self.server.status = receive_callback(self.server.status, parse_qs(parsed.query))
        if isinstance(self.server.status, Denied):
            self._respond("Authorization failed. You can close this tab.")
        else:
            self._respond("Authorization successful! You can close this tab.")

    def _respond(self, message: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        html = (
            f"<html><body><h2>{message}</h2>"
            "<p>Return to your terminal.</p></body></html>"
        )
        self.wfile.write(html.encode())

    def log_message(self, format: str, *args: Any) -> None:
        pass


def authorize(client_id: str, scopes: list[str] | None = None) -> str:
    state = secrets.token_urlsafe(32)
    scope_str = " ".join(scopes or DEFAULT_SCOPES)

    auth_params = urlencode(
        {
            "audience": "api.atlassian.com",
            "client_id": client_id,
            "scope": scope_str,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "prompt": "consent",
            "state": state,
        }
    )
    auth_url = f"{ATLASSIAN_AUTH_URL}?{auth_params}"

    server = _CallbackServer()
    server.timeout = 120

    print("Opening browser for Atlassian authorization...")
    print(f"  URL: {auth_url}")
    webbrowser.open(auth_url)
    print("Waiting for callback (timeout: 120s)...")

    server.handle_request()
    server.server_close()

    status = server.status
    if isinstance(status, Denied):
        raise RuntimeError(f"Authorization failed: {status.error}")

    if not isinstance(status, Received):
        raise RuntimeError("No authorization code received (timeout?)")

    if status.state != state:
        raise RuntimeError("State mismatch - possible CSRF attack")

    return status.code


def exchange_code(client_id: str, client_secret: str, code: str) -> dict[str, Any]:
    resp = requests.post(
        ATLASSIAN_TOKEN_URL,
        json={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": REDIRECT_URI,
        },
        timeout=15,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"Token exchange failed ({resp.status_code}): {resp.text[:200]}"
        )

    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"Token exchange error: {data['error']}")

    return data


def fetch_cloud_info(access_token: str) -> tuple[str, str]:
    resp = requests.get(
        ATLASSIAN_RESOURCES_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    resp.raise_for_status()
    sites = resp.json()

    if not sites:
        raise RuntimeError("No accessible Atlassian sites found")

    seen: dict[str, dict[str, Any]] = {}
    for site in sites:
        sid = site["id"]
        if sid not in seen:
            seen[sid] = site

    first = list(seen.values())[0]
    cloud_id = first["id"]
    site_url = first.get("url", "")

    return cloud_id, site_url


def refresh_token(
    client_id: str, client_secret: str, refresh_tok: str
) -> dict[str, Any] | None:
    try:
        resp = requests.post(
            ATLASSIAN_TOKEN_URL,
            json={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_tok,
            },
            timeout=15,
        )
    except requests.RequestException:
        return None

    if resp.status_code != 200:
        return None

    data = resp.json()
    if "error" in data:
        return None

    return data


TokenStatus = Literal["active", "expired"]
TokenEvent = Literal["issued", "found_on_disk", "deadline_passed"]

_TOKEN_TRANSITIONS: dict[tuple[TokenStatus | None, TokenEvent], TokenStatus] = {
    (None, "issued"): "active",
    ("expired", "issued"): "active",
    (None, "found_on_disk"): "active",
    ("active", "deadline_passed"): "expired",
}


def advance_token(token: dict[str, Any], event: TokenEvent) -> dict[str, Any]:
    status = _TOKEN_TRANSITIONS.get((token.get("status"), event))
    if status is None:
        raise RuntimeError(f"OAuth token cannot go from {token.get('status')} on {event}")
    advanced = {**token, "status": status}
    if event == "issued" and "expires_in" in token:
        advanced["expires_at"] = time.time() + token["expires_in"]
    return advanced


def _deadline_passed(token: dict[str, Any]) -> bool:
    return time.time() >= token.get("expires_at", 0) - EXPIRY_BUFFER_SECONDS


def save_token(data: dict[str, Any]) -> None:
    OAUTH_DIR.mkdir(parents=True, exist_ok=True)
    OAUTH_TOKEN_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")

    if hasattr(os, "chmod"):
        os.chmod(OAUTH_TOKEN_FILE, 0o600)


def load_token() -> dict[str, Any] | None:
    try:
        data = json.loads(OAUTH_TOKEN_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    if not data.get("access_token"):
        return None

    if "status" not in data:
        data = advance_token(data, "found_on_disk")

    if data["status"] == "active" and _deadline_passed(data):
        data = advance_token(data, "deadline_passed")
        save_token(data)

    if data["status"] == "expired":
        refresh_tok = data.get("refresh_token")
        client_id = os.getenv("ATLASSIAN_CLIENT_ID")
        client_secret = os.getenv("ATLASSIAN_CLIENT_SECRET")

        if not (refresh_tok and client_id and client_secret):
            print(
                "Warning: OAuth token may be expired, but cannot refresh "
                "(missing ATLASSIAN_CLIENT_ID/SECRET or refresh_token)",
                file=sys.stderr,
            )
            return data

        new_data = refresh_token(client_id, client_secret, refresh_tok)
        if new_data is None:
            print(
                "Warning: OAuth token refresh failed (token may be revoked). "
                "Run: atlassian-tools auth login",
                file=sys.stderr,
            )
            delete_token()
            return None

        refreshed = {**data, "access_token": new_data["access_token"]}
        for key in ("refresh_token", "expires_in", "scope"):
            if key in new_data:
                refreshed[key] = new_data[key]
        data = advance_token(refreshed, "issued")
        save_token(data)

    return data


def delete_token() -> None:
    OAUTH_TOKEN_FILE.unlink(missing_ok=True)


def token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:8]
