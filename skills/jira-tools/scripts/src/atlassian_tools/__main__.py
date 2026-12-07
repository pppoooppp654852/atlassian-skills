"""Entry point for `uvx --from . atlassian-tools` or `python -m atlassian_tools`."""

import sys


def _print_usage() -> None:
    print("Usage: atlassian-tools <confluence|jira|auth> [args...]")
    print("  atlassian-tools confluence retrieve 123456")
    print("  atlassian-tools jira get PROJ-123")
    print("  atlassian-tools auth login")


def main() -> None:
    if len(sys.argv) < 2:
        _print_usage()
        sys.exit(1)

    subcommand = sys.argv[1]

    if subcommand in ("--help", "-h"):
        _print_usage()
        sys.exit(0)

    if subcommand in ("--version", "-V"):
        # Reports the version uvx/uv actually installed -- the quickest way to
        # tell a stale cached build from a fresh one.
        from atlassian_tools import __version__

        print(__version__)
        sys.exit(0)

    sys.argv = sys.argv[1:]  # Shift args so subcommand parsers see correct argv

    if subcommand == "confluence":
        from atlassian_tools.confluence_cli import main as confluence_main

        confluence_main()
    elif subcommand == "jira":
        from atlassian_tools.jira_cli import main as jira_main

        jira_main()
    elif subcommand == "auth":
        from atlassian_tools.auth_cli import main as auth_main

        auth_main()
    else:
        print(f"Unknown subcommand: {subcommand}")
        print("Use 'confluence', 'jira', or 'auth'")
        sys.exit(1)


if __name__ == "__main__":
    main()
