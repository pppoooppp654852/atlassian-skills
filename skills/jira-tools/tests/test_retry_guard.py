from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from atlassian_tools.confluence_client.commands import ConfluenceCommands
from atlassian_tools.confluence_client.exceptions import (
    ConfluenceAPIError,
)


def _mk_commands() -> ConfluenceCommands:
    return ConfluenceCommands(client=MagicMock(), storage=MagicMock())


class TestRetryGuard:
    def test_401_fails_fast_no_sleep(self, monkeypatch: pytest.MonkeyPatch) -> None:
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
        slept: list[float] = []
        monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
        attempts = {"n": 0}

        def flaky() -> None:
            attempts["n"] += 1
            raise ConfluenceAPIError("server boom", status_code=500)

        with pytest.raises(ConfluenceAPIError):
            _mk_commands()._retry_on_api_error(flaky, max_attempts=3)

        assert attempts["n"] == 3
        assert slept == [1, 2]

    def test_5xx_then_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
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
        monkeypatch.setattr("time.sleep", lambda s: None)
        attempts = {"n": 0}

        def flaky() -> None:
            attempts["n"] += 1
            raise ConfluenceAPIError("dns fail")

        with pytest.raises(ConfluenceAPIError):
            _mk_commands()._retry_on_api_error(flaky, max_attempts=3)

        assert attempts["n"] == 3
