# Changelog

## Unreleased

**Changed:** `scarfile check --strict` now fails with exit code 3 when the repository was never scanned. Before, it passed without checking anything. If you use the pre-commit hook or `--strict` in CI, run `scarfile scan` first.

- Go support: scars and pinned rules now attach to functions, methods, types, interface methods, function variables and named closures.
- Scanning again replaces a commit's old scars. Before, upgrading could leave the same fix listed twice.
- Text in square brackets, such as `list[str]` or `[/api]`, is printed as written. Before, it could disappear or crash the command.
- `scarfile rules` lists all pinned rules. Thanks to @shahlal07.
- `scarfile --version`. Thanks to @shahlal07.

After upgrading, run `scarfile scan` once to attach existing Go scars to their symbols.

## 0.1.1 - 2026-12-23

Documentation and packaging only. No code changes.

- README: say up front what scarfile does, and add Cursor setup and an example warning.
- README: use absolute links so the demo and licence links work on PyPI.
- Add `server.json` for the official MCP Registry.

## 0.1.0 - 2026-12-21

- Initial release.
