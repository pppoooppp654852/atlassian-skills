"""Regression tests for the Confluence authoring optimizations (v2.2.0).

Covers the five gaps that used to force agents to write ad-hoc Python scripts:

1. Inline ``mention`` / ``status`` / ``date`` nodes survive the
   ADF -> Markdown -> ADF roundtrip (paragraphs *and* table cells).
2. Table cell background colors and multi-block cells (list + fenced code)
   survive the same roundtrip.
3. ``mediaSingle`` images keep ``layout`` / ``width`` / ``widthType`` and the
   media UUID + collection.
4. ``structural_ops.replace_section`` rewrites one section only, keeping the
   heading's ``localId``, neighbouring nodes, and the section divider.
5. ``ConfluenceClient.upload_attachment`` exposes the Media ``fileId`` (with a
   v2 / duplicate-name fallback) and ``upload_images_and_rewrite`` writes it
   into the ``adf-media-meta`` comment.
6. ``ConfluenceClient.update_page`` backfills ``body[repr]["value"]`` so the
   local cache (``.adf.json`` + ``.md``) is written after an update.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Allow running this module directly (pytest scripts/tests/...) without the
# repo-root conftest, which normally puts scripts/src on sys.path.
_SRC = Path(__file__).resolve().parents[1] / "src"
if (_SRC / "atlassian_tools").is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from atlassian_tools.confluence_client.client import ConfluenceClient
from atlassian_tools.confluence_client.converter_adf import (
    adf_to_markdown,
    canonical,
    markdown_to_adf,
)
from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError
from atlassian_tools.confluence_client.image_upload import upload_images_and_rewrite
from atlassian_tools.confluence_client.storage import PageStorage
from atlassian_tools.confluence_client.structural_ops import replace_section
from atlassian_tools.shared.adf_base import create_doc
from atlassian_tools.shared.adf_markdown_base import parse_inline

ACCOUNT_ID = "712020:3f9a1c4e-1111-2222-3333-444455556666"
MEDIA_UUID = "b7f1c0de-0000-4000-8000-00000000abcd"
PAGE_ID = "1234567890"
DOMAIN = "example.atlassian.net"


def _text(value: str, marks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "text", "text": value}
    if marks:
        node["marks"] = marks
    return node


def _paragraph(*inline: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "content": list(inline)}


def _cell(cell_type: str, bg: str = "", *blocks: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": cell_type,
        "attrs": {"background": bg} if bg else {},
        "content": list(blocks),
    }


def _find_nodes(node: dict[str, Any], node_type: str) -> list[dict[str, Any]]:
    """Collect every node of *node_type* in the tree (depth-first)."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if node.get("type") == node_type:
            found.append(node)
        for child in node.get("content", []) or []:
            found.extend(_find_nodes(child, node_type))
    return found


def _table_cell_texts(cell: dict[str, Any]) -> str:
    """Concatenate the plain text of a table cell, including nested blocks."""
    texts: list[str] = []
    for node in _find_nodes(cell, "text"):
        texts.append(node.get("text", ""))
    return "".join(texts)


def _new_client() -> ConfluenceClient:
    """Offline client -- every request method is patched per test."""
    return ConfluenceClient(DOMAIN, "test@example.com", "token")


# =============================================================================
# 1. Inline mention / status / date roundtrip
# =============================================================================


def test_mention_status_date_inline_roundtrip() -> None:
    doc = create_doc(
        [
            _paragraph(
                _text("Owner: "),
                {
                    "type": "mention",
                    "attrs": {"id": ACCOUNT_ID, "text": "@Ada Lovelace", "localId": "m-1"},
                },
                _text(" status "),
                {
                    "type": "status",
                    "attrs": {"text": "In Progress", "color": "blue", "style": "bold"},
                },
                _text(" due "),
                {"type": "date", "attrs": {"timestamp": "1711900000000"}},
            ),
            {
                "type": "table",
                "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
                "content": [
                    {
                        "type": "tableRow",
                        "content": [
                            _cell("tableHeader", "", _paragraph(_text("Owner"))),
                            _cell("tableHeader", "", _paragraph(_text("State"))),
                        ],
                    },
                    {
                        "type": "tableRow",
                        "content": [
                            _cell(
                                "tableCell",
                                "",
                                _paragraph(
                                    {
                                        "type": "mention",
                                        "attrs": {"id": ACCOUNT_ID, "text": "@Grace Hopper"},
                                    }
                                ),
                            ),
                            _cell(
                                "tableCell",
                                "",
                                _paragraph(
                                    {
                                        "type": "status",
                                        "attrs": {
                                            "text": "Blocked",
                                            "color": "red",
                                            "style": "bold",
                                        },
                                    },
                                    _text(" extracted on "),
                                    {
                                        "type": "date",
                                        "attrs": {"timestamp": "1711900000001"},
                                    },
                                ),
                            ),
                        ],
                    },
                ],
            },
        ]
    )

    markdown = adf_to_markdown(doc)

    # Lossless: the page comes back as it was (format pinned in test_converter_adf.py).
    assert markdown_to_adf(markdown) == canonical(doc)

# =============================================================================
# 2. Table cell background + multi-block cells
# =============================================================================


def test_table_cell_background_and_multiblock_roundtrip() -> None:
    bullet_list = {
        "type": "bulletList",
        "content": [
            {
                "type": "listItem",
                "content": [
                    _paragraph(
                        _text("Point 1", [{"type": "strong"}]),
                        _text(": detail"),
                    )
                ],
            },
            {
                "type": "listItem",
                "content": [
                    _paragraph(
                        _text("Point 2", [{"type": "strong"}]),
                        _text(": detail"),
                    )
                ],
            },
        ],
    }
    code_block = {
        "type": "codeBlock",
        "attrs": {"language": "json"},
        "content": [_text('{"key": "value"}')],
    }

    doc = create_doc(
        [
            {
                "type": "table",
                "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
                "content": [
                    {
                        "type": "tableRow",
                        "content": [
                            _cell(
                                "tableHeader",
                                "#FFECEB",
                                _paragraph(_text("Current v1 (Before)", [{"type": "strong"}])),
                            ),
                            _cell(
                                "tableHeader",
                                "#DCFFF1",
                                _paragraph(_text("Proposed v2 (After)", [{"type": "strong"}])),
                            ),
                        ],
                    },
                    {
                        "type": "tableRow",
                        "content": [
                            _cell("tableCell", "", bullet_list, code_block),
                            _cell("tableCell", "", _paragraph(_text("unchanged"))),
                        ],
                    },
                ],
            }
        ]
    )

    markdown = adf_to_markdown(doc)

    # Lossless: the page comes back as it was (format pinned in test_converter_adf.py).
    assert markdown_to_adf(markdown) == canonical(doc)

# =============================================================================
# 3. Image layout / media identity
# =============================================================================


def test_media_single_full_width_roundtrip() -> None:
    doc = create_doc(
        [
            {
                "type": "mediaSingle",
                "attrs": {"layout": "full-width", "width": 1800, "widthType": "pixel"},
                "content": [
                    {
                        "type": "media",
                        "attrs": {
                            "type": "file",
                            "id": MEDIA_UUID,
                            "collection": f"contentId-{PAGE_ID}",
                        },
                    }
                ],
            }
        ]
    )

    markdown = adf_to_markdown(doc)

    # Lossless: the page comes back as it was (format pinned in test_converter_adf.py).
    assert markdown_to_adf(markdown) == canonical(doc)


def test_media_extra_attrs_roundtrip() -> None:
    """``localId`` / ``__fileSize`` / ``__fileMimeType`` survive the roundtrip.

    Confluence reports these on every uploaded attachment; dropping them on
    ``retrieve`` -> ``update`` used to re-serialize the media node with less
    information than the server sent.
    """
    doc = create_doc(
        [
            {
                "type": "mediaSingle",
                "attrs": {"layout": "full-width", "width": 1800, "widthType": "pixel"},
                "content": [
                    {
                        "type": "media",
                        "attrs": {
                            "type": "file",
                            "id": MEDIA_UUID,
                            "collection": f"contentId-{PAGE_ID}",
                            "__fileName": "insight triage v2.jpeg",
                            "__fileSize": 989792,
                            "__fileMimeType": "image/jpeg",
                            "localId": "4cbdfc9863b8",
                            "alt": "insight triage v2.jpeg",
                            "width": 2660,
                            "height": 3225,
                        },
                    }
                ],
            }
        ]
    )

    markdown = adf_to_markdown(doc)

    # Lossless: the page comes back as it was (format pinned in test_converter_adf.py).
    assert markdown_to_adf(markdown) == canonical(doc)


def test_empty_paragraph_roundtrip() -> None:
    """A content-less paragraph is spacing on Confluence, not nothing."""
    doc = create_doc(
        [
            _paragraph(_text("before")),
            {"type": "paragraph", "attrs": {"localId": "984fc497437c"}},
            _paragraph(_text("after")),
        ]
    )

    markdown = adf_to_markdown(doc)
    assert "<!-- adf-empty-para -->" in markdown

    content = markdown_to_adf(markdown)["content"]
    assert [n["type"] for n in content] == ["paragraph", "paragraph", "paragraph"]
    assert "content" not in content[1]
    assert content[0]["content"][0]["text"] == "before"
    assert content[2]["content"][0]["text"] == "after"


# =============================================================================
# 3b. Smart-link (inlineCard) roundtrip
# =============================================================================


def test_inline_card_roundtrip() -> None:
    """``inlineCard`` stays a smart link instead of degrading to a link mark."""
    card_url = f"https://{DOMAIN}/wiki/spaces/DEV/pages/987654321"
    card = {
        "type": "inlineCard",
        "attrs": {
            "url": card_url,
            "__confluenceMetadata": {
                "isRenamedTitle": True,
                "linkType": "page",
                "contentTitle": "Golden Dataset & Fixtures",
                "versionAtSave": "2",
            },
        },
    }
    doc = create_doc(
        [
            _paragraph(_text("See "), card, _text(" for details")),
            {
                "type": "bulletList",
                "content": [
                    {"type": "listItem", "content": [_paragraph(card)]},
                ],
            },
        ]
    )

    markdown = adf_to_markdown(doc)

    # Lossless: the page comes back as it was (format pinned in test_converter_adf.py).
    assert markdown_to_adf(markdown) == canonical(doc)


def test_inline_card_in_table_cell_roundtrip() -> None:
    card_url = f"https://{DOMAIN}/browse/PROJ-123"
    doc = create_doc(
        [
            {
                "type": "table",
                "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
                "content": [
                    {
                        "type": "tableRow",
                        "content": [
                            _cell("tableHeader", "", _paragraph(_text("Ticket"))),
                        ],
                    },
                    {
                        "type": "tableRow",
                        "content": [
                            _cell(
                                "tableCell",
                                "#FFECEB",
                                _paragraph(
                                    {
                                        "type": "inlineCard",
                                        "attrs": {"url": card_url},
                                    }
                                ),
                            ),
                        ],
                    },
                ],
            }
        ]
    )

    back = markdown_to_adf(adf_to_markdown(doc))
    cell = back["content"][0]["content"][1]["content"][0]
    assert cell["attrs"]["background"] == "#FFECEB"
    assert cell["content"][0]["content"] == [
        {"type": "inlineCard", "attrs": {"url": card_url}}
    ]


# =============================================================================
# 3c. Marks with no markdown syntax (inline comments, colors)
# =============================================================================

ANNOTATION_ID = "22f47536-d48d-437d-95d0-567d1518a0b6"


def test_inline_comment_annotation_mark_roundtrip() -> None:
    """``annotation`` marks anchor inline comments -- they must not be dropped."""
    doc = create_doc(
        [
            _paragraph(
                _text("Labeled by "),
                _text(
                    "194 production ",
                    [
                        {
                            "type": "annotation",
                            "attrs": {
                                "annotationType": "inlineComment",
                                "id": ANNOTATION_ID,
                            },
                        }
                    ],
                ),
                _text("experts."),
            )
        ]
    )

    markdown = adf_to_markdown(doc)
    assert "<!-- adf-mark: " in markdown
    assert "<!-- /adf-mark -->" in markdown

    inline = markdown_to_adf(markdown)["content"][0]["content"]
    # Text keeps its own node (no merging) and the mark attrs survive verbatim.
    assert [n.get("text") for n in inline] == [
        "Labeled by ",
        "194 production ",
        "experts.",
    ]
    assert inline[1]["marks"] == [
        {
            "type": "annotation",
            "attrs": {
                "annotationType": "inlineComment",
                "id": ANNOTATION_ID,
            },
        }
    ]


def test_text_color_mark_roundtrip() -> None:
    doc = create_doc(
        [
            _paragraph(
                _text("red", [{"type": "textColor", "attrs": {"color": "#ff0000"}}])
            )
        ]
    )

    back = markdown_to_adf(adf_to_markdown(doc))
    assert back["content"][0]["content"][0]["marks"] == [
        {"type": "textColor", "attrs": {"color": "#ff0000"}}
    ]


# =============================================================================
# 4. Section-level replacement
# =============================================================================


def _sectioned_doc() -> dict[str, Any]:
    return create_doc(
        [
            {
                "type": "mediaSingle",
                "attrs": {"layout": "full-width", "width": 1800, "widthType": "pixel"},
                "content": [
                    {
                        "type": "media",
                        "attrs": {
                            "type": "file",
                            "id": MEDIA_UUID,
                            "collection": f"contentId-{PAGE_ID}",
                        },
                    }
                ],
            },
            {
                "type": "table",
                "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
                "content": [
                    {
                        "type": "tableRow",
                        "content": [
                            _cell("tableHeader", "", _paragraph(_text("Owner"))),
                            _cell("tableHeader", "", _paragraph(_text("Status"))),
                        ],
                    },
                    {
                        "type": "tableRow",
                        "content": [
                            _cell("tableCell", "", _paragraph(_text("Ada"))),
                            _cell(
                                "tableCell",
                                "#DCFFF1",
                                _paragraph(
                                    {
                                        "type": "status",
                                        "attrs": {
                                            "text": "Approved",
                                            "color": "green",
                                            "style": "bold",
                                        },
                                    }
                                ),
                            ),
                        ],
                    },
                ],
            },
            {
                "type": "heading",
                "attrs": {"level": 2, "localId": "heading-local-1"},
                "content": [_text("2.1 Architecture")],
            },
            _paragraph(_text("Old body that will be replaced")),
            {"type": "rule"},
            {
                "type": "heading",
                "attrs": {"level": 2},
                "content": [_text("2.2 Implementation")],
            },
            _paragraph(_text("Keep me intact")),
        ]
    )


def test_replace_section_preserves_other_nodes_and_heading_local_id() -> None:
    doc = _sectioned_doc()
    original_media = json.loads(json.dumps(doc["content"][0]))
    original_meta_table = json.loads(json.dumps(doc["content"][1]))
    original_heading = json.loads(json.dumps(doc["content"][2]))

    result = replace_section(
        doc,
        "2.1 Architecture",
        "Fresh body text.\n\n| A | B |\n| --- | --- |\n| 1 | 2 |",
    )

    content = result["content"]
    assert len(content) == 8

    # Untouched neighbours keep their anchors and payload.
    assert content[0] == original_media
    assert content[1] == original_meta_table
    assert content[1]["attrs"]["layout"] == "default"
    assert content[1]["content"][1]["content"][1]["attrs"]["background"] == "#DCFFF1"

    # Heading survives with its inline-comment anchor.
    assert content[2]["type"] == "heading"
    assert content[2]["content"] == original_heading["content"]
    assert content[2]["attrs"]["localId"] == "heading-local-1"

    # New body replaced only the old paragraph, and its table is full-width.
    assert _table_cell_texts(content[3]) == "Fresh body text."
    assert content[4]["type"] == "table"
    assert content[4]["attrs"]["layout"] == "full-width"

    # Section divider and the following section are preserved.
    assert content[5] == {"type": "rule"}
    assert content[6]["content"][0]["text"] == "2.2 Implementation"
    assert _table_cell_texts(content[7]) == "Keep me intact"

    # Case-insensitive substring match finds the same section.
    assert (
        replace_section(
            _sectioned_doc(), "architecture", "Second pass body."
        )["content"][3]["content"][0]["text"]
        == "Second pass body."
    )

    # Replacing the heading itself hands the localId to the new heading node.
    replaced = replace_section(
        _sectioned_doc(),
        "2.1 Architecture",
        "## 2.1 Architecture\n\nRewritten section.",
        keep_heading=False,
    )["content"]
    assert replaced[2]["type"] == "heading"
    assert replaced[2]["attrs"]["localId"] == "heading-local-1"
    assert _table_cell_texts(replaced[3]) == "Rewritten section."
    assert replaced[4] == {"type": "rule"}
    assert replaced[5]["content"][0]["text"] == "2.2 Implementation"

    # Unknown heading is an error, not a silent no-op.
    try:
        replace_section(_sectioned_doc(), "9.9 Missing", "ignored")
    except ValueError:
        pass
    else:  # pragma: no cover - only reached on regression
        raise AssertionError("replace_section must raise for an unknown heading")


# =============================================================================
# 5. Attachment Media fileId
# =============================================================================


class _FakeResponse:
    """Minimal stand-in for ``requests.Response``."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


def _upload_payload(
    att_id: str,
    file_name: str = "diagram.png",
    file_id: str | None = MEDIA_UUID,
) -> dict[str, Any]:
    att: dict[str, Any] = {
        "id": att_id,
        "title": file_name,
        "extensions": {"mediaType": "image/png"},
        "_links": {"download": f"/download/attachments/{PAGE_ID}/{file_name}"},
    }
    if file_id is not None:
        att["extensions"]["fileId"] = file_id
    return {"results": [att]}


def test_upload_attachment_returns_file_id_and_collection_and_falls_back_on_duplicate(
    tmp_path: Path,
) -> None:
    image = tmp_path / "diagram.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    v1_base = f"https://{DOMAIN}/wiki/rest/api/content/{PAGE_ID}/child/attachment"

    # --- happy path: v1 response already carries extensions.fileId ---------
    client = _new_client()
    seen: list[tuple[str, str, dict[str, Any]]] = []

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        seen.append((method, url, kwargs.get("params") or {}))
        return {"results": []}  # no attachment with this name yet

    def fake_multipart(
        method: str,
        url: str,
        *,
        files: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
    ) -> _FakeResponse:
        seen.append((method, url, {}))
        return _FakeResponse(_upload_payload("att-1"))

    client._request = fake_request
    client._request_multipart = fake_multipart

    result = client.upload_attachment(PAGE_ID, str(image))

    assert result["id"] == "att-1"
    assert result["fileId"] == MEDIA_UUID
    assert result["collection"] == f"contentId-{PAGE_ID}"
    assert result["title"] == "diagram.png"
    assert result["filename"] == "diagram.png"
    assert result["mediaType"] == "image/png"
    assert result["size"] == image.stat().st_size
    assert result["download_url"] == (
        f"https://{DOMAIN}/wiki/download/attachments/{PAGE_ID}/diagram.png"
    )
    # v1 gave us the UUID -> no extra v2 lookup.
    assert not any(url.endswith("/attachments/att-1") for _, url, _ in seen)

    # The uploader must write that UUID (not the v1 id) into the meta comment.
    rewritten, uploads = upload_images_and_rewrite(
        client, PAGE_ID, "![diagram](./diagram.png)", base_dir=tmp_path
    )
    assert uploads[0]["status"] == "uploaded"
    assert uploads[0]["file_id"] == MEDIA_UUID
    assert "![diagram](diagram.png)" in rewritten
    assert f'"id": "{MEDIA_UUID}"' in rewritten
    assert f'"collection": "contentId-{PAGE_ID}"' in rewritten

    # --- v1 response without fileId: fall back to the v2 attachment API ----
    client = _new_client()

    def fake_request_v2(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        if method == "GET" and url.endswith("/attachments/att-2"):
            return {"fileId": "v2-media-uuid"}
        return {"results": []}

    client._request = fake_request_v2
    client._request_multipart = lambda *a, **kw: _FakeResponse(  # type: ignore[assignment]
        _upload_payload("att-2", file_id=None)
    )

    fallback = client.upload_attachment(PAGE_ID, str(image))
    assert fallback["id"] == "att-2"
    assert fallback["fileId"] == "v2-media-uuid"
    assert fallback["collection"] == f"contentId-{PAGE_ID}"

    # --- duplicate filename: retry against the existing attachment --------
    client = _new_client()
    post_urls: list[str] = []
    state = {"first": True}

    def fake_request_dupe(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        params = kwargs.get("params") or {}
        if method == "GET" and params.get("limit") == 200:
            return {"results": [{"id": "att-existing", "title": "diagram.png"}]}
        return {"results": []}

    def fake_multipart_dupe(
        method: str,
        url: str,
        *,
        files: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
    ) -> _FakeResponse:
        post_urls.append(url)
        if state["first"]:
            state["first"] = False
            raise ConfluenceAPIError("400 Client Error: attachment already exists")
        return _FakeResponse(
            _upload_payload("att-existing", file_id="dup-media-uuid")
        )

    client._request = fake_request_dupe
    client._request_multipart = fake_multipart_dupe

    dupe = client.upload_attachment(PAGE_ID, str(image))
    assert post_urls == [v1_base, f"{v1_base}/att-existing/data"]
    assert dupe["id"] == "att-existing"
    assert dupe["fileId"] == "dup-media-uuid"


# =============================================================================
# 6. Local cache stays in sync after an update
# =============================================================================


def test_update_page_populates_body_for_local_cache_save(tmp_path: Path) -> None:
    client = _new_client()
    adf = create_doc([_paragraph(_text("Section body"))])
    body_value = json.dumps(adf)
    captured: dict[str, Any] = {}

    def fake_request(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
        captured["method"] = method
        captured["url"] = url
        captured["payload"] = kwargs.get("json")
        # Confluence v2 answers PUT with an empty body object.
        return {
            "id": "12345",
            "title": "Design Review",
            "version": {"number": 4},
            "body": {},
        }

    client._request = fake_request

    page = client.update_page(
        "12345",
        "Design Review",
        body_value,
        3,
        version_message="section update",
        body_representation="atlas_doc_format",
    )

    assert captured["method"] == "PUT"
    assert captured["payload"]["version"]["number"] == 4
    assert page["body"]["atlas_doc_format"]["value"] == body_value

    storage = PageStorage(str(tmp_path / "pages"))
    folder = storage.save_page(page)

    adf_file = folder / "design-review.adf.json"
    md_file = folder / "design-review.md"
    assert adf_file.exists()
    assert md_file.exists()
    assert json.loads(adf_file.read_text(encoding="utf-8"))["content"][0]["type"] == (
        "paragraph"
    )
    assert "Section body" in md_file.read_text(encoding="utf-8")
