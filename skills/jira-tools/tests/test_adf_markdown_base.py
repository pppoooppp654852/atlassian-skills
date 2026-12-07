"""Tests for shared/adf_markdown_base.py -- Markdown-to-ADF parsers."""

from atlassian_tools.shared.adf_markdown_base import (
    collect_paragraph_lines,
    get_indent_level,
    parse_blockquote,
    parse_code_block,
    parse_heading,
    parse_inline,
    parse_nested_bullet_list,
    parse_nested_ordered_list,
    parse_table,
)

# =========================================================================
# parse_inline
# =========================================================================


class TestParseInline:
    def test_plain_text(self):
        result = parse_inline("hello world")
        assert result == [{"type": "text", "text": "hello world"}]

    def test_bold(self):
        result = parse_inline("**bold**")
        assert result == [
            {"type": "text", "text": "bold", "marks": [{"type": "strong"}]}
        ]

    def test_italic(self):
        result = parse_inline("*italic*")
        assert result == [{"type": "text", "text": "italic", "marks": [{"type": "em"}]}]

    def test_inline_code(self):
        result = parse_inline("`code`")
        assert result == [{"type": "text", "text": "code", "marks": [{"type": "code"}]}]

    def test_strikethrough(self):
        result = parse_inline("~~deleted~~")
        assert result == [
            {"type": "text", "text": "deleted", "marks": [{"type": "strike"}]}
        ]

    def test_link(self):
        result = parse_inline("[click](https://x.com)")
        assert len(result) == 1
        assert result[0]["text"] == "click"
        assert result[0]["marks"][0]["type"] == "link"
        assert result[0]["marks"][0]["attrs"]["href"] == "https://x.com"

    def test_mixed(self):
        result = parse_inline("hello **world** and `code`")
        assert len(result) == 4
        assert result[0]["text"] == "hello "
        assert result[1]["marks"] == [{"type": "strong"}]
        assert result[2]["text"] == " and "
        assert result[3]["marks"] == [{"type": "code"}]

    def test_empty(self):
        result = parse_inline("")
        assert result == []


# =========================================================================
# parse_heading
# =========================================================================


class TestParseHeading:
    def test_h1(self):
        node = parse_heading("# Title")
        assert node["type"] == "heading"
        assert node["attrs"]["level"] == 1
        assert node["content"][0]["text"] == "Title"

    def test_h6(self):
        node = parse_heading("###### Deep")
        assert node["attrs"]["level"] == 6

    def test_invalid(self):
        assert parse_heading("not a heading") is None

    def test_no_space(self):
        assert parse_heading("#nospace") is None

    def test_bare_hashes_are_empty_heading(self):
        """`##` is what an empty ADF heading converts to; it must parse back."""
        for line in ("##", "## "):
            assert parse_heading(line) == {"type": "heading", "attrs": {"level": 2}}

    def test_h1_to_h6(self):
        for lvl in range(1, 7):
            prefix = "#" * lvl
            node = parse_heading(f"{prefix} Level {lvl}")
            assert node is not None
            assert node["attrs"]["level"] == lvl


# =========================================================================
# parse_code_block
# =========================================================================


class TestParseCodeBlock:
    def test_with_language(self):
        lines = ["```python", "print(1)", "```"]
        block, consumed = parse_code_block(lines, 0)
        assert block is not None
        assert block["attrs"]["language"] == "python"
        assert block["content"][0]["text"] == "print(1)"
        assert consumed == 3

    def test_no_language(self):
        lines = ["```", "hello", "```"]
        block, consumed = parse_code_block(lines, 0)
        assert block is not None
        assert "attrs" not in block
        assert block["content"][0]["text"] == "hello"

    def test_multiline(self):
        lines = ["```js", "const a = 1;", "const b = 2;", "```"]
        block, _ = parse_code_block(lines, 0)
        assert block["content"][0]["text"] == "const a = 1;\nconst b = 2;"

    def test_not_code_block(self):
        lines = ["not a code block"]
        block, consumed = parse_code_block(lines, 0)
        assert block is None
        assert consumed == 1

    def test_empty_code_block(self):
        lines = ["```", "```"]
        block, consumed = parse_code_block(lines, 0)
        assert block is not None
        assert block["content"][0]["text"] == ""


# =========================================================================
# parse_table
# =========================================================================


class TestParseTable:
    def test_basic(self):
        lines = [
            "| A | B |",
            "| --- | --- |",
            "| 1 | 2 |",
        ]
        table, consumed = parse_table(lines, 0)
        assert table is not None
        assert table["type"] == "table"
        assert consumed == 3
        rows = table["content"]
        assert len(rows) == 2
        assert rows[0]["content"][0]["type"] == "tableHeader"
        assert rows[1]["content"][0]["type"] == "tableCell"

    def test_multiple_data_rows(self):
        lines = [
            "| H1 | H2 |",
            "| --- | --- |",
            "| a | b |",
            "| c | d |",
        ]
        table, consumed = parse_table(lines, 0)
        assert consumed == 4
        assert len(table["content"]) == 3

    def test_too_short(self):
        lines = ["| only one line |"]
        table, _ = parse_table(lines, 0)
        assert table is None

    def test_escaped_pipe(self):
        lines = [
            r"| A | B |",
            "| --- | --- |",
            r"| a\|b | c |",
        ]
        table, _ = parse_table(lines, 0)
        cell_text = table["content"][1]["content"][0]["content"][0]["content"][0][
            "text"
        ]
        assert cell_text == "a|b"


# =========================================================================
# parse_blockquote
# =========================================================================


class TestParseBlockquote:
    def test_single_line(self):
        lines = ["> hello"]
        bq, consumed = parse_blockquote(lines, 0)
        assert bq is not None
        assert bq["type"] == "blockquote"
        assert consumed == 1

    def test_multiline(self):
        lines = ["> line1", "> line2"]
        bq, consumed = parse_blockquote(lines, 0)
        assert consumed == 2
        assert len(bq["content"]) == 1  # merged into one paragraph

    def test_multi_paragraph(self):
        lines = ["> para1", ">", "> para2"]
        bq, consumed = parse_blockquote(lines, 0)
        assert consumed == 3

    def test_stops_at_non_quote(self):
        lines = ["> quoted", "not quoted"]
        bq, consumed = parse_blockquote(lines, 0)
        assert consumed == 1

    def test_empty(self):
        lines = ["not a quote"]
        bq, consumed = parse_blockquote(lines, 0)
        assert bq is None


# =========================================================================
# get_indent_level
# =========================================================================


class TestGetIndentLevel:
    def test_zero(self):
        assert get_indent_level("hello") == 0

    def test_one(self):
        assert get_indent_level("  hello") == 1

    def test_two(self):
        assert get_indent_level("    hello") == 2

    def test_odd_spaces(self):
        assert get_indent_level("   hello") == 1  # 3 spaces = 1 level


# =========================================================================
# parse_nested_bullet_list
# =========================================================================


class TestParseNestedBulletList:
    def test_flat(self):
        lines = ["- a", "- b", "- c"]
        node, consumed = parse_nested_bullet_list(lines, 0, 0)
        assert node is not None
        assert node["type"] == "bulletList"
        assert len(node["content"]) == 3
        assert consumed == 3

    def test_nested(self):
        lines = ["- parent", "  - child"]
        node, consumed = parse_nested_bullet_list(lines, 0, 0)
        assert len(node["content"]) == 1
        item = node["content"][0]
        assert len(item["content"]) == 2  # paragraph + nested list
        assert item["content"][1]["type"] == "bulletList"

    def test_empty(self):
        lines = ["not a list"]
        node, consumed = parse_nested_bullet_list(lines, 0, 0)
        assert node is None
        assert consumed == 0

    def test_stops_at_blank_line(self):
        lines = ["- a", "", "not list"]
        node, consumed = parse_nested_bullet_list(lines, 0, 0)
        assert len(node["content"]) == 1


# =========================================================================
# parse_nested_ordered_list
# =========================================================================


class TestParseNestedOrderedList:
    def test_flat(self):
        lines = ["1. first", "2. second"]
        node, consumed = parse_nested_ordered_list(lines, 0, 0)
        assert node is not None
        assert node["type"] == "orderedList"
        assert len(node["content"]) == 2
        assert consumed == 2

    def test_nested_bullet_inside(self):
        lines = ["1. parent", "  - child"]
        node, consumed = parse_nested_ordered_list(lines, 0, 0)
        item = node["content"][0]
        assert item["content"][1]["type"] == "bulletList"

    def test_empty(self):
        lines = ["not a list"]
        node, consumed = parse_nested_ordered_list(lines, 0, 0)
        assert node is None


# =========================================================================
# collect_paragraph_lines
# =========================================================================


class TestCollectParagraphLines:
    def test_single_line(self):
        lines = ["hello"]
        result, consumed = collect_paragraph_lines(lines, 0)
        assert result == ["hello"]
        assert consumed == 1

    def test_multi_line(self):
        lines = ["line1", "line2", "", "next para"]
        result, consumed = collect_paragraph_lines(lines, 0)
        assert result == ["line1", "line2"]
        assert consumed == 3  # includes the blank line

    def test_stops_at_heading(self):
        lines = ["text", "# heading"]
        result, consumed = collect_paragraph_lines(lines, 0)
        assert result == ["text"]
        assert consumed == 1

    def test_stops_at_code_fence(self):
        lines = ["text", "```python"]
        result, consumed = collect_paragraph_lines(lines, 0)
        assert result == ["text"]

    def test_stops_at_bullet_list(self):
        lines = ["text", "- item"]
        result, consumed = collect_paragraph_lines(lines, 0)
        assert result == ["text"]

    def test_stops_at_table(self):
        lines = ["text", "| A | B |", "| --- | --- |"]
        result, consumed = collect_paragraph_lines(lines, 0)
        assert result == ["text"]

    def test_always_consumes_first_line(self):
        """A `#` line no block parser took is text; consuming nothing hangs
        the caller's loop."""
        result, consumed = collect_paragraph_lines(["#hashtag", "more"], 0)
        assert result == ["#hashtag", "more"]
        assert consumed == 2
