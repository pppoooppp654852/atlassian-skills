# jira-tools tests

Run from the skill directory (`~/.claude/skills/jira-tools`).

| Layer | What it proves | Command |
| --- | --- | --- |
| offline | Unit tests, plus one end-to-end case per CLI subcommand against mocked HTTP (`test_cli_every_command.py`); fails if a subcommand has no case or coverage drops below the floor in `../pyproject.toml` | `uv run --project scripts pytest -m "not integration" --cov` |
| integration, mixed (`test_integration.py`) | What confluence-tools' live CLI tests do not reach: live docs, whiteboards, databases, smart links, folders, spaces and table width, plus Jira links, watchers, worklogs and attachments, against the real sites | `uv run --project scripts pytest -m integration tests/test_integration.py` |
| integration, Jira (`test_jira_integration.py`) | Issue create, update, comment, transition, search and local cache against real Jira | `uv run --project scripts pytest -m integration tests/test_jira_integration.py` |

Integration tests need `ATLASSIAN_DOMAIN`, `ATLASSIAN_EMAIL` and
`ATLASSIAN_API_TOKEN`, and skip without them.

- `test_integration.py`: `CONFLUENCE_SANDBOX_SPACE_ID`, `CONFLUENCE_SANDBOX_SPACE_KEY`
  and `CONFLUENCE_SANDBOX_FOLDER_ID`, a folder you own where tests create and
  delete content.
- Both files' Jira tests: `JIRA_TEST_PROJECT_KEY`, a sandbox project where
  issues may be created and deleted, that has a `Task` type and lets you set
  the assignee on create. Each test creates its own issue and deletes it.

A new CLI subcommand needs a case in `test_cli_every_command.py`: either a
`Case` (argv, the HTTP calls it makes, the output it prints) or the
`file::Class::test` name of an existing end-to-end test.
