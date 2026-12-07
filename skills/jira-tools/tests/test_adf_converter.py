from typing import Any

from atlassian_tools.confluence_client.converter_adf import canonical
from atlassian_tools.jira_client.adf_converter import adf_to_markdown, markdown_to_adf


def _text(value: str, marks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "text", "text": value}
    if marks:
        node["marks"] = marks
    return node


def _para(*inline: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "content": list(inline)}


def _doc(*blocks: dict[str, Any]) -> dict[str, Any]:
    return {"type": "doc", "version": 1, "content": list(blocks)}


def _walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    found = [node]
    for child in node.get("content") or []:
        found.extend(_walk(child))
    return found


def _code(language: str, text: str, **attrs: Any) -> dict[str, Any]:
    return {"type": "codeBlock", "attrs": {"language": language, **attrs}, "content": [_text(text)]}


JIRA_DESCRIPTION = _doc(
    {"type": "heading", "attrs": {"level": 2}, "content": [_text("Steps")]},
    _para(
        _text("Ping "),
        {"type": "mention", "attrs": {"id": "000000:00000000-0000-0000-0000-000000000000", "text": "@Someone"}},
        _text(" status "),
        {"type": "status", "attrs": {"text": "IN REVIEW", "color": "blue", "localId": "s-1"}},
        _text(" due "),
        {"type": "date", "attrs": {"timestamp": "1796342400000"}},
        _text(" "),
        _text("red", [{"type": "textColor", "attrs": {"color": "#ff5630"}}, {"type": "strong"}]),
        _text(" see "),
        {"type": "inlineCard", "attrs": {"url": "https://example.atlassian.net/browse/PROJ-1"}},
    ),
    {
        "type": "mediaSingle",
        "attrs": {"layout": "center", "width": 640, "widthType": "pixel"},
        "content": [
            {
                "type": "media",
                "attrs": {"type": "file", "id": "11111111-2222-3333-4444-555555555555", "collection": "", "width": 1280, "height": 720, "alt": "screenshot.png"},
            }
        ],
    },
    {
        "type": "mediaGroup",
        "content": [{"type": "media", "attrs": {"type": "file", "id": "66666666-7777-8888-9999-000000000000", "collection": ""}}],
    },
    {
        "type": "taskList",
        "attrs": {"localId": "tl-1"},
        "content": [
            {"type": "taskItem", "attrs": {"localId": "ti-1", "state": "TODO"}, "content": [_text("todo")]},
            {"type": "taskItem", "attrs": {"localId": "ti-2", "state": "DONE"}, "content": [_text("done")]},
        ],
    },
    {
        "type": "decisionList",
        "attrs": {"localId": "dl-1"},
        "content": [{"type": "decisionItem", "attrs": {"localId": "di-1", "state": "DECIDED"}, "content": [_text("ship it")]}],
    },
    _code("mermaid", "graph TD; A-->B"),
    _code("python", "print(1)"),
    {"type": "panel", "attrs": {"panelType": "warning"}, "content": [_para(_text("careful"))]},
    {"type": "expand", "attrs": {"title": "Logs"}, "content": [_para(_text("hidden"))]},
    {"type": "blockquote", "content": [_para(_text("quoted"))]},
    {"type": "rule"},
)


def test_jira_description_round_trips() -> None:
    assert canonical(markdown_to_adf(adf_to_markdown(JIRA_DESCRIPTION))) == canonical(JIRA_DESCRIPTION)


def test_every_task_and_decision_node_gets_a_unique_local_id() -> None:
    adf = markdown_to_adf(adf_to_markdown(JIRA_DESCRIPTION) + "\n- [ ] new task\n")

    nodes = [n for n in _walk(adf) if n["type"] in ("taskList", "taskItem", "decisionList", "decisionItem")]
    ids = [n["attrs"]["localId"] for n in nodes]

    assert len(nodes) == 7
    assert all(ids) and len(set(ids)) == len(ids)


def test_mermaid_and_plantuml_fences_stay_code_blocks() -> None:
    markdown = "```mermaid\ngraph TD; A-->B\n```\n\n```plantuml\nA -> B\n```\n\n```mermaid\n\n```\n"
    doc = _doc(_code("mermaid", "graph TD; A-->B"), _code("plantuml", "A -> B"), {"type": "codeBlock", "attrs": {"language": "mermaid"}})

    assert adf_to_markdown(doc) == markdown
    assert markdown_to_adf(markdown) == doc


def test_diagram_code_block_with_extra_attrs_round_trips() -> None:
    doc = _doc(_code("mermaid", "graph TD; A-->B", uniqueId="u-1"))

    assert canonical(markdown_to_adf(adf_to_markdown(doc))) == canonical(doc)


def test_empty_markdown_is_an_empty_doc() -> None:
    assert markdown_to_adf("") == _doc()
