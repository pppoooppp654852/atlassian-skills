from __future__ import annotations

from ..shared.exceptions import AtlassianAPIError


class ConfluenceAPIError(AtlassianAPIError):
    pass


class AuthenticationError(ConfluenceAPIError):
    pass


class PermissionError(ConfluenceAPIError):
    pass


class NotFoundError(ConfluenceAPIError):
    pass


class VersionConflictError(ConfluenceAPIError):
    pass
