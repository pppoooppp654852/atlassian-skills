from __future__ import annotations

import ast
import inspect
from types import ModuleType
from typing import Any, get_args

import pytest
from atlassian_tools import confluence_cli
from atlassian_tools.confluence_client import image_upload, svg_files


def _tree(module: ModuleType) -> ast.AST:
    return ast.parse(inspect.getsource(module))


def _written_statuses(module: ModuleType) -> set[str]:
    return {
        value.value
        for node in ast.walk(_tree(module))
        if isinstance(node, ast.Dict)
        for key, value in zip(node.keys, node.values)
        if isinstance(key, ast.Constant) and key.value == "status" and isinstance(value, ast.Constant)
    }


def _reads_status(node: ast.AST) -> bool:
    return any(
        isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant) and n.slice.value == "status"
        or isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
        and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "status"
        for n in ast.walk(node)
    )


def _status_combined_with_flags(tree: ast.AST) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.BoolOp)
        and any(_reads_status(v) for v in node.values)
        and not all(_reads_status(v) for v in node.values)
    ]


@pytest.mark.parametrize(
    "module, union",
    [(image_upload, image_upload.ImageUploadStatus), (svg_files, svg_files.SvgUploadStatus)],
    ids=["image", "svg"],
)
def test_upload_results_use_only_their_status_union(module: ModuleType, union: Any) -> None:
    assert _written_statuses(module) == set(get_args(union))


def test_blocking_image_statuses_belong_to_the_union() -> None:
    assert image_upload.BLOCKING_STATUSES < set(get_args(image_upload.ImageUploadStatus))


@pytest.mark.parametrize("module", [confluence_cli, svg_files, image_upload], ids=lambda m: m.__name__)
def test_upload_outcome_is_read_from_status_alone(module: ModuleType) -> None:
    assert _status_combined_with_flags(_tree(module)) == []


def test_flag_detector_flags_status_and_flag() -> None:
    sample = ast.parse(
        'a = u["status"] == "uploaded" and u.get("new_id")\n'
        'b = u.get("status") == "uploaded" and ok\n'
        'c = u["status"] in ("x", "y")\n'
        'd = u["status"] == "x" or u["status"] == "y"\n'
    )
    assert _status_combined_with_flags(sample) == [1, 2]
