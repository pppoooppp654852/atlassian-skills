import contextlib
import json
import os
import tempfile
import time
from typing import Any

import pytest

pytestmark = pytest.mark.integration

SANDBOX_FOLDER_ID = os.environ.get("CONFLUENCE_SANDBOX_FOLDER_ID", "")
SANDBOX_SPACE_ID = os.environ.get("CONFLUENCE_SANDBOX_SPACE_ID", "")
SANDBOX_SPACE_KEY = os.environ.get("CONFLUENCE_SANDBOX_SPACE_KEY", "")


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


def _make_rich_adf() -> dict[str, Any]:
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
def test_live_doc(client):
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


class TestLiveDocType:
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

class TestWhiteboardType:
    def test_crud_lifecycle(self, client) -> None:
        created = client.create_content(
            "whiteboard",
            SANDBOX_SPACE_ID,
            f"[test] wb-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
        )
        wb_id = created["id"]
        assert created["title"].startswith("[test]")

        assert client.find_content(wb_id) == ("whiteboards", created["title"])

        assert client.delete_content("whiteboard", wb_id) is True

    def test_create_with_template(self, client) -> None:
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

class TestDatabaseType:
    def test_crud_lifecycle(self, client) -> None:
        created = client.create_content(
            "database",
            SANDBOX_SPACE_ID,
            f"[test] db-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
        )
        db_id = created["id"]
        assert created["title"].startswith("[test]")

        assert client.find_content(db_id) == ("databases", created["title"])

        assert client.delete_content("database", db_id) is True

class TestSmartLinkType:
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

        assert client.find_content(sl_id) == ("embeds", created["title"])

        assert client.delete_content("embed", sl_id) is True

    def test_embed_url_in_response(self, client) -> None:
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
            read = client._request("GET", f"{client.base_url}/embeds/{sl_id}")
            assert read.get("embedUrl") == test_url
        finally:
            with contextlib.suppress(Exception):
                client.delete_content("embed", sl_id)

class TestFolderType:
    def test_crud_lifecycle(self, client) -> None:
        created = client.create_content(
            "folder",
            SANDBOX_SPACE_ID,
            f"[test] folder-{_ts()}",
            parent_id=SANDBOX_FOLDER_ID,
        )
        folder_id = created["id"]
        assert created["title"].startswith("[test]")

        assert client.find_content(folder_id) == ("folders", created["title"])

        assert client.delete_content("folder", folder_id) is True

    def test_create_page_under_folder(self, client) -> None:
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


class TestSpaces:
    def test_list_spaces(self, client) -> None:
        spaces = client.list_spaces(limit=10)
        assert len(spaces) >= 1
        sandbox_space = client.get_space_by_key(SANDBOX_SPACE_KEY)
        assert len(sandbox_space.get("results", [])) == 1
        assert sandbox_space["results"][0]["key"] == SANDBOX_SPACE_KEY


JIRA_PROJECT_KEY = os.environ.get("JIRA_TEST_PROJECT_KEY", "")


@pytest.fixture(scope="session")
def jira_client():
    _skip_if_no_credentials()
    if not JIRA_PROJECT_KEY:
        pytest.skip("Missing env vars: JIRA_TEST_PROJECT_KEY")
    from atlassian_tools.jira_client.client import JiraClient

    return JiraClient(
        os.environ["ATLASSIAN_DOMAIN"],
        os.environ["ATLASSIAN_EMAIL"],
        os.environ["ATLASSIAN_API_TOKEN"],
    )


@pytest.fixture()
def jira_test_issue(jira_client):
    types = jira_client.get_issue_types(JIRA_PROJECT_KEY)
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
    def test_link_types(self, jira_client) -> None:
        types = jira_client.get_issue_link_types()
        assert len(types) >= 1
        names = {t["name"] for t in types}
        assert "Relates" in names or "relates to" in str(types).lower()

    def test_link_crud(self, jira_client, jira_test_issue) -> None:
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
            jira_client.create_issue_link("Relates", issue_a["key"], issue_b["key"])

            issue_data = jira_client.get_issue(issue_a["key"])
            links = issue_data.get("fields", {}).get("issuelinks", [])
            assert len(links) >= 1

            link_id = links[0]["id"]
            assert jira_client.delete_issue_link(link_id) is True
        finally:
            with contextlib.suppress(Exception):
                jira_client.delete_issue(issue_b["key"])


class TestJiraWatchers:
    def test_watch_unwatch(self, jira_client, jira_test_issue) -> None:
        issue_key = jira_test_issue["key"]
        me = jira_client.get_current_user()
        my_id = me["accountId"]

        jira_client.add_watcher(issue_key, my_id)

        data = jira_client.get_watchers(issue_key)
        watcher_ids = [w.get("accountId") for w in data.get("watchers", [])]
        assert my_id in watcher_ids

        jira_client.remove_watcher(issue_key, my_id)


class TestJiraWorklogs:
    def test_add_and_list_worklog(self, jira_client, jira_test_issue) -> None:
        from atlassian_tools.jira_client.exceptions import JiraAPIError

        issue_key = jira_test_issue["key"]

        try:
            result = jira_client.add_worklog(issue_key, "1h", "E2E test worklog")
        except (JiraAPIError, Exception) as e:
            if "permission" in str(e).lower() or "worklog" in str(e).lower():
                pytest.skip(f"Worklog not permitted on {JIRA_PROJECT_KEY}: {e}")
            raise
        assert result.get("timeSpent") == "1h"

        worklogs = jira_client.get_worklogs(issue_key)
        assert len(worklogs) >= 1
        assert worklogs[-1]["timeSpent"] == "1h"


class TestJiraAttachments:
    def test_upload_attachment(self, jira_client, jira_test_issue) -> None:
        issue_key = jira_test_issue["key"]

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w") as f:
            f.write("E2E test attachment content")
            tmp_path = f.name

        try:
            result = jira_client.upload_attachment(issue_key, tmp_path)
            assert len(result) >= 1
            assert result[0].get("filename", "").endswith(".txt")
        finally:
            os.unlink(tmp_path)


class TestImageImprovements:
    def test_create_applies_table_full_width(self, client) -> None:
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

            prop_url = (
                f"https://{client.domain}/wiki/rest/api"
                f"/content/{page_id}/property/content-appearance-published"
            )
            prop = client._request("GET", prop_url)
            assert prop["value"]["contentWidth"] == "full-width"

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

