# Setup and errors

## Credentials

The CLI reads exported environment variables (normally from `~/.zshrc`):

```bash
export ATLASSIAN_DOMAIN="your-site.atlassian.net"   # required
export ATLASSIAN_EMAIL="you@company.com"
export ATLASSIAN_API_TOKEN="..."   # https://id.atlassian.com/manage-profile/security/api-tokens
export CONFLUENCE_SPACE_KEY="..."  # optional: default space for create
```

Claude Code inherits them only when launched from a shell that has them. If
they're missing, tell the user which ones to set; never ask them to paste a
token into the chat.

OAuth 2.0 instead of a token: set `ATLASSIAN_CLIENT_ID` and
`ATLASSIAN_CLIENT_SECRET`, then run
`uvx --from ~/.claude/skills/jira-tools/scripts atlassian-tools auth login`
(no `-o`). `auth status`, `auth logout` and `auth export [--json]` work the
same way. Priority: OAuth token file, then `ATLASSIAN_TOKEN`, then the API
token. Registration steps are in
`~/.claude/skills/jira-tools/references/CHANGELOG.md`.

## Errors

| Message | Meaning | Fix |
| --- | --- | --- |
| `Missing required environment variables` | No credentials | Set the variables above. |
| `API error 401` / `kind: auth` | Bad or expired token | New API token, or `auth login`. |
| `API error 403` | No permission on the space or page | Ask a space admin; nothing to fix locally. |
| `API error 404` on create | Often missing *create* permission in that space, not a missing page | Try another space or parent. |
| `Content would be reduced by N%` | Update would delete over half the page | Check the file; add `-f` only if intended. |
| `Version conflict` / `Patch-merge had conflicts` (exit 1) | Someone edited the same lines meanwhile; nothing was saved | Retrieve again, redo the change, update. |
| `Image upload failed: ... 413 ... exceeds its maximum permitted size` | Attachment over the site's 1 MB limit; nothing was saved | Shrink the image (smaller size or JPEG) and run again. |
| `Image upload failed: ...: file not found` | Image paths are relative to the Markdown file, not the current directory | Fix the path and run again. |
| A command from these docs is missing in `--help` | uvx is running a stale cached build | `uvx --from ~/.claude/skills/jira-tools/scripts --no-cache atlassian-tools --version` once, then retry. |
