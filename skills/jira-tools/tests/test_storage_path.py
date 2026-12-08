from __future__ import annotations

from pathlib import Path

import pytest
from atlassian_tools.shared.storage_utils import resolve_storage_path


class TestResolveStoragePath:
    def test_cli_arg_takes_precedence_over_env_var(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        env_path = tmp_path / "env-storage"
        cli_path = tmp_path / "cli-storage"

        monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(env_path))

        result = resolve_storage_path(str(cli_path), "confluence/pages")

        assert str(cli_path) in result
        assert str(env_path) not in result

    def test_env_var_takes_precedence_over_default(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        env_path = tmp_path / "env-storage"
        monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(env_path))

        result = resolve_storage_path(None, "confluence/pages")

        assert str(env_path) in result
        assert result.endswith("confluence/pages")

    def test_default_when_no_args_or_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("ATLASSIAN_STORAGE_ROOT", raising=False)

        result = resolve_storage_path(None, "confluence/pages")

        assert Path(result).is_absolute()
        assert result.endswith(".atlassian/confluence/pages")

    def test_relative_path_resolved_to_absolute(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ATLASSIAN_STORAGE_ROOT", raising=False)

        result = resolve_storage_path("./my-storage", "jira/issues")

        assert Path(result).is_absolute()
        assert "my-storage" in result
        assert result.endswith("jira/issues")

    def test_empty_string_cli_arg_uses_env_var(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        env_path = tmp_path / "env-storage"
        monkeypatch.setenv("ATLASSIAN_STORAGE_ROOT", str(env_path))

        result = resolve_storage_path("", "confluence/pages")

        assert Path(result).is_absolute()
        assert str(env_path) in result
        assert result.endswith("confluence/pages")
