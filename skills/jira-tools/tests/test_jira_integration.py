"""Live-API integration tests for the Jira side.

Mirrors test_integration.py's shape for Confluence: opt-in via the
`integration` marker, skipped when credentials are absent. To run:

    ATLASSIAN_DOMAIN=your.atlassian.net \
    ATLASSIAN_EMAIL=you@example.com \
    ATLASSIAN_API_TOKEN=... \
    JIRA_TEST_PROJECT_KEY=SANDBOX \
    uvx --from scripts --with pytest pytest tests/test_jira_integration.py \
      -v -m integration

The project key must point to a sandbox project you are willing to
create and delete issues in. Each test creates a fresh issue keyed by
timestamp so concurrent runs don't collide; all created issues are
cleaned up in teardown.

These tests don't contribute to the default coverage gate (they are
deselected by `-m "not integration"`), but CI can opt in via a second
job to verify the HTTP contract against the real Jira API.
"""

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
            "See docstring for JIRA_TEST_PROJECT_KEY (sandbox project)."
        )


def _ts() -> str:
    """Timestamp suffix so concurrent runs don't collide on summaries."""
    return str(int(time.time()))


# Fallback terminal statuses tried in order when a sandbox project
# denies `delete_issue`. Every workflow has at least one of these.
_TERMINAL_STATUSES = ("Cancelled", "Done", "Closed", "Resolved")


def _best_effort_cleanup(commands: Any, issue_key: str) -> None:
    """Tear down an issue without assuming we have delete permission.

    Sandbox projects (like TEST) commonly deny delete to prevent
    accidental data loss. Try DELETE first; on 403 fall back to
    transitioning the issue to a terminal status so abandoned tickets
    don't clutter the active board. Never raises -- a teardown that
    raises masks the real test failure.
    """
    try:
        commands.delete_issue(issue_key)
        return
    except Exception as e:
        # A bare swallow would hide a real bug (wrong arg type, network
        # outage, etc.) behind the expected-403 case. Surface the reason
        # so teardown logs stay diagnostic.
        print(
            f"[teardown] delete_issue({issue_key}) failed ({type(e).__name__}: {e}); falling back to transition"
        )
    # Transition fallback.
    try:
        transitions = commands.client.get_transitions(issue_key)
        by_name = {t["name"]: t["id"] for t in transitions}
        for name in _TERMINAL_STATUSES:
            if name in by_name:
                commands.client.transition_issue(issue_key, by_name[name])
                return
        # No terminal transition available; best we can do is leak.
        print(
            f"[teardown] Could not delete or close {issue_key}; "
            f"leaving in its current state."
        )
    except Exception as e:  # pragma: no cover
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


# ──────────────────────────────────────────────
# Read-only contract checks
# ──────────────────────────────────────────────


class TestReadOnlyContract:
    def test_connection_succeeds(self, client: Any) -> None:
        """Smoke: credentials + base URL combine into a valid session."""
        assert client.test_connection() is True

    def test_get_current_user(self, client: Any) -> None:
        user = client.get_current_user()
        assert user.get("accountId")
        assert user.get("displayName")

    def test_list_issue_types(self, client: Any, project_key: str) -> None:
        """Every project has at least one issue type; the payload shape
        must include {id, name} per issue type so create_ticket can
        resolve the type by name."""
        types = client.get_issue_types(project_key)
        assert len(types) > 0
        for t in types:
            assert "id" in t
            assert "name" in t


# ──────────────────────────────────────────────
# Create -> update -> transition -> delete roundtrip
# ──────────────────────────────────────────────


class TestIssueRoundtrip:
    """The full write-side contract against real Jira: create the
    ticket, update a field, transition it, delete it. Each test owns
    its own issue so state is isolated."""

    @pytest.fixture()
    def created_issue(self, commands: Any, project_key: str) -> Any:
        """Create a fresh issue; delete it in teardown regardless of
        test outcome so even assertion failures don't leak state."""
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
        """Transition to whatever the FIRST available transition is.
        Every workflow has at least one valid transition from the
        initial status."""
        transitions = commands.client.get_transitions(created_issue["key"])
        assert len(transitions) > 0
        target_status = transitions[0]["name"]
        commands.transition_ticket(created_issue["key"], target_status)


# ──────────────────────────────────────────────
# Local storage roundtrip with the real API
# ──────────────────────────────────────────────


class TestLocalStorageRoundtrip:
    def test_get_issue_info_saves_to_storage(
        self, commands: Any, project_key: str
    ) -> None:
        """get_issue_info on a newly-created issue fetches + caches +
        returns the envelope. A second call short-circuits via cache."""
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

    def test_list_local_issues_includes_created(
        self, commands: Any, project_key: str
    ) -> None:
        summary = f"[e2e-test] list {_ts()}"
        created = commands.create_ticket(
            project_key=project_key,
            issue_type="Task",
            summary=summary,
        )
        try:
            commands.get_issue_info(created["key"])
            listed = commands.list_local_issues()
            assert created["key"] in [i["key"] for i in listed]
        finally:
            _best_effort_cleanup(commands, created["key"])


# ──────────────────────────────────────────────
# Search
# ──────────────────────────────────────────────


class TestSearch:
    def test_search_by_project(self, commands: Any, project_key: str) -> None:
        """Search the sandbox project; must return a list (possibly
        empty) without raising."""
        results = commands.search_issues(f"project = {project_key}", max_results=5)
        assert isinstance(results, list)
