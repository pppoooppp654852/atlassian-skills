#!/usr/bin/env python3
"""
Confluence CLI: retrieve pages as lossless Markdown, edit, and publish.

  retrieve <page>            Fetch the page; prints where its .md is
  update <page> --file F     Publish an edited .md (uploads local images)
  create F -s SPACE -p PARENT -t TITLE
  replace-section <page> --heading H --file F
  search "<words>"           Title matches first, then full text

Markdown conventions for Confluence features: confluence-tools
references/markdown.md. Run `<command> --help` for flags.
"""

from __future__ import annotations

import argparse
import difflib
import json
import logging
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .confluence_client import ConfluenceClient, ConfluenceCommands
from .confluence_client.commands import ContentReductionError
from .confluence_client.converter_adf import adf_to_markdown, markdown_to_adf
from .confluence_client.exceptions import (
    AuthenticationError,
    ConfluenceAPIError,
    NotFoundError,
    VersionConflictError,
)
from .confluence_client.exceptions import (
    PermissionError as ConfluencePermissionError,
)
from .confluence_client.storage import PageStorage
from .shared.formatters import emit_error, emit_json
from .shared.storage_utils import resolve_storage_path

logger = logging.getLogger(__name__)


def extract_page_id(page_id_or_url: str) -> str:
    """
    Extract page ID from Confluence URL or return page ID if already numeric

    Args:
        page_id_or_url: Either a page ID (e.g., "123456") or full URL
                       (e.g., "https://domain.atlassian.net/wiki/spaces/SPACE/pages/123456/Title")

    Returns:
        Page ID as string

    Examples:
        >>> extract_page_id("123456")
        "123456"
        >>> extract_page_id("https://your-site.atlassian.net/wiki/spaces/DEV/pages/123456789/Page+Title")
        "123456789"
    """
    # If it's already a numeric page ID, return it
    if page_id_or_url.isdigit():
        return page_id_or_url

    # Try to extract page ID from URL
    # Pattern: /pages/{pageId}/ or /pages/{pageId}
    patterns = [
        r"/pages/(\d+)",  # Matches /pages/123456 or /pages/123456/title
        r"pageId=(\d+)",  # Matches ?pageId=123456 (alternative format)
    ]

    for pattern in patterns:
        match = re.search(pattern, page_id_or_url)
        if match:
            return match.group(1)

    # TinyUI URL: /wiki/x/{base64url_encoded_id}
    from atlassian_tools.confluence_client.url_resolver import resolve_tiny_url

    tiny_result = resolve_tiny_url(page_id_or_url)
    if tiny_result:
        return tiny_result

    # If no pattern matched, assume it's already a page ID
    return page_id_or_url


def _load_credentials_legacy() -> tuple[str | None, str | None, str | None]:
    """Legacy credential loader - kept for backward compatibility in tests."""
    domain = os.getenv("ATLASSIAN_DOMAIN")
    email = os.getenv("ATLASSIAN_EMAIL")
    api_token = os.getenv("ATLASSIAN_API_TOKEN")
    return domain, email, api_token


def cmd_retrieve(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Retrieve wiki page command"""
    as_json = getattr(args, "json", False)
    try:
        # Extract page ID from URL if needed
        page_id = extract_page_id(args.page_id)
        recursive = getattr(args, "recursive", False)

        if recursive:
            if not as_json:
                print(f"Retrieving page ID: {page_id} (recursive)")
            result = commands.retrieve_page_recursive(page_id=page_id, force=True)
            if as_json:
                emit_json("retrieve_result", {**result, "recursive": True})
                return
            retrieved = result["retrieved"]
            skipped = result["skipped"]
            total = result["total"]
            print(
                f"\n✓ Retrieved {retrieved}/{total} pages"
                + (f" ({skipped} skipped)" if skipped else "")
            )
            print(f"✓ Pages saved to: {result['path']}")
        else:
            if not as_json:
                print(f"Retrieving page ID: {page_id}")
            result = commands.retrieve_page(page_id=page_id, force=True)
            if as_json:
                emit_json("retrieve_result", {**result, "recursive": False})
                return
            print(f"\n✓ Page saved to: {result['path']}")
            if result.get("markdown_file"):
                print(f"  Markdown: {result['markdown_file']}")
            for svg_file in result.get("svg_files") or []:
                print(f"  SVG: {svg_file}")
            if result.get("status") not in (None, "current"):
                print(f"  ⚠ This page is {result['status']} (e.g. in the trash).")
    except NotFoundError:
        if as_json:
            emit_error("not_found", page_id=args.page_id)
        else:
            print(f"✗ Page {args.page_id} not found")
        sys.exit(1)
    except AuthenticationError as e:
        if as_json:
            emit_error("auth", message=str(e))
        else:
            print(f"✗ Authentication failed: {e}")
        sys.exit(1)
    except ConfluenceAPIError as e:
        if as_json:
            emit_error("api", message=str(e))
        else:
            print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_sync(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Sync page command"""
    try:
        if args.all:
            # Sync all pages
            pages = commands.storage.list_pages()
            total = len(pages)
            print(f"Syncing {total} pages...")

            success_count = 0
            fail_count = 0

            for i, page in enumerate(pages, 1):
                page_id = page["id"]
                title = page.get("title", "Unknown")
                try:
                    print(f"[{i}/{total}] Syncing: {title} (ID: {page_id})")
                    commands.sync_page(page_id)
                    success_count += 1
                except Exception as e:
                    print(f"  ✗ Failed: {e}")
                    fail_count += 1

            print(f"\n✓ Sync complete: {success_count} succeeded, {fail_count} failed")
        else:
            # Sync single page
            if not args.page_id:
                print(
                    "Error: page_id is required when --all is not specified",
                    file=sys.stderr,
                )
                sys.exit(1)
            page_id = extract_page_id(args.page_id)
            commands.sync_page(page_id)
            print("\n✓ Page synced successfully")
    except NotFoundError:
        print(f"✗ Page {args.page_id} not found")
        sys.exit(1)
    except ConfluenceAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)


def cmd_list(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """List local pages command"""
    as_json = getattr(args, "json", False)
    try:
        pages = commands.list_local_pages()
    except OSError as e:
        # Storage dir unreadable / index corrupted. In --json mode we
        # must still emit a single envelope on stdout so the contract
        # holds; otherwise stdout stays empty and the agent misparses.
        if as_json:
            emit_error("storage", message=str(e))
        else:
            print(f"✗ Could not read local storage: {e}")
        sys.exit(1)
    if as_json:
        emit_json("page_list", {"count": len(pages), "pages": pages})
        return
    if pages:
        print(f"\n✓ Local pages ({len(pages)} total):\n")
        for page in pages:
            page_id = page.get("id", "N/A")
            title = page.get("title", "Untitled")
            print(f"  [{page_id}] {title}")
    else:
        print("\n✓ No local pages found")


def cmd_info(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Show page info command"""
    as_json = getattr(args, "json", False)
    page_id = extract_page_id(args.page_id)
    metadata = commands.show_page_info(page_id)
    if not metadata:
        if as_json:
            emit_error("not_found_local", page_id=page_id)
        else:
            print(f"\n✗ Page {page_id} not found in local storage")
        sys.exit(1)

    if as_json:
        emit_json("page_info", metadata)
        return

    print(f"\n✓ Page info for {page_id}:")
    print(f"  Title: {metadata.get('title', 'N/A')}")
    version = metadata.get("version", {})
    version_num = version.get("number", "N/A") if isinstance(version, dict) else version
    print(f"  Version: {version_num}")
    print(f"  Space: {metadata.get('space_key', 'N/A')}")
    print(f"  URL: {metadata.get('url', 'N/A')}")
    print(f"  Content length: {metadata.get('content_length', 0)} chars")
    print(f"  Local path: {metadata.get('folder_path', 'N/A')}")


def cmd_delete_from_confluence(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Move a page (or whiteboard, database, folder, embed) to the trash."""
    content_id = extract_page_id(args.page_id)
    found = commands.client.find_content(content_id)
    if not found:
        print(f"✗ {content_id} not found")
        sys.exit(1)
    endpoint, title = found
    kind = endpoint[:-1]
    if not args.yes:
        print(f"This moves the {kind} '{title}' ({content_id}) to the trash. Pass --yes to confirm.")
        try:
            confirm = input("Type 'yes' to confirm: ")
        except EOFError:
            confirm = ""
        if confirm.strip().lower() != "yes":
            print("Cancelled.")
            sys.exit(1)
    try:
        if endpoint == "pages":
            commands.delete_page(content_id)
        else:
            commands.client.delete_content(kind, content_id)
    except ConfluencePermissionError:
        print(f"✗ Permission denied: cannot delete {kind} {content_id}")
        sys.exit(1)
    except ConfluenceAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)
    print(f"✓ Moved {kind} '{title}' ({content_id}) to the trash")


def cmd_storage(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Show storage info command"""
    info = commands.get_storage_info()
    print("\n✓ Storage statistics:")
    print(f"  Directory: {info['storage_dir']}")
    print(f"  Total pages: {info['total_pages']}")
    print(
        f"  Total size: {info['total_size_mb']} MB ({info['total_size_bytes']} bytes)"
    )


def cmd_create(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Create a page from Markdown; local images become attachments."""
    from .confluence_client.image_upload import (
        BLOCKING_STATUSES,
        find_local_images,
        upload_images_and_rewrite,
    )

    space_key = args.space or os.getenv("CONFLUENCE_SPACE_KEY")
    if not space_key:
        print("✗ No space: pass -s or set CONFLUENCE_SPACE_KEY")
        sys.exit(1)
    file_path = Path(args.file)
    if not file_path.exists():
        print(f"✗ File not found: {args.file}")
        sys.exit(1)
    content = file_path.read_text(encoding="utf-8")
    title = args.title or file_path.stem
    client = commands.client

    images = find_local_images(content, file_path.parent)
    missing = [i for i in images if not i["exists"] or not i["is_image"]]
    if missing:
        for i in missing:
            reason = "file not found" if not i["exists"] else "not an image; use `attach` for other files"
            print(f"✗ Image {i['path']}: {reason}")
        print("  Page not created.")
        sys.exit(1)

    def body(markdown: str) -> str:
        adf = markdown_to_adf(markdown)
        if args.width == "full":
            from .confluence_client.page_layout import apply_table_layout

            adf = apply_table_layout(adf, layout="full-width", overwrite=False)
        return json.dumps(adf)

    try:
        page = commands.retry_api_call(
            lambda: client.create_page(
                space_key=space_key,
                title=title,
                body_value=body("" if images else content),
                body_representation="atlas_doc_format",
                parent_id=args.parent_id,
            )
        )
        page_id = page["id"]
        if images:
            # Attachments need the page to exist, so the body follows them.
            content, results = upload_images_and_rewrite(client, page_id, content, base_dir=file_path.parent)
            failed = [r for r in results if r["status"] in BLOCKING_STATUSES]
            if failed:
                client.delete_page(page_id)
                for r in failed:
                    print(f"✗ Image upload failed: {r['path']}: {r.get('error')}")
                print("  Page not created. Fix or shrink the image(s) and run again.")
                sys.exit(1)
            page = client.update_page(
                page_id=page_id,
                title=title,
                body_value=body(content),
                current_version=page["version"]["number"],
                version_message="Add images",
                body_representation="atlas_doc_format",
            )
        if args.width != "default":
            try:
                client.set_page_appearance(page_id, "fixed" if args.width == "narrow" else "full-width")
            except ConfluenceAPIError:
                logger.warning("Could not set page width (non-fatal)")
        cached = commands.retrieve_page(page_id, force=True)
        page.setdefault("id", page_id)
        page.setdefault("title", title)
        _report_saved(args, commands, page, markdown_file=cached.get("markdown_file"))
    except ConfluenceAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)

def _try_patch_merge(
    base_content: str, remote_content: str, local_content: str
) -> tuple[bool, str]:
    """
    3-way merge: apply the local edits, ``diff(base, local)``, onto
    *remote_content*. *base_content* is the version the local file was
    retrieved from; without it, a diff against remote would also revert
    every edit someone else made since.

    A hunk whose original lines (with their context) are no longer in the
    remote text was edited on both sides: it is skipped as a conflict, so
    the other edit is never overwritten.

    Returns:
        (success, merged_content)
        success=True  — all hunks applied cleanly
        success=False — one or more hunks conflicted (merged_content is the
                        partial result with clean hunks applied; conflicting
                        hunks skipped)
    """

    diff_lines = list(
        difflib.unified_diff(
            base_content.splitlines(keepends=True),
            local_content.splitlines(keepends=True),
            lineterm="",
        )
    )

    if not diff_lines:
        return True, remote_content

    result_lines = remote_content.splitlines(keepends=True)
    offset = 0
    conflicts = 0

    hunk_header = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
    i = 0
    while i < len(diff_lines):
        m = hunk_header.match(diff_lines[i])
        if not m:
            i += 1
            continue

        orig_start = int(m.group(1)) - 1  # 0-indexed
        i += 1

        context: list[tuple[str, str]] = []
        while i < len(diff_lines) and not diff_lines[i].startswith("@@"):
            line = diff_lines[i]
            if line.startswith("-"):
                context.append(("-", line[1:]))
            elif line.startswith("+"):
                context.append(("+", line[1:]))
            elif line.startswith(" "):
                context.append((" ", line[1:]))
            i += 1

        anchor = max(0, min(orig_start + offset, len(result_lines)))
        expected = [t for typ, t in context if typ in (" ", "-")]
        actual = result_lines[anchor : anchor + len(expected)]

        if actual != expected:
            found = False
            for delta in range(1, 11):
                for sign in (1, -1):
                    a = anchor + sign * delta
                    if (
                        0 <= a <= len(result_lines) - len(expected)
                        and result_lines[a : a + len(expected)] == expected
                    ):
                        anchor = a
                        found = True
                        break
                if found:
                    break
            if not found:
                conflicts += 1
                continue

        new_lines = [t for typ, t in context if typ in (" ", "+")]
        del result_lines[anchor : anchor + len(expected)]
        result_lines[anchor:anchor] = new_lines
        offset += len(new_lines) - len(expected)

    return (conflicts == 0), "".join(result_lines)


def _check_version_conflict(
    commands: ConfluenceCommands,
    page_id: str,
    args: argparse.Namespace,
    new_ids: dict[str, str] | None = None,
) -> tuple[bool, str | None]:
    """
    Check if the remote page version is ahead of the local cached version.

    When a conflict is detected:
      1. Syncs latest remote content to local cache.
      2. Attempts automatic patch-merge (apply local diff onto remote).
         - Clean merge: proceeds automatically, no prompt.
         - Conflicts: shows diff and prompts:
             (a) patch — apply clean hunks and proceed
             (b) abort — cancel (also the default on EOF / non-interactive)

    *new_ids* maps the media id of each SVG just uploaded to its new
    version's id, which the re-synced page already shows: the merge base and
    the local file get it too, so lines near the image still merge.

    Returns:
        (True,  merged_content) — proceed with merged content
        (True,  None)           — no conflict, proceed with original file
        (False, None)           — aborted
    """
    local_meta = commands.storage.load_page(page_id)
    if not local_meta:
        return True, None

    local_version_info = local_meta.get("version", {})
    if not local_version_info:
        return True, None

    if isinstance(local_version_info, dict):
        local_version = local_version_info.get("number")
    else:
        local_version = int(local_version_info)

    if local_version is None:
        return True, None

    try:
        remote_page = commands.client.get_page(page_id, include_body=False)
    except (NotFoundError, ConfluenceAPIError):
        return True, None

    remote_version = remote_page.get("version", {}).get("number")
    if remote_version is None or remote_version <= local_version:
        return True, None

    # The cached ADF is the version the local file came from: the merge base.
    # Read it and the local file BEFORE syncing overwrites both.
    base_adf = commands.storage.load_adf(page_id)
    base_md = commands.storage.markdown_for(page_id, base_adf) if base_adf is not None else None
    local_file_md = ""
    if hasattr(args, "file") and args.file:
        try:
            with open(args.file, encoding="utf-8") as f:
                local_file_md = f.read()
        except OSError:
            pass

    print(
        f"\n⚠️  Remote version is newer than local cache "
        f"(remote: v{remote_version}, local: v{local_version})."
    )
    print("   Fetching latest remote content...")
    try:
        commands.sync_page(page_id)
    except Exception as e:
        print(f"   Warning: Could not sync page: {e}")

    # Prefer ADF -> markdown for consistent merge base
    remote_adf = commands.storage.load_adf(page_id)
    if remote_adf is not None:
        remote_md = commands.storage.markdown_for(page_id, remote_adf)
    else:
        remote_md = commands.storage.load_content(page_id, format="markdown") or ""

    if not local_file_md:
        return True, None

    for old_id, new_id in (new_ids or {}).items():
        local_file_md = local_file_md.replace(old_id, new_id)
        base_md = base_md.replace(old_id, new_id) if base_md is not None else None

    if base_md is None:
        clean, merged = False, remote_md
    else:
        clean, merged = _try_patch_merge(base_md, remote_md, local_file_md)

    if clean:
        print(
            "   ✓ Auto patch-merge succeeded — remote changes preserved, "
            "local diff applied cleanly."
        )
        return True, merged

    # Patch had conflicts — show diff and prompt
    diff_lines = list(
        difflib.unified_diff(
            remote_md.splitlines(keepends=True),
            local_file_md.splitlines(keepends=True),
            fromfile=f"remote (v{remote_version})",
            tofile="local (your changes)",
            lineterm="",
        )
    )
    print(
        f"\n   Patch-merge had conflicts. Diff (remote v{remote_version} → your changes):"
    )
    print("   " + "-" * 58)
    for line in diff_lines[:80]:
        print("   " + line)
    if len(diff_lines) > 80:
        print(f"   ... ({len(diff_lines) - 80} more lines omitted)")
    print("   " + "-" * 58)

    print("\n   How would you like to proceed?")
    print("     (a) patch — apply clean hunks only and proceed")
    print("     (b) abort — cancel (edit the synced local cache file and re-run)")

    while True:
        try:
            choice = input("   Choice [a/b]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n   Non-interactive environment — aborting to prevent data loss.")
            print("   Tip: edit the synced local cache file, then re-run update.")
            return False, None

        if choice in ("a", "patch"):
            print("   Applying partial patch (some hunks skipped due to conflicts)...")
            return True, merged
        elif choice in ("b", "abort"):
            print("   Update aborted.")
            return False, None
        else:
            print("   Invalid choice. Please enter 'a' or 'b'.")


def _abort_on_failed_uploads(upload_results: list[dict[str, Any]]) -> None:
    """Exit before saving the page if any image could not be uploaded
    (missing file, not an image, over the site's size limit): saving anyway
    publishes a broken image."""
    from .confluence_client.image_upload import BLOCKING_STATUSES

    failed = [r for r in upload_results if r["status"] in BLOCKING_STATUSES]
    if not failed:
        return
    for r in failed:
        print(f"✗ Image upload failed: {r['path']}: {r.get('error')}")
    print("  Page not updated. Fix or shrink the image(s) and run again.")
    sys.exit(1)


def _upload_edited_svgs(
    commands: ConfluenceCommands, page_id: str, content: str, base_dir: Path
) -> list[dict[str, Any]]:
    """Upload the SVG files edited since the retrieve, as new versions of
    their attachments. Runs before the page is merged or saved, so a re-sync
    finds them published instead of overwriting them. Exits, saving nothing
    more, if one was replaced on Confluence meanwhile or fails to upload."""
    from .confluence_client import svg_files

    edited = svg_files.find_edited(content, base_dir, commands.storage.svg_records(page_id))
    if not edited:
        return []
    results = svg_files.upload_edited(commands.client, page_id, edited)
    for r in results:
        if r["status"] in ("uploaded", "unchanged"):
            commands.storage.record_svg_upload(page_id, r["file_id"], r.get("new_id", ""), r["data"])
    bad = [r for r in results if r["status"] in ("conflict", "failed")]
    for r in bad:
        if r["status"] == "conflict":
            print(
                f"✗ {r['path']} was replaced on Confluence after your retrieve. "
                "Retrieve again, redo the change, update again."
            )
        else:
            print(f"✗ SVG upload failed: {r['path']}: {r.get('error')}")
    if bad:
        print("  Page not updated.")
        sys.exit(1)
    return results


def _live_markdown(commands: ConfluenceCommands, page_id: str) -> str:
    """The page as it is now, in the Markdown retrieve would write."""
    adf = commands.storage.load_adf(page_id)
    if adf is None:
        page = commands.client.get_page(page_id, body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
    return commands.storage.markdown_for(page_id, adf)


def _change_summary(before: str, after: str, extra: list[str] | None = None, limit: int = 40) -> str:
    """What the update changed, as a short unified diff (so the agent need not
    re-read versions to confirm its edit). *extra*: more diff lines, such as
    those of uploaded SVG files."""
    lines = [
        ln
        for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
        if not ln.startswith(("---", "+++", "@@"))
    ] + (extra or [])
    if not lines:
        return "none"
    shown = [ln if len(ln) <= 200 else ln[:200] + "…" for ln in lines[:limit]]
    if len(lines) > limit:
        shown.append(f"… {len(lines) - limit} more changed lines")
    return "\n" + "\n".join(shown)


def _report_saved(
    args: argparse.Namespace, commands: ConfluenceCommands, page: dict[str, Any], **extra: Any
) -> None:
    """Print the outcome of a write; a page_saved envelope with --json."""
    page_id = str(page.get("id", ""))
    version = (page.get("version") or {}).get("number")
    data = {
        "page_id": page_id,
        "title": page.get("title"),
        "version": version,
        "url": f"https://{commands.client.domain}/wiki/pages/viewpage.action?pageId={page_id}",
        **extra,
    }
    if getattr(args, "json", False):
        emit_json("page_saved", data)
        return
    print(f"\n✓ Saved: {data['title']}")
    print(f"  Page ID: {page_id}")
    print(f"  Version: {version}")
    print(f"  URL: {data['url']}")
    for key, value in extra.items():
        text = str(value).replace("\n", "\n    ")
        print(f"  {key.replace('_', ' ').capitalize()}: {text}")


def cmd_update(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Publish an edited Markdown file; local images become attachments."""
    from .confluence_client import svg_files
    from .confluence_client.image_upload import upload_images_and_rewrite

    page_id = extract_page_id(args.page_id)
    file_path = Path(args.file)
    if not file_path.exists():
        print(f"✗ File not found: {args.file}")
        sys.exit(1)
    content = file_path.read_text(encoding="utf-8")
    svg_uploads = _upload_edited_svgs(commands, page_id, content, file_path.parent)

    # Someone saved the page after our retrieve: merge or stop, never overwrite.
    should_proceed, merged_content = _check_version_conflict(
        commands,
        page_id,
        args,
        {u["file_id"]: u["new_id"] for u in svg_uploads if u["status"] == "uploaded" and u.get("new_id")},
    )
    if not should_proceed:
        sys.exit(1)
    if merged_content is not None:
        content = merged_content

    content, upload_results = upload_images_and_rewrite(
        commands.client, page_id, content, base_dir=file_path.parent
    )
    _abort_on_failed_uploads(upload_results)
    content = svg_files.apply_uploads(content, svg_uploads)
    before = _live_markdown(commands, page_id)
    for u in svg_uploads:
        if u["status"] == "uploaded" and u.get("new_id"):
            before = before.replace(u["file_id"], u["new_id"])

    adf_doc = markdown_to_adf(content)
    if args.width == "full":
        from .confluence_client.page_layout import apply_table_layout

        adf_doc = apply_table_layout(adf_doc, layout="full-width", overwrite=False)
    adf_body = json.dumps(adf_doc)

    try:
        if not args.force:
            commands.check_content_reduction(page_id, adf_body, body_format="atlas_doc_format")
        updated = commands.retry_api_call(
            lambda: commands.client.update_page_auto(
                page_id=page_id,
                title=args.title,
                body_value=adf_body,
                version_message=args.message or "Updated via CLI",
                body_format="atlas_doc_format",
            )
        )
        if args.width:
            try:
                commands.client.set_page_appearance(
                    page_id, {"full": "full-width", "narrow": "fixed"}.get(args.width, "fixed")
                )
            except ConfluenceAPIError:
                logger.warning("Could not set page width (non-fatal)")
        # Re-read what Confluence stored: the next update merges against it.
        cached = commands.retrieve_page(page_id, force=True)
        after = Path(cached["markdown_file"]).read_text(encoding="utf-8") if cached.get("markdown_file") else ""
        _report_saved(
            args,
            commands,
            updated,
            markdown_file=cached.get("markdown_file"),
            changes=_change_summary(before, after, svg_files.diff_lines(svg_uploads)),
        )
    except ContentReductionError as e:
        print(f"✗ {e}")
        sys.exit(1)
    except VersionConflictError:
        print("✗ Version conflict: the page changed meanwhile. Retrieve it, redo the change, update again.")
        sys.exit(1)
    except NotFoundError:
        print(f"✗ Page {args.page_id} not found")
        sys.exit(1)
    except ConfluenceAPIError as e:
        print(f"✗ API error: {e}")
        sys.exit(1)

def cmd_versions(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """List version history for a page (latest 20 versions)"""
    page_id = extract_page_id(args.page_id)
    try:
        versions = commands.client.get_page_versions(page_id, limit=20)
        if not versions:
            print("No version history found.")
            return
        print(
            f"Version history for page {page_id} (latest {len(versions)} versions):\n"
        )
        print(f"  {'Ver':<6} {'Date':<20} {'Author':<30} {'Message'}")
        print(
            f"  {'-----':<6} {'-------------------':<20} {'------------------------------':<30} {'----------------------------------------'}"
        )
        for v in versions:
            num = v.get("number", "?")
            when = v.get("when", "")[:16].replace("T", " ") if v.get("when") else ""
            author = v.get("by", {}).get("displayName", "Unknown")[:29]
            msg = v.get("message", "")[:40]
            print(f"  v{num:<5} {when:<20} {author:<30} {msg}")
    except (NotFoundError, ConfluenceAPIError) as e:
        print(f"✗ Error fetching version history: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_get_version(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Retrieve a specific historical version of a page"""
    page_id = extract_page_id(args.page_id)
    version_num = args.version if args.version is not None else getattr(args, "version_number", None)
    if version_num is None:
        print("✗ Give a version number: get-version <page> <n>", file=sys.stderr)
        sys.exit(1)
    try:
        resp = commands.client.get_page_at_version(page_id, version_num)
        title = resp.get("title", page_id)
        space_key = resp.get("spaceId", "UNKNOWN")
        version_info = resp.get("version", {})
        actual_version = version_info.get("number", version_num)
        author = version_info.get("authorId", "Unknown")
        when = version_info.get("createdAt", "")[:16].replace("T", " ")
        adf_value = resp.get("body", {}).get("atlas_doc_format", {}).get("value", "")

        # Parse ADF and convert to markdown
        adf_doc = json.loads(adf_value) if adf_value else {"type": "doc", "content": []}
        md_content = adf_to_markdown(adf_doc)

        # Save to versioned directory
        safe_title = re.sub(r"[^\w\s-]", "", title).strip().replace(" ", "_")
        version_dir = (
            commands.storage.storage_dir
            / safe_title
            / "versions"
            / f"v{actual_version}"
        )
        version_dir.mkdir(parents=True, exist_ok=True)

        adf_file = version_dir / f"{safe_title}.adf.json"
        md_file = version_dir / f"{safe_title}.md"
        meta_file = version_dir / "metadata.json"

        adf_file.write_text(adf_value or "{}", encoding="utf-8")
        md_file.write_text(md_content, encoding="utf-8")

        meta = {
            "id": page_id,
            "title": title,
            "space_key": space_key,
            "version": actual_version,
            "author": author,
            "when": when,
        }
        meta_file.write_text(json.dumps(meta, indent=2), encoding="utf-8")

        print(f"\n✓ Retrieved version v{actual_version} of '{title}'")
        print(f"  Author: {author}  |  Date: {when}")
        print(f"  Saved to: {version_dir}")
    except (NotFoundError, ConfluenceAPIError) as e:
        print(f"✗ Error fetching version {version_num}: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_restrict(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Set or clear page-level read restriction."""
    page_id = extract_page_id(args.page_id)

    if args.clear:
        commands.client.set_page_restriction(page_id, [], operation="read")
        commands.client.set_page_restriction(page_id, [], operation="update")
        print(
            f"✓ Cleared all restrictions on page {page_id} (space-default access restored)"
        )
        return

    # Collect accountIds from --users and/or --participants-file
    account_ids: list[str] = []
    emails_seen: set[str] = set()

    def _resolve_and_add(email: str) -> None:
        email = email.strip()
        if not email or email in emails_seen:
            return
        emails_seen.add(email)
        # If already looks like an accountId (no @), use directly
        if "@" not in email:
            account_ids.append(email)
            return
        aid = commands.client.resolve_account_id(email)
        if aid:
            account_ids.append(aid)
            print(f"  resolved: {email} → {aid}")
        else:
            print(f"  ⚠ could not resolve accountId for: {email}", file=sys.stderr)

    for raw in args.users or []:
        for item in raw.split(","):
            _resolve_and_add(item)

    if args.participants_file:
        from pathlib import Path as _Path

        pf = _Path(args.participants_file)
        if not pf.exists():
            print(f"Error: participants file not found: {pf}", file=sys.stderr)
            return
        import re as _re

        for line in pf.read_text(encoding="utf-8").splitlines():
            m = _re.search(r"<([^>]+@[^>]+)>", line)
            if m:
                _resolve_and_add(m.group(1))

    if not account_ids:
        print("Error: no valid users resolved. Provide --users or --participants-file.")
        return

    operations = ["read", "update"] if args.also_update else ["read"]
    for op in operations:
        commands.client.set_page_restriction(page_id, account_ids, operation=op)

    op_label = "read+update" if args.also_update else "read"
    print(
        f"✓ Set {op_label} restriction on page {page_id} to {len(account_ids)} user(s):"
    )
    for aid in account_ids:
        print(f"    • {aid}")


def cmd_attach(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Upload one or more files as attachments to a Confluence page."""
    page_id = extract_page_id(args.page_id)
    comment = args.comment or ""

    success = 0
    for file_path in args.files:
        try:
            result = commands.client.upload_attachment(
                page_id, file_path, comment=comment
            )
            print(f"✓ Uploaded: {result['filename']} ({result['size']} bytes)")
            print(f"  Attachment ID: {result['id']}")
            if result["download_url"]:
                print(f"  Download URL: {result['download_url']}")
            success += 1
        except FileNotFoundError:
            print(f"✗ File not found: {file_path}")
        except ConfluenceAPIError as e:
            print(f"✗ Upload failed for {file_path}: {e}")

    if len(args.files) > 1:
        print(f"\nDone: {success}/{len(args.files)} uploaded successfully")


def cmd_labels(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """List labels on a page."""
    page_id = extract_page_id(args.page_id)
    labels = commands.client.get_page_labels(page_id)
    if labels:
        print(f"Labels on page {page_id}:")
        for lbl in labels:
            print(
                f"  - {lbl['name']} (id={lbl['id']}, prefix={lbl.get('prefix', 'global')})"
            )
    else:
        print(f"No labels on page {page_id}")


def cmd_add_label(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Add labels to a page."""
    page_id = extract_page_id(args.page_id)
    labels = args.labels
    commands.client.add_page_labels(page_id, labels)
    print(f"Added {len(labels)} label(s) to page {page_id}: {', '.join(labels)}")


def cmd_remove_label(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Remove labels from a page (by name)."""
    page_id = extract_page_id(args.page_id)
    for label in args.labels:
        commands.client.remove_page_label(page_id, label)
    print(f"Removed {len(args.labels)} label(s) from page {page_id}: {', '.join(args.labels)}")


def cmd_comments(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """List footer comments on a page."""
    page_id = extract_page_id(args.page_id)
    comments = commands.client.get_page_comments(
        page_id, limit=getattr(args, "limit", 25)
    )
    if comments:
        print(f"Comments on page {page_id} ({len(comments)}):\n")
        for c in comments:
            author = c.get("authorId", "unknown")
            created = c.get("createdAt", "")[:16].replace("T", " ")
            body_raw = c.get("body", {}).get("atlas_doc_format", {}).get("value", "")
            if body_raw:
                body_text = adf_to_markdown(json.loads(body_raw)).strip()
            else:
                body_text = "(empty)"
            print(f"  [{created}] {author}:")
            print(f"    {body_text}")
            print()
    else:
        print(f"No comments on page {page_id}")


def cmd_add_comment(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Add a footer comment to a page."""
    page_id = extract_page_id(args.page_id)
    adf = markdown_to_adf(args.text)
    commands.client.add_page_comment(page_id, json.dumps(adf))
    print(f"Comment added to page {page_id}")


def cmd_find_user(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Look up people by name, e.g. for the accountId of a mention."""
    users = commands.client.find_users(args.query, limit=args.limit)
    if args.json:
        emit_json("users", {"query": args.query, "users": users})
        return
    if not users:
        print(f"No users match {args.query!r}")
        return
    for u in users:
        print(f"{u['account_id']}  {u['name']}" + (f"  <{u['email']}>" if u.get("email") else ""))


def cmd_spaces(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """List Confluence spaces."""
    spaces = commands.client.list_spaces(limit=getattr(args, "limit", 25))
    if spaces:
        print(f"Spaces ({len(spaces)}):\n")
        for s in spaces:
            print(
                f"  [{s['key']}] {s['name']} (id={s['id']}, type={s.get('type', 'global')})"
            )
    else:
        print("No spaces found")


def cmd_create_content_type(
    commands: ConfluenceCommands, args: argparse.Namespace
) -> None:
    """Create a non-page content item (whiteboard/database/embed/folder)."""
    content_type = args.content_type
    space_key = args.space or os.getenv("CONFLUENCE_SPACE_KEY")
    if not space_key:
        print("Error: --space required or set CONFLUENCE_SPACE_KEY", file=sys.stderr)
        sys.exit(1)
    # Resolve space key to ID
    space_info = commands.client.get_space_by_key(space_key)
    if not space_info.get("results"):
        print(f"Space '{space_key}' not found", file=sys.stderr)
        sys.exit(1)
    space_id = str(space_info["results"][0]["id"])

    kwargs: dict[str, Any] = {}
    if content_type == "embed":
        if not args.embed_url:
            print("Error: --embed-url required for Smart Link", file=sys.stderr)
            sys.exit(1)
        kwargs["embed_url"] = args.embed_url
    if content_type == "whiteboard" and getattr(args, "template", None):
        kwargs["template_key"] = args.template

    created = commands.client.create_content(
        content_type,
        space_id,
        args.title,
        parent_id=getattr(args, "parent_id", None),
        **kwargs,
    )
    print(f"Created {content_type}: {created['title']} (id={created['id']})")
    link = created.get("_links", {}).get("webui", "")
    if link:
        base = created.get("_links", {}).get(
            "base", f"https://{commands.client.domain}/wiki"
        )
        print(f"  URL: {base}{link}")


def cmd_search(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Search Confluence pages"""
    # Validate arguments
    if not args.query.strip():
        print("Error: Search query cannot be empty", file=sys.stderr)
        sys.exit(1)

    if args.limit < 1 or args.limit > 50:
        print(
            f"Error: Limit must be between 1 and 50, got: {args.limit}", file=sys.stderr
        )
        sys.exit(1)

    if args.retrieve and (args.retrieve < 1 or args.retrieve > 20):
        print(
            f"Error: Retrieve count must be between 1 and 20, got: {args.retrieve}",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        output = commands.search(
            args.query,
            limit=args.limit,
            space=args.space,
            cursor=args.cursor,
            output_format="json" if args.json else "table",
            retrieve_count=args.retrieve,
        )
        print(output)
    except AuthenticationError as e:
        print(f"Authentication error: {e}", file=sys.stderr)
        print("Check credentials in ~/.claude/settings.json", file=sys.stderr)
        sys.exit(2)
    except ConfluenceAPIError as e:
        print(f"API error: {e}", file=sys.stderr)
        if "429" in str(e) or "rate" in str(e).lower():
            print(
                "Suggestion: Wait before retrying or reduce search frequency",
                file=sys.stderr,
            )
        sys.exit(4)
    except ValueError as e:
        print(f"Validation error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Unexpected error: {e}", file=sys.stderr)
        sys.exit(1)


# =============================================================================
# Page management + structural ADF operations
# =============================================================================


def cmd_move(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    result = commands.move_page(args.page_id, args.parent)
    print(f"Moved page {result['page_id']} to parent {result['new_parent_id']}")


def cmd_rename(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    result = commands.rename_page(args.page_id, args.title)
    print(f"Renamed: '{result['old_title']}' -> '{result['new_title']}'")


def cmd_diff(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    diff_output = commands.diff_page(args.page_id)
    if not diff_output:
        print("No differences found")
    else:
        print(diff_output)


def cmd_upload_folder(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    result = commands.upload_folder(
        parent_id=args.parent_id,
        folder_path=args.folder_path,
        prefix=args.prefix,
        create_parent=args.create_parent,
        force=args.force,
    )
    print(
        f"Created: {result['created']}, Updated: {result['updated']}, "
        f"Skipped: {result['skipped']}, Failed: {result['failed']}"
    )
    for detail in result.get("details", []):
        status = detail["status"]
        title = detail["title"]
        pid = detail.get("page_id", "")
        if status == "created":
            print(f"  + [{pid}] {title}")
        elif status == "failed":
            print(f"  x {title}: {detail.get('error', '')}")


def cmd_structural_op(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
    """Generic handler for structural ADF operations."""
    import json

    from .confluence_client import structural_ops as sops

    page_id = extract_page_id(args.page_id)
    client = commands.client

    # Fetch current ADF
    page = client.get_page(page_id, body_format="atlas_doc_format")
    adf_value = page.get("body", {}).get("atlas_doc_format", {}).get("value", "")
    adf = json.loads(adf_value) if isinstance(adf_value, str) else adf_value

    # Apply operation
    op = args.command
    if op == "add-table-row":
        values = [v.strip() for v in args.values.split(",")]
        adf = sops.add_table_row(adf, values, args.table_index, args.row_index)
    elif op == "add-list-item":
        items = [i.strip() for i in args.items.split(",")]
        adf = sops.add_list_item(adf, items, args.list_index, args.list_type)
    elif op == "insert-section":
        adf = sops.insert_section(
            adf, args.heading, args.content, after=not args.before
        )
    elif op == "replace-section":
        from .confluence_client.image_upload import upload_images_and_rewrite

        md_file = getattr(args, "file", None)
        md_text = getattr(args, "content", None) or ""
        if not md_file and not md_text:
            print("✗ replace-section requires --file <md> or --content <markdown>")
            sys.exit(1)
        if md_file:
            md_path = Path(md_file)
            if not md_path.exists():
                print(f"✗ File not found: {md_file}")
                sys.exit(1)
            md_text = md_path.read_text(encoding="utf-8")
            md_text, upload_results = upload_images_and_rewrite(
                client, page_id, md_text, base_dir=md_path.parent
            )
            for r in upload_results:
                if r["status"] == "uploaded":
                    logger.info(f"Uploaded image: {r['path']} -> {r['file_id']}")
                elif r["status"] == "not_found":
                    logger.warning(f"Image not found: {r['path']}")
            _abort_on_failed_uploads(upload_results)
        adf = sops.replace_section(
            adf,
            args.heading,
            md_text,
            keep_heading=not getattr(args, "replace_heading", False),
        )
    elif op == "add-panel":
        adf = sops.add_panel(adf, args.panel_type, args.text)
    elif op == "append-to-code":
        adf = sops.append_to_code(adf, args.lines, args.code_index)
    elif op == "add-expand":
        adf = sops.add_expand(adf, args.title, args.body)
    elif op == "add-rule":
        adf = sops.add_rule(adf)
    # Update page
    new_value = json.dumps(adf, ensure_ascii=False)
    title = page.get("title", "")
    version = page.get("version", {}).get("number", 1)
    updated_page = client.update_page(
        page_id=page_id,
        title=title,
        body_value=new_value,
        current_version=version,
        version_message=getattr(args, "message", None) or f"Structural op: {op}",
        body_representation="atlas_doc_format",
    )

    # Always refresh the local cache (.adf.json / .md / metadata.json) so the
    # on-disk copy never drifts from what was just published.
    if isinstance(updated_page, dict):
        updated_page.setdefault("id", page_id)
        updated_page.setdefault("title", title)
        updated_page.setdefault("body", {})["atlas_doc_format"] = {
            "representation": "atlas_doc_format",
            "value": new_value,
        }
        commands.save_page(updated_page)

    _report_saved(args, commands, updated_page if isinstance(updated_page, dict) else {"id": page_id, "title": title})


def _content_type_handler(
    content_type: str,
) -> Callable[[ConfluenceCommands, argparse.Namespace], None]:
    """Return a handler that sets content_type on args then delegates."""

    def handler(commands: ConfluenceCommands, args: argparse.Namespace) -> None:
        args.content_type = content_type
        cmd_create_content_type(commands, args)

    return handler


def main() -> None:
    """Main CLI entry point"""
    parser = argparse.ArgumentParser(
        description="Confluence Wiki CLI - Retrieve and edit wiki pages",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s retrieve 123456 --json
  %(prog)s update 123456 --file .atlassian/confluence/pages/Title/title.md
  %(prog)s create draft.md -s SPACE -p 123 -t "Title"
  %(prog)s search "release plan" --json
        """,
    )

    # Global argument for storage location
    parser.add_argument(
        "-o",
        "--output-dir",
        help="Output directory for storage (overrides ATLASSIAN_STORAGE_ROOT)",
    )

    subparsers = parser.add_subparsers(dest="command", help="Command to execute")

    # Retrieve command
    retrieve_parser = subparsers.add_parser("retrieve", help="Retrieve a wiki page")
    retrieve_parser.add_argument("page_id", help="Page ID or full Confluence URL")
    retrieve_parser.add_argument(
        "-r",
        "--recursive",
        action="store_true",
        help="Retrieve page and all descendants",
    )
    retrieve_parser.add_argument(
        "-f",
        "--force",
        action="store_true",
        help="No-op: retrieve always fetches the live page",
    )
    retrieve_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a {type, data} JSON envelope on stdout (agent-friendly)",
    )

    # Sync command
    sync_parser = subparsers.add_parser("sync", help="Sync local page with remote")
    sync_parser.add_argument(
        "page_id", nargs="?", help="Page ID or full Confluence URL"
    )
    sync_parser.add_argument(
        "--all", action="store_true", help="Sync all locally cached pages"
    )

    # List command
    list_parser = subparsers.add_parser("list", help="List all locally stored pages")
    list_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a {type, data} JSON envelope on stdout (agent-friendly)",
    )

    # Info command
    info_parser = subparsers.add_parser("info", help="Show page information")
    info_parser.add_argument("page_id", help="Page ID or full Confluence URL")
    info_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a {type, data} JSON envelope on stdout (agent-friendly)",
    )

    # Delete command
    # Delete from Confluence command
    delete_confluence_parser = subparsers.add_parser(
        "delete-from-confluence", help="Move a page, whiteboard, database, folder or embed to the trash"
    )
    delete_confluence_parser.add_argument(
        "page_id", help="Page ID or full Confluence URL"
    )
    delete_confluence_parser.add_argument(
        "--yes", "-y", action="store_true", help="Skip confirmation prompt"
    )

    # Storage command
    subparsers.add_parser("storage", help="Show storage information")

    # Search command
    search_parser = subparsers.add_parser(
        "search", help="Search Confluence pages by keyword"
    )
    search_parser.add_argument("query", help="Search query text")
    search_parser.add_argument(
        "--limit", type=int, default=10, help="Results per page (1-50, default: 10)"
    )
    search_parser.add_argument("--space", help="Filter by space key (e.g., DEV, DOCS)")
    search_parser.add_argument(
        "--cursor", help="Pagination cursor from previous search"
    )
    search_parser.add_argument(
        "--retrieve", type=int, metavar="N", help="Auto-retrieve top N results (1-20)"
    )
    search_parser.add_argument(
        "--json", action="store_true", help="Output JSON format instead of table"
    )

    # Unified create command
    create_parser = subparsers.add_parser(
        "create", help="Create page from file (auto-detects format)"
    )
    create_parser.add_argument("file", help="Path to file (.md or .html)")
    create_parser.add_argument(
        "-t", "--title", help="Page title (defaults to filename)"
    )
    create_parser.add_argument("-p", "--parent-id", help="Parent page ID")
    create_parser.add_argument(
        "-s", "--space", help="Space key or ID (overrides CONFLUENCE_SPACE_KEY)"
    )
    create_parser.add_argument(
        "--width",
        choices=["full", "default", "narrow"],
        default="full",
        help="Page width; full also makes new tables full width (default: full)",
    )
    create_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")

    # Unified update command
    update_parser = subparsers.add_parser(
        "update", help="Update page from file (auto-detects format)"
    )
    update_parser.add_argument("page_id", help="Page ID or full Confluence URL")
    update_parser.add_argument("--file", required=True, help="Markdown file (normally the one retrieve wrote)")
    update_parser.add_argument("-t", "--title", help="New page title")
    update_parser.add_argument("-m", "--message", help="Version message")
    update_parser.add_argument(
        "--width",
        choices=["full", "default", "narrow"],
        default=None,
        help="Change the page width (default: leave it); full also widens new tables",
    )
    update_parser.add_argument(
        "-f",
        "--force",
        action="store_true",
        default=False,
        help="Allow removing more than half of the page",
    )
    update_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")

    # Restrict command
    restrict_parser = subparsers.add_parser(
        "restrict",
        help="Set or clear page-level read restriction",
    )
    restrict_parser.add_argument("page_id", help="Page ID or full Confluence URL")
    restrict_parser.add_argument(
        "--users",
        nargs="+",
        metavar="EMAIL_OR_ID",
        help="Email addresses or accountIds to allow (comma or space separated)",
    )
    restrict_parser.add_argument(
        "--participants-file",
        metavar="FILE",
        help="Path to participants.txt — emails extracted from 'Name <email>' lines",
    )
    restrict_parser.add_argument(
        "--also-update",
        action="store_true",
        help="Also restrict the 'update' (edit) operation (default: read only)",
    )
    restrict_parser.add_argument(
        "--clear",
        action="store_true",
        help="Remove all restrictions and restore space-default access",
    )

    # Attach command
    attach_parser = subparsers.add_parser(
        "attach", help="Upload file(s) as attachments to a page"
    )
    attach_parser.add_argument("page_id", help="Page ID or full Confluence URL")
    attach_parser.add_argument(
        "files",
        nargs="+",
        metavar="FILE",
        help="File path(s) to upload (supports multiple files)",
    )
    attach_parser.add_argument("--comment", help="Version comment for the attachment")

    # Versions command
    versions_parser = subparsers.add_parser(
        "versions", help="List page version history"
    )
    versions_parser.add_argument("page_id", help="Page ID or full Confluence URL")

    # Get-version command
    get_version_parser = subparsers.add_parser(
        "get-version", help="Retrieve a specific historical version of a page"
    )
    get_version_parser.add_argument("page_id", help="Page ID or full Confluence URL")
    get_version_parser.add_argument("version_number", nargs="?", type=int, help="Version number (or use --version)")
    get_version_parser.add_argument("--version", "-v", type=int, help="Version number to retrieve")

    labels_parser = subparsers.add_parser("labels", help="List labels on a page")
    labels_parser.add_argument("page_id", help="Page ID or URL")

    add_label_parser = subparsers.add_parser("add-label", help="Add labels to a page")
    add_label_parser.add_argument("page_id", help="Page ID or URL")
    add_label_parser.add_argument("labels", nargs="+", help="Label names to add")

    remove_label_parser = subparsers.add_parser(
        "remove-label", help="Remove a label from a page"
    )
    remove_label_parser.add_argument("page_id", help="Page ID or URL")
    remove_label_parser.add_argument("labels", nargs="+", help="Label name(s) to remove")

    # ---- Comments ----

    comments_parser = subparsers.add_parser(
        "comments", help="List footer comments on a page"
    )
    comments_parser.add_argument("page_id", help="Page ID or URL")
    comments_parser.add_argument(
        "-l", "--limit", type=int, default=25, help="Max comments"
    )

    add_comment_parser = subparsers.add_parser(
        "add-comment", help="Add a footer comment to a page"
    )
    add_comment_parser.add_argument("page_id", help="Page ID or URL")
    add_comment_parser.add_argument("text", help="Comment text (markdown)")

    # ---- Spaces ----

    find_user_parser = subparsers.add_parser("find-user", help="Look up people by name (accountId for mentions)")
    find_user_parser.add_argument("query", help="Full or partial name")
    find_user_parser.add_argument("--limit", type=int, default=10, help="Max results (default: 10)")
    find_user_parser.add_argument("--json", action="store_true", help="Print a users JSON envelope")

    spaces_parser = subparsers.add_parser("spaces", help="List Confluence spaces")
    spaces_parser.add_argument("-l", "--limit", type=int, default=25, help="Max spaces")

    # ---- Non-page content types ----

    for ct, ct_help in [
        ("create-whiteboard", "Create a whiteboard"),
        ("create-database", "Create a database"),
        ("create-embed", "Create a Smart Link"),
        ("create-folder", "Create a folder"),
    ]:
        p = subparsers.add_parser(ct, help=ct_help)
        p.add_argument("title", help="Content title")
        p.add_argument("-s", "--space", help="Space key (or CONFLUENCE_SPACE_KEY env)")
        p.add_argument("-p", "--parent-id", help="Parent page/folder ID")
        if ct == "create-embed":
            p.add_argument("--embed-url", required=True, help="URL to embed")
        if ct == "create-whiteboard":
            p.add_argument(
                "--template",
                help="Template key (e.g. kanban-board, flow-chart)",
            )

    # ---- Page management commands ----

    move_parser = subparsers.add_parser("move", help="Move page to new parent")
    move_parser.add_argument("page_id", help="Page ID to move")
    move_parser.add_argument("--parent", required=True, help="New parent page ID")

    rename_parser = subparsers.add_parser("rename", help="Rename page (title only)")
    rename_parser.add_argument("page_id", help="Page ID to rename")
    rename_parser.add_argument("--title", required=True, help="New page title")

    diff_parser = subparsers.add_parser("diff", help="Compare local vs remote")
    diff_parser.add_argument("page_id", help="Page ID to diff")

    upload_folder_parser = subparsers.add_parser(
        "upload-folder", help="Upload .md/.html files from folder as child pages"
    )
    upload_folder_parser.add_argument("parent_id", help="Parent page ID")
    upload_folder_parser.add_argument("folder_path", help="Folder with .md/.html files")
    upload_folder_parser.add_argument(
        "--prefix", default="", help="Title prefix for uniqueness"
    )
    upload_folder_parser.add_argument(
        "--create-parent",
        action="store_true",
        help="Create parent page from folder name",
    )
    upload_folder_parser.add_argument(
        "-f", "--force", action="store_true", help="Skip conflict prompts"
    )

    # ---- Structural ADF operations ----

    atr_parser = subparsers.add_parser("add-table-row", help="Add row to table in page")
    atr_parser.add_argument("page_id", help="Page ID")
    atr_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    atr_parser.add_argument("values", help="Comma-separated cell values")
    atr_parser.add_argument(
        "--table-index", type=int, default=0, help="Table index (0-based)"
    )
    atr_parser.add_argument(
        "--row-index", type=int, default=-1, help="Row index (-1=append)"
    )

    ali_parser = subparsers.add_parser(
        "add-list-item", help="Add items to list in page"
    )
    ali_parser.add_argument("page_id", help="Page ID")
    ali_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    ali_parser.add_argument("items", help="Comma-separated items")
    ali_parser.add_argument(
        "--list-index", type=int, default=0, help="List index (0-based)"
    )
    ali_parser.add_argument(
        "--list-type", default="bulletList", choices=["bulletList", "orderedList"]
    )

    is_parser = subparsers.add_parser(
        "insert-section", help="Insert content after heading"
    )
    is_parser.add_argument("page_id", help="Page ID")
    is_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    is_parser.add_argument("heading", help="Heading text to find (substring match)")
    is_parser.add_argument("content", help="Content to insert")
    is_parser.add_argument(
        "--before", action="store_true", help="Insert before heading"
    )

    rs_parser = subparsers.add_parser(
        "replace-section", help="Replace an entire section (heading match)"
    )
    rs_parser.add_argument("page_id", help="Page ID or URL")
    rs_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    rs_parser.add_argument(
        "-H", "--heading", required=True, help="Heading text to match"
    )
    rs_parser.add_argument(
        "-f", "--file", default=None, help="Markdown file with section content"
    )
    rs_parser.add_argument(
        "-c", "--content", default=None, help="Inline markdown section content"
    )
    rs_parser.add_argument(
        "--replace-heading",
        action="store_true",
        help=(
            "Replace the heading node itself even if replacement markdown has "
            "no leading heading"
        ),
    )
    rs_parser.add_argument("-m", "--message", default=None, help="Version message")

    ap_parser = subparsers.add_parser("add-panel", help="Add panel to page")
    ap_parser.add_argument("page_id", help="Page ID")
    ap_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    ap_parser.add_argument("panel_type", choices=["info", "warning", "note", "tip"])
    ap_parser.add_argument("text", help="Panel content")

    atc_parser = subparsers.add_parser("append-to-code", help="Append to code block")
    atc_parser.add_argument("page_id", help="Page ID")
    atc_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    atc_parser.add_argument("lines", help="Lines to append")
    atc_parser.add_argument(
        "--code-index", type=int, default=0, help="Code block index"
    )

    ae_parser = subparsers.add_parser("add-expand", help="Add expand section")
    ae_parser.add_argument("page_id", help="Page ID")
    ae_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    ae_parser.add_argument("title", help="Expand title")
    ae_parser.add_argument("body", help="Body text")

    # ---- Additional structural ops ----

    rule_parser = subparsers.add_parser("add-rule", help="Add horizontal rule")
    rule_parser.add_argument("page_id")
    rule_parser.add_argument("--json", action="store_true", help="Print a page_saved JSON envelope")
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    # Load credentials and initialize
    from .shared.auth import load_credentials

    creds = load_credentials()
    client = ConfluenceClient.from_credentials(creds)

    # Resolve storage path
    storage_dir = resolve_storage_path(args.output_dir, "confluence/pages")
    try:
        storage = PageStorage(storage_dir=storage_dir)
    except PermissionError:
        print(
            f"Error: Cannot create directory {storage_dir} - permission denied",
            file=sys.stderr,
        )
        sys.exit(1)

    # In --json mode, suppress progress so stdout contains exactly the
    # envelope; progress messages would corrupt JSON parsers.
    json_mode = getattr(args, "json", False)
    progress = None if json_mode else print
    commands = ConfluenceCommands(client, storage=storage, progress=progress)

    # Execute command
    command_handlers = {
        "retrieve": cmd_retrieve,
        "sync": cmd_sync,
        "list": cmd_list,
        "info": cmd_info,
        "delete-from-confluence": cmd_delete_from_confluence,
        "storage": cmd_storage,
        "search": cmd_search,
        "create": cmd_create,
        "update": cmd_update,
        "versions": cmd_versions,
        "get-version": cmd_get_version,
        "restrict": cmd_restrict,
        "attach": cmd_attach,
        # Labels, comments, spaces
        "labels": cmd_labels,
        "add-label": cmd_add_label,
        "remove-label": cmd_remove_label,
        "comments": cmd_comments,
        "add-comment": cmd_add_comment,
        "spaces": cmd_spaces,
        "find-user": cmd_find_user,
        # Non-page content creation
        "create-whiteboard": _content_type_handler("whiteboard"),
        "create-database": _content_type_handler("database"),
        "create-embed": _content_type_handler("embed"),
        "create-folder": _content_type_handler("folder"),
        # Page management
        "move": cmd_move,
        "rename": cmd_rename,
        "diff": cmd_diff,
        "upload-folder": cmd_upload_folder,
        # Structural ADF operations
        "add-table-row": cmd_structural_op,
        "add-list-item": cmd_structural_op,
        "insert-section": cmd_structural_op,
        "replace-section": cmd_structural_op,
        "add-panel": cmd_structural_op,
        "append-to-code": cmd_structural_op,
        "add-expand": cmd_structural_op,
        # Additional structural ops
        "add-rule": cmd_structural_op,
    }

    handler = command_handlers.get(args.command)
    if handler:
        handler(commands, args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
