"""
Tests for storage path resolution

Tests the resolve_storage_path function from storage_utils.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from atlassian_tools.shared.storage_utils import resolve_storage_path


class TestResolveStoragePath:
    """Tests for resolve_storage_path function"""

    def test_cli_arg_takes_precedence_over_env_var(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """CLI argument should take precedence over environment variable"""
        env_path = tmp_path / "env-storage"
        cli_path = tmp_path / "cli-storage"

        monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(env_path))

        result = resolve_storage_path(str(cli_path), "confluence/pages")

        assert str(cli_path) in result
        assert str(env_path) not in result

    def test_env_var_takes_precedence_over_default(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Environment variable should take precedence over default"""
        env_path = tmp_path / "env-storage"
        monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(env_path))

        result = resolve_storage_path(None, "confluence/pages")

        assert str(env_path) in result
        assert result.endswith("confluence/pages")

    def test_default_when_no_args_or_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Should use ./.atlassian when no CLI arg or env var"""
        monkeypatch.delenv("ATLASSIAN_STORAGE_ROOT", raising=False)

        result = resolve_storage_path(None, "confluence/pages")

        assert Path(result).is_absolute()
        assert result.endswith(".atlassian/confluence/pages")

    def test_relative_path_resolved_to_absolute(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Relative paths should be resolved to absolute"""
        monkeypatch.delenv("ATLASSIAN_STORAGE_ROOT", raising=False)

        result = resolve_storage_path("./my-storage", "jira/issues")

        assert Path(result).is_absolute()
        assert "my-storage" in result
        assert result.endswith("jira/issues")

    def test_path_with_spaces(self, tmp_path: Path) -> None:
        """Paths with spaces should work correctly"""
        space_path = tmp_path / "path with spaces"
        space_path.mkdir()

        result = resolve_storage_path(str(space_path), "confluence/pages")

        assert "path with spaces" in result
        assert result.endswith("confluence/pages")

    def test_path_with_special_characters(self, tmp_path: Path) -> None:
        """Paths with special characters should work correctly"""
        special_path = tmp_path / "path-with_special.chars"
        special_path.mkdir()

        result = resolve_storage_path(str(special_path), "jira/issues")

        assert "path-with_special.chars" in result
        assert result.endswith("jira/issues")

    def test_confluence_content_type(self, tmp_path: Path) -> None:
        """Should append confluence/pages to base path"""
        result = resolve_storage_path(str(tmp_path), "confluence/pages")

        expected_suffix = os.path.join("confluence", "pages")
        assert result.endswith(expected_suffix)

    def test_jira_content_type(self, tmp_path: Path) -> None:
        """Should append jira/issues to base path"""
        result = resolve_storage_path(str(tmp_path), "jira/issues")

        expected_suffix = os.path.join("jira", "issues")
        assert result.endswith(expected_suffix)

    def test_returns_string(self, tmp_path: Path) -> None:
        """Should always return a string, not a Path object"""
        result = resolve_storage_path(str(tmp_path), "confluence/pages")

        assert isinstance(result, str)

    def test_empty_string_cli_arg_uses_env_var(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Empty string CLI arg should behave like no CLI arg (use env var)"""
        env_path = tmp_path / "env-storage"
        monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(env_path))

        # Empty string is falsy in Python, so resolve_storage_path should
        # treat it like no CLI argument and fall back to the env var.
        result = resolve_storage_path("", "confluence/pages")

        # Result should be an absolute path rooted under ATLASSIAN_STORAGE_ROOT
        assert Path(result).is_absolute()
        assert str(env_path) in result
        assert result.endswith("confluence/pages")
