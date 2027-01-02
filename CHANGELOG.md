# Changelog

## Unreleased

### New and fixed

- The MCP server tells clients its version. Before, it was empty.
- `SECURITY.md` says how to report a security problem in private, and there are forms for bugs, wrong warnings and ideas.
- The example repository from `scripts/make_demo_repo.sh` has a Go package too, and its pinned rule always has the same ID.

## 0.2.0 - 2027-01-01

**Run `scarfile scan` once in each repository after upgrading.** It rebuilds the index. Until then, `check`, `explain` and the MCP server still use the old one, and say so. If you run scarfile with `uvx`, get the new version with `uvx scarfile@latest scan`, because `uvx scarfile` keeps using the one it downloaded before.

### Behaviour changes

Check these before you upgrade, especially if a script or CI job runs scarfile.

- `check --strict` fails with exit code 3 when the repository was never scanned. Before, it passed without checking anything. If you use the pre-commit hook or `--strict` in CI, run `scarfile scan` first.
- `explain` fails with exit code 1 for a file or symbol that doesn't exist, and suggests similar names. Before, it said there were no scars.
- `explain` prints a summary and the scars of each function instead of one long table, and folds what matters less. If you read the output in a script, use the new `--format json`.
- `scan` no longer counts history that isn't about fragile code. In Go, Rust and Java, the number of scars can still go up, because a fix now leaves one on every function it changed instead of one on the file.
- `explain`, `check`, `scan` and the MCP tools show the most important scar first, not the one with the clearest commit message. The order depends on how serious and recent a scar is, and on how often the same place broke. Tests, docs, CI files, `pom.xml`, Gradle files and very large commits count less.
- In Go, Rust and Java files, and in files with syntax errors, scars belong to a function or type. `check` only warns when you change that one, not for every change in the file.
- Symbol names can have parentheses, such as `Gson.toJson(Object,Type)`, if a Java or Rust file uses the same name more than once. The name without them still works everywhere.
- `check` can warn where it was silent before: pinned rules and scars now stay with a file that was renamed, before or in the same change. Rules from `explain` and the MCP tools have the new path too.
- `check` prints more around its table: how to mark a scar as reviewed, and on stderr, pinned rules whose file or symbol is gone and how many commits the index is behind. The exit codes stay the same. If you read the output in a script, use the new `--format json`.
- `scan` without `--max-commits` replaces the index instead of adding to it. Commits that a rebase dropped, or that are only on another branch, leave no scars.
- `explain` with a class includes the scars and rules of its methods. Before, it showed only what broke outside of them.
- MCP answers have at most 10 entries and stay under 4,000 characters. For more, pass `limit` and `offset`. `total_count` and `warning_count` still count everything.
- The MCP tools report mistakes as tool errors: a path that isn't a git repository or is outside of it, a mistyped file or symbol, a damaged index, a broken `rules.json`. Before, they answered as if nothing had broken.
- `risk_level` of `check_diff_risk` is now the same rating as in `explain`: `high`, `medium`, `low` or `none`. Before, it was the worst severity, up to `critical`. It doesn't cover pinned rules, so check those too.
- `check_diff_risk` leaves out scars that were marked as reviewed, and counts them in `reviewed_count`.
- `check_symbol_invariants` with a symbol also lists the rules for the whole file, and hotspots are no longer in its list or in searches.
- Some fields of MCP answers are gone: `id`, `commit_subject` and `author_name` of a scar, `matched_via` of a warning, `hunk_count` of a file and `limit` of a search.

### Highlights

**Fewer false alarms.** Dependency updates, lock files, changelogs, and commits that only fix typos, docs or types no longer count as fixes. Issue and PR numbers don't either. This is what 0.1.1 and 0.2.0 find in the last 600 commits of three projects:

| | gin (Go) | Flask (Python) | ripgrep (Rust) |
|---|---|---|---|
| Commits that left scars | 456 → 126 | 180 → 24 | 287 → 82 |
| Scars | 1,281 → 781 | 1,311 → 79 | 736 → 1,742 |
| Scars on a function or type | 0 → 700 | 847 → 50 | 0 → 1,612 |
| Most fragile file | `go.mod` → `context.go` | `src/flask/app.py`, as before | `CHANGELOG.md` → `gitignore.rs` |

ripgrep has more scars from fewer commits, because each fix is now on the functions it changed.

**Go, Rust and Java.** Scars and pinned rules attach to functions, methods and types, as they already did in Python, TypeScript and JavaScript.

**A shorter `explain`.** It starts with how risky the place is, what broke and which rules apply. For `context.go` in gin, it prints 34 lines instead of 311 (last 600 commits, 80 columns).

**Answers that fit an agent's context.** An MCP answer stays under 4,000 characters, with the most important scars first. In the full history of the same three projects, the longest answer for a file was 526,211 characters, for Flask's `tests/test_basic.py`. Now the longest of the 75 we measured has 3,337.

**Faster scans.** The first scan of gin's whole history takes 3.4 seconds instead of 47, and every scan after that about half a second.

**Made for teams and CI.** Warnings on the changed lines of a pull request, `scarfile ack` for changes that are safe, and a pre-commit hook that works in a fresh clone.

**Tested on Windows, macOS and Linux**, with Python 3.12 to 3.14.

### New and fixed

- `scan` is much faster, and after the first time it only looks at new commits. `--reset` reads everything again.
- `scan` shows a progress bar while it reads the history. It's on stderr, and only in a terminal.
- `scarfile status` shows when the last scan was and how many commits the index is behind.
- An interrupted scan leaves the old index as it was.
- `scarfile ack` marks a scar as reviewed, with a reason. It stops blocking until that function or file changes again. Reviews are in `.scarfile/reviews.json`, so commit that file.
- `scarfile unpin` removes a pinned rule.
- `check --base` checks the commits of a branch. Fixes made on the branch itself don't count as scars.
- `check --format github` shows warnings on the changed lines of a pull request, and `--format json` is for scripts.
- `check --scan-if-missing` builds the index if there is none, so the pre-commit hook works in a fresh clone.
- `check --min-severity` sets how serious a scar has to be to fail `--strict`. Pinned rules always do.
- `scan` warns about shallow clones, where most of the history is missing.
- A `rules.json` that is broken or has a merge conflict gives a clear error instead of a traceback.
- Every MCP answer starts with a summary of what broke and what to keep, and every tool has an output schema.
- `check_diff_risk` reads the uncommitted changes itself if you don't pass a diff, or only the staged ones with `staged`. It also follows renamed files.
- `top_fragile_symbols` is a new MCP tool. It lists what broke most, like `scarfile top`.
- `scarfile claude-hook` shows Claude Code what broke in a function before it edits it.
- The MCP tools say how many commits the index is behind, and which command updates it.
- The README has setup guides for Codex and VS Code, and text for your `AGENTS.md`.
- A damaged index gives a clear error instead of a traceback.
- `explain` says how risky a change is, how often the place broke and when last. `--all` and `--limit` show more or less.
- `explain <commit>` shows what a commit fixed and where. `--diff` prints what it changed in the function.
- `explain` with a symbol also lists the rules for its class and for the whole file, like `check`.
- `explain` finds a renamed file under its old name, and says when the index is missing or behind.
- `scarfile top` lists the most fragile functions and files, with `--path`, `--since` and `--limit`.
- `scan` finds hotspots per function as well as per file, and lists the most fragile symbols.
- `--half-life` sets how fast old scars lose weight. `--scores` shows how a score comes about.
- Commits that only fix an example, a comment, docs or type annotations no longer leave scars.
- The name of a CI or Makefile job, such as "race jobs", no longer reads as a race condition.
- A merged fix counts once. Before, its merge commit counted as another fix.
- An issue or PR number in a commit message no longer creates a scar or raises its confidence. `Fixes #12` in a commit body doesn't either.
- Lock files, `go.mod`, changelogs, and vendored, minified and generated files are skipped. So are commits by bots such as dependabot.
- Keywords that only appear in the commit body score lower. `chore`, `ci`, `build` and `test` commits need one in the subject.
- `.scarfile/ignore` and `scan --exclude` leave out your own paths, with the same patterns as `.gitignore`.
- `scan` says how many commits and files it skipped, and why.
- Go support: scars and pinned rules now attach to functions, methods, types, interface methods, function variables and named closures.
- Rust support: functions, structs, enums, unions, traits, type aliases, modules, macros, named closures, and `impl` methods named after their type. Attributes count as part of the symbol.
- Java support: classes, interfaces, records, enums, annotation types, constructors and methods, with their annotations. Anonymous classes and lambdas are named after their variable.
- Overloads in Java, and the same method from two traits in Rust, have their own scars and rules. A rule pinned to the plain name covers all of them.
- A syntax error no longer costs a file all of its functions, so `check` works in the middle of an edit.
- Unit tests in a Rust `tests` module count less than the code next to them.
- Scanning again replaces a commit's old scars. Before, upgrading could leave the same fix listed twice.
- Text in square brackets, such as `list[str]` or `[/api]`, is printed as written. Before, it could disappear or crash the command.
- `check` finds the scars and rules of files with accents or other non-ASCII characters in their name, and `scan` attaches those scars to functions. Before, `check` found nothing for them.
- Your git settings, such as `diff.mnemonicPrefix` or an external diff tool, no longer hide warnings. The MCP server also accepts diffs with other prefixes or none.
- Form feeds and other unusual line separators can no longer shift warnings to the wrong function.
- On Windows, `rules.json` keeps its line endings, and commit titles the console can't show no longer crash the command.
- `scarfile rules` lists all pinned rules. Thanks to @shahlal07.
- `scarfile --version`. Thanks to @shahlal07.

## 0.1.1 - 2026-12-23

Documentation and packaging only. No code changes.

- README: say up front what scarfile does, and add Cursor setup and an example warning.
- README: use absolute links so the demo and licence links work on PyPI.
- Add `server.json` for the official MCP Registry.

## 0.1.0 - 2026-12-21

- Initial release.
