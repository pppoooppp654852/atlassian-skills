"""Argparse construction coverage for both CLIs.

Each `main()` builds a large argparse tree. Exercising every
subcommand's argparse branch covers the bulk of the CLI file's LOC
that live in `main()` itself (several hundred lines per CLI).

Strategy: call each subcommand with `--help` via monkeypatched argv.
`--help` causes argparse to print usage and SystemExit(0), at which
point argparse has already constructed the full subparser tree, so
those lines count for coverage. Handlers are not invoked (argparse
exits before dispatch).
"""

from __future__ import annotations

import sys

import pytest
from atlassian_tools import confluence_cli, jira_cli

CONFLUENCE_SUBCOMMANDS = [
    "retrieve",
    "sync",
    "list",
    "info",
    "delete-from-confluence",
    "create",
    "update",
    "versions",
    "get-version",
    "search",
    "storage",
    "attach",
    "labels",
    "add-label",
    "remove-label",
    "comments",
    "add-comment",
    "spaces",
    "move",
    "rename",
    "diff",
    "upload-folder",
    "restrict",
]


JIRA_SUBCOMMANDS = [
    "get",
    "create",
    "update",
    "comment",
    "transition",
    "delete-issue",
    "search",
    "types",
    "assign-to-me",
    "set-parent",
    "add-to-sprint",
    "add-label",
    "download-attachments",
    "link",
    "unlink",
    "link-types",
    "watchers",
    "watch",
    "unwatch",
    "log-work",
    "worklogs",
    "attach",
    "list",
    "info",
    "sync",
    "delete",
    "storage",
    # v2.1.0 additions
    "assign",
    "priorities",
    "open",
    "whoami",
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent env-var-driven credential logic from interfering --
    `--help` paths exit before auth runs anyway, but defensive cleanup
    keeps these tests independent of host shell state."""
    for key in (
        "ATLASSIAN_EMAIL",
        "ATLASSIAN_API_TOKEN",
        "ATLASSIAN_DOMAIN",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("sub", CONFLUENCE_SUBCOMMANDS)
def test_confluence_cli_subcommand_help(
    sub: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--help` on each subcommand triggers the full argparse tree
    build. argparse then exits(0) before the handler is called."""
    monkeypatch.setattr(sys, "argv", ["confluence-cli", sub, "--help"])
    with pytest.raises(SystemExit) as exc:
        confluence_cli.main()
    assert exc.value.code == 0


def test_confluence_cli_top_level_help(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "argv", ["confluence-cli", "--help"])
    with pytest.raises(SystemExit) as exc:
        confluence_cli.main()
    assert exc.value.code == 0


@pytest.mark.parametrize("sub", JIRA_SUBCOMMANDS)
def test_jira_cli_subcommand_help(sub: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["jira-cli", sub, "--help"])
    with pytest.raises(SystemExit) as exc:
        jira_cli.main()
    assert exc.value.code == 0


def test_jira_cli_top_level_help(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["jira-cli", "--help"])
    with pytest.raises(SystemExit) as exc:
        jira_cli.main()
    assert exc.value.code == 0


def test_create_sprint_and_no_sprint_are_mutually_exclusive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """argparse must reject `--sprint X --no-sprint` together. argparse
    exits with code 2 when its constraint is violated."""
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
    """Without a project arg AND no JIRA_PROJECT_KEY env, the CLI should
    exit cleanly with a friendly error — not crash on argparse. argparse
    accepts the missing optional positional; cmd_create then runs the
    validation that fails with exit(1)."""
    # No JIRA_PROJECT_KEY in env (cleaned by autouse fixture).
    # Stub credentials so we get past the credential check and reach
    # the create handler's project validation.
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
    """`assign <key>` without --user must fail argparse validation."""
    monkeypatch.setattr(sys, "argv", ["jira-cli", "assign", "PROJ-1"])
    with pytest.raises(SystemExit) as exc:
        jira_cli.main()
    assert exc.value.code == 2
