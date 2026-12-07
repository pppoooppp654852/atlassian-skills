# atlassian-skills

Agent skills for working with Atlassian Cloud (Jira and Confluence) from Claude Code and other agents that support the `SKILL.md` format.

## Skills

| Skill | Description |
| --- | --- |
| [`jira-tools`](skills/jira-tools) | Create, read, update, search, assign, transition, comment on and link Jira Cloud issues through the `atlassian-tools` CLI. |
| [`confluence-tools`](skills/confluence-tools) | Read, search, create, edit, move and delete Confluence Cloud pages as lossless Markdown, keeping macros, tables and formatting intact. |

## Repository layout

```
skills/
├── jira-tools/
│   ├── SKILL.md
│   ├── scripts/
│   ├── references/
│   └── tests/
└── confluence-tools/
    ├── SKILL.md
    ├── scripts/
    ├── references/
    └── tests/
```

## Installation

Clone the repo and link each skill into your skills directory:

```bash
git clone <repo-url> ~/dev/atlassian-skills
ln -s ~/dev/atlassian-skills/skills/jira-tools ~/.claude/skills/jira-tools
ln -s ~/dev/atlassian-skills/skills/confluence-tools ~/.claude/skills/confluence-tools
```

`confluence-tools` runs the CLI that ships in `jira-tools`, so install both. Both need `ATLASSIAN_DOMAIN` (e.g. `your-site.atlassian.net`); see each skill's `SKILL.md` for authentication and usage.

## License

[MIT](LICENSE)
