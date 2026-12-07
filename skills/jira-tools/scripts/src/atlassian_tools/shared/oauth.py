"""Atlassian OAuth 2.0 (3LO) support.

Provides authorization code flow with local HTTP callback server,
token exchange, refresh, and local file storage.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import requests

# -- Constants ----------------------------------------------------------------

OAUTH_DIR = Path.home() / ".atlassian-tools"
OAUTH_TOKEN_FILE = OAUTH_DIR / "oauth.json"

ATLASSIAN_AUTH_URL = "https://auth.atlassian.com/authorize"
ATLASSIAN_TOKEN_URL = "https://auth.atlassian.com/oauth/token"
ATLASSIAN_RESOURCES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
ATLASSIAN_ME_URL = "https://api.atlassian.com/me"

CALLBACK_PORT = 18274
CALLBACK_PATH = "/callback"
REDIRECT_URI = f"http://localhost:{CALLBACK_PORT}{CALLBACK_PATH}"

EXPIRY_BUFFER_SECONDS = 300  # Refresh 5 minutes before expiry


DEFAULT_SCOPES = [
    # Jira
    "read:jira-work",
    "read:jira-user",
    "write:jira-work",
    # Confluence (classic)
    "read:confluence-content.all",
    "read:confluence-space.summary",
    "write:confluence-content",
    "write:confluence-file",
    "search:confluence",
    # Confluence (granular v2 -- pages)
    "read:page:confluence",
    "write:page:confluence",
    "read:space:confluence",
    "read:attachment:confluence",
    "write:attachment:confluence",
    # Confluence (granular v2 -- non-page content types)
    "read:whiteboard:confluence",
    "write:whiteboard:confluence",
    "delete:whiteboard:confluence",
    "read:database:confluence",
    "write:database:confluence",
    "delete:database:confluence",
    "read:embed:confluence",
    "write:embed:confluence",
    "delete:embed:confluence",
    # Confluence (hierarchy + metadata)
    "read:content.metadata:confluence",
    "read:hierarchical-content:confluence",
    # Refresh token
    "offline_access",
]

# -- Authorization flow -------------------------------------------------------


class _CallbackHandler(BaseHTTPRequestHandler):
    """HTTP handler that captures the OAuth callback code."""

    auth_code: str | None = None
    auth_state: str | None = None
    error: str | None = None

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != CALLBACK_PATH:
            self.send_response(404)
            self.end_headers()
            return

        params = parse_qs(parsed.query)

        if "error" in params:
            _CallbackHandler.error = params["error"][0]
            self._respond("Authorization failed. You can close this tab.")
            return

        _CallbackHandler.auth_code = params.get("code", [None])[0]
        _CallbackHandler.auth_state = params.get("state", [None])[0]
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
        pass  # Suppress HTTP server logs


def authorize(client_id: str, scopes: list[str] | None = None) -> str:
    """Start local HTTP server, open browser, wait for auth code.

    Args:
        client_id: OAuth app client ID
        scopes: OAuth scopes (defaults to DEFAULT_SCOPES)

    Returns:
        Authorization code string

    Raises:
        RuntimeError: On authorization failure
    """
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

    # Reset handler state
    _CallbackHandler.auth_code = None
    _CallbackHandler.auth_state = None
    _CallbackHandler.error = None

    server = HTTPServer(("localhost", CALLBACK_PORT), _CallbackHandler)
    server.timeout = 120  # 2 minutes to complete auth

    print("Opening browser for Atlassian authorization...")
    print(f"  URL: {auth_url}")
    webbrowser.open(auth_url)
    print("Waiting for callback (timeout: 120s)...")

    # Handle one request (the callback)
    server.handle_request()
    server.server_close()

    if _CallbackHandler.error:
        raise RuntimeError(f"Authorization failed: {_CallbackHandler.error}")

    if not _CallbackHandler.auth_code:
        raise RuntimeError("No authorization code received (timeout?)")

    if _CallbackHandler.auth_state != state:
        raise RuntimeError("State mismatch - possible CSRF attack")

    return _CallbackHandler.auth_code


# -- Token exchange and refresh -----------------------------------------------


def exchange_code(client_id: str, client_secret: str, code: str) -> dict[str, Any]:
    """Exchange authorization code for tokens.

    Args:
        client_id: OAuth app client ID
        client_secret: OAuth app client secret
        code: Authorization code from callback

    Returns:
        Token response dict (access_token, refresh_token, expires_in, scope)

    Raises:
        RuntimeError: On exchange failure
    """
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
    """Fetch accessible resources to get cloud_id and site_url.

    Returns:
        (cloud_id, site_url) tuple. First site wins.

    Raises:
        RuntimeError: If no accessible resources found
    """
    resp = requests.get(
        ATLASSIAN_RESOURCES_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    resp.raise_for_status()
    sites = resp.json()

    if not sites:
        raise RuntimeError("No accessible Atlassian sites found")

    # Deduplicate by id (same site appears once per product)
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
    """Refresh an expired access token.

    Args:
        client_id: OAuth app client ID
        client_secret: OAuth app client secret
        refresh_tok: Current refresh token

    Returns:
        New token data dict, or None if refresh failed (token revoked)
    """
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


# -- Token file management ----------------------------------------------------


def save_token(data: dict[str, Any]) -> None:
    """Save token data to ~/.atlassian-tools/oauth.json with chmod 600.

    Adds computed expires_at for easy expiry checking.
    """
    if "expires_in" in data:
        data["expires_at"] = time.time() + data["expires_in"]

    OAUTH_DIR.mkdir(parents=True, exist_ok=True)
    OAUTH_TOKEN_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # Secure file permissions (owner read/write only)
    if hasattr(os, "chmod"):
        os.chmod(OAUTH_TOKEN_FILE, 0o600)


def load_token() -> dict[str, Any] | None:
    """Load token from file, auto-refresh if expired.

    Returns:
        Token data dict with valid access_token, or None if unavailable.
    """
    if not OAUTH_TOKEN_FILE.exists():
        return None

    try:
        data = json.loads(OAUTH_TOKEN_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None

    if not data.get("access_token"):
        return None

    # Check expiry
    expires_at = data.get("expires_at", 0)
    if time.time() >= expires_at - EXPIRY_BUFFER_SECONDS:
        # Token expired or about to expire - try refresh
        refresh_tok = data.get("refresh_token")
        client_id = os.getenv("ATLASSIAN_CLIENT_ID")
        client_secret = os.getenv("ATLASSIAN_CLIENT_SECRET")

        if not (refresh_tok and client_id and client_secret):
            # Can't refresh - return existing token (may still work)
            print(
                "Warning: OAuth token may be expired, but cannot refresh "
                "(missing ATLASSIAN_CLIENT_ID/SECRET or refresh_token)",
                file=sys.stderr,
            )
            return data

        new_data = refresh_token(client_id, client_secret, refresh_tok)
        if new_data is None:
            # Refresh failed - token likely revoked
            print(
                "Warning: OAuth token refresh failed (token may be revoked). "
                "Run: atlassian-tools auth login",
                file=sys.stderr,
            )
            delete_token()
            return None

        # Merge new tokens into existing data (preserve cloud_id, site_url)
        data["access_token"] = new_data["access_token"]
        if "refresh_token" in new_data:
            data["refresh_token"] = new_data["refresh_token"]
        if "expires_in" in new_data:
            data["expires_in"] = new_data["expires_in"]
        if "scope" in new_data:
            data["scope"] = new_data["scope"]

        save_token(data)

    return data


def delete_token() -> None:
    """Remove OAuth token file."""
    if OAUTH_TOKEN_FILE.exists():
        OAUTH_TOKEN_FILE.unlink()


def token_fingerprint(token: str) -> str:
    """Return short hash of token for display (first 8 chars of SHA-256)."""
    return hashlib.sha256(token.encode()).hexdigest()[:8]
