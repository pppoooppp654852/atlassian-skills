from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import re
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml
from conftest import SCRIPTS, SKILL_DIR, WRAPPER

DOCS = [SKILL_DIR / "SKILL.md", *sorted((SKILL_DIR / "references").glob("*.md"))]

UNDOCUMENTED: dict[str, str] = {}
CLI_MARKER = "scripts/confluence"

FENCE_RE = re.compile(r"^(`{3,})[^\n]*\n(.*?)^\1[ \t]*$", re.M | re.S)
SPAN_RE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
FLAG_RE = re.compile(r"(?<![\w-])(--?[A-Za-z][\w-]*)")
SYNOPSIS_RE = re.compile(r"<[\w ,.|-]+>|\[\s*[-<]")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _frontmatter(text: str) -> tuple[dict, str]:
    _, fm, body = text.split("---", 2)
    return yaml.safe_load(fm), body


def _get_parser() -> argparse.ArgumentParser:
    from atlassian_tools import confluence_cli

    class _Built(Exception):
        pass

    captured: dict[str, argparse.ArgumentParser] = {}
    original = argparse.ArgumentParser.parse_args

    def grab(self, *args, **kwargs):
        captured["parser"] = self
        raise _Built

    argparse.ArgumentParser.parse_args = grab
    try:
        confluence_cli.main()
    except _Built:
        pass
    finally:
        argparse.ArgumentParser.parse_args = original
    return captured["parser"]


PARSER = _get_parser()
SUBCOMMANDS: dict[str, argparse.ArgumentParser] = next(
    a.choices for a in PARSER._actions if isinstance(a, argparse._SubParsersAction)
)


def _strip_fences(text: str) -> str:
    return FENCE_RE.sub("", text)


def _code_block_commands() -> list[tuple[str, str]]:
    found = []
    for doc in DOCS:
        for _, block in FENCE_RE.findall(_read(doc)):
            for line in block.replace("\\\n", " ").splitlines():
                if CLI_MARKER not in line:
                    continue
                tail = line.split(CLI_MARKER, 1)[1]
                tail = re.split(r"\s(?:\||&&|;|#|2>|>)", tail)[0].strip()
                if not re.search(r"<[^>]+>", tail):
                    found.append((doc.name, tail))
    return found


def _inline_examples() -> list[tuple[str, str]]:
    found = []
    for doc in DOCS:
        for span in SPAN_RE.findall(_strip_fences(_read(doc))):
            span = span.removeprefix("confluence ").strip()
            tokens = span.split()
            if (
                len(tokens) >= 2
                and tokens[0] in SUBCOMMANDS
                and not tokens[1].startswith("-")
                and not SYNOPSIS_RE.search(span)
            ):
                found.append((doc.name, span))
    return found


def _synopsis_flags() -> list[tuple[str, str, str]]:
    found = []
    head_re = re.compile(r"^\s*(?:\*\*([a-z][\w-]*)\*\*|\|\s*`([a-z][\w-]*)`\s*\|)")
    for doc in DOCS:
        for line in _strip_fences(_read(doc)).splitlines():
            m = head_re.match(line)
            if not m:
                continue
            cmd = m.group(1) or m.group(2)
            if cmd not in SUBCOMMANDS:
                continue
            for span in SPAN_RE.findall(line):
                for flag in FLAG_RE.findall(span):
                    found.append((doc.name, cmd, flag))
    return sorted(set(found))


def _mentioned_subcommands() -> set[str]:
    names = set()
    for _, tail in _code_block_commands():
        tokens = shlex.split(tail)
        if tokens[:1] == ["-o"]:
            tokens = tokens[2:]
        if tokens:
            names.add(tokens[0])
    for doc in DOCS:
        text = _strip_fences(_read(doc))
        names |= set(re.findall(r"\*\*([a-z][\w-]*)\*\*", text))
        for span in SPAN_RE.findall(text):
            first = span.removeprefix("confluence ").split()
            if first:
                names.add(first[0])
    return names & set(SUBCOMMANDS)


def _parse(argv: list[str]) -> str | None:
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            PARSER.parse_args(argv)
    except SystemExit as exc:
        if exc.code not in (0, None):
            return err.getvalue().strip().splitlines()[-1]
    return None


def test_frontmatter_follows_agent_skills_spec() -> None:
    meta, _ = _frontmatter(_read(SKILL_DIR / "SKILL.md"))
    assert meta["name"] == SKILL_DIR.name
    assert re.fullmatch(r"[a-z0-9-]{1,64}", meta["name"])
    desc = meta["description"]
    assert desc and len(desc) <= 1024, f"description is {len(desc)} chars"
    assert not re.search(r"<[A-Za-z/][^>]*>", desc), "no XML tags in description"


def test_body_under_500_lines() -> None:
    _, body = _frontmatter(_read(SKILL_DIR / "SKILL.md"))
    assert len(body.splitlines()) < 500


def test_reference_links_resolve_one_level_deep() -> None:
    text = _read(SKILL_DIR / "SKILL.md")
    linked = set(re.findall(r"\]\(references/([^)#\s]+)", text))
    for name in linked:
        assert (SKILL_DIR / "references" / name).is_file(), f"broken link: {name}"
    for ref in DOCS[1:]:
        assert ref.name in linked, f"SKILL.md never links {ref.name}"
        nested = set(re.findall(r"\]\((?!https?:)([^)#\s]+\.md)", _read(ref)))
        assert nested <= linked, f"{ref.name} links past SKILL.md: {nested - linked}"


def test_documented_invocations_match_allowed_tools() -> None:
    meta, _ = _frontmatter(_read(SKILL_DIR / "SKILL.md"))
    patterns = [
        re.escape(t[5:-1]).replace(r"\*", ".*")
        for t in meta.get("allowed-tools", [])
        if t.startswith("Bash(")
    ]
    for doc in DOCS:
        for _, block in FENCE_RE.findall(_read(doc)):
            for line in block.replace("\\\n", " ").splitlines():
                line = line.strip()
                if CLI_MARKER in line:
                    assert any(re.fullmatch(p, line) for p in patterns), line


def test_every_cli_subcommand_is_documented_or_excluded() -> None:
    missing = sorted(set(SUBCOMMANDS) - _mentioned_subcommands() - set(UNDOCUMENTED))
    assert not missing, (
        f"CLI subcommands not mentioned in the docs: {missing}. Document them "
        "or add them to UNDOCUMENTED with a reason."
    )


@pytest.mark.parametrize(
    ("doc", "argv"),
    _code_block_commands() + _inline_examples(),
    ids=lambda v: v if " " in str(v) else None,
)
def test_documented_example_parses(doc: str, argv: str) -> None:
    error = _parse(shlex.split(argv))
    assert error is None, f"{doc}: `{argv}` -> {error}"


@pytest.mark.parametrize(("doc", "cmd", "flag"), _synopsis_flags())
def test_documented_flag_exists(doc: str, cmd: str, flag: str) -> None:
    options = {
        s for a in SUBCOMMANDS[cmd]._actions for s in a.option_strings
    }
    assert flag in options, f"{doc}: `{cmd}` has no {flag} (has {sorted(options)})"


def test_wrapper_runs_the_cli() -> None:
    out = subprocess.run(
        [str(WRAPPER), "--help"], capture_output=True, text=True, timeout=180, check=True
    ).stdout
    assert "retrieve" in out and "update" in out


BUILT_SOURCES = (
    "import hashlib, json, pathlib, atlassian_tools as m; root = pathlib.Path(m.__file__).parent; "
    "print(json.dumps({p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() "
    "for p in sorted(root.rglob('*.py'))}))"
)


def test_uvx_build_runs_the_current_source() -> None:
    root = SCRIPTS / "src" / "atlassian_tools"
    source = {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*.py"))
    }
    built = json.loads(subprocess.run(
        ["uvx", "--from", str(SCRIPTS), "python", "-c", BUILT_SOURCES],
        capture_output=True, text=True, timeout=120, check=True,
    ).stdout)
    stale = sorted(k for k in source.keys() | built.keys() if source.get(k) != built.get(k))
    assert not stale, (
        f"uvx runs an old build of {stale}: bump `version` in {SCRIPTS / 'pyproject.toml'} "
        "so every cached build is replaced"
    )
