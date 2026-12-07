"""Behavioural tests for jira_client/commands.py.

Uses MagicMock for `client` and a real (tmp_path) `IssueStorage` so
side-effects on disk are observable. Focuses on:

- get_issue_info: cache hit vs fetch path, envelope shape
- create_ticket: issue_type lookup, ADF description conversion,
  auto-assignee fallback, validation error on bad issue_type
- update_ticket: field-merge, no-op raises, auto-sync
- transition_ticket: status lookup, validation error on unknown
- add_comment, assign_to_me: auto-sync path
- search_issues / list_issue_types: pass-through shape
- delete_issue / delete_local_issue
- list_local_issues / show_issue_details
- get_issue_recursive: tree building + skip handling
- set_parent: Jira-specific parent rewrite
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from atlassian_tools.jira_client.commands import JiraCommands, UserResolutionError
from atlassian_tools.jira_client.exceptions import (
    NotFoundError,
    ValidationError,
)
from atlassian_tools.jira_client.storage import IssueStorage

# ──────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────


def _issue_dict(
    key: str = "PROJ-1",
    *,
    summary: str = "Test",
    status: str = "To Do",
    issue_type: str = "Task",
    parent: dict[str, str] | None = None,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "summary": summary,
        "status": {"name": status},
        "issuetype": {"name": issue_type},
        "project": {"key": key.split("-")[0]},
        "assignee": {"displayName": "Alice"},
        "reporter": {"displayName": "Bob"},
        "priority": {"name": "Medium"},
        "created": "2026-01-01T00:00:00.000+0000",
        "updated": "2026-01-02T00:00:00.000+0000",
    }
    if parent:
        fields["parent"] = parent
    return {"key": key, "id": key.replace("-", ""), "fields": fields}


def _make_commands(tmp_path: Path) -> tuple[MagicMock, IssueStorage, JiraCommands]:
    client = MagicMock()
    client.domain = "x.atlassian.net"
    client.get_current_user.return_value = {"accountId": "me-123"}
    storage = IssueStorage(storage_dir=str(tmp_path))
    commands = JiraCommands(client=client, storage=storage)
    return client, storage, commands


# ──────────────────────────────────────────────
# get_issue_info
# ──────────────────────────────────────────────


class TestGetIssueInfo:
    def test_fetches_and_saves(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        client.get_issue.return_value = _issue_dict("PROJ-1", summary="Hello")

        info = commands.get_issue_info("PROJ-1")

        assert info["key"] == "PROJ-1"
        assert info["summary"] == "Hello"
        assert info["was_cached"] is False
        assert info["url"] == "https://x.atlassian.net/browse/PROJ-1"
        assert storage.issue_exists("PROJ-1") is True

    def test_cache_hit_skips_fetch(self, tmp_path: Path) -> None:
        """When the issue is already on disk, the client must not be
        called -- that is the whole point of `was_cached`."""
        client, storage, commands = _make_commands(tmp_path)
        storage.save_issue(_issue_dict("PROJ-1"))

        info = commands.get_issue_info("PROJ-1")

        assert info["was_cached"] is True
        assert info["folder_path"].endswith("PROJ-1")
        client.get_issue.assert_not_called()

    def test_force_bypasses_cache(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        storage.save_issue(_issue_dict("PROJ-1", summary="Old"))
        client.get_issue.return_value = _issue_dict("PROJ-1", summary="New")

        info = commands.get_issue_info("PROJ-1", force=True)

        assert info["was_cached"] is False
        assert info["summary"] == "New"
        client.get_issue.assert_called_once_with("PROJ-1")

    def test_not_found_propagates(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.get_issue.side_effect = NotFoundError("nope", status_code=404)

        with pytest.raises(NotFoundError):
            commands.get_issue_info("X-999")


# ──────────────────────────────────────────────
# create_ticket
# ──────────────────────────────────────────────


class TestCreateTicket:
    def _mock_types(self, client: MagicMock) -> None:
        client.get_issue_types.return_value = [
            {"id": "10001", "name": "Task"},
            {"id": "10002", "name": "Bug"},
            {"id": "10003", "name": "Story"},
        ]

    def test_creates_with_resolved_type_id(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        self._mock_types(client)
        client.create_issue.return_value = {"key": "PROJ-42", "id": "99"}

        result = commands.create_ticket("PROJ", "Bug", "Broken thing")

        # The issue_type name maps to the matching id.
        client.create_issue.assert_called_once()
        kwargs = client.create_issue.call_args.kwargs
        assert kwargs["issue_type_id"] == "10002"
        assert kwargs["summary"] == "Broken thing"
        assert result["url"] == "https://x.atlassian.net/browse/PROJ-42"

    def test_case_insensitive_type_lookup(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        self._mock_types(client)
        client.create_issue.return_value = {"key": "PROJ-1", "id": "1"}

        commands.create_ticket("PROJ", "STORY", "s")

        kwargs = client.create_issue.call_args.kwargs
        assert kwargs["issue_type_id"] == "10003"

    def test_unknown_type_raises_validation_error(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        self._mock_types(client)

        with pytest.raises(ValidationError) as err:
            commands.create_ticket("PROJ", "Epic", "x")
        assert "Epic" in str(err.value)
        # Available list should mention the valid names.
        assert "Task" in str(err.value)

    def test_auto_assigns_to_current_user_when_no_assignee(
        self, tmp_path: Path
    ) -> None:
        client, _, commands = _make_commands(tmp_path)
        self._mock_types(client)
        client.create_issue.return_value = {"key": "PROJ-1", "id": "1"}

        commands.create_ticket("PROJ", "Task", "x")

        kwargs = client.create_issue.call_args.kwargs
        assert kwargs["assignee"] == {"accountId": "me-123"}

    def test_description_converted_to_adf(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        self._mock_types(client)
        client.create_issue.return_value = {"key": "PROJ-1", "id": "1"}

        commands.create_ticket("PROJ", "Task", "x", description="# Heading\nBody")

        kwargs = client.create_issue.call_args.kwargs
        adf = kwargs["description"]
        # Minimal sanity: real ADF has `type: doc` at the root.
        assert adf["type"] == "doc"

    def test_labels_and_priority_forwarded(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        self._mock_types(client)
        client.create_issue.return_value = {"key": "PROJ-1", "id": "1"}

        commands.create_ticket(
            "PROJ", "Task", "x", priority="High", labels=["tpa", "bug"]
        )

        kwargs = client.create_issue.call_args.kwargs
        assert kwargs["priority"] == {"name": "High"}
        assert kwargs["labels"] == ["tpa", "bug"]


# ──────────────────────────────────────────────
# update_ticket / assign_to_me / add_comment
# ──────────────────────────────────────────────


class TestUpdateFlow:
    def test_update_merges_only_provided_fields(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.get_issue.return_value = _issue_dict("PROJ-1")

        commands.update_ticket("PROJ-1", summary="New title", priority="Low")

        sent = client.update_issue.call_args.args[1]
        assert set(sent.keys()) == {"summary", "priority"}
        assert sent["summary"] == "New title"
        assert sent["priority"] == {"name": "Low"}

    def test_update_with_no_fields_raises(self, tmp_path: Path) -> None:
        _, _, commands = _make_commands(tmp_path)
        with pytest.raises(ValueError):
            commands.update_ticket("PROJ-1")

    def test_update_auto_syncs_local(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        client.get_issue.return_value = _issue_dict("PROJ-1", summary="Synced")

        commands.update_ticket("PROJ-1", summary="Synced")

        assert storage.issue_exists("PROJ-1")
        assert storage.load_issue("PROJ-1")["summary"] == "Synced"

    def test_update_skip_local_sync(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)

        commands.update_ticket("PROJ-1", summary="X", update_local=False)

        # No fetch happened; no save happened.
        client.get_issue.assert_not_called()
        assert storage.issue_exists("PROJ-1") is False

    def test_assign_to_me_syncs(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        client.get_issue.return_value = _issue_dict("PROJ-1")

        result = commands.assign_to_me("PROJ-1")

        assert result["assigned"] is True
        # v2.1.0: now uses the dedicated PUT /assignee endpoint, not a
        # generic fields update — some permission schemes accept the
        # former but reject the latter.
        client.assign_issue.assert_called_once_with("PROJ-1", "me-123")
        client.update_issue.assert_not_called()
        assert storage.issue_exists("PROJ-1")

    def test_add_comment_passes_through(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        client.add_comment.return_value = {"id": "cmt-1"}
        client.get_issue.return_value = _issue_dict("PROJ-1")

        result = commands.add_comment("PROJ-1", "hi there")

        client.add_comment.assert_called_once_with("PROJ-1", "hi there")
        assert result["id"] == "cmt-1"
        assert storage.issue_exists("PROJ-1")


# ──────────────────────────────────────────────
# transition_ticket
# ──────────────────────────────────────────────


class TestTransition:
    def test_transitions_by_status_name(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.get_transitions.return_value = [
            {"id": "11", "name": "To Do"},
            {"id": "21", "name": "In Progress"},
            {"id": "31", "name": "Done"},
        ]
        client.get_issue.return_value = _issue_dict("PROJ-1")

        commands.transition_ticket("PROJ-1", "In Progress")

        client.transition_issue.assert_called_once_with("PROJ-1", "21")

    def test_unknown_transition_raises(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.get_transitions.return_value = [
            {"id": "11", "name": "To Do"},
            {"id": "31", "name": "Done"},
        ]

        with pytest.raises(ValidationError) as err:
            commands.transition_ticket("PROJ-1", "Blocked")
        assert "Blocked" in str(err.value)


# ──────────────────────────────────────────────
# list / sync / delete / search
# ──────────────────────────────────────────────


class TestListingsAndSearch:
    def test_list_local_issues_returns_storage_contents(self, tmp_path: Path) -> None:
        _, storage, commands = _make_commands(tmp_path)
        storage.save_issue(_issue_dict("PROJ-1"))
        storage.save_issue(_issue_dict("PROJ-2"))

        listed = commands.list_local_issues()
        assert {i["key"] for i in listed} == {"PROJ-1", "PROJ-2"}

    def test_sync_issue_fetches_and_saves(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        client.get_issue.return_value = _issue_dict("PROJ-1", summary="Fresh")

        commands.sync_issue("PROJ-1")

        assert storage.issue_exists("PROJ-1")
        assert storage.load_issue("PROJ-1")["summary"] == "Fresh"

    def test_show_issue_details_reads_storage(self, tmp_path: Path) -> None:
        _, storage, commands = _make_commands(tmp_path)
        storage.save_issue(_issue_dict("PROJ-1"))

        details = commands.show_issue_details("PROJ-1")
        assert details is not None
        assert details["key"] == "PROJ-1"

    def test_show_issue_details_missing_returns_none(self, tmp_path: Path) -> None:
        _, _, commands = _make_commands(tmp_path)
        assert commands.show_issue_details("X-999") is None

    def test_delete_local_issue(self, tmp_path: Path) -> None:
        _, storage, commands = _make_commands(tmp_path)
        storage.save_issue(_issue_dict("PROJ-1"))

        assert commands.delete_local_issue("PROJ-1") is True
        assert storage.issue_exists("PROJ-1") is False

    def test_delete_issue_remote_and_local(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        storage.save_issue(_issue_dict("PROJ-1"))

        result = commands.delete_issue("PROJ-1")

        client.delete_issue.assert_called_once_with("PROJ-1")
        assert result["deleted"] is True
        assert storage.issue_exists("PROJ-1") is False

    def test_search_issues_passes_jql(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.search_issues.return_value = {
            "issues": [_issue_dict("PROJ-1"), _issue_dict("PROJ-2")],
            "total": 2,
        }

        results = commands.search_issues("project = PROJ")

        assert len(results) == 2
        client.search_issues.assert_called_once()
        # Commands calls client.search_issues with JQL as a kwarg.
        assert client.search_issues.call_args.kwargs["jql"] == "project = PROJ"


# ──────────────────────────────────────────────
# get_issue_recursive
# ──────────────────────────────────────────────


class TestGetIssueRecursive:
    def test_builds_tree_from_issue_and_children(self, tmp_path: Path) -> None:
        """Recursive get should save the root plus every child and
        return a tree whose `skipped` list is empty when all fetch.

        Children are discovered via `client.search_children`, NOT the
        `fields.subtasks` array embedded in the parent response.
        """
        client, _, commands = _make_commands(tmp_path)
        root = _issue_dict("PROJ-1")
        child = _issue_dict("PROJ-2", parent={"key": "PROJ-1", "id": "0"})
        client.get_issue.side_effect = [root, child]
        # First call: children of PROJ-1 -> [PROJ-2]. Second: PROJ-2 has none.
        client.search_children.side_effect = [
            [
                {
                    "key": "PROJ-2",
                    "fields": {
                        "summary": "Child",
                        "status": {"name": "To Do"},
                        "issuetype": {"name": "Sub-task"},
                    },
                }
            ],
            [],
        ]

        result = commands.get_issue_recursive("PROJ-1")

        assert result["total"] == 2
        assert result["skipped"] == []
        assert result["tree"]["roots"][0]["key"] == "PROJ-1"

    def test_skips_on_permission_denied(self, tmp_path: Path) -> None:
        """When a descendant raises PermissionError, the key goes into
        `skipped` rather than aborting the whole walk."""
        from atlassian_tools.jira_client.exceptions import PermissionError as JiraPerm

        client, _, commands = _make_commands(tmp_path)
        root = _issue_dict("PROJ-1")
        client.get_issue.side_effect = [
            root,
            JiraPerm("denied", status_code=403),
        ]
        client.search_children.side_effect = [
            [
                {
                    "key": "PROJ-2",
                    "fields": {"summary": "Denied", "status": {"name": "To Do"}},
                }
            ],
            [],  # not reached because PROJ-2 raises first
        ]

        result = commands.get_issue_recursive("PROJ-1")

        assert "PROJ-2" in result["skipped"]
        assert result["skipped_count"] == 1


# ──────────────────────────────────────────────
# set_parent
# ──────────────────────────────────────────────


class TestSetParent:
    def test_set_new_parent(self, tmp_path: Path) -> None:
        client, storage, commands = _make_commands(tmp_path)
        client.get_issue.return_value = _issue_dict(
            "PROJ-2", parent={"key": "PROJ-1", "id": "1"}
        )

        result = commands.set_parent("PROJ-2", "PROJ-1")

        sent = client.update_issue.call_args.args[1]
        assert sent["parent"] == {"key": "PROJ-1"}
        assert result["parent_key"] == "PROJ-1"

    def test_clear_parent(self, tmp_path: Path) -> None:
        """Passing None must send `parent: null` to Jira so the link
        is removed, not just the local record."""
        client, storage, commands = _make_commands(tmp_path)
        client.get_issue.return_value = _issue_dict("PROJ-2")

        commands.set_parent("PROJ-2", None)

        sent = client.update_issue.call_args.args[1]
        assert sent["parent"] is None


# ──────────────────────────────────────────────
# get_storage_info
# ──────────────────────────────────────────────


def test_get_storage_info_delegates_to_storage(tmp_path: Path) -> None:
    _, storage, commands = _make_commands(tmp_path)
    storage.save_issue(_issue_dict("PROJ-1"))

    info = commands.get_storage_info()
    assert info["total_issues"] == 1


# ──────────────────────────────────────────────
# resolve_user_account_id + assign_user (v2.1.0)
# ──────────────────────────────────────────────


class TestResolveUserAccountId:
    def test_accountid_passes_through(self, tmp_path: Path) -> None:
        """A well-formed accountId is returned without hitting /user/search."""
        client, _, commands = _make_commands(tmp_path)
        result = commands.resolve_user_account_id(
            "712020:36485c61-aaaa-bbbb-cccc-dddddddddddd"
        )
        assert result == "712020:36485c61-aaaa-bbbb-cccc-dddddddddddd"
        client.search_users.assert_not_called()

    def test_single_match_returns_account_id(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = [
            {"accountId": "712020:aaa", "displayName": "Alice", "active": True}
        ]
        result = commands.resolve_user_account_id("alice@x.com")
        assert result == "712020:aaa"
        client.search_users.assert_called_once_with("alice@x.com", max_results=10)

    def test_zero_matches_raises(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = []
        with pytest.raises(UserResolutionError) as exc_info:
            commands.resolve_user_account_id("nobody@x.com")
        assert "No user matches" in str(exc_info.value)

    def test_multiple_matches_raises_with_candidates(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = [
            {
                "accountId": "712020:aaa",
                "displayName": "Alice",
                "emailAddress": "alice@x.com",
                "active": True,
            },
            {
                "accountId": "712020:bbb",
                "displayName": "Alex",
                "emailAddress": "alex@x.com",
                "active": True,
            },
        ]
        with pytest.raises(UserResolutionError) as exc_info:
            commands.resolve_user_account_id("al")
        err = exc_info.value
        assert "Multiple users" in str(err)
        # Candidate list should be exposed on the exception for callers
        assert len(err.candidates) == 2
        # Both displayNames should appear in the message
        assert "Alice" in str(err)
        assert "Alex" in str(err)

    def test_prefers_active_users_when_mix(self, tmp_path: Path) -> None:
        """If search returns active + inactive, pool to active only.
        Atlassian leaves deactivated accounts in search results; we
        should not surface them as collisions."""
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = [
            {"accountId": "712020:aaa", "displayName": "Alice", "active": True},
            {"accountId": "712020:bbb", "displayName": "Alice (old)", "active": False},
        ]
        # Only one active match → resolves cleanly
        result = commands.resolve_user_account_id("alice")
        assert result == "712020:aaa"

    def test_only_inactive_matches_raises_no_match_not_ambiguous(
        self, tmp_path: Path
    ) -> None:
        """When every candidate is inactive, the resolver must NOT fall
        back to the full candidate pool and report 'Multiple users match'
        with deactivated accounts. Those accounts cannot receive
        assignments, so the correct UX is 'No active user matches' with
        a hint about the inactive count."""
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = [
            {"accountId": "712020:aaa", "displayName": "Alice (old)", "active": False},
            {
                "accountId": "712020:bbb",
                "displayName": "Alice (older)",
                "active": False,
            },
        ]
        with pytest.raises(UserResolutionError) as exc_info:
            commands.resolve_user_account_id("alice")
        msg = str(exc_info.value)
        # Must NOT say "Multiple users match" — that's misleading when
        # every candidate is deactivated.
        assert "Multiple users" not in msg
        assert "No active user matches" in msg
        assert "2 deactivated" in msg

    def test_zero_candidates_uses_plain_no_match_message(self, tmp_path: Path) -> None:
        """The "deactivated" hint only fires when there ARE inactive
        candidates; an empty search response gets the plain message."""
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = []
        with pytest.raises(UserResolutionError) as exc_info:
            commands.resolve_user_account_id("nobody")
        msg = str(exc_info.value)
        assert "No user matches" in msg
        assert "deactivated" not in msg


class TestAssignUser:
    def test_assign_user_calls_assign_issue(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = [
            {"accountId": "712020:aaa", "displayName": "Alice", "active": True}
        ]
        client.get_issue.return_value = _issue_dict("PROJ-1")

        result = commands.assign_user("PROJ-1", "alice@x.com")

        client.assign_issue.assert_called_once_with("PROJ-1", "712020:aaa")
        assert result["key"] == "PROJ-1"
        assert result["account_id"] == "712020:aaa"
        assert result["assigned"] is True

    def test_assign_user_unresolved_does_not_call_assign(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.search_users.return_value = []
        with pytest.raises(UserResolutionError):
            commands.assign_user("PROJ-1", "nobody@x.com")
        client.assign_issue.assert_not_called()


# ──────────────────────────────────────────────
# list_priorities (v2.1.0)
# ──────────────────────────────────────────────


class TestListPriorities:
    def test_site_level_when_no_project(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.get_priorities.return_value = [{"id": "1", "name": "P0"}]
        result = commands.list_priorities()
        assert [p["name"] for p in result] == ["P0"]
        client.get_priorities.assert_called_once()
        client.get_project_priorities.assert_not_called()

    def test_project_scoped_when_project_given(self, tmp_path: Path) -> None:
        client, _, commands = _make_commands(tmp_path)
        client.get_project_priorities.return_value = [
            {"id": "1", "name": "P0"},
            {"id": "2", "name": "P1"},
        ]
        result = commands.list_priorities("PROJ")
        assert [p["name"] for p in result] == ["P0", "P1"]
        client.get_project_priorities.assert_called_once_with("PROJ")
