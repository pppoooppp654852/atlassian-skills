from __future__ import annotations

import ast
import io
import re
import subprocess
import tokenize
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GENERATED = {"uv.lock"}
COMMENTED_CONFIG = {".toml", ".ini", ".cfg", ".sh", ".yml", ".yaml"}


def tracked_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    return [ROOT / line for line in out.splitlines() if (ROOT / line).is_file()]


FILES = tracked_files()
PYTHON = [p for p in FILES if p.suffix == ".py"]


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name


def has_shebang(path: Path) -> bool:
    with path.open("rb") as f:
        return f.read(2) == b"#!"


def commented_config() -> list[Path]:
    return [
        p for p in FILES
        if p.name not in GENERATED
        and (p.suffix in COMMENTED_CONFIG or p.name == ".gitignore" or (not p.suffix and has_shebang(p)))
    ]


def python_comments(path: Path) -> list[str]:
    src = path.read_text(encoding="utf-8")
    found = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type != tokenize.COMMENT:
            continue
        if tok.start == (1, 0) and tok.string.startswith("#!"):
            continue
        found.append(f"{rel(path)}:{tok.start[0]}: {tok.string}")
    return found


def python_string_statements(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        f"{rel(path)}:{node.lineno}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    ]


def config_comments(path: Path) -> list[str]:
    found = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if n == 1 and line.startswith("#!"):
            continue
        if re.match(r"\s*[#;]", line):
            found.append(f"{rel(path)}:{n}: {line.strip()}")
    return found


def test_scans_python_and_config_files() -> None:
    assert len(PYTHON) > 50
    assert {"pytest.ini", "pyproject.toml", ".gitignore", "confluence"} <= {p.name for p in commented_config()}


@pytest.mark.parametrize("path", PYTHON, ids=rel)
def test_python_has_no_comments(path: Path) -> None:
    assert python_comments(path) == []


@pytest.mark.parametrize("path", PYTHON, ids=rel)
def test_python_has_no_docstrings_or_string_comments(path: Path) -> None:
    assert python_string_statements(path) == []


@pytest.mark.parametrize("path", commented_config(), ids=rel)
def test_config_and_scripts_have_no_comments(path: Path) -> None:
    assert config_comments(path) == []


BYPASSES = [
    (re.compile(r"\bpytest\.mark\.skip\b"), "unconditional skip"),
    (re.compile(r"\bxfail\((?![^)]*strict=True)"), "xfail without strict=True"),
    (re.compile(r"--no-verify\b"), "skipped git hooks"),
    (re.compile(r"--deselect\b|--ignore(=|\s)"), "deselected tests"),
    (re.compile(r"pragma: no cover|noqa|type: ?ignore"), "suppressed check"),
]


@pytest.mark.parametrize("path", [p for p in FILES if p.suffix in {".py", ".toml", ".ini"}], ids=rel)
def test_no_check_is_bypassed(path: Path) -> None:
    if path == Path(__file__).resolve():
        return
    text = path.read_text(encoding="utf-8")
    found = [
        f"{rel(path)}:{text.count(chr(10), 0, m.start()) + 1}: {why}"
        for pattern, why in BYPASSES
        for m in pattern.finditer(text)
    ]
    assert found == []


def coverage_floor() -> int:
    config = tomllib.loads((ROOT / "skills/jira-tools/pyproject.toml").read_text(encoding="utf-8"))
    return config["tool"]["coverage"]["report"]["fail_under"]


def test_coverage_floor_is_not_lowered() -> None:
    assert coverage_floor() >= 81


def test_detectors_flag_what_they_forbid(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text('#!/usr/bin/env python3\n"""doc"""\nx = 1  # note\n\n\ndef f():\n    "s"\n')
    assert python_comments(sample) == ["sample.py:3: # note"]
    assert python_string_statements(sample) == ["sample.py:2", "sample.py:7"]
    ini = tmp_path / "x.ini"
    ini.write_text("[a]\n# c\n; d\nk = v\n")
    assert config_comments(ini) == ["x.ini:2: # c", "x.ini:3: ; d"]
    flagged = [why for pattern, why in BYPASSES for text in (
        "@pytest.mark.skip(reason='x')", "pytest.mark.xfail(raises=E)", "git commit --no-verify",
        "pytest --deselect a", "x = 1  # noqa",
    ) if pattern.search(text)]
    assert flagged == ["unconditional skip", "xfail without strict=True", "skipped git hooks", "deselected tests", "suppressed check"]
    assert not any(pattern.search("pytest.mark.skipif(x, reason='y')") for pattern, _ in BYPASSES)
    assert not any(pattern.search("pytest.mark.xfail(strict=True)") for pattern, _ in BYPASSES)
