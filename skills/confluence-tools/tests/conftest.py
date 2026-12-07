"""Shared fixtures for the confluence-tools skill tests.

The skill's code is the `atlassian-tools` CLI in the sibling jira-tools
skill, reached through this skill's `scripts/confluence` wrapper. Tests run
the wrapper exactly as SKILL.md tells an agent to, and read remote state
through the same package's ConfluenceClient.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
# The fixed path SKILL.md tells agents to use.
SCRIPTS = Path.home() / ".claude" / "skills" / "jira-tools" / "scripts"
WRAPPER = Path.home() / ".claude" / "skills" / "confluence-tools" / "scripts" / "confluence"
sys.path.insert(0, str(SCRIPTS / "src"))

DOMAIN = os.environ.get("ATLASSIAN_DOMAIN", "")
# Tests write only under a temporary parent page in the runner's default space
# (usually the personal ~space), created per session and deleted at the end.
SANDBOX_SPACE = os.environ.get("CONFLUENCE_SPACE_KEY", "")
# Read-only reference page any runner can read (set its ID and title in env).
LONG_LIVED_PAGE = (
    os.environ.get("CONFLUENCE_REFERENCE_PAGE_ID", ""),
    os.environ.get("CONFLUENCE_REFERENCE_PAGE_TITLE", ""),
)


def page_url(page_id: str) -> str:
    return f"https://{DOMAIN}/wiki/spaces/{SANDBOX_SPACE}/pages/{page_id}"


def unique_title(label: str) -> str:
    return f"e2e {label} {uuid.uuid4().hex[:8]}"


def run_cli(
    storage: Path, *args: str, timeout: int = 180
) -> subprocess.CompletedProcess[str]:
    """Run the wrapper as SKILL.md documents it, with no TTY on stdin (like an
    agent's Bash tool). `-o` keeps each test's cache in its own directory."""
    cmd = [str(WRAPPER), "-o", str(storage), *args]
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL
    )


# ── remote state helpers ────────────────────────────────────────────────


def get_adf(client: Any, page_id: str) -> dict[str, Any]:
    page = client.get_page(page_id, body_format="atlas_doc_format")
    return json.loads(page["body"]["atlas_doc_format"]["value"])


def get_version(client: Any, page_id: str) -> int:
    return client.get_page(page_id, include_body=False)["version"]["number"]


def walk(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for child in node.get("content", []) or []:
            yield from walk(child)
    elif isinstance(node, list):
        for child in node:
            yield from walk(child)


def nodes_of(adf: dict[str, Any], node_type: str) -> list[dict[str, Any]]:
    return [n for n in walk(adf) if n.get("type") == node_type]


def text_of(node: Any) -> str:
    return "".join(n.get("text", "") for n in walk(node) if n.get("type") == "text")


def split_sections(adf: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Top-level nodes grouped under the heading text that precedes them.

    Nodes before the first heading are keyed by "". Each heading node is
    the first element of its own group.
    """
    sections: dict[str, list[dict[str, Any]]] = {"": []}
    current = ""
    for node in adf.get("content", []):
        if node.get("type") == "heading":
            current = text_of(node).strip()
            sections[current] = []
        sections[current].append(node)
    return sections


# Keys Confluence (re)generates on every save; they carry no authored content.
SERVER_MANAGED_KEYS = {
    "localId", "macroId", "_parentId", "__confluenceMetadata", "__fileName", "__fileMimeType", "__fileSize",
    "placeholder",
}


def normalize_adf(node: Any) -> Any:
    """Drop server-managed keys so before/after comparisons see only content."""
    if isinstance(node, dict):
        return {
            k: normalize_adf(v) for k, v in node.items() if k not in SERVER_MANAGED_KEYS
        }
    if isinstance(node, list):
        return [normalize_adf(v) for v in node]
    return node


def delete_quietly(client: Any, page_id: str) -> None:
    """Delete a test page; Confluence DELETE sporadically returns 500, so retry."""
    from atlassian_tools.shared.exceptions import AtlassianAPIError, NotFoundError

    for attempt in range(3):
        try:
            client.delete_page(page_id)
            return
        except NotFoundError:
            return
        except AtlassianAPIError as exc:
            if attempt == 2:
                warnings.warn(f"could not delete test page {page_id}: {exc}")
            time.sleep(2)


# ── fixtures ────────────────────────────────────────────────────────────


@pytest.fixture(scope="session")
def client() -> Any:
    required = (
        "ATLASSIAN_DOMAIN",
        "ATLASSIAN_EMAIL",
        "ATLASSIAN_API_TOKEN",
        "CONFLUENCE_SPACE_KEY",
    )
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        pytest.skip(f"missing env: {', '.join(missing)}")
    from atlassian_tools.confluence_client.client import ConfluenceClient

    return ConfluenceClient(
        DOMAIN, os.environ["ATLASSIAN_EMAIL"], os.environ["ATLASSIAN_API_TOKEN"]
    )


@pytest.fixture(scope="session")
def sandbox_parent(client: Any) -> Iterator[str]:
    """Temporary parent page holding everything a test session creates."""
    from atlassian_tools.confluence_client.converter_adf import markdown_to_adf

    page = client.create_page(
        SANDBOX_SPACE,
        unique_title("confluence-tools session"),
        json.dumps(markdown_to_adf("Temporary parent for skill E2E tests.")),
        "atlas_doc_format",
    )
    yield page["id"]
    delete_quietly(client, page["id"])


class Sandbox:
    """Creates pages under the session parent and deletes them afterwards."""

    def __init__(self, client: Any, workdir: Path, parent: str) -> None:
        self.client = client
        self.workdir = workdir
        self.parent = parent
        self.page_ids: list[str] = []

    def create(self, markdown: str, title: str, parent: str | None = None) -> str:
        src = self.workdir / f"{uuid.uuid4().hex}.md"
        src.write_text(markdown, encoding="utf-8")
        res = run_cli(
            self.workdir / ".fixture-storage",
            "create", str(src), "-s", SANDBOX_SPACE, "-t", title,
            "-p", parent or self.parent,
        )
        assert res.returncode == 0, res.stdout + res.stderr
        page_id = next(
            line.split(":", 1)[1].strip()
            for line in res.stdout.splitlines()
            if line.strip().startswith("Page ID:")
        )
        self.page_ids.append(page_id)
        return page_id

    def create_adf(self, adf: dict[str, Any], title: str) -> str:
        """For content markdown cannot express (task lists, layouts, ...)."""
        page = self.client.create_page(
            SANDBOX_SPACE, title, json.dumps(adf), "atlas_doc_format",
            parent_id=self.parent,
        )
        self.page_ids.append(page["id"])
        return page["id"]

    def adopt(self, page_id: str) -> None:
        """Register a page someone else (e.g. the agent) created, for cleanup."""
        self.page_ids.append(page_id)

    def find_by_title(self, title: str) -> str | None:
        url = f"https://{DOMAIN}/wiki/rest/api/content"
        res = self.client._request(
            "GET", url, params={"title": title, "spaceKey": SANDBOX_SPACE}
        )
        results = res.get("results", [])
        return results[0]["id"] if results else None

    def cleanup(self) -> None:
        for page_id in reversed(self.page_ids):  # children before parents
            delete_quietly(self.client, page_id)


@pytest.fixture()
def sandbox(client: Any, sandbox_parent: str, tmp_path: Path) -> Iterator[Sandbox]:
    box = Sandbox(client, tmp_path, sandbox_parent)
    yield box
    box.cleanup()


# A page using the Markdown conventions references/markdown.md documents.
RICH_MD = """\
Owner: Alice

## Comparison

| <!-- adf-cell-bg: #FFECEB --> **Before** | <!-- adf-cell-bg: #DCFFF1 --> **After** |
| --- | --- |
| single API call | two-phase commit |

## Diagram

```mermaid
graph LR
  A --> B
```

## Rollout Plan

Phase 1 only.

## Links

See [Page sandbox](https://{domain}/wiki/spaces/DEV/pages/123456789)<!-- adf-card --> for context.
""".replace("{domain}", DOMAIN)

PANEL_MD = """\
Intro.

<!-- adf-panel: info -->
Panel body with **bold** text.
<!-- /adf-panel -->
"""


def _p(*inline: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "content": list(inline)}


def _t(text: str, *marks: dict[str, Any]) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "text", "text": text}
    if marks:
        node["marks"] = list(marks)
    return node


# ADF nodes that v2.x lost on retrieve -> update (Markdown has no syntax for
# them); the converter must now keep each one exactly.
RICH_NODES: dict[str, dict[str, Any]] = {
    "panel": {"type": "panel", "attrs": {"panelType": "warning"}, "content": [_p(_t("panel text"))]},
    "expand": {"type": "expand", "attrs": {"title": "Details"}, "content": [_p(_t("hidden text"))]},
    "emoji": _p(_t("mood "), {"type": "emoji", "attrs": {"shortName": ":smile:", "text": "\U0001F604"}}),
    "taskList": {"type": "taskList", "attrs": {"localId": "tl1"}, "content": [
        {"type": "taskItem", "attrs": {"localId": "ti1", "state": "TODO"}, "content": [_t("todo item")]}]},
    "decisionList": {"type": "decisionList", "attrs": {"localId": "dl1"}, "content": [
        {"type": "decisionItem", "attrs": {"localId": "di1", "state": "DECIDED"}, "content": [_t("we decided")]}]},
    "layoutSection": {"type": "layoutSection", "content": [
        {"type": "layoutColumn", "attrs": {"width": 50}, "content": [_p(_t("left col"))]},
        {"type": "layoutColumn", "attrs": {"width": 50}, "content": [_p(_t("right col"))]}]},
    "hardBreak": _p(_t("line one"), {"type": "hardBreak"}, _t("line two")),
    "orderedListStart": {"type": "orderedList", "attrs": {"order": 4}, "content": [
        {"type": "listItem", "content": [_p(_t("fourth"))]}]},
    "statusStyle": _p({"type": "status", "attrs": {"text": "DONE", "color": "green", "style": "bold"}}),
    "alignedParagraph": {"type": "paragraph", "marks": [{"type": "alignment", "attrs": {"align": "center"}}],
                         "content": [_t("centered")]},
    "textColor": _p(_t("red text", {"type": "textColor", "attrs": {"color": "#ff5630"}})),
    "blockCard": {"type": "blockCard", "attrs": {"url": "https://example.com/"}},
    "nestedExpand": {"type": "expand", "attrs": {"title": "Outer"}, "content": [
        {"type": "nestedExpand", "attrs": {"title": "Inner"}, "content": [_p(_t("deep text"))]}]},
    "tableWidths": {"type": "table", "attrs": {"layout": "center", "width": 900.0}, "content": [
        {"type": "tableRow", "content": [
            {"type": "tableHeader", "attrs": {"colspan": 1, "rowspan": 1, "colwidth": [300.0], "background": "#fffae6"},
             "content": [_p(_t("h1"))]},
            {"type": "tableHeader", "attrs": {"colspan": 1, "rowspan": 1, "colwidth": [600.0]},
             "content": [_p(_t("h2"))]}]},
        {"type": "tableRow", "content": [
            {"type": "tableCell", "attrs": {"colspan": 1, "rowspan": 1, "colwidth": [300.0]},
             "content": [_p(_t("c1")), {"type": "bulletList", "content": [{"type": "listItem", "content": [_p(_t("item"))]}]}]},
            {"type": "tableCell", "attrs": {"colspan": 1, "rowspan": 1, "colwidth": [600.0]},
             "content": [_p(_t("c2"))]}]}]},
    "mergedCells": {"type": "table", "attrs": {"layout": "default"}, "content": [
        {"type": "tableRow", "content": [
            {"type": "tableHeader", "attrs": {"colspan": 2}, "content": [_p(_t("merged header"))]}]},
        {"type": "tableRow", "content": [
            {"type": "tableCell", "content": [_p(_t("a"))]},
            {"type": "tableCell", "content": [_p(_t("b"))]}]}]},
}


def heading(text: str, level: int = 2) -> dict[str, Any]:
    return {"type": "heading", "attrs": {"level": level}, "content": [_t(text)]}


def lossy_page_adf() -> dict[str, Any]:
    """A page whose 'Summary' section is plain text and whose other sections
    hold every RICH_NODES type."""
    content = [heading("Summary"), _p(_t("Status: draft"))]
    for name, node in RICH_NODES.items():
        content += [heading(f"Section {name}"), node]
    return {"type": "doc", "version": 1, "content": content}


# ── agent run records (test_agent_e2e.py) ───────────────────────────────

RESULTS_DIR = SKILL_DIR / "tests" / "results" / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
AGENT_RECORDS: list[dict[str, Any]] = []


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: Any) -> Iterator[None]:
    outcome = yield
    report = outcome.get_result()
    record = getattr(item, "agent_record", None)
    if record is None or report.when != "call":
        return
    record["passed"] = report.passed
    if report.failed:
        crash = getattr(report.longrepr, "reprcrash", None)
        record["failure"] = crash.message if crash else str(report.longrepr)[-800:]
    AGENT_RECORDS.append(record)


def pytest_sessionfinish(session: pytest.Session) -> None:
    if AGENT_RECORDS:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        (RESULTS_DIR / "summary.json").write_text(
            json.dumps(AGENT_RECORDS, indent=2, ensure_ascii=False), encoding="utf-8"
        )


def pytest_terminal_summary(terminalreporter: Any) -> None:
    if not AGENT_RECORDS:
        return
    write = terminalreporter.write_line
    write("")
    write(f"agent runs -> {RESULTS_DIR}")
    write(f"{'case':<50}{'pass':>6}{'cost$':>8}{'turns':>7}{'tools':>7}{'err':>5}{'out_tok':>9}")
    by_case: dict[str, list[dict[str, Any]]] = {}
    for r in AGENT_RECORDS:
        by_case.setdefault(r["case"], []).append(r)
    for case, runs in by_case.items():
        n = len(runs)

        def avg(key: str, runs: list[dict[str, Any]] = runs) -> float:
            return sum(r[key] for r in runs) / len(runs)

        write(
            f"{case:<50}{sum(r['passed'] for r in runs):>4}/{n:<1}"
            f"{avg('cost_usd'):>8.3f}{avg('turns'):>7.1f}{avg('tool_calls'):>7.1f}"
            f"{avg('tool_errors'):>5.1f}{avg('output_tokens'):>9.0f}"
        )
    total = sum(r["cost_usd"] for r in AGENT_RECORDS)
    passed = sum(r["passed"] for r in AGENT_RECORDS)
    write(f"total: {passed}/{len(AGENT_RECORDS)} passed, ${total:.2f}")
