"""Auth CLI - OAuth 2.0 setup and management for Atlassian tools.

Commands:
  login     Start OAuth 2.0 authorization flow (opens browser)
  status    Show current authentication method and details
  logout    Remove stored OAuth tokens
  export    Print OAuth credentials as env vars or JSON
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .shared.auth import default_site_url, load_credentials
from .shared.oauth import (
    OAUTH_TOKEN_FILE,
    authorize,
    delete_token,
    exchange_code,
    fetch_cloud_info,
    load_token,
    save_token,
    token_fingerprint,
)


def cmd_login(args: argparse.Namespace) -> None:
    """Start OAuth 2.0 (3LO) authorization flow."""
    client_id = os.getenv("ATLASSIAN_CLIENT_ID")
    client_secret = os.getenv("ATLASSIAN_CLIENT_SECRET")

    if not client_id or not client_secret:
        print(
            "Error: ATLASSIAN_CLIENT_ID and ATLASSIAN_CLIENT_SECRET required.",
            file=sys.stderr,
        )
        print("", file=sys.stderr)
        print("Set in ~/.claude/settings.json:", file=sys.stderr)
        print(
            '  {"env": {"ATLASSIAN_CLIENT_ID": "...", "ATLASSIAN_CLIENT_SECRET": "..."}}',
            file=sys.stderr,
        )
        print("", file=sys.stderr)
        print(
            "Register an OAuth app: https://developer.atlassian.com/console/myapps/",
            file=sys.stderr,
        )
        sys.exit(1)

    # Step 1: Authorize (opens browser, waits for callback)
    try:
        code = authorize(client_id)
    except RuntimeError as e:
        print(f"Authorization failed: {e}", file=sys.stderr)
        sys.exit(1)

    # Step 2: Exchange code for tokens
    print("Exchanging authorization code for tokens...")
    try:
        token_data = exchange_code(client_id, client_secret, code)
    except RuntimeError as e:
        print(f"Token exchange failed: {e}", file=sys.stderr)
        sys.exit(1)

    # Step 3: Fetch cloud info (cloud_id, site_url)
    print("Fetching Atlassian site information...")
    try:
        cloud_id, site_url = fetch_cloud_info(token_data["access_token"])
    except RuntimeError as e:
        print(f"Failed to fetch site info: {e}", file=sys.stderr)
        sys.exit(1)

    # Step 4: Save token
    token_data["cloud_id"] = cloud_id
    token_data["site_url"] = site_url
    save_token(token_data)

    print("\nOAuth login successful!")
    print(f"  Site: {site_url}")
    print(f"  Cloud ID: {cloud_id}")
    print(f"  Token saved: {OAUTH_TOKEN_FILE}")
    print(f"  Scopes: {token_data.get('scope', 'N/A')}")


def cmd_status(args: argparse.Namespace) -> None:
    """Show current authentication method and details."""
    creds = load_credentials(silent=True)

    if creds.auth_type == "oauth":
        token_data = load_token()
        expires_at = token_data.get("expires_at", 0) if token_data else 0
        remaining = max(0, int(expires_at - time.time()))
        minutes = remaining // 60

        print("Auth method: OAuth 2.0")
        if creds.access_token:
            print(f"  Token: ...{token_fingerprint(creds.access_token)}")
        print(f"  Cloud ID: {creds.cloud_id}")
        print(f"  Site: {creds.site_url}")
        if token_data:
            print(f"  Scopes: {token_data.get('scope', 'N/A')}")
            if remaining > 0:
                print(f"  Expires in: {minutes}m")
            else:
                print("  Status: expired (will auto-refresh on next use)")
            has_refresh = bool(token_data.get("refresh_token"))
            print(f"  Refresh token: {'yes' if has_refresh else 'no'}")
        print(f"  Token file: {OAUTH_TOKEN_FILE}")

    elif creds.auth_type == "basic":
        print("Auth method: API Token (Basic Auth)")
        print(f"  Domain: {creds.domain}")
        print(f"  Email: {creds.email}")
        if creds.api_token:
            print(f"  Token: ...{creds.api_token[-4:]}")

    else:
        print("Auth method: none")
        print("  No credentials configured.")
        print("  Run: atlassian-tools auth login (OAuth)")
        print(
            "  Or set ATLASSIAN_DOMAIN + ATLASSIAN_EMAIL + ATLASSIAN_API_TOKEN (Basic Auth)"
        )


def cmd_logout(args: argparse.Namespace) -> None:
    """Remove stored OAuth tokens."""
    if not OAUTH_TOKEN_FILE.exists():
        print("No OAuth token found. Nothing to remove.")
        return

    delete_token()
    print(f"OAuth token removed: {OAUTH_TOKEN_FILE}")
    print("Will fall back to API Token auth if configured.")


def cmd_export(args: argparse.Namespace) -> None:
    """Export OAuth credentials as env vars or JSON."""
    token_data = load_token()
    if not token_data:
        print("No OAuth token found. Run: atlassian-tools auth login", file=sys.stderr)
        sys.exit(1)

    if args.json:
        print(json.dumps(token_data, indent=2))
    else:
        access_token = token_data.get("access_token", "")
        cloud_id = token_data.get("cloud_id", "")
        site_url = token_data.get("site_url") or default_site_url() or ""
        print(f'export ATLASSIAN_TOKEN="{access_token}"')
        print(f'export ATLASSIAN_CLOUD_ID="{cloud_id}"')
        print(f'export ATLASSIAN_SITE_URL="{site_url}"')


def main() -> None:
    """Auth CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="atlassian-tools auth",
        description="OAuth 2.0 setup and management",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("login", help="Start OAuth 2.0 authorization flow")
    subparsers.add_parser("status", help="Show current auth method and details")
    subparsers.add_parser("logout", help="Remove stored OAuth tokens")

    export_parser = subparsers.add_parser(
        "export", help="Export OAuth credentials as env vars"
    )
    export_parser.add_argument(
        "--json", action="store_true", help="Output as JSON instead of env vars"
    )

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    commands = {
        "login": cmd_login,
        "status": cmd_status,
        "logout": cmd_logout,
        "export": cmd_export,
    }
    commands[args.command](args)
