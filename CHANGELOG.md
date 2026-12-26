# Changelog

## Unreleased

**Changed:** `scarfile check --strict` now fails with exit code 3 when the repository was never scanned. Before, it passed without checking anything. If you use the pre-commit hook or `--strict` in CI, run `scarfile scan` first.

**Changed:** `scan` records far fewer scars, because it no longer counts history that isn't about fragile code. On the last 600 commits of gin, Flask and ripgrep, 64% to 87% of the scars are gone.

**Changed:** `explain`, `check`, `scan` and the MCP tools show the most important scar first, not the one with the clearest commit message. The order depends on how serious and recent a scar is, and on how often the same place broke. Tests, docs, CI files and very large commits count less.

- `scarfile top` lists the most fragile functions and files, with `--path`, `--since` and `--limit`.
- `scan` finds hotspots per function as well as per file, and lists the most fragile symbols.
- `--half-life` sets how fast old scars lose weight. `--scores` shows how a score comes about.
- Commits that only fix an example, a comment or docs no longer leave scars.
- A merged fix counts once. Before, its merge commit counted as another fix.
- An issue or PR number in a commit message no longer creates a scar or raises its confidence. `Fixes #12` in a commit body doesn't either.
- Lock files, `go.mod`, changelogs, and vendored, minified and generated files are skipped. So are commits by bots such as dependabot.
- Keywords that only appear in the commit body score lower. `chore`, `ci`, `build` and `test` commits need one in the subject.
- `.scarfile/ignore` and `scan --exclude` leave out your own paths, with the same patterns as `.gitignore`.
- `scan` says how many commits and files it skipped, and why.
- After an upgrade that changes the index, `check`, `explain` and the MCP server ask you to run `scarfile scan` again, which rebuilds it.
- Go support: scars and pinned rules now attach to functions, methods, types, interface methods, function variables and named closures.
- Scanning again replaces a commit's old scars. Before, upgrading could leave the same fix listed twice.
- Text in square brackets, such as `list[str]` or `[/api]`, is printed as written. Before, it could disappear or crash the command.
- `check` finds the scars and rules of files with accents or other non-ASCII characters in their name, and `scan` attaches those scars to functions. Before, `check` found nothing for them.
- Your git settings, such as `diff.mnemonicPrefix` or an external diff tool, no longer hide warnings. The MCP server also accepts diffs with other prefixes or none.
- Form feeds and other unusual line separators can no longer shift warnings to the wrong function.
- Tested on Windows, macOS and Linux with Python 3.12 to 3.14. On Windows, `rules.json` keeps its line endings, and commit titles the console can't show no longer crash the command.
- `scarfile rules` lists all pinned rules. Thanks to @shahlal07.
- `scarfile --version`. Thanks to @shahlal07.

After upgrading, run `scarfile scan` once to rebuild the index.

## 0.1.1 - 2026-12-23

Documentation and packaging only. No code changes.

- README: say up front what scarfile does, and add Cursor setup and an example warning.
- README: use absolute links so the demo and licence links work on PyPI.
- Add `server.json` for the official MCP Registry.

## 0.1.0 - 2026-12-21

- Initial release.
