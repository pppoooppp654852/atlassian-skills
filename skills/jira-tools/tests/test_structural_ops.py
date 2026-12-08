from typing import Any

import pytest
from atlassian_tools.confluence_client.structural_ops import (
    add_expand,
    add_list_item,
    add_panel,
    add_rule,
    add_table_row,
    append_to_code,
    insert_section,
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


class TestAddTableRow:
    def test_append_row(self) -> None:
        doc = make_doc([make_table(["A", "B"], [["1", "2"]])])
        result = add_table_row(doc, ["3", "4"])
        rows = result["content"][0]["content"]
        assert len(rows) == 3

    def test_insert_row_at_index(self) -> None:
        doc = make_doc([make_table(["A", "B"], [["1", "2"], ["5", "6"]])])
        result = add_table_row(doc, ["3", "4"], row_index=1)
        rows = result["content"][0]["content"]
        assert len(rows) == 4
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

    def test_cells_take_inline_markdown_and_keep_other_text_literal(self) -> None:
        doc = make_doc([make_table(["A", "B", "C"], [])])
        cells = add_table_row(doc, ["**bold**", "1. first", ""])["content"][0]["content"][1]["content"]
        assert [c["content"][0] for c in cells] == [
            {"type": "paragraph", "content": [{"type": "text", "text": "bold", "marks": [{"type": "strong"}]}]},
            make_para("1. first"),
            {"type": "paragraph", "content": []},
        ]

    def test_empty_values(self) -> None:
        doc = make_doc([make_table(["A"], [["1"]])])
        result = add_table_row(doc, [])
        rows = result["content"][0]["content"]
        assert len(rows) == 3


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


class TestAddPanel:
    def test_info_panel(self) -> None:
        doc = make_doc([make_para("Content")])
        result = add_panel(doc, "info", "Important note")
        panel = result["content"][-1]
        assert panel["type"] == "bodiedExtension"
        assert panel["attrs"]["extensionKey"] == "info"

    def test_invalid_panel_type(self) -> None:
        doc = make_doc([])
        with pytest.raises(ValueError, match="must be one of"):
            add_panel(doc, "invalid", "text")

    def test_all_valid_types(self) -> None:
        for ptype in ("info", "warning", "note", "tip"):
            doc = make_doc([])
            result = add_panel(doc, ptype, "text")
            assert result["content"][0]["attrs"]["extensionKey"] == ptype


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


class TestAddRule:
    def test_basic(self) -> None:
        doc = make_doc([make_para("Above")])
        result = add_rule(doc)
        assert result["content"][-1]["type"] == "rule"
