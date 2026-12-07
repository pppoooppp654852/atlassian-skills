"""Tests for the Jira ADF (Atlassian Document Format) converter module.

Coverage target: 100% line coverage for jira_client/adf_converter.py
"""

from __future__ import annotations

from typing import Any

from atlassian_tools.jira_client.adf_converter import (
    adf_to_markdown,
    markdown_to_adf,
)

# =============================================================================
# Helper functions
# =============================================================================


def make_doc(content: list[dict[str, Any]]) -> dict[str, Any]:
    """Create a valid ADF document with given content."""
    return {"type": "doc", "version": 1, "content": content}


def make_para(text: str) -> dict[str, Any]:
    """Create an ADF paragraph with plain text."""
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def make_heading(level: int, text: str) -> dict[str, Any]:
    """Create an ADF heading."""
    return {
        "type": "heading",
        "attrs": {"level": level},
        "content": [{"type": "text", "text": text}],
    }


# =============================================================================
# User Story 3: ADF to Markdown Tests
# =============================================================================


class TestAdfToMarkdownBasic:
    """T023: Test adf_to_markdown() for basic cases."""

    def test_none_input(self) -> None:
        assert adf_to_markdown(None) == ""

    def test_empty_dict(self) -> None:
        assert adf_to_markdown({}) == ""

    def test_empty_content(self) -> None:
        assert adf_to_markdown(make_doc([])) == ""

    def test_invalid_input_string(self) -> None:
        assert adf_to_markdown("not a dict") == ""


class TestAdfToMarkdownParagraphs:
    """T024: Test adf_to_markdown() for paragraphs."""

    def test_single_paragraph(self) -> None:
        doc = make_doc([make_para("Hello world")])
        assert "Hello world" in adf_to_markdown(doc)

    def test_multiple_paragraphs(self) -> None:
        doc = make_doc([make_para("First"), make_para("Second")])
        result = adf_to_markdown(doc)
        assert "First" in result and "Second" in result

    def test_paragraph_with_empty_content(self) -> None:
        doc = make_doc([{"type": "paragraph", "content": []}])
        assert adf_to_markdown(doc) == ""


class TestAdfToMarkdownHeadings:
    """T025: Test adf_to_markdown() for headings."""

    def test_heading_level_1(self) -> None:
        assert "# Title" in adf_to_markdown(make_doc([make_heading(1, "Title")]))

    def test_heading_level_2(self) -> None:
        assert "## Sub" in adf_to_markdown(make_doc([make_heading(2, "Sub")]))

    def test_heading_level_3(self) -> None:
        assert "### S3" in adf_to_markdown(make_doc([make_heading(3, "S3")]))

    def test_heading_level_4(self) -> None:
        assert "#### S4" in adf_to_markdown(make_doc([make_heading(4, "S4")]))

    def test_heading_level_5(self) -> None:
        assert "##### S5" in adf_to_markdown(make_doc([make_heading(5, "S5")]))

    def test_heading_level_6(self) -> None:
        assert "###### S6" in adf_to_markdown(make_doc([make_heading(6, "S6")]))

    def test_heading_empty_content(self) -> None:
        doc = make_doc([{"type": "heading", "attrs": {"level": 1}, "content": []}])
        assert "#" in adf_to_markdown(doc)


class TestAdfToMarkdownBulletLists:
    """T026: Test adf_to_markdown() for bullet lists."""

    def test_single_item(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [{"type": "listItem", "content": [make_para("Item 1")]}],
                }
            ]
        )
        assert "- Item 1" in adf_to_markdown(doc)

    def test_multiple_items(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {"type": "listItem", "content": [make_para("A")]},
                        {"type": "listItem", "content": [make_para("B")]},
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "- A" in result and "- B" in result

    def test_empty_list(self) -> None:
        doc = make_doc([{"type": "bulletList", "content": []}])
        assert adf_to_markdown(doc) == ""


class TestAdfToMarkdownOrderedLists:
    """T027: Test adf_to_markdown() for ordered lists."""

    def test_single_item(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "orderedList",
                    "content": [{"type": "listItem", "content": [make_para("First")]}],
                }
            ]
        )
        assert "1. First" in adf_to_markdown(doc)

    def test_multiple_items(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "orderedList",
                    "content": [
                        {"type": "listItem", "content": [make_para("A")]},
                        {"type": "listItem", "content": [make_para("B")]},
                        {"type": "listItem", "content": [make_para("C")]},
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "1. A" in result and "2. B" in result and "3. C" in result


class TestAdfToMarkdownNestedLists:
    """T028: Test adf_to_markdown() for nested lists."""

    def test_bullet_in_bullet(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [
                                make_para("Parent"),
                                {
                                    "type": "bulletList",
                                    "content": [
                                        {
                                            "type": "listItem",
                                            "content": [make_para("Child")],
                                        }
                                    ],
                                },
                            ],
                        }
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "Parent" in result and "Child" in result

    def test_ordered_in_bullet(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [
                                make_para("Parent"),
                                {
                                    "type": "orderedList",
                                    "content": [
                                        {
                                            "type": "listItem",
                                            "content": [make_para("Nested")],
                                        }
                                    ],
                                },
                            ],
                        }
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "Parent" in result and "1. Nested" in result


class TestAdfToMarkdownListItems:
    """T029: Test adf_to_markdown() for list items with multiple paragraphs."""

    def test_multiple_paragraphs_in_item(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [make_para("Para1"), make_para("Para2")],
                        }
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "Para1" in result and "Para2" in result

    def test_list_item_with_non_paragraph(self) -> None:
        """List item with text node directly."""
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [{"type": "text", "text": "Direct"}],
                        }
                    ],
                }
            ]
        )
        assert "Direct" in adf_to_markdown(doc)

    def test_list_item_empty(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [{"type": "listItem", "content": []}],
                }
            ]
        )
        adf_to_markdown(doc)  # Should not crash


class TestAdfToMarkdownCodeBlocks:
    """T030: Test adf_to_markdown() for code blocks."""

    def test_with_language(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "codeBlock",
                    "attrs": {"language": "python"},
                    "content": [{"type": "text", "text": "print('hi')"}],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "```python" in result and "print('hi')" in result

    def test_without_language(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "codeBlock",
                    "content": [{"type": "text", "text": "code"}],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "```" in result and "code" in result

    def test_empty_content(self) -> None:
        doc = make_doc([{"type": "codeBlock", "content": []}])
        assert "```" in adf_to_markdown(doc)


class TestAdfToMarkdownBlockquotes:
    """T031: Test adf_to_markdown() for blockquotes."""

    def test_simple(self) -> None:
        doc = make_doc([{"type": "blockquote", "content": [make_para("Quote")]}])
        assert "> Quote" in adf_to_markdown(doc)

    def test_multiline(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "blockquote",
                    "content": [make_para("L1"), make_para("L2")],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "> L1" in result and "> L2" in result


class TestAdfToMarkdownRules:
    """T032: Test adf_to_markdown() for horizontal rules."""

    def test_horizontal_rule(self) -> None:
        doc = make_doc([{"type": "rule"}])
        assert "---" in adf_to_markdown(doc)


class TestAdfToMarkdownTextMarks:
    """T033: Test adf_to_markdown() for text marks."""

    def test_strong(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "bold", "marks": [{"type": "strong"}]}
                    ],
                }
            ]
        )
        assert "**bold**" in adf_to_markdown(doc)

    def test_em(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "italic", "marks": [{"type": "em"}]}
                    ],
                }
            ]
        )
        assert "*italic*" in adf_to_markdown(doc)

    def test_strike(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "del", "marks": [{"type": "strike"}]}
                    ],
                }
            ]
        )
        assert "~~del~~" in adf_to_markdown(doc)

    def test_code(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "code", "marks": [{"type": "code"}]}
                    ],
                }
            ]
        )
        assert "`code`" in adf_to_markdown(doc)

    def test_link(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": "link",
                            "marks": [
                                {"type": "link", "attrs": {"href": "https://x.com"}}
                            ],
                        }
                    ],
                }
            ]
        )
        assert "[link](https://x.com)" in adf_to_markdown(doc)

    def test_combined(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": "both",
                            "marks": [{"type": "strong"}, {"type": "em"}],
                        }
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "**" in result and "*" in result

    def test_no_marks(self) -> None:
        doc = make_doc([make_para("plain")])
        assert "plain" in adf_to_markdown(doc)


class TestAdfToMarkdownInlineContent:
    """T034: Test adf_to_markdown() for inline content."""

    def test_hard_break(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "A"},
                        {"type": "hardBreak"},
                        {"type": "text", "text": "B"},
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "A" in result and "B" in result

    def test_nested_inline(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "wrapper",
                            "content": [{"type": "text", "text": "nested"}],
                        }
                    ],
                }
            ]
        )
        assert "nested" in adf_to_markdown(doc)


class TestAdfToMarkdownMediaSingle:
    """T035: Test adf_to_markdown() for mediaSingle nodes."""

    def test_basic(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaSingle",
                    "attrs": {"layout": "center"},
                    "content": [
                        {
                            "type": "media",
                            "attrs": {"id": "abc", "type": "file", "alt": "img.png"},
                        }
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "jira-media" in result and "abc" in result

    def test_with_dimensions(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaSingle",
                    "content": [
                        {
                            "type": "media",
                            "attrs": {
                                "id": "m1",
                                "type": "file",
                                "width": 200,
                                "height": 100,
                            },
                        }
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "width: 200" in result and "height: 100" in result

    def test_with_attachments(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaSingle",
                    "content": [
                        {
                            "type": "media",
                            "attrs": {"id": "m1", "type": "file", "alt": "test.png"},
                        }
                    ],
                }
            ]
        )
        attachments = [{"filename": "test.png", "content": "https://x.com/test.png"}]
        assert "https://x.com/test.png" in adf_to_markdown(doc, attachments)

    def test_empty_content(self) -> None:
        doc = make_doc([{"type": "mediaSingle", "content": []}])
        assert adf_to_markdown(doc) == ""

    def test_no_media_node(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaSingle",
                    "content": [{"type": "paragraph", "content": []}],
                }
            ]
        )
        assert adf_to_markdown(doc) == ""

    def test_external_url(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaSingle",
                    "content": [
                        {
                            "type": "media",
                            "attrs": {
                                "id": "e1",
                                "type": "external",
                                "url": "https://cdn.com/x.jpg",
                            },
                        }
                    ],
                }
            ]
        )
        assert "url: https://cdn.com/x.jpg" in adf_to_markdown(doc)

    def test_with_collection(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaSingle",
                    "content": [
                        {
                            "type": "media",
                            "attrs": {
                                "id": "c1",
                                "type": "file",
                                "collection": "proj-1",
                            },
                        }
                    ],
                }
            ]
        )
        assert "collection: proj-1" in adf_to_markdown(doc)


class TestAdfToMarkdownMediaGroup:
    """T036: Test adf_to_markdown() for mediaGroup nodes."""

    def test_single(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaGroup",
                    "content": [
                        {"type": "media", "attrs": {"id": "g1", "type": "file"}}
                    ],
                }
            ]
        )
        assert "jira-media" in adf_to_markdown(doc)

    def test_multiple(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "mediaGroup",
                    "content": [
                        {"type": "media", "attrs": {"id": "g1", "type": "file"}},
                        {"type": "media", "attrs": {"id": "g2", "type": "file"}},
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "g1" in result and "g2" in result

    def test_empty(self) -> None:
        doc = make_doc([{"type": "mediaGroup", "content": []}])
        assert adf_to_markdown(doc) == ""


class TestAdfToMarkdownMedia:
    """T037: Test adf_to_markdown() for standalone media nodes."""

    def test_basic(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "media",
                    "attrs": {"id": "m1", "type": "file", "alt": "pic.jpg"},
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "jira-media" in result and "m1" in result

    def test_with_collection(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "media",
                    "attrs": {"id": "m1", "type": "file", "collection": "col-1"},
                }
            ]
        )
        assert "collection: col-1" in adf_to_markdown(doc)


class TestResolveAttachmentUrl:
    """T038: Test _resolve_attachment_url helper."""

    def test_match_found(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _resolve_attachment_url

        atts = [{"filename": "image (abc).jpg", "content": "https://x.com/img.jpg"}]
        assert _resolve_attachment_url("abc", atts) == "https://x.com/img.jpg"

    def test_no_match(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _resolve_attachment_url

        atts = [{"filename": "other.jpg", "content": "url"}]
        assert _resolve_attachment_url("nope", atts) == ""

    def test_empty_attachments(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _resolve_attachment_url

        assert _resolve_attachment_url("id", []) == ""

    def test_none_attachments(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _resolve_attachment_url

        assert _resolve_attachment_url("id", None) == ""

    def test_empty_media_id(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _resolve_attachment_url

        assert _resolve_attachment_url("", [{"filename": "x", "content": "u"}]) == ""


class TestAdfToMarkdownUnknownNodes:
    """T039: Test adf_to_markdown() fallback for unknown nodes."""

    def test_unknown_with_content(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "unknownType",
                    "content": [{"type": "text", "text": "inner"}],
                }
            ]
        )
        assert "inner" in adf_to_markdown(doc)

    def test_unknown_empty(self) -> None:
        doc = make_doc([{"type": "unknownType"}])
        assert adf_to_markdown(doc) == ""

    def test_non_dict_node(self) -> None:
        doc = make_doc(["not a dict"])
        assert adf_to_markdown(doc) == ""

    def test_list_item_at_root(self) -> None:
        """Line 65: listItem called directly from _convert_node."""
        doc = make_doc(
            [
                {
                    "type": "listItem",
                    "content": [make_para("Direct list item")],
                }
            ]
        )
        assert "Direct list item" in adf_to_markdown(doc)


class TestAdfToMarkdownAdditionalCoverage:
    """Additional tests for 100% coverage."""

    def test_list_item_non_first_with_other_node(self) -> None:
        """Lines 150-151: Non-first list item with non-paragraph node that has text."""
        doc = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [
                                make_para("First"),
                                {
                                    "type": "rule"
                                },  # Non-paragraph, should use fallback path
                            ],
                        }
                    ],
                }
            ]
        )
        result = adf_to_markdown(doc)
        assert "First" in result
        assert "---" in result

    def test_media_standalone_with_dimensions_and_attachment(self) -> None:
        """Lines 290, 292, 296: Standalone media with width, height, attachment_url."""
        from atlassian_tools.jira_client.adf_converter import (
            _convert_media,  # noqa: still in jira_client
        )

        node = {
            "type": "media",
            "attrs": {"id": "m1", "type": "file", "width": 100, "height": 50},
        }
        attachments = [
            {"filename": "image (m1).jpg", "content": "https://x.com/att.jpg"}
        ]
        result = _convert_media(node, attachments)
        assert "width: 100" in result
        assert "height: 50" in result
        assert "https://x.com/att.jpg" in result

    def test_markdown_with_empty_lines(self) -> None:
        """Lines 414-415: Empty line handling in markdown parser."""
        result = markdown_to_adf("Para 1\n\n\n\nPara 2")
        assert len(result["content"]) == 2

    def test_parse_inline_empty_text(self) -> None:
        """Line 726: _parse_inline with empty string."""
        from atlassian_tools.shared.adf_markdown_base import (
            parse_inline as _parse_inline,
        )

        result = _parse_inline("")
        assert result == []


# =============================================================================
# User Story 4: Markdown to ADF Tests
# =============================================================================


class TestMarkdownToAdfBasic:
    """T041: Test markdown_to_adf() basic cases."""

    def test_empty_string(self) -> None:
        result = markdown_to_adf("")
        assert result["type"] == "doc" and result["content"] == []

    def test_whitespace_only(self) -> None:
        result = markdown_to_adf("   \n\t  ")
        assert result["content"] == []


class TestMarkdownToAdfParagraphs:
    """T042: Test markdown_to_adf() for paragraphs."""

    def test_single(self) -> None:
        result = markdown_to_adf("Hello world")
        assert result["content"][0]["type"] == "paragraph"

    def test_multiple(self) -> None:
        result = markdown_to_adf("First\n\nSecond")
        assert len(result["content"]) == 2


class TestMarkdownToAdfHeadings:
    """T043: Test markdown_to_adf() for headings."""

    def test_h1(self) -> None:
        assert markdown_to_adf("# H1")["content"][0]["attrs"]["level"] == 1

    def test_h2(self) -> None:
        assert markdown_to_adf("## H2")["content"][0]["attrs"]["level"] == 2

    def test_h3(self) -> None:
        assert markdown_to_adf("### H3")["content"][0]["attrs"]["level"] == 3

    def test_h4(self) -> None:
        assert markdown_to_adf("#### H4")["content"][0]["attrs"]["level"] == 4

    def test_h5(self) -> None:
        assert markdown_to_adf("##### H5")["content"][0]["attrs"]["level"] == 5

    def test_h6(self) -> None:
        assert markdown_to_adf("###### H6")["content"][0]["attrs"]["level"] == 6


class TestMarkdownToAdfCodeBlocks:
    """T044: Test markdown_to_adf() for code blocks."""

    def test_with_language(self) -> None:
        result = markdown_to_adf("```python\ncode\n```")
        assert result["content"][0]["attrs"]["language"] == "python"

    def test_without_language(self) -> None:
        result = markdown_to_adf("```\ncode\n```")
        block = result["content"][0]
        assert block["type"] == "codeBlock"
        assert "attrs" not in block or block.get("attrs", {}).get("language") is None


class TestMarkdownToAdfBulletLists:
    """T045: Test markdown_to_adf() for bullet lists."""

    def test_dash(self) -> None:
        assert markdown_to_adf("- Item")["content"][0]["type"] == "bulletList"

    def test_asterisk(self) -> None:
        assert markdown_to_adf("* Item")["content"][0]["type"] == "bulletList"

    def test_plus(self) -> None:
        assert markdown_to_adf("+ Item")["content"][0]["type"] == "bulletList"


class TestMarkdownToAdfOrderedLists:
    """T046: Test markdown_to_adf() for ordered lists."""

    def test_numbered(self) -> None:
        result = markdown_to_adf("1. First\n2. Second")
        assert result["content"][0]["type"] == "orderedList"

    def test_items_count(self) -> None:
        result = markdown_to_adf("1. A\n2. B\n3. C")
        assert len(result["content"][0]["content"]) == 3


class TestMarkdownToAdfInlineFormatting:
    """T047: Test markdown_to_adf() for inline formatting."""

    def test_bold(self) -> None:
        result = markdown_to_adf("**bold**")
        content = result["content"][0]["content"]
        assert any("strong" in str(n.get("marks", [])) for n in content)

    def test_italic(self) -> None:
        result = markdown_to_adf("*italic*")
        content = result["content"][0]["content"]
        assert any("em" in str(n.get("marks", [])) for n in content)

    def test_inline_code(self) -> None:
        result = markdown_to_adf("`code`")
        content = result["content"][0]["content"]
        assert any("code" in str(n.get("marks", [])) for n in content)


class TestMarkdownToAdfMediaPlaceholder:
    """T048: Test markdown_to_adf() for media placeholders."""

    def test_external_media(self) -> None:
        md = "__JIRA_MEDIA_EXTERNAL__|url=https://x.com/img.jpg|layout=center|__END__"
        result = markdown_to_adf(md)
        assert result["content"][0]["type"] == "mediaSingle"
        assert result["content"][0]["content"][0]["attrs"]["type"] == "external"

    def test_invalid_placeholder(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _parse_media_placeholder

        assert _parse_media_placeholder("not a placeholder") is None

    def test_placeholder_no_url(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _parse_media_placeholder

        result = _parse_media_placeholder(
            "__JIRA_MEDIA_EXTERNAL__|layout=center|__END__"
        )
        assert result is None


class TestRestoreMediaComments:
    """T049: Test _restore_media_comments helper."""

    def test_with_attachment_url(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _restore_media_comments

        md = "<!-- jira-media\nid: abc\nattachment_url: https://x.com/i.jpg\n-->"
        result = _restore_media_comments(md)
        assert "__JIRA_MEDIA_EXTERNAL__" in result and "https://x.com/i.jpg" in result

    def test_with_url(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _restore_media_comments

        md = "<!-- jira-media\nid: e1\nurl: https://cdn.com/p.png\n-->"
        result = _restore_media_comments(md)
        assert "__JIRA_MEDIA_EXTERNAL__" in result and "https://cdn.com/p.png" in result

    def test_no_url(self) -> None:
        from atlassian_tools.jira_client.adf_converter import _restore_media_comments

        md = "<!-- jira-media\nid: no-url\ntype: file\n-->"
        assert "__JIRA_MEDIA_EXTERNAL__" not in _restore_media_comments(md)


class TestParseHeading:
    """T050: Test _parse_heading helper."""

    def test_valid(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_heading as _parse_heading,
        )

        result = _parse_heading("## Test")
        assert result["type"] == "heading" and result["attrs"]["level"] == 2

    def test_no_space(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_heading as _parse_heading,
        )

        assert _parse_heading("#NoSpace") is None

    def test_too_many_hashes(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_heading as _parse_heading,
        )

        assert _parse_heading("####### Seven") is None


class TestParseCodeBlock:
    """T051: Test _parse_code_block helper."""

    def test_with_language(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_code_block as _parse_code_block,
        )

        block, consumed = _parse_code_block(["```python", "code", "```"], 0)
        assert block["attrs"]["language"] == "python" and consumed == 3

    def test_without_language(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_code_block as _parse_code_block,
        )

        block, _ = _parse_code_block(["```", "code", "```"], 0)
        assert "attrs" not in block or block.get("attrs", {}).get("language") is None

    def test_unclosed(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_code_block as _parse_code_block,
        )

        block, consumed = _parse_code_block(["```python", "code"], 0)
        assert block is not None and consumed == 2

    def test_invalid_start(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_code_block as _parse_code_block,
        )

        block, consumed = _parse_code_block(["not code"], 0)
        assert block is None and consumed == 1


class TestCollectParagraphLines:
    """T054: Test _collect_paragraph_lines helper."""

    def test_stops_at_blank(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            collect_paragraph_lines as _collect_paragraph_lines,
        )

        lines, consumed = _collect_paragraph_lines(["L1", "L2", "", "L3"], 0)
        assert len(lines) == 2 and consumed == 3

    def test_stops_at_heading(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            collect_paragraph_lines as _collect_paragraph_lines,
        )

        lines, consumed = _collect_paragraph_lines(["Para", "# H"], 0)
        assert len(lines) == 1 and consumed == 1

    def test_stops_at_code(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            collect_paragraph_lines as _collect_paragraph_lines,
        )

        lines, consumed = _collect_paragraph_lines(["Para", "```py"], 0)
        assert len(lines) == 1 and consumed == 1

    def test_stops_at_bullet(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            collect_paragraph_lines as _collect_paragraph_lines,
        )

        lines, _ = _collect_paragraph_lines(["Para", "- Item"], 0)
        assert len(lines) == 1

    def test_stops_at_ordered(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            collect_paragraph_lines as _collect_paragraph_lines,
        )

        lines, _ = _collect_paragraph_lines(["Para", "1. Item"], 0)
        assert len(lines) == 1


class TestParseInline:
    """T055: Test _parse_inline helper."""

    def test_bold(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_inline as _parse_inline,
        )

        result = _parse_inline("**bold**")
        assert result[0]["marks"][0]["type"] == "strong"

    def test_italic(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_inline as _parse_inline,
        )

        result = _parse_inline("*italic*")
        assert result[0]["marks"][0]["type"] == "em"

    def test_code(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_inline as _parse_inline,
        )

        result = _parse_inline("`code`")
        assert result[0]["marks"][0]["type"] == "code"

    def test_mixed(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_inline as _parse_inline,
        )

        result = _parse_inline("plain **bold** and *italic*")
        assert len(result) >= 3

    def test_plain(self) -> None:
        from atlassian_tools.shared.adf_markdown_base import (
            parse_inline as _parse_inline,
        )

        result = _parse_inline("just text")
        assert len(result) == 1 and "marks" not in result[0]


# =============================================================================
# User Story 5: Round-Trip Fidelity Tests
# =============================================================================


class TestAdfRoundTripParagraphsHeadings:
    """T060: Test round-trip for paragraphs and headings."""

    def test_paragraph(self) -> None:
        original = make_doc([make_para("Test")])
        back = markdown_to_adf(adf_to_markdown(original))
        assert back["content"][0]["type"] == "paragraph"

    def test_heading(self) -> None:
        original = make_doc([make_heading(2, "Title")])
        back = markdown_to_adf(adf_to_markdown(original))
        assert back["content"][0]["type"] == "heading"
        assert back["content"][0]["attrs"]["level"] == 2


class TestAdfRoundTripLists:
    """T061: Test round-trip for lists."""

    def test_bullet(self) -> None:
        original = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {"type": "listItem", "content": [make_para("A")]},
                        {"type": "listItem", "content": [make_para("B")]},
                    ],
                }
            ]
        )
        back = markdown_to_adf(adf_to_markdown(original))
        assert back["content"][0]["type"] == "bulletList"

    def test_ordered(self) -> None:
        original = make_doc(
            [
                {
                    "type": "orderedList",
                    "content": [
                        {"type": "listItem", "content": [make_para("A")]},
                        {"type": "listItem", "content": [make_para("B")]},
                    ],
                }
            ]
        )
        back = markdown_to_adf(adf_to_markdown(original))
        assert back["content"][0]["type"] == "orderedList"


class TestAdfRoundTripCodeBlocks:
    """T062: Test round-trip for code blocks."""

    def test_code_block(self) -> None:
        original = make_doc(
            [
                {
                    "type": "codeBlock",
                    "attrs": {"language": "python"},
                    "content": [{"type": "text", "text": "print('hi')"}],
                }
            ]
        )
        back = markdown_to_adf(adf_to_markdown(original))
        assert back["content"][0]["type"] == "codeBlock"
        assert back["content"][0]["attrs"]["language"] == "python"


class TestAdfRoundTripTextMarks:
    """T063: Test round-trip for text marks."""

    def test_bold(self) -> None:
        original = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "bold", "marks": [{"type": "strong"}]}
                    ],
                }
            ]
        )
        md = adf_to_markdown(original)
        assert "**bold**" in md
        back = markdown_to_adf(md)
        assert any(
            "strong" in str(n.get("marks", [])) for n in back["content"][0]["content"]
        )


class TestAdfRoundTripMedia:
    """T064: Test round-trip for media nodes."""

    def test_media_with_url(self) -> None:
        original = make_doc(
            [
                {
                    "type": "mediaSingle",
                    "content": [
                        {
                            "type": "media",
                            "attrs": {
                                "id": "t1",
                                "type": "external",
                                "url": "https://x.com/i.jpg",
                            },
                        }
                    ],
                }
            ]
        )
        md = adf_to_markdown(original)
        assert "jira-media" in md
        back = markdown_to_adf(md)
        assert back["content"][0]["type"] == "mediaSingle"


# =============================================================================
# User Story 6: Edge Cases and Error Handling
# =============================================================================


class TestAdfEdgeCasesInvalidInput:
    """T069: Test adf_to_markdown() with invalid inputs."""

    def test_none(self) -> None:
        assert adf_to_markdown(None) == ""

    def test_string(self) -> None:
        assert adf_to_markdown("string") == ""

    def test_list(self) -> None:
        assert adf_to_markdown([]) == ""

    def test_missing_content(self) -> None:
        assert adf_to_markdown({"type": "doc"}) == ""


class TestAdfEdgeCasesUnknownNodeTypes:
    """T070: Test graceful fallback for unknown node types."""

    def test_with_text(self) -> None:
        doc = make_doc([{"type": "alien", "content": [{"type": "text", "text": "x"}]}])
        assert "x" in adf_to_markdown(doc)

    def test_completely_unknown(self) -> None:
        doc = make_doc([{"type": "alien", "aliens": [1, 2, 3]}])
        assert adf_to_markdown(doc) == ""


class TestAdfEdgeCasesMissingAttributes:
    """T071: Test nodes with missing attributes."""

    def test_heading_no_level(self) -> None:
        doc = make_doc(
            [
                {
                    "type": "heading",
                    "attrs": {},
                    "content": [{"type": "text", "text": "NoLevel"}],
                }
            ]
        )
        assert "# NoLevel" in adf_to_markdown(doc)

    def test_code_no_attrs(self) -> None:
        doc = make_doc(
            [{"type": "codeBlock", "content": [{"type": "text", "text": "c"}]}]
        )
        result = adf_to_markdown(doc)
        assert "```" in result and "c" in result


class TestAdfEdgeCasesUnicode:
    """T072: Test Unicode content handling."""

    def test_emoji(self) -> None:
        doc = make_doc([make_para("Hello 🎉")])
        assert "🎉" in adf_to_markdown(doc)

    def test_cjk(self) -> None:
        doc = make_doc([make_para("日本語")])
        assert "日本語" in adf_to_markdown(doc)

    def test_rtl(self) -> None:
        doc = make_doc([make_para("مرحبا")])
        assert "مرحبا" in adf_to_markdown(doc)


# =============================================================================
# New Feature Tests: Enhanced Markdown to ADF Parsing
# =============================================================================


class TestMarkdownToAdfHorizontalRule:
    """Test horizontal rule parsing in markdown_to_adf()."""

    def test_dashes(self) -> None:
        result = markdown_to_adf("---")
        assert result["content"][0]["type"] == "rule"

    def test_asterisks(self) -> None:
        result = markdown_to_adf("***")
        assert result["content"][0]["type"] == "rule"

    def test_underscores(self) -> None:
        result = markdown_to_adf("___")
        assert result["content"][0]["type"] == "rule"

    def test_long_dashes(self) -> None:
        result = markdown_to_adf("----------")
        assert result["content"][0]["type"] == "rule"

    def test_between_content(self) -> None:
        result = markdown_to_adf("Above\n\n---\n\nBelow")
        types = [node["type"] for node in result["content"]]
        assert "rule" in types


class TestMarkdownToAdfBlockquote:
    """Test blockquote parsing in markdown_to_adf()."""

    def test_single_line(self) -> None:
        result = markdown_to_adf("> Quote")
        assert result["content"][0]["type"] == "blockquote"

    def test_multi_line(self) -> None:
        result = markdown_to_adf("> Line 1\n> Line 2")
        blockquote = result["content"][0]
        assert blockquote["type"] == "blockquote"

    def test_multi_paragraph(self) -> None:
        result = markdown_to_adf("> Para 1\n>\n> Para 2")
        blockquote = result["content"][0]
        assert blockquote["type"] == "blockquote"
        assert len(blockquote["content"]) == 2

    def test_no_space_after_marker(self) -> None:
        result = markdown_to_adf(">No space")
        assert result["content"][0]["type"] == "blockquote"

    def test_empty_quote_line(self) -> None:
        result = markdown_to_adf(">")
        blockquote = result["content"][0]
        assert blockquote["type"] == "blockquote"


class TestMarkdownToAdfNestedBulletLists:
    """Test nested bullet list parsing in markdown_to_adf()."""

    def test_simple_nested(self) -> None:
        md = "- Parent\n  - Child"
        result = markdown_to_adf(md)
        parent_list = result["content"][0]
        assert parent_list["type"] == "bulletList"
        parent_item = parent_list["content"][0]
        assert len(parent_item["content"]) == 2  # paragraph + nested list
        nested_list = parent_item["content"][1]
        assert nested_list["type"] == "bulletList"

    def test_deep_nesting(self) -> None:
        md = "- L1\n  - L2\n    - L3"
        result = markdown_to_adf(md)
        l1_list = result["content"][0]
        l1_item = l1_list["content"][0]
        l2_list = l1_item["content"][1]
        l2_item = l2_list["content"][0]
        l3_list = l2_item["content"][1]
        assert l3_list["type"] == "bulletList"

    def test_multiple_items_with_nesting(self) -> None:
        md = "- A\n  - A1\n  - A2\n- B"
        result = markdown_to_adf(md)
        parent_list = result["content"][0]
        assert len(parent_list["content"]) == 2  # A and B

    def test_mixed_bullets(self) -> None:
        md = "- Item\n  * Sub1\n  + Sub2"
        result = markdown_to_adf(md)
        parent_list = result["content"][0]
        nested = parent_list["content"][0]["content"][1]
        assert nested["type"] == "bulletList"
        assert len(nested["content"]) == 2


class TestMarkdownToAdfNestedOrderedLists:
    """Test nested ordered list parsing in markdown_to_adf()."""

    def test_simple_nested(self) -> None:
        md = "1. Parent\n  1. Child"
        result = markdown_to_adf(md)
        parent_list = result["content"][0]
        assert parent_list["type"] == "orderedList"
        parent_item = parent_list["content"][0]
        nested_list = parent_item["content"][1]
        assert nested_list["type"] == "orderedList"

    def test_deep_nesting(self) -> None:
        md = "1. L1\n  1. L2\n    1. L3"
        result = markdown_to_adf(md)
        l1_list = result["content"][0]
        l1_item = l1_list["content"][0]
        l2_list = l1_item["content"][1]
        l2_item = l2_list["content"][0]
        l3_list = l2_item["content"][1]
        assert l3_list["type"] == "orderedList"


class TestMarkdownToAdfMixedNestedLists:
    """Test mixed nested lists (bullet in ordered, ordered in bullet)."""

    def test_bullet_in_ordered(self) -> None:
        md = "1. Numbered\n  - Bullet child"
        result = markdown_to_adf(md)
        parent_list = result["content"][0]
        assert parent_list["type"] == "orderedList"
        nested = parent_list["content"][0]["content"][1]
        assert nested["type"] == "bulletList"

    def test_ordered_in_bullet(self) -> None:
        md = "- Bullet\n  1. Numbered child"
        result = markdown_to_adf(md)
        parent_list = result["content"][0]
        assert parent_list["type"] == "bulletList"
        nested = parent_list["content"][0]["content"][1]
        assert nested["type"] == "orderedList"


class TestMarkdownToAdfStrikethrough:
    """Test strikethrough parsing in _parse_inline()."""

    def test_strikethrough(self) -> None:
        result = markdown_to_adf("~~deleted~~")
        content = result["content"][0]["content"]
        assert any(
            n.get("marks", [{}])[0].get("type") == "strike"
            for n in content
            if n.get("marks")
        )

    def test_strikethrough_in_sentence(self) -> None:
        result = markdown_to_adf("This is ~~deleted~~ text")
        content = result["content"][0]["content"]
        texts = [n["text"] for n in content]
        assert "deleted" in texts


class TestMarkdownToAdfLinks:
    """Test link parsing in _parse_inline()."""

    def test_simple_link(self) -> None:
        result = markdown_to_adf("[click here](https://example.com)")
        content = result["content"][0]["content"]
        link_node = content[0]
        assert link_node["text"] == "click here"
        assert link_node["marks"][0]["type"] == "link"
        assert link_node["marks"][0]["attrs"]["href"] == "https://example.com"

    def test_link_in_sentence(self) -> None:
        result = markdown_to_adf("Visit [our site](https://x.com) today")
        content = result["content"][0]["content"]
        texts = [n["text"] for n in content]
        assert "our site" in texts
        assert "Visit " in texts

    def test_multiple_links(self) -> None:
        result = markdown_to_adf("[A](a.com) and [B](b.com)")
        content = result["content"][0]["content"]
        links = [
            n for n in content if n.get("marks") and n["marks"][0]["type"] == "link"
        ]
        assert len(links) == 2


class TestMarkdownToAdfRoundTripNewFeatures:
    """Test round-trip for new features."""

    def test_blockquote_roundtrip(self) -> None:
        original = make_doc(
            [{"type": "blockquote", "content": [make_para("Quoted text")]}]
        )
        md = adf_to_markdown(original)
        assert "> Quoted text" in md
        back = markdown_to_adf(md)
        assert back["content"][0]["type"] == "blockquote"

    def test_rule_roundtrip(self) -> None:
        original = make_doc([{"type": "rule"}])
        md = adf_to_markdown(original)
        assert "---" in md
        back = markdown_to_adf(md)
        assert back["content"][0]["type"] == "rule"

    def test_nested_list_roundtrip(self) -> None:
        original = make_doc(
            [
                {
                    "type": "bulletList",
                    "content": [
                        {
                            "type": "listItem",
                            "content": [
                                make_para("Parent"),
                                {
                                    "type": "bulletList",
                                    "content": [
                                        {
                                            "type": "listItem",
                                            "content": [make_para("Child")],
                                        }
                                    ],
                                },
                            ],
                        }
                    ],
                }
            ]
        )
        md = adf_to_markdown(original)
        back = markdown_to_adf(md)
        # Verify nested structure
        parent_list = back["content"][0]
        parent_item = parent_list["content"][0]
        assert len(parent_item["content"]) == 2

    def test_strikethrough_roundtrip(self) -> None:
        original = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": "deleted",
                            "marks": [{"type": "strike"}],
                        }
                    ],
                }
            ]
        )
        md = adf_to_markdown(original)
        assert "~~deleted~~" in md
        back = markdown_to_adf(md)
        content = back["content"][0]["content"]
        assert any(
            n.get("marks", [{}])[0].get("type") == "strike"
            for n in content
            if n.get("marks")
        )

    def test_link_roundtrip(self) -> None:
        original = make_doc(
            [
                {
                    "type": "paragraph",
                    "content": [
                        {
                            "type": "text",
                            "text": "link",
                            "marks": [
                                {"type": "link", "attrs": {"href": "https://x.com"}}
                            ],
                        }
                    ],
                }
            ]
        )
        md = adf_to_markdown(original)
        assert "[link](https://x.com)" in md
        back = markdown_to_adf(md)
        content = back["content"][0]["content"]
        link_node = content[0]
        assert link_node["marks"][0]["type"] == "link"
        assert link_node["marks"][0]["attrs"]["href"] == "https://x.com"


# =============================================================================
# Table tests
# =============================================================================


def make_table(headers: list[str], rows: list[list[str]]) -> dict[str, Any]:
    """Build a minimal ADF table node."""

    def cell(text: str, cell_type: str) -> dict[str, Any]:
        return {
            "type": cell_type,
            "attrs": {},
            "content": [make_para(text)],
        }

    header_row = {
        "type": "tableRow",
        "content": [cell(h, "tableHeader") for h in headers],
    }
    data_rows = [
        {
            "type": "tableRow",
            "content": [cell(v, "tableCell") for v in row],
        }
        for row in rows
    ]
    return {
        "type": "table",
        "attrs": {"isNumberColumnEnabled": False, "layout": "default"},
        "content": [header_row] + data_rows,
    }


class TestAdfToMarkdownTable:
    """Tests for _convert_table() via adf_to_markdown()."""

    def test_basic_table(self) -> None:
        doc = make_doc([make_table(["A", "B"], [["1", "2"], ["3", "4"]])])
        md = adf_to_markdown(doc)
        assert "| A | B |" in md
        assert "| --- | --- |" in md
        assert "| 1 | 2 |" in md
        assert "| 3 | 4 |" in md

    def test_single_row_header_only(self) -> None:
        """Table with only a header row (no data rows)."""
        doc = make_doc([make_table(["Col"], [])])
        md = adf_to_markdown(doc)
        assert "| Col |" in md
        assert "| --- |" in md

    def test_pipe_in_cell_is_escaped(self) -> None:
        doc = make_doc([make_table(["H"], [["a | b"]])])
        md = adf_to_markdown(doc)
        assert r"a \| b" in md

    def test_empty_table_node(self) -> None:
        """table node with no rows returns empty string."""
        doc = make_doc([{"type": "table", "attrs": {}, "content": []}])
        md = adf_to_markdown(doc)
        assert md.strip() == ""

    def test_table_column_count_from_widest_row(self) -> None:
        """All rows are padded to the widest row's column count."""
        table = {
            "type": "table",
            "attrs": {},
            "content": [
                {
                    "type": "tableRow",
                    "content": [
                        {
                            "type": "tableHeader",
                            "attrs": {},
                            "content": [make_para("A")],
                        },
                        {
                            "type": "tableHeader",
                            "attrs": {},
                            "content": [make_para("B")],
                        },
                        {
                            "type": "tableHeader",
                            "attrs": {},
                            "content": [make_para("C")],
                        },
                    ],
                },
                {
                    "type": "tableRow",
                    "content": [
                        {"type": "tableCell", "attrs": {}, "content": [make_para("1")]},
                    ],
                },
            ],
        }
        md = adf_to_markdown(make_doc([table]))
        # Short row padded — still has 3 separators
        assert md.count("---") == 3

    def test_table_roundtrip(self) -> None:
        """ADF → Markdown → ADF → Markdown produces identical output."""
        original = make_doc(
            [
                make_table(
                    ["Hypothesis", "Status", "Reason"],
                    [
                        ["Time skew", "Ruled Out", "HTTP 200"],
                        ["Device ID conflict", "Ruled Out", "Same machine"],
                    ],
                )
            ]
        )
        md = adf_to_markdown(original)
        back_adf = markdown_to_adf(md)
        md2 = adf_to_markdown(back_adf)
        assert md == md2

    def test_pipe_in_cell_roundtrip(self) -> None:
        """ADF cell with '|' → escaped '\\|' in MD → parsed back as '|'."""
        original = make_doc([make_table(["H"], [["a | b"]])])
        md = adf_to_markdown(original)
        assert r"a \| b" in md
        back_adf = markdown_to_adf(md)
        cell_text = back_adf["content"][0]["content"][  # table
            1
        ]["content"][0]["content"][  # second tableRow (data row)  # tableCell
            0
        ]["content"][0]["text"]  # paragraph  # text node
        assert cell_text == "a | b"

    def test_non_table_pipe_line_preserved(self) -> None:
        """A '|' line without a following separator row becomes a paragraph."""
        md = "before\n| not a table\nafter"
        adf = markdown_to_adf(md)
        result = adf_to_markdown(adf)
        assert "not a table" in result

    def test_paragraph_immediately_before_table(self) -> None:
        """Paragraph followed by table without blank line is split correctly."""
        md = "Some text\n| A | B |\n| --- | --- |\n| 1 | 2 |"
        adf = markdown_to_adf(md)
        types = [n["type"] for n in adf["content"]]
        assert types == ["paragraph", "table"]

    def test_cell_with_hard_break_normalized(self) -> None:
        """hardBreak inside a cell is rendered as <br> to keep GFM row single-line."""
        table_adf = {
            "type": "table",
            "attrs": {},
            "content": [
                {
                    "type": "tableRow",
                    "content": [
                        {
                            "type": "tableHeader",
                            "attrs": {},
                            "content": [make_para("H")],
                        }
                    ],
                },
                {
                    "type": "tableRow",
                    "content": [
                        {
                            "type": "tableCell",
                            "attrs": {},
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [
                                        {"type": "text", "text": "line1"},
                                        {"type": "hardBreak"},
                                        {"type": "text", "text": "line2"},
                                    ],
                                }
                            ],
                        }
                    ],
                },
            ],
        }
        md = adf_to_markdown(make_doc([table_adf]))
        assert "<br>" in md
        # Every non-separator row must be a single line
        data_lines = [
            line
            for line in md.splitlines()
            if line.startswith("|") and "---" not in line
        ]
        assert all("\n" not in line for line in data_lines)

    def test_table_no_tableheader_uses_first_row_as_header(self) -> None:
        """When no tableHeader cell exists, first row is used as header."""
        table = {
            "type": "table",
            "attrs": {},
            "content": [
                {
                    "type": "tableRow",
                    "content": [
                        {"type": "tableCell", "attrs": {}, "content": [make_para("X")]},
                    ],
                },
                {
                    "type": "tableRow",
                    "content": [
                        {"type": "tableCell", "attrs": {}, "content": [make_para("Y")]},
                    ],
                },
            ],
        }
        md = adf_to_markdown(make_doc([table]))
        lines = [line for line in md.splitlines() if line.strip()]
        assert "X" in lines[0]
        assert "---" in lines[1]
        assert "Y" in lines[2]
