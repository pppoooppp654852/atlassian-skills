"""Lossless conversion between Confluence ADF and editable Markdown.

Markdown is the agent's editing view of a page. Every ADF node either has a
Markdown form or travels inside an HTML-comment marker, so a page survives
retrieve -> edit -> update unchanged except where the agent edited it.

Serialization checks itself: each block is parsed back and compared with the
original, and anything that would not come back identical is written as an
opaque ``<!-- adf: {json} -->`` marker instead. The worst case is less
readable Markdown, never lost content.

Markers (documented for agents in confluence-tools/references/markdown.md):

block   <!-- adf: {node} -->                          any node, verbatim
        <!-- adf-attrs: {"attrs": {}, "marks": []} --> extra attrs/marks of the next block
        <!-- adf-empty-para -->
        <!-- adf-panel: info --> ... <!-- /adf-panel -->
        <details><summary>T</summary> ... </details>  expand (<details nested>: nestedExpand)
        <!-- adf-layout --> <!-- adf-column: 50 --> ... <!-- /adf-layout -->
        <!-- adf-bodied-ext: {attrs} --> ... <!-- /adf-bodied-ext -->
        <!-- adf-table: {attrs} -->                     before a pipe table
        <!-- adf-table-block: {attrs} --> <!-- adf-row --> <!-- adf-th|adf-td: {attrs} -->
            ... <!-- /adf-table-block -->               table whose cells hold blocks
        ![alt](file)<!-- adf-media: {mediaSingle} -->
inline  <!-- adf-mark: {mark} -->text<!-- /adf-mark -->
        <!-- adf-mention: id="..." text="@Name" -->  <!-- adf-status: text="DONE" color="green" -->
        <!-- adf-date: 1796342400000 -->  [url](url)<!-- adf-card -->  <br>
cell    <!-- adf-cell: {attrs} --> or <!-- adf-cell-bg: #hex --> at the start of a pipe-table cell
"""

from __future__ import annotations

import copy
import html
import json
import re
import uuid
from typing import Any
from urllib.parse import unquote as _url_unquote

from markdown_it import MarkdownIt
from markdown_it.token import Token

__all__ = ["adf_to_markdown", "markdown_to_adf", "canonical"]

Node = dict[str, Any]

INLINE_TYPES = frozenset(
    {
        "text",
        "hardBreak",
        "mention",
        "emoji",
        "date",
        "status",
        "inlineCard",
        "inlineExtension",
        "placeholder",
        "mediaInline",
    }
)
_LIST_TYPES = frozenset({"bulletList", "orderedList", "taskList"})
_MARK_RANK = {
    t: i
    for i, t in enumerate(
        [
            "link",
            "em",
            "strong",
            "strike",
            "subsup",
            "underline",
            "textColor",
            "backgroundColor",
            "code",
            "annotation",
        ]
    )
}
_EMPTY_PARA = "<!-- adf-empty-para -->"

_MD = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
# Keep hrefs byte-exact: no percent-encoding, no scheme filtering.
_MD.validateLink = lambda url: True  # type: ignore[method-assign]
_MD.normalizeLink = lambda url: url  # type: ignore[method-assign]
_MD.normalizeLinkText = lambda url: url  # type: ignore[method-assign]


# =============================================================================
# Canonical form
# =============================================================================


def canonical(node: Any) -> Any:
    """Return the form ``markdown_to_adf`` produces for *node*.

    Two nodes with equal canonical forms render identically: attributes
    Confluence fills in and recomputes on every save are dropped (they would
    otherwise show up as changes nobody made), adjacent text with equal marks
    is merged, marks are sorted, defaults are made explicit, and whitespace at
    the edges of bold/italic text moves outside the mark.
    """
    node = copy.deepcopy(node)
    return _canon(node)


# Recomputed by Confluence on save: localIds, link resolution, file metadata.
_SERVER_ATTRS = frozenset({"localId", "__confluenceMetadata", "__fileName", "__fileMimeType", "__fileSize"})


def _canon(node: Any) -> Any:
    if isinstance(node, list):
        return [_canon(n) for n in node]
    if not isinstance(node, dict):
        return node
    t = node.get("type")
    attrs = node.get("attrs")
    if isinstance(attrs, dict):
        attrs = {k: v for k, v in attrs.items() if k not in _SERVER_ATTRS and v is not None}
        if t in ("tableCell", "tableHeader"):
            attrs.setdefault("colspan", 1)
            attrs.setdefault("rowspan", 1)
        if t == "orderedList":
            attrs.setdefault("order", 1)
        if t == "media" and attrs.get("alt") == "":
            del attrs["alt"]
        if t in ("extension", "inlineExtension", "bodiedExtension"):
            params = attrs.get("parameters") or {}
            if isinstance(params.get("macroParams"), dict):
                params["macroParams"].pop("_parentId", None)
            if isinstance(params.get("macroMetadata"), dict):
                params["macroMetadata"].pop("macroId", None)
                params["macroMetadata"].pop("placeholder", None)
        if attrs:
            node["attrs"] = attrs
        else:
            node.pop("attrs", None)
    elif t in ("tableCell", "tableHeader"):
        node["attrs"] = {"colspan": 1, "rowspan": 1}
    elif t == "orderedList":
        node["attrs"] = {"order": 1}
    if "marks" in node:
        marks = [_canon(m) for m in node.get("marks") or []]
        if marks:
            node["marks"] = sorted(marks, key=_mark_key)
        else:
            del node["marks"]
    if "content" in node:
        content = node.get("content")
        if isinstance(content, list):
            content = [_canon(c) for c in content]
            if content and all(c.get("type") in INLINE_TYPES for c in content):
                content = _canon_inline(content)
                if t in ("paragraph", "heading", "taskItem"):
                    content = _strip_trailing_spaces(content)
            if content or t not in ("codeBlock", "paragraph", "heading"):
                node["content"] = content
            else:
                del node["content"]
    if t == "doc":
        node["version"] = 1
    return node


def _mark_key(m: Node) -> tuple[int, str]:
    return (_MARK_RANK.get(m.get("type", ""), 99), json.dumps(m, sort_keys=True))


def _canon_inline(nodes: list[Node]) -> list[Node]:
    split: list[Node] = []
    for n in nodes:
        if n.get("type") == "text" and _edge_ws_movable(n):
            split.extend(_split_edges(n))
        else:
            split.append(n)
    merged: list[Node] = []
    for n in split:
        if n.get("type") == "text":
            if not n.get("text"):
                continue
            prev = merged[-1] if merged else None
            if prev and prev.get("type") == "text" and prev.get("marks") == n.get("marks"):
                prev["text"] += n["text"]
                continue
        merged.append(n)
    return merged


def _strip_trailing_spaces(nodes: list[Node]) -> list[Node]:
    """Trailing plain spaces at the end of a block are invisible; drop them."""
    last = nodes[-1]
    if last.get("type") == "text" and not last.get("marks") and last["text"].endswith(" "):
        text = last["text"].rstrip(" ")
        nodes = nodes[:-1] + ([{**last, "text": text}] if text else [])
    return nodes


def _edge_ws_movable(n: Node) -> bool:
    return any(m.get("type") in ("strong", "em") for m in n.get("marks") or [])


def _split_edges(n: Node) -> list[Node]:
    text = n.get("text", "")
    core = text.strip()
    other = [m for m in n["marks"] if m.get("type") not in ("strong", "em")]

    def piece(s: str, marks: list[Node]) -> Node:
        p = {"type": "text", "text": s}
        if marks:
            p["marks"] = marks
        return p

    if not core:
        return [piece(text, other)]
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]
    out = []
    if lead:
        out.append(piece(lead, other))
    out.append(piece(core, n["marks"]))
    if trail:
        out.append(piece(trail, other))
    return out


# =============================================================================
# ADF -> Markdown
# =============================================================================


def adf_to_markdown(adf: Node) -> str:
    """Convert a Confluence ADF document to lossless editable Markdown."""
    doc = canonical(adf)
    blocks = [b for b in doc.get("content") or [] if isinstance(b, dict)]
    text = _join_blocks(blocks, verify=True)
    return text + "\n" if text else ""


def _join_blocks(nodes: list[Node], verify: bool = True) -> str:
    parts: list[str] = []
    prev: str | None = None
    for n in nodes:
        t = n.get("type", "")
        if prev in _LIST_TYPES and t in _LIST_TYPES:
            parts.append("<!-- -->")  # keeps two adjacent lists from merging
        parts.append(_safe_block(n) if verify else _block(n))
        prev = t
    return "\n\n".join(parts)


def _safe_block(node: Node) -> str:
    """Markdown for *node*, or an opaque marker if it would not round-trip."""
    try:
        md = _block(node)
        if _parse_blocks(md) == [node]:
            return md
    except Exception:  # noqa: BLE001 - any failure means "use the opaque form"
        pass
    return _opaque(node)


def _opaque(node: Node) -> str:
    return f"<!-- adf: {_json(node)} -->"


def _json(obj: Any) -> str:
    """JSON safe inside an HTML comment and a pipe-table row."""
    s = json.dumps(obj, ensure_ascii=False)
    return s.replace("--", "-\\u002d").replace("|", "\\u007c")


_COVERED: dict[str, tuple[str, ...] | None] = {
    "paragraph": (),
    "heading": ("level",),
    "bulletList": (),
    "orderedList": ("order",),
    "taskList": (),
    "listItem": (),
    "codeBlock": ("language",),
    "blockquote": (),
    "rule": (),
    "panel": ("panelType",),
    "expand": ("title",),
    "nestedExpand": ("title",),
    "layoutSection": (),
    "table": None,  # all attrs live in the table marker
    "mediaSingle": None,
    "bodiedExtension": None,
    "extension": ("extensionType", "extensionKey", "parameters"),
}


def _block(node: Node) -> str:
    t = node.get("type", "")
    if t == "extension":
        diagram = _diagram_parts(node)
        if diagram:
            lang, source, rest = diagram
            extra: Node = {}
            attrs = {
                k: v
                for k, v in (node.get("attrs") or {}).items()
                if k not in ("extensionType", "extensionKey", "parameters")
            }
            if rest:
                attrs["parameters"] = rest
            if attrs:
                extra["attrs"] = attrs
            if node.get("marks"):
                extra["marks"] = node["marks"]
            prefix = f"<!-- adf-attrs: {_json(extra)} -->\n" if extra else ""
            fence = "`" * max([3] + [len(r) + 1 for r in re.findall(r"`{3,}", source)])
            return f"{prefix}{fence}{lang}\n{source}\n{fence}"
    handler = _BLOCK_HANDLERS.get(t)
    md = handler(node) if handler else None
    if md is None:
        return _opaque(node)
    return _residual_prefix(node, _COVERED.get(t, ())) + md


def _residual_prefix(node: Node, covered: tuple[str, ...] | None) -> str:
    extra: Node = {}
    if covered is not None:
        attrs = {k: v for k, v in (node.get("attrs") or {}).items() if k not in covered}
        if attrs:
            extra["attrs"] = attrs
    if node.get("marks"):
        extra["marks"] = node["marks"]
    return f"<!-- adf-attrs: {_json(extra)} -->\n" if extra else ""


# ---- block handlers -----------------------------------------------------------


def _paragraph(node: Node) -> str | None:
    content = node.get("content") or []
    if not content:
        return _EMPTY_PARA
    return _inline(content, "para")


def _heading(node: Node) -> str | None:
    level = (node.get("attrs") or {}).get("level")
    if not isinstance(level, int) or not 1 <= level <= 6:
        return None
    text = _inline(node.get("content") or [], "heading")
    return "#" * level + (" " + text if text else "")


def _list(node: Node) -> str | None:
    items = node.get("content") or []
    if not items or any(i.get("type") != "listItem" for i in items):
        return None
    if node["type"] == "orderedList":
        start = (node.get("attrs") or {}).get("order", 1)
        if not isinstance(start, int) or not 0 <= start < 10**9:
            return None
        markers = [f"{start + k}." for k in range(len(items))]
    else:
        markers = ["-"] * len(items)
    return "\n".join(_item(m, i.get("content") or []) for m, i in zip(markers, items))


def _item(marker: str, children: list[Node]) -> str:
    if children == [{"type": "paragraph"}] or not children:
        return marker
    parts = [_block(c) for c in children]
    lines = "\n\n".join(parts).split("\n")
    pad = " " * (len(marker) + 1)
    if "\n" not in parts[0]:
        head, rest = f"{marker} {lines[0]}", lines[1:]
    else:
        head, rest = marker, lines
    return "\n".join([head] + [pad + ln if ln else "" for ln in rest])


def _task_list(node: Node) -> str | None:
    out: list[str] = []
    for child in node.get("content") or []:
        if child.get("type") == "taskItem":
            attrs = child.get("attrs") or {}
            state = attrs.get("state")
            if set(attrs) - {"state"} or state not in ("TODO", "DONE"):
                return None
            box = "[x]" if state == "DONE" else "[ ]"
            text = _inline(child.get("content") or [], "task")
            out.append(f"- {box} {text}" if text else f"- {box}")
        elif child.get("type") == "taskList" and out:
            nested = _task_list(child)
            if nested is None:
                return None
            out[-1] += "\n" + "\n".join("  " + ln for ln in nested.split("\n"))
        else:
            return None
    return "\n".join(out) if out else None


def _code_block(node: Node) -> str | None:
    content = node.get("content") or []
    if any(c.get("type") != "text" or c.get("marks") for c in content):
        return None
    lang = (node.get("attrs") or {}).get("language")
    if lang is not None and (not isinstance(lang, str) or not re.fullmatch(r"[^\s`]+", lang)):
        return None
    text = "".join(c.get("text", "") for c in content)
    runs = re.findall(r"`{3,}", text)
    fence = "`" * max([3] + [len(r) + 1 for r in runs])
    body = f"{text}\n" if text else ""
    return f"{fence}{lang or ''}\n{body}{fence}"


def _blockquote(node: Node) -> str | None:
    inner = _join_blocks(node.get("content") or [], verify=False)
    return "\n".join("> " + ln if ln else ">" for ln in inner.split("\n"))


def _rule(node: Node) -> str | None:
    return "---"


def _panel(node: Node) -> str | None:
    ptype = (node.get("attrs") or {}).get("panelType")
    if not isinstance(ptype, str) or not re.fullmatch(r"\w+", ptype):
        return None
    inner = _join_blocks(node.get("content") or [])
    body = f"\n\n{inner}" if inner else ""
    return f"<!-- adf-panel: {ptype} -->{body}\n\n<!-- /adf-panel -->"


def _expand(node: Node) -> str | None:
    attrs = node.get("attrs") or {}
    title = attrs.get("title")
    if title is not None and (not isinstance(title, str) or "\n" in title):
        return None
    tag = "<details>" if node["type"] == "expand" else "<details nested>"
    summary = f"\n<summary>{html.escape(title, quote=False)}</summary>" if title is not None else ""
    inner = _join_blocks(node.get("content") or [])
    body = f"\n\n{inner}" if inner else ""
    return f"{tag}{summary}{body}\n\n</details>"


def _layout(node: Node) -> str | None:
    cols = []
    for col in node.get("content") or []:
        attrs = col.get("attrs") or {}
        if col.get("type") != "layoutColumn" or set(attrs) - {"width"} or col.get("marks"):
            return None
        head = f"<!-- adf-column: {_json(attrs['width'])} -->" if "width" in attrs else "<!-- adf-column -->"
        inner = _join_blocks(col.get("content") or [])
        cols.append(head + (f"\n\n{inner}" if inner else ""))
    if not cols:
        return None
    return "<!-- adf-layout -->\n\n" + "\n\n".join(cols) + "\n\n<!-- /adf-layout -->"


def _bodied_ext(node: Node) -> str | None:
    inner = _join_blocks(node.get("content") or [])
    body = f"\n\n{inner}" if inner else ""
    return f"<!-- adf-bodied-ext: {_json(node.get('attrs') or {})} -->{body}\n\n<!-- /adf-bodied-ext -->"


_MERMAID_META = {"schemaVersion": {"value": "1"}, "title": "Diagram"}
_DIAGRAMS = {"Mermaid": "mermaid", "PlantUML": "plantuml"}
_DIAGRAM_SYNTAX = {v: k for k, v in _DIAGRAMS.items()}


def _diagram_parts(node: Node) -> tuple[str, str, Node] | None:
    """(fence language, source, other parameters) of a diagram macro."""
    attrs = node.get("attrs") or {}
    params = attrs.get("parameters") or {}
    macro = params.get("macroParams") or {}
    source = (macro.get("__bodyContent") or {}).get("value")
    syntax = (macro.get("syntax") or {}).get("value")
    if (
        attrs.get("extensionKey") != "macro-diagram"
        or attrs.get("extensionType") != "com.atlassian.confluence.macro.core"
        or syntax not in _DIAGRAMS
        or macro.get("sourceType") != {"value": "MacroBody"}
        or not isinstance(source, str)
        or not isinstance(macro.get("syntax"), dict)
        or set(macro["syntax"]) != {"value"}
    ):
        return None
    rest = copy.deepcopy(params)
    for key in ("__bodyContent", "syntax", "sourceType"):
        rest["macroParams"].pop(key, None)
    if not rest["macroParams"]:
        del rest["macroParams"]
    if rest.get("macroMetadata") == _MERMAID_META:
        del rest["macroMetadata"]
    return _DIAGRAMS[syntax], source, rest


def _media_single(node: Node) -> str | None:
    content = node.get("content") or []
    if not content or content[0].get("type") != "media":
        return None
    media = content[0].get("attrs") or {}
    alt = media.get("alt", "")
    if not isinstance(alt, str) or "\n" in alt:
        return None
    # The marker identifies an attachment; the visible ref is a fixed word.
    ref = media.get("url", "") if media.get("type") == "external" else "attachment"
    if not isinstance(ref, str):
        return None
    image = f"![{_escape_label(alt)}]({_dest(ref)})"
    if (
        len(content) == 1
        and node.get("attrs") == {"layout": "center"}
        and media.get("type") == "external"
        and set(media) <= {"type", "url", "alt"}
        and not content[0].get("marks")
    ):
        return image
    meta = copy.deepcopy(node)
    meta["content"][0].get("attrs", {}).pop("alt", None)
    return f"{image}<!-- adf-media: {_json(meta)} -->"


def _table(node: Node) -> str | None:
    rows = node.get("content") or []
    if not rows or any(r.get("type") != "tableRow" or r.get("attrs") or r.get("marks") for r in rows):
        return None
    grid = [r.get("content") or [] for r in rows]
    if any(c.get("type") not in ("tableCell", "tableHeader") or c.get("marks") for row in grid for c in row):
        return None
    meta = dict(node.get("attrs") or {})
    single = all(
        (c.get("attrs") or {}).get("colspan", 1) == 1 and (c.get("attrs") or {}).get("rowspan", 1) == 1
        for row in grid
        for c in row
    )
    rect = single and len({len(row) for row in grid}) == 1 and len(grid[0]) > 0
    hoisted: list[Any] = []
    if rect:
        for j in range(len(grid[0])):
            vals = [(row[j].get("attrs") or {}).get("colwidth") for row in grid]
            hoisted.append(vals[0] if vals[0] is not None and all(v == vals[0] for v in vals) else None)
        if any(v is not None for v in hoisted):
            meta["colwidths"] = hoisted
    simple = rect and all(_simple_cell(c) for row in grid for c in row)

    def cell_attrs(cell: Node, j: int, default_type: str) -> Node:
        attrs = {
            k: v
            for k, v in (cell.get("attrs") or {}).items()
            if not (k in ("colspan", "rowspan") and v == 1)
            and not (k == "colwidth" and hoisted and j < len(hoisted) and hoisted[j] is not None)
        }
        if cell["type"] != default_type:
            attrs["type"] = cell["type"]
        return attrs

    if simple:
        lines = [f"<!-- adf-table: {_json(meta)} -->"] if meta else []
        for r, row in enumerate(grid):
            cells = []
            for j, cell in enumerate(row):
                ca = cell_attrs(cell, j, "tableHeader" if r == 0 else "tableCell")
                text = _inline(cell["content"][0].get("content") or [], "cell")
                cells.append(_cell_marker(ca) + text)
            lines.append("| " + " | ".join(cells) + " |")
            if r == 0:
                lines.append("|" + " --- |" * len(row))
        return "\n".join(lines)

    parts = [f"<!-- adf-table-block: {_json(meta)} -->" if meta else "<!-- adf-table-block -->"]
    for row in grid:
        parts.append("<!-- adf-row -->")
        for j, cell in enumerate(row):
            header = cell["type"] == "tableHeader"
            ca = cell_attrs(cell, j, cell["type"])
            name = "adf-th" if header else "adf-td"
            marker = f"<!-- {name}: {_json(ca)} -->" if ca else f"<!-- {name} -->"
            inner = _join_blocks(cell.get("content") or [])
            parts.append(marker + (f"\n{inner}" if inner else ""))
    parts.append("<!-- /adf-table-block -->")
    return "\n\n".join(parts)


def _simple_cell(cell: Node) -> bool:
    content = cell.get("content") or []
    return (
        len(content) == 1
        and content[0].get("type") == "paragraph"
        and not content[0].get("attrs")
        and not content[0].get("marks")
    )


def _cell_marker(attrs: Node) -> str:
    if not attrs:
        return ""
    bg = attrs.get("background")
    if set(attrs) == {"background"} and isinstance(bg, str) and re.fullmatch(r"#[0-9A-Fa-f]{3,8}", bg):
        return f"<!-- adf-cell-bg: {bg} --> "
    return f"<!-- adf-cell: {_json(attrs)} --> "


_BLOCK_HANDLERS = {
    "paragraph": _paragraph,
    "heading": _heading,
    "bulletList": _list,
    "orderedList": _list,
    "taskList": _task_list,
    "codeBlock": _code_block,
    "blockquote": _blockquote,
    "rule": _rule,
    "panel": _panel,
    "expand": _expand,
    "nestedExpand": _expand,
    "layoutSection": _layout,
    "bodiedExtension": _bodied_ext,
    "mediaSingle": _media_single,
    "table": _table,
}


# ---- inline -------------------------------------------------------------------

# Outer to inner. Comment-wrapped marks go outside so the Markdown ones nest
# tightly around the text.
_LAYERS = [
    "annotation",
    "__other__",
    "textColor",
    "backgroundColor",
    "underline",
    "subsup",
    "link",
    "strike",
    "strong",
    "em",
]
_NATIVE = {"link", "strike", "strong", "em", "code"}


def _inline(nodes: list[Node], ctx: str) -> str:
    """Markdown for inline content; ctx is para, heading, cell or task."""
    s = _edges(_render(nodes, _LAYERS, ctx, native=True), ctx)
    if _verify_inline(s, nodes, ctx):
        return s
    s = _edges(_render(nodes, _LAYERS, ctx, native=False), ctx)
    if _verify_inline(s, nodes, ctx):
        return s
    return "".join(_opaque_inline(n) for n in nodes)


def _opaque_inline(node: Node) -> str:
    return f"<!-- adf: {_json(node)} -->"


def _verify_inline(s: str, nodes: list[Node], ctx: str) -> bool:
    try:
        got = _parse_inline_ctx(s, ctx)
    except Exception:  # noqa: BLE001
        return False
    return got == _canon_inline(copy.deepcopy(nodes))


def _parse_inline_ctx(s: str, ctx: str) -> list[Node] | None:
    if ctx == "cell":
        blocks = _parse_blocks(f"| {s} |\n| --- |")
        if len(blocks) != 1 or blocks[0].get("type") != "table":
            return None
        cell = blocks[0]["content"][0]["content"][0]
        if cell.get("attrs") != {"colspan": 1, "rowspan": 1}:
            return None
        para = cell["content"][0]
    elif ctx == "heading":
        blocks = _parse_blocks("# " + s)
        if len(blocks) != 1 or blocks[0].get("type") != "heading":
            return None
        para = blocks[0]
    elif ctx == "task":
        blocks = _parse_blocks("- [ ] " + s if s else "- [ ]")
        if len(blocks) != 1 or blocks[0].get("type") != "taskList":
            return None
        para = blocks[0]["content"][0]
    else:
        blocks = _parse_blocks(s)
        if len(blocks) != 1 or blocks[0].get("type") != "paragraph":
            return None
        para = blocks[0]
    return para.get("content") or []


def _render(nodes: list[Node], layers: list[str], ctx: str, native: bool) -> str:
    if not layers:
        return "".join(_atom(n, ctx) for n in nodes)
    layer, rest = layers[0], layers[1:]
    out = []
    for key, run in _runs(nodes, layer):
        if layer == "link" and len(key) == 1 and _autolinkable(run, key[0], ctx):
            out.append(f"<{key[0]['attrs']['href']}>")
            continue
        inner = _render(run, rest, ctx, native)
        out.append(_wrap(key, inner, native) if key else inner)
    return "".join(out)


_AUTOLINK_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]{1,31}:[^\s<>\\`*_\[\]]*")


def _autolinkable(run: list[Node], link: Node, ctx: str) -> bool:
    """`<url>` instead of `[url](url)` when the link text is the URL itself."""
    href = (link.get("attrs") or {}).get("href")
    return (
        len(run) == 1
        and run[0].get("type") == "text"
        and set(link.get("attrs") or {}) == {"href"}
        and run[0].get("text") == href
        and [m.get("type") for m in run[0].get("marks") or []] == ["link"]
        and isinstance(href, str)
        and _AUTOLINK_RE.fullmatch(href) is not None
        and not (ctx == "cell" and "|" in href)
    )


def _layer_marks(node: Node, layer: str) -> tuple[Node, ...]:
    marks = node.get("marks") or []
    if layer == "__other__":
        picked = [m for m in marks if m.get("type") not in _LAYERS and m.get("type") != "code"]
    else:
        picked = [m for m in marks if m.get("type") == layer]
    return tuple(picked)


def _runs(nodes: list[Node], layer: str) -> list[tuple[tuple[Node, ...], list[Node]]]:
    runs: list[tuple[tuple[Node, ...], list[Node]]] = []
    for n in nodes:
        key = _layer_marks(n, layer)
        if runs and runs[-1][0] == key:
            runs[-1][1].append(n)
        else:
            runs.append((key, [n]))
    return runs


def _wrap(marks: tuple[Node, ...], inner: str, native: bool) -> str:
    for m in marks:
        t, attrs = m.get("type"), m.get("attrs")
        if native and t == "strong" and not attrs:
            inner = f"**{inner}**"
        elif native and t == "em" and not attrs:
            inner = f"*{inner}*"
        elif native and t == "strike" and not attrs:
            inner = f"~~{inner}~~"
        elif t == "link" and isinstance(attrs, dict) and set(attrs) <= {"href", "title"} and "href" in attrs:
            title = attrs.get("title")
            t_part = ' "' + title.replace("\\", "\\\\").replace('"', '\\"') + '"' if title else ""
            inner = f"[{inner}]({_dest(attrs['href'])}{t_part})"
        else:
            inner = f"<!-- adf-mark: {_json(m)} -->{inner}<!-- /adf-mark -->"
    return inner


def _atom(node: Node, ctx: str) -> str:
    t = node.get("type")
    attrs = node.get("attrs") or {}
    if t == "text":
        text = node.get("text", "")
        if any(m.get("type") == "code" for m in node.get("marks") or []):
            return _code_span(text, ctx)
        return _escape(text, ctx)
    if t == "hardBreak" and not attrs:
        return "<br>"
    if t in _KV_TYPES and attrs and all(isinstance(v, str) for v in attrs.values()):
        return f"<!-- adf-{t}: {_kv(attrs)} -->"
    if t == "date" and set(attrs) == {"timestamp"} and re.fullmatch(r"\d+", str(attrs["timestamp"])):
        if isinstance(attrs["timestamp"], str):
            return f"<!-- adf-date: {attrs['timestamp']} -->"
    if t == "inlineCard" and set(attrs) == {"url"} and isinstance(attrs["url"], str):
        url = attrs["url"]
        if _AUTOLINK_RE.fullmatch(url) and not (ctx == "cell" and "|" in url):
            return f"<{url}><!-- adf-card -->"
        return f"[{_escape(url, ctx)}]({_dest(url)})<!-- adf-card -->"
    bare = {k: v for k, v in node.items() if k != "marks"}
    return _opaque_inline(bare)


_KV_TYPES = ("mention", "status", "emoji", "placeholder")


def _kv(attrs: Node) -> str:
    return " ".join(f"{k}={_json(v)}" for k, v in attrs.items())


def _escape(text: str, ctx: str) -> str:
    out = []
    n = len(text)
    for i, ch in enumerate(text):
        if ch in "\\`*[]":
            out.append("\\" + ch)
        elif ch == "_":
            prev = text[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < n else ""
            out.append("_" if prev.isalnum() and nxt.isalnum() else "\\_")
        elif ch == "<" and i + 1 < n and (text[i + 1].isalpha() or text[i + 1] in "/!?"):
            out.append("\\<")
        elif ch == "&" and re.match(r"&(#\d+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);", text[i:]):
            out.append("\\&")
        elif ch == "~" and ((i + 1 < n and text[i + 1] == "~") or (i and text[i - 1] == "~")):
            out.append("\\~")
        elif ch == "|" and ctx == "cell":
            out.append("\\|")
        elif ch == "\n":
            out.append("&#10;")
        elif ch == "\r":
            out.append("&#13;")
        elif ch == "\t":
            out.append("&#9;")
        else:
            out.append(ch)
    return "".join(out)


def _edges(s: str, ctx: str) -> str:
    """Protect whitespace Markdown would trim and line starts it would parse."""
    lead = len(s) - len(s.lstrip())
    if lead == len(s):
        return _entities(s)
    trail = len(s) - len(s.rstrip())
    core = s[lead : len(s) - trail]
    if ctx == "para" and not lead:
        if core[0] in "#>+-=":
            core = "\\" + core
        else:
            m = re.match(r"(\d{1,9})([.)])", core)
            if m:
                core = m.group(1) + "\\" + core[len(m.group(1)) :]
    if ctx == "heading" and re.search(r"(^|\s)#+$", core):
        core = core[: core.rfind("#")] + "\\#"
    return _entities(s[:lead]) + core + _entities(s[len(s) - trail :] if trail else "")


def _entities(s: str) -> str:
    return "".join(f"&#{ord(ch)};" for ch in s)


def _code_span(text: str, ctx: str) -> str:
    if ctx == "cell":
        text = text.replace("|", "\\|")
    runs = re.findall(r"`+", text)
    fence = "`" * (max(len(r) for r in runs) + 1 if runs else 1)
    pad = ""
    if text.startswith("`") or text.endswith("`") or (text.startswith(" ") and text.endswith(" ") and text.strip(" ")):
        pad = " "
    return f"{fence}{pad}{text}{pad}{fence}"


def _escape_label(text: str) -> str:
    return re.sub(r"([\\\[\]])", r"\\\1", text)


def _dest(url: str) -> str:
    u = url.replace("\\", "\\\\")
    u = re.sub(r"&(?=#?[A-Za-z0-9]+;)", r"\\&", u)
    if u and not re.search(r"[\s<>()]", u):
        return u
    return "<" + u.replace("<", "\\<").replace(">", "\\>") + ">"


# =============================================================================
# Markdown -> ADF
# =============================================================================


def markdown_to_adf(markdown: str) -> Node:
    """Convert Markdown (with adf markers) to a Confluence ADF document."""
    return {"type": "doc", "version": 1, "content": _parse_blocks(markdown or "")}


def _parse_blocks(markdown: str) -> list[Node]:
    tokens = _MD.parse(markdown)
    blocks, _ = _Parser(tokens).blocks(0, len(tokens))
    return [_canon(b) for b in blocks]


_MARKER_RE = re.compile(r"<!--\s*(/?)([a-z][a-z0-9-]*)(?::\s*(.*?))?\s*-->", re.S)
_INLINE_MARKERS = {"adf-mark", "adf-mention", "adf-status", "adf-emoji", "adf-placeholder", "adf-date", "adf-card"}
_INLINE_TAG_RE = re.compile(r"<(br\s*/?|/?u|/?sub|/?sup)>", re.I)


def _marker(text: str) -> tuple[bool, str, str] | None:
    m = _MARKER_RE.match(text.strip())
    if not m:
        return None
    return m.group(1) == "/", m.group(2), (m.group(3) or "").strip()


def _loads(payload: str) -> Any:
    return json.loads(payload) if payload else {}


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.t = tokens
        self.match: dict[int, int] = {}
        stack: list[int] = []
        for i, tok in enumerate(tokens):
            if tok.nesting == 1:
                stack.append(i)
            elif tok.nesting == -1 and stack:
                self.match[stack.pop()] = i
        self.pending_table: Node | None = None

    # ---- block sequence

    def blocks(self, i: int, end: int, stop: Any = None) -> tuple[list[Node], int]:
        out: list[Node] = []
        pending: Node | None = None

        def add(nodes: list[Node]) -> None:
            nonlocal pending
            if nodes and pending:
                first = nodes[0]
                attrs = dict(pending.get("attrs") or {})
                if first.get("type") == "extension" and isinstance(attrs.get("parameters"), dict):
                    params = first["attrs"]["parameters"]
                    for key, val in attrs.pop("parameters").items():
                        if isinstance(val, dict) and isinstance(params.get(key), dict):
                            params[key].update(val)
                        else:
                            params[key] = val
                if attrs:
                    first.setdefault("attrs", {}).update(attrs)
                if pending.get("marks"):
                    first["marks"] = pending["marks"]
                pending = None
            out.extend(nodes)

        while i < end:
            tok = self.t[i]
            if tok.type == "html_block":
                mk = _marker(tok.content)
                if stop and stop(mk, tok):
                    return out, i
                if mk and mk[1] == "adf-attrs" and not mk[0]:
                    pending = _loads(mk[2])
                    i += 1
                    continue
                nodes, i = self.html_block(i, end, out)
                add(nodes)
                continue
            if tok.nesting == 1:
                j = self.match[i]
                add(self.container(i, j))
                i = j + 1
                continue
            add(self.leaf(tok))
            i += 1
        return out, i

    def leaf(self, tok: Token) -> list[Node]:
        if tok.type == "fence":
            info = tok.info.strip()
            text = tok.content[:-1] if tok.content.endswith("\n") else tok.content
            if info in _DIAGRAM_SYNTAX:
                return [_diagram(text, _DIAGRAM_SYNTAX[info])]
            node: Node = {"type": "codeBlock"}
            if info:
                node["attrs"] = {"language": info}
            if text:
                node["content"] = [{"type": "text", "text": text}]
            return [node]
        if tok.type == "code_block":
            text = tok.content[:-1] if tok.content.endswith("\n") else tok.content
            return [{"type": "codeBlock", "content": [{"type": "text", "text": text}]} if text else {"type": "codeBlock"}]
        if tok.type == "hr":
            return [{"type": "rule"}]
        if tok.type == "inline":
            return _paragraphs(self.inline(tok.children or []))
        return []

    def container(self, i: int, j: int) -> list[Node]:
        tok = self.t[i]
        ty = tok.type
        if ty == "paragraph_open":
            return _paragraphs(self.inline(self.t[i + 1].children or []))
        if ty == "heading_open":
            node: Node = {"type": "heading", "attrs": {"level": int(tok.tag[1])}}
            content = [n for n in self.inline(self.t[i + 1].children or []) if n.get("type") != "__image__"]
            if content:
                node["content"] = content
            return [node]
        if ty == "bullet_list_open":
            return [self.bullet_list(i, j)]
        if ty == "ordered_list_open":
            start = tok.attrGet("start")
            items = self.items(i, j)
            return [{"type": "orderedList", "attrs": {"order": int(start) if start is not None else 1}, "content": items}]
        if ty == "blockquote_open":
            children, _ = self.blocks(i + 1, j)
            return [{"type": "blockquote", "content": children}]
        if ty == "table_open":
            return [self.gfm_table(i, j)]
        children, _ = self.blocks(i + 1, j)
        return children

    def items(self, i: int, j: int) -> list[Node]:
        items = []
        k = i + 1
        while k < j:
            if self.t[k].type == "list_item_open":
                e = self.match[k]
                children, _ = self.blocks(k + 1, e)
                items.append({"type": "listItem", "content": children or [{"type": "paragraph"}]})
                k = e + 1
            else:
                k += 1
        return items

    def bullet_list(self, i: int, j: int) -> Node:
        tasks = self.task_items(i, j)
        if tasks is not None:
            return {"type": "taskList", "content": tasks}
        return {"type": "bulletList", "content": self.items(i, j)}

    def task_items(self, i: int, j: int) -> list[Node] | None:
        """Items of a `- [ ]` / `- [x]` list, or None if any item isn't one."""
        out: list[Node] = []
        k = i + 1
        while k < j:
            if self.t[k].type != "list_item_open":
                k += 1
                continue
            e = self.match[k]
            p = k + 1
            if self.t[p].type != "paragraph_open":
                return None
            inline = self.t[p + 1]
            m = re.match(r"\[([ xX])\](?: |$)", inline.content)
            if not m:
                return None
            item: Node = {"type": "taskItem", "attrs": {"state": "TODO" if m.group(1) == " " else "DONE"}}
            content = self.inline(inline.children or [])
            content = _strip_prefix(content, len(m.group(0)))
            if content:
                item["content"] = content
            out.append(item)
            after = self.match[p] + 1
            while after < e:
                if self.t[after].type != "bullet_list_open":
                    return None
                nested = self.task_items(after, self.match[after])
                if nested is None:
                    return None
                out.append({"type": "taskList", "content": nested})
                after = self.match[after] + 1
            k = e + 1
        return out if out else None

    def gfm_table(self, i: int, j: int) -> Node:
        meta = dict(self.pending_table or {})
        self.pending_table = None
        colwidths = meta.pop("colwidths", None)
        rows: list[Node] = []
        cells: list[Node] = []
        col = 0
        for k in range(i, j):
            tok = self.t[k]
            if tok.type == "tr_open":
                cells, col = [], 0
            elif tok.type == "tr_close":
                rows.append({"type": "tableRow", "content": cells})
            elif tok.type in ("th_open", "td_open"):
                children = list(self.t[k + 1].children or [])
                attrs = _take_cell_marker(children)
                ctype = attrs.pop("type", "tableHeader" if tok.type == "th_open" else "tableCell")
                cell_attrs = {"colspan": 1, "rowspan": 1, **attrs}
                if colwidths and col < len(colwidths) and colwidths[col] is not None:
                    cell_attrs.setdefault("colwidth", colwidths[col])
                para: Node = {"type": "paragraph"}
                content = [n for n in self.inline(children) if n.get("type") != "__image__"]
                if content:
                    para["content"] = content
                cells.append({"type": ctype, "attrs": cell_attrs, "content": [para]})
                col += 1
        node: Node = {"type": "table", "content": rows}
        if meta:
            node["attrs"] = meta
        return node

    # ---- html blocks and markers

    def html_block(self, i: int, end: int, out: list[Node]) -> tuple[list[Node], int]:
        tok = self.t[i]
        text = tok.content.strip()
        mk = _marker(text)
        if mk:
            closing, name, payload = mk
            whole = _MARKER_RE.match(text)
            rest = text[whole.end() :] if whole else ""
            if not closing and (name in _INLINE_MARKERS or (name == "adf" and _inline_payload(payload))):
                return self.inline_html_block(i, end)
            if rest.strip():
                return self.inline_html_block(i, end)
            if closing or name == "":
                return [], i + 1
            if name == "adf":
                return [_loads(payload)], i + 1
            if name == "adf-empty-para":
                return [{"type": "paragraph"}], i + 1
            if name == "adf-table":
                self.pending_table = _loads(payload)
                return [], i + 1
            if name == "adf-table-block":
                return self.block_table(i, end, _loads(payload))
            if name == "adf-panel":
                ptype, _, extra = payload.partition(" ")
                children, k = self.blocks(i + 1, end, _closer("adf-panel"))
                node = {"type": "panel", "attrs": {"panelType": ptype or "info", **(_loads(extra) if extra else {})}, "content": children}
                return [node], k + 1
            if name == "adf-bodied-ext":
                children, k = self.blocks(i + 1, end, _closer("adf-bodied-ext"))
                return [{"type": "bodiedExtension", "attrs": _loads(payload), "content": children}], k + 1
            if name == "adf-layout":
                return self.layout(i, end)
            if name == "adf-ext":
                return [_legacy_ext(payload)], i + 1
            if name == "adf-media-meta":
                if out and out[-1].get("type") == "mediaSingle":
                    _apply_legacy_media_meta(out[-1], payload)
                return [], i + 1
            return [], i + 1
        if re.fullmatch(r"<!--.*?-->", text, re.S):
            return [], i + 1  # plain comment, e.g. the separator between two lists
        details = re.match(r"<details(\s+nested)?\s*>", text, re.I)
        if details:
            return self.details(i, end, text, bool(details.group(1)))
        if re.fullmatch(r"</details\s*>", text, re.I):
            return [], i + 1
        if _INLINE_TAG_RE.match(text):
            return self.inline_html_block(i, end)
        return [{"type": "paragraph", "content": [{"type": "text", "text": text}]}] if text else [], i + 1

    def inline_html_block(self, i: int, end: int) -> tuple[list[Node], int]:
        """A paragraph whose first line markdown-it took for raw HTML."""
        tok = self.t[i]
        src = tok.content.rstrip("\n")
        k = i + 1
        if k < end and self.t[k].type == "paragraph_open" and tok.map and self.t[k].map and self.t[k].map[0] == tok.map[1]:
            src += "\n" + self.t[k + 1].content
            k = self.match[k] + 1
        inline = _MD.parseInline(src)[0].children or []
        return _paragraphs(self.inline(inline)), k

    def details(self, i: int, end: int, text: str, nested: bool) -> tuple[list[Node], int]:
        node: Node = {"type": "nestedExpand" if nested else "expand"}
        m = re.search(r"<summary>(.*?)</summary>", text, re.S | re.I)
        if m:
            node["attrs"] = {"title": html.unescape(m.group(1).strip("\n"))}
        tail = text[m.end() :] if m else re.sub(r"^<details[^>]*>", "", text, flags=re.I)
        closed = re.search(r"</details\s*>\s*$", tail, re.I)
        if closed:
            tail = tail[: closed.start()]
        content = _parse_blocks(tail) if tail.strip() else []
        if closed:
            node["content"] = content
            return [node], i + 1
        children, k = self.blocks(i + 1, end, lambda mk, tok: re.fullmatch(r"</details\s*>", tok.content.strip(), re.I) is not None)
        node["content"] = content + children
        return [node], k + 1

    def layout(self, i: int, end: int) -> tuple[list[Node], int]:
        cols: list[Node] = []
        k = i + 1
        stop = lambda mk, tok: bool(mk) and mk[1] in ("adf-column", "adf-layout") and (mk[0] or mk[1] == "adf-column")  # noqa: E731
        while k < end:
            mk = _marker(self.t[k].content) if self.t[k].type == "html_block" else None
            if mk and mk[0] and mk[1] == "adf-layout":
                return [{"type": "layoutSection", "content": cols}], k + 1
            if mk and mk[1] == "adf-column" and not mk[0]:
                col: Node = {"type": "layoutColumn"}
                if mk[2]:
                    col["attrs"] = {"width": _loads(mk[2])}
                children, k = self.blocks(k + 1, end, stop)
                col["content"] = children
                cols.append(col)
                continue
            k += 1
        return [{"type": "layoutSection", "content": cols}], k

    def block_table(self, i: int, end: int, meta: Node) -> tuple[list[Node], int]:
        meta = dict(meta)
        colwidths = meta.pop("colwidths", None)
        rows: list[Node] = []
        k = i + 1
        stop = lambda mk, tok: bool(mk) and mk[1] in ("adf-row", "adf-th", "adf-td", "adf-table-block")  # noqa: E731
        while k < end:
            mk = _marker(self.t[k].content) if self.t[k].type == "html_block" else None
            if mk and mk[0] and mk[1] == "adf-table-block":
                k += 1
                break
            if mk and mk[1] == "adf-row":
                rows.append({"type": "tableRow", "content": []})
                k += 1
                continue
            if mk and mk[1] in ("adf-th", "adf-td"):
                attrs = _loads(mk[2])
                ctype = attrs.pop("type", "tableHeader" if mk[1] == "adf-th" else "tableCell")
                if not rows:
                    rows.append({"type": "tableRow", "content": []})
                col = len(rows[-1]["content"])
                cell_attrs = {"colspan": 1, "rowspan": 1, **attrs}
                if colwidths and col < len(colwidths) and colwidths[col] is not None:
                    cell_attrs.setdefault("colwidth", colwidths[col])
                children, k = self.blocks(k + 1, end, stop)
                rows[-1]["content"].append({"type": ctype, "attrs": cell_attrs, "content": children})
                continue
            k += 1
        node: Node = {"type": "table", "content": rows}
        if meta:
            node["attrs"] = meta
        return [node], k

    # ---- inline

    def inline(self, children: list[Token]) -> list[Node]:
        out: list[Node] = []
        stack: list[Node] = []
        tag_stack: list[str] = []
        last_link: tuple[int, int, str] | None = None
        link_starts: list[int] = []

        def text(s: str, extra: list[Node] | None = None) -> None:
            if not s:
                return
            node: Node = {"type": "text", "text": s}
            marks = copy.deepcopy(stack) + (extra or [])
            if marks:
                node["marks"] = marks
            out.append(node)

        def node_with_marks(node: Node) -> Node:
            marks = list(node.get("marks") or []) + copy.deepcopy(stack)
            if marks:
                node["marks"] = marks
            return node

        def pop(kind: str) -> None:
            for idx in range(len(stack) - 1, -1, -1):
                if tag_stack[idx] == kind:
                    del stack[idx]
                    del tag_stack[idx]
                    return

        for tok in children:
            ty = tok.type
            if ty == "text":
                text(tok.content)
            elif ty == "softbreak":
                if not (out and out[-1].get("type") == "hardBreak"):
                    text(" ")
            elif ty == "hardbreak":
                out.append({"type": "hardBreak"})
            elif ty == "code_inline":
                text(tok.content, [{"type": "code"}])
            elif ty in ("strong_open", "em_open", "s_open"):
                kind = {"strong_open": "strong", "em_open": "em", "s_open": "strike"}[ty]
                stack.append({"type": kind})
                tag_stack.append(kind)
            elif ty in ("strong_close", "em_close", "s_close"):
                pop({"strong_close": "strong", "em_close": "em", "s_close": "strike"}[ty])
            elif ty == "link_open":
                attrs: Node = {"href": tok.attrGet("href") or ""}
                if tok.attrGet("title"):
                    attrs["title"] = tok.attrGet("title")
                stack.append({"type": "link", "attrs": attrs})
                tag_stack.append("link")
                link_starts.append(len(out))
            elif ty == "link_close":
                href = ""
                for idx in range(len(stack) - 1, -1, -1):
                    if tag_stack[idx] == "link":
                        href = stack[idx]["attrs"]["href"]
                        break
                pop("link")
                start = link_starts.pop() if link_starts else len(out)
                last_link = (start, len(out), href)
            elif ty == "image":
                alt = "".join(c.content for c in tok.children or []) if tok.children else tok.content
                out.append({"type": "__image__", "src": tok.attrGet("src") or "", "alt": alt})
            elif ty == "html_inline":
                raw = tok.content
                mk = _marker(raw)
                if mk:
                    closing, name, payload = mk
                    if name == "adf-mark":
                        if closing:
                            pop("adf-mark")
                        else:
                            stack.append(_loads(payload))
                            tag_stack.append("adf-mark")
                    elif name == "adf-card" and last_link and last_link[1] == len(out):
                        start = last_link[0]
                        card = node_with_marks({"type": "inlineCard", "attrs": {"url": last_link[2]}})
                        del out[start:]
                        out.append(card)
                        last_link = None
                    elif name[4:] in _KV_TYPES:
                        out.append(node_with_marks({"type": name[4:], "attrs": _parse_kv(name, payload)}))
                    elif name == "adf-date":
                        ts = payload.strip()
                        if ts.startswith("timestamp="):
                            ts = json.loads(ts.split("=", 1)[1])
                        out.append(node_with_marks({"type": "date", "attrs": {"timestamp": str(ts)}}))
                    elif name == "adf":
                        out.append(node_with_marks(_loads(payload)))
                    elif name == "adf-media" and out and out[-1].get("type") == "__image__":
                        out[-1]["meta"] = _loads(payload)
                    elif name == "adf-media-meta" and out and out[-1].get("type") == "__image__":
                        out[-1]["legacy_meta"] = payload
                    continue
                tag = _INLINE_TAG_RE.fullmatch(raw.strip())
                if tag:
                    name = tag.group(1).lower().replace(" ", "")
                    if name.startswith("br"):
                        out.append({"type": "hardBreak"})
                    elif name in ("u", "sub", "sup"):
                        stack.append({"type": "underline"} if name == "u" else {"type": "subsup", "attrs": {"type": name}})
                        tag_stack.append(name)
                    else:
                        pop(name[1:])
                    continue
                text(raw)
        return out


def _closer(name: str) -> Any:
    return lambda mk, tok: bool(mk) and mk[0] and mk[1] == name


def _inline_payload(payload: str) -> bool:
    try:
        return json.loads(payload).get("type") in INLINE_TYPES
    except (ValueError, AttributeError):
        return False


def _parse_kv(name: str, payload: str) -> Node:
    if name == "adf-status" and payload.startswith('"') and not re.match(r'^"[^"]*"\s*=', payload):
        legacy = re.match(r'^"((?:[^"\\]|\\.)*)"\s+(\S+)', payload)
        if legacy and "=" not in legacy.group(0):
            return {"text": legacy.group(1), "color": legacy.group(2)}
    attrs = {}
    for m in re.finditer(r'(\w+)=("(?:[^"\\]|\\.)*")', payload):
        attrs[m.group(1)] = json.loads(m.group(2))
    return attrs


def _take_cell_marker(children: list[Token]) -> Node:
    """Pop a leading adf-cell / adf-cell-bg marker off a pipe-table cell."""
    if not children or children[0].type != "html_inline":
        return {}
    mk = _marker(children[0].content)
    if not mk or mk[0] or mk[1] not in ("adf-cell", "adf-cell-bg"):
        return {}
    children.pop(0)
    if children and children[0].type == "text":
        children[0].content = children[0].content.lstrip(" ")
        if not children[0].content:
            children.pop(0)
    if mk[1] == "adf-cell-bg":
        return {"background": mk[2]}
    return dict(_loads(mk[2]))


def _strip_prefix(nodes: list[Node], n: int) -> list[Node]:
    """Drop the first n characters of text (the `[ ] ` of a task item)."""
    out = list(nodes)
    while n and out and out[0].get("type") == "text":
        t = out[0]["text"]
        if len(t) <= n:
            n -= len(t)
            out.pop(0)
        else:
            out[0] = {**out[0], "text": t[n:]}
            n = 0
    return out


def _paragraphs(inline: list[Node]) -> list[Node]:
    """A paragraph's inline nodes as blocks: images become mediaSingle."""
    if not any(n.get("type") == "__image__" for n in inline):
        para: Node = {"type": "paragraph"}
        if inline:
            para["content"] = inline
        return [para]
    blocks: list[Node] = []
    cur: list[Node] = []

    def flush() -> None:
        if any(not (n.get("type") == "text" and not n["text"].strip()) for n in cur):
            blocks.append({"type": "paragraph", "content": list(cur)})
        cur.clear()

    for n in inline:
        if n.get("type") == "__image__":
            flush()
            blocks.append(_image_node(n))
        else:
            cur.append(n)
    flush()
    return blocks


def _image_node(img: Node) -> Node:
    if img.get("meta"):
        node = copy.deepcopy(img["meta"])
        content = node.get("content") or [{"type": "media", "attrs": {}}]
        media_attrs = content[0].setdefault("attrs", {})
        if img["alt"]:
            media_attrs["alt"] = img["alt"]
        node["content"] = content
        return node
    node = {
        "type": "mediaSingle",
        "attrs": {"layout": "center"},
        "content": [{"type": "media", "attrs": {"type": "external", "url": img["src"]}}],
    }
    if img["alt"]:
        node["content"][0]["attrs"]["alt"] = img["alt"]
    if img.get("legacy_meta"):
        _apply_legacy_media_meta(node, img["legacy_meta"])
    return node


def _diagram(source: str, syntax: str) -> Node:
    return {
        "type": "extension",
        "attrs": {
            "extensionType": "com.atlassian.confluence.macro.core",
            "extensionKey": "macro-diagram",
            "parameters": {
                "macroParams": {
                    "sourceType": {"value": "MacroBody"},
                    "syntax": {"value": syntax},
                    "__bodyContent": {"value": source},
                },
                "macroMetadata": {"macroId": {"value": str(uuid.uuid4())}, **copy.deepcopy(_MERMAID_META)},
            },
        },
    }


# ---- markers written by earlier versions of this tool ---------------------------


def _legacy_ext(payload: str) -> Node:
    """``<!-- adf-ext: key {params} -->`` from v2.x retrieves."""
    key, _, params = payload.partition(" ")
    attrs: Node = {"extensionType": "com.atlassian.confluence.macro.core", "extensionKey": key}
    if params.strip():
        try:
            attrs["parameters"] = json.loads(params)
        except ValueError:
            pass
    return {"type": "extension", "attrs": attrs}


def _apply_legacy_media_meta(node: Node, payload: str) -> None:
    """``<!-- adf-media-meta: id=... collection=... -->`` from v2.x retrieves."""
    params = {}
    for token in payload.split():
        if "=" in token:
            k, v = token.split("=", 1)
            params[k] = _url_unquote(v)
    media = node["content"][0].setdefault("attrs", {})
    media.pop("url", None)
    media["type"] = params.get("type", "file")
    for src, dst in (("id", "id"), ("collection", "collection"), ("fileName", "__fileName")):
        if params.get(src):
            media[dst] = params[src]
    for src, dst in (("width", "width"), ("height", "height")):
        if params.get(src, "").isdigit():
            media[dst] = int(params[src])
    attrs = node.setdefault("attrs", {})
    attrs["layout"] = params.get("layout", "center")
    if params.get("parentWidth", "").isdigit():
        attrs["width"] = int(params["parentWidth"])
    if params.get("parentWidthType"):
        attrs["widthType"] = params["parentWidthType"]
