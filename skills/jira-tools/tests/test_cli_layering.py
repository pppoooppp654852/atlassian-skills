"""Layering checks for atlassian_tools CLI modules.

CLI layers (confluence_cli.py, jira_cli.py) should only call into the
public surface of ConfluenceCommands / JiraCommands. These tests catch
regressions where someone re-introduces a dependency on underscore-
prefixed ("private") module-level names or instance methods.

Allowed exceptions:
- Importing `pathlib.Path as _Path` inside a function body is a stylistic
  alias, not a layer violation. We only inspect top-level `from X import
  _name` and direct `commands._method()` attribute access.
- `getattr(args, "...")` and other stdlib private access (e.g. `_thread`)
  are not relevant here; the scan is scoped to atlassian_tools imports
  and method access on a local `commands` / `jira_commands` variable.
"""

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
    """Return (lineno, module, name) triples for `from <atlassian_tools...>
    import _foo` at module level (excluding dunder names)."""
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
    """Return (lineno, attr) for `commands._foo(...)` or `jira_commands._foo(...)`
    style accesses."""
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
    """Return (lineno, chain) for two-step attribute chains that end in
    a private name, e.g. `commands.client._request(...)` or
    `commands.storage._load_index(...)`. These are worse than plain
    `commands._foo` because they punch through the facade into the
    collaborator's private API.
    """
    tree = ast.parse(source)
    violations: list[tuple[int, str]] = []
    targets = {"commands", "jira_commands"}
    for node in ast.walk(tree):
        # Match: Attribute( value = Attribute( value = Name, attr = X ), attr = Y )
        # where the outer `attr` starts with '_' (non-dunder).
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
    """Catch `commands.client._request(...)` / `commands.storage._xxx(...)`
    patterns where the CLI reaches through the Commands facade into a
    collaborator's private API. The fix is always the same: add a
    public method on Commands that owns the workflow."""
    source = cli_file.read_text(encoding="utf-8")
    violations = _chained_private_calls(source)
    assert violations == [], (
        f"{cli_file.name} punches through facade into private APIs: "
        f"{violations}. Promote each into a public method on the "
        f"Commands class instead."
    )
