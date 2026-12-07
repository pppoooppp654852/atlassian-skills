"""Tests for ConfluenceCommands._retry_on_api_error status-code guard.

Previously the retry helper caught every ConfluenceAPIError and slept
1-2-4 seconds between attempts. A 404 or 401 therefore cost seven
seconds before the caller saw a deterministic failure. These tests lock
in the "only retry transient (None / 5xx) errors" contract.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from atlassian_tools.confluence_client.commands import ConfluenceCommands
from atlassian_tools.confluence_client.exceptions import (
    ConfluenceAPIError,
    NotFoundError,
)


def _mk_commands() -> ConfluenceCommands:
    return ConfluenceCommands(client=MagicMock(), storage=MagicMock())


class TestRetryGuard:
    def test_404_fails_fast_no_sleep(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """404 must NOT retry -- the resource genuinely is not there."""
        slept: list[float] = []
        monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
        attempts = {"n": 0}

        def flaky() -> None:
            attempts["n"] += 1
            raise NotFoundError("nope", status_code=404)

        with pytest.raises(NotFoundError):
            _mk_commands()._retry_on_api_error(flaky, max_attempts=3)

        assert attempts["n"] == 1
        assert slept == []

    def test_401_fails_fast_no_sleep(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """401 must NOT retry -- bad credentials won't become good."""
        slept: list[float] = []
        monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
        attempts = {"n": 0}

        def flaky() -> None:
            attempts["n"] += 1
            raise ConfluenceAPIError("unauthorized", status_code=401)

        with pytest.raises(ConfluenceAPIError):
            _mk_commands()._retry_on_api_error(flaky, max_attempts=3)

        assert attempts["n"] == 1
        assert slept == []

    def test_500_retries_three_times(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """5xx is transient -- retry until max_attempts."""
        slept: list[float] = []
        monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
        attempts = {"n": 0}

        def flaky() -> None:
            attempts["n"] += 1
            raise ConfluenceAPIError("server boom", status_code=500)

        with pytest.raises(ConfluenceAPIError):
            _mk_commands()._retry_on_api_error(flaky, max_attempts=3)

        assert attempts["n"] == 3
        # Backoff 1s + 2s between the three attempts; the 4s is only
        # reached on max_attempts > 3.
        assert slept == [1, 2]

    def test_5xx_then_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A transient 5xx that recovers should return the success value."""
        monkeypatch.setattr("time.sleep", lambda s: None)
        attempts = {"n": 0}

        def flaky() -> str:
            attempts["n"] += 1
            if attempts["n"] < 2:
                raise ConfluenceAPIError("hiccup", status_code=503)
            return "ok"

        result = _mk_commands()._retry_on_api_error(flaky, max_attempts=3)
        assert result == "ok"
        assert attempts["n"] == 2

    def test_network_error_none_status_retries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Network-level failures have status_code=None and should retry."""
        monkeypatch.setattr("time.sleep", lambda s: None)
        attempts = {"n": 0}

        def flaky() -> None:
            attempts["n"] += 1
            raise ConfluenceAPIError("dns fail")  # status_code=None

        with pytest.raises(ConfluenceAPIError):
            _mk_commands()._retry_on_api_error(flaky, max_attempts=3)

        assert attempts["n"] == 3
