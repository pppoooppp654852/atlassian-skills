#!/usr/bin/env python3
"""
Jira CLI - Command-line interface for Jira operations

Commands:
  get <issue_key> [-r] [-f]             Get issue information (-r for recursive)
  create <project> <type> <summary>     Create a new issue (auto-adds to sprint/labels if configured)
  update <issue_key>                    Update an issue
  comment <issue_key> <text>            Add a comment
  transition <issue_key> <status>       Change issue status
  search <jql>                          Search issues with JQL
  types <project>                       List issue types for project
  assign-to-me <issue_key>              Assign issue to yourself
  set-parent <issue_key> <parent_key>   Set or clear parent issue
  add-to-sprint <issue_keys>            Add issues to a sprint
  add-label <issue_keys> <labels>       Add labels to issues
  link <key> <type> <target>             Create an issue link
  unlink <link_id>                      Remove an issue link
  link-types                            List available link types
  watchers <issue_key>                  List watchers on an issue
  watch <issue_key>                     Watch an issue
  unwatch <issue_key>                   Stop watching an issue
  log-work <key> <time> [-c comment]    Add a worklog entry
  worklogs <issue_key>                  List worklogs on an issue
  attach <issue_key> <files...>         Upload attachments to an issue
  list                                  List locally cached issues
  info <issue_key>                      Show local issue details
  sync <issue_key>                      Sync local issue with remote
  delete <issue_key>                    Delete from local storage
  storage                               Show storage information

Environment Variables (configure in ~/.claude/settings.json):
  JIRA_SPRINT_NAME_PATTERN              Sprint name pattern (e.g., "PROJ Sprint *" where * = number)
  JIRA_DEFAULT_LABELS                   Comma-separated default labels for new issues

Examples:
  uv run python jira_cli.py get PROJ-123
  uv run python jira_cli.py get PROJ-100 -r          # Recursive retrieval
  uv run python jira_cli.py create PROJ Task "Implement feature"
  uv run python jira_cli.py create PROJ Story "Feature" --description-file spec.md
  uv run python jira_cli.py create PROJ Task "No sprint" --no-sprint
  uv run python jira_cli.py set-parent PROJ-200 PROJ-100
  uv run python jira_cli.py set-parent PROJ-200 --clear
  uv run python jira_cli.py add-to-sprint PROJ-1,PROJ-2 -s "PROJ Sprint 160"
  uv run python jira_cli.py add-label PROJ-1,PROJ-2 tpa,backend
  uv run python jira_cli.py update PROJ-123 -s "New title"
  uv run python jira_cli.py comment PROJ-123 "Added notes"
  uv run python jira_cli.py transition PROJ-123 "In Progress"
  uv run python jira_cli.py search "project = PROJ AND status = 'To Do'"
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any

import requests

from .jira_client import JiraClient, JiraCommands
from .jira_client.commands import UserResolutionError
from .jira_client.error_format import format_jira_error
from .jira_client.exceptions import (
    AuthenticationError,
    JiraAPIError,
    NotFoundError,
    ValidationError,
)
from .jira_client.exceptions import (
    PermissionError as JiraPermissionError,
)
from .jira_client.storage import IssueStorage
from .shared.formatters import emit_error, emit_json
from .shared.storage_utils import resolve_storage_path


def _print_api_error(
    exc: JiraAPIError,
    *,
    client: JiraClient | None = None,
    project_key: str | None = None,
) -> None:
    """Format a JiraAPIError and print to stderr.

    Uses `format_jira_error` to break field-level errors onto their own lines
    and append valid-values hints for known fields (priority).
    """
    body = getattr(exc, "response_text", None) or getattr(exc, "response_body", None)
    status = getattr(exc, "status_code", 0) or 0
    if body:
        print(
            "✗ "
            + format_jira_error(status, body, client=client, project_key=project_key),
            file=sys.stderr,
        )
    else:
        print(f"✗ API error: {exc}", file=sys.stderr)


def _load_credentials_legacy() -> tuple[str | None, str | None, str | None]:
    """Legacy credential loader - kept for backward compatibility in tests."""
    domain = os.getenv("ATLASSIAN_DOMAIN")
    email = os.getenv("ATLASSIAN_EMAIL")
    api_token = os.getenv("ATLASSIAN_API_TOKEN")
    return domain, email, api_token


def load_defaults() -> dict[str, Any]:
    """Load optional default settings from environment variables."""
    sprint_pattern = os.getenv("JIRA_SPRINT_NAME_PATTERN")
    default_labels_str = os.getenv("JIRA_DEFAULT_LABELS", "")

    # Parse comma-separated labels
    default_labels = []
    if default_labels_str:
        default_labels = [
            label.strip() for label in default_labels_str.split(",") if label.strip()
        ]

    return {"sprint_pattern": sprint_pattern, "default_labels": default_labels}


def get_project_board_id(client: JiraClient, project_key: str) -> int | None:
    """Get the first scrum board ID for a project."""
    url = f"https://{client.domain}/rest/agile/1.0/board"
    params = {"projectKeyOrId": project_key, "type": "scrum"}
    try:
        response = requests.get(url, headers=client.headers, params=params)
        if response.status_code != 200:
            return None
        boards = response.json().get("values", [])
        return boards[0]["id"] if boards else None
    except requests.RequestException:
        return None


def get_active_sprints(client: JiraClient, board_id: int) -> list[dict[str, Any]]:
    """Get active sprints for a board."""
    url = f"https://{client.domain}/rest/agile/1.0/board/{board_id}/sprint"
    try:
        response = requests.get(url, headers=client.headers, params={"state": "active"})
        if response.status_code != 200:
            return []
        return response.json().get("values", [])
    except requests.RequestException:
        return []


def find_active_sprint(
    client: JiraClient, sprint_pattern: str, project_key: str
) -> dict[str, Any] | None:
    """
    Find active sprint matching the pattern.

    Args:
        client: JiraClient instance
        sprint_pattern: Pattern like "📜 PROJ Sprint *" where * is the sprint number
        project_key: Project key to search in

    Returns:
        Sprint dict with id and name, or None if not found
    """
    board_id = get_project_board_id(client, project_key)
    if not board_id:
        return None

    regex_pattern = re.escape(sprint_pattern).replace(r"\*", r"\d+")
    for sprint in get_active_sprints(client, board_id):
        if re.match(regex_pattern, sprint["name"]):
            return {"id": sprint["id"], "name": sprint["name"]}
    return None


def add_issue_to_sprint(
    client: JiraClient, sprint_id: int, issue_keys: list[str]
) -> bool:
    """
    Add issues to a sprint using the Agile API.

    Args:
        client: JiraClient instance
        sprint_id: Sprint ID
        issue_keys: List of issue keys to add

    Returns:
        True if successful, False otherwise
    """
    url = f"https://{client.domain}/rest/agile/1.0/sprint/{sprint_id}/issue"
    try:
        response = requests.post(
            url, headers=client.headers, json={"issues": issue_keys}
        )
        return response.status_code == 204
    except requests.RequestException:
        return False


def cmd_get(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Get issue information"""
    as_json = getattr(args, "json", False)
    try:
        if args.recursive:
            # Recursive retrieval
            def progress_callback(current: int, total: int, key: str) -> None:
                # Progress messages go to stderr so JSON mode keeps stdout clean.
                print(f"[{current}/{total}] Retrieving {key}...", file=sys.stderr)

            result = commands.get_issue_recursive(
                args.issue_key, force=args.force, progress_callback=progress_callback
            )

            if as_json:
                emit_json("issue_get_result", {**result, "recursive": True})
                return

            # Print results
            if result["skipped"]:
                print(
                    f"\n✓ Retrieved {result['total']} issues ({result['skipped_count']} skipped):\n"
                )
            else:
                print(f"\n✓ Retrieved {result['total']} issues:\n")

            # Print tree
            _print_issue_tree(result["tree"]["roots"], "", result["skipped"])

            print(f"\n  Saved to: {result['root_path']}")
        else:
            # Single issue retrieval
            info = commands.get_issue_info(args.issue_key, force=args.force)

            if as_json:
                emit_json("issue_get_result", {**info, "recursive": False})
                return

            if info.get("was_cached"):
                print(f"\n✓ Issue: {info['key']} (cached)")
            else:
                print(f"\n✓ Issue: {info['key']}")

            print(f"  Summary: {info['summary']}")
            print(f"  Status: {info['status']}")
            print(f"  Type: {info['issue_type']}")
            print(f"  Assignee: {info['assignee']}")
            print(f"  URL: {info['url']}")
            print(f"  Saved to: {info['folder_path']}")
    except NotFoundError:
        if as_json:
            emit_error("not_found", issue_key=args.issue_key)
        else:
            print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except AuthenticationError as e:
        # Must come before JiraAPIError because AuthenticationError is a
        # subclass and `except JiraAPIError` would otherwise shadow it.
        if as_json:
            emit_error("auth", message=str(e))
        else:
            print(f"✗ Authentication failed: {e}")
        sys.exit(1)
    except JiraAPIError as e:
        if as_json:
            emit_error("api", message=str(e))
        else:
            print(f"✗ API error: {e}")
        sys.exit(1)


def _print_issue_tree(
    nodes: list[dict[str, Any]], prefix: str, skipped: list[str]
) -> None:
    """Print issue tree with box drawing characters"""
    for i, node in enumerate(nodes):
        is_last = i == len(nodes) - 1
        connector = "└─" if is_last else "├─"

        # Check if skipped
        skip_marker = " [SKIPPED: Permission denied]" if node["key"] in skipped else ""
        print(f"  {prefix}{connector} {node['key']} ({node['type']}){skip_marker}")

        # Recurse into children
        children = node.get("tree_children", [])
        if children:
            next_prefix = prefix + ("   " if is_last else "│  ")
            _print_issue_tree(children, next_prefix, skipped)


def _resolve_project_key(args: argparse.Namespace) -> str | None:
    """Return the explicit `project` arg or the JIRA_PROJECT_KEY default."""
    explicit = getattr(args, "project", None)
    if explicit:
        return explicit
    return os.getenv("JIRA_PROJECT_KEY")


def _add_to_named_sprint(
    client: JiraClient, sprint_arg: str, project_key: str | None, issue_key: str
) -> tuple[bool, str]:
    """Add an issue to a sprint identified by name or numeric id.

    Returns (success, label) where label is a printable description of the
    sprint that was targeted.
    """
    if sprint_arg.isdigit():
        ok = add_issue_to_sprint(client, int(sprint_arg), [issue_key])
        return ok, f"sprint id {sprint_arg}"

    if not project_key:
        return False, f"sprint '{sprint_arg}' (no project to resolve against)"

    sprint = find_active_sprint(client, sprint_arg, project_key)
    if not sprint:
        return False, f"sprint '{sprint_arg}' (no active match in {project_key})"
    ok = add_issue_to_sprint(client, sprint["id"], [issue_key])
    return ok, sprint["name"]


def cmd_create(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Create a new issue"""
    project_key = _resolve_project_key(args)
    if not project_key:
        print(
            "✗ No project specified. Pass `project` as the first argument or set "
            "JIRA_PROJECT_KEY.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        # Load defaults
        defaults = load_defaults()

        # Merge labels: user-provided + defaults (no duplicates)
        user_labels = args.labels.split(",") if args.labels else []
        all_labels = (
            list(set(user_labels + defaults["default_labels"]))
            if (user_labels or defaults["default_labels"])
            else None
        )

        # Resolve --assignee to an accountId once, before the create call.
        assignee_account_id: str | None = None
        if getattr(args, "assignee", None):
            try:
                assignee_account_id = commands.resolve_user_account_id(args.assignee)
            except UserResolutionError as e:
                print(f"✗ {e}", file=sys.stderr)
                sys.exit(1)

        # Check if using description file
        if args.description_file:
            result = commands.create_ticket_with_file(
                project_key=project_key,
                issue_type=args.issue_type,
                summary=args.summary,
                description_file=args.description_file,
                parent_key=args.parent,
                priority=args.priority,
                labels=all_labels,
                assignee=assignee_account_id,
            )
            print(f"\n✓ Created: {result['key']}")
            print(f"  URL: {result['url']}")
            print(f"  Saved to: {result['folder_path']}")
        else:
            result = commands.create_ticket(
                project_key=project_key,
                issue_type=args.issue_type,
                summary=args.summary,
                description=args.description,
                assignee=assignee_account_id,
                priority=args.priority,
                labels=all_labels,
            )
            print(f"\n✓ Created: {result['key']}")
            print(f"  URL: {result['url']}")

        # Sprint handling. `--sprint <name|id>` wins over the auto-pattern.
        sprint_arg = getattr(args, "sprint", None)
        if sprint_arg:
            ok, label = _add_to_named_sprint(
                commands.client, sprint_arg, project_key, result["key"]
            )
            print(f"  Sprint: {label}" if ok else f"  Sprint: Failed to add to {label}")
        elif defaults["sprint_pattern"] and not args.no_sprint:
            sprint = find_active_sprint(
                commands.client, defaults["sprint_pattern"], project_key
            )
            if sprint:
                if add_issue_to_sprint(commands.client, sprint["id"], [result["key"]]):
                    print(f"  Sprint: {sprint['name']}")
                else:
                    print(f"  Sprint: Failed to add to {sprint['name']}")
            else:
                print("  Sprint: No active sprint matching pattern")

        # Show labels if any were added
        if all_labels:
            print(f"  Labels: {', '.join(all_labels)}")

    except FileNotFoundError as e:
        print(f"✗ Description file not found: {e}", file=sys.stderr)
        sys.exit(1)
    except ValidationError as e:
        # ValidationError is also a JiraAPIError; only use the pretty
        # formatter when the underlying response body looks structured.
        body = getattr(e, "response_text", None) or getattr(e, "response_body", None)
        if body:
            _print_api_error(e, client=commands.client, project_key=project_key)
        else:
            print(f"✗ Validation error: {e}", file=sys.stderr)
        sys.exit(1)
    except JiraAPIError as e:
        _print_api_error(e, client=commands.client, project_key=project_key)
        sys.exit(1)


def cmd_update(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Update an issue"""
    try:
        # Handle description from file or direct text
        description = args.description
        if args.description_file:
            desc_path = Path(args.description_file)
            if not desc_path.exists():
                print(
                    f"✗ Description file not found: {args.description_file}",
                    file=sys.stderr,
                )
                sys.exit(1)
            description = desc_path.read_text(encoding="utf-8")

        # Resolve --assignee to an accountId. The update_ticket method
        # already supports an `assignee` param (accountId form).
        assignee_account_id: str | None = None
        if getattr(args, "assignee", None):
            try:
                assignee_account_id = commands.resolve_user_account_id(args.assignee)
            except UserResolutionError as e:
                print(f"✗ {e}", file=sys.stderr)
                sys.exit(1)

        result = commands.update_ticket(
            issue_key=args.issue_key,
            summary=args.summary,
            description=description,
            assignee=assignee_account_id,
            priority=args.priority,
            labels=args.labels.split(",") if args.labels else None,
        )
        print(f"\n✓ Updated: {result['key']}")
        print(f"  Fields: {', '.join(result['updated_fields'])}")
        if result.get("folder_path"):
            print(f"  Local cache synced: {result['folder_path']}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"✗ Error: {e}", file=sys.stderr)
        sys.exit(1)
    except JiraAPIError as e:
        _print_api_error(e, client=commands.client)
        sys.exit(1)


def cmd_assign_to_me(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Assign issue to current user"""
    try:
        result = commands.assign_to_me(args.issue_key)
        print(f"\n✓ Assigned {result['key']} to you")
        if result.get("folder_path"):
            print(f"  Local cache synced: {result['folder_path']}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_comment(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Add a comment to an issue"""
    try:
        result = commands.add_comment(args.issue_key, args.comment)
        print(f"\n✓ Comment added to {result['issue_key']}")
        if result.get("folder_path"):
            print(f"  Local cache synced: {result['folder_path']}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_transition(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Transition issue to a new status"""
    try:
        result = commands.transition_ticket(args.issue_key, args.status)
        print(f"\n✓ Transitioned {result['key']} to '{result['new_status']}'")
        if result.get("folder_path"):
            print(f"  Local cache synced: {result['folder_path']}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except ValidationError as e:
        print(f"✗ Validation error: {e}")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_delete_issue(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Delete issue from Jira (requires confirmation)"""
    # Safety confirmation for destructive server-side delete
    if not getattr(args, "yes", False):
        print(
            f"WARNING: This will permanently delete issue {args.issue_key} from Jira."
        )
        print("This action cannot be undone.")
        confirm = input("Type 'yes' to confirm: ")
        if confirm.strip().lower() != "yes":
            print("Cancelled.")
            sys.exit(0)
    else:
        print(f"Deleting issue {args.issue_key}...")

    try:
        result = commands.delete_issue(args.issue_key)
        print(f"\n✓ Issue {result['key']} deleted from Jira")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraPermissionError:
        print(f"✗ Permission denied: Cannot delete {args.issue_key}")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_search(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Search issues with JQL"""
    try:
        results = commands.search_issues(args.jql, max_results=args.limit)
        if results:
            print(f"\n✓ Found {len(results)} issue(s):\n")
            for issue in results:
                print(f"  [{issue['key']}] {issue['summary']}")
                print(
                    f"    Status: {issue['status']} | Type: {issue['type']} | Assignee: {issue['assignee']}"
                )
        else:
            print("\n✓ No issues found")
    except ValidationError as e:
        print(f"✗ Invalid JQL: {e}")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_types(commands: JiraCommands, args: argparse.Namespace) -> None:
    """List issue types for a project"""
    try:
        types = commands.list_issue_types(args.project)
        print(f"\n✓ Issue types for {args.project}:\n")
        for it in types:
            subtask_flag = " (subtask)" if it["subtask"] else ""
            print(f"  {it['name']}{subtask_flag} - ID: {it['id']}")
    except NotFoundError:
        print(f"✗ Project {args.project} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_list(commands: JiraCommands, args: argparse.Namespace) -> None:
    """List local issues command"""
    as_json = getattr(args, "json", False)
    try:
        issues = commands.list_local_issues()
    except OSError as e:
        if as_json:
            emit_error("storage", message=str(e))
        else:
            print(f"✗ Could not read local storage: {e}")
        sys.exit(1)
    if as_json:
        emit_json("issue_list", {"count": len(issues), "issues": issues})
        return
    if issues:
        print(f"\n✓ Local issues ({len(issues)} total):\n")
        for issue in issues:
            print(f"  [{issue['key']}] {issue['summary']}")
            print(f"    Status: {issue['status']} | Type: {issue['issue_type']}")
    else:
        print("\n✓ No local issues found")


def cmd_sync(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Sync issue command"""
    try:
        if args.all:
            # Sync all issues
            issues = commands.storage.list_issues()
            total = len(issues)
            print(f"Syncing {total} issues...")

            success_count = 0
            fail_count = 0

            for i, issue in enumerate(issues, 1):
                issue_key = issue["key"]
                summary = issue.get("summary", "Unknown")
                try:
                    print(f"[{i}/{total}] Syncing: {issue_key} - {summary}")
                    commands.sync_issue(issue_key)
                    success_count += 1
                except Exception as e:
                    print(f"  ✗ Failed: {e}")
                    fail_count += 1

            print(f"\n✓ Sync complete: {success_count} succeeded, {fail_count} failed")
        else:
            # Sync single issue
            if not args.issue_key:
                print(
                    "Error: issue_key is required when --all is not specified",
                    file=sys.stderr,
                )
                sys.exit(1)
            commands.sync_issue(args.issue_key)
            print(f"\n✓ Issue {args.issue_key} synced successfully")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_info(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Show local issue info command"""
    details = commands.show_issue_details(args.issue_key)
    if not details:
        print(f"✗ Issue {args.issue_key} not found locally")
        print(f"  Use: jira_cli.py get {args.issue_key}")
        sys.exit(1)

    print(f"\n✓ Issue: {details['key']}")
    print(f"  Summary: {details['summary']}")
    print(f"  Status: {details['status']}")
    print(f"  Type: {details['issue_type']}")
    print(f"  Assignee: {details['assignee']}")
    print(f"  Folder: {details['folder_path']}")

    if details.get("description"):
        print(f"\n  Description:\n{details['description'][:200]}...")


def cmd_delete(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Delete local issue command"""
    if commands.delete_local_issue(args.issue_key):
        print(f"\n✓ Issue {args.issue_key} deleted from local storage")
    else:
        print(f"✗ Issue {args.issue_key} not found locally")
        sys.exit(1)


def cmd_storage(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Show storage info command"""
    info = commands.get_storage_info()
    print("\n✓ Storage information:")
    print(f"  Directory: {info['storage_dir']}")
    print(f"  Total issues: {info['total_issues']}")
    print(f"  Total size: {info['total_size_mb']} MB")


def cmd_set_parent(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Set or clear parent issue"""
    try:
        if args.clear:
            result = commands.set_parent(args.issue_key, None)
            print(f"\n✓ Cleared parent of {result['key']}")
            print("  Updated local storage: moved to root")
        else:
            if not args.parent_key:
                print("✗ Error: parent_key required (or use --clear)")
                sys.exit(1)
            result = commands.set_parent(args.issue_key, args.parent_key)
            print(f"\n✓ Set parent of {result['key']} to {result['parent_key']}")
            print(
                f"  Updated local storage: moved to {result['parent_key']}/{result['key']}"
            )
    except NotFoundError as e:
        if "parent" in str(e).lower():
            print(f"✗ Parent issue {args.parent_key} not found")
        else:
            print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except ValidationError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_add_to_sprint(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Add issues to a sprint"""
    try:
        defaults = load_defaults()
        issue_keys = [k.strip() for k in args.issue_keys.split(",")]

        # Determine project key
        project = args.project or os.getenv("JIRA_PROJECT_KEY")
        if not project:
            print(
                "✗ No project specified. Use --project or set JIRA_PROJECT_KEY env var"
            )
            sys.exit(1)

        # Determine sprint
        sprint = None
        if args.sprint_name:
            # User provided explicit sprint name - search for it
            sprint = find_active_sprint(commands.client, args.sprint_name, project)
            if not sprint:
                print(f"✗ Sprint not found: {args.sprint_name}")
                sys.exit(1)
        elif defaults["sprint_pattern"]:
            # Use default pattern
            sprint = find_active_sprint(
                commands.client, defaults["sprint_pattern"], project
            )
            if not sprint:
                print(
                    f"✗ No active sprint matching pattern: {defaults['sprint_pattern']}"
                )
                sys.exit(1)
        else:
            print(
                "✗ No sprint specified. Use --sprint or set JIRA_SPRINT_NAME_PATTERN env var"
            )
            sys.exit(1)

        # Add to sprint
        if add_issue_to_sprint(commands.client, sprint["id"], issue_keys):
            print(f"\n✓ Added {len(issue_keys)} issue(s) to sprint: {sprint['name']}")
            for key in issue_keys:
                print(f"  - {key}")
        else:
            print("✗ Failed to add issues to sprint")
            sys.exit(1)

    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_add_label(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Add labels to issues"""
    try:
        issue_keys = [k.strip() for k in args.issue_keys.split(",")]
        labels = [label.strip() for label in args.labels.split(",")]

        success_count = 0
        for issue_key in issue_keys:
            try:
                # Get current labels
                issue = commands.client.get_issue(issue_key, fields=["labels"])
                current_labels = issue.get("fields", {}).get("labels", [])

                # Merge labels (no duplicates)
                new_labels = list(set(current_labels + labels))

                # Update
                commands.client.update_issue(issue_key, {"labels": new_labels})
                print(f"✓ Added labels to {issue_key}")
                success_count += 1
            except NotFoundError:
                print(f"✗ Issue not found: {issue_key}")
            except JiraAPIError as e:
                print(f"✗ Failed to update {issue_key}: {e}")

        print(f"\n✓ Added labels to {success_count}/{len(issue_keys)} issues")

    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_download_attachments(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Download all attachments of an issue to a local directory"""
    dest_dir = Path(args.dest_dir)

    try:
        result = commands.download_issue_attachments(args.issue_key, dest_dir)
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)

    total = result["total"]
    if total == 0:
        print(f"\n✓ {args.issue_key} has no attachments")
        return

    print(
        f"\n✓ {args.issue_key}: {result['success_count']}/{total} attachments downloaded to {dest_dir}"
    )
    for item in result["downloaded"]:
        size_kb = item["size_bytes"] / 1024
        print(f"  ✓ {item['filename']} ({size_kb:.1f} KB) → {item['dest_path']}")
    for item in result["failed"]:
        print(f"  ✗ {item['filename']}: {item['error']}")

    if result["fail_count"] > 0:
        sys.exit(1)


def cmd_link(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Create an issue link"""
    try:
        commands.client.create_issue_link(
            args.link_type, args.issue_key, args.target_key
        )
        print(f"Linked {args.issue_key} --[{args.link_type}]--> {args.target_key}")
    except NotFoundError as e:
        print(f"✗ Issue not found: {e}")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_unlink(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Delete an issue link"""
    try:
        commands.client.delete_issue_link(args.link_id)
        print(f"Removed link {args.link_id}")
    except NotFoundError:
        print(f"✗ Link {args.link_id} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_link_types(commands: JiraCommands, args: argparse.Namespace) -> None:
    """List available issue link types"""
    try:
        types = commands.client.get_issue_link_types()
        for t in types:
            print(f"  {t['name']}: {t.get('inward', '')} / {t.get('outward', '')}")
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_watchers(commands: JiraCommands, args: argparse.Namespace) -> None:
    """List watchers on an issue"""
    try:
        data = commands.client.get_watchers(args.issue_key)
        watchers = data.get("watchers", [])
        print(f"Watchers on {args.issue_key} ({data.get('watchCount', 0)}):")
        for w in watchers:
            print(f"  - {w.get('displayName', w.get('accountId', 'unknown'))}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_watch(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Add yourself as watcher"""
    try:
        me = commands.client.get_current_user()
        commands.client.add_watcher(args.issue_key, me["accountId"])
        print(f"Now watching {args.issue_key}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_unwatch(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Remove yourself as watcher"""
    try:
        me = commands.client.get_current_user()
        commands.client.remove_watcher(args.issue_key, me["accountId"])
        print(f"Stopped watching {args.issue_key}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_log_work(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Add a worklog entry"""
    try:
        comment = getattr(args, "comment", "") or ""
        result = commands.client.add_worklog(args.issue_key, args.time_spent, comment)
        print(
            f"Logged {args.time_spent} on {args.issue_key}"
            f" (worklog id: {result.get('id', 'N/A')})"
        )
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_worklogs(commands: JiraCommands, args: argparse.Namespace) -> None:
    """List worklogs on an issue"""
    try:
        worklogs = commands.client.get_worklogs(args.issue_key)
        if worklogs:
            print(f"Worklogs on {args.issue_key} ({len(worklogs)}):")
            for w in worklogs:
                author = w.get("author", {}).get("displayName", "unknown")
                spent = w.get("timeSpent", "?")
                started = w.get("started", "")[:10]
                print(f"  [{started}] {author}: {spent}")
        else:
            print(f"No worklogs on {args.issue_key}")
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_attach(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Upload attachments to an issue"""
    try:
        for fp in args.files:
            result = commands.client.upload_attachment(args.issue_key, fp)
            for att in result:
                print(
                    f"Uploaded: {att.get('filename', fp)} (id={att.get('id', 'N/A')})"
                )
    except FileNotFoundError as e:
        print(f"✗ {e}")
        sys.exit(1)
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found")
        sys.exit(1)
    except JiraAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_assign(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Assign an issue to a user resolved from email / name / accountId."""
    try:
        result = commands.assign_user(args.issue_key, args.user)
        print(f"\n✓ Assigned {result['key']} to {result['account_id']}")
        if result.get("folder_path"):
            print(f"  Local cache synced: {result['folder_path']}")
    except UserResolutionError as e:
        print(f"✗ {e}", file=sys.stderr)
        sys.exit(1)
    except NotFoundError:
        print(f"✗ Issue {args.issue_key} not found", file=sys.stderr)
        sys.exit(1)
    except JiraAPIError as e:
        _print_api_error(e, client=commands.client)
        sys.exit(1)


def cmd_priorities(commands: JiraCommands, args: argparse.Namespace) -> None:
    """List valid priorities (site-level or filtered to a project)."""
    project_key = getattr(args, "project", None) or os.getenv("JIRA_PROJECT_KEY")
    try:
        priorities = commands.list_priorities(project_key)
    except JiraAPIError as e:
        _print_api_error(e, client=commands.client, project_key=project_key)
        sys.exit(1)

    if not priorities:
        scope = f"for {project_key}" if project_key else "(site-level)"
        print(f"No priorities found {scope}")
        return

    scope = f"for {project_key}" if project_key else "(site-level)"
    print(f"\n✓ Priorities {scope}:\n")
    for p in priorities:
        pid = p.get("id", "?")
        name = p.get("name", "?")
        desc = p.get("description", "") or ""
        if desc:
            print(f"  {name:<6} (id {pid})  {desc}")
        else:
            print(f"  {name:<6} (id {pid})")


def cmd_open(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Open the issue in the default browser."""
    import webbrowser

    url = f"https://{commands.client.domain}/browse/{args.issue_key}"
    opened = webbrowser.open(url)
    if opened:
        print(f"Opened {url}")
    else:
        # webbrowser.open returns False on environments without a browser
        # (CI, headless). Still print the URL so the agent / user can use it.
        print(f"Could not open a browser. URL: {url}", file=sys.stderr)
        sys.exit(1)


def cmd_whoami(commands: JiraCommands, args: argparse.Namespace) -> None:
    """Show the current Atlassian account the CLI is acting as."""
    try:
        user = commands.client.get_current_user()
    except AuthenticationError as e:
        print(f"✗ Authentication failed: {e}", file=sys.stderr)
        sys.exit(1)
    except JiraAPIError as e:
        _print_api_error(e, client=commands.client)
        sys.exit(1)

    auth_header = commands.client.headers.get("Authorization", "")
    auth_method = "oauth" if auth_header.startswith("Bearer") else "api-token"
    print(f"  Account ID:  {user.get('accountId', '?')}")
    print(f"  Display:     {user.get('displayName', '?')}")
    print(f"  Email:       {user.get('emailAddress', '?')}")
    print(f"  Auth method: {auth_method}")
    print(f"  Domain:      {commands.client.domain}")


def main() -> None:
    """Main CLI entry point"""
    parser = argparse.ArgumentParser(
        description="Jira CLI - Create and manage Jira issues",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s get PROJ-123
  %(prog)s create PROJ Task "Implement feature X" -d "Detailed description"
  %(prog)s subtask PROJ-123 "Research API options"
  %(prog)s update PROJ-123 --summary "New title" --priority "High"
  %(prog)s comment PROJ-123 "Added implementation"
  %(prog)s transition PROJ-123 "In Progress"
  %(prog)s search "project = PROJ AND status = 'To Do'"
  %(prog)s types PROJ
        """,
    )

    # Global argument for storage location
    parser.add_argument(
        "-o",
        "--output-dir",
        help="Output directory for storage (overrides ATLASSIAN_STORAGE_ROOT)",
    )

    subparsers = parser.add_subparsers(dest="command", help="Command to execute")

    # Get command
    get_parser = subparsers.add_parser("get", help="Get issue information")
    get_parser.add_argument("issue_key", help="Issue key (e.g., PROJ-123)")
    get_parser.add_argument(
        "-r",
        "--recursive",
        action="store_true",
        help="Retrieve issue and all descendants",
    )
    get_parser.add_argument(
        "-f", "--force", action="store_true", help="Force re-fetch from API"
    )
    get_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a {type, data} JSON envelope on stdout (agent-friendly)",
    )

    # Create command
    create_parser = subparsers.add_parser("create", help="Create a new issue")
    create_parser.add_argument(
        "project",
        nargs="?",
        help="Project key (e.g., PROJ). Defaults to $JIRA_PROJECT_KEY when set.",
    )
    create_parser.add_argument("issue_type", help="Issue type (e.g., Task, Bug, Story)")
    create_parser.add_argument("summary", help="Issue summary")
    create_parser.add_argument("-d", "--description", help="Issue description")
    create_parser.add_argument(
        "--description-file", help="Path to markdown file for description"
    )
    create_parser.add_argument("--parent", help="Parent issue key")
    create_parser.add_argument(
        "-p",
        "--priority",
        help="Priority. Some projects use P0/P1/P2/P3 (P0 = most critical). "
        "Run `jira priorities` to see valid values.",
    )
    create_parser.add_argument(
        "-l",
        "--labels",
        help="Comma-separated labels (merged with JIRA_DEFAULT_LABELS)",
    )
    create_parser.add_argument(
        "--assignee",
        help="Assignee — email, displayName, or accountId. Resolved via /user/search.",
    )
    create_sprint_group = create_parser.add_mutually_exclusive_group()
    create_sprint_group.add_argument(
        "--sprint",
        help="Add to a specific sprint (name or numeric id). Overrides JIRA_SPRINT_NAME_PATTERN.",
    )
    create_sprint_group.add_argument(
        "--no-sprint",
        action="store_true",
        help="Skip auto-adding to sprint (ignores JIRA_SPRINT_NAME_PATTERN)",
    )

    # Update command
    update_parser = subparsers.add_parser("update", help="Update an issue")
    update_parser.add_argument("issue_key", help="Issue key")
    update_parser.add_argument("-s", "--summary", help="New summary")
    update_parser.add_argument("-d", "--description", help="New description (text)")
    update_parser.add_argument(
        "--description-file", help="Path to markdown file for description"
    )
    update_parser.add_argument(
        "-p",
        "--priority",
        help="New priority. Some projects use P0/P1/P2/P3 — run `jira priorities`.",
    )
    update_parser.add_argument("-l", "--labels", help="New labels (comma-separated)")
    update_parser.add_argument(
        "--assignee",
        help="New assignee — email, displayName, or accountId.",
    )

    # Assign to me command
    assign_parser = subparsers.add_parser(
        "assign-to-me", help="Assign issue to current user"
    )
    assign_parser.add_argument("issue_key", help="Issue key")

    # Comment command
    comment_parser = subparsers.add_parser("comment", help="Add a comment")
    comment_parser.add_argument("issue_key", help="Issue key")
    comment_parser.add_argument("comment", help="Comment text")

    # Transition command
    transition_parser = subparsers.add_parser("transition", help="Change issue status")
    transition_parser.add_argument("issue_key", help="Issue key")
    transition_parser.add_argument(
        "status", help='Target status (e.g., "In Progress", "Done")'
    )

    # Delete issue command
    delete_issue_parser = subparsers.add_parser(
        "delete-issue", help="Delete issue from Jira"
    )
    delete_issue_parser.add_argument("issue_key", help="Issue key")
    delete_issue_parser.add_argument(
        "--yes", "-y", action="store_true", help="Skip confirmation prompt"
    )

    # Search command
    search_parser = subparsers.add_parser("search", help="Search issues with JQL")
    search_parser.add_argument("jql", help="JQL query string")
    search_parser.add_argument(
        "-l", "--limit", type=int, default=50, help="Max results (default: 50)"
    )

    # Types command
    types_parser = subparsers.add_parser("types", help="List issue types for project")
    types_parser.add_argument("project", help="Project key")

    # List command
    list_parser = subparsers.add_parser("list", help="List locally stored issues")
    list_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a {type, data} JSON envelope on stdout (agent-friendly)",
    )

    # Sync command
    sync_parser = subparsers.add_parser("sync", help="Sync local issue with remote")
    sync_parser.add_argument("issue_key", nargs="?", help="Issue key")
    sync_parser.add_argument(
        "--all", action="store_true", help="Sync all locally cached issues"
    )

    # Info command
    info_parser = subparsers.add_parser("info", help="Show local issue details")
    info_parser.add_argument("issue_key", help="Issue key")

    # Delete command
    delete_parser = subparsers.add_parser(
        "delete", help="Delete issue from local storage"
    )
    delete_parser.add_argument("issue_key", help="Issue key")

    # Storage command
    subparsers.add_parser("storage", help="Show storage information")

    # Set-parent command
    set_parent_parser = subparsers.add_parser(
        "set-parent", help="Set or clear parent issue"
    )
    set_parent_parser.add_argument("issue_key", help="Issue key to update")
    set_parent_parser.add_argument("parent_key", nargs="?", help="Parent issue key")
    set_parent_parser.add_argument(
        "--clear", action="store_true", help="Clear/remove parent"
    )

    # Add-to-sprint command
    sprint_parser = subparsers.add_parser(
        "add-to-sprint", help="Add issues to a sprint"
    )
    sprint_parser.add_argument(
        "issue_keys", help="Comma-separated issue keys (e.g., PROJ-1,PROJ-2)"
    )
    sprint_parser.add_argument(
        "-s",
        "--sprint",
        dest="sprint_name",
        help="Sprint name (uses JIRA_SPRINT_NAME_PATTERN if not specified)",
    )
    sprint_parser.add_argument(
        "-p", "--project", help="Project key (defaults to JIRA_PROJECT_KEY)"
    )

    # Add-label command
    label_parser = subparsers.add_parser("add-label", help="Add labels to issues")
    label_parser.add_argument(
        "issue_keys", help="Comma-separated issue keys (e.g., PROJ-1,PROJ-2)"
    )
    label_parser.add_argument(
        "labels", help="Comma-separated labels to add (e.g., tpa,backend)"
    )

    # Download-attachments command
    dl_parser = subparsers.add_parser(
        "download-attachments", help="Download all attachments of an issue"
    )
    dl_parser.add_argument("issue_key", help="Issue key (e.g., PROJ-456)")
    dl_parser.add_argument(
        "dest_dir", help="Destination directory for downloaded files"
    )

    # Issue links
    link_parser = subparsers.add_parser("link", help="Create an issue link")
    link_parser.add_argument("issue_key", help="Source issue key")
    link_parser.add_argument(
        "link_type", help="Link type (e.g. Blocks, Duplicates, Relates)"
    )
    link_parser.add_argument("target_key", help="Target issue key")

    unlink_parser = subparsers.add_parser("unlink", help="Remove an issue link")
    unlink_parser.add_argument("link_id", help="Link ID (from issue details)")

    subparsers.add_parser("link-types", help="List available link types")

    # Watchers
    watchers_parser = subparsers.add_parser(
        "watchers", help="List watchers on an issue"
    )
    watchers_parser.add_argument("issue_key", help="Issue key")

    watch_parser = subparsers.add_parser("watch", help="Watch an issue")
    watch_parser.add_argument("issue_key", help="Issue key")

    unwatch_parser = subparsers.add_parser("unwatch", help="Stop watching an issue")
    unwatch_parser.add_argument("issue_key", help="Issue key")

    # Worklogs
    log_work_parser = subparsers.add_parser("log-work", help="Add a worklog entry")
    log_work_parser.add_argument("issue_key", help="Issue key")
    log_work_parser.add_argument("time_spent", help="Time spent (e.g. 2h, 30m, 1d)")
    log_work_parser.add_argument("-c", "--comment", help="Worklog comment")

    worklogs_parser = subparsers.add_parser(
        "worklogs", help="List worklogs on an issue"
    )
    worklogs_parser.add_argument("issue_key", help="Issue key")

    # Attachments (upload)
    attach_parser = subparsers.add_parser(
        "attach", help="Upload attachments to an issue"
    )
    attach_parser.add_argument("issue_key", help="Issue key")
    attach_parser.add_argument("files", nargs="+", help="File path(s) to upload")

    # Assign to a specific user
    assign_user_parser = subparsers.add_parser(
        "assign", help="Assign an issue to a user (email, displayName, or accountId)"
    )
    assign_user_parser.add_argument("issue_key", help="Issue key")
    assign_user_parser.add_argument(
        "--user",
        required=True,
        help="Email, displayName fragment, or accountId. Single match assigns; "
        "0/N matches error with a candidate list.",
    )

    # Priorities listing
    priorities_parser = subparsers.add_parser(
        "priorities", help="List valid priority values"
    )
    priorities_parser.add_argument(
        "project",
        nargs="?",
        help="Project key. Without it, lists site-level priorities; with it, "
        "filters to that project's createmeta allowedValues.",
    )

    # Open in browser
    open_parser = subparsers.add_parser(
        "open", help="Open the issue in your default browser"
    )
    open_parser.add_argument("issue_key", help="Issue key")

    # whoami
    subparsers.add_parser(
        "whoami", help="Show the current Atlassian account the CLI is acting as"
    )

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    # Load credentials and initialize
    from .shared.auth import load_credentials

    creds = load_credentials()
    client = JiraClient.from_credentials(creds)

    # Resolve storage path
    storage_dir = resolve_storage_path(args.output_dir, "jira/issues")
    try:
        storage = IssueStorage(storage_dir=storage_dir)
    except PermissionError:
        print(
            f"Error: Cannot create directory {storage_dir} - permission denied",
            file=sys.stderr,
        )
        sys.exit(1)

    commands = JiraCommands(client, storage=storage)

    # Execute command
    command_handlers = {
        "get": cmd_get,
        "create": cmd_create,
        "update": cmd_update,
        "assign-to-me": cmd_assign_to_me,
        "comment": cmd_comment,
        "transition": cmd_transition,
        "delete-issue": cmd_delete_issue,
        "search": cmd_search,
        "types": cmd_types,
        "list": cmd_list,
        "sync": cmd_sync,
        "info": cmd_info,
        "delete": cmd_delete,
        "storage": cmd_storage,
        "set-parent": cmd_set_parent,
        "add-to-sprint": cmd_add_to_sprint,
        "add-label": cmd_add_label,
        "download-attachments": cmd_download_attachments,
        "link": cmd_link,
        "unlink": cmd_unlink,
        "link-types": cmd_link_types,
        "watchers": cmd_watchers,
        "watch": cmd_watch,
        "unwatch": cmd_unwatch,
        "log-work": cmd_log_work,
        "worklogs": cmd_worklogs,
        "attach": cmd_attach,
        "assign": cmd_assign,
        "priorities": cmd_priorities,
        "open": cmd_open,
        "whoami": cmd_whoami,
    }

    handler = command_handlers.get(args.command)
    if handler:
        handler(commands, args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
