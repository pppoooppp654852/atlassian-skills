---
name: confluence-tools
description: Reads, searches, creates, edits, moves and deletes Confluence Cloud pages (plus images, editable SVG diagrams, labels, comments, attachments, whiteboards, databases and folders) through a CLI that turns each page into lossless Markdown and back, keeping every macro, table and format intact. Use for any atlassian.net/wiki link, Confluence page or space, or wiki documentation request, instead of fetching the page over the web. Jira issues belong to jira-tools.
allowed-tools: [Read, Write, Edit, Glob, Grep, "Bash(~/.claude/skills/confluence-tools/scripts/confluence *)"]
metadata:
  short-description: Confluence pages as lossless Markdown
  version: "4.1.0"
  author: Hank Liao
  category: productivity
license: MIT
---

# Confluence Tools

Run every command exactly like this:

```bash
~/.claude/skills/confluence-tools/scripts/confluence retrieve 123456 --json
```

- Spell out the full path in every call, one command per call: the Bash
  tool rejects `c=~/.claude/...` assignments and quoted compound commands.
- A page argument is a numeric ID, a page URL or a `/wiki/x/...` short link.
- Files go under `./.atlassian/` in the current directory.
- The first run takes ~30 s while the environment builds.
- `<command> --help` lists every flag.

## Read a page

`retrieve <page> --json` prints
`{"type": "retrieve_result", "data": {"markdown_file": ..., "svg_files": [...], "status": ...}}`.
Read `markdown_file`. It is the whole page: Confluence features that Markdown
has no syntax for appear as `<!-- adf... -->` markers, explained in
[references/markdown.md](references/markdown.md). `svg_files` are the page's
SVG diagrams as local files (see SVG diagrams below). `"status": "trashed"`
means the page is in the trash.

## Edit a page

1. `retrieve <page> --json`
2. Change `markdown_file` with the Edit tool. Touch only what the request is
   about; leave markers alone, and if you move text, move its markers with it.
3. Publish it:

```bash
~/.claude/skills/confluence-tools/scripts/confluence update 123456 --file "<markdown_file>" -m "Rename owner"
```

`update` ends with `Changes:`, a diff of what it changed in the page (in
`--json`, the `changes` field). Check that instead of retrieving again: it
should show only your edit.

Everything survives the round trip: panels, expands, task lists, layouts,
tables with merged cells, colors and widths, macros, images, inline comments.

- **Someone else edited the page** since your retrieve: `update` merges
  changes to different lines. If both touched the same lines it stops with
  exit 1 and saves nothing: retrieve again, redo the change, update again.
- `update` refuses to remove more than half of the page. Add `-f` only when
  the user wants that much removed.
- `update` leaves the page width alone unless you pass `--width`.

For one section of a long page, `replace-section <page> --heading "<heading>"
--file <section.md>` swaps just that section's body (heading matched without
case). Write the body with the Write tool to `.atlassian/drafts/<name>.md`;
`--content "<text>"` works for one line.

## Create a page

Write the Markdown with the Write tool to `.atlassian/drafts/<name>.md`, then:

```bash
~/.claude/skills/confluence-tools/scripts/confluence create .atlassian/drafts/plan.md -s DEV -p 123456 -t "Release Plan" --json
```

`--json` prints `{"type": "page_saved", "data": {"page_id", "url", ...}}`.
`-s` is the space key and defaults to `$CONFLUENCE_SPACE_KEY`; single-quote
personal keys (`-s '~712020...'`), or the shell expands the `~`. Titles are
unique per space. New pages and their new tables are full width unless
`--width default`.

## Images

`![alt](./diagram.png)` in a file you pass to `create`, `update` or
`replace-section` uploads that file and shows it in the page, centered, at
its own width but no wider than the page column (760 px on a fixed-width
page, 1800 px on a full-width one). An SVG wider than a fixed-width column
leaves the column instead (see SVG diagrams).

- The path is absolute or relative to the Markdown file; don't copy the
  image. Wrap a path with spaces in `<...>`: `![alt](</a b/c.png>)`.
- Write alt text without a colon (`:` or `：`): Confluence drops such alt
  text, and the command warns about it.
- The site rejects attachments over 1 MB: shrink the image first (smaller
  size, or JPEG).
- A missing, oversize or non-image file stops the command before anything
  is saved, with exit 1.
- To replace an existing image, replace its whole reference, including the
  `<!-- adf-media: ... -->` marker after it, with a new `![alt](./new.png)`.

## SVG diagrams

`retrieve` saves each SVG image the page shows next to the Markdown file,
and the image points at it: `![Flow](attachments/flow.svg)<!-- adf-media: ... -->`.

- To read a diagram, read its file (`svg_files` has the full paths).
- To change one, edit that file, then `update` the page with its
  `markdown_file`, even if the Markdown itself is unchanged. The SVG goes up
  as a new version of the same attachment and `Changes:` shows its diff.
  Leave the reference and its marker as they are. The SVG goes up before
  the page is saved: if `update` then stops on a text conflict, the next
  retrieve already has your SVG.
- **Someone else replaced that SVG** since your retrieve: `update` stops
  with exit 1 and saves nothing: retrieve again, redo the edit, update again.
- A new diagram is a new image: `![alt](./flow.svg)`.
- Draw a diagram at the size it should be read, text 14 px or larger. Up to
  760 px wide it sits in a fixed-width column; a wider SVG (its new
  versions too) leaves the column, centered, up to 1800 px, and a narrower
  screen shrinks it. Keep it landscape and within about 1200 x 720 px so a
  laptop screen shows all of it at a readable size; split a bigger diagram
  into an overview and detail diagrams.
- Confluence shows SVGs as raster images: `<foreignObject>`, links,
  animation, scripts and external images don't render. Text uses the
  server's fonts (CJK works), so leave room around labels.

## Find a page

`search "<words>" --json` lists title matches first (exact title on top), then
full-text matches. `--space <key>` takes any space key.

## Delete

`delete-from-confluence <id> --yes` moves a page, whiteboard, database,
folder or embed to the trash. Without `--yes` it asks; with no terminal it
cancels and exits 1.

## Everything else

Move, rename, diff, version history and rollback, labels, footer comments,
attachments, restrictions, folder upload, whiteboards, databases, smart
links, folders, appending table rows / list items / panels:
[references/commands.md](references/commands.md).

Markdown for Confluence features (tables, panels, mentions, status, colors,
diagrams, macros): [references/markdown.md](references/markdown.md).

Credentials, OAuth and error messages: [references/setup.md](references/setup.md).
