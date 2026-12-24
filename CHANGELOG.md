# Changelog

## Unreleased

**Changed:** `scarfile check --strict` now fails with exit code 3 when the repository was never scanned. Before, it passed without checking anything. If you use the pre-commit hook or `--strict` in CI, run `scarfile scan` first.

- Go support: scars and pinned rules now attach to functions, methods, types, interface methods, function variables and named closures.
- Scanning again replaces a commit's old scars. Before, upgrading could leave the same fix listed twice.
- Text in square brackets, such as `list[str]` or `[/api]`, is printed as written. Before, it could disappear or crash the command.
- `check` finds the scars and rules of files with accents or other non-ASCII characters in their name, and `scan` attaches those scars to functions. Before, `check` found nothing for them.
- Your git settings, such as `diff.mnemonicPrefix` or an external diff tool, no longer hide warnings. The MCP server also accepts diffs with other prefixes or none.
- Form feeds and other unusual line separators can no longer shift warnings to the wrong function.
- Tested on Windows, macOS and Linux with Python 3.12 to 3.14. On Windows, `rules.json` keeps its line endings, and commit titles the console can't show no longer crash the command.
- `scarfile rules` lists all pinned rules. Thanks to @shahlal07.
- `scarfile --version`. Thanks to @shahlal07.

After upgrading, run `scarfile scan` once to attach existing Go scars to their symbols and scars in files with non-ASCII names to their functions.

## 0.1.1 - 2026-12-23

Documentation and packaging only. No code changes.

- README: say up front what scarfile does, and add Cursor setup and an example warning.
- README: use absolute links so the demo and licence links work on PyPI.
- Add `server.json` for the official MCP Registry.

## 0.1.0 - 2026-12-21

- Initial release.
