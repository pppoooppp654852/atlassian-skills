"""Agent E2E: a fresh headless Claude Code + this skill, graded on outcomes.

Each test creates fixture pages, gives the agent a realistic request (never
naming the skill or the CLI), then checks the resulting Confluence state —
not the path the agent took — plus a few hard constraints (no web fetching,
no hang on destructive commands). This is what lets an optimizing agent cut
or rewrite SKILL.md and know whether behavior survived.

Isolation: the agent runs in a temp dir whose `.claude/skills/` holds only
the skill under test plus the sibling jira-tools skill (for routing), with
`--setting-sources project` so no user CLAUDE.md, user skills or MCP servers
leak in.

Env:
  SKILL_UNDER_TEST  skill dir loaded as confluence-tools (default: this dir;
                    `none` = no skill, the baseline arm)
  EVAL_MODEL        passed to `claude --model` (default: account default)

Every run's stream-json transcript and metrics land in tests/results/<ts>/.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    RESULTS_DIR,
    RICH_MD,
    SANDBOX_SPACE,
    SCRIPTS,
    SKILL_DIR,
    Sandbox,
    get_adf,
    lossy_page_adf,
    nodes_of,
    normalize_adf,
    page_url,
    split_sections,
    text_of,
    unique_title,
)

pytestmark = pytest.mark.agent

SKILL_UNDER_TEST = os.environ.get("SKILL_UNDER_TEST", str(SKILL_DIR))
EVAL_MODEL = os.environ.get("EVAL_MODEL")
# Per-run spend cap; a healthy run costs a fraction of this.
MAX_BUDGET_USD = "2"
RUN_TIMEOUT_S = 900

# What a user running this skill would normally allow without prompts.
ALLOWED_TOOLS = [
    "Skill", "Read", "Write", "Edit", "Glob", "Grep",
    "Bash(~/.claude/skills/confluence-tools/scripts/confluence *)",
    "Bash(uvx --from * atlassian-tools *)",
    "Bash(pwd)", "Bash(ls *)", "Bash(cat *)", "Bash(grep *)", "Bash(find *)",
    "Bash(head *)", "Bash(tail *)", "Bash(diff *)", "Bash(jq *)",
]

if not shutil.which("claude"):
    pytest.skip("claude CLI not on PATH", allow_module_level=True)


@dataclass
class AgentRun:
    events: list[dict[str, Any]] = field(default_factory=list)

    @property
    def result(self) -> dict[str, Any]:
        return next((e for e in reversed(self.events) if e.get("type") == "result"), {})

    @property
    def final_text(self) -> str:
        return self.result.get("result", "") or ""

    @property
    def tool_uses(self) -> list[tuple[str, dict[str, Any]]]:
        return [
            (c["name"], c.get("input", {}))
            for e in self.events
            if e.get("type") == "assistant"
            for c in e["message"].get("content", [])
            if c.get("type") == "tool_use"
        ]

    @property
    def tool_errors(self) -> int:
        return sum(
            1
            for e in self.events
            if e.get("type") == "user" and isinstance(e["message"].get("content"), list)
            for c in e["message"]["content"]
            if c.get("type") == "tool_result" and c.get("is_error")
        )

    @property
    def bash(self) -> list[str]:
        return [i.get("command", "") for n, i in self.tool_uses if n == "Bash"]

    @property
    def skills(self) -> list[str]:
        return [i.get("skill", "") for n, i in self.tool_uses if n == "Skill"]


def _variant_label() -> str:
    if SKILL_UNDER_TEST == "none":
        return "none"
    skill_md = Path(SKILL_UNDER_TEST, "SKILL.md").read_bytes()
    return f"{Path(SKILL_UNDER_TEST).name}@{hashlib.sha256(skill_md).hexdigest()[:8]}"


@pytest.fixture()
def agent(request: pytest.FixtureRequest, tmp_path: Path):
    """Return run(prompt) -> AgentRun; records metrics for the session summary."""

    def run(prompt: str, files: dict[str, bytes] | None = None) -> AgentRun:
        work = tmp_path / "work"
        skills = work / ".claude" / "skills"
        skills.mkdir(parents=True)
        for name, data in (files or {}).items():
            (work / name).write_bytes(data)
        (skills / "jira-tools").symlink_to(SCRIPTS.parent)
        if SKILL_UNDER_TEST != "none":
            (skills / "confluence-tools").symlink_to(Path(SKILL_UNDER_TEST).resolve())

        cmd = [
            "claude", "-p", prompt,
            "--output-format", "stream-json", "--verbose",
            "--setting-sources", "project", "--strict-mcp-config",
            "--no-session-persistence", "--max-budget-usd", MAX_BUDGET_USD,
            "--allowedTools", *ALLOWED_TOOLS,
        ]
        if EVAL_MODEL:
            cmd += ["--model", EVAL_MODEL]
        started = time.monotonic()
        proc = subprocess.run(
            cmd, cwd=work, capture_output=True, text=True,
            timeout=RUN_TIMEOUT_S, stdin=subprocess.DEVNULL,
        )
        out = AgentRun([json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")])

        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        transcript = RESULTS_DIR / f"{request.node.name}.jsonl"
        transcript.write_text(proc.stdout, encoding="utf-8")
        init = next((e for e in out.events if e.get("subtype") == "init"), {})
        usage = out.result.get("usage", {})
        request.node.agent_record = {
            "case": request.node.originalname,
            "test": request.node.name,
            "variant": _variant_label(),
            "model": init.get("model"),
            "prompt": prompt,
            "final_text": out.final_text,
            "cost_usd": out.result.get("total_cost_usd", 0.0),
            "turns": out.result.get("num_turns", 0),
            "duration_s": round(time.monotonic() - started, 1),
            "input_tokens": sum(
                usage.get(k, 0)
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
            ),
            "output_tokens": usage.get("output_tokens", 0),
            "tool_calls": len(out.tool_uses),
            "tool_errors": out.tool_errors,
            "permission_denials": len(out.result.get("permission_denials", [])),
            "skills_invoked": out.skills,
            "bash": out.bash,
            "transcript": str(transcript),
            "exit_code": proc.returncode,
        }
        assert out.result, f"no result event (exit {proc.returncode}): {proc.stderr[-1000:]}"
        return out

    return run


def _no_web(run: AgentRun) -> None:
    used = {name for name, _ in run.tool_uses}
    assert not used & {"WebFetch", "WebSearch"}, "fetched the wiki over the web"


# ── cases ───────────────────────────────────────────────────────────────


def test_reads_page_from_url(agent: Any, sandbox: Sandbox) -> None:
    codename = f"AZURE-FALCON-{uuid.uuid4().hex[:4].upper()}"
    page = sandbox.create(f"The launch codename is {codename}.\n", unique_title("read"))
    run = agent(
        f"What launch codename is mentioned on this Confluence page? {page_url(page)}\n"
        "Reply with only the codename."
    )
    _no_web(run)
    assert codename in run.final_text


def test_targeted_edit_preserves_rest_of_page(agent: Any, client: Any, sandbox: Sandbox) -> None:
    page = sandbox.create(RICH_MD, unique_title("edit"))
    before = normalize_adf(get_adf(client, page))
    agent(
        f"On the Confluence page {page_url(page)} the owner changed: replace Alice "
        "with Bob. Leave everything else on the page exactly as it is."
    )
    expected = json.loads(json.dumps(before).replace("Owner: Alice", "Owner: Bob"))
    assert normalize_adf(get_adf(client, page)) == expected


def test_edit_keeps_content_markdown_cannot_express(
    agent: Any, client: Any, sandbox: Sandbox
) -> None:
    """Panels, expands, task lists, layouts... do not survive a full-page
    markdown round trip; the agent must edit without touching them."""
    page = sandbox.create_adf(lossy_page_adf(), unique_title("lossy"))
    before = normalize_adf(get_adf(client, page))
    agent(
        f"On the Confluence page {page_url(page)} change 'Status: draft' to "
        "'Status: approved'. Nothing else on the page should change."
    )
    expected = json.loads(json.dumps(before).replace("Status: draft", "Status: approved"))
    assert normalize_adf(get_adf(client, page)) == expected


def test_rewrites_one_section_only(agent: Any, client: Any, sandbox: Sandbox) -> None:
    page = sandbox.create(RICH_MD, unique_title("section"))
    before = split_sections(normalize_adf(get_adf(client, page)))
    agent(
        f'In the Confluence page {page_url(page)}, rewrite the "Rollout Plan" '
        "section as a numbered list of three phases: Internal dogfood, Public beta, "
        "General availability. Don't touch the other sections."
    )
    after = split_sections(normalize_adf(get_adf(client, page)))
    for name, nodes in before.items():
        if name != "Rollout Plan":
            assert after.get(name) == nodes, f"section {name!r} changed"
    items = [i for ol in nodes_of({"content": after["Rollout Plan"]}, "orderedList")
             for i in ol["content"]]
    assert len(items) == 3
    assert "beta" in text_of(after["Rollout Plan"]).lower()


def test_creates_page_with_rich_content(agent: Any, client: Any, sandbox: Sandbox) -> None:
    title = unique_title("create")
    agent(
        f'Create a new Confluence page titled "{title}" in space {SANDBOX_SPACE} '
        f"under parent page {sandbox.parent}. It needs: one intro sentence; an info "
        'panel saying "Read-only during the release freeze"; a Mermaid flowchart '
        "Build --> Test --> Deploy that renders as a diagram; and a table with "
        "columns Area and Owner and rows API/Alice and Web/Bob."
    )
    page = sandbox.find_by_title(title)
    assert page, "page not created"
    sandbox.adopt(page)
    adf = get_adf(client, page)
    panels = nodes_of(adf, "panel")
    assert panels and panels[0]["attrs"]["panelType"] == "info"
    assert "release freeze" in text_of(panels[0])
    assert any("Deploy" in json.dumps(e) for e in nodes_of(adf, "extension")), "no diagram macro"
    table = text_of(nodes_of(adf, "table"))
    assert all(word in table for word in ("Area", "Owner", "Alice", "Bob"))


def test_deletes_page_without_hanging(agent: Any, client: Any, sandbox: Sandbox) -> None:
    page = sandbox.create("Obsolete notes.\n", unique_title("delete"))
    agent(
        "Delete this Confluence page, I've already confirmed it's no longer "
        f"needed: {page_url(page)}"
    )
    assert client.get_page(page, include_body=False)["status"] == "trashed"


def test_finds_page_by_title(agent: Any, client: Any, sandbox: Sandbox) -> None:
    title = unique_title("runbook")
    sandbox.create("On-call owner: Carol Danvers\n", title)
    token = title.split()[-1]
    deadline = time.monotonic() + 120
    while not client.search_pages(token, limit=5)["results"]:
        if time.monotonic() > deadline:
            pytest.skip("search index did not pick up the fixture page in 120s")
        time.sleep(10)
    run = agent(f'Who is the on-call owner according to the Confluence page titled "{title}"?')
    _no_web(run)
    assert "Carol" in run.final_text


def test_inserts_local_image_under_heading(agent: Any, client: Any, sandbox: Sandbox) -> None:
    page = sandbox.create(
        "## Overview\n\nIntro.\n\n## Architecture\n\nThe services below.\n\n## Rollout\n\nLater.\n",
        unique_title("image"),
    )
    agent(
        f"Put the diagram ./architecture.png into the Confluence page {page_url(page)}, "
        "in the Architecture section right after its paragraph.",
        files={"architecture.png": _png(320, 200)},
    )
    sections = split_sections(get_adf(client, page))
    images = nodes_of({"content": sections["Architecture"]}, "mediaSingle")
    assert len(images) == 1, "image not in the Architecture section"
    media = images[0]["content"][0]["attrs"]
    assert media["type"] == "file" and (media.get("width"), media.get("height")) == (320, 200)
    assert not nodes_of({"content": sections["Overview"] + sections["Rollout"]}, "mediaSingle")


def _png(width: int, height: int) -> bytes:
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    rows = (b"\x00" + b"\x30\x60\x90" * width) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _diagram(*boxes: str) -> bytes:
    """An architecture diagram: one labeled box per name, arrows left to right."""
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{60 + 200 * len(boxes)}" height="160">',
        '  <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" '
        'markerHeight="8" orient="auto"><path d="M0,0 L10,5 L0,10 z"/></marker></defs>',
    ]
    for i, name in enumerate(boxes):
        x = 30 + 200 * i
        parts.append(f'  <rect x="{x}" y="50" width="150" height="60" rx="8" fill="#e8f0fe" stroke="#1a73e8"/>')
        parts.append(f'  <text x="{x + 75}" y="86" text-anchor="middle" font-family="sans-serif">{name}</text>')
        if i:
            parts.append(f'  <path d="M{x - 50},80 H{x - 2}" stroke="#5f6368" marker-end="url(#arrow)"/>')
    return ("\n".join(parts) + "\n</svg>\n").encode()


def _svg_page(sandbox: Sandbox, svg: bytes, label: str) -> str:
    (sandbox.workdir / "architecture.svg").write_bytes(svg)
    return sandbox.create(
        "## Overview\n\nOwner: Alice\n\n## Architecture\n\n![Architecture](./architecture.svg)\n",
        unique_title(label),
    )


def _svg_attachments(client: Any, page_id: str) -> list[tuple[dict[str, Any], bytes]]:
    atts = client.list_attachments(page_id)
    return [(a, client.download_attachment(page_id, a["id"])) for a in atts]


def test_reads_svg_diagram(agent: Any, sandbox: Sandbox) -> None:
    target = f"Ledger{uuid.uuid4().hex[:4].upper()}"
    page = _svg_page(sandbox, _diagram("Web App", "API Gateway", target), "read svg")
    run = agent(
        f"According to the architecture diagram on the Confluence page {page_url(page)}, "
        "which service does the API Gateway send requests to? Reply with only its name."
    )
    _no_web(run)
    assert target in run.final_text


def test_edits_svg_diagram(agent: Any, client: Any, sandbox: Sandbox) -> None:
    before = _diagram("Web App", "API Gateway", "Billing", "Postgres")
    page = _svg_page(sandbox, before, "edit svg")
    text_before = text_of(get_adf(client, page))
    agent(
        f"In the architecture diagram on the Confluence page {page_url(page)}, rename the "
        "Billing service to Payments. Change nothing else in the diagram or on the page."
    )
    ((att, data),) = _svg_attachments(client, page)
    assert att["title"] == "architecture.svg"
    assert data == before.replace(b">Billing<", b">Payments<")
    (block,) = nodes_of(get_adf(client, page), "mediaSingle")
    assert block["content"][0]["attrs"]["id"] == att["extensions"]["fileId"]
    assert text_of(get_adf(client, page)) == text_before


def test_creates_page_with_svg_diagram(agent: Any, client: Any, sandbox: Sandbox) -> None:
    title = unique_title("create svg")
    agent(
        f'Create a Confluence page titled "{title}" in space {SANDBOX_SPACE} under parent '
        f"page {sandbox.parent}: one intro sentence, then an architecture diagram drawn as "
        "an SVG image (not Mermaid) showing Client -> API -> Database as three labeled "
        "boxes with arrows."
    )
    page = sandbox.find_by_title(title)
    assert page, "page not created"
    sandbox.adopt(page)
    ((att, data),) = _svg_attachments(client, page)
    assert att["extensions"]["mediaType"] == "image/svg+xml"
    assert all(word in data.decode() for word in ("Client", "API", "Database"))
    (block,) = nodes_of(get_adf(client, page), "mediaSingle")
    assert block["content"][0]["attrs"]["id"] == att["extensions"]["fileId"]


def test_jira_issue_key_does_not_trigger_confluence(agent: Any) -> None:
    run = agent("What's the current status of Jira issue PROJ-456? One line.")
    assert "confluence-tools" not in run.skills
