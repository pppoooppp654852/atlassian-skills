"""Unit tests for jira_client/error_format.py.

The formatter must:
- Break field-level errors into one line per field.
- Use errorMessages when there are no field errors.
- Fall back to raw body when shape is unknown.
- Append valid priorities when the priority field is rejected AND a
  client is supplied.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from atlassian_tools.jira_client.error_format import format_jira_error


def test_field_level_errors_split_to_lines() -> None:
    body = json.dumps(
        {
            "errorMessages": [],
            "errors": {
                "priority": "The priority selected is invalid.",
                "summary": "Summary is required.",
            },
        }
    )
    formatted = format_jira_error(400, body)
    assert "Validation error (HTTP 400)" in formatted
    assert "priority: The priority selected is invalid." in formatted
    assert "summary: Summary is required." in formatted


def test_top_level_error_messages() -> None:
    body = json.dumps({"errorMessages": ["Issue does not exist."], "errors": {}})
    formatted = format_jira_error(404, body)
    assert "API error 404" in formatted
    assert "Issue does not exist." in formatted


def test_unknown_shape_falls_back_to_raw_body() -> None:
    body = "<html>not json</html>"
    formatted = format_jira_error(500, body)
    assert "API error 500" in formatted
    assert "<html>" in formatted


def test_empty_body_returns_status_only() -> None:
    formatted = format_jira_error(400, None)
    assert "API error 400" in formatted


def test_priority_error_enriched_with_valid_values() -> None:
    """When the error mentions `priority` AND a client is given, append
    the valid values pulled from the client."""
    client = MagicMock()
    client.get_priorities.return_value = [
        {"id": "1", "name": "P0"},
        {"id": "2", "name": "P1"},
        {"id": "3", "name": "P2"},
    ]
    body = json.dumps(
        {
            "errorMessages": [],
            "errors": {"priority": "The priority selected is invalid."},
        }
    )
    formatted = format_jira_error(400, body, client=client)
    assert "Valid priorities" in formatted
    assert "P0, P1, P2" in formatted


def test_priority_error_enriched_with_project_scope() -> None:
    client = MagicMock()
    client.get_project_priorities.return_value = [
        {"id": "1", "name": "P0"},
        {"id": "2", "name": "P1"},
    ]
    body = json.dumps(
        {
            "errorMessages": [],
            "errors": {"priority": "Invalid."},
        }
    )
    formatted = format_jira_error(400, body, client=client, project_key="PROJ")
    assert "for PROJ" in formatted
    assert "P0, P1" in formatted
    client.get_project_priorities.assert_called_once_with("PROJ")
    client.get_priorities.assert_not_called()


def test_priority_enrichment_silently_skipped_on_client_error() -> None:
    """If the follow-up priority fetch raises, the formatter must still
    return the basic validation message — no exception propagates."""
    client = MagicMock()
    client.get_priorities.side_effect = RuntimeError("boom")
    body = json.dumps({"errorMessages": [], "errors": {"priority": "Invalid."}})
    formatted = format_jira_error(400, body, client=client)
    assert "priority: Invalid." in formatted
    assert "Valid priorities" not in formatted


def test_no_client_means_no_enrichment() -> None:
    body = json.dumps({"errorMessages": [], "errors": {"priority": "Invalid."}})
    formatted = format_jira_error(400, body)
    assert "Valid priorities" not in formatted
