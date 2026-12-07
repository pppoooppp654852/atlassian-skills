"""Tests for the shared exception hierarchy.

Scope limited to **behavioural** invariants -- the previous tests
asserted things like `issubclass(AuthenticationError, AtlassianAPIError)`
which is exactly what the `class AuthenticationError(AtlassianAPIError)`
declaration says. Those were self-tests, not behaviour tests, and are
gone.

What remains:
- A single shared base catches raises from either platform (the whole
  point of the hierarchy).
- `JiraAPIError.response_body` property alias is readable AND writable
  (kept for callers who read the old field name).
"""

from __future__ import annotations

import pytest
from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError
from atlassian_tools.jira_client.exceptions import JiraAPIError
from atlassian_tools.shared.exceptions import AtlassianAPIError


def test_shared_base_catches_confluence_and_jira() -> None:
    """The whole point of the hierarchy: one `except AtlassianAPIError`
    handler covers errors raised from either platform."""
    with pytest.raises(AtlassianAPIError):
        raise ConfluenceAPIError("confluence side")
    with pytest.raises(AtlassianAPIError):
        raise JiraAPIError("jira side")


def test_platform_bases_stay_isolated() -> None:
    """Catching ConfluenceAPIError must NOT swallow JiraAPIError so
    platform-specific handlers keep working."""
    with pytest.raises(JiraAPIError):
        try:
            raise JiraAPIError("jira side")
        except ConfluenceAPIError:
            pytest.fail("JiraAPIError leaked into ConfluenceAPIError handler")


class TestJiraResponseBodyAlias:
    """JiraAPIError.response_body is a read/write property aliased to
    the shared base's `response_text` field. Pre-refactor code reading
    `err.response_body` must keep working.
    """

    def test_read(self) -> None:
        err = JiraAPIError("fail", status_code=500, response_text="body")
        assert err.response_body == "body"

    def test_write_propagates_to_response_text(self) -> None:
        err = JiraAPIError("fail", status_code=500, response_text="old")
        err.response_body = "new"
        assert err.response_text == "new"
        assert err.response_body == "new"
