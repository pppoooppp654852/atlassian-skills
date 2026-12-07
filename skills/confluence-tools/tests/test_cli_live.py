"""Live: the workflows SKILL.md teaches, run as the agent runs them.

Every call goes through the `scripts/confluence` wrapper (the cached build
agents actually execute), against pages created under a temporary parent in
the runner's personal space and deleted afterwards.

Known CLI bugs are `xfail(strict=True)`: the suite stays green, and the test
turns red (XPASS) once the bug is fixed, as a reminder to drop the marker and
update SKILL.md.
"""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    DOMAIN,
    LONG_LIVED_PAGE,
    SANDBOX_SPACE,
    RICH_NODES,
    PANEL_MD,
    RICH_MD,
    Sandbox,
    get_adf,
    get_version,
    lossy_page_adf,
    nodes_of,
    page_url,
    run_cli,
    split_sections,
    text_of,
    unique_title,
    normalize_adf,
)

pytestmark = pytest.mark.live


def _ok(res: subprocess.CompletedProcess[str]) -> str:
    assert res.returncode == 0, f"exit {res.returncode}\n{res.stdout}\n{res.stderr}"
    return res.stdout


def _envelope(res: subprocess.CompletedProcess[str]) -> dict[str, Any]:
    return json.loads(res.stdout.strip().splitlines()[-1])


def _retrieve_md(storage: Path, page_id: str) -> Path:
    env = _envelope(run_cli(storage, "retrieve", page_id, "-f", "--json"))
    assert env["type"] == "retrieve_result", env
    return Path(env["data"]["markdown_file"])


@pytest.fixture()
def rich_page(sandbox: Sandbox) -> str:
    return sandbox.create(RICH_MD, unique_title("rich"))


# ── create / retrieve ───────────────────────────────────────────────────


def test_create_converts_every_documented_marker(client: Any, rich_page: str) -> None:
    adf = get_adf(client, rich_page)
    assert any(
        c.get("attrs", {}).get("background") == "#FFECEB"
        for c in nodes_of(adf, "tableHeader") + nodes_of(adf, "tableCell")
    )
    assert any("A --> B" in json.dumps(e) for e in nodes_of(adf, "extension"))
    assert nodes_of(adf, "inlineCard")


def test_retrieve_json_points_at_editable_markdown(tmp_path: Path, rich_page: str) -> None:
    md = _retrieve_md(tmp_path, rich_page).read_text(encoding="utf-8")
    assert "Owner: Alice" in md
    assert "```mermaid" in md
    assert "<!-- adf-cell-bg: #FFECEB -->" in md
    assert "<!-- adf-card -->" in md


def test_retrieve_accepts_full_url(tmp_path: Path, rich_page: str) -> None:
    env = _envelope(run_cli(tmp_path, "retrieve", page_url(rich_page), "--json"))
    assert env["data"]["page_id"] == rich_page


def test_list_and_info_json_envelopes(tmp_path: Path, rich_page: str) -> None:
    _retrieve_md(tmp_path, rich_page)
    listing = _envelope(run_cli(tmp_path, "list", "--json"))
    assert listing["type"] == "page_list"
    assert rich_page in {p["id"] for p in listing["data"]["pages"]}
    info = _envelope(run_cli(tmp_path, "info", rich_page, "--json"))
    assert info["type"] == "page_info"
    assert info["data"]["title"].startswith("e2e rich")


def test_retrieve_unknown_page_returns_error_envelope(tmp_path: Path) -> None:
    res = run_cli(tmp_path, "retrieve", "1", "--json")
    assert res.returncode != 0
    assert _envelope(res) == {"type": "error", "data": {"kind": "not_found", "page_id": "1"}}


# ── update workflow ─────────────────────────────────────────────────────


def test_panel_marker_creates_native_panel(client: Any, sandbox: Sandbox) -> None:
    page = sandbox.create(PANEL_MD, unique_title("panel"))
    panels = nodes_of(get_adf(client, page), "panel")
    assert panels and panels[0]["attrs"]["panelType"] == "info"


@pytest.mark.parametrize("node", sorted(RICH_NODES))
def test_full_update_preserves_node(
    client: Any, tmp_path: Path, sandbox: Sandbox, node: str
) -> None:
    """Retrieve -> update with no edits leaves the page exactly as stored."""
    adf = {"type": "doc", "version": 1, "content": [RICH_NODES[node]]}
    page = sandbox.create_adf(adf, unique_title(node))
    before = normalize_adf(get_adf(client, page))
    md = _retrieve_md(tmp_path, page)
    _ok(run_cli(tmp_path, "update", page, "--file", str(md)))
    assert normalize_adf(get_adf(client, page)) == before


def test_replace_section_preserves_rich_nodes_elsewhere(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    """replace-section touches only the edited section."""
    page = sandbox.create_adf(lossy_page_adf(), unique_title("lossy"))
    before = normalize_adf(get_adf(client, page))
    _ok(run_cli(
        tmp_path, "replace-section", page,
        "--heading", "Summary", "--content", "Status: approved",
    ))
    expected = json.loads(json.dumps(before).replace("Status: draft", "Status: approved"))
    assert normalize_adf(get_adf(client, page)) == expected


def test_update_keeps_each_table_layout(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    """Tables of different widths keep their own layout; a plain update
    changes neither them nor the page width."""
    row = RICH_NODES["mergedCells"]["content"][1]  # a plain two-cell row

    def table(layout: str) -> dict[str, Any]:
        return {"type": "table", "attrs": {"layout": layout}, "content": [row]}

    adf = {"type": "doc", "version": 1, "content": [table("default"), table("full-width"), table("wide")]}
    page = sandbox.create_adf(adf, unique_title("width"))
    md = _retrieve_md(tmp_path, page)
    md.write_text(md.read_text() + "\nAdded line.\n", encoding="utf-8")
    _ok(run_cli(tmp_path, "update", page, "--file", str(md)))
    layouts = [t["attrs"]["layout"] for t in nodes_of(get_adf(client, page), "table")]
    assert layouts == ["default", "full-width", "wide"]


def test_noop_update_is_lossless(client: Any, tmp_path: Path, rich_page: str) -> None:
    """retrieve -> update --file with no edits must not change the page."""
    before = normalize_adf(get_adf(client, rich_page))
    md = _retrieve_md(tmp_path, rich_page)
    _ok(run_cli(tmp_path, "update", rich_page, "--file", str(md)))
    assert normalize_adf(get_adf(client, rich_page)) == before


def test_targeted_edit_changes_only_that_text(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    before = normalize_adf(get_adf(client, rich_page))
    md = _retrieve_md(tmp_path, rich_page)
    md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")
    _ok(run_cli(tmp_path, "update", rich_page, "--file", str(md)))
    after = normalize_adf(get_adf(client, rich_page))
    expected = json.loads(json.dumps(before).replace("Owner: Alice", "Owner: Bob"))
    assert after == expected


def test_replace_section_leaves_other_sections_untouched(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    before = get_adf(client, rich_page)
    section = tmp_path / "section.md"
    section.write_text("Phase 1 and phase 2.\n", encoding="utf-8")
    _ok(run_cli(
        tmp_path, "replace-section", rich_page,
        "--heading", "Rollout Plan", "--file", str(section),
    ))
    after = get_adf(client, rich_page)
    b, a = split_sections(normalize_adf(before)), split_sections(normalize_adf(after))
    assert a.keys() == b.keys()
    for name in b:
        if name != "Rollout Plan":
            assert a[name] == b[name], f"section {name!r} changed"
    heading = split_sections(before)["Rollout Plan"][0]
    assert split_sections(after)["Rollout Plan"][0] == heading, "heading localId changed"
    assert "Phase 1 and phase 2." in text_of(a["Rollout Plan"])


def _png(width: int, height: int, noise: bool = False) -> bytes:
    """An RGB PNG of the given size, built without Pillow. Solid color unless
    `noise`, which does not compress: about 3 bytes per pixel."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    def row() -> bytes:
        return b"\x00" + (os.urandom(3 * width) if noise else b"\x20\x80\xc0" * width)

    rows = b"".join(row() for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _attachments(client: Any, page_id: str) -> list[dict[str, Any]]:
    return client._request(
        "GET", f"https://{DOMAIN}/wiki/rest/api/content/{page_id}/child/attachment"
    )["results"]


def _page_with_image(sandbox: Sandbox, tmp_path: Path, png: bytes) -> str:
    """SKILL.md: create the page, then `update` it with `![alt](./img.png)`.
    The path is relative to the markdown file, not the CLI's cwd."""
    page = sandbox.create("Intro.\n", unique_title("image"))
    (tmp_path / "chart.png").write_bytes(png)
    md = tmp_path / "page.md"
    md.write_text("Intro.\n\n![Release chart](./chart.png)\n\nAfter.\n", encoding="utf-8")
    _ok(run_cli(tmp_path, "update", page, "--file", str(md)))
    return page


def test_update_uploads_local_image_shown_at_natural_size(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    width, height = 640, 360  # narrower than the page column: shown at natural size
    png = _png(width, height)
    page = _page_with_image(sandbox, tmp_path, png)

    # Uploaded: the file is now the page's only attachment, with the same bytes.
    attachments = _attachments(client, page)
    assert [a["title"] for a in attachments] == ["chart.png"]
    att = attachments[0]
    file_id = att["extensions"]["fileId"]
    res = client._session.get(
        f"https://{DOMAIN}/wiki{att['_links']['download']}",
        headers={"Accept": "*/*"}, timeout=60,
    )
    assert res.status_code == 200, res.status_code
    assert res.content == png

    # Embedded at its own size: one image block on that attachment, carrying
    # the file's pixel dimensions and no scaling (no width also means natural).
    (block,) = nodes_of(get_adf(client, page), "mediaSingle")
    media = block["content"][0]["attrs"]
    assert (media["type"], media["id"], media["alt"]) == ("file", file_id, "Release chart")
    assert (media["width"], media["height"]) == (width, height)
    assert block["attrs"].get("widthType", "pixel") == "pixel"
    assert block["attrs"].get("width", width) == width

    # Visible: the rendered page has an <img> showing that attachment. (Its
    # src is the browser URL, which answers 401 to API tokens; the bytes were
    # checked through the REST download link above.)
    view = client._request(
        "GET", f"https://{DOMAIN}/wiki/rest/api/content/{page}",
        params={"expand": "body.view"},
    )["body"]["view"]["value"]
    (img,) = [t for t in re.findall(r"<img\b[^>]*>", view) if f'data-media-id="{file_id}"' in t]
    assert f'data-linked-resource-id="{att["id"].removeprefix("att")}"' in img
    assert f'src="https://{DOMAIN}/wiki/download/attachments/{page}/chart.png?' in img


def test_oversize_image_stops_update_before_saving(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    """The site rejects attachments over 1 MB (HTTP 413). Saving the page
    anyway would publish a broken image, so the CLI must stop first."""
    page = sandbox.create("Intro.\n", unique_title("big image"))
    version = get_version(client, page)
    big = _png(640, 640, noise=True)
    assert len(big) > 1024 * 1024
    (tmp_path / "big.png").write_bytes(big)
    md = tmp_path / "page.md"
    md.write_text("Intro.\n\n![Too big](./big.png)\n\nAfter.\n", encoding="utf-8")
    res = run_cli(tmp_path, "update", page, "--file", str(md))
    assert res.returncode != 0
    assert "big.png" in res.stdout + res.stderr
    assert get_version(client, page) == version


def test_update_from_retrieve_keeps_existing_image(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    """Retrieved markdown names the attachment, not a local file: editing the
    text around it must keep the image as is and upload nothing."""
    page = _page_with_image(sandbox, tmp_path, _png(640, 360))
    before = normalize_adf(get_adf(client, page))
    files = [a["extensions"]["fileId"] for a in _attachments(client, page)]
    md = _retrieve_md(tmp_path, page)
    md.write_text(md.read_text().replace("After.", "After, edited."), encoding="utf-8")
    _ok(run_cli(tmp_path, "update", page, "--file", str(md), "--width", "default"))
    expected = json.loads(json.dumps(before).replace("After.", "After, edited."))
    assert normalize_adf(get_adf(client, page)) == expected
    assert [a["extensions"]["fileId"] for a in _attachments(client, page)] == files


def test_replace_section_uploads_local_image(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    (tmp_path / "flow.png").write_bytes(_png(320, 180))
    section = tmp_path / "section.md"
    section.write_text("Phase 1 only.\n\n![Rollout flow](./flow.png)\n", encoding="utf-8")
    _ok(run_cli(
        tmp_path, "replace-section", rich_page,
        "--heading", "Rollout Plan", "--file", str(section),
    ))
    (att,) = _attachments(client, rich_page)
    rollout = split_sections(get_adf(client, rich_page))["Rollout Plan"]
    (block,) = nodes_of({"content": rollout}, "mediaSingle")
    media = block["content"][0]["attrs"]
    assert (media["id"], media["width"], media["height"]) == (
        att["extensions"]["fileId"], 320, 180,
    )


# ── SVG diagrams: retrieve writes them, update publishes edits ──────────


def _svg(label: str, width: int = 360, height: int = 140) -> bytes:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">\n'
        '  <rect x="20" y="40" width="140" height="60" fill="#e8f0fe" stroke="#1a73e8"/>\n'
        f'  <text x="90" y="76" text-anchor="middle" font-family="sans-serif">{label}</text>\n'
        '  <text x="260" y="76" font-family="sans-serif">閘道 Gateway</text>\n'
        "</svg>\n"
    ).encode()


def _download(client: Any, page_id: str, title: str) -> tuple[bytes, dict[str, Any]]:
    """The latest bytes of attachment `title` and its v1 object."""
    (att,) = [a for a in _attachments(client, page_id) if a["title"] == title]
    return client.download_attachment(page_id, att["id"]), att


def _version_of(client: Any, page_id: str, title: str) -> int:
    (att,) = client._request(
        "GET", f"https://{DOMAIN}/wiki/rest/api/content/{page_id}/child/attachment",
        params={"filename": title, "expand": "version"},
    )["results"]
    return att["version"]["number"]


def _page_with_svg(client: Any, sandbox: Sandbox, tmp_path: Path, extra: str = "") -> str:
    """SKILL.md: a new diagram is a new image, `![alt](./flow.svg)`."""
    (tmp_path / "flow.svg").write_bytes(_svg("Billing"))
    draft = tmp_path / "draft.md"
    draft.write_text(
        "Intro.\n\nScope.\n\nGoals.\n\nRisks.\n\nNotes.\n\n"
        f"![Flow](./flow.svg)\n\nOwner: Alice\n{extra}", encoding="utf-8",
    )
    res = run_cli(tmp_path, "create", str(draft), "-t", unique_title("svg"), "-p", sandbox.parent, "--json")
    page = _envelope(res)["data"]["page_id"]
    sandbox.adopt(page)
    return page


def _retrieve_svg(storage: Path, page_id: str) -> tuple[Path, Path]:
    env = _envelope(run_cli(storage, "retrieve", page_id, "--json"))
    md = Path(env["data"]["markdown_file"])
    (svg,) = [Path(p) for p in env["data"]["svg_files"] if p.endswith("flow.svg")]
    return md, svg


def test_retrieve_saves_each_svg_next_to_the_markdown(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    (tmp_path / "chart.png").write_bytes(_png(200, 100))
    page = _page_with_svg(client, sandbox, tmp_path, extra="\n![Chart](./chart.png)\n")
    md, svg = _retrieve_svg(tmp_path / "cache", page)
    assert svg == md.parent / "attachments" / "flow.svg"
    assert svg.read_bytes() == _svg("Billing")
    text = md.read_text(encoding="utf-8")
    assert "![Flow](attachments/flow.svg)<!-- adf-media:" in text
    # Raster images stay attachments only: nothing to edit locally.
    assert "![Chart](attachment)<!-- adf-media:" in text
    assert sorted(p.name for p in svg.parent.iterdir()) == ["flow.svg"]


def test_svg_round_trip(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    """Edit the local SVG, update, and the page shows exactly those bytes;
    retrieve again and the local file is the published one."""
    page = _page_with_svg(client, sandbox, tmp_path)
    storage = tmp_path / "cache"
    md, svg = _retrieve_svg(storage, page)
    page_version = get_version(client, page)
    edited = svg.read_bytes().replace(b"Billing", b"Payments")
    svg.write_bytes(edited)

    env = _envelope(run_cli(storage, "update", page, "--file", str(md), "--json"))

    # Changes shows the diagram edit and nothing else.
    assert env["data"]["changes"].splitlines() == [
        "",
        "attachments/flow.svg:",
        '-  <text x="90" y="76" text-anchor="middle" font-family="sans-serif">Billing</text>',
        '+  <text x="90" y="76" text-anchor="middle" font-family="sans-serif">Payments</text>',
    ]
    # Published: a new version of the same attachment, byte for byte.
    data, att = _download(client, page, "flow.svg")
    assert data == edited
    assert _version_of(client, page, "flow.svg") == 2
    assert len(_attachments(client, page)) == 1
    # Shown: the page's image is that version.
    file_id = att["extensions"]["fileId"]
    (block,) = nodes_of(get_adf(client, page), "mediaSingle")
    assert block["content"][0]["attrs"]["id"] == file_id
    view = client._request(
        "GET", f"https://{DOMAIN}/wiki/rest/api/content/{page}", params={"expand": "body.view"},
    )["body"]["view"]["value"]
    (img,) = re.findall(r"<img\b[^>]*>", view)
    assert f'data-media-id="{file_id}"' in img and "flow.svg?version=2" in img
    assert get_version(client, page) == page_version + 1

    # Back: a fresh retrieve writes the published bytes; a no-op update
    # uploads nothing and changes nothing.
    md, svg = _retrieve_svg(tmp_path / "fresh", page)
    assert svg.read_bytes() == edited
    env = _envelope(run_cli(tmp_path / "fresh", "update", page, "--file", str(md), "--json"))
    assert env["data"]["changes"] == "none"
    assert _version_of(client, page, "flow.svg") == 2


def test_resized_svg_is_shown_at_its_new_size(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    page = _page_with_svg(client, sandbox, tmp_path)
    md, svg = _retrieve_svg(tmp_path / "cache", page)
    svg.write_bytes(_svg("Billing", 400, 400))
    _ok(run_cli(tmp_path / "cache", "update", page, "--file", str(md)))
    (block,) = nodes_of(get_adf(client, page), "mediaSingle")
    media = block["content"][0]["attrs"]
    assert (media["width"], media["height"]) == (400, 400)


def test_text_edit_leaves_svg_alone(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    page = _page_with_svg(client, sandbox, tmp_path)
    before = normalize_adf(get_adf(client, page))
    md, _ = _retrieve_svg(tmp_path / "cache", page)
    md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")
    env = _envelope(run_cli(tmp_path / "cache", "update", page, "--file", str(md), "--json"))
    assert "attachments/" not in env["data"]["changes"]
    assert _version_of(client, page, "flow.svg") == 1
    expected = json.loads(json.dumps(before).replace("Owner: Alice", "Owner: Bob"))
    assert normalize_adf(get_adf(client, page)) == expected


def test_svg_replaced_elsewhere_stops_update(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    """Someone uploads a new version of the diagram after our retrieve: our
    edit must not overwrite theirs, and nothing may be saved."""
    page = _page_with_svg(client, sandbox, tmp_path)
    md, svg = _retrieve_svg(tmp_path / "cache", page)
    theirs = tmp_path / "theirs.svg"
    theirs.write_bytes(_svg("Ledger"))
    client.upload_attachment(page, str(theirs), filename="flow.svg")
    page_version = get_version(client, page)
    svg.write_bytes(_svg("Payments"))
    md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")

    res = run_cli(tmp_path / "cache", "update", page, "--file", str(md), timeout=60)

    assert res.returncode == 1, res.stdout
    assert "attachments/flow.svg" in res.stdout
    assert _download(client, page, "flow.svg")[0] == _svg("Ledger")
    assert get_version(client, page) == page_version
    assert "Owner: Alice" in text_of(get_adf(client, page))


def test_svg_edit_merges_with_someone_elses_text_edit(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    """Our diagram and a line next to it change; someone else edits another
    line meanwhile. All three edits land."""
    page = _page_with_svg(client, sandbox, tmp_path)
    md, svg = _retrieve_svg(tmp_path / "cache", page)
    _edit_elsewhere(client, page, "Intro.", "Intro, edited elsewhere.")
    svg.write_bytes(_svg("Payments"))
    md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")

    _ok(run_cli(tmp_path / "cache", "update", page, "--file", str(md)))

    text = text_of(get_adf(client, page))
    assert "Intro, edited elsewhere." in text and "Owner: Bob" in text
    assert _download(client, page, "flow.svg")[0] == _svg("Payments")


def test_empty_heading_round_trips(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    """An empty heading retrieves as a bare `##`, which used to hang update."""
    adf = {"type": "doc", "version": 1, "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": "Body."}]},
        {"type": "heading", "attrs": {"level": 2}},
    ]}
    page = sandbox.create_adf(adf, unique_title("empty heading"))
    before = normalize_adf(get_adf(client, page))
    md = _retrieve_md(tmp_path, page)
    _ok(run_cli(
        tmp_path, "update", page, "--file", str(md), "--width", "default", timeout=60,
    ))
    assert normalize_adf(get_adf(client, page)) == before


# ── inline comments, concurrent edits, history ──────────────────────────


def _add_inline_comment(client: Any, page_id: str, text: str) -> str:
    """Comment on `text` (once on the page) as a reviewer would; returns the
    anchor id the page body now carries."""
    res = client._request(
        "POST", f"https://{DOMAIN}/wiki/api/v2/inline-comments",
        json={
            "pageId": page_id,
            "body": {"representation": "storage", "value": "<p>Confirm?</p>"},
            "inlineCommentProperties": {
                "textSelection": text,
                "textSelectionMatchCount": 1,
                "textSelectionMatchIndex": 0,
            },
        },
    )
    return res["properties"]["inlineMarkerRef"]


def _edit_elsewhere(client: Any, page_id: str, old: str, new: str) -> None:
    """Someone else saves the page after our retrieve."""
    page = client.get_page(page_id, body_format="atlas_doc_format")
    adf = page["body"]["atlas_doc_format"]["value"]
    assert old in adf
    client.update_page(
        page_id, page["title"], adf.replace(old, new), page["version"]["number"],
        body_representation="atlas_doc_format",
    )


def test_inline_comment_anchor_survives_update_and_replace_section(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    """SKILL.md promises comment anchors are kept. A lost anchor leaves the
    reviewer's comment pointing at nothing, with no error."""
    marker = _add_inline_comment(client, rich_page, "Alice")
    before = split_sections(normalize_adf(get_adf(client, rich_page)))[""]
    assert marker in json.dumps(before)
    md = _retrieve_md(tmp_path, rich_page)
    md.write_text(md.read_text().replace("for context.", "for background."), encoding="utf-8")
    _ok(run_cli(tmp_path, "update", rich_page, "--file", str(md)))
    _ok(run_cli(
        tmp_path, "replace-section", rich_page,
        "--heading", "Rollout Plan", "--content", "Phase 1 and phase 2.",
    ))
    after = split_sections(normalize_adf(get_adf(client, rich_page)))
    assert after[""] == before
    assert "for background." in text_of(after["Links"])
    assert "Phase 1 and phase 2." in text_of(after["Rollout Plan"])


def test_conflict_merges_edits_to_different_lines(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    md = _retrieve_md(tmp_path, rich_page)
    _edit_elsewhere(client, rich_page, "Phase 1 only.", "Phase 1 and 2.")
    md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")
    _ok(run_cli(tmp_path, "update", rich_page, "--file", str(md)))
    text = text_of(get_adf(client, rich_page))
    assert "Owner: Bob" in text
    assert "Phase 1 and 2." in text


def test_conflict_on_same_line_stops_without_overwriting(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    """With no terminal the CLI cannot ask, so it must stop, keep the other
    person's edit, and say so through the exit code."""
    md = _retrieve_md(tmp_path, rich_page)
    _edit_elsewhere(client, rich_page, "Owner: Alice", "Owner: Carol")
    version = get_version(client, rich_page)
    md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")
    res = run_cli(tmp_path, "update", rich_page, "--file", str(md), timeout=60)
    assert res.returncode != 0, res.stdout
    assert get_version(client, rich_page) == version
    assert "Owner: Carol" in text_of(get_adf(client, rich_page))


def test_get_version_markdown_rolls_page_back(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    """The rollback commands/references teaches: get-version, then update
    the page with that version's markdown."""
    original = normalize_adf(get_adf(client, rich_page))
    old_version = get_version(client, rich_page)
    md = _retrieve_md(tmp_path, rich_page)
    md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")
    _ok(run_cli(tmp_path, "update", rich_page, "--file", str(md), "-m", "Hand over to Bob"))
    assert "Hand over to Bob" in _ok(run_cli(tmp_path, "versions", rich_page))

    out = _ok(run_cli(tmp_path, "get-version", rich_page, "--version", str(old_version)))
    saved = next(line for line in out.splitlines() if "Saved to:" in line)
    (old_md,) = Path(saved.split("Saved to:", 1)[1].strip()).glob("*.md")
    _ok(run_cli(tmp_path, "update", rich_page, "--file", str(old_md)))
    assert normalize_adf(get_adf(client, rich_page)) == original


def test_missing_image_stops_update_before_saving(
    client: Any, tmp_path: Path, sandbox: Sandbox
) -> None:
    """A path that doesn't resolve (relative to the Markdown file) would publish
    a broken image; the CLI must stop instead."""
    page = sandbox.create("Intro.\n", unique_title("missing image"))
    version = get_version(client, page)
    md = tmp_path / "page.md"
    md.write_text("Intro.\n\n![Gone](./nowhere.png)\n", encoding="utf-8")
    res = run_cli(tmp_path, "update", page, "--file", str(md))
    assert res.returncode != 0
    assert "nowhere.png" in res.stdout + res.stderr
    assert get_version(client, page) == version


def test_create_uploads_local_image(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    (tmp_path / "logo.png").write_bytes(_png(200, 100))
    draft = tmp_path / "draft.md"
    draft.write_text("Intro.\n\n![Logo](./logo.png)\n", encoding="utf-8")
    title = unique_title("create image")
    res = run_cli(tmp_path, "create", str(draft), "-t", title, "-p", sandbox.parent, "--json")
    page = json.loads(_ok(res).strip().splitlines()[-1])["data"]["page_id"]
    sandbox.adopt(page)
    (att,) = _attachments(client, page)
    (block,) = nodes_of(get_adf(client, page), "mediaSingle")
    media = block["content"][0]["attrs"]
    assert (media["type"], media["id"], media["width"], media["height"]) == (
        "file", att["extensions"]["fileId"], 200, 100,
    )


def test_content_reduction_guard_blocks_destructive_update(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    version = get_version(client, rich_page)
    tiny = tmp_path / "tiny.md"
    tiny.write_text("x\n", encoding="utf-8")
    res = run_cli(tmp_path, "update", rich_page, "--file", str(tiny))
    assert res.returncode != 0
    assert "reduced by" in res.stdout + res.stderr
    assert get_version(client, rich_page) == version


# ── structural ops, labels, comments, tree ──────────────────────────────


def test_structural_ops_documented_in_skill(client: Any, tmp_path: Path, rich_page: str) -> None:
    rows = len(nodes_of(get_adf(client, rich_page), "tableRow"))
    _ok(run_cli(tmp_path, "add-table-row", rich_page, "three-phase,rollout"))
    _ok(run_cli(tmp_path, "add-panel", rich_page, "warning", "Freeze starts Friday"))
    adf = get_adf(client, rich_page)
    assert len(nodes_of(adf, "tableRow")) == rows + 1
    assert any("Freeze starts Friday" in text_of(p) for p in nodes_of(adf, "panel"))


def test_labels_and_footer_comments(tmp_path: Path, rich_page: str) -> None:
    _ok(run_cli(tmp_path, "add-label", rich_page, "e2e-label"))
    assert "e2e-label" in _ok(run_cli(tmp_path, "labels", rich_page))
    _ok(run_cli(tmp_path, "remove-label", rich_page, "e2e-label"))
    assert "e2e-label" not in _ok(run_cli(tmp_path, "labels", rich_page))
    _ok(run_cli(tmp_path, "add-comment", rich_page, "looks **good**"))
    assert "looks" in _ok(run_cli(tmp_path, "comments", rich_page))


def test_rename_and_move(client: Any, tmp_path: Path, sandbox: Sandbox, rich_page: str) -> None:
    child = sandbox.create("child body\n", unique_title("child"))
    new_title = unique_title("renamed")
    _ok(run_cli(tmp_path, "rename", child, "--title", new_title))
    _ok(run_cli(tmp_path, "move", child, "--parent", rich_page))
    page = client.get_page(child, include_body=False)
    assert page["title"] == new_title
    assert str(page["parentId"]) == rich_page


# ── delete safety ───────────────────────────────────────────────────────


def test_delete_without_yes_never_blocks_or_deletes(
    client: Any, tmp_path: Path, rich_page: str
) -> None:
    """Agents run without a TTY: the prompt must fail fast, not hang."""
    run_cli(tmp_path, "delete-from-confluence", rich_page, timeout=60)
    assert get_version(client, rich_page) >= 1


def test_delete_with_yes(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    page = sandbox.create("to be deleted\n", unique_title("delete"))
    _ok(run_cli(tmp_path, "delete-from-confluence", page, "--yes"))
    assert client.get_page(page, include_body=False)["status"] == "trashed"
    env = _envelope(run_cli(tmp_path, "retrieve", page, "--json"))
    assert env["data"]["status"] == "trashed"


def test_delete_non_page_content(client: Any, tmp_path: Path, sandbox: Sandbox) -> None:
    out = _ok(run_cli(tmp_path, "create-folder", unique_title("folder"), "-p", sandbox.parent))
    folder = re.search(r"id=(\d+)", out).group(1)
    _ok(run_cli(tmp_path, "delete-from-confluence", folder, "--yes"))
    assert client.find_content(folder) is None or client._request(
        "GET", f"{client.base_url}/folders/{folder}"
    ).get("status") == "trashed"


def test_find_user_returns_account_ids(client: Any, tmp_path: Path) -> None:
    me = client._request("GET", f"https://{DOMAIN}/wiki/rest/api/user/current")
    env = _envelope(run_cli(tmp_path, "find-user", me["displayName"], "--json"))
    assert me["accountId"] in {u["account_id"] for u in env["data"]["users"]}


# ── search (the documented way to find a page by title) ─────────────────


def test_search_finds_page_by_exact_title(tmp_path: Path) -> None:
    page_id, title = LONG_LIVED_PAGE
    if not page_id or not title:
        pytest.skip("set CONFLUENCE_REFERENCE_PAGE_ID and CONFLUENCE_REFERENCE_PAGE_TITLE")
    res = _ok(run_cli(tmp_path, "search", title, "--limit", "10", "--json"))
    results = json.loads(res)["results"]
    assert results[0]["id"] == page_id


def test_search_accepts_documented_space_key(tmp_path: Path) -> None:
    _ok(run_cli(tmp_path, "search", "sandbox", "--space", SANDBOX_SPACE, "--json"))


def test_create_with_parent(client: Any, sandbox: Sandbox) -> None:
    page = sandbox.create("hello\n", unique_title("parent"))
    assert str(client.get_page(page, include_body=False)["parentId"]) == sandbox.parent
