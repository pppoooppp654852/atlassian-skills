"""Jira-specific exception aliases.

These classes exist for backward compatibility. New code should catch
the shared base classes from `atlassian_tools.shared.exceptions` when it
wants to handle either platform uniformly, and catch these subclasses
when it needs Jira-specific branches.
"""

from __future__ import annotations

from ..shared.exceptions import (
    AtlassianAPIError,
)
from ..shared.exceptions import (
    AuthenticationError as _SharedAuthenticationError,
)
from ..shared.exceptions import (
    ConflictError as _SharedConflictError,
)
from ..shared.exceptions import (
    NotFoundError as _SharedNotFoundError,
)
from ..shared.exceptions import (
    PermissionError as _SharedPermissionError,
)
from ..shared.exceptions import (
    ValidationError as _SharedValidationError,
)


class JiraAPIError(AtlassianAPIError):
    """Base exception for Jira API errors."""

    # Historical field name; kept as an alias so existing callers
    # accessing `err.response_body` still work. The canonical field on
    # the shared base is `response_text`.
    @property
    def response_body(self) -> str | None:
        return self.response_text

    @response_body.setter
    def response_body(self, value: str | None) -> None:
        self.response_text = value


class AuthenticationError(_SharedAuthenticationError, JiraAPIError):
    """Authentication failed (401)."""


class JiraPermissionError(_SharedPermissionError, JiraAPIError):
    """Insufficient permissions (403)."""


# Backwards compatibility alias
PermissionError = JiraPermissionError  # noqa: A001 -- intentional shadow


class NotFoundError(_SharedNotFoundError, JiraAPIError):
    """Resource not found (404)."""


class ValidationError(_SharedValidationError, JiraAPIError):
    """Invalid request data (400)."""


class ConflictError(_SharedConflictError, JiraAPIError):
    """Resource conflict (409)."""
