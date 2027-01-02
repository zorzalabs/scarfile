# Contributing to scarfile

Thanks for helping out! Bug reports, fixes and new languages are all welcome.

Found a security problem? Please don't open an issue with the details. [SECURITY.md](SECURITY.md) says how to report it in private.

## Claim an issue

Issues labeled [good first issue](https://github.com/zorzalabs/scarfile/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) are a good place to start.

- Comment on the issue to claim it, and start once it's assigned to you.
- One assigned issue per person at a time. When its pull request is merged, pick the next one.
- An assignment lapses after 7 days without activity, so someone else can take the issue. If you need more time, a short comment is enough.

## Set up

You need `git` and [uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs the right Python version for you.

Fork the repository on GitHub, then:

```bash
git clone https://github.com/<your-username>/scarfile.git
cd scarfile
uv sync
uv run scarfile --help
```

`uv run scarfile` runs your local copy, so you can try a change right away.

## Run the tests

```bash
uv run pytest
uv run ruff check .
```

Both have to pass, and CI runs them on every pull request. To run one test file while you work:

```bash
uv run pytest tests/test_checker.py
```

Tests run against real temporary git repositories. `tests/git_helpers.py` has the helpers to create one and commit files to it.

## Add a language

If there's no issue for the language yet, open one first. You need its Tree-sitter grammar as a Python package that ships wheels for Linux, macOS and Windows, such as [tree-sitter-java](https://pypi.org/project/tree-sitter-java/).

1. Run `uv add tree-sitter-<language>`.
2. Write `src/scarfile/languages/<language>.py` with a `collect_symbols` function. `go.py` is the shortest one to copy from. List outer symbols before inner ones, and count decorators or attributes as part of the symbol.
3. If the language has overloads, pass what tells them apart as `variant`, like `java.py` does with the parameter types.
4. Register it in `src/scarfile/languages/__init__.py`.
5. Add a sample to `SAMPLES` in `tests/test_language_contract.py`. It checks what every language has to get right.
6. Add `tests/test_<language>.py` for everything special about the language, such as nested types or closures.
7. Raise `INDEX_VERSION` in `src/scarfile/store.py`, so people get asked to scan again.
8. Add the file extensions to the README.

To see how the grammar names things, print the tree of a small file:

```bash
uv run python -c "import tree_sitter_java as g; from tree_sitter import Language, Parser; print(Parser(Language(g.language())).parse(b'class A {}').root_node)"
```

At the end, scan a real project in that language and check with `scarfile top` that the names make sense.

## Send a pull request

- Create a branch for your change and keep it to one issue.
- Add a test that fails without your change.
- Write `Closes #<issue number>` in the description.

scarfile works fully offline, so please don't add network calls or telemetry. The MCP server uses stdout for its protocol, so nothing else may print there.
