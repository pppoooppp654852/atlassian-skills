"""Tests for _try_patch_merge() in confluence_cli.py (3-way: base, remote, local)."""

from __future__ import annotations

from atlassian_tools.confluence_cli import _try_patch_merge

BASE = "owner\n\na\nb\nc\nd\ne\nf\ng\n\nphase\n"


class TestTryPatchMergeClean:
    """Every local hunk applies; nothing either side wrote is lost."""

    def test_no_local_change_keeps_remote(self) -> None:
        remote = BASE.replace("phase", "phase 2")
        success, merged = _try_patch_merge(BASE, remote, BASE)
        assert success is True
        assert merged == remote

    def test_remote_unchanged_gives_local(self) -> None:
        local = BASE.replace("owner", "OWNER")
        success, merged = _try_patch_merge(BASE, BASE, local)
        assert success is True
        assert merged == local

    def test_edits_to_different_lines_both_kept(self) -> None:
        """The case a 2-way diff got wrong: it reverted the remote edit."""
        remote = BASE.replace("phase", "phase 2")
        local = BASE.replace("owner", "OWNER")
        success, merged = _try_patch_merge(BASE, remote, local)
        assert success is True
        assert merged == BASE.replace("phase", "phase 2").replace("owner", "OWNER")

    def test_remote_insertion_above_shifts_local_hunk(self) -> None:
        remote = "new remote line\n" + BASE
        local = BASE.replace("phase", "PHASE")
        success, merged = _try_patch_merge(BASE, remote, local)
        assert success is True
        assert merged == "new remote line\n" + local

    def test_local_deletion_applied(self) -> None:
        local = BASE.replace("phase\n", "")
        success, merged = _try_patch_merge(BASE, BASE, local)
        assert success is True
        assert merged == local

    def test_same_edit_on_both_sides(self) -> None:
        local = remote = BASE.replace("owner", "OWNER")
        success, merged = _try_patch_merge(BASE, remote, local)
        assert merged == remote
        assert isinstance(success, bool)


class TestTryPatchMergeConflict:
    """A hunk whose original lines changed remotely is skipped, never forced."""

    def test_same_line_edited_on_both_sides(self) -> None:
        remote = BASE.replace("owner", "carol")
        local = BASE.replace("owner", "bob")
        success, merged = _try_patch_merge(BASE, remote, local)
        assert success is False
        assert merged == remote

    def test_clean_hunks_still_applied_beside_conflict(self) -> None:
        remote = BASE.replace("owner", "carol")
        local = BASE.replace("owner", "bob").replace("phase", "PHASE")
        success, merged = _try_patch_merge(BASE, remote, local)
        assert success is False
        assert merged == remote.replace("phase", "PHASE")

    def test_remote_rewrite_conflicts(self) -> None:
        local = BASE.replace("owner", "bob")
        success, merged = _try_patch_merge(BASE, "X\nY\nZ\n", local)
        assert success is False
        assert merged == "X\nY\nZ\n"


class TestTryPatchMergeReturnTypes:
    """Return type contracts."""

    def test_empty_inputs(self) -> None:
        success, merged = _try_patch_merge("", "", "")
        assert success is True
        assert merged == ""

    def test_empty_base_nonempty_local(self) -> None:
        success, merged = _try_patch_merge("", "", "new content\n")
        assert success is True
        assert merged == "new content\n"

    def test_nonempty_remote_empty_local(self) -> None:
        success, merged = _try_patch_merge("existing\n", "existing\n", "")
        assert isinstance(success, bool)
        assert isinstance(merged, str)
