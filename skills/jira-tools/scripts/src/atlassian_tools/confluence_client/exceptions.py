"""Confluence-specific exception aliases.

These classes exist for backward compatibility. New code should catch
the shared base classes from `atlassian_tools.shared.exceptions` when it
wants to handle either platform uniformly, and catch these subclasses
when it needs Confluence-specific branches.
"""

from __future__ import annotations

from ..shared.exceptions import (
    AtlassianAPIError,
)
from ..shared.exceptions import (
    AuthenticationError as _SharedAuthenticationError,
)
from ..shared.exceptions import (
    NotFoundError as _SharedNotFoundError,
)
from ..shared.exceptions import (
    PermissionError as _SharedPermissionError,
)
from ..shared.exceptions import (
    VersionConflictError as _SharedVersionConflictError,
)


class ConfluenceAPIError(AtlassianAPIError):
    """Base exception for Confluence API errors."""


class AuthenticationError(_SharedAuthenticationError, ConfluenceAPIError):
    """Authentication failed (401)."""


class ConfluencePermissionError(_SharedPermissionError, ConfluenceAPIError):
    """User lacks permission (403)."""


# Backwards compatibility alias
PermissionError = ConfluencePermissionError  # noqa: A001 -- intentional shadow


class NotFoundError(_SharedNotFoundError, ConfluenceAPIError):
    """Resource not found (404)."""


class VersionConflictError(_SharedVersionConflictError, ConfluenceAPIError):
    """Version conflict during update (409)."""


class ConversionError(Exception):
    """Raised when HTML/Markdown conversion fails.

    Not part of the shared HTTP hierarchy -- conversion happens locally.
    """

    def __init__(
        self, message: str, line: int | None = None, context: str | None = None
    ) -> None:
        self.message = message
        self.line = line
        self.context = context
        super().__init__(message)
