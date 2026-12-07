---
name: jira-tools
description: |
  Creates, reads, updates, deletes, searches, assigns, transitions, comments on,
  links and watches Jira Cloud issues (plus worklogs, attachments, JQL search,
  priorities and user lookup) through the atlassian-tools CLI. Use for any Jira
  issue key (e.g. PROJ-123), atlassian.net/browse/ link, or Jira ticket, sprint
  or JQL request, instead of fetching the page over the web. Confluence pages
  and atlassian.net/wiki links belong to confluence-tools.
allowed-tools: [Read, Write, Glob, "Bash(uvx --from * atlassian-tools *)"]
metadata:
  short-description: Jira CLI with atomic, agent-friendly subcommands
  version: "2.1.1"
  author: Hank Liao
  category: productivity
license: MIT
---

# Jira Tools v2.1.1

Atomic Jira CLI. Every subcommand maps to a single Jira REST operation — no
hidden composite workflows.

## SCOPE

This skill is **Jira only**. `/wiki/` URLs, page IDs, space keys, macro /
panel / ADF / structural-op requests belong to the sibling `confluence-tools`
skill. Both share the same CLI binary and `auth` subsystem; only the SKILL.md
surface area differs so each task pulls in just the docs it needs.

## RULES (MUST FOLLOW)

1. **Scripts path is fixed**: this skill's CLI package lives at
   `~/.claude/skills/jira-tools/scripts`. Use `uvx --from <scripts-path>`
   to run commands from ANY directory (no cd needed).
2. ALWAYS use `-o <USER_CWD>/.atlassian` BEFORE the subcommand (for `jira` only)
3. `<USER_CWD>` = user's actual working directory (absolute path). Use `pwd` if unsure.
4. `auth` commands do NOT use `-o` (no local storage needed)
5. **UPDATE WORKFLOW**: get -> edit local description.md -> `update --description-file` (NOT inline `-d`)
6. **DELETE**: ALWAYS use `--yes` flag (agent runs non-interactively, will hang otherwise)
7. **File paths**: ALWAYS use absolute paths for `--description-file` and `attach`
8. **Transition discovery**: run `jira get <key>` first to see available transitions in the output
9. **First run**: `uvx` may take ~30s to install dependencies on first invocation. This is normal.
10. **Custom priority schemes (e.g. PROJ)**: `P0`/`P1`/`P2`/`P3` where **P0 is most critical**. Run `jira priorities` to see the values for your tenant. Do NOT pass `High`/`Medium`/`Low` — those belong to Atlassian's default scheme and are rejected.

### Prerequisites

Requires `uvx` (from [uv](https://docs.astral.sh/uv/)). Install: `curl -LsSf https://astral.sh/uv/install.sh | sh`

### Step 1: Scripts path (fixed)

This skill's CLI package lives at:

```
~/.claude/skills/jira-tools/scripts
```

No lookup needed. First `uvx` run builds the environment (~30s); subsequent
runs are fast.

**`uvx` caches a local source build per package version.** `uvx --from <dir>`
builds `atlassian-tools` once and then reuses that wheel until `version` in
`~/.claude/skills/jira-tools/scripts/pyproject.toml` changes. Editing the
source alone is NOT picked up, and `--refresh` / `--reinstall` do not rebuild a
local directory source either. Symptoms: `jira --help` missing a command you
know exists, or descriptions losing ADF formatting.

```bash
# Which build am I actually running? (prints e.g. 2.2.1)
uvx --from ~/.claude/skills/jira-tools/scripts atlassian-tools --version

# Force a rebuild of local edits (no version bump needed)
uvx --from ~/.claude/skills/jira-tools/scripts --no-cache atlassian-tools jira --help
```

Maintainers: bump `version` in `scripts/pyproject.toml` in the same commit as
any behaviour change, otherwise every other agent keeps the cached wheel.

### Step 2: Run commands

```bash
# Pattern (replace ~/.claude/skills/jira-tools/scripts with the path above):
uvx --from ~/.claude/skills/jira-tools/scripts atlassian-tools jira -o /USER/CWD/.atlassian <command>
uvx --from ~/.claude/skills/jira-tools/scripts atlassian-tools auth <command>
```

### Recommended setup

Set `JIRA_PROJECT_KEY` as an exported env var in `~/.zshrc` so you can omit the
project arg on most commands:

```bash
export ATLASSIAN_DOMAIN="your-site.atlassian.net"
export ATLASSIAN_EMAIL="you@company.com"
export ATLASSIAN_API_TOKEN="your_token"
export JIRA_PROJECT_KEY="PROJ"
export JIRA_SPRINT_NAME_PATTERN="PROJ Sprint .*"
```

With these set, `jira create Task "Fix login bug" -d "..."` works without
passing the project key.

### Examples

```bash
S=~/.claude/skills/jira-tools/scripts  # fixed scripts path
O=/Users/me/project/.atlassian

# With JIRA_PROJECT_KEY=PROJ in env, project is implicit:
uvx --from $S atlassian-tools jira -o $O create Task "Fix login bug" -d "Description"

# Or explicit:
uvx --from $S atlassian-tools jira -o $O get PROJ-123
uvx --from $S atlassian-tools jira -o $O create PROJ Task "Fix bug" -d "Description" -p P1
uvx --from $S atlassian-tools jira -o $O assign PROJ-123 --user jane_doe@example.com
uvx --from $S atlassian-tools jira -o $O priorities PROJ
uvx --from $S atlassian-tools jira -o $O transition PROJ-123 "In Review"
uvx --from $S atlassian-tools jira -o $O search "project = PROJ AND status = 'In Progress'"
uvx --from $S atlassian-tools jira -o $O whoami
uvx --from $S atlassian-tools auth status
```

### Output format guide

**`jira get` output** (shows transitions at the bottom):

```
[PROJ-123] Fix login bug
  Status: In Progress
  Priority: P1
  Assignee: Hank Liao
  Transitions: Done, In Review, Blocked
```

### JSON output schemas

Several commands accept `--json` and emit a single `{type, data}` envelope on
stdout. Progress messages go to stderr; errors are also emitted as an
envelope with `type == "error"`. Exit code is still non-zero on failure.

Agent parsing pattern: dispatch on `type`, then read fields from `data`.

| Command | `type`              | `data` shape (key fields) |
| ------- | ------------------- | ------------------------- |
| `get`   | `issue_get_result`  | Single: `{key, summary, status, issue_type, assignee, url, folder_path, was_cached, recursive: false}`. Recursive: `{total, skipped, skipped_count, tree, root_path, recursive: true}` |
| `list`  | `issue_list`        | `{count, issues: [{key, summary, status, issue_type, ...}]}` |

**Error envelope** (all `--json` commands)

```json
{"type": "error", "data": {"kind": "<kind>", "message": "..."}}
```

`data.kind` values:

| `kind`            | When                                                  |
| ----------------- | ----------------------------------------------------- |
| `not_found`       | Remote lookup returned 404 (wrong issue key)          |
| `not_found_local` | `info` / similar could not find the entry in the local storage index |
| `auth`            | Remote returned 401 (bad/expired credentials)         |
| `api`             | Any other remote API failure (5xx, unexpected 4xx)    |
| `storage`         | `list` could not read the local storage dir / index   |

### Common errors

| Error | Cause | Fix |
|-------|-------|-----|
| `Missing required environment variables` | No credentials configured | Set ATLASSIAN_EMAIL + ATLASSIAN_API_TOKEN as exported env vars in ~/.zshrc |
| `API error 401` | Invalid or expired token | Check ATLASSIAN_API_TOKEN, or run `auth login` for OAuth |
| `API error 403` | No permission on this resource | Check if user has access to the project |
| `API error 404: Issue not found` | Wrong issue key or issue deleted | Verify the key, try `jira search` |
| `Validation error: priority: The priority selected is invalid.` | Wrong priority scheme | Run `jira priorities` and use a listed value (e.g. P0–P3) |
| `User not found / multiple matches` | `--user` query ambiguous | Pass an exact email or accountId instead of a display-name fragment |

## TRIGGERS

Use this skill (not WebFetch) when you see:

- URLs containing `atlassian.net/browse/`
- Jira issue keys like `PROJ-123`, `ABC-4567`
- Keywords: Jira, ticket, issue, bug, story, epic, subtask, sprint, transition, JQL

Non-obvious intent mapping:

| Intent | Command |
|--------|---------|
| update Jira issue | get -> edit description.md -> `jira update --description-file` |
| change issue status | `jira transition` (run `jira get` first to see valid statuses) |
| assign to someone else | `jira assign <key> --user <email>` |
| assign to me | `jira assign-to-me <key>` |
| what's my accountId / which account is the CLI using | `jira whoami` |
| see valid priority values for this project | `jira priorities [project]` |
| open the issue in browser | `jira open <key>` |
| setup OAuth | `auth login` (requires ATLASSIAN_CLIENT_ID/SECRET env vars) |

## UPDATE WORKFLOW

**Always edit local files, never use inline arguments.**

```bash
S=~/.claude/skills/jira-tools/scripts  # fixed scripts path
O=/Users/me/project/.atlassian

# 1. Get issue (saves description to local .md)
uvx --from $S atlassian-tools jira -o $O get PROJ-123
# Saves: $O/jira/issues/PROJ-123/description.md

# 2. Edit description.md using Read + Write tools

# 3. Upload
uvx --from $S atlassian-tools jira -o $O update PROJ-123 --description-file $O/jira/issues/PROJ-123/description.md
```

## JIRA CLI

### Issue read / list / search

**get** `<issue_key>` `[-r]` `[-f]` `[--json]` -- Download issue
- `-r` recursive (include children)
- `-f` force re-fetch from API
- `--json` emit `issue_get_result` envelope on stdout

**search** `<jql>` `[-l <limit>]` -- JQL search

**list** `[--json]` -- List locally cached issues
- `--json` emit `issue_list` envelope on stdout

**info** `<issue_key>` -- Show local cached issue details

**sync** `[<issue_key>]` `[--all]` -- Sync local cache from remote

**storage** -- Show storage stats

### Issue create / update / delete

**create** `[project]` `<type_name>` `<summary>` `[-d <desc>]` `[--description-file <file>]` `[--parent <key>]` `[-p <priority>]` `[-l <labels>]` `[--assignee <user>]` `[--sprint <name|id>]` `[--no-sprint]`
- `<project>` defaults to `JIRA_PROJECT_KEY` env var if set — omit when default is configured.
- `<type_name>` is the display name: Task, Bug, Story, Epic, Sub-task (use `jira types <project>` to list).
- `-p` priority: some projects use `P0`/`P1`/`P2`/`P3` (P0 = most critical). Run `jira priorities` to see valid values.
- `--assignee <user>` accepts email, displayName, or accountId. Single match → assigns; 0/N matches → error with candidate list.
- `--sprint <name|id>` adds the new issue to a specific sprint. Integer → sprint ID; otherwise resolved by name. Mutex with `--no-sprint`.
- `--no-sprint` skips auto-sprint-add (ignores `JIRA_SPRINT_NAME_PATTERN`).

**update** `<issue_key>` `[-s <summary>]` `[-d <desc>]` `[--description-file <file>]` `[-p <priority>]` `[-l <labels>]` `[--assignee <user>]`

**comment** `<issue_key>` `<text>` -- Add a comment (markdown auto-converted to ADF)

**transition** `<issue_key>` `<status>` -- Change status (run `get` first to see valid targets)

**delete-issue** `<issue_key>` `[--yes]` -- Delete from Jira (use `--yes` to skip prompt)

**delete** `<issue_key>` -- Delete from local cache only (does not touch Jira)

### Assignment

**assign** `<issue_key>` `--user <email|displayName|accountId>` -- Assign to anyone
- accountId is matched directly (regex). Otherwise `/user/search` is called; single match assigns, 0/N raise an error listing candidates (max 10).

**assign-to-me** `<issue_key>` -- Convenience wrapper assigning to the CLI's current user

**whoami** -- Show the current Atlassian account (accountId, displayName, email, auth method, domain)

### Priority listing

**priorities** `[project]` -- List valid priorities
- No arg → site-level priorities via `/priority/search`.
- With `<project>` → filtered to that project's createmeta `allowedValues`.

### Parent / children

**set-parent** `<issue_key>` `[parent_key]` `[--clear]` -- Set or clear parent

**types** `<project>` -- List valid issue types for a project

### Sprints

**add-to-sprint** `<issue_keys>` `[-s <sprint>]` `[-p <project>]` -- Add to an existing sprint
- `<issue_keys>` is comma-separated.

### Labels

**add-label** `<issue_keys>` `<labels>` -- Add labels (comma-separated)

### Issue links

**link** `<issue_key>` `<link_type>` `<target_key>` -- Create link (e.g. Blocks, Relates, Duplicates)

**unlink** `<link_id>` -- Remove an issue link

**link-types** -- List available link types

### Watchers

**watchers** `<issue_key>` -- List watchers

**watch** `<issue_key>` -- Add yourself as watcher

**unwatch** `<issue_key>` -- Stop watching

### Worklogs (time tracking)

**log-work** `<issue_key>` `<time>` `[-c <comment>]` -- Log time (e.g. "2h", "30m", "1d")

**worklogs** `<issue_key>` -- List worklog entries

### Attachments

**attach** `<issue_key>` `<files...>` -- Upload one or more attachments

**download-attachments** `<issue_key>` `<dest_dir>` -- Bulk download

### Browser

**open** `<issue_key>` -- Open the issue in your default browser (uses `ATLASSIAN_DOMAIN`)

## ARCHITECTURE

```mermaid
graph LR
    CLI --> commands --> client[REST API] --> Jira
    commands --> storage[local .md cache]
```

## REFERENCE

### Storage Structure

```
<USER_CWD>/.atlassian/jira/issues/<ISSUE-KEY>/
  metadata.json
  full_data.json
  description.md
```

### Credentials (API Token - default)

Set as exported environment variables in `~/.zshrc`:

```bash
export ATLASSIAN_DOMAIN="your-site.atlassian.net"
export ATLASSIAN_EMAIL="you@company.com"
export ATLASSIAN_API_TOKEN="your_token"
export JIRA_PROJECT_KEY="PROJ"  # optional, default project for create
```

These are inherited by `agy` / Claude Code when launched from a terminal
that has sourced `~/.zshrc`.

`ATLASSIAN_DOMAIN` is required (no default).

Get API token: <https://id.atlassian.com/manage-profile/security/api-tokens>

### OAuth 2.0 (optional)

Set `ATLASSIAN_CLIENT_ID` + `ATLASSIAN_CLIENT_SECRET` as exported env vars in `~/.zshrc`,
then run `auth login`. See `references/CHANGELOG.md` for full OAuth setup guide
(scopes, callback URL, registration steps).

Auth priority: OAuth file > `ATLASSIAN_TOKEN` env > API Token (Basic Auth).
Commands: `auth login` / `auth status` / `auth logout` / `auth export [--json]`

### Optional Environment Variables

| Variable | Purpose |
|----------|---------|
| `JIRA_PROJECT_KEY` | Default project for `create` (project arg becomes optional) |
| `JIRA_SPRINT_NAME_PATTERN` | Regex/glob matching the active sprint to auto-add new issues to |
| `JIRA_DEFAULT_LABELS` | Comma-separated labels auto-applied to every `create` |
