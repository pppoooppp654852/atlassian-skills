# Confluence features in Markdown

`retrieve` writes a lossless Markdown view of the page, and `update` turns it
back into the same page. Standard Markdown covers most content. Everything
else is in an HTML comment (`<!-- adf... -->`). Leave markers you are not
asked to change, and move a marker together with the text it belongs to.
New content can use the same syntax.

## Contents

- Text
- Lists and tasks
- Tables
- Panels, expands, layouts
- Images and files
- Mentions, status, dates, emoji, smart links
- Diagrams and code
- Macros and anything else

## Text

| Feature | Markdown |
| --- | --- |
| Bold, italic, strike, code | `**b**`, `*i*`, `~~s~~`, `` `c` `` |
| Link | `[text](https://...)`, or `<https://...>` when the text is the URL |
| Line break inside a paragraph | `<br>` |
| Underline, sub-, superscript | `<u>u</u>`, `H<sub>2</sub>O`, `x<sup>2</sup>` (retrieve shows them as `adf-mark`) |
| Text color, highlight | `<!-- adf-mark: {"type": "textColor", "attrs": {"color": "#ff5630"}} -->red<!-- /adf-mark -->`; highlight is `"backgroundColor"` |
| Inline comment | `<!-- adf-mark: {"type": "annotation", ...} -->commented text<!-- /adf-mark -->`. Keep both markers around the text, or the comment loses its place. |
| Empty paragraph | `<!-- adf-empty-para -->` on its own line |
| Literal `*`, `[`, `#`... | Backslash: `\*`. Retrieve escapes for you; `&#160;` is a non-breaking space. |

`<!-- adf-attrs: {...} -->` on the line above a block holds what Markdown
cannot show about that block: centered or indented text, a wide code block,
a panel's custom color. Keep it directly above its block.

## Lists and tasks

```markdown
- bullet
  - nested (indent two spaces)

3. an ordered list that starts at 3

- [ ] task to do
- [x] task done
  - [ ] nested task
```

Two lists in a row are kept apart by a line with `<!-- -->`; keep it, or
they merge into one list. Decision lists appear as `<!-- adf: {...} -->`.

## Tables

A table with one paragraph per cell and no merged cells is a pipe table:

```markdown
<!-- adf-table: {"layout": "default", "width": 760, "colwidths": [120, 300]} -->
| <!-- adf-cell-bg: #FFECEB --> **Before** | After |
| --- | --- |
| one | two |
```

- The `adf-table` line holds the table's layout and column widths. A table
  you add without one gets Confluence's default (`create --width full`, the
  default, makes it full width).
- A cell may start with `<!-- adf-cell-bg: #hex -->` (background) or
  `<!-- adf-cell: {...} -->` (other cell attributes, such as
  `"type": "tableHeader"` for a header cell outside the first row).
- The first row is the header row; `|` inside a cell is `\|`.

A table with merged cells, or with lists, code, images or several paragraphs
in a cell, uses the block form. Each cell holds ordinary Markdown up to the
next marker; `adf-th` is a header cell, `adf-td` a normal one:

```markdown
<!-- adf-table-block: {"layout": "default"} -->

<!-- adf-row -->

<!-- adf-th: {"colspan": 2} -->
Merged header

<!-- adf-row -->

<!-- adf-td -->
- a list in a cell

<!-- adf-td -->
Plain text

<!-- /adf-table-block -->
```

## Panels, expands, layouts

```markdown
<!-- adf-panel: info -->
Panel body: info, note, tip, warning, error, success or custom.
<!-- /adf-panel -->

<details>
<summary>Expand title</summary>

Hidden body. Keep the blank line after </summary>.

</details>

<!-- adf-layout -->
<!-- adf-column: 50 -->
Left column
<!-- adf-column: 50 -->
Right column
<!-- /adf-layout -->
```

`<details nested>` is an expand inside a table cell or another expand.

## Images and files

- New image: `![alt](./chart.png)`. `create`, `update` and `replace-section`
  upload it; the path is absolute or relative to the Markdown file; at
  most 1 MB.
- Image from the web: `![alt](https://example.com/a.png)`.
- Existing image: `![alt](attachment)<!-- adf-media: {...} -->`. The marker
  holds the attachment, size, layout and caption. Edit the alt text freely.
  To replace the image, replace the whole thing, marker included, with a new
  `![alt](./new.png)`. Delete the whole thing to remove it.
- Existing SVG image: `![alt](attachments/flow.svg)<!-- adf-media: {...} -->`.
  The path is the local copy `retrieve` wrote; edit that file to change the
  diagram (SKILL.md, "SVG diagrams"). The marker still decides what the page
  shows.
- File cards and file groups appear as `<!-- adf: {...} -->`. To add a
  non-image file, use the `attach` command.

## Mentions, status, dates, emoji, smart links

| Feature | Markdown |
| --- | --- |
| Mention | `<!-- adf-mention: id="<accountId>" text="@Name" -->`; `find-user "<name>"` gives the accountId |
| Status | `<!-- adf-status: text="DONE" color="green" -->`: neutral, purple, blue, red, yellow or green |
| Date | `<!-- adf-date: 1796342400000 -->`: milliseconds since 1970, at UTC midnight |
| Emoji | `<!-- adf-emoji: shortName=":check_mark:" id="atlassian-check_mark" text=":check_mark:" -->`; for a new one, type the character itself |
| Smart link | `<https://...><!-- adf-card -->`, or `[text](https://...)<!-- adf-card -->` |

## Diagrams and code

A ` ```mermaid ` or ` ```plantuml ` fence is the Confluence Diagram macro and
renders as a diagram. Any other fence is a code block in that language.

## Macros and anything else

`<!-- adf: {...} -->` holds one item verbatim: a table of contents, a Jira
macro, a card, an embed, a file. Don't edit inside it unless asked; you may
move or delete the whole marker. A macro with an editable body is
`<!-- adf-bodied-ext: {...} -->` ... `<!-- /adf-bodied-ext -->`, with the
body as Markdown in between.
