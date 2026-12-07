"""Shared exception hierarchy for Atlassian API interactions.

Confluence and Jira historically had parallel exception classes. This
module defines a single base (`AtlassianAPIError`) and one subclass per
HTTP error category. Platform-specific `ConfluenceAPIError` /
`JiraAPIError` retain their names as backward-compatible subclasses so
existing `except` clauses keep working.

The base class carries HTTP response context (`status_code`,
`response_text`) since both platforms need it; field naming is aligned
across subclasses to avoid the confluence/jira `response_text` vs
`response_body` drift.
"""

from __future__ import annotations


class AtlassianAPIError(Exception):
    """Base exception for any Atlassian REST API error."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        response_text: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.response_text = response_text
        super().__init__(message)


class AuthenticationError(AtlassianAPIError):
    """Authentication failed (HTTP 401)."""


class PermissionError(AtlassianAPIError):  # noqa: A001 -- intentional shadow
    """User lacks permission (HTTP 403)."""


class NotFoundError(AtlassianAPIError):
    """Resource not found (HTTP 404)."""


class ConflictError(AtlassianAPIError):
    """Generic resource conflict (HTTP 409). Prefer `VersionConflictError`
    when the conflict is specifically about a stale version number."""


class VersionConflictError(ConflictError):
    """Update rejected because the client's version is stale (HTTP 409)."""


class ValidationError(AtlassianAPIError):
    """Request payload rejected as invalid (HTTP 400)."""
