# Changelog

## v4.0.12 (2026-12-16)

### Internal

- Removed the docstrings in `confluence_client/image_upload.py` that broke the
  repo's no-comments rule. No change in behavior.

## v4.0.11 (2026-12-16)

### Confluence and Jira

- Every request gives up after 10 s without a connection or 120 s without
  data, and the command fails with a "timed out" error. Requests had no
  timeout, so a connection that died mid-request (for example when the
  machine slept) left `update` waiting forever; one SVG upload hung for two
  hours.

## v4.0.10 (2026-12-10)

### Confluence

- `create`, `update` and the structural commands warn when an image's alt
  text holds a colon (`:` or `：`): Confluence Cloud drops such alt text on
  save. SKILL.md says to write alt text without one.

## v4.0.9 (2026-12-09)

### Confluence

- An SVG wider than a fixed-width page column (a new image or a new version)
  leaves the column: it is stored with layout `full-width` at its own width,
  up to 1800 px, so Confluence centers it and shrinks it only on a narrower
  screen. It used to be shrunk to 760 px, which made a landscape diagram's
  text too small to read. Raster images still fit the column.

## v4.0.8 (2026-12-07)

### Confluence

- Uploaded images and new SVG versions are centered and no wider than the
  page column: 760 px on a fixed-width page, 1800 px on a full-width one.
  Confluence stored them at their own width, so an image wider than the
  column stuck out to the right.
- `--width` sets the page width the way the Confluence editor does
  (`full-width`, `fixed-width`). It used to write a value the editor
  ignores, so pages stayed fixed width.

## v4.0.7 (2026-12-07)

### Jira

- `create --parent` works with `-d`. It used to drop the parent unless the
  description came from `--description-file`.
- Descriptions and comments use the same Markdown as Confluence pages
  (confluence-tools `references/markdown.md`), through the same converter.
  An edited description keeps everything it had: images, panels, task lists,
  decisions, mentions, status lozenges, dates and colored text. The old
  converter lost some of these; an embedded image was dropped, or replaced by
  a link to the attachment, on the next update. Mermaid and PlantUML fences
  stay code blocks in Jira.
- A `description.md` cached by an earlier version is in the old format. Run
  `get --force` before editing it.

### Removed

- The `confluence-cli` and `jira-cli` console scripts. Use
  `atlassian-tools confluence` and `atlassian-tools jira`, as the skills
  already do.
- Reading cache files no version of this repository writes
  (`content.md`, `content.html`, `content.adf.json`, `description.txt`).
  Fetch such a page or issue again with `--force`.

### Internal

- Dead code removed: unused client, command and storage methods, and the
  shared exception subclasses nothing caught. Confluence and Jira storage
  share one implementation of lookup, delete, listing and stats.
- The Jira Markdown converter (`shared/adf_base.py`,
  `shared/adf_markdown_base.py`) is removed. `jira_client/adf_converter.py`
  adapts the Confluence converter to Jira: task and decision IDs, and diagram
  fences as code blocks.
- Tests that checked nothing another test did not already check were
  removed, measured by mutation testing: every mutant the old suite killed
  is still killed. Tests of error paths, option handling and accepted input
  forms were kept, since the mutants do not model them.

## v4.0.4 (2026-12-07)

### Confluence

- A `retrieve --force` whose fetch fails keeps the cached page. It used to
  delete the cache first, so the next `retrieve` crashed.
- `update` stops before saving when an edited SVG's upload returns no file
  id. It used to save the page still pointing at the old SVG.

### Local cache and OAuth

- Each cached page and issue has a status in the index, `writing` or
  `cached`. A write that was interrupted is fetched again instead of read
  half-written. Caches written by older versions are adopted on first use.
- The OAuth token file stores its status, `active` or `expired`. `auth
  status` reports it, and a token stored as expired is refreshed on next use.

### Internal

- Every lifecycle has one status changed by one transition function: the
  OAuth browser callback (`receive_callback`), the OAuth token
  (`advance_token`) and each cache entry (`advance_cache`). Tests check that
  nothing else writes them.
- Image and SVG upload results carry one status from a declared union
  (`ImageUploadStatus`, `SvgUploadStatus`), and success is read from that
  status alone. confluence-tools' agent test records store pytest's
  `outcome` instead of a `passed` flag.
- Every CLI subcommand has an end-to-end test
  (`tests/test_cli_every_command.py`); the coverage floor is 81%.
- confluence-tools' contract test fails when uvx would run a build older
  than this source, which happens when the source changes without a version bump.

## v4.0.0 (2026-12-07)

### Breaking Changes

- `ATLASSIAN_DOMAIN` is required for Basic Auth; there is no default domain.
  `ATLASSIAN_SITE_URL` defaults to `https://$ATLASSIAN_DOMAIN`.

## v3.1.0 (2026-12-07)

### Confluence

- SVG diagrams are editable files: `retrieve` saves each SVG image a page
  shows under `attachments/` next to the Markdown, points the image at it
  (`![alt](attachments/flow.svg)<!-- adf-media: ... -->`) and lists the
  paths in `svg_files`. `update` uploads an SVG edited since the retrieve as
  a new version of the same attachment (Confluence then shows it at its new
  size) and adds its diff to `Changes:`. If the SVG was replaced on
  Confluence meanwhile, `update` stops with exit 1 and saves nothing.
- `ConfluenceClient.list_attachments`, `download_attachment`;
  `upload_attachment(filename=...)`.

## v3.0.0 (2026-12-04)

### Breaking Changes (Confluence)

- `converter_adf.py` rewritten on markdown-it-py: any ADF -> Markdown -> the
  same ADF (191/191 real pages lossless). Confluence features Markdown lacks
  are `<!-- adf... -->` markers; anything else is an opaque `<!-- adf: {...} -->`.
- Removed commands: `edit`, `delete` (local cache), `create-from-markdown`,
  `roundtrip-edit`, `backup-list`, `backup-restore`, `add-image`, `remove-image`,
  `add-emoji`, `add-mention`, `add-date`, `add-blockquote`, `add-inline-card`,
  `add-status`, `add-media-group`, `add-nested-expand`, `convert-to-wiki`.
  Use `retrieve` -> edit the Markdown -> `update` instead.
- Removed modules: `roundtrip.py`, `backup.py`, `wiki_markup.py`,
  `diagram_convert.py`, `conflict.py`.
- Default cache directory is `./.atlassian`.

### Confluence

- `update` merges concurrent edits 3-way against the retrieved version, stops
  with exit 1 on overlapping changes, and prints a `Changes:` diff.
- Local images in `create` / `update` / `replace-section` are uploaded; a
  missing, non-image or rejected (> 1 MB) file aborts before saving.
- `search` puts title matches first; `find-user`; `--json` on write commands;
  `delete-from-confluence` trashes whiteboards, databases, folders and embeds.

## v2.0.0 (2026-04-01)

### Breaking Changes

- **XHTML Storage Format removed** -- All Confluence operations now use ADF (Atlassian Document Format)
- **Project restructured** to Python CLI Skill Pattern (`scripts/src/atlassian_tools/`)
- Package installable via `uvx --from scripts/ atlassian-tools`

### ADF-First Architecture

- `shared/adf_base.py` -- Node builders, `convert_node` with `extra_handlers`, tree traversal
- `shared/adf_markdown_base.py` -- MD->ADF parsers (inline, heading, code, table, list, blockquote)
- `confluence_client/converter_adf.py` -- Confluence ADF<->MD (media, extension, bodiedExtension, roundtrip markers)
- `jira_client/adf_converter.py` refactored to thin wrapper over shared/

### Structural ADF Operations (`structural_ops.py`)

- `add-table-row`, `add-list-item`, `insert-section`, `add-panel`, `append-to-code`, `add-expand`, `add-image`

### Page Management

- `move` -- Move page to new parent
- `rename` -- Rename page (title only)
- `diff` -- Compare local vs remote (unified diff)
- `upload-folder` -- Batch upload .md/.html as child pages (--prefix, --create-parent)
- Content reduction safety (>50% block, >20% warn, --force override)
- `conflict.py` -- Sync conflict detection

### 5 Confluence Content Types

- Full ADF CRUD: **Page**, **Live Doc**
- Create/Read/Delete: **Whiteboard**, **Database**, **Smart Link (Embed)**
- `create_content()`, `get_content()`, `delete_content()` for non-page types

### Roundtrip Editing and Advanced Features

- **Method 6 roundtrip editing** (`roundtrip.py`) -- JSON diff/patch on ADF tree preserving all macro structures. Safe mode (skip macro bodies) + Advanced mode (edit macro bodies)
- **Backup/rollback** (`backup.py`) -- Auto-backup ADF before edits, list/restore backups, configurable retention
- **+9 structural ops** -- add-emoji, add-mention, add-date, add-blockquote, add-media-group, add-inline-card, add-status, add-rule, add-nested-expand
- **Page layout control** (`page_layout.py`) -- Full-width by default, narrow/default override, table-layout, column width ratios via YAML frontmatter
- **Image auto-upload** (`image_upload.py`) -- Find local `![](path)` references, upload as attachments, rewrite to ADF markers
- **Diagram conversion** (`diagram_convert.py`) -- Mermaid (mmdc) and PlantUML CLI wrappers, diagram block detection
- **Wiki Markup converter** (`wiki_markup.py`) -- Markdown to Confluence Wiki Markup for manual paste

### OAuth 2.0 (3LO) Support

- `shared/oauth.py` -- Full OAuth flow: authorization code grant, token exchange, auto-refresh, local storage
- `shared/auth.py` -- Unified credential loading (OAuth file > OAuth env > Basic Auth)
- `auth_cli.py` -- `auth login`, `auth status`, `auth logout`, `auth export` subcommands
- Dual auth in both clients via `from_credentials()` class method
- Token stored at `~/.atlassian-tools/oauth.json` with chmod 600
- 5-minute expiry buffer with transparent auto-refresh
- Compatible with external token injection via `ATLASSIAN_TOKEN` + `ATLASSIAN_CLOUD_ID` env vars
- Default domain built in (override via env vars)

### Confluence API Completeness

- **Labels**: `add-label`, `labels`, `remove-label` (v1 `POST/GET/DELETE /content/{id}/label`)
- **Footer Comments**: `add-comment`, `comments` (v1 `POST /content` type=comment, `GET /content/{id}/child/comment`)
- **Spaces**: `spaces` command (`GET /wiki/api/v2/spaces`)
- **Non-page CLI**: `create-whiteboard`, `create-database`, `create-embed`, `create-folder` subcommands
- **Delete confirmation**: `delete-from-confluence` and `delete-issue` now require "yes" confirmation (`--yes` to skip)

### Jira API Completeness

- **Issue Links**: `link`, `unlink`, `link-types` (`POST/DELETE /issueLink`, `GET /issueLinkType`)
- **Watchers**: `watchers`, `watch`, `unwatch` (`GET/POST/DELETE /issue/{key}/watchers`)
- **Worklogs**: `log-work`, `worklogs` (`POST/GET /issue/{key}/worklog`)
- **Attachments**: `attach` (`POST /issue/{key}/attachments` multipart)

### API Reference

- Confluence v2: <https://developer.atlassian.com/cloud/confluence/rest/v2/intro/#about>
- Confluence v1: <https://developer.atlassian.com/cloud/confluence/rest/v1/intro/#about>
- Jira v3: <https://developer.atlassian.com/cloud/jira/platform/rest/v3/intro/>
- Jira Agile: <https://developer.atlassian.com/cloud/jira/software/rest/intro/>

### Other

- `url_resolver.py` -- TinyUI URL decoder (`/wiki/x/{base64}` -> page ID)
- `storage_utils.py` moved to `shared/` (shared by Confluence + Jira CLIs)
- 624 tests (587 unit + 37 integration against live Confluence + Jira)

### Removed

- `converter.py` (902 lines XHTML converter)
- `test_converter.py` (1301 lines XHTML tests)

## v1.5.3 (2026-03-06)

- **Added**: `restrict` command — set or clear page-level read/update restrictions
  - `--users EMAIL_OR_ID [...]` resolve emails to account IDs and restrict page
  - `--participants-file FILE` extract emails from a participants.txt file
  - `--also-update` also restrict the "update" operation (default: read only)
  - `--clear` remove all restrictions (restore space default)
- **Added**: `attach` command — upload file(s) as attachments to a page; auto-detects MIME type; replaces existing attachment by same filename (new version) instead of erroring
- **Fixed**: bare URLs (e.g. `https://...`) now auto-convert to `<a href>` links; previously rendered as plain text (added mistune `url` plugin)
- **Fixed**: `sync` no longer leaves stale symlinks in local cache — if `.md` was a symlink created by `create`, it is replaced with the real converted content on next sync

## v1.5.2 (2026-03-06)

- **Added**: `versions` command — list page version history (latest 20 versions, with date/author/message)
- **Added**: `get-version` command — retrieve and save a specific historical version as markdown
- **Enhanced**: `update` command now auto-detects version conflicts before writing; auto patch-merges remote and local changes when clean; shows diff and prompts on conflicts (abort is safe default for non-interactive use)

## v1.5.1 (2026-03-02)

- **Added**: `download-attachments` command — bulk-download all Jira issue attachments to a local directory
- **Fixed**: Jira `comment` command now renders Markdown correctly via ADF conversion (previously shown as raw characters)
- **Added**: Markdown table support in ADF converter — GFM tables now convert to proper ADF table nodes

## v1.5.0 (2025-12-24)

- **Enhanced**: Lossless round-trip conversion for Confluence elements
  - Status macros (with colour parameter)
  - Jira issue macros (with server/serverId)
  - Expand/collapse macros (full content preservation)
  - User mentions (@user)
  - Page links (cross-space supported)
  - Emoticons (with emoji-id and shortname)
  - Image attachments (all attributes preserved)
- **Fixed**: Pipe characters in link text breaking markdown tables
- **Fixed**: Code blocks inside expand macros now properly restored
- **Fixed**: Image restoration pattern for single-line format

## v1.4.0 (2025-12-23)

- **Added**: `search` command for Confluence pages using CQL full-text search
  - Search by keyword with ranked results
  - Pagination support via `--cursor`
  - Filter by space with `--space`
  - Auto-retrieve top N results with `--retrieve`
  - JSON output format with `--json`

## v1.3.0 (2025-12-22)

- **Added**: `--all` flag to `sync` command for batch operations

## v1.2.0

- **Added**: Project-level storage with configurable `-o` flag
- **Added**: Hierarchical Jira issue storage

## v1.1.0

- **Added**: Recursive page retrieval with `-r` flag
- **Added**: HTML/Markdown conversion with macro preservation

## v1.0.0

- Initial release with Confluence and Jira CLI tools
