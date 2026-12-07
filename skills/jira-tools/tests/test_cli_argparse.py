from __future__ import annotations

import sys

import pytest
from atlassian_tools import jira_cli


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "ATLASSIAN_EMAIL",
        "ATLASSIAN_API_TOKEN",
        "ATLASSIAN_DOMAIN",
    ):
        monkeypatch.delenv(key, raising=False)


def test_create_sprint_and_no_sprint_are_mutually_exclusive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "jira-cli",
            "create",
            "PROJ",
            "Task",
            "Summary",
            "--sprint",
            "Sprint 1",
            "--no-sprint",
        ],
    )
    with pytest.raises(SystemExit) as exc:
        jira_cli.main()
    assert exc.value.code == 2


def test_create_project_arg_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ATLASSIAN_EMAIL", "a@b.com")
    monkeypatch.setenv("ATLASSIAN_API_TOKEN", "t")
    monkeypatch.setattr(
        sys,
        "argv",
        ["jira-cli", "create", "Task", "Summary"],
    )
    with pytest.raises(SystemExit) as exc:
        jira_cli.main()
    assert exc.value.code == 1


def test_assign_requires_user_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["jira-cli", "assign", "PROJ-1"])
    with pytest.raises(SystemExit) as exc:
        jira_cli.main()
    assert exc.value.code == 2
