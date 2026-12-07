"""Tests for confluence_client/converter_adf.py: lossless ADF <-> Markdown.

The contract: for any ADF document, markdown_to_adf(adf_to_markdown(doc))
equals canonical(doc). The tests also pin the Markdown an agent reads and
writes for common features, and the parsing of Markdown agents author.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from atlassian_tools.confluence_client.converter_adf import (
    adf_to_markdown,
    canonical,
    markdown_to_adf,
)

Node = dict[str, Any]


def T(text: str, *marks: Node) -> Node:
    node: Node = {"type": "text", "text": text}
    if marks:
        node["marks"] = list(marks)
    return node


def P(*content: Node) -> Node:
    return {"type": "paragraph", "content": list(content)} if content else {"type": "paragraph"}


def doc(*content: Node) -> Node:
    return {"type": "doc", "version": 1, "content": list(content)}


def cell(kind: str, *content: Node, **attrs: Any) -> Node:
    return {"type": kind, "attrs": {"colspan": 1, "rowspan": 1, **attrs}, "content": list(content)}


def row(*cells: Node) -> Node:
    return {"type": "tableRow", "content": list(cells)}


def li(*content: Node) -> Node:
    return {"type": "listItem", "content": list(content)}


def roundtrip(d: Node) -> Node:
    return markdown_to_adf(adf_to_markdown(d))


UUID = "2168de58-4985-4823-8037-b9a8b7631526"
STRONG = {"type": "strong"}
EM = {"type": "em"}
CODE = {"type": "code"}

CASES: dict[str, list[Node]] = {
    "paragraph": [P(T("plain"))],
    "marks": [P(T("b", STRONG), T(" "), T("i", EM), T(" "), T("c", CODE), T(" "), T("s", {"type": "strike"}))],
    "link": [P(T("site", {"type": "link", "attrs": {"href": "https://example.com/a b?x=1&amp;y=(2)"}}))],
    "link with title": [P(T("t", {"type": "link", "attrs": {"href": "https://e.com", "title": 'say "hi"'}}))],
    "autolink": [P(T("https://e.com/x", {"type": "link", "attrs": {"href": "https://e.com/x"}}))],
    "page link metadata": [
        P(T("p", {"type": "link", "attrs": {"href": "https://x/wiki/p/1", "__confluenceMetadata": {"contentId": "1"}}}))
    ],
    "color, highlight, underline, sub": [
        P(
            T("red", {"type": "textColor", "attrs": {"color": "#ff5630"}}),
            T("hi", {"type": "backgroundColor", "attrs": {"color": "#fedec8"}}),
            T("u", {"type": "underline"}),
            T("2", {"type": "subsup", "attrs": {"type": "sub"}}),
        )
    ],
    "nested marks across nodes": [
        P(T("a ", {"type": "textColor", "attrs": {"color": "#000"}}), T("b", STRONG, {"type": "textColor", "attrs": {"color": "#000"}}))
    ],
    "inline comment": [P(T("Owner: "), T("Alice", {"type": "annotation", "attrs": {"annotationType": "inlineComment", "id": UUID}}))],
    "bold next to punctuation": [P(T("("), T("x", STRONG), T(")y"))],
    "headings": [{"type": "heading", "attrs": {"level": n}, "content": [T(f"H{n}")]} for n in range(1, 7)],
    "empty heading": [P(T("x")), {"type": "heading", "attrs": {"level": 2}}],
    "heading ending in hash": [{"type": "heading", "attrs": {"level": 2}, "content": [T("Use C #")]}],
    "hard break": [P(T("a"), {"type": "hardBreak"}, T("b"))],
    "lists": [
        {"type": "bulletList", "content": [li(P(T("a")), {"type": "bulletList", "content": [li(P(T("a1")))]})]},
        {"type": "orderedList", "attrs": {"order": 3}, "content": [li(P(T("c"))), li(P(T("d")))]},
    ],
    "adjacent lists": [
        {"type": "bulletList", "content": [li(P(T("a")))]},
        {"type": "bulletList", "content": [li(P(T("b")))]},
    ],
    "list item with code and empty item": [
        {"type": "bulletList", "content": [li({"type": "codeBlock", "content": [T("x = 1")]}), li(P())]}
    ],
    "task list": [
        {
            "type": "taskList",
            "content": [
                {"type": "taskItem", "attrs": {"state": "TODO"}, "content": [T("todo")]},
                {"type": "taskList", "content": [{"type": "taskItem", "attrs": {"state": "DONE"}, "content": [T("nested")]}]},
                {"type": "taskItem", "attrs": {"state": "DONE"}},
            ],
        }
    ],
    "decision list": [
        {"type": "decisionList", "content": [{"type": "decisionItem", "attrs": {"state": "DECIDED"}, "content": [T("go")]}]}
    ],
    "code block": [{"type": "codeBlock", "attrs": {"language": "python"}, "content": [T("print(1)\n```\nx\n")]}],
    "code block attrs and breakout": [
        {
            "type": "codeBlock",
            "attrs": {"language": "json", "wrap": True},
            "marks": [{"type": "breakout", "attrs": {"mode": "wide", "width": 1800}}],
            "content": [T("{}")],
        }
    ],
    "blockquote and rule": [{"type": "blockquote", "content": [P(T("q")), P(T("r"))]}, {"type": "rule"}],
    "aligned paragraph": [{"type": "paragraph", "marks": [{"type": "alignment", "attrs": {"align": "center"}}], "content": [T("c")]}],
    "empty paragraph": [P(T("a")), P(), P(T("b"))],
    "pipe table": [
        {
            "type": "table",
            "attrs": {"layout": "default", "width": 760.0},
            "content": [
                row(cell("tableHeader", P(T("A | B")), background="#FFECEB", colwidth=[120.0]), cell("tableHeader", P(T("x", CODE)), colwidth=[200.0])),
                row(cell("tableCell", P(T("1"), {"type": "hardBreak"}, T("2")), colwidth=[120.0]), cell("tableCell", P(), colwidth=[200.0])),
            ],
        }
    ],
    "header column": [
        {
            "type": "table",
            "content": [
                row(cell("tableHeader", P(T("k"))), cell("tableCell", P(T("v")))),
                row(cell("tableHeader", P(T("k2"))), cell("tableCell", P(T("v2")))),
            ],
        }
    ],
    "block table": [
        {
            "type": "table",
            "attrs": {"layout": "full-width"},
            "content": [
                row(cell("tableHeader", P(T("merged")), colspan=2)),
                row(
                    cell("tableCell", P(T("a")), {"type": "bulletList", "content": [li(P(T("x")))]}),
                    cell("tableCell", {"type": "codeBlock", "content": [T("y")]}),
                ),
            ],
        }
    ],
    "status mention date emoji card": [
        P(
            {"type": "status", "attrs": {"text": "DONE", "color": "green", "style": "bold"}},
            T(" "),
            {"type": "mention", "attrs": {"id": "712020:abc", "text": "@Ada", "accessLevel": ""}},
            T(" "),
            {"type": "date", "attrs": {"timestamp": "1796342400000"}},
            {"type": "emoji", "attrs": {"shortName": ":check_mark:", "id": "atlassian-check_mark", "text": ":check_mark:"}},
            {"type": "inlineCard", "attrs": {"url": "https://x.atlassian.net/browse/A-1"}},
        )
    ],
    "paragraph starting with a marker": [P({"type": "mention", "attrs": {"id": "1", "text": "@A"}}, T(" please review"))],
    "inline macro": [
        P(T("see "), {"type": "inlineExtension", "attrs": {"extensionType": "com.atlassian.confluence.macro.core", "extensionKey": "jira", "parameters": {"macroParams": {"key": {"value": "A-1"}}}}})
    ],
    "macro": [{"type": "extension", "attrs": {"extensionType": "com.atlassian.confluence.macro.core", "extensionKey": "toc", "layout": "default", "parameters": {}}}],
    "mermaid macro edited in the editor": [
        {
            "type": "extension",
            "attrs": {
                "extensionType": "com.atlassian.confluence.macro.core",
                "extensionKey": "macro-diagram",
                "layout": "default",
                "parameters": {
                    "macroParams": {
                        "sourceType": {"value": "MacroBody"},
                        "syntax": {"value": "Mermaid"},
                        "darkmode": {"value": "auto"},
                        "__bodyContent": {"value": "graph LR\n  A --> B"},
                    },
                    "macroMetadata": {"schemaVersion": {"value": "1"}, "title": "Diagram"},
                },
            },
        }
    ],
    "panel": [{"type": "panel", "attrs": {"panelType": "custom", "panelColor": "#ECEBEB"}, "content": [P(T("note"))]}],
    "expand and nested expand": [
        {"type": "expand", "attrs": {"title": "A <b> & c"}, "content": [P(T("hidden")), {"type": "nestedExpand", "attrs": {"title": ""}, "content": [P(T("n"))]}]}
    ],
    "layout": [
        {
            "type": "layoutSection",
            "marks": [{"type": "breakout", "attrs": {"mode": "wide", "width": 1800}}],
            "content": [
                {"type": "layoutColumn", "attrs": {"width": 50.0}, "content": [P(T("L"))]},
                {"type": "layoutColumn", "attrs": {"width": 50.0}, "content": [P(T("R"))]},
            ],
        }
    ],
    "bodied macro": [
        {"type": "bodiedExtension", "attrs": {"extensionType": "com.atlassian.confluence.macro.core", "extensionKey": "details", "parameters": {}}, "content": [P(T("x"))]}
    ],
    "images": [
        {
            "type": "mediaSingle",
            "attrs": {"layout": "align-start", "width": 640, "widthType": "pixel"},
            "content": [
                {"type": "media", "attrs": {"type": "file", "id": UUID, "collection": "contentId-1", "alt": "chart [v2]", "width": 640, "height": 360, "__fileName": "chart.png"}},
                {"type": "caption", "content": [T("Figure 1")]},
            ],
        },
        {"type": "mediaSingle", "attrs": {"layout": "center"}, "content": [{"type": "media", "attrs": {"type": "external", "url": "https://e.com/a.png"}}]},
    ],
    "files, cards and unknown nodes": [
        {"type": "mediaGroup", "content": [{"type": "media", "attrs": {"type": "file", "id": UUID, "collection": "c"}}]},
        {"type": "blockCard", "attrs": {"url": "https://e.com"}},
        {"type": "futureNode", "attrs": {"x": "a--b|c"}},
    ],
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_roundtrip_is_lossless(name: str) -> None:
    d = doc(*CASES[name])
    assert roundtrip(d) == canonical(d)


TRICKY_TEXT = [
    "*not bold* _not em_ `not code` [not](link) <b>not html</b> &amp; \\ ~~x~~",
    "# not a heading",
    "- not a list",
    "1. not ordered",
    "> not a quote",
    "---",
    "  leading spaces",
    " nbsp edges ",
    "a | b",
    "<!-- not a marker -->",
    "snake_case_name and _edge_",
    "tab\there",
]


@pytest.mark.parametrize("text", TRICKY_TEXT)
@pytest.mark.parametrize("where", ["paragraph", "heading", "cell", "task"])
def test_literal_text_survives(text: str, where: str) -> None:
    if where == "paragraph":
        node = P(T(text))
    elif where == "heading":
        node = {"type": "heading", "attrs": {"level": 2}, "content": [T(text)]}
    elif where == "cell":
        node = {"type": "table", "content": [row(cell("tableHeader", P(T(text))))]}
    else:
        node = {"type": "taskList", "content": [{"type": "taskItem", "attrs": {"state": "TODO"}, "content": [T(text)]}]}
    d = doc(node)
    assert roundtrip(d) == canonical(d)


# ---- the Markdown an agent reads -------------------------------------------------


def md(*content: Node) -> str:
    return adf_to_markdown(doc(*content))


def test_common_features_read_as_plain_markdown() -> None:
    text = md(
        {"type": "heading", "attrs": {"level": 2}, "content": [T("Plan")]},
        P(T("Ship "), T("v2", STRONG), T(" on "), T("Friday", EM)),
        {"type": "bulletList", "content": [li(P(T("a"))), li(P(T("b")))]},
        {"type": "taskList", "content": [{"type": "taskItem", "attrs": {"state": "DONE"}, "content": [T("done")]}]},
        {"type": "codeBlock", "attrs": {"language": "sh"}, "content": [T("make")]},
    )
    # Two adjacent lists both start with "- ": the empty comment keeps them apart.
    assert text == "## Plan\n\nShip **v2** on *Friday*\n\n- a\n- b\n\n<!-- -->\n\n- [x] done\n\n```sh\nmake\n```\n"


def test_simple_table_is_a_pipe_table() -> None:
    table = {"type": "table", "content": [row(cell("tableHeader", P(T("A")))), row(cell("tableCell", P(T("1"))))]}
    assert md(table) == "| A |\n| --- |\n| 1 |\n"


def test_feature_markers() -> None:
    text = md(
        {"type": "panel", "attrs": {"panelType": "info"}, "content": [P(T("n"))]},
        {"type": "expand", "attrs": {"title": "More"}, "content": [P(T("m"))]},
        P({"type": "status", "attrs": {"text": "DONE", "color": "green"}}),
    )
    assert "<!-- adf-panel: info -->\n\nn\n\n<!-- /adf-panel -->" in text
    assert "<details>\n<summary>More</summary>\n\nm\n\n</details>" in text
    assert '<!-- adf-status: text="DONE" color="green" -->' in text


def test_trailing_spaces_dropped_and_bold_edges_moved() -> None:
    assert md(P(T("Note: ", STRONG), T("text  "))) == "**Note:** text\n"


def test_unknown_node_is_kept_verbatim() -> None:
    node = {"type": "futureNode", "attrs": {"x": 1}}
    text = md(node)
    assert text.startswith("<!-- adf: ")
    assert markdown_to_adf(text)["content"] == [node]


# ---- Markdown an agent writes ------------------------------------------------------


def parse(text: str) -> list[Node]:
    return markdown_to_adf(text)["content"]


def test_authoring_basics() -> None:
    blocks = parse(
        "# Title\n\nSome **bold** and `code`.\n\n- [ ] todo\n- [x] done\n\n"
        "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n```mermaid\ngraph LR\n  A --> B\n```\n"
    )
    assert [b["type"] for b in blocks] == ["heading", "paragraph", "taskList", "table", "extension"]
    assert blocks[2]["content"][1]["attrs"]["state"] == "DONE"
    assert "attrs" not in blocks[3]  # no layout: Confluence default
    assert blocks[4]["attrs"]["extensionKey"] == "macro-diagram"


def test_authoring_panel_details_and_html_tags() -> None:
    blocks = parse(
        "<!-- adf-panel: warning -->\nCareful\n<!-- /adf-panel -->\n\n"
        "<details>\n<summary>More</summary>\n\nHidden\n\n</details>\n\n"
        "a<br>b <u>u</u> H<sub>2</sub>O\n"
    )
    assert blocks[0] == {"type": "panel", "attrs": {"panelType": "warning"}, "content": [P(T("Careful"))]}
    assert blocks[1] == {"type": "expand", "attrs": {"title": "More"}, "content": [P(T("Hidden"))]}
    assert blocks[2]["content"][1] == {"type": "hardBreak"}
    assert {"type": "underline"} in blocks[2]["content"][3]["marks"]
    assert {"type": "subsup", "attrs": {"type": "sub"}} in blocks[2]["content"][5]["marks"]


def test_authoring_inline_markers() -> None:
    (para,) = parse(
        '<!-- adf-mention: id="712020:a" text="@Ada" --> see <!-- adf-status: "DONE" green --> '
        "<!-- adf-date: 1796342400000 --> [https://e.com](https://e.com)<!-- adf-card -->"
    )
    types = [n["type"] for n in para["content"]]
    assert types == ["mention", "text", "status", "text", "date", "text", "inlineCard"]
    assert para["content"][2]["attrs"] == {"text": "DONE", "color": "green"}
    assert para["content"][6]["attrs"] == {"url": "https://e.com"}


def test_authoring_cell_background() -> None:
    (table,) = parse("| <!-- adf-cell-bg: #FFECEB --> **Before** |\n| --- |\n| 1 |\n")
    assert table["content"][0]["content"][0]["attrs"]["background"] == "#FFECEB"
    assert table["content"][0]["content"][0]["content"] == [P(T("Before", STRONG))]


def test_plain_image_is_external() -> None:
    (node,) = parse("![logo](https://e.com/logo.png)")
    assert node["content"][0]["attrs"] == {"type": "external", "url": "https://e.com/logo.png", "alt": "logo"}


def test_markers_from_v2_retrieves_still_parse() -> None:
    blocks = parse(
        '<!-- adf-ext: toc {"macroParams": {}} -->\n\n'
        "![chart](chart.png)\n<!-- adf-media-meta: id=abc collection=contentId-1 fileName=chart.png width=10 height=5 -->\n"
    )
    assert blocks[0]["attrs"]["extensionKey"] == "toc"
    media = blocks[1]["content"][0]["attrs"]
    assert (media["type"], media["id"], media["width"]) == ("file", "abc", 10)


@pytest.mark.parametrize("text", ["Body.\n\n##\n", "#hashtag\nmore\n", "##", "a\n\n<!-- -->\n\n- b\n"])
def test_no_hang_or_crash_on_odd_input(text: str) -> None:
    assert isinstance(parse(text), list)


def test_json_in_markers_is_comment_and_table_safe() -> None:
    node = {"type": "futureNode", "attrs": {"x": "--> | <!--"}}
    table = {"type": "table", "content": [row(cell("tableHeader", P(T("a"), {"type": "inlineExtension", "attrs": {"extensionKey": "k", "parameters": {"v": "a|b--c"}}})))]}
    d = doc(node, table)
    text = adf_to_markdown(d)
    assert "-->" not in text.replace(" -->", "")
    assert roundtrip(d) == canonical(d)


def test_canonical_is_idempotent() -> None:
    for content in CASES.values():
        once = canonical(doc(*content))
        assert canonical(once) == once
        assert json.loads(json.dumps(once)) == once
