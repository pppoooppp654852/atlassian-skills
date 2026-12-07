from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.integration


def _skip_if_no_credentials() -> None:
    required = [
        "ATLASSIAN_DOMAIN",
        "ATLASSIAN_EMAIL",
        "ATLASSIAN_API_TOKEN",
        "JIRA_TEST_PROJECT_KEY",
    ]
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        pytest.skip(
            "Missing env vars: " + ", ".join(missing) + ". "
            "See tests/README.md for JIRA_TEST_PROJECT_KEY (sandbox project)."
        )


def _ts() -> str:
    return str(int(time.time()))


_TERMINAL_STATUSES = ("Cancelled", "Done", "Closed", "Resolved")


def _best_effort_cleanup(commands: Any, issue_key: str) -> None:
    try:
        commands.delete_issue(issue_key)
        return
    except Exception as e:
        print(
            f"[teardown] delete_issue({issue_key}) failed ({type(e).__name__}: {e}); falling back to transition"
        )
    try:
        transitions = commands.client.get_transitions(issue_key)
        by_name = {t["name"]: t["id"] for t in transitions}
        for name in _TERMINAL_STATUSES:
            if name in by_name:
                commands.client.transition_issue(issue_key, by_name[name])
                return
        print(
            f"[teardown] Could not delete or close {issue_key}; "
            f"leaving in its current state."
        )
    except Exception as e:
        print(f"[teardown] Failed to clean up {issue_key}: {e}")


@pytest.fixture(scope="session")
def client() -> Any:
    _skip_if_no_credentials()
    from atlassian_tools.jira_client.client import JiraClient

    return JiraClient(
        os.environ["ATLASSIAN_DOMAIN"],
        os.environ["ATLASSIAN_EMAIL"],
        os.environ["ATLASSIAN_API_TOKEN"],
    )


@pytest.fixture(scope="session")
def commands(client: Any) -> Any:
    from atlassian_tools.jira_client.commands import JiraCommands
    from atlassian_tools.jira_client.storage import IssueStorage

    tmpdir = tempfile.mkdtemp(prefix="jira-e2e-")
    return JiraCommands(client=client, storage=IssueStorage(storage_dir=tmpdir))


@pytest.fixture()
def project_key() -> str:
    return os.environ["JIRA_TEST_PROJECT_KEY"]


class TestReadOnlyContract:
    def test_get_current_user(self, client: Any) -> None:
        user = client.get_current_user()
        assert user.get("accountId")
        assert user.get("displayName")

    def test_list_issue_types(self, client: Any, project_key: str) -> None:
        types = client.get_issue_types(project_key)
        assert len(types) > 0
        for t in types:
            assert "id" in t
            assert "name" in t


class TestIssueRoundtrip:
    @pytest.fixture()
    def created_issue(self, commands: Any, project_key: str) -> Any:
        summary = f"[e2e-test] roundtrip {_ts()}"
        created = commands.create_ticket(
            project_key=project_key,
            issue_type="Task",
            summary=summary,
            description="Created by Jira integration test suite.",
        )
        yield created
        _best_effort_cleanup(commands, created["key"])

    def test_create_returns_key_and_url(self, created_issue: dict[str, Any]) -> None:
        assert created_issue["key"]
        assert created_issue["url"].startswith("https://")

    def test_update_summary(self, commands: Any, created_issue: dict[str, Any]) -> None:
        new_summary = f"[e2e-test] updated {_ts()}"
        result = commands.update_ticket(created_issue["key"], summary=new_summary)
        assert "summary" in result["updated_fields"]

    def test_add_comment(self, commands: Any, created_issue: dict[str, Any]) -> None:
        result = commands.add_comment(created_issue["key"], "E2E comment body")
        assert result["id"]

    def test_transition_to_available_status(
        self, commands: Any, created_issue: dict[str, Any]
    ) -> None:
        transitions = commands.client.get_transitions(created_issue["key"])
        assert len(transitions) > 0
        target_status = transitions[0]["name"]
        commands.transition_ticket(created_issue["key"], target_status)


class TestLocalStorageRoundtrip:
    def test_get_issue_info_saves_to_storage(
        self, commands: Any, project_key: str
    ) -> None:
        summary = f"[e2e-test] storage {_ts()}"
        created = commands.create_ticket(
            project_key=project_key,
            issue_type="Task",
            summary=summary,
        )
        try:
            first = commands.get_issue_info(created["key"])
            assert first["was_cached"] is False
            assert Path(first["folder_path"]).exists()

            second = commands.get_issue_info(created["key"])
            assert second["was_cached"] is True
        finally:
            _best_effort_cleanup(commands, created["key"])

class TestSearch:
    def test_search_by_project(self, commands: Any, project_key: str) -> None:
        results = commands.search_issues(f"project = {project_key}", max_results=5)
        assert isinstance(results, list)
