import uuid
from typing import Any

from ..confluence_client import converter_adf

_NEEDS_LOCAL_ID = frozenset({"taskList", "taskItem", "decisionList", "decisionItem"})


def adf_to_markdown(adf: dict[str, Any]) -> str:
    return converter_adf.adf_to_markdown(_map(adf, _code_to_diagram))


def markdown_to_adf(markdown: str) -> dict[str, Any]:
    return _map(converter_adf.markdown_to_adf(markdown), _to_jira)


def _map(node: dict[str, Any], fn: Any) -> dict[str, Any]:
    node = fn(node)
    if isinstance(node.get("content"), list):
        node = {**node, "content": [_map(c, fn) for c in node["content"]]}
    return node


def _code_to_diagram(node: dict[str, Any]) -> dict[str, Any]:
    attrs = node.get("attrs") or {}
    if node.get("type") != "codeBlock" or set(attrs) != {"language"}:
        return node
    syntax = converter_adf._DIAGRAM_SYNTAX.get(attrs["language"])
    if syntax is None:
        return node
    return converter_adf._diagram("".join(c.get("text", "") for c in node.get("content") or []), syntax)


def _to_jira(node: dict[str, Any]) -> dict[str, Any]:
    if node.get("type") in _NEEDS_LOCAL_ID:
        return {**node, "attrs": {**(node.get("attrs") or {}), "localId": str(uuid.uuid4())}}
    parts = converter_adf._diagram_parts(node) if node.get("type") == "extension" else None
    if parts is None:
        return node
    language, source, _ = parts
    code: dict[str, Any] = {"type": "codeBlock", "attrs": {"language": language}}
    if source:
        code["content"] = [{"type": "text", "text": source}]
    return code
