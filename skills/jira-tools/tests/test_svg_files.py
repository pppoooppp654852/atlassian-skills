from __future__ import annotations

import argparse
import copy
import json
import re
import uuid
from pathlib import Path
from typing import Any

import pytest
from atlassian_tools import confluence_cli
from atlassian_tools.confluence_client import svg_files
from atlassian_tools.confluence_client.commands import ConfluenceCommands
from atlassian_tools.confluence_client.converter_adf import adf_to_markdown, markdown_to_adf
from atlassian_tools.confluence_client.storage import PageStorage

PAGE = "100"


def _svg(label: str, width: int = 300, height: int = 120) -> bytes:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">\n'
        f'  <rect x="10" y="10" width="120" height="50"/>\n'
        f'  <text x="20" y="40">{label}</text>\n'
        "</svg>\n"
    ).encode()


def _image(file_id: str, alt: str, width: int = 300, height: int = 120, display: int | None = None) -> dict[str, Any]:
    attrs = {"layout": "center", "width": display or width, "widthType": "pixel"}
    return {
        "type": "mediaSingle",
        "attrs": attrs,
        "content": [{"type": "media", "attrs": {
            "width": width, "id": file_id, "collection": f"contentId-{PAGE}",
            "type": "file", "height": height, "alt": alt,
        }}],
    }


def _para(text: str) -> dict[str, Any]:
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


class TestLocalize:
    def test_points_mapped_ids_at_their_files_only(self) -> None:
        adf = {"type": "doc", "version": 1, "content": [_image("f-svg", "Flow"), _image("f-png", "Chart")]}
        md = svg_files.localize(adf_to_markdown(adf), {"f-svg": "attachments/flow.svg"})
        assert "![Flow](attachments/flow.svg)<!-- adf-media:" in md
        assert "![Chart](attachment)<!-- adf-media:" in md

    def test_path_with_spaces_is_wrapped(self) -> None:
        adf = {"type": "doc", "version": 1, "content": [_image("f1", "A")]}
        md = svg_files.localize(adf_to_markdown(adf), {"f1": "attachments/my flow.svg"})
        assert "![A](<attachments/my flow.svg>)<!-- adf-media:" in md

    @pytest.mark.parametrize("path", ["attachments/flow.svg", "attachments/my flow (v2).svg"])
    def test_localized_markdown_converts_back_to_the_same_adf(self, path: str) -> None:
        adf = {"type": "doc", "version": 1, "content": [
            _para("Before."), _image("f1", "Flow"), _image("f2", "Other", 600, 200, display=300),
            _para("After."),
        ]}
        plain = markdown_to_adf(adf_to_markdown(adf))
        assert markdown_to_adf(svg_files.localize(adf_to_markdown(adf), {"f1": path})) == plain

class TestFindEdited:
    def _md(self, file_id: str = "f1", path: str = "attachments/flow.svg") -> str:
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [_image(file_id, "Flow")]})
        return svg_files.localize(md, {file_id: path})

    def _setup(self, tmp_path: Path, data: bytes) -> dict[str, dict[str, str]]:
        (tmp_path / "attachments").mkdir()
        (tmp_path / "attachments" / "flow.svg").write_bytes(data)
        return {"f1": {"path": "attachments/flow.svg", "sha256": svg_files.sha256(_svg("A"))}}

    def test_unchanged_file_is_not_edited(self, tmp_path: Path) -> None:
        recorded = self._setup(tmp_path, _svg("A"))
        assert svg_files.find_edited(self._md(), tmp_path, recorded) == []

    def test_shown_twice_is_one_edit(self, tmp_path: Path) -> None:
        recorded = self._setup(tmp_path, _svg("B"))
        assert len(svg_files.find_edited(self._md() + "\n" + self._md(), tmp_path, recorded)) == 1

    @pytest.mark.parametrize(
        ("file_id", "path"),
        [("f9", "attachments/flow.svg"), ("f1", "elsewhere/flow.svg")],
        ids=["unrecorded id", "path not the one retrieve wrote"],
    )
    def test_references_retrieve_did_not_write_are_left_to_the_marker(
        self, tmp_path: Path, file_id: str, path: str
    ) -> None:
        recorded = self._setup(tmp_path, _svg("B"))
        (tmp_path / "elsewhere").mkdir()
        (tmp_path / "elsewhere" / "flow.svg").write_bytes(_svg("C"))
        assert svg_files.find_edited(self._md(file_id, path), tmp_path, recorded) == []

    def test_missing_file_is_left_to_the_marker(self, tmp_path: Path) -> None:
        recorded = {"f1": {"path": "attachments/flow.svg", "sha256": "x"}}
        assert svg_files.find_edited(self._md(), tmp_path, recorded) == []


class TestApplyUploads:
    def _meta(self, md: str) -> dict[str, Any]:
        return json.loads(re.search(r"adf-media: (\{.*\}) -->", md).group(1))

    def test_natural_size_image_takes_the_new_file_size(self) -> None:
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [_image("old", "Flow")]})
        out = svg_files.apply_uploads(md, [{"status": "uploaded", "file_id": "old", "new_id": "new"}])
        meta = self._meta(out)
        assert meta["attrs"] == {"layout": "center"}
        media = meta["content"][0]["attrs"]
        assert media["id"] == "new" and "width" not in media and "height" not in media
        (node,) = markdown_to_adf(out)["content"]
        assert node["content"][0]["attrs"]["alt"] == "Flow"

    @pytest.mark.parametrize(
        ("width", "column", "attrs"),
        [(500, 760, {"layout": "center", "width": 500, "widthType": "pixel"}),
         (1080, 760, {"layout": "full-width", "width": 1080, "widthType": "pixel"}),
         (2400, 760, {"layout": "full-width", "width": 1800, "widthType": "pixel"}),
         (1080, 1800, {"layout": "center", "width": 1080, "widthType": "pixel"})],
    )
    def test_natural_size_image_takes_the_new_width_breaking_out_of_a_narrower_column(
        self, width: int, column: int, attrs: dict[str, Any]
    ) -> None:
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [_image("old", "Flow")]})
        upload = {"status": "uploaded", "file_id": "old", "new_id": "new", "data": _svg("x", width, 590)}
        assert self._meta(svg_files.apply_uploads(md, [upload], column))["attrs"] == attrs

    def test_custom_display_width_wider_than_the_column_breaks_out(self) -> None:
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [_image("old", "Flow", display=1000)]})
        meta = self._meta(svg_files.apply_uploads(md, [{"status": "uploaded", "file_id": "old", "new_id": "new"}], 760))
        assert meta["attrs"] == {"layout": "full-width", "width": 1000, "widthType": "pixel"}

    def test_breakout_image_returns_to_the_column_when_the_new_version_fits(self) -> None:
        image = _image("old", "Flow", width=1080)
        image["attrs"]["layout"] = "full-width"
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [image]})
        upload = {"status": "uploaded", "file_id": "old", "new_id": "new", "data": _svg("x", 600, 300)}
        assert self._meta(svg_files.apply_uploads(md, [upload], 760))["attrs"] == {
            "layout": "center", "width": 600, "widthType": "pixel"}

    def test_percentage_width_is_left_alone(self) -> None:
        image = _image("old", "Flow")
        image["attrs"] = {"layout": "center", "width": 50, "widthType": "percentage"}
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [image]})
        meta = self._meta(svg_files.apply_uploads(md, [{"status": "uploaded", "file_id": "old", "new_id": "new"}], 760))
        assert meta["attrs"] == {"layout": "center", "width": 50, "widthType": "percentage"}

    def test_custom_display_width_is_kept(self) -> None:
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [_image("old", "Flow", display=150)]})
        meta = self._meta(svg_files.apply_uploads(md, [{"status": "uploaded", "file_id": "old", "new_id": "new"}]))
        assert meta["attrs"] == {"layout": "center", "width": 150, "widthType": "pixel"}

    def test_marker_already_on_the_new_id_is_also_cleared(self) -> None:
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [_image("new", "Flow")]})
        meta = self._meta(svg_files.apply_uploads(md, [{"status": "uploaded", "file_id": "old", "new_id": "new"}]))
        assert "width" not in meta["content"][0]["attrs"]

    def test_other_images_and_unchanged_uploads_are_untouched(self) -> None:
        md = adf_to_markdown({"type": "doc", "version": 1, "content": [_image("other", "X"), _image("old", "Y")]})
        assert svg_files.apply_uploads(md, [{"status": "unchanged", "file_id": "old"}]) == md
        out = svg_files.apply_uploads(md, [{"status": "uploaded", "file_id": "old", "new_id": "new"}])
        assert out.splitlines()[0] == md.splitlines()[0]


class TestDiffLines:
    def test_shows_path_and_changed_lines(self) -> None:
        lines = svg_files.diff_lines([
            {"status": "uploaded", "path": "attachments/flow.svg", "old_data": _svg("Billing"), "data": _svg("Payments")},
            {"status": "unchanged", "path": "attachments/other.svg"},
        ])
        assert lines == [
            "attachments/flow.svg:",
            "-  <text x=\"20\" y=\"40\">Billing</text>",
            "+  <text x=\"20\" y=\"40\">Payments</text>",
        ]


class FakeConfluence:
    domain = "example.atlassian.net"

    def __init__(self) -> None:
        self.pages: dict[str, dict[str, Any]] = {}
        self.attachments: dict[str, dict[str, Any]] = {}
        self.uploads: list[str] = []
        self.appearance: str | None = None

    def add_page(self, page_id: str, content: list[dict[str, Any]]) -> None:
        self.pages[page_id] = {"title": "SVG page", "version": 1, "adf": {"type": "doc", "version": 1, "content": content}}

    def add_attachment(self, title: str, data: bytes) -> str:
        file_id = str(uuid.uuid4())
        self.attachments[title] = {"id": f"att{len(self.attachments) + 1}", "versions": [(file_id, data)]}
        return file_id

    def current(self, title: str) -> tuple[str, bytes]:
        return self.attachments[title]["versions"][-1]

    def _title_of(self, file_id: str) -> str | None:
        for title, att in self.attachments.items():
            if any(fid == file_id for fid, _ in att["versions"]):
                return title
        return None

    def edit_page(self, old: str, new: str) -> None:
        page = self.pages[PAGE]
        page["adf"] = json.loads(json.dumps(page["adf"]).replace(old, new))
        page["version"] += 1

    def rendered(self, page_id: str = PAGE) -> dict[str, Any]:
        adf = copy.deepcopy(self.pages[page_id]["adf"])
        for node in _walk(adf):
            if node.get("type") != "media":
                continue
            attrs = node["attrs"]
            title = self._title_of(attrs.get("id", ""))
            if title is None:
                continue
            attrs["id"], data = self.current(title)
            if "width" not in attrs:
                m = re.search(rb'width="(\d+)" height="(\d+)"', data)
                attrs["width"], attrs["height"] = int(m.group(1)), int(m.group(2))
        return adf

    def get_page(self, page_id: str, include_body: bool = True, body_format: str = "storage") -> dict[str, Any]:
        page = self.pages[page_id]
        out = {"id": page_id, "title": page["title"], "status": "current", "version": {"number": page["version"]}}
        if include_body:
            out["body"] = {"atlas_doc_format": {"representation": "atlas_doc_format",
                                                "value": json.dumps(self.rendered(page_id))}}
        return out

    def update_page_auto(self, page_id: str, title: str | None = None, body_value: str | None = None,
                         version_message: str = "", body_format: str = "atlas_doc_format", **_: Any) -> dict[str, Any]:
        page = self.pages[page_id]
        page["adf"] = json.loads(body_value)
        page["version"] += 1
        return {"id": page_id, "title": title or page["title"], "version": {"number": page["version"]}}

    def get_page_appearance(self, page_id: str) -> str | None:
        return self.appearance

    def set_page_appearance(self, page_id: str, width: str) -> None:
        pass

    def list_attachments(self, page_id: str) -> list[dict[str, Any]]:
        return [
            {"id": att["id"], "title": title,
             "extensions": {"fileId": att["versions"][-1][0], "mediaType": "image/svg+xml"}}
            for title, att in self.attachments.items()
        ]

    def download_attachment(self, page_id: str, attachment_id: str) -> bytes:
        (att,) = [a for a in self.attachments.values() if a["id"] == attachment_id]
        return att["versions"][-1][1]

    def upload_attachment(self, page_id: str, file_path: str, comment: str = "",
                          filename: str | None = None) -> dict[str, Any]:
        title = filename or Path(file_path).name
        file_id = str(uuid.uuid4())
        self.attachments.setdefault(title, {"id": f"att{len(self.attachments) + 1}", "versions": []})
        self.attachments[title]["versions"].append((file_id, Path(file_path).read_bytes()))
        self.uploads.append(title)
        return {"id": self.attachments[title]["id"], "fileId": file_id, "title": title}


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for child in node.get("content") or []:
            yield from _walk(child)
    elif isinstance(node, list):
        for child in node:
            yield from _walk(child)


@pytest.fixture()
def site(tmp_path: Path) -> tuple[FakeConfluence, ConfluenceCommands]:
    fake = FakeConfluence()
    fid = fake.add_attachment("flow.svg", _svg("Billing"))
    fake.add_page(PAGE, [
        _para("Intro."), _para("Scope."), _para("Goals."), _para("Risks."), _para("Notes."),
        _para("Diagram below."), _image(fid, "Flow"), _para("Owner: Alice"),
    ])
    return fake, ConfluenceCommands(fake, storage=PageStorage(str(tmp_path / "cache")))


def _retrieve(commands: ConfluenceCommands) -> tuple[Path, list[str]]:
    result = commands.retrieve_page(PAGE, force=True)
    return Path(result["markdown_file"]), result["svg_files"]


def _update(commands: ConfluenceCommands, md: Path, capsys: pytest.CaptureFixture[str], width: str | None = None) -> str:
    args = argparse.Namespace(page_id=PAGE, file=str(md), title=None, message="m", width=width,
                              force=False, json=True)
    confluence_cli.cmd_update(commands, args)
    return capsys.readouterr().out


class TestRetrieve:
    def test_writes_each_shown_svg_and_points_the_markdown_at_it(self, site: Any) -> None:
        fake, commands = site
        md, files = _retrieve(commands)
        svg_path = md.parent / "attachments" / "flow.svg"
        assert files == [str(svg_path)]
        assert svg_path.read_bytes() == _svg("Billing")
        assert "![Flow](attachments/flow.svg)<!-- adf-media:" in md.read_text()

    def test_raster_images_and_unshown_svgs_are_not_downloaded(self, tmp_path: Path) -> None:
        fake = FakeConfluence()
        shown = fake.add_attachment("flow.svg", _svg("A"))
        fake.add_attachment("unused.svg", _svg("B"))
        fake.add_page(PAGE, [_image(shown, "Flow")])
        commands = ConfluenceCommands(fake, storage=PageStorage(str(tmp_path)))
        md, files = _retrieve(commands)
        assert [Path(f).name for f in files] == ["flow.svg"]
        assert not (md.parent / "attachments" / "unused.svg").exists()

    def test_svg_no_longer_shown_is_removed_on_the_next_retrieve(self, site: Any) -> None:
        fake, commands = site
        md, _ = _retrieve(commands)
        fake.pages[PAGE]["adf"]["content"] = [_para("Diagram removed.")]
        md, files = _retrieve(commands)
        assert files == [] and not (md.parent / "attachments" / "flow.svg").exists()

    def test_listing_failure_still_saves_the_page(self, site: Any) -> None:
        from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError

        fake, commands = site

        def boom(page_id: str) -> list[dict[str, Any]]:
            raise ConfluenceAPIError("API error 500")

        fake.list_attachments = boom
        md, files = _retrieve(commands)
        assert files == [] and "![Flow](attachment)" in md.read_text()


class TestRoundTrip:
    def test_edited_svg_goes_up_as_a_new_version_and_comes_back_identical(
        self, site: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake, commands = site
        md, (svg_path,) = _retrieve(commands)
        edited = Path(svg_path).read_bytes().replace(b"Billing", b"Payments")
        Path(svg_path).write_bytes(edited)

        out = _update(commands, md, capsys)

        assert fake.uploads == ["flow.svg"]
        assert fake.current("flow.svg")[1] == edited
        changes = json.loads(out.strip().splitlines()[-1])["data"]["changes"]
        assert "attachments/flow.svg:" in changes
        assert "-  <text x=\"20\" y=\"40\">Billing</text>" in changes
        assert "+  <text x=\"20\" y=\"40\">Payments</text>" in changes
        (media,) = [n for n in _walk(fake.pages[PAGE]["adf"]) if n.get("type") == "media"]
        assert media["attrs"]["id"] == fake.current("flow.svg")[0]
        assert "width" not in media["attrs"]
        md, (svg_path,) = _retrieve(commands)
        assert Path(svg_path).read_bytes() == edited

    def test_untouched_svg_uploads_nothing(self, site: Any, capsys: pytest.CaptureFixture[str]) -> None:
        fake, commands = site
        md, _ = _retrieve(commands)
        md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")
        out = _update(commands, md, capsys)
        assert fake.uploads == []
        assert "Owner: Bob" in json.dumps(fake.pages[PAGE]["adf"])
        assert "attachments/" not in json.loads(out.strip().splitlines()[-1])["data"]["changes"]

    def test_noop_update_changes_nothing(self, site: Any, capsys: pytest.CaptureFixture[str]) -> None:
        fake, commands = site
        md, _ = _retrieve(commands)
        _update(commands, md, capsys)
        assert fake.uploads == []
        assert fake.rendered() == json.loads(fake.get_page(PAGE)["body"]["atlas_doc_format"]["value"])

    def test_resized_svg_takes_its_new_size(self, site: Any, capsys: pytest.CaptureFixture[str]) -> None:
        fake, commands = site
        md, (svg_path,) = _retrieve(commands)
        Path(svg_path).write_bytes(_svg("Billing", 400, 400))
        _update(commands, md, capsys)
        (media,) = [n for n in _walk(fake.rendered()) if n.get("type") == "media"]
        assert (media["attrs"]["width"], media["attrs"]["height"]) == (400, 400)

    @pytest.mark.parametrize(
        ("appearance", "width", "layout"),
        [(None, None, "full-width"), ("fixed-width", None, "full-width"), ("full-width", None, "center"),
         ("max", None, "center"), ("fixed-width", "full", "center"), ("full-width", "narrow", "full-width")],
    )
    def test_svg_wider_than_a_fixed_width_column_breaks_out_at_its_own_width(
        self, site: Any, capsys: pytest.CaptureFixture[str], appearance: str | None, width: str | None, layout: str
    ) -> None:
        fake, commands = site
        fake.appearance = appearance
        md, (svg_path,) = _retrieve(commands)
        Path(svg_path).write_bytes(_svg("Billing", 1080, 590))
        _update(commands, md, capsys, width)
        (node,) = [n for n in _walk(fake.pages[PAGE]["adf"]) if n.get("type") == "mediaSingle"]
        assert node["attrs"] == {"layout": layout, "width": 1080, "widthType": "pixel"}

    def test_svg_replaced_by_someone_else_stops_before_saving(
        self, site: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake, commands = site
        md, (svg_path,) = _retrieve(commands)
        theirs = _svg("Ledger")
        fake.attachments["flow.svg"]["versions"].append((str(uuid.uuid4()), theirs))
        version = fake.pages[PAGE]["version"]
        Path(svg_path).write_bytes(_svg("Payments"))

        with pytest.raises(SystemExit) as exc:
            _update(commands, md, capsys)

        assert exc.value.code == 1
        assert "attachments/flow.svg was replaced on Confluence" in capsys.readouterr().out
        assert fake.uploads == [] and fake.current("flow.svg")[1] == theirs
        assert fake.pages[PAGE]["version"] == version

    def test_upload_without_a_file_id_stops_before_saving(
        self, site: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake, commands = site
        md, (svg_path,) = _retrieve(commands)
        version = fake.pages[PAGE]["version"]
        Path(svg_path).write_bytes(_svg("Payments"))
        fake.upload_attachment = lambda *a, **k: {"id": "att1", "title": "flow.svg"}

        with pytest.raises(SystemExit) as exc:
            _update(commands, md, capsys)

        assert exc.value.code == 1
        assert "SVG upload failed: attachments/flow.svg: upload returned no file id" in capsys.readouterr().out
        assert fake.pages[PAGE]["version"] == version

    def test_svg_edit_merges_with_someone_elses_text_edit(
        self, site: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake, commands = site
        md, (svg_path,) = _retrieve(commands)
        fake.edit_page("Intro.", "Intro, edited elsewhere.")
        md.write_text(md.read_text().replace("Owner: Alice", "Owner: Bob"), encoding="utf-8")
        Path(svg_path).write_bytes(_svg("Payments"))

        _update(commands, md, capsys)

        text = json.dumps(fake.pages[PAGE]["adf"])
        assert "Intro, edited elsewhere." in text and "Owner: Bob" in text
        assert fake.current("flow.svg")[1] == _svg("Payments")

    def test_retry_after_a_failed_save_does_not_upload_again(
        self, site: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake, commands = site
        md, (svg_path,) = _retrieve(commands)
        Path(svg_path).write_bytes(_svg("Payments"))
        real = fake.update_page_auto

        def fail(*a: Any, **k: Any) -> dict[str, Any]:
            from atlassian_tools.confluence_client.exceptions import ConfluenceAPIError

            raise ConfluenceAPIError("API error 500")

        fake.update_page_auto = fail
        commands.retry_api_call = lambda fn, *a, **k: fn()
        with pytest.raises(SystemExit):
            _update(commands, md, capsys)
        fake.update_page_auto = real

        _update(commands, md, capsys)
        assert fake.uploads == ["flow.svg"]
        assert fake.current("flow.svg")[1] == _svg("Payments")


class TestStorage:
    def test_body_less_save_keeps_the_svg_files(self, site: Any) -> None:
        fake, commands = site
        md, (svg_path,) = _retrieve(commands)
        commands.storage.save_page({"id": PAGE, "title": "SVG page", "version": {"number": 9}})
        assert Path(svg_path).is_file()
        assert commands.storage.svg_records(PAGE)

    def test_record_svg_upload_maps_both_ids_to_the_file(self, site: Any) -> None:
        fake, commands = site
        _retrieve(commands)
        (old,) = commands.storage.svg_records(PAGE)
        commands.storage.record_svg_upload(PAGE, old, "new-id", b"<svg/>")
        records = commands.storage.svg_records(PAGE)
        assert records[old] == records["new-id"] == {
            "path": "attachments/flow.svg", "sha256": svg_files.sha256(b"<svg/>"),
        }
