from __future__ import annotations

from ..shared.exceptions import AtlassianAPIError


class JiraAPIError(AtlassianAPIError):
    pass


class AuthenticationError(JiraAPIError):
    pass


class PermissionError(JiraAPIError):
    pass


class NotFoundError(JiraAPIError):
    pass


class ValidationError(JiraAPIError):
    pass


class ConflictError(JiraAPIError):
    pass
