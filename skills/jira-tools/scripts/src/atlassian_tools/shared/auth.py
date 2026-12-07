"""Unified credential loading for Atlassian tools.

Supports dual auth with priority: OAuth file > OAuth env vars > Basic Auth.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass

from .oauth import load_token


@dataclass
class AtlassianCredentials:
    """Resolved credentials for Atlassian API access."""

    auth_type: str  # "oauth" | "basic"
    # OAuth fields (when auth_type == "oauth")
    access_token: str | None = None
    cloud_id: str | None = None
    site_url: str | None = None
    # Basic Auth fields (when auth_type == "basic")
    domain: str | None = None
    email: str | None = None
    api_token: str | None = None


def default_site_url() -> str | None:
    """ATLASSIAN_SITE_URL, else https://$ATLASSIAN_DOMAIN, else None."""
    site_url = os.getenv("ATLASSIAN_SITE_URL")
    if site_url:
        return site_url
    domain = os.getenv("ATLASSIAN_DOMAIN")
    return f"https://{domain}" if domain else None


def load_credentials(*, silent: bool = False) -> AtlassianCredentials:
    """Load credentials with priority: OAuth file > OAuth env > Basic Auth.

    1. OAuth file: ~/.atlassian-tools/oauth.json (from ``auth login``)
    2. OAuth env: ATLASSIAN_TOKEN + ATLASSIAN_CLOUD_ID (injected by external systems)
    3. Basic Auth: ATLASSIAN_EMAIL + ATLASSIAN_API_TOKEN

    Basic Auth also requires ATLASSIAN_DOMAIN (no default).
    ATLASSIAN_SITE_URL defaults to https://$ATLASSIAN_DOMAIN.

    Args:
        silent: If True, return None-ish credentials instead of sys.exit on failure.

    Returns:
        AtlassianCredentials with resolved auth method.
    """
    # Priority 1: OAuth token file
    token_data = load_token()
    if token_data and token_data.get("access_token") and token_data.get("cloud_id"):
        return AtlassianCredentials(
            auth_type="oauth",
            access_token=token_data["access_token"],
            cloud_id=token_data["cloud_id"],
            site_url=token_data.get("site_url") or default_site_url(),
        )

    # Priority 2: OAuth env vars (e.g., injected by external system)
    env_token = os.getenv("ATLASSIAN_TOKEN")
    env_cloud_id = os.getenv("ATLASSIAN_CLOUD_ID")
    if env_token and env_cloud_id:
        return AtlassianCredentials(
            auth_type="oauth",
            access_token=env_token,
            cloud_id=env_cloud_id,
            site_url=default_site_url(),
        )

    # Priority 3: Basic Auth env vars
    domain = os.getenv("ATLASSIAN_DOMAIN")
    email = os.getenv("ATLASSIAN_EMAIL")
    api_token = os.getenv("ATLASSIAN_API_TOKEN")

    if domain and email and api_token:
        return AtlassianCredentials(
            auth_type="basic",
            domain=domain,
            email=email,
            api_token=api_token,
        )

    # No credentials found
    if silent:
        return AtlassianCredentials(auth_type="none")

    if email and api_token:
        print(
            "Error: ATLASSIAN_DOMAIN is not set (e.g. your-site.atlassian.net).",
            file=sys.stderr,
        )
        sys.exit(1)

    print("Error: No Atlassian credentials found.", file=sys.stderr)
    print("", file=sys.stderr)
    print("Option 1 - API Token (recommended for quick start):", file=sys.stderr)
    print("  Set in ~/.claude/settings.json:", file=sys.stderr)
    print(
        '  {"env": {"ATLASSIAN_DOMAIN": "your-site.atlassian.net",'
        ' "ATLASSIAN_EMAIL": "...", "ATLASSIAN_API_TOKEN": "..."}}',
        file=sys.stderr,
    )
    print(
        "  Get token: https://id.atlassian.com/manage-profile/security/api-tokens",
        file=sys.stderr,
    )
    print("", file=sys.stderr)
    print("Option 2 - OAuth (optional, requires setup):", file=sys.stderr)
    print("  atlassian-tools auth login", file=sys.stderr)
    sys.exit(1)
