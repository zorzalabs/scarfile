# scarfile

<!-- mcp-name: io.github.zorzalabs/scarfile -->

**Warns you, or your coding agent, before you change code that has broken before.**

[![PyPI version](https://img.shields.io/pypi/v/scarfile)](https://pypi.org/project/scarfile/)
[![CI](https://github.com/zorzalabs/scarfile/actions/workflows/ci.yml/badge.svg)](https://github.com/zorzalabs/scarfile/actions/workflows/ci.yml)
[![Glama MCP Server](https://glama.ai/mcp/servers/zorzalabs/scarfile/badges/score.svg)](https://glama.ai/mcp/servers/zorzalabs/scarfile)
[![Listed in Awesome MCP Servers](https://sagargupta.online/awesome-mcp-servers/badge.svg)](https://github.com/Sagargupta16/awesome-mcp-servers)

![scarfile demo](https://raw.githubusercontent.com/zorzalabs/scarfile/main/assets/demo.gif)

`scarfile` is a command-line tool and MCP server. It mines reverts, bugfixes, race conditions, workarounds, and churn hotspots straight from your local git history, anchors them to Tree-sitter AST symbols so warnings survive line shifts and refactors, and surfaces them via CLI, pre-commit, and a read-only stdio MCP server.

100% offline. No cloud services, no API keys, no telemetry.

## Install

Requires Python 3.12+ and `git`.

Try it immediately with `uvx` (no install required):

```bash
uvx scarfile scan
```

Or install globally:

```bash
uv tool install scarfile
# or
pip install scarfile
```

### Update

`uvx` keeps using the version it downloaded first. To get the newest one:

```bash
uvx scarfile@latest scan
# or, if you installed it
uv tool upgrade scarfile
pip install --upgrade scarfile
```

After an update, run `scarfile scan` once in each repository. If the index has to be rebuilt, that does it.

## Quickstart

Run from the root of any git repository:

```bash
# Index git history into .scarfile/scarfile.db
scarfile scan

# See if the index is up to date. Scanning again only looks at new commits
scarfile status

# See what broke in a file or symbol, and which pinned rules apply
scarfile explain auth/session.py
scarfile explain auth/session.py::refresh_session

# See what one commit fixed, and where
scarfile explain 93866506 --diff

# List the functions and files that broke most
scarfile top

# Pin a human-authored invariant to a file or AST symbol (.scarfile/rules.json)
scarfile pin auth/session.py::refresh_session "Hold _session_lock across token lookup and rotation"

# List every pinned rule in .scarfile/rules.json
scarfile rules

# Remove a pinned rule by its ID
scarfile unpin aa2b44bda41c

# Check staged changes against mined scars and pinned rules (non-zero exit on warnings)
scarfile check --staged --strict
```

### What explain tells you

`scarfile explain` starts with a summary, lists the pinned rules that apply, and groups the scars by function, most fragile first. A class includes its methods. With `--diff`, it also shows what each commit changed there. This is `scarfile explain auth/session.py::refresh_session --diff --limit 1` in the [example repository](#example-warning):

```text
auth/session.py::refresh_session: high risk
Broke 2 times, last on 2027-01-01: 1 race condition, 1 revert.
1 pinned rule to keep.

Pinned rules
  aa2b44bda41c  refresh_session: Hold _session_lock across lookup and token
                rotation; unlocked pre-check caused prod 401s

refresh_session  1 race condition, 1 revert, last 2027-01-01
  93866506  2027-01-01  revert  Revert "perf(auth): check session map before
                                acquiring lock in refresh_session"
    @@ -26,10 +26,10 @@ def issue_session(user_id: str, ttl_seconds: int = 3600) -> dict[str, object]:

     def refresh_session(session_id: str, ttl_seconds: int = 3600) -> dict[str, object]:
         """Rotate the session token and extend expiry."""
    -    record = _sessions.get(session_id)
    -    if record is None:
    -        raise KeyError(f"Unknown session: {session_id}")
         with _session_lock:
    +        record = _sessions.get(session_id)
    +        if record is None:
    +            raise KeyError(f"Unknown session: {session_id}")
             record["token"] = secrets.token_urlsafe(32)
             record["expires_at"] = time.time() + ttl_seconds
             return dict(record)
  and 1 more

Add --all to see everything.
```

The risk is high after one fresh revert, regression or race condition, or about four fresh bugfixes in the same file or function. It goes down as they get older, and `--half-life` sets how fast. Low risk only means that little broke there lately.

On a long history, `explain` shows the five most fragile places. Use `--all` for everything, `--limit` for more or fewer, and `--format json` for scripts. A renamed file is found under its old name too.

### What gets skipped

`scan` leaves out history that says little about fragile code, and tells you how much it skipped:

- lock files, `go.mod`, changelogs, and vendored, minified and generated files
- commits by dependency and formatting bots, such as dependabot, renovate and pre-commit-ci
- commits that only touch docs, or only fix typos, comments, examples, type annotations and formatting
- merges of a fix that is already counted

To skip more, list files in `.scarfile/ignore`. It works like `.gitignore`, and a pattern with `!` brings back something Scarfile skips by default:

```gitignore
examples/
*.sql
!go.mod
```

For a single scan, use `scarfile scan --exclude "examples/"`. You can repeat the option. Pinned rules apply to skipped files too.

### What comes first

Every command and MCP tool shows the most important scar first. A scar ranks higher when it is

- serious: reverts, regressions and race conditions come before hotfixes and workarounds, and those before plain bugfixes
- recent: after a year it counts half as much, after two years a quarter
- one of several in the same function, above all if a fix there was reverted

Tests (including `mod tests` in Rust), docs, CI files, `pom.xml` and Gradle files count less than code, and so do commits that change many places at once.

`scarfile top` lists the most fragile functions and files in that order:

```bash
scarfile top --path src/auth --since 6m --limit 5
```

In a slow-moving project, `--half-life 1095` lets a scar keep half its weight for three years. `scan`, `top`, `explain` and `check` all take it. To see why something ranks where it does, add `--scores` to `top` or `explain`.

### Example warning

Someone once dropped a lock from `refresh_session`, and the commit had to be reverted. When you stage a new change to that function, `scarfile check --staged` prints this below a short summary:

```text
┏━━━━━━━━━━━━━━━━┳━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓
┃ Source         ┃ Conf. ┃ Target                           ┃ Ref          ┃ Warning                            ┃
┡━━━━━━━━━━━━━━━━╇━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┩
│ pinned         │  100% │ auth/session.py::refresh_session │ aa2b44bda41c │ Hold _session_lock across lookup   │
│                │       │                                  │              │ and token rotation; unlocked       │
│                │       │                                  │              │ pre-check caused prod 401s         │
├────────────────┼───────┼──────────────────────────────────┼──────────────┼────────────────────────────────────┤
│ revert         │   95% │ auth/session.py::refresh_session │ 93866506     │ Revert "perf(auth): check session  │
│                │       │                                  │              │ map before acquiring lock in       │
│                │       │                                  │              │ refresh_session"                   │
├────────────────┼───────┼──────────────────────────────────┼──────────────┼────────────────────────────────────┤
│ race_condition │   94% │ auth/session.py::refresh_session │ 9353030d     │ fix(auth): fix race condition in   │
│                │       │                                  │              │ refresh_session during concurrent  │
│                │       │                                  │              │ token refresh [also: bugfix]       │
└────────────────┴───────┴──────────────────────────────────┴──────────────┴────────────────────────────────────┘
If the change is safe, mark it as reviewed:
  scarfile ack 93866506 9353030d auth/session.py::refresh_session --reason "..." --staged
```

`pinned` rows are rules you wrote with `scarfile pin`. The others come from git history, and `Ref` is the commit to look at. To try it yourself, run [`scripts/make_demo_repo.sh`](https://github.com/zorzalabs/scarfile/blob/main/scripts/make_demo_repo.sh), which builds this example repository in `/tmp/scarfile-demo`, or in the directory you pass to it.

### When a change is safe

A scar you have looked at doesn't have to block the commit. Mark it as reviewed and say why:

```bash
scarfile ack 93866506 auth/session.py::refresh_session --staged --reason "Only the error text changed"
git add .scarfile/reviews.json
```

`check` prints this command for you. A review counts for this version of the function only. When someone changes it again, the warning is back. Pinned rules always apply, until you change or `unpin` them.

If a rule's function or file was renamed or deleted, `check` says so. Rules follow a renamed file on their own.

## Pre-commit

Add `scarfile-check` to `.pre-commit-config.yaml` to block commits that touch fragile symbols without review:

```yaml
repos:
  - repo: https://github.com/zorzalabs/scarfile
    rev: v0.2.0
    hooks:
      - id: scarfile-check
        args: [--scan-if-missing]
```

The index isn't in git. With `--scan-if-missing`, the first commit in a new clone builds it, so nobody has to remember the scan. Without that option, the hook fails until you run `scarfile scan`, instead of letting every commit through. Either way, run `scarfile scan` now and then to add newer history.

To block only for serious scars, use `args: [--scan-if-missing, --min-severity, high]`. Reverts, regressions and race conditions are `high`, hotfixes, workarounds and hotspots `medium`, and plain bugfixes `low`. Pinned rules are `critical`, so they always block.

`scarfile check --strict` exits with:

| Code | Meaning |
|---|---|
| 0 | Nothing blocks: no warnings, or only reviewed scars and ones below `--min-severity` |
| 1 | The change touches a scar or a pinned rule, or `check` couldn't run |
| 2 | Wrong arguments |
| 3 | There is no index and no pinned rule matched, so run `scarfile scan` |

Without `--strict`, warnings and a missing index exit with 0.

## Pull requests

`scarfile check --base origin/main` checks the commits of a branch instead of uncommitted changes. With `--format github`, the warnings show up on the changed lines of a pull request. Save this as `.github/workflows/scarfile.yml`:

```yaml
name: scarfile
on: pull_request
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0 # Scarfile needs the whole history
      - uses: astral-sh/setup-uv@v10.4.2
      - run: uvx scarfile check --scan-if-missing --base "origin/$GITHUB_BASE_REF" --format github
```

This only shows warnings. Add `--strict` to fail the job. Fixes made on the branch itself don't count as scars. Each function or file gets one annotation, and GitHub shows about ten per step, so the most important come first.

For other CI systems and scripts, use `--format json`. In the [example repository](#example-warning), a change to `refresh_session` on a branch gives this, shortened to one warning:

```json
{
  "compared": "branch",
  "base": "main",
  "scanned": true,
  "index_outdated": false,
  "modified_files": [
    {"file_path": "auth/session.py", "touched_symbols": ["auth/session.py::refresh_session"]}
  ],
  "warnings": [
    {
      "kind": "invariant",
      "severity": "high",
      "signal_type": "revert",
      "confidence": 0.95,
      "file_path": "auth/session.py",
      "symbol_id": "auth/session.py::refresh_session",
      "line": 32,
      "end_line": 32,
      "message": "Revert \"perf(auth): check session map before acquiring lock in refresh_session\"",
      "commit_hash": "93866506b30af47437fc7ab5595827c0ecda3593",
      "rule_id": null,
      "authored_at": "2027-01-01T17:34:13+01:00"
    }
  ],
  "reviewed": [],
  "orphaned_rules": []
}
```

`kind` is `invariant` for scars and `pinned_rule` for rules. `symbol_id` is `null` for a whole file, and `line` for a deleted file. `reviewed` has the same fields as `warnings`, and `orphaned_rules` lists rules whose file or symbol is gone.

## MCP Setup

`scarfile mcp` runs a read-only stdio MCP server with these tools:

- `check_symbol_invariants`: what broke in a file or symbol, and which pinned rules apply. For before an edit
- `check_diff_risk`: the same for a change. Without a diff, it looks at everything that isn't committed yet
- `search_repo_scars`: full-text search in the history and the pinned rules
- `top_fragile_symbols`: what broke most, in the repository or in one directory

Every answer starts with a short summary and has the most important entries first. It stays under 4,000 characters, and says how to get the rest. If the index is missing or old, it names the command to run.

Run `uvx scarfile scan` once in each repository first, so the server has an index to read.

### Claude Code

```bash
claude mcp add scarfile -- uvx scarfile mcp
```

Claude doesn't always think of asking. With this hook in `.claude/settings.json`, it sees the warning anyway:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [{"type": "command", "command": "uvx scarfile claude-hook"}]
      }
    ]
  }
}
```

The hook needs scarfile 0.2.0. If you have used `uvx scarfile` before, run `uvx scarfile@latest --version` first. With an older version, the hook would block every edit.

The hook stops the first edit of a function with a pinned rule or with medium or high risk, and tells Claude what broke there. Claude can then change its edit, or make the same one again, which goes through. That happens once per function and session, and other edits aren't stopped.

### Codex

```bash
codex mcp add scarfile -- uvx scarfile mcp
```

Or add this to `~/.codex/config.toml`, or to `.codex/config.toml` in a project you trust:

```toml
[mcp_servers.scarfile]
command = "uvx"
args = ["scarfile", "mcp"]
```

### VS Code

Add this to `.mcp.json` in your project:

```json
{
  "mcpServers": {
    "scarfile": {
      "type": "stdio",
      "command": "uvx",
      "args": ["scarfile", "mcp"],
      "tools": ["*"]
    }
  }
}
```

This is for the Copilot harness. The older `.vscode/mcp.json` belongs to the Local harness, which VS Code removes in February 2027.

### Cursor

Add this to `.cursor/mcp.json` in your project, or to `~/.cursor/mcp.json` for all projects:

```json
{
  "mcpServers": {
    "scarfile": {
      "command": "uvx",
      "args": ["scarfile", "mcp"]
    }
  }
}
```

### Antigravity CLI

```bash
agy mcp add scarfile uvx scarfile mcp
```

### Other clients

Most other MCP clients take the same JSON as Cursor.

### Tell your agent when to ask

An agent uses the tools more often if the repository says so. Copy this into your `AGENTS.md`:

```markdown
## Code that broke before

This repository uses Scarfile. It knows which functions had bugfixes and reverts, and which rules to keep.

- Before you edit a function, call `check_symbol_invariants` with its file and name.
- Before you finish, call `check_diff_risk` without a diff. It checks everything that isn't committed.
- Keep every pinned rule. If a change has to break one, ask first.
- If an answer has an `auto_hint`, run the command in it.
```

Claude Code only reads `AGENTS.md` if there is no `CLAUDE.md`. If you have both, add the line `@AGENTS.md` to `CLAUDE.md`.

## Supported Languages

Tree-sitter AST symbol anchoring (functions, classes, methods, and nested definitions) is built in for:

- Python: `.py`
- TypeScript / JavaScript: `.ts`, `.tsx`, `.js`, `.jsx` (plus `.mts`, `.cts`, `.mjs`, `.cjs`)
- Go: `.go`
- Rust: `.rs`
- Java: `.java`

Go and Rust methods are named after their type, so a method on `*Context` is `context.go::Context.Copy`, and one in `impl Walk` is `walk.rs::Walk.next`. A rule pinned to a type also covers its methods in the same file. In the [example repository](#example-warning), `scarfile explain limiter/limiter.go::Limiter.Allow` shows a Go method that broke twice:

```text
limiter/limiter.go::Limiter.Allow: high risk
Broke 2 times, last on 2027-01-02: 1 race condition, 1 bugfix.

Limiter.Allow  1 race condition, 1 bugfix, last 2027-01-02
  627162b6  2027-01-02  race condition  fix(limiter): fix data race in
                                        Limiter.Allow when two requests share a
                                        bucket
  59aa00ab  2027-01-02  bugfix          fix(limiter): stop Limiter.Allow from
                                        saving up more tokens than burst
```

If a file has several methods with the same name, the parameter types or the trait tell them apart, as in `Gson.java::Gson.toJson(Object,Type)` or `error.rs::Error.fmt(Display)`. `Gson.toJson` stands for all of them, in `explain` as well as in `pin`. In a shell, put names with parentheses in quotes.

A file with syntax errors keeps the functions that are still clear, so `check` works while you're in the middle of an edit. Everything else, and any other file type, is attached to the whole file.

## Storage Layout

`scarfile` keeps its state under `.scarfile/` in the repository root:

- `.scarfile/scarfile.db` — local SQLite + FTS5 index built by `scarfile scan`. Keep this gitignored:
  ```gitignore
  .scarfile/*.db
  .scarfile/*.db-*
  ```
- `.scarfile/ignore` — optional patterns for files to leave out of scans. Commit this file to git.
- `.scarfile/reviews.json` — scars marked as reviewed with `scarfile ack`, and why. Commit this file to git.
- `.scarfile/rules.json` — human-authored rules created by `scarfile pin`. Commit this file to git so your team and coding agents share the same pinned invariants.

## Contributing

Want to help? [CONTRIBUTING.md](https://github.com/zorzalabs/scarfile/blob/main/CONTRIBUTING.md) covers the setup, the tests and how to claim an issue.

To report a security problem in private, see [SECURITY.md](https://github.com/zorzalabs/scarfile/blob/main/SECURITY.md).

## License

[MIT](https://github.com/zorzalabs/scarfile/blob/main/LICENSE)
