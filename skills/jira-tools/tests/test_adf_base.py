"""Tests for shared/adf_base.py -- node builders, tree traversal, ADF->MD converters."""

from atlassian_tools.shared.adf_base import (
    convert_blockquote,
    convert_bullet_list,
    convert_code_block,
    convert_date,
    convert_expand,
    convert_heading,
    convert_inline_card,
    convert_inline_content,
    convert_node,
    convert_ordered_list,
    convert_paragraph,
    convert_status,
    convert_table,
    convert_text,
    create_code_block,
    create_date,
    create_doc,
    create_expand,
    create_heading,
    create_inline_card,
    create_paragraph,
    create_rule,
    create_status,
    create_table,
    create_text,
    find_by_type,
    insert_after,
    replace_node,
    walk,
)

# =========================================================================
# Node builders
# =========================================================================


class TestCreateDoc:
    def test_basic(self):
        doc = create_doc([{"type": "paragraph"}])
        assert doc == {"type": "doc", "version": 1, "content": [{"type": "paragraph"}]}

    def test_empty(self):
        assert create_doc([]) == {"type": "doc", "version": 1, "content": []}


class TestCreateParagraph:
    def test_plain(self):
        p = create_paragraph("hello")
        assert p["type"] == "paragraph"
        assert p["content"] == [{"type": "text", "text": "hello"}]

    def test_bold(self):
        p = create_paragraph("**bold**")
        assert p["content"][0]["marks"] == [{"type": "strong"}]

    def test_empty(self):
        p = create_paragraph("")
        assert p["content"] == []


class TestCreateText:
    def test_plain(self):
        assert create_text("hi") == {"type": "text", "text": "hi"}

    def test_with_marks(self):
        t = create_text("hi", [{"type": "strong"}])
        assert t["marks"] == [{"type": "strong"}]

    def test_no_marks_key_when_none(self):
        assert "marks" not in create_text("hi")


class TestCreateHeading:
    def test_levels(self):
        for lvl in range(1, 7):
            h = create_heading(lvl, "Title")
            assert h["attrs"]["level"] == lvl
            assert h["content"][0]["text"] == "Title"


class TestCreateStatus:
    def test_basic(self):
        s = create_status("Done", "green")
        assert s == {
            "type": "status",
            "attrs": {"text": "Done", "color": "green", "style": "bold"},
        }


class TestCreateDate:
    def test_basic(self):
        d = create_date("1718928000000")
        assert d == {"type": "date", "attrs": {"timestamp": "1718928000000"}}


class TestCreateExpand:
    def test_basic(self):
        e = create_expand("Details", [{"type": "paragraph"}])
        assert e["type"] == "expand"
        assert e["attrs"]["title"] == "Details"
        assert len(e["content"]) == 1


class TestCreateInlineCard:
    def test_basic(self):
        c = create_inline_card("https://example.com")
        assert c == {"type": "inlineCard", "attrs": {"url": "https://example.com"}}


class TestCreateCodeBlock:
    def test_with_language(self):
        b = create_code_block("print(1)", "python")
        assert b["attrs"]["language"] == "python"
        assert b["content"][0]["text"] == "print(1)"

    def test_without_language(self):
        b = create_code_block("hello")
        assert "attrs" not in b


class TestCreateRule:
    def test_basic(self):
        assert create_rule() == {"type": "rule"}


class TestCreateTable:
    def test_basic(self):
        t = create_table(["A", "B"], [["1", "2"]])
        assert t["type"] == "table"
        rows = t["content"]
        assert len(rows) == 2
        assert rows[0]["content"][0]["type"] == "tableHeader"
        assert rows[1]["content"][0]["type"] == "tableCell"


# =========================================================================
# Tree traversal
# =========================================================================


class TestWalk:
    def test_flat(self):
        doc = {"type": "doc", "content": [{"type": "paragraph"}, {"type": "rule"}]}
        types = [n["type"] for n in walk(doc)]
        assert types == ["doc", "paragraph", "rule"]

    def test_nested(self):
        doc = {
            "type": "doc",
            "content": [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [{"type": "paragraph"}],
                        }
                    ],
                }
            ],
        }
        types = [n["type"] for n in walk(doc)]
        assert types == ["doc", "bulletList", "listItem", "paragraph"]

    def test_non_dict(self):
        assert list(walk("not a dict")) == []  # type: ignore[arg-type]


class TestFindByType:
    def test_finds_all(self):
        doc = {
            "type": "doc",
            "content": [
                {"type": "paragraph"},
                {"type": "heading"},
                {"type": "paragraph"},
            ],
        }
        assert len(find_by_type(doc, "paragraph")) == 2

    def test_deep(self):
        doc = {
            "type": "doc",
            "content": [
                {
                    "type": "expand",
                    "content": [{"type": "codeBlock"}],
                }
            ],
        }
        assert len(find_by_type(doc, "codeBlock")) == 1

    def test_not_found(self):
        assert find_by_type({"type": "doc", "content": []}, "table") == []


class TestInsertAfter:
    def test_insert(self):
        p1 = {"type": "paragraph"}
        p2 = {"type": "rule"}
        parent = {"type": "doc", "content": [p1]}
        assert insert_after(parent, p1, p2) is True
        assert parent["content"] == [p1, p2]

    def test_not_found(self):
        parent = {"type": "doc", "content": [{"type": "paragraph"}]}
        assert insert_after(parent, {"type": "other"}, {"type": "rule"}) is False


class TestReplaceNode:
    def test_replace(self):
        old = {"type": "paragraph"}
        new = {"type": "heading"}
        parent = {"type": "doc", "content": [old]}
        assert replace_node(parent, old, new) is True
        assert parent["content"] == [new]

    def test_not_found(self):
        parent = {"type": "doc", "content": [{"type": "paragraph"}]}
        assert replace_node(parent, {"type": "other"}, {"type": "heading"}) is False


# =========================================================================
# ADF -> Markdown converters
# =========================================================================


class TestConvertParagraph:
    def test_plain(self):
        node = {"type": "paragraph", "content": [{"type": "text", "text": "hello"}]}
        assert convert_paragraph(node) == "hello"

    def test_empty(self):
        assert convert_paragraph({"type": "paragraph", "content": []}) == ""


class TestConvertHeading:
    def test_levels(self):
        for lvl in range(1, 7):
            node = {
                "type": "heading",
                "attrs": {"level": lvl},
                "content": [{"type": "text", "text": "Title"}],
            }
            assert convert_heading(node) == f"{'#' * lvl} Title"


class TestConvertCodeBlock:
    def test_with_language(self):
        node = {
            "type": "codeBlock",
            "attrs": {"language": "python"},
            "content": [{"type": "text", "text": "print(1)"}],
        }
        assert convert_code_block(node) == "```python\nprint(1)\n```"

    def test_no_language(self):
        node = {
            "type": "codeBlock",
            "content": [{"type": "text", "text": "hello"}],
        }
        assert convert_code_block(node) == "```\nhello\n```"


class TestConvertText:
    def test_plain(self):
        assert convert_text({"type": "text", "text": "hi"}) == "hi"

    def test_bold(self):
        node = {"type": "text", "text": "bold", "marks": [{"type": "strong"}]}
        assert convert_text(node) == "**bold**"

    def test_italic(self):
        node = {"type": "text", "text": "it", "marks": [{"type": "em"}]}
        assert convert_text(node) == "*it*"

    def test_code(self):
        node = {"type": "text", "text": "x", "marks": [{"type": "code"}]}
        assert convert_text(node) == "`x`"

    def test_link(self):
        node = {
            "type": "text",
            "text": "click",
            "marks": [{"type": "link", "attrs": {"href": "https://x.com"}}],
        }
        assert convert_text(node) == "[click](https://x.com)"

    def test_strike(self):
        node = {"type": "text", "text": "del", "marks": [{"type": "strike"}]}
        assert convert_text(node) == "~~del~~"

    def test_unknown_mark_becomes_comment_span(self):
        """Marks with no markdown syntax must not be dropped silently."""
        node = {"type": "text", "text": "colored", "marks": [{"type": "underline"}]}
        assert convert_text(node) == (
            '<!-- adf-mark: {"type": "underline"} -->colored<!-- /adf-mark -->'
        )

    def test_annotation_mark_keeps_attrs(self):
        node = {
            "type": "text",
            "text": "194 production ",
            "marks": [
                {
                    "type": "annotation",
                    "attrs": {
                        "annotationType": "inlineComment",
                        "id": "22f47536-d48d-437d-95d0-567d1518a0b6",
                    },
                }
            ],
        }
        assert convert_text(node) == (
            '<!-- adf-mark: {"attrs": {"annotationType": "inlineComment", '
            '"id": "22f47536-d48d-437d-95d0-567d1518a0b6"}, "type": "annotation"} -->'
            "194 production <!-- /adf-mark -->"
        )

    def test_known_and_unknown_marks_combine(self):
        node = {
            "type": "text",
            "text": "mixed",
            "marks": [
                {"type": "strong"},
                {"type": "textColor", "attrs": {"color": "#ff0000"}},
            ],
        }
        assert convert_text(node) == (
            '<!-- adf-mark: {"attrs": {"color": "#ff0000"}, "type": "textColor"} -->'
            "**mixed**<!-- /adf-mark -->"
        )


class TestConvertInlineContent:
    def test_mixed(self):
        content = [
            {"type": "text", "text": "hello "},
            {"type": "text", "text": "world", "marks": [{"type": "strong"}]},
        ]
        assert convert_inline_content(content) == "hello **world**"

    def test_hardbreak(self):
        content = [
            {"type": "text", "text": "a"},
            {"type": "hardBreak"},
            {"type": "text", "text": "b"},
        ]
        assert convert_inline_content(content) == "a\nb"

    def test_inline_status(self):
        content = [
            {"type": "text", "text": "Status: "},
            {"type": "status", "attrs": {"text": "Done", "color": "green"}},
        ]
        result = convert_inline_content(content)
        assert '<!-- adf-status: "Done" green -->' in result

    def test_inline_date(self):
        content = [{"type": "date", "attrs": {"timestamp": "123"}}]
        assert convert_inline_content(content) == "<!-- adf-date: 123 -->"

    def test_inline_card(self):
        content = [{"type": "inlineCard", "attrs": {"url": "https://x.com/browse/X-1"}}]
        result = convert_inline_content(content)
        assert "[X-1]" in result


class TestConvertBulletList:
    def test_simple(self):
        node = {
            "type": "bulletList",
            "content": [
                {
                    "type": "listItem",
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [{"type": "text", "text": "a"}],
                        }
                    ],
                },
                {
                    "type": "listItem",
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [{"type": "text", "text": "b"}],
                        }
                    ],
                },
            ],
        }
        result = convert_bullet_list(node, 0, convert_node)
        assert result == "- a\n- b"


class TestConvertOrderedList:
    def test_simple(self):
        node = {
            "type": "orderedList",
            "content": [
                {
                    "type": "listItem",
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [{"type": "text", "text": "first"}],
                        }
                    ],
                },
                {
                    "type": "listItem",
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [{"type": "text", "text": "second"}],
                        }
                    ],
                },
            ],
        }
        result = convert_ordered_list(node, 0, convert_node)
        assert result == "1. first\n2. second"


class TestConvertTable:
    def test_basic(self):
        node = {
            "type": "table",
            "content": [
                {
                    "type": "tableRow",
                    "content": [
                        {
                            "type": "tableHeader",
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "A"}],
                                }
                            ],
                        },
                        {
                            "type": "tableHeader",
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "B"}],
                                }
                            ],
                        },
                    ],
                },
                {
                    "type": "tableRow",
                    "content": [
                        {
                            "type": "tableCell",
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "1"}],
                                }
                            ],
                        },
                        {
                            "type": "tableCell",
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "2"}],
                                }
                            ],
                        },
                    ],
                },
            ],
        }
        result = convert_table(node, convert_node)
        assert "| A | B |" in result
        assert "| --- | --- |" in result
        assert "| 1 | 2 |" in result


class TestConvertBlockquote:
    def test_simple(self):
        node = {
            "type": "blockquote",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "quoted"}]},
            ],
        }
        assert convert_blockquote(node, convert_node) == "> quoted"


class TestConvertStatus:
    def test_basic(self):
        node = {"type": "status", "attrs": {"text": "Resolved", "color": "green"}}
        assert convert_status(node) == '<!-- adf-status: "Resolved" green -->'


class TestConvertDate:
    def test_basic(self):
        node = {"type": "date", "attrs": {"timestamp": "1718928000000"}}
        assert convert_date(node) == "<!-- adf-date: 1718928000000 -->"


class TestConvertExpand:
    def test_basic(self):
        node = {
            "type": "expand",
            "attrs": {"title": "Details"},
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "inner"}]},
            ],
        }
        result = convert_expand(node, convert_node)
        assert "<details>" in result
        assert "<summary>Details</summary>" in result
        assert "inner" in result
        assert "</details>" in result


class TestConvertInlineCard:
    def test_jira_url(self):
        node = {
            "type": "inlineCard",
            "attrs": {"url": "https://x.atlassian.net/browse/PROJ-123"},
        }
        result = convert_inline_card(node)
        assert result == (
            "[PROJ-123](https://x.atlassian.net/browse/PROJ-123)<!-- adf-card -->"
        )

    def test_generic_url(self):
        node = {"type": "inlineCard", "attrs": {"url": "https://example.com"}}
        result = convert_inline_card(node)
        assert result == ("[https://example.com](https://example.com)<!-- adf-card -->")

    def test_confluence_title_is_used_as_label(self):
        node = {
            "type": "inlineCard",
            "attrs": {
                "url": "https://x.atlassian.net/wiki/spaces/WB/pages/123",
                "__confluenceMetadata": {"contentTitle": "Golden Dataset"},
            },
        }
        result = convert_inline_card(node)
        assert result == (
            "[Golden Dataset](https://x.atlassian.net/wiki/spaces/WB/pages/123)"
            "<!-- adf-card -->"
        )


# =========================================================================
# convert_node dispatcher
# =========================================================================


class TestConvertNode:
    def test_paragraph(self):
        node = {"type": "paragraph", "content": [{"type": "text", "text": "hi"}]}
        assert convert_node(node) == "hi"

    def test_rule(self):
        assert convert_node({"type": "rule"}) == "---"

    def test_unknown_with_content(self):
        node = {
            "type": "unknown_type",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "fallback"}]}
            ],
        }
        assert convert_node(node) == "fallback"

    def test_unknown_no_content(self):
        assert convert_node({"type": "unknown_type"}) == ""

    def test_non_dict(self):
        assert convert_node("not a dict") == ""  # type: ignore[arg-type]

    def test_extra_handlers(self):
        def my_handler(node, indent_level, **kwargs):
            return f"CUSTOM:{node.get('attrs', {}).get('id', '')}"

        node = {"type": "myType", "attrs": {"id": "42"}}
        result = convert_node(node, extra_handlers={"myType": my_handler})
        assert result == "CUSTOM:42"

    def test_extra_handlers_override_native(self):
        def my_status(node, indent_level, **kwargs):
            return "OVERRIDE"

        node = {"type": "status", "attrs": {"text": "X", "color": "red"}}
        assert convert_node(node, extra_handlers={"status": my_status}) == "OVERRIDE"

    def test_extra_handlers_thread_through_recursion(self):
        call_log = []

        def track_media(node, indent_level, **kwargs):
            call_log.append(node.get("type"))
            return "IMG"

        doc = {
            "type": "doc",
            "content": [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [{"type": "mediaSingle"}],
                        }
                    ],
                }
            ],
        }
        convert_node(doc, extra_handlers={"mediaSingle": track_media})
        assert "mediaSingle" in call_log

    def test_full_document(self):
        doc = create_doc(
            [
                {
                    "type": "heading",
                    "attrs": {"level": 1},
                    "content": [{"type": "text", "text": "Title"}],
                },
                {"type": "paragraph", "content": [{"type": "text", "text": "Body"}]},
                {"type": "rule"},
                {
                    "type": "status",
                    "attrs": {"text": "Done", "color": "green"},
                },
            ]
        )
        result = convert_node(doc)
        assert "# Title" in result
        assert "Body" in result
        assert "---" in result
        assert "adf-status" in result
