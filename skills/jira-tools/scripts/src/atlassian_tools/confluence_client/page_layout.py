from typing import Any


def apply_table_layout(
    adf: dict[str, Any],
    layout: str = "full-width",
    colwidths: list[int] | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    for node in adf.get("content", []):
        if node.get("type") == "table":
            if "attrs" not in node:
                node["attrs"] = {}
            if overwrite or "layout" not in node["attrs"]:
                node["attrs"]["layout"] = layout

            if colwidths:
                rows = node.get("content", [])
                if rows:
                    first_row = rows[0]
                    col_count = len(first_row.get("content", []))
                    if col_count == len(colwidths):
                        node["attrs"]["colwidths"] = colwidths

    return adf


