"""Pretty-print Jira REST API error bodies for CLI users.

Jira's 4xx responses come in two main shapes:

  {"errorMessages": ["something went wrong"], "errors": {}}
  {"errorMessages": [],                       "errors": {"priority": "..."}}

The default error string from `BaseAtlassianClient._raise_for_status`
just dumps the truncated JSON, leaving the user to mentally parse it.
This module turns that into one human line per field, plus an optional
"valid values" hint for known fields (priority today; extensible).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .client import JiraClient


def format_jira_error(
    status: int,
    body: str | None,
    *,
    client: JiraClient | None = None,
    project_key: str | None = None,
) -> str:
    """Turn a Jira 4xx body into something a human can read.

    Args:
        status: HTTP status code (400 / 404 mostly).
        body: Raw response text (may be JSON or anything).
        client: Optional client used to fetch valid values (priorities).
                When None, no "valid values" enrichment is attempted.
        project_key: Optional project key for project-scoped enrichment.

    Returns:
        A multi-line human-readable string. Falls back to the raw body
        when the JSON shape is unknown.
    """
    parsed = _try_parse(body)
    if parsed is None:
        return f"API error {status}: {(body or '')[:200]}"

    field_errors = parsed.get("errors") or {}
    top_messages = parsed.get("errorMessages") or []

    if isinstance(field_errors, dict) and field_errors:
        lines = [f"Validation error (HTTP {status}):"]
        for field, msg in field_errors.items():
            lines.append(f"  {field}: {msg}")

        hint = _enrich(field_errors, client=client, project_key=project_key)
        if hint:
            lines.append("")
            lines.append(hint)
        return "\n".join(lines)

    if isinstance(top_messages, list) and top_messages:
        joined = "; ".join(str(m) for m in top_messages)
        return f"API error {status}: {joined}"

    return f"API error {status}: {(body or '')[:200]}"


def _try_parse(body: str | None) -> dict[str, Any] | None:
    if not body:
        return None
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _enrich(
    field_errors: dict[str, Any],
    *,
    client: JiraClient | None,
    project_key: str | None,
) -> str | None:
    """Add 'valid values for this project' hints for known fields."""
    if client is None:
        return None

    if "priority" in field_errors:
        try:
            priorities = (
                client.get_project_priorities(project_key)
                if project_key
                else client.get_priorities()
            )
        except Exception:
            return None
        names = [p.get("name") for p in priorities if p.get("name")]
        if names:
            scope = f"for {project_key}" if project_key else "(site-level)"
            return f"Valid priorities {scope}: {', '.join(names)}"

    return None
