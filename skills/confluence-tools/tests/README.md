# confluence-tools tests

Three layers. Run from the skill directory (`~/.claude/skills/confluence-tools`).

| Layer | What it proves | Cost | Command |
| --- | --- | --- | --- |
| contract (`test_contract.py`) | Every command/flag the docs teach is accepted by the real CLI; every CLI subcommand is documented; the `scripts/confluence` wrapper runs it; frontmatter and size follow the Agent Skills spec; the uvx build agents run holds the current source (a source change needs a version bump) | offline, ~2 s | `uvx --with requests --with pyyaml --with markdown-it-py pytest` |
| live (`test_cli_live.py`) | The documented workflows (create, retrieve, update, replace-section, images, SVG diagram round trips and conflicts, every rich node type, table layouts, inline comment anchors, edit conflicts, version rollback, search, structural ops, labels, comments, people, rename/move, delete of pages and other content) work against real Confluence and are lossless | ~3 min, needs `ATLASSIAN_*` + `CONFLUENCE_SPACE_KEY` | `... pytest -m live` |
| agent (`test_agent_e2e.py`) | A fresh Claude Code with only this skill completes real requests; graded on the resulting page state | ~$0.05 per run on Sonnet, less on Haiku; 12 cases take ~5 min | `EVAL_MODEL=sonnet ... pytest -m agent` |

Live and agent tests write only under a temporary parent page in
`CONFLUENCE_SPACE_KEY`, which must be your personal space, and delete
everything afterwards. They never edit pages other people created.

The converter's own contract (any ADF -> Markdown -> the same ADF) is unit
tested in `../jira-tools/tests/test_converter_adf.py`.

Known CLI bugs are `xfail(strict=True)` in `test_cli_live.py`. When one is
fixed the test XPASSes and fails the run: remove the marker and update
SKILL.md. `pytest -m live --runxfail` shows their current failures.

## Optimizing SKILL.md (loop for an agent)

1. **Baseline.** `EVAL_MODEL=<model> uvx --with requests --with pyyaml --with markdown-it-py --with pytest-repeat pytest -m agent --count 3`.
   The terminal prints a per-case table (pass rate, cost, turns, tool calls,
   tool errors, output tokens); the same data plus each run's bash commands
   is in `tests/results/<ts>/summary.json`.
2. **Variant.** Copy the skill dir elsewhere (`cp -R . /tmp/cf-variant`) and
   edit `/tmp/cf-variant/SKILL.md` (and its `references/`).
3. **Compare.** `SKILL_UNDER_TEST=/tmp/cf-variant EVAL_MODEL=<model> ... pytest -m agent --count 3`,
   then `python3 tests/compare.py tests/results/<baseline> tests/results/<variant>`
   for a per-model, per-variant, per-case table. Separate runs can go in
   parallel (one pytest process per model/variant).
   Accept the variant only if the pass rate is not lower; then prefer lower
   cost, turns and tool errors. Test `haiku` and `sonnet`: what a larger model
   infers, Haiku may need spelled out. Skip `opus` unless asked; it costs far
   more quota per run.
4. **Apply** the variant to the real `SKILL.md`, then run the contract layer
   (it must pass) and the live layer if the docs changed what commands are
   taught.
5. **Debug** a failure from the transcript named in `summary.json`
   (`transcript`), a stream-json log of every tool call and result. Errors
   in tool results (`tool_errors`) usually point at a doc line that teaches a
   wrong command.

`SKILL_UNDER_TEST=none` runs the same cases with no skill: the gap to the
baseline is what the skill is worth. A case that passes without the skill
does not need SKILL.md text.

## Rules for changing the tests

- Grade outcomes (the page's ADF, the answer text), not the path taken. Only
  hard constraints (no web fetch, no hang, no unrelated skill) look at the
  transcript.
- Never loosen a grader to make a variant pass. If a case fails because the
  CLI is wrong, reproduce it in `test_cli_live.py` as a strict xfail and fix
  the CLI in `../jira-tools/scripts` (bump its `version`).
- New agent case: phrase the prompt as a user would (never name the skill or
  CLI), build fixtures with `sandbox.create(markdown, unique_title(...))`,
  `sandbox.adopt(id)` anything the agent creates, assert on `get_adf(...)`.
