from __future__ import annotations

import argparse
import ast
import io
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import responses
from atlassian_tools import auth_cli, confluence_cli, jira_cli

SITE = "https://test.atlassian.net"
JIRA = f"{SITE}/rest/api/3"
AGILE = f"{SITE}/rest/agile/1.0"
WIKI = f"{SITE}/wiki/api/v2"
V1 = f"{SITE}/wiki/rest/api"
TESTS = Path(__file__).parent


@dataclass
class Case:
    argv: list[str]
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    out: list[str] = field(default_factory=list)
    code: int = 0
    stdin: str = ""
    files: dict[str, str] = field(default_factory=dict)
    before: list[list[str]] = field(default_factory=list)


def adf(*texts: str) -> dict[str, Any]:
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": t}]} for t in texts],
    }


def issue(key: str = "PROJ-1", **fields: Any) -> dict[str, Any]:
    return {
        "id": "10001",
        "key": key,
        "fields": {
            "summary": "Fix login",
            "status": {"name": "To Do"},
            "issuetype": {"name": "Task"},
            "project": {"key": "PROJ"},
            "assignee": None,
            "reporter": None,
            "description": adf("Body"),
            **fields,
        },
    }


def page(page_id: str = "123", title: str = "Plan", version: int = 3, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "id": page_id,
        "title": title,
        "status": "current",
        "spaceId": "99",
        "parentId": "1",
        "version": {"number": version},
        "body": {
            "atlas_doc_format": {"value": json.dumps(body or adf("Hello"))},
            "storage": {"value": "<p>Hello</p>"},
        },
    }


SECTIONED = {
    "type": "doc",
    "version": 1,
    "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Plan"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "Old"}]},
        {"type": "table", "content": [{"type": "tableRow", "content": [
            {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "a"}]}]}]}]},
        {"type": "bulletList", "content": [{"type": "listItem", "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "x"}]}]}]},
        {"type": "codeBlock", "content": [{"type": "text", "text": "print(1)"}]},
    ],
}

GET_ISSUE = ("GET", f"{JIRA}/issue/PROJ-1", issue())
MYSELF = ("GET", f"{JIRA}/myself", {"accountId": "acc-1", "displayName": "Me"})


def structural(op: str, *extra: str) -> Case:
    return Case(
        [op, "123", *extra],
        [("GET", f"{WIKI}/pages/123", page(body=SECTIONED)), ("PUT", f"{WIKI}/pages/123", page(version=4))],
        ["Saved: Plan", "Version: 4"],
    )


def content_type(command: str, endpoint: str, *extra: str) -> Case:
    return Case(
        [command, "Board", "-s", "DEV", *extra],
        [
            ("GET", f"{WIKI}/spaces", {"results": [{"id": 99, "key": "DEV"}]}),
            ("POST", f"{WIKI}/{endpoint}", {"id": "555", "title": "Board", "_links": {"webui": "/x/555"}}),
        ],
        ["(id=555)", "URL: https://test.atlassian.net/wiki/x/555"],
    )


JIRA_CASES: dict[str, Case | str] = {
    "get": "test_cli_e2e.py::TestJiraCliE2E::test_get_with_mocked_api",
    "create": "test_cli_e2e.py::TestJiraCliE2E::test_create_with_sprint_id",
    "list": "test_cli_e2e.py::TestJiraCliE2E::test_list_empty_storage_emits_envelope",
    "assign": "test_cli_e2e.py::TestJiraCliE2E::test_assign_resolves_email_and_puts_assignee",
    "priorities": "test_cli_e2e.py::TestJiraCliE2E::test_priorities_site_level",
    "open": "test_cli_e2e.py::TestJiraCliE2E::test_open_calls_webbrowser",
    "whoami": "test_cli_e2e.py::TestJiraCliE2E::test_whoami_prints_account_fields",
    "update": Case(
        ["update", "PROJ-1", "--summary", "New title"],
        [("PUT", f"{JIRA}/issue/PROJ-1", None, 204), GET_ISSUE],
        ["Updated: PROJ-1", "Fields: summary"],
    ),
    "assign-to-me": Case(
        ["assign-to-me", "PROJ-1"],
        [MYSELF, ("PUT", f"{JIRA}/issue/PROJ-1/assignee", None, 204), GET_ISSUE],
        ["Assigned PROJ-1 to you"],
    ),
    "comment": Case(
        ["comment", "PROJ-1", "Looks good"],
        [("POST", f"{JIRA}/issue/PROJ-1/comment", {"id": "c1"}), GET_ISSUE],
        ["Comment added to PROJ-1"],
    ),
    "transition": Case(
        ["transition", "PROJ-1", "Done"],
        [
            ("GET", f"{JIRA}/issue/PROJ-1/transitions", {"transitions": [{"id": "31", "name": "Done", "to": {"name": "Done"}}]}),
            ("POST", f"{JIRA}/issue/PROJ-1/transitions", None, 204),
            GET_ISSUE,
        ],
        ["Transitioned PROJ-1 to 'Done'"],
    ),
    "delete-issue": Case(
        ["delete-issue", "PROJ-1"],
        [("DELETE", f"{JIRA}/issue/PROJ-1", None, 204)],
        ["Issue PROJ-1 deleted from Jira"],
        stdin="yes\n",
    ),
    "search": Case(
        ["search", "project = PROJ"],
        [("GET", f"{JIRA}/search/jql", {"issues": [issue()]})],
        ["Found 1 issue(s)", "[PROJ-1] Fix login"],
    ),
    "types": Case(
        ["types", "PROJ"],
        [("GET", f"{JIRA}/issue/createmeta", {"projects": [{"issuetypes": [{"id": "1", "name": "Bug", "subtask": False}]}]})],
        ["Issue types for PROJ", "Bug - ID: 1"],
    ),
    "sync": Case(["sync", "PROJ-1"], [GET_ISSUE], ["Issue PROJ-1 synced successfully"]),
    "info": Case(["info", "PROJ-1"], [GET_ISSUE], ["Issue: PROJ-1", "Summary: Fix login"], before=[["get", "PROJ-1"]]),
    "delete": Case(["delete", "PROJ-1"], [GET_ISSUE], ["Issue PROJ-1 deleted from local storage"], before=[["get", "PROJ-1"]]),
    "storage": Case(["storage"], [], ["Storage information", "Total issues: 0"]),
    "set-parent": Case(
        ["set-parent", "PROJ-2", "PROJ-1"],
        [
            ("PUT", f"{JIRA}/issue/PROJ-2", None, 204),
            ("GET", f"{JIRA}/issue/PROJ-2", issue("PROJ-2", parent={"key": "PROJ-1"})),
            GET_ISSUE,
        ],
        ["Set parent of PROJ-2 to PROJ-1"],
    ),
    "add-to-sprint": Case(
        ["add-to-sprint", "PROJ-1", "--sprint", "Sprint *", "--project", "PROJ"],
        [
            ("GET", f"{AGILE}/board", {"values": [{"id": 7}]}),
            ("GET", f"{AGILE}/board/7/sprint", {"values": [{"id": 70, "name": "Sprint 12"}]}),
            ("POST", f"{AGILE}/sprint/70/issue", None, 204),
        ],
        ["Added 1 issue(s) to sprint: Sprint 12"],
    ),
    "add-label": Case(
        ["add-label", "PROJ-1", "urgent"],
        [("GET", f"{JIRA}/issue/PROJ-1", issue(labels=["old"])), ("PUT", f"{JIRA}/issue/PROJ-1", None, 204)],
        ["Added labels to PROJ-1", "Added labels to 1/1 issues"],
    ),
    "download-attachments": Case(
        ["download-attachments", "PROJ-1", "out"],
        [
            ("GET", f"{JIRA}/issue/PROJ-1", issue(attachment=[
                {"id": "9", "filename": "log.txt", "size": 5, "content": f"{JIRA}/attachment/content/9"}])),
            ("GET", f"{JIRA}/attachment/content/9", b"hello"),
        ],
        ["1/1 attachments downloaded", "log.txt"],
    ),
    "link": Case(
        ["link", "PROJ-1", "Blocks", "PROJ-2"],
        [("POST", f"{JIRA}/issueLink", None, 201)],
        ["Linked PROJ-1 --[Blocks]--> PROJ-2"],
    ),
    "unlink": Case(["unlink", "10"], [("DELETE", f"{JIRA}/issueLink/10", None, 204)], ["Removed link 10"]),
    "link-types": Case(
        ["link-types"],
        [("GET", f"{JIRA}/issueLinkType", {"issueLinkTypes": [{"name": "Blocks", "inward": "is blocked by", "outward": "blocks"}]})],
        ["Blocks: is blocked by / blocks"],
    ),
    "watchers": Case(
        ["watchers", "PROJ-1"],
        [("GET", f"{JIRA}/issue/PROJ-1/watchers", {"watchCount": 1, "watchers": [{"displayName": "Ann"}]})],
        ["Watchers on PROJ-1 (1)", "- Ann"],
    ),
    "watch": Case(
        ["watch", "PROJ-1"],
        [MYSELF, ("POST", f"{JIRA}/issue/PROJ-1/watchers", None, 204)],
        ["Now watching PROJ-1"],
    ),
    "unwatch": Case(
        ["unwatch", "PROJ-1"],
        [MYSELF, ("DELETE", f"{JIRA}/issue/PROJ-1/watchers", None, 204)],
        ["Stopped watching PROJ-1"],
    ),
    "log-work": Case(
        ["log-work", "PROJ-1", "1h"],
        [("POST", f"{JIRA}/issue/PROJ-1/worklog", {"id": "w1"})],
        ["Logged 1h on PROJ-1 (worklog id: w1)"],
    ),
    "worklogs": Case(
        ["worklogs", "PROJ-1"],
        [("GET", f"{JIRA}/issue/PROJ-1/worklog", {"worklogs": [
            {"author": {"displayName": "Ann"}, "timeSpent": "1h", "started": "2026-12-01T10:00:00.000+0000"}]})],
        ["Worklogs on PROJ-1 (1)", "[2026-12-01] Ann: 1h"],
    ),
    "attach": Case(
        ["attach", "PROJ-1", "notes.txt"],
        [("POST", f"{JIRA}/issue/PROJ-1/attachments", [{"id": "a1", "filename": "notes.txt"}])],
        ["Uploaded: notes.txt (id=a1)"],
        files={"notes.txt": "hi"},
    ),
}

CONFLUENCE_CASES: dict[str, Case | str] = {
    "retrieve": "test_cli_e2e.py::TestConfluenceCliE2E::test_retrieve_with_mocked_api",
    "list": "test_cli_e2e.py::TestConfluenceCliE2E::test_list_empty_storage_emits_envelope",
    "sync": "test_cli_handlers.py::TestConfluenceSync::test_sync_single",
    "info": "test_cli_handlers.py::TestConfluenceReadHuman::test_info_prints_metadata",
    "update": "test_svg_files.py::TestRoundTrip::test_edited_svg_goes_up_as_a_new_version_and_comes_back_identical",
    "labels": "test_cli_handlers.py::TestConfluenceSimplePassThroughs::test_labels_prints_names",
    "add-label": "test_cli_handlers.py::TestConfluenceSimplePassThroughs::test_add_label",
    "remove-label": "test_cli_handlers.py::TestConfluenceSimplePassThroughs::test_remove_label",
    "delete-from-confluence": Case(
        ["delete-from-confluence", "123", "--yes"],
        [("GET", f"{WIKI}/pages/123", page()), ("DELETE", f"{WIKI}/pages/123", None, 204)],
        ["Moved page 'Plan' (123) to the trash"],
    ),
    "storage": Case(["storage"], [], ["Storage statistics", "Total pages: 0"]),
    "search": Case(
        ["search", "release plan"],
        [("GET", f"{V1}/search", {"totalSize": 1, "results": [
            {"content": {"id": "123", "title": "Release plan", "type": "page"}, "url": "/spaces/DEV/pages/123", "excerpt": "x"}]})],
        ["Release plan", "123"],
    ),
    "create": Case(
        ["create", "draft.md", "-s", "DEV", "-t", "Plan"],
        [
            ("GET", f"{WIKI}/spaces", {"results": [{"id": 99, "key": "DEV"}]}),
            ("POST", f"{WIKI}/pages", page(version=1)),
            ("GET", f"{WIKI}/pages/123", page(version=1)),
        ],
        ["Saved: Plan", "Page ID: 123", "Version: 1"],
        files={"draft.md": "Hello\n"},
    ),
    "versions": Case(
        ["versions", "123"],
        [("GET", f"{V1}/content/123/version", {"results": [
            {"number": 3, "when": "2026-12-01T10:00:00.000Z", "by": {"displayName": "Ann"}, "message": "edit"}]})],
        ["Version history for page 123", "v3", "Ann", "edit"],
    ),
    "get-version": Case(
        ["get-version", "123", "2"],
        [("GET", f"{WIKI}/pages/123", {**page(version=2), "version": {"number": 2, "authorId": "acc-1", "createdAt": "2026-12-01T10:00:00Z"}})],
        ["Retrieved version v2 of 'Plan'", "Author: acc-1"],
    ),
    "restrict": Case(
        ["restrict", "123", "--users", "acc-1"],
        [("POST", f"{V1}/content/123/restriction", {})],
        ["Set read restriction on page 123 to 1 user(s)", "acc-1"],
    ),
    "attach": Case(
        ["attach", "123", "notes.txt"],
        [
            ("GET", f"{V1}/content/123/child/attachment", {"results": []}),
            ("POST", f"{V1}/content/123/child/attachment", {"results": [
                {"id": "att9", "title": "notes.txt", "extensions": {"fileSize": 2}, "_links": {"download": "/download/notes.txt"}}]}),
        ],
        ["Uploaded: notes.txt", "Attachment ID: att9"],
        files={"notes.txt": "hi"},
    ),
    "comments": Case(
        ["comments", "123"],
        [("GET", f"{V1}/content/123/child/comment", {"results": [
            {"authorId": "acc-1", "createdAt": "2026-12-01T10:00:00Z",
             "body": {"atlas_doc_format": {"value": json.dumps(adf("Nice"))}}}]})],
        ["Comments on page 123 (1)", "Nice"],
    ),
    "add-comment": Case(
        ["add-comment", "123", "Looks good"],
        [("POST", f"{V1}/content", {"id": "c1"})],
        ["Comment added to page 123"],
    ),
    "find-user": Case(
        ["find-user", "ann"],
        [("GET", f"{V1}/search/user", {"results": [{"user": {"accountId": "acc-1", "displayName": "Ann", "email": "ann@example.com"}}]})],
        ["acc-1  Ann"],
    ),
    "spaces": Case(
        ["spaces"],
        [("GET", f"{WIKI}/spaces", {"results": [{"id": 99, "key": "DEV", "name": "Dev", "type": "global"}]})],
        ["Spaces (1)", "[DEV] Dev (id=99, type=global)"],
    ),
    "create-whiteboard": content_type("create-whiteboard", "whiteboards"),
    "create-database": content_type("create-database", "databases"),
    "create-embed": content_type("create-embed", "embeds", "--embed-url", "https://example.com"),
    "create-folder": content_type("create-folder", "folders"),
    "move": Case(
        ["move", "123", "--parent", "456"],
        [
            ("GET", f"{WIKI}/pages/123", page()),
            ("PUT", f"{WIKI}/pages/123", page(version=4)),
            ("PUT", f"{WIKI}/pages/123", {**page(version=5), "parentId": "456"}),
        ],
        ["Moved page 123 to parent 456"],
    ),
    "rename": Case(
        ["rename", "123", "--title", "New name"],
        [
            ("GET", f"{WIKI}/pages/123", page()),
            ("GET", f"{WIKI}/pages/123", page()),
            ("PUT", f"{WIKI}/pages/123", page(title="New name", version=4)),
        ],
        ["Renamed: 'Plan' -> 'New name'"],
    ),
    "diff": Case(
        ["diff", "123"],
        [("GET", f"{WIKI}/pages/123", page()), ("GET", f"{WIKI}/pages/123", page(body=adf("Hello", "Remote line")))],
        ["Remote line"],
        before=[["retrieve", "123"]],
    ),
    "upload-folder": Case(
        ["upload-folder", "456", "docs"],
        [("GET", f"{WIKI}/pages/456", page("456", "Parent")), ("POST", f"{WIKI}/pages", page("777", "Intro", 1))],
        ["Created: 1", "+ [777] Intro"],
        files={"docs/intro.md": "# Intro\n"},
    ),
    "add-table-row": structural("add-table-row", "b"),
    "add-list-item": structural("add-list-item", "y"),
    "insert-section": structural("insert-section", "Plan", "Inserted"),
    "replace-section": structural("replace-section", "-H", "Plan", "-c", "New"),
    "add-panel": structural("add-panel", "info", "Note"),
    "append-to-code": structural("append-to-code", "print(2)"),
    "add-expand": structural("add-expand", "More", "Hidden"),
    "add-rule": structural("add-rule"),
}

AUTH_CASES: dict[str, Case | str] = {
    "login": "test_auth_cli.py::TestCmdLogin::test_full_flow_success",
    "status": "test_auth_cli.py::TestCmdStatus::test_status_basic",
    "logout": "test_auth_cli.py::TestCmdLogout::test_logout_with_token",
    "export": "test_auth_cli.py::TestCmdExport::test_export_env_vars",
}

CLIS: dict[str, tuple[Callable[[], None], dict[str, Case | str]]] = {
    "jira": (jira_cli.main, JIRA_CASES),
    "confluence": (confluence_cli.main, CONFLUENCE_CASES),
    "auth": (auth_cli.main, AUTH_CASES),
}


def parser(main: Callable[[], None]) -> argparse.ArgumentParser:
    class Built(Exception):
        pass

    captured: dict[str, argparse.ArgumentParser] = {}
    original = argparse.ArgumentParser.parse_args

    def grab(self: argparse.ArgumentParser, *args: Any, **kwargs: Any) -> None:
        captured["parser"] = self
        raise Built

    argparse.ArgumentParser.parse_args = grab
    try:
        main()
    except Built:
        pass
    finally:
        argparse.ArgumentParser.parse_args = original
    return captured["parser"]


def subparsers(p: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    return next(a for a in p._actions if isinstance(a, argparse._SubParsersAction)).choices


@pytest.mark.parametrize("cli", CLIS)
def test_every_subcommand_has_an_end_to_end_case(cli: str) -> None:
    main, cases = CLIS[cli]
    assert set(cases) == set(subparsers(parser(main)))


@pytest.mark.parametrize("cli", CLIS)
def test_every_help_text_renders(cli: str) -> None:
    pending = [parser(CLIS[cli][0])]
    while pending:
        p = pending.pop()
        assert p.format_help()
        pending += [sub for a in p._actions if isinstance(a, argparse._SubParsersAction) for sub in a.choices.values()]


def _defined_tests(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            found.add(node.name)
        if isinstance(node, ast.ClassDef):
            found |= {f"{node.name}::{f.name}" for f in node.body if isinstance(f, ast.FunctionDef)}
    return found


@pytest.mark.parametrize(
    "ref", sorted({c for _, cases in CLIS.values() for c in cases.values() if isinstance(c, str)})
)
def test_case_reference_names_an_existing_test(ref: str) -> None:
    file, name = ref.split("::", 1)
    assert name in _defined_tests(TESTS / file)


@pytest.fixture()
def site(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("ATLASSIAN_EMAIL", "test@example.com")
    monkeypatch.setenv("ATLASSIAN_API_TOKEN", "dummy-token")
    monkeypatch.setenv("ATLASSIAN_DOMAIN", "test.atlassian.net")
    monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(tmp_path / "storage"))
    for var in ("ATLASSIAN_TOKEN", "ATLASSIAN_CLOUD_ID", "JIRA_PROJECT_KEY", "JIRA_SPRINT_NAME_PATTERN",
                "JIRA_DEFAULT_LABELS", "CONFLUENCE_SPACE_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr("atlassian_tools.shared.oauth.OAUTH_TOKEN_FILE", tmp_path / "no-oauth.json")
    monkeypatch.setattr("time.sleep", lambda _s: None)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _run(main: Callable[[], None], argv: list[str], monkeypatch: pytest.MonkeyPatch, stdin: str) -> int:
    monkeypatch.setattr(sys, "argv", ["cli", *argv])
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    try:
        main()
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    return 0


INLINE = [
    pytest.param(cli, name, id=f"{cli} {name}")
    for cli, (_, cases) in CLIS.items()
    for name, case in cases.items()
    if isinstance(case, Case)
]


@pytest.mark.parametrize(("cli", "name"), INLINE)
def test_subcommand_end_to_end(
    cli: str, name: str, site: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main, cases = CLIS[cli]
    case = cases[name]
    assert isinstance(case, Case)
    for rel, text in case.files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(text, encoding="utf-8")
    with responses.RequestsMock(assert_all_requests_are_fired=True) as mock:
        for method, url, body, *status in case.calls:
            kwargs: dict[str, Any] = {"status": status[0] if status else 200}
            if isinstance(body, bytes):
                kwargs["body"] = body
            elif body is not None:
                kwargs["json"] = body
            mock.add(method, url, **kwargs)
        for argv in case.before:
            assert _run(main, argv, monkeypatch, "") == 0, capsys.readouterr()
        capsys.readouterr()
        code = _run(main, case.argv, monkeypatch, case.stdin)
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert code == case.code, output
    for expected in case.out:
        assert expected in output
