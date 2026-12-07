# Command reference

Run every command as in SKILL.md:
`~/.claude/skills/confluence-tools/scripts/confluence <command> ...`.
`<command> --help` has the full flag list; this page says what each command
is for and what `--help` doesn't. Every write command accepts `--json` and
then prints `{"type": "page_saved", "data": {"page_id", "title", "version", "url"}}`.

## Contents

- Pages
- Page tree and history
- Labels, comments, people
- Attachments and restrictions
- Bulk upload
- Appending content in place
- Non-page content
- Local cache

## Pages

| Command | Arguments | Notes |
| --- | --- | --- |
| `retrieve` | `<page> [--json] [-r]` | Always fetches the live page. `-r` adds every descendant. On failure stdout is `{"type": "error", "data": {"kind": "not_found" \| "auth" \| "api", ...}}`. |
| `update` | `<page> --file <md> [-m <msg>] [-t <title>] [--width full\|default\|narrow] [--force]` | See SKILL.md. `--force` allows removing more than half of the page. |
| `create` | `<md> -s <space> -p <parent> -t <title> [--width default] [--json]` | Uploads local images too. |
| `replace-section` | `<page> --heading <text> --file <md> [--replace-heading]` | Replaces the body under one heading; `--content <text>` instead of `--file` for one line. Local images in the file are uploaded. |
| `search` | `"<words>" [--space <key>] [--limit <n>] [--json]` | Title matches first, then full text. `--cursor` pages through more full-text results. |
| `delete-from-confluence` | `<id> --yes` | Trash a page, whiteboard, database, folder or embed. |

## Page tree and history

| Command | Arguments | Notes |
| --- | --- | --- |
| `move` | `<page> --parent <id>` | New parent page or folder. |
| `rename` | `<page> --title "<title>"` | Content unchanged. |
| `diff` | `<page>` | Unified diff of the cached Markdown against the live page. |
| `versions` | `<page>` | Version list with author and message. |
| `get-version` | `<page> <n>` | Saves version n's Markdown and prints the folder (`Saved to:`). To roll back, `update` the page with that Markdown file. |

## Labels, comments, people

| Command | Arguments | Notes |
| --- | --- | --- |
| `labels` | `<page>` | |
| `add-label` | `<page> <label> [<label> ...]` | |
| `remove-label` | `<page> <label> [<label> ...]` | |
| `comments` | `<page> [-l <limit>]` | Footer comments as Markdown. Inline comments live in the page body as `adf-mark` annotations. |
| `add-comment` | `<page> "<markdown>"` | Adds a footer comment. |
| `find-user` | `"<name>" [--json]` | accountId, name and email, e.g. for a mention. |

## Attachments and restrictions

| Command | Arguments | Notes |
| --- | --- | --- |
| `attach` | `<page> <file> [<file> ...] [--comment <text>]` | Uploads, or adds a new version when the name exists. To show an image in the page, use `![alt](./img.png)` with `update` instead. |
| `restrict` | `<page> [--users <email-or-id> ...] [--clear]` | Page-level read restriction; `--clear` removes it. |

## Bulk upload

| Command | Arguments | Notes |
| --- | --- | --- |
| `upload-folder` | `<parent> <folder> [--prefix <p>] [--create-parent] [-f]` | Every `.md` / `.html` file becomes a child page. Titles come from file names (`02-requirements` becomes "02 - Requirements"); `--prefix` keeps them unique in the space; `--create-parent` first creates a page named after the folder. |

## Appending content in place

These change the live page directly, with no local file. Block nodes go to
the end of the page.

| Command | Arguments | Notes |
| --- | --- | --- |
| `add-table-row` | `<page> "<a,b,c>" [--table-index <n>] [--row-index <n>]` | Comma-separated cells; table and row are 0-based, row default is append. |
| `add-list-item` | `<page> "<item1,item2>" [--list-index <n>] [--list-type orderedList]` | |
| `insert-section` | `<page> "<heading text>" "<markdown>" [--before]` | Inserts after (or before) the matching heading: case-insensitive, exact match first, else substring. |
| `add-panel` | `<page> info\|note\|tip\|warning "<text>"` | |
| `add-expand` | `<page> "<title>" "<body>"` | |
| `append-to-code` | `<page> "<lines>" [--code-index <n>]` | Appends to an existing code block. |
| `add-rule` | `<page>` | Horizontal rule. |

## Non-page content

| Command | Arguments | Notes |
| --- | --- | --- |
| `create-whiteboard` | `"<title>" [-s <space>] [-p <parent>] [--template <key>]` | Templates include `kanban-board`, `flow-chart`, `org-chart`, `mind-map`, `timeline`. |
| `create-database` | `"<title>" [-s <space>] [-p <parent>]` | |
| `create-embed` | `"<title>" --embed-url <url> [-s <space>] [-p <parent>]` | A Smart Link content item. |
| `create-folder` | `"<title>" [-s <space>] [-p <parent>]` | Organizes the page tree. |
| `spaces` | `[-l <limit>]` | Lists spaces and their keys. |

Confluence's API can't change the content of whiteboards, databases, smart
links or folders; open them in the web UI. `delete-from-confluence` trashes
them.

## Local cache

| Command | Arguments | Notes |
| --- | --- | --- |
| `list` | `[--json]` | Cached pages; `--json` gives `{"type": "page_list", "data": {"count", "pages": [{"id", "title", ...}]}}`. |
| `info` | `<page> [--json]` | Cached metadata (title, version, path); `--json` gives a `page_info` envelope. |
| `sync` | `[<page>] [--all]` | Refreshes cached pages; `retrieve` already does this for one page. |
| `storage` | | Cache size and location. |

The cache is `.atlassian/confluence/pages/<Page Title>/` with `metadata.json`,
`<slug>.adf.json` (the page as Confluence stores it) and `<slug>.md`.
