"""
End-to-end integration tests against live Confluence instance.

Requires environment variables:
    ATLASSIAN_DOMAIN, ATLASSIAN_EMAIL, ATLASSIAN_API_TOKEN

Sandbox IDs come from CONFLUENCE_SANDBOX_* env vars (see constants below)
5 content types tested:
    - Page (v2/pages, full ADF CRUD)
    - Live doc (v2/pages subtype=live, full ADF CRUD)
    - Whiteboard (v2/whiteboards, metadata only)
    - Database (v2/databases, metadata only)
    - Smart Link / Embed (v2/embeds, metadata only)

Run: uv run --with pytest pytest tests/test_integration.py -v -m integration
Skip in CI: uv run --with pytest pytest tests/ -v -m "not integration"
"""

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.integration

SANDBOX_FOLDER_ID = os.environ.get("CONFLUENCE_SANDBOX_FOLDER_ID", "")
SANDBOX_SPACE_ID = os.environ.get("CONFLUENCE_SANDBOX_SPACE_ID", "")
SANDBOX_SPACE_KEY = os.environ.get("CONFLUENCE_SANDBOX_SPACE_KEY", "")

# Existing sandbox content (read-only references)
PAGE_SANDBOX_ID = os.environ.get("CONFLUENCE_SANDBOX_PAGE_ID", "")
LIVE_DOC_SANDBOX_ID = os.environ.get("CONFLUENCE_SANDBOX_LIVE_DOC_ID", "")
WHITEBOARD_SANDBOX_ID = os.environ.get("CONFLUENCE_SANDBOX_WHITEBOARD_ID", "")
DATABASE_SANDBOX_ID = os.environ.get("CONFLUENCE_SANDBOX_DATABASE_ID", "")
SMART_LINK_SANDBOX_ID = os.environ.get("CONFLUENCE_SANDBOX_SMART_LINK_ID", "")


def _skip_if_no_credentials() -> None:
    required = ["ATLASSIAN_DOMAIN", "ATLASSIAN_EMAIL", "ATLASSIAN_API_TOKEN"]
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        pytest.skip(f"Missing env vars: {', '.join(missing)}")


def _ts() -> str:
    return str(int(time.time()))


@pytest.fixture(scope="session")
def client():
    _skip_if_no_credentials()
    from atlassian_tools.confluence_client.client import ConfluenceClient

    return ConfluenceClient(
        os.environ["ATLASSIAN_DOMAIN"],
        os.environ["ATLASSIAN_EMAIL"],
        os.environ["ATLASSIAN_API_TOKEN"],
    )


@pytest.fixture(scope="session")
def commands(client):
    from atlassian_tools.confluence_client.commands import ConfluenceCommands
    from atlassian_tools.confluence_client.storage import PageStorage

    tmpdir = tempfile.mkdtemp(prefix="atlassian-e2e-")
    storage = PageStorage(storage_dir=tmpdir)
    return ConfluenceCommands(client, storage=storage)


def _make_rich_adf() -> dict[str, Any]:
    """ADF doc with heading, paragraph, code, list, table."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "heading",
                "attrs": {"level": 1},
                "content": [{"type": "text", "text": "E2E Test Page"}],
            },
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "Automated e2e test content."}],
            },
            {
                "type": "codeBlock",
                "attrs": {"language": "python"},
                "content": [{"type": "text", "text": "print('hello')"}],
            },
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "Item 1"}],
                            }
                        ],
                    },
                    {
                        "type": "listItem",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "Item 2"}],
                            }
                        ],
                    },
                ],
            },
            {
                "type": "table",
                "content": [
                    {
                        "type": "tableRow",
                        "content": [
                            {
                                "type": "tableHeader",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [{"type": "text", "text": "Name"}],
                                    }
                                ],
                            },
                            {
                                "type": "tableHeader",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [{"type": "text", "text": "Value"}],
                                    }
                                ],
                            },
                        ],
                    },
                    {
                        "type": "tableRow",
                        "content": [
                            {
                                "type": "tableCell",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [{"type": "text", "text": "key"}],
                                    }
                                ],
                            },
                            {
                                "type": "tableCell",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [{"type": "text", "text": "val"}],
                                    }
                                ],
                            },
                        ],
                    },
                ],
            },
        ],
    }


@pytest.fixture
def test_page(client):
    """Create a regular page, yield, delete on teardown."""
    title = f"[test] e2e-page-{_ts()}"
    created = client.create_page(
        space_key=SANDBOX_SPACE_KEY,
        title=title,
        body_value=json.dumps(_make_rich_adf(), ensure_ascii=False),
        body_representation="atlas_doc_format",
        parent_id=SANDBOX_FOLDER_ID,
    )
    yield {"page_id": created["id"], "title": title}
    with contextlib.suppress(Exception):
        client.delete_page(created["id"])


@pytest.fixture
def test_live_doc(client):
    """Create a live doc page, yield, delete on teardown."""
    import requests

    title = f"[test] e2e-livedoc-{_ts()}"
    adf = json.dumps(_make_rich_adf(), ensure_ascii=False)
    r = requests.post(
        f"https://{client.domain}/wiki/api/v2/pages",
        json={
            "spaceId": SANDBOX_SPACE_ID,
            "status": "current",
            "title": title,
            "parentId": SANDBOX_FOLDER_ID,
            "body": {"representation": "atlas_doc_format", "value": adf},
            "subType": "live",
        },
        headers=client.headers,
    )
    assert r.status_code == 200, f"Failed to create live doc: {r.text[:200]}"
    data = r.json()
    yield {"page_id": data["id"], "title": title}
    with contextlib.suppress(Exception):
        client.delete_page(data["id"])


# =============================================================================
# 1. Page (regular) -- Full ADF CRUD + structural ops
# =============================================================================


class TestPageType:
    """Full CRUD and structural ops on regular pages."""

    def test_read_adf(self, client, test_page) -> None:
        page = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        assert adf["type"] == "doc"
        assert len(adf["content"]) >= 5

    def test_adf_to_markdown(self, client, test_page) -> None:
        from atlassian_tools.confluence_client.converter_adf import adf_to_markdown

        page = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        md = adf_to_markdown(adf)
        assert "# E2E Test Page" in md
        assert "```python" in md
        assert "- Item 1" in md
        assert "| Name" in md

    def test_create_roundtrip(self, client) -> None:
        from atlassian_tools.confluence_client.converter_adf import (
            adf_to_markdown,
            markdown_to_adf,
        )

        original_md = "# Roundtrip\n\nHello.\n\n- A\n- B\n\n```bash\necho hi\n```"
        adf = markdown_to_adf(original_md)
        title = f"[test] roundtrip-{_ts()}"
        page_id = None
        try:
            created = client.create_page(
                space_key=SANDBOX_SPACE_KEY,
                title=title,
                body_value=json.dumps(adf, ensure_ascii=False),
                body_representation="atlas_doc_format",
                parent_id=SANDBOX_FOLDER_ID,
            )
            page_id = created["id"]
            retrieved = client.get_page(page_id, body_format="atlas_doc_format")
            md = adf_to_markdown(
                json.loads(retrieved["body"]["atlas_doc_format"]["value"])
            )
            assert "# Roundtrip" in md
            assert "Hello" in md
            assert "- A" in md
        finally:
            if page_id:
                with contextlib.suppress(Exception):
                    client.delete_page(page_id)

    def test_create_with_full_width(self, client) -> None:
        """Create a page and verify it gets full-width appearance."""
        from atlassian_tools.confluence_client.converter_adf import markdown_to_adf

        adf = markdown_to_adf("# Full Width Test\n\nThis page should be full width.")
        title = f"[test] fullwidth-{_ts()}"
        page_id = None
        try:
            created = client.create_page(
                space_key=SANDBOX_SPACE_KEY,
                title=title,
                body_value=json.dumps(adf, ensure_ascii=False),
                body_representation="atlas_doc_format",
                parent_id=SANDBOX_FOLDER_ID,
            )
            page_id = created["id"]

            # Set page appearance to full-width
            client.set_page_appearance(page_id, "full-width")

            # Verify by reading the property back
            prop_url = (
                f"https://{client.domain}/wiki/rest/api"
                f"/content/{page_id}/property/content-appearance-published"
            )
            prop = client._request("GET", prop_url)
            assert prop["value"]["contentWidth"] == "full-width"

            # Verify updating the width to default also works
            client.set_page_appearance(page_id, "default")
            prop = client._request("GET", prop_url)
            assert prop["value"]["contentWidth"] == "default"

            # Set back to full-width
            client.set_page_appearance(page_id, "full-width")
            prop = client._request("GET", prop_url)
            assert prop["value"]["contentWidth"] == "full-width"
        finally:
            if page_id:
                with contextlib.suppress(Exception):
                    client.delete_page(page_id)

    def test_update_content(self, client, test_page) -> None:
        from atlassian_tools.confluence_client.converter_adf import (
            adf_to_markdown,
            markdown_to_adf,
        )

        new_adf = markdown_to_adf("# Updated\n\nNew paragraph.")
        page = client.get_page(test_page["page_id"], include_body=False)
        client.update_page(
            page_id=test_page["page_id"],
            title=page["title"],
            body_value=json.dumps(new_adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        updated = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        md = adf_to_markdown(json.loads(updated["body"]["atlas_doc_format"]["value"]))
        assert "Updated" in md
        assert "New paragraph" in md

    def test_retrieve_saves_locally(self, commands, test_page) -> None:
        result = commands.retrieve_page(test_page["page_id"], force=True)
        path = Path(result["path"])
        assert (path / "metadata.json").exists()
        assert len(list(path.glob("*.adf.json"))) >= 1
        assert len(list(path.glob("*.md"))) >= 1

    def test_add_table_row(self, client, test_page) -> None:
        from atlassian_tools.confluence_client.converter_adf import adf_to_markdown
        from atlassian_tools.confluence_client.structural_ops import add_table_row

        page = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        adf = add_table_row(adf, ["new_k", "new_v"])
        client.update_page(
            page_id=test_page["page_id"],
            title=page["title"],
            body_value=json.dumps(adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        updated = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        md = adf_to_markdown(json.loads(updated["body"]["atlas_doc_format"]["value"]))
        assert "new_k" in md

    def test_add_list_item(self, client, test_page) -> None:
        from atlassian_tools.confluence_client.converter_adf import adf_to_markdown
        from atlassian_tools.confluence_client.structural_ops import add_list_item

        page = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        adf = add_list_item(adf, ["Item 3"])
        client.update_page(
            page_id=test_page["page_id"],
            title=page["title"],
            body_value=json.dumps(adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        updated = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        md = adf_to_markdown(json.loads(updated["body"]["atlas_doc_format"]["value"]))
        assert "Item 3" in md

    def test_insert_section(self, client, test_page) -> None:
        from atlassian_tools.confluence_client.converter_adf import adf_to_markdown
        from atlassian_tools.confluence_client.structural_ops import insert_section

        page = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        adf = insert_section(adf, "E2E Test", "Injected paragraph")
        client.update_page(
            page_id=test_page["page_id"],
            title=page["title"],
            body_value=json.dumps(adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        updated = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        md = adf_to_markdown(json.loads(updated["body"]["atlas_doc_format"]["value"]))
        assert "Injected paragraph" in md

    def test_add_panel(self, client, test_page) -> None:
        from atlassian_tools.confluence_client.converter_adf import adf_to_markdown
        from atlassian_tools.confluence_client.structural_ops import add_panel

        page = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        adf = add_panel(adf, "info", "E2E panel content")
        client.update_page(
            page_id=test_page["page_id"],
            title=page["title"],
            body_value=json.dumps(adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        updated = client.get_page(test_page["page_id"], body_format="atlas_doc_format")
        md = adf_to_markdown(json.loads(updated["body"]["atlas_doc_format"]["value"]))
        assert "E2E panel content" in md


# =============================================================================
# 2. Live Doc -- Full ADF CRUD (same API as Page, subtype=live)
# =============================================================================


class TestLiveDocType:
    """Verify live docs work identically to regular pages for ADF ops."""

    def test_read_adf(self, client, test_live_doc) -> None:
        page = client.get_page(test_live_doc["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        assert adf["type"] == "doc"
        assert len(adf["content"]) >= 1

    def test_adf_to_markdown(self, client, test_live_doc) -> None:
        from atlassian_tools.confluence_client.converter_adf import adf_to_markdown

        page = client.get_page(test_live_doc["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        md = adf_to_markdown(adf)
        assert "E2E Test Page" in md

    def test_update_live_doc(self, client, test_live_doc) -> None:
        from atlassian_tools.confluence_client.converter_adf import (
            adf_to_markdown,
            markdown_to_adf,
        )

        new_adf = markdown_to_adf("# Live Doc Updated\n\nEdited live doc.")
        page = client.get_page(test_live_doc["page_id"], include_body=False)
        client.update_page(
            page_id=test_live_doc["page_id"],
            title=page["title"],
            body_value=json.dumps(new_adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        updated = client.get_page(
            test_live_doc["page_id"], body_format="atlas_doc_format"
        )
        md = adf_to_markdown(json.loads(updated["body"]["atlas_doc_format"]["value"]))
        assert "Live Doc Updated" in md

    def test_structural_op_on_live_doc(self, client, test_live_doc) -> None:
        from atlassian_tools.confluence_client.converter_adf import adf_to_markdown
        from atlassian_tools.confluence_client.structural_ops import add_expand

        page = client.get_page(test_live_doc["page_id"], body_format="atlas_doc_format")
        adf = json.loads(page["body"]["atlas_doc_format"]["value"])
        adf = add_expand(adf, "Live Expand", "Hidden in live doc")
        client.update_page(
            page_id=test_live_doc["page_id"],
            title=page["title"],
            body_value=json.dumps(adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        updated = client.get_page(
            test_live_doc["page_id"], body_format="atlas_doc_format"
        )
        md = adf_to_markdown(json.loads(updated["body"]["atlas_doc_format"]["value"]))
        assert "Hidden in live doc" in md or "Live Expand" in md


# =============================================================================
# 3. Whiteboard -- Metadata only (no ADF body)
# =============================================================================


class TestWhiteboardType:
    """Whiteboard CRD (Create/Read/Delete -- Update not supported by API)."""

    def test_read_existing(self, client) -> None:
        data = client.get_content("whiteboard", WHITEBOARD_SANDBOX_ID)
        assert data["type"] == "whiteboard"
        assert data["title"] == "Whiteboard sandbox"

    def test_crud_lifecycle(self, client) -> None:
        """Create, read, delete a whiteboard."""
        created = client.create_content(
            "whiteboard",
            SANDBOX_SPACE_ID,
            f"[test] wb-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
        )
        wb_id = created["id"]
        assert created["title"].startswith("[test]")

        read = client.get_content("whiteboard", wb_id)
        assert read["id"] == wb_id

        assert client.delete_content("whiteboard", wb_id) is True

    def test_create_with_template(self, client) -> None:
        """Create whiteboard with a template key."""
        created = client.create_content(
            "whiteboard",
            SANDBOX_SPACE_ID,
            f"[test] wb-template-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
            template_key="kanban-board",
        )
        wb_id = created["id"]
        assert created["title"].startswith("[test]")
        with contextlib.suppress(Exception):
            client.delete_content("whiteboard", wb_id)

    def test_page_api_returns_404(self, client) -> None:
        from atlassian_tools.confluence_client.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            client.get_page(WHITEBOARD_SANDBOX_ID)


# =============================================================================
# 4. Database -- Metadata only (no ADF body)
# =============================================================================


class TestDatabaseType:
    """Database CRD (Create/Read/Delete -- Update not supported by API)."""

    def test_read_existing(self, client) -> None:
        data = client.get_content("database", DATABASE_SANDBOX_ID)
        assert data["type"] == "database"
        assert data["title"] == "Database sandbox"

    def test_crud_lifecycle(self, client) -> None:
        created = client.create_content(
            "database",
            SANDBOX_SPACE_ID,
            f"[test] db-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
        )
        db_id = created["id"]
        assert created["title"].startswith("[test]")

        read = client.get_content("database", db_id)
        assert read["id"] == db_id

        assert client.delete_content("database", db_id) is True

    def test_page_api_returns_404(self, client) -> None:
        from atlassian_tools.confluence_client.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            client.get_page(DATABASE_SANDBOX_ID)


# =============================================================================
# 5. Smart Link / Embed -- Metadata only (no ADF body)
# =============================================================================


class TestSmartLinkType:
    """Smart Link (embed) CRD (Create/Read/Delete -- Update not supported by API)."""

    def test_read_existing(self, client) -> None:
        data = client.get_content("embed", SMART_LINK_SANDBOX_ID)
        assert data["type"] == "embed"
        assert data["title"] == "Smart Link sandbox"

    def test_crud_lifecycle(self, client) -> None:
        created = client.create_content(
            "embed",
            SANDBOX_SPACE_ID,
            f"[test] sl-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
            embed_url="https://github.com/trend-ai-taskforce/ai-skill-marketplace",
        )
        sl_id = created["id"]
        assert created["title"].startswith("[test]")

        read = client.get_content("embed", sl_id)
        assert read["id"] == sl_id

        assert client.delete_content("embed", sl_id) is True

    def test_embed_url_in_response(self, client) -> None:
        """Verify embedUrl is returned in GET response."""
        test_url = "https://www.atlassian.com"
        created = client.create_content(
            "embed",
            SANDBOX_SPACE_ID,
            f"[test] sl-url-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
            embed_url=test_url,
        )
        sl_id = created["id"]
        try:
            read = client.get_content("embed", sl_id)
            assert read.get("embedUrl") == test_url
        finally:
            with contextlib.suppress(Exception):
                client.delete_content("embed", sl_id)

    def test_update_embed_title(self, client) -> None:
        """Smart Link title can be updated via v1 API."""
        created = client.create_content(
            "embed",
            SANDBOX_SPACE_ID,
            f"[test] sl-rename-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
            embed_url="https://example.com",
        )
        sl_id = created["id"]
        try:
            updated = client.update_embed(sl_id, title="[test] sl-RENAMED")
            assert updated["title"] == "[test] sl-RENAMED"

            # Verify via v2 GET
            read = client.get_content("embed", sl_id)
            assert read["title"] == "[test] sl-RENAMED"
            assert read["embedUrl"] == "https://example.com"  # URL unchanged
        finally:
            with contextlib.suppress(Exception):
                client.delete_content("embed", sl_id)

    def test_page_api_returns_404(self, client) -> None:
        from atlassian_tools.confluence_client.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            client.get_page(SMART_LINK_SANDBOX_ID)


# =============================================================================
# 6. Folder -- Content tree organizer
# =============================================================================


class TestFolderType:
    """Folder CRD (Create/Read/Delete)."""

    def test_crud_lifecycle(self, client) -> None:
        created = client.create_content(
            "folder",
            SANDBOX_SPACE_ID,
            f"[test] folder-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
        )
        folder_id = created["id"]
        assert created["title"].startswith("[test]")

        read = client.get_content("folder", folder_id)
        assert read["id"] == folder_id

        assert client.delete_content("folder", folder_id) is True

    def test_create_page_under_folder(self, client) -> None:
        """Create a folder, then a page inside it."""
        folder = client.create_content(
            "folder",
            SANDBOX_SPACE_ID,
            f"[test] parent-folder-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
        )
        folder_id = folder["id"]
        page_id = None
        try:
            from atlassian_tools.confluence_client.converter_adf import markdown_to_adf

            adf = markdown_to_adf("# Child Page\n\nInside a folder.")
            page = client.create_page(
                space_key=SANDBOX_SPACE_KEY,
                title=f"[test] child-in-folder-{_ts()}",
                body_value=json.dumps(adf),
                body_representation="atlas_doc_format",
                parent_id=folder_id,
            )
            page_id = page["id"]
            assert page["parentId"] == folder_id
        finally:
            if page_id:
                with contextlib.suppress(Exception):
                    client.delete_page(page_id)
            with contextlib.suppress(Exception):
                client.delete_content("folder", folder_id)


# =============================================================================
# Cross-type: CQL search finds all content types
# =============================================================================


class TestCrossType:
    """Verify CQL search can discover all content types."""

    def test_search_finds_all_sandbox_types(self, client) -> None:
        import requests

        r = requests.get(
            f"https://{client.domain}/wiki/rest/api/search",
            params={"cql": f"ancestor = {SANDBOX_FOLDER_ID}", "limit": 10},
            headers=client.headers,
        )
        assert r.status_code == 200
        results = r.json().get("results", [])
        types_found = {res.get("content", {}).get("type") for res in results}
        # Should find at least page + one other type
        assert "page" in types_found
        assert len(types_found) >= 2


# =============================================================================
# 8. Confluence Labels
# =============================================================================


class TestLabels:
    """Label CRUD on pages."""

    def test_labels_crud(self, client, test_page) -> None:
        page_id = test_page["page_id"]

        # Add labels
        client.add_page_labels(page_id, ["test-label-a", "test-label-b"])

        # List labels
        labels = client.get_page_labels(page_id)
        names = {lbl["name"] for lbl in labels}
        assert "test-label-a" in names
        assert "test-label-b" in names

        # Remove one label (v1 API uses label name, not id)
        client.remove_page_label(page_id, "test-label-a")

        # Verify removal
        labels_after = client.get_page_labels(page_id)
        names_after = {lbl["name"] for lbl in labels_after}
        assert "test-label-a" not in names_after
        assert "test-label-b" in names_after

        # Clean up
        client.remove_page_label(page_id, "test-label-b")


# =============================================================================
# 9. Confluence Footer Comments
# =============================================================================


class TestFooterComments:
    """Footer comments on pages."""

    def test_add_and_list_comment(self, client, test_page) -> None:
        from atlassian_tools.confluence_client.converter_adf import markdown_to_adf

        page_id = test_page["page_id"]
        adf = markdown_to_adf(f"Test comment at {_ts()}")
        client.add_page_comment(page_id, json.dumps(adf))

        comments = client.get_page_comments(page_id)
        assert len(comments) >= 1


# =============================================================================
# 10. Confluence Spaces
# =============================================================================


class TestSpaces:
    """Space listing."""

    def test_list_spaces(self, client) -> None:
        spaces = client.list_spaces(limit=10)
        assert len(spaces) >= 1
        # Verify get_space_by_key works (sandbox space may not be in first page)
        sandbox_space = client.get_space_by_key(SANDBOX_SPACE_KEY)
        assert len(sandbox_space.get("results", [])) == 1
        assert sandbox_space["results"][0]["key"] == SANDBOX_SPACE_KEY


# =============================================================================
# 11. Jira -- Issue Links, Watchers, Worklogs, Attachments
# =============================================================================

JIRA_PROJECT_KEY = "DEPOT"


@pytest.fixture(scope="session")
def jira_client():
    _skip_if_no_credentials()
    from atlassian_tools.jira_client.client import JiraClient

    return JiraClient(
        os.environ["ATLASSIAN_DOMAIN"],
        os.environ["ATLASSIAN_EMAIL"],
        os.environ["ATLASSIAN_API_TOKEN"],
    )


@pytest.fixture()
def jira_test_issue(jira_client):
    """Create a temporary Jira issue for testing."""
    types = jira_client.get_issue_types(JIRA_PROJECT_KEY)
    # Use first available type (project may not have "Task")
    issue_type = types[0]
    created = jira_client.create_issue(
        project_key=JIRA_PROJECT_KEY,
        issue_type_id=issue_type["id"],
        summary=f"[test] e2e-{_ts()}",
        description={
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [{"type": "text", "text": "E2E test issue"}],
                }
            ],
        },
    )
    yield created
    with contextlib.suppress(Exception):
        jira_client.delete_issue(created["key"])


class TestJiraIssueLinks:
    """Issue link CRUD."""

    def test_link_types(self, jira_client) -> None:
        types = jira_client.get_issue_link_types()
        assert len(types) >= 1
        names = {t["name"] for t in types}
        assert "Relates" in names or "relates to" in str(types).lower()

    def test_link_crud(self, jira_client, jira_test_issue) -> None:
        """Create two issues, link them, verify, unlink."""
        issue_a = jira_test_issue
        types = jira_client.get_issue_types(JIRA_PROJECT_KEY)
        issue_b = jira_client.create_issue(
            project_key=JIRA_PROJECT_KEY,
            issue_type_id=types[0]["id"],
            summary=f"[test] link-target-{_ts()}",
            description={
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": "link target"}],
                    }
                ],
            },
        )
        try:
            # Create link
            jira_client.create_issue_link("Relates", issue_a["key"], issue_b["key"])

            # Verify link appears in issue
            issue_data = jira_client.get_issue(issue_a["key"])
            links = issue_data.get("fields", {}).get("issuelinks", [])
            assert len(links) >= 1

            # Delete link
            link_id = links[0]["id"]
            assert jira_client.delete_issue_link(link_id) is True
        finally:
            with contextlib.suppress(Exception):
                jira_client.delete_issue(issue_b["key"])


class TestJiraWatchers:
    """Watcher operations."""

    def test_watch_unwatch(self, jira_client, jira_test_issue) -> None:
        issue_key = jira_test_issue["key"]
        me = jira_client.get_current_user()
        my_id = me["accountId"]

        # Add self as watcher
        jira_client.add_watcher(issue_key, my_id)

        # List watchers
        data = jira_client.get_watchers(issue_key)
        watcher_ids = [w.get("accountId") for w in data.get("watchers", [])]
        assert my_id in watcher_ids

        # Remove self
        jira_client.remove_watcher(issue_key, my_id)


class TestJiraWorklogs:
    """Worklog operations."""

    def test_add_and_list_worklog(self, jira_client, jira_test_issue) -> None:
        from atlassian_tools.jira_client.exceptions import JiraAPIError

        issue_key = jira_test_issue["key"]

        # Add worklog (may fail if project doesn't allow time tracking)
        try:
            result = jira_client.add_worklog(issue_key, "1h", "E2E test worklog")
        except (JiraAPIError, Exception) as e:
            if "permission" in str(e).lower() or "worklog" in str(e).lower():
                pytest.skip(f"Worklog not permitted on {JIRA_PROJECT_KEY}: {e}")
            raise
        assert result.get("timeSpent") == "1h"

        # List worklogs
        worklogs = jira_client.get_worklogs(issue_key)
        assert len(worklogs) >= 1
        assert worklogs[-1]["timeSpent"] == "1h"


class TestJiraAttachments:
    """Attachment upload."""

    def test_upload_attachment(self, jira_client, jira_test_issue) -> None:
        issue_key = jira_test_issue["key"]

        # Create temp file
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w") as f:
            f.write("E2E test attachment content")
            tmp_path = f.name

        try:
            result = jira_client.upload_attachment(issue_key, tmp_path)
            assert len(result) >= 1
            assert result[0].get("filename", "").endswith(".txt")
        finally:
            os.unlink(tmp_path)


# =============================================================================
# URL Resolver (offline test, included for completeness)
# =============================================================================


class TestUrlResolverIntegration:
    def test_resolve_produces_numeric(self) -> None:
        from atlassian_tools.confluence_client.url_resolver import resolve_tiny_url

        result = resolve_tiny_url("https://example.atlassian.net/wiki/x/Fc1bBw")
        assert result is not None
        assert result.isdigit()


# =============================================================================
# E2E: Image & UX Improvements (Issues #1-#9)
# =============================================================================


@pytest.fixture
def test_png_file(test_png: Path) -> Path:
    """Alias for the shared conftest ``test_png`` fixture.

    Kept under this name for parity with references elsewhere in this file.
    The underlying PNG-generation logic lives in ``tests/conftest.py``.
    """
    return test_png


class TestImageImprovements:
    """E2E tests for all 9 image & UX improvements."""

    def test_upload_test_png(self, client, test_page, test_png_file) -> None:
        """Phase 0: Verify our test PNG uploads successfully."""
        result = client.upload_attachment(
            test_page["page_id"], str(test_png_file), comment="test image"
        )
        assert result.get("id") or result.get("results")

    # -----------------------------------------------------------------
    # Issue #9: --width full + table full-width layout
    # -----------------------------------------------------------------

    def test_create_applies_table_full_width(self, client) -> None:
        """create with --width full (default) applies full-width to tables."""
        from atlassian_tools.confluence_client.converter_adf import markdown_to_adf
        from atlassian_tools.confluence_client.page_layout import apply_table_layout

        md = "# Table Test\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n| C | D |\n|---|---|\n| 3 | 4 |"
        adf = markdown_to_adf(md)
        adf = apply_table_layout(adf, layout="full-width")
        adf_body = json.dumps(adf, ensure_ascii=False)

        title = f"[test] create-table-fw-{_ts()}"
        page_id = None
        try:
            created = client.create_page(
                space_key=SANDBOX_SPACE_KEY,
                title=title,
                body_value=adf_body,
                body_representation="atlas_doc_format",
                parent_id=SANDBOX_FOLDER_ID,
            )
            page_id = created["id"]
            client.set_page_appearance(page_id, "full-width")

            # Verify page appearance
            prop_url = (
                f"https://{client.domain}/wiki/rest/api"
                f"/content/{page_id}/property/content-appearance-published"
            )
            prop = client._request("GET", prop_url)
            assert prop["value"]["contentWidth"] == "full-width"

            # Verify tables in ADF have full-width layout
            retrieved = client.get_page(page_id, body_format="atlas_doc_format")
            retrieved_adf = json.loads(retrieved["body"]["atlas_doc_format"]["value"])
            tables = [n for n in retrieved_adf["content"] if n["type"] == "table"]
            assert len(tables) == 2, f"Expected 2 tables, got {len(tables)}"
            for i, t in enumerate(tables):
                layout = t.get("attrs", {}).get("layout", "")
                assert layout == "full-width", (
                    f"Table {i} layout={layout!r}, expected 'full-width'"
                )
        finally:
            if page_id:
                with contextlib.suppress(Exception):
                    client.delete_page(page_id)

    def test_update_applies_table_full_width(self, client, test_page) -> None:
        """update with --width full applies full-width to tables."""
        from atlassian_tools.confluence_client.converter_adf import markdown_to_adf
        from atlassian_tools.confluence_client.page_layout import apply_table_layout

        page_id = test_page["page_id"]

        md = "# Update FW\n\n| X | Y |\n|---|---|\n| a | b |"
        adf = markdown_to_adf(md)
        adf = apply_table_layout(adf, layout="full-width")

        page = client.get_page(page_id, include_body=False)
        client.update_page(
            page_id=page_id,
            title=page["title"],
            body_value=json.dumps(adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        client.set_page_appearance(page_id, "full-width")

        # Verify page appearance
        prop_url = (
            f"https://{client.domain}/wiki/rest/api"
            f"/content/{page_id}/property/content-appearance-published"
        )
        prop = client._request("GET", prop_url)
        assert prop["value"]["contentWidth"] == "full-width"

        # Verify table layout in ADF
        updated = client.get_page(page_id, body_format="atlas_doc_format")
        updated_adf = json.loads(updated["body"]["atlas_doc_format"]["value"])
        tables = [n for n in updated_adf["content"] if n["type"] == "table"]
        assert len(tables) >= 1
        assert tables[0].get("attrs", {}).get("layout") == "full-width"

    def test_width_default_no_table_full_width(self, client, test_page) -> None:
        """--width default should NOT apply full-width to tables."""
        from atlassian_tools.confluence_client.converter_adf import markdown_to_adf

        page_id = test_page["page_id"]

        md = "# Default Width\n\n| P | Q |\n|---|---|\n| 1 | 2 |"
        adf = markdown_to_adf(md)
        # Deliberately NOT calling apply_table_layout

        page = client.get_page(page_id, include_body=False)
        client.update_page(
            page_id=page_id,
            title=page["title"],
            body_value=json.dumps(adf, ensure_ascii=False),
            current_version=page["version"]["number"],
            body_representation="atlas_doc_format",
        )
        client.set_page_appearance(page_id, "default")

        updated = client.get_page(page_id, body_format="atlas_doc_format")
        updated_adf = json.loads(updated["body"]["atlas_doc_format"]["value"])
        tables = [n for n in updated_adf["content"] if n["type"] == "table"]
        for t in tables:
            layout = t.get("attrs", {}).get("layout", "")
            assert layout != "full-width", (
                "Table should not be full-width with --width default"
            )
