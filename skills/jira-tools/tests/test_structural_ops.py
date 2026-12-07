"""Tests for confluence_client/structural_ops.py"""

from typing import Any

import pytest
from atlassian_tools.confluence_client.structural_ops import (
    add_blockquote,
    add_date,
    add_emoji,
    add_expand,
    add_image,
    add_inline_card,
    add_list_item,
    add_media_group,
    add_mention,
    add_nested_expand,
    add_panel,
    add_rule,
    add_status,
    add_table_row,
    append_to_code,
    insert_section,
    remove_image,
)


def make_doc(content: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "doc", "version": 1, "content": content}


def make_para(text: str) -> dict[str, Any]:
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def make_heading(level: int, text: str) -> dict[str, Any]:
    return {
        "type": "heading",
        "attrs": {"level": level},
        "content": [{"type": "text", "text": text}],
    }


def make_table(headers: list[str], rows: list[list[str]]) -> dict[str, Any]:
    header_row = {
        "type": "tableRow",
        "content": [
            {"type": "tableHeader", "content": [make_para(h)]} for h in headers
        ],
    }
    data_rows = [
        {
            "type": "tableRow",
            "content": [{"type": "tableCell", "content": [make_para(c)]} for c in row],
        }
        for row in rows
    ]
    return {"type": "table", "content": [header_row, *data_rows]}


def make_bullet_list(items: list[str]) -> dict[str, Any]:
    return {
        "type": "bulletList",
        "content": [
            {"type": "listItem", "content": [make_para(item)]} for item in items
        ],
    }


def make_ordered_list(items: list[str]) -> dict[str, Any]:
    return {
        "type": "orderedList",
        "content": [
            {"type": "listItem", "content": [make_para(item)]} for item in items
        ],
    }


def make_code_block(code: str, language: str = "python") -> dict[str, Any]:
    return {
        "type": "codeBlock",
        "attrs": {"language": language},
        "content": [{"type": "text", "text": code}],
    }


# =============================================================================
# add_table_row
# =============================================================================


class TestAddTableRow:
    def test_append_row(self) -> None:
        doc = make_doc([make_table(["A", "B"], [["1", "2"]])])
        result = add_table_row(doc, ["3", "4"])
        rows = result["content"][0]["content"]
        assert len(rows) == 3  # header + original + new

    def test_insert_row_at_index(self) -> None:
        doc = make_doc([make_table(["A", "B"], [["1", "2"], ["5", "6"]])])
        result = add_table_row(doc, ["3", "4"], row_index=1)
        rows = result["content"][0]["content"]
        assert len(rows) == 4
        # New row at index 1 (after header)
        new_cell = rows[1]["content"][0]["content"][0]
        assert new_cell["content"][0]["text"] == "3"

    def test_second_table(self) -> None:
        doc = make_doc(
            [
                make_table(["X"], [["x1"]]),
                make_table(["Y"], [["y1"]]),
            ]
        )
        result = add_table_row(doc, ["y2"], table_index=1)
        second_table_rows = result["content"][1]["content"]
        assert len(second_table_rows) == 3

    def test_table_index_out_of_range(self) -> None:
        doc = make_doc([make_table(["A"], [["1"]])])
        with pytest.raises(IndexError, match="out of range"):
            add_table_row(doc, ["x"], table_index=5)

    def test_empty_values(self) -> None:
        doc = make_doc([make_table(["A"], [["1"]])])
        result = add_table_row(doc, [])
        rows = result["content"][0]["content"]
        assert len(rows) == 3  # header + original + new empty row


# =============================================================================
# add_list_item
# =============================================================================


class TestAddListItem:
    def test_append_bullet(self) -> None:
        doc = make_doc([make_bullet_list(["item1"])])
        result = add_list_item(doc, ["item2", "item3"])
        items = result["content"][0]["content"]
        assert len(items) == 3

    def test_append_ordered(self) -> None:
        doc = make_doc([make_ordered_list(["first"])])
        result = add_list_item(doc, ["second"], list_type="orderedList")
        items = result["content"][0]["content"]
        assert len(items) == 2

    def test_list_index_out_of_range(self) -> None:
        doc = make_doc([make_bullet_list(["a"])])
        with pytest.raises(IndexError, match="out of range"):
            add_list_item(doc, ["b"], list_index=5)

    def test_second_list(self) -> None:
        doc = make_doc(
            [
                make_bullet_list(["a"]),
                make_bullet_list(["b"]),
            ]
        )
        result = add_list_item(doc, ["c"], list_index=1)
        second_list_items = result["content"][1]["content"]
        assert len(second_list_items) == 2


# =============================================================================
# insert_section
# =============================================================================


class TestInsertSection:
    def test_insert_after_heading(self) -> None:
        doc = make_doc([make_heading(2, "Introduction"), make_para("Existing")])
        result = insert_section(doc, "Introduction", "New content")
        assert len(result["content"]) == 3
        assert result["content"][1]["content"][0]["text"] == "New content"

    def test_insert_before_heading(self) -> None:
        doc = make_doc([make_heading(2, "Introduction"), make_para("Existing")])
        result = insert_section(doc, "Introduction", "Before", after=False)
        assert result["content"][0]["content"][0]["text"] == "Before"

    def test_case_insensitive_match(self) -> None:
        doc = make_doc([make_heading(1, "MY HEADING")])
        result = insert_section(doc, "my heading", "Found it")
        assert len(result["content"]) == 2

    def test_substring_match(self) -> None:
        doc = make_doc([make_heading(2, "Section: Requirements")])
        result = insert_section(doc, "Requirements", "Added")
        assert len(result["content"]) == 2

    def test_heading_not_found(self) -> None:
        doc = make_doc([make_para("No headings here")])
        with pytest.raises(ValueError, match="not found"):
            insert_section(doc, "Missing", "Content")


# =============================================================================
# add_panel
# =============================================================================


class TestAddPanel:
    def test_info_panel(self) -> None:
        doc = make_doc([make_para("Content")])
        result = add_panel(doc, "info", "Important note")
        panel = result["content"][-1]
        assert panel["type"] == "bodiedExtension"
        assert panel["attrs"]["extensionKey"] == "info"

    def test_warning_panel(self) -> None:
        doc = make_doc([])
        result = add_panel(doc, "warning", "Be careful")
        assert result["content"][0]["attrs"]["extensionKey"] == "warning"

    def test_invalid_panel_type(self) -> None:
        doc = make_doc([])
        with pytest.raises(ValueError, match="must be one of"):
            add_panel(doc, "invalid", "text")

    def test_all_valid_types(self) -> None:
        for ptype in ("info", "warning", "note", "tip"):
            doc = make_doc([])
            result = add_panel(doc, ptype, "text")
            assert result["content"][0]["attrs"]["extensionKey"] == ptype


# =============================================================================
# append_to_code
# =============================================================================


class TestAppendToCode:
    def test_append_lines(self) -> None:
        doc = make_doc([make_code_block("line1\nline2")])
        result = append_to_code(doc, "line3")
        code_text = result["content"][0]["content"][0]["text"]
        assert "line3" in code_text
        assert code_text.count("\n") >= 2

    def test_append_to_empty_code(self) -> None:
        block = {"type": "codeBlock", "attrs": {"language": "bash"}, "content": []}
        doc = make_doc([block])
        result = append_to_code(doc, "echo hello")
        assert result["content"][0]["content"][0]["text"] == "echo hello"

    def test_code_index_out_of_range(self) -> None:
        doc = make_doc([make_code_block("x")])
        with pytest.raises(IndexError, match="out of range"):
            append_to_code(doc, "y", code_index=5)

    def test_second_code_block(self) -> None:
        doc = make_doc([make_code_block("first"), make_code_block("second")])
        result = append_to_code(doc, "added", code_index=1)
        second_text = result["content"][1]["content"][0]["text"]
        assert "added" in second_text


# =============================================================================
# add_expand
# =============================================================================


class TestAddExpand:
    def test_add_expand(self) -> None:
        doc = make_doc([make_para("Visible")])
        result = add_expand(doc, "Click to see more", "Hidden content")
        expand = result["content"][-1]
        assert expand["type"] == "expand"
        assert expand["attrs"]["title"] == "Click to see more"

    def test_expand_has_content(self) -> None:
        doc = make_doc([])
        result = add_expand(doc, "Title", "Body text")
        body = result["content"][0]["content"]
        assert len(body) > 0
        assert body[0]["type"] == "paragraph"


# =============================================================================
# add_image
# =============================================================================


class TestAddImage:
    def test_add_image_basic(self) -> None:
        doc = make_doc([make_para("Text")])
        result = add_image(doc, "uuid-123", alt="screenshot.png")
        image = result["content"][-1]
        assert image["type"] == "mediaSingle"
        media = image["content"][0]
        assert media["attrs"]["id"] == "uuid-123"
        assert media["attrs"]["alt"] == "screenshot.png"

    def test_add_image_with_width(self) -> None:
        doc = make_doc([])
        result = add_image(doc, "uuid-1", width=800)
        media = result["content"][0]["content"][0]
        assert media["attrs"]["width"] == 800

    def test_add_image_with_collection(self) -> None:
        doc = make_doc([])
        result = add_image(doc, "uuid-1", collection="space-abc")
        media = result["content"][0]["content"][0]
        assert media["attrs"]["collection"] == "space-abc"

    def test_add_image_minimal(self) -> None:
        doc = make_doc([])
        result = add_image(doc, "uuid-1")
        media = result["content"][0]["content"][0]
        assert media["attrs"]["id"] == "uuid-1"
        assert "alt" not in media["attrs"]


# =============================================================================
# Additional inline and block operations
# =============================================================================


class TestAddEmoji:
    def test_basic(self) -> None:
        doc = make_doc([make_para("Hello")])
        result = add_emoji(doc, ":thumbsup:")
        para = result["content"][0]
        emoji = para["content"][-1]
        assert emoji["type"] == "emoji"
        assert emoji["attrs"]["shortName"] == ":thumbsup:"

    def test_creates_paragraph(self) -> None:
        doc = make_doc([])
        result = add_emoji(doc, ":smile:")
        assert result["content"][0]["type"] == "paragraph"

    def test_with_id(self) -> None:
        doc = make_doc([make_para("X")])
        result = add_emoji(doc, ":check:", emoji_id="atlassian-check_mark")
        emoji = result["content"][0]["content"][-1]
        assert emoji["attrs"]["id"] == "atlassian-check_mark"


class TestAddMention:
    def test_basic(self) -> None:
        doc = make_doc([make_para("Assigned to")])
        result = add_mention(doc, "000000000000000000000000", "Alice")
        mention = result["content"][0]["content"][-1]
        assert mention["type"] == "mention"
        assert mention["attrs"]["id"] == "000000000000000000000000"
        assert mention["attrs"]["text"] == "@Alice"

    def test_creates_paragraph(self) -> None:
        doc = make_doc([])
        result = add_mention(doc, "abc123")
        assert result["content"][0]["type"] == "paragraph"


class TestAddDate:
    def test_basic(self) -> None:
        doc = make_doc([make_para("Due:")])
        result = add_date(doc, "1718928000000")
        date_node = result["content"][0]["content"][-1]
        assert date_node["type"] == "date"
        assert date_node["attrs"]["timestamp"] == "1718928000000"


class TestAddNestedExpand:
    def test_basic(self) -> None:
        doc = make_doc([])
        result = add_nested_expand(doc, "FAQ", [("Q1", "A1"), ("Q2", "A2")])
        outer = result["content"][0]
        assert outer["type"] == "expand"
        assert outer["attrs"]["title"] == "FAQ"
        inner = outer["content"]
        assert len(inner) == 2
        assert inner[0]["type"] == "expand"
        assert inner[0]["attrs"]["title"] == "Q1"

    def test_empty_sections(self) -> None:
        doc = make_doc([])
        result = add_nested_expand(doc, "Empty", [])
        assert result["content"][0]["content"] == []


class TestAddBlockquote:
    def test_basic(self) -> None:
        doc = make_doc([])
        result = add_blockquote(doc, "Famous quote here")
        bq = result["content"][0]
        assert bq["type"] == "blockquote"
        assert bq["content"][0]["type"] == "paragraph"


class TestAddMediaGroup:
    def test_basic(self) -> None:
        doc = make_doc([])
        result = add_media_group(
            doc,
            [
                {"id": "uuid-1"},
                {"id": "uuid-2", "type": "file", "collection": "space-1"},
            ],
        )
        group = result["content"][0]
        assert group["type"] == "mediaGroup"
        assert len(group["content"]) == 2
        assert group["content"][1]["attrs"]["collection"] == "space-1"

    def test_empty(self) -> None:
        doc = make_doc([])
        result = add_media_group(doc, [])
        assert result["content"][0]["content"] == []


class TestAddInlineCard:
    def test_basic(self) -> None:
        doc = make_doc([make_para("See:")])
        result = add_inline_card(doc, "https://jira.example.com/browse/PROJ-123")
        card = result["content"][0]["content"][-1]
        assert card["type"] == "inlineCard"
        assert card["attrs"]["url"] == "https://jira.example.com/browse/PROJ-123"


class TestAddStatus:
    def test_basic(self) -> None:
        doc = make_doc([make_para("Status:")])
        result = add_status(doc, "DONE", "green")
        status = result["content"][0]["content"][-1]
        assert status["type"] == "status"
        assert status["attrs"]["text"] == "DONE"
        assert status["attrs"]["color"] == "green"

    def test_default_color(self) -> None:
        doc = make_doc([])
        result = add_status(doc, "TODO")
        status = result["content"][0]["content"][-1]
        assert status["attrs"]["color"] == "neutral"


class TestAddImageLayout:
    def test_add_image_no_dimensions_by_default(self) -> None:
        adf: dict[str, Any] = {"type": "doc", "version": 1, "content": []}
        result = add_image(adf, "media-123")
        media = result["content"][0]["content"][0]
        assert "width" not in media["attrs"]
        assert "height" not in media["attrs"]

    def test_add_image_layout_center(self) -> None:
        adf: dict[str, Any] = {"type": "doc", "version": 1, "content": []}
        result = add_image(adf, "media-123", layout="center")
        assert result["content"][0]["attrs"]["layout"] == "center"

    def test_add_image_layout_wide(self) -> None:
        adf: dict[str, Any] = {"type": "doc", "version": 1, "content": []}
        result = add_image(adf, "media-123", layout="wide")
        assert result["content"][0]["attrs"]["layout"] == "wide"

    def test_add_image_layout_full_width(self) -> None:
        adf: dict[str, Any] = {"type": "doc", "version": 1, "content": []}
        result = add_image(adf, "media-123", layout="full-width")
        assert result["content"][0]["attrs"]["layout"] == "full-width"

    def test_add_image_explicit_width_still_works(self) -> None:
        adf: dict[str, Any] = {"type": "doc", "version": 1, "content": []}
        result = add_image(adf, "media-123", width=400)
        media = result["content"][0]["content"][0]
        assert media["attrs"]["width"] == 400


class TestRemoveImage:
    def _adf_with_images(self, *ids: str) -> dict[str, Any]:
        nodes: list[dict[str, Any]] = []
        for mid in ids:
            nodes.append(
                {
                    "type": "mediaSingle",
                    "attrs": {"layout": "center"},
                    "content": [
                        {
                            "type": "media",
                            "attrs": {"id": mid, "type": "file", "alt": f"alt-{mid}"},
                        }
                    ],
                }
            )
        return {"type": "doc", "version": 1, "content": nodes}

    def test_remove_by_file_id(self) -> None:
        adf = self._adf_with_images("img-1", "img-2")
        result = remove_image(adf, file_id="img-1")
        media = [n for n in result["content"] if n["type"] == "mediaSingle"]
        assert len(media) == 1
        assert media[0]["content"][0]["attrs"]["id"] == "img-2"

    def test_remove_by_alt(self) -> None:
        adf = self._adf_with_images("img-1", "img-2")
        result = remove_image(adf, alt="alt-img-2")
        media = [n for n in result["content"] if n["type"] == "mediaSingle"]
        assert len(media) == 1
        assert media[0]["content"][0]["attrs"]["id"] == "img-1"

    def test_remove_not_found_raises(self) -> None:
        adf = self._adf_with_images("img-1")
        with pytest.raises(ValueError, match="No matching image"):
            remove_image(adf, file_id="nonexistent")


class TestAddRule:
    def test_basic(self) -> None:
        doc = make_doc([make_para("Above")])
        result = add_rule(doc)
        assert result["content"][-1]["type"] == "rule"
