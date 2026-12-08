from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE_ROOT = (
    Path(__file__).resolve().parent.parent / "scripts" / "src" / "atlassian_tools"
)
CLI_FILES = [
    PACKAGE_ROOT / "confluence_cli.py",
    PACKAGE_ROOT / "jira_cli.py",
]


def _underscore_imports(source: str) -> list[tuple[int, str, str]]:
    tree = ast.parse(source)
    violations: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        if not module.startswith((".", "atlassian_tools")):
            continue
        for alias in node.names:
            if alias.name.startswith("_") and not alias.name.startswith("__"):
                violations.append((node.lineno, module, alias.name))
    return violations


def _commands_private_calls(source: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    violations: list[tuple[int, str]] = []
    targets = {"commands", "jira_commands"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        if not isinstance(node.value, ast.Name):
            continue
        if node.value.id not in targets:
            continue
        if node.attr.startswith("_") and not node.attr.startswith("__"):
            violations.append((node.lineno, node.attr))
    return violations


def _chained_private_calls(source: str) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    violations: list[tuple[int, str]] = []
    targets = {"commands", "jira_commands"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        outer = node.attr
        if not outer.startswith("_") or outer.startswith("__"):
            continue
        inner = node.value
        if not isinstance(inner, ast.Attribute):
            continue
        root = inner.value
        if not isinstance(root, ast.Name):
            continue
        if root.id not in targets:
            continue
        violations.append((node.lineno, f"{root.id}.{inner.attr}.{outer}"))
    return violations


@pytest.mark.parametrize("cli_file", CLI_FILES, ids=lambda p: p.name)
def test_cli_does_not_import_private_names(cli_file: Path) -> None:
    source = cli_file.read_text(encoding="utf-8")
    violations = _underscore_imports(source)
    assert violations == [], (
        f"{cli_file.name} imports private names: {violations}. "
        "Add a public facade on the Commands class instead."
    )


@pytest.mark.parametrize("cli_file", CLI_FILES, ids=lambda p: p.name)
def test_cli_does_not_call_private_commands_methods(cli_file: Path) -> None:
    source = cli_file.read_text(encoding="utf-8")
    violations = _commands_private_calls(source)
    assert violations == [], (
        f"{cli_file.name} calls private methods on commands: {violations}. "
        "Add a public facade instead."
    )


@pytest.mark.parametrize("cli_file", CLI_FILES, ids=lambda p: p.name)
def test_cli_does_not_punch_through_facade(cli_file: Path) -> None:
    source = cli_file.read_text(encoding="utf-8")
    violations = _chained_private_calls(source)
    assert violations == [], (
        f"{cli_file.name} punches through facade into private APIs: "
        f"{violations}. Promote each into a public method on the "
        f"Commands class instead."
    )
