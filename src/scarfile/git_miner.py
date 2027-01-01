"""Subprocess-based git history miner for fragile commits, reverts, and hotspots."""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from scarfile.diff_text import split_files
from scarfile.git_batch import GitBatch
from scarfile.ignore import IgnoreRules
from scarfile.noise import has_generated_header, is_maintenance_bot, skipped_file_kind

SymbolResolver = Callable[[str, str, str], Sequence[str]]
ProgressCallback = Callable[[int, int], None]

RECORD_SEP = "\x1e"
FIELD_SEP = "\x1f"
_STREAM_BLOCK_SIZE = 64 * 1024
GIT_LOG_FORMAT = "%x1e%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s%x1f%b%x1f"

SIGNAL_PRIORITY: tuple[str, ...] = (
    "revert",
    "regression",
    "race_condition",
    "workaround",
    "hotfix",
    "bugfix",
)

# How much less a keyword counts when only the commit body has it.
BODY_ONLY_PENALTY = 0.25

# Patterns for high-signal commit classification.
_EXPLICIT_REVERT_SUBJECT_RE = re.compile(r"^\s*revert\b(?:\s*[\"'`:]|$)", re.IGNORECASE)
_EXPLICIT_REVERT_BODY_RE = re.compile(r"\bthis\s+reverts\s+commit\s+[0-9a-f]{7,40}\b", re.IGNORECASE)
_GENERAL_REVERT_RE = re.compile(r"\brevert(?:s|ed|ing)?\b", re.IGNORECASE)

_REGRESSION_RE = re.compile(
    r"\b(?:regress(?:ion|ed|es|ing)?|breakage|broke(?:n)?|introduced\s+(?:in|by))\b",
    re.IGNORECASE,
)

_RACE_RE = re.compile(
    r"\b(?:race(?:\s+condition)?|data\s+race|deadlock(?:s|ed)?|flak(?:y|iness)|"
    r"concurrency\s+(?:bug|issue|fix)|thread[- ]?safe(?:ty)?|timing\s+(?:bug|issue))\b",
    re.IGNORECASE,
)

# "Make race jobs run the tests" names a CI or Makefile job that runs the race detector.
_RACE_JOB_NAME_RE = re.compile(
    r"\b(?<!data )race(?:[- ](?:check|detection|detector|test))?"
    r"[- ](?:jobs?|pipelines?|steps?|targets?|workflows?)\b|\btest-race\b",
    re.IGNORECASE,
)

_WORKAROUND_RE = re.compile(
    r"\b(?:work[- ]?around|hack(?:y|s)?|kludge|temp(?:orary)?\s+fix|"
    r"band[- ]?aid|fragile|quirk|do\s+not\s+(?:remove|delete|touch))\b",
    re.IGNORECASE,
)

_WORKAROUND_REMOVED_RE = re.compile(
    r"\b(?:remov|delet|dropp?|kill)(?:e|es|ed|s|ing)?\b.*\b(?:work[- ]?around|hack|kludge|quirk)",
    re.IGNORECASE,
)

_HOTFIX_RE = re.compile(
    r"\b(?:hot[- ]?fix(?:es|ed)?|emergency\s+(?:fix|patch)|urgent\s+fix|"
    r"critical\s+fix|roll[- ]?back|incident|outage)\b",
    re.IGNORECASE,
)

_CONVENTIONAL_FIX_RE = re.compile(r"^\s*fix(?:\([^)]+\))?!?:", re.IGNORECASE)
_BUGFIX_RE = re.compile(
    r"\b(?:(?<!-)fix(?:es|ed|ing)?(?!-\w)|bug(?:fix|s)?|crash(?:es|ed|ing)?|panic(?:s|ked)?|"
    r"memory\s+leak|segfault|null\s+pointer|off[- ]by[- ]one|edge[- ]?case|"
    r"corrupt(?:ion|ed)?)\b",
    re.IGNORECASE,
)

# These commits rarely touch behaviour, so what their body mentions doesn't count.
_HOUSEKEEPING_PREFIX_RE = re.compile(
    r"^\s*(?:chore|ci|build|tests?|docs?)(?:\([^)]+\))?!?:", re.IGNORECASE
)

# Lightweight noise-filter patterns for pure typo, formatting, and docs-only commits.
_NOISE_PREFIX_RE = re.compile(
    r"^\s*(?:(?:docs?|readme|style)(?:\([^)]+\))?"
    r"|\w+\((?:comments?|docs?|docstrings?|readme(?:\.md)?|typos?)\))!?:",
    re.IGNORECASE,
)
_NOISE_SUBJECT_RE = re.compile(
    r"\b(?:typos?|spell(?:ing|check)?|misspell(?:ed|ing)?|grammar|"
    r"format(?:ting|ted)|reformat(?:ting|ted)?|auto[- ]?format|code\s+format|"
    r"lint(?:ing|er)?|ruff|black|isort|prettier|eslint|gofmt|rustfmt|clang-format|"
    r"indentation|trailing\s+whitespace|whitespace\s+(?:only|cleanup|fix)|"
    r"import\s+sort(?:ing)?|sort\s+imports|docstrings?|comments?\s+only)\b",
    re.IGNORECASE,
)
# "Fix example", "fixed a comment", "fix wrong name in the config docs". The text has to be the whole
# object of the fix: "fix docs build" and "fix comment parser" are about code.
_TEXT_FIX_RE = re.compile(
    r"\b(?:fix(?:es|ed|ing)?|correct(?:s|ed)?|update)\s+"
    r"(?:"
    r"(?:(?!in\b|of\b|for\b|when\b)[^\s:,;]+\s+){0,2}"
    r"(?:typos?|comments?|examples?(?:\s+code)?|docstrings?|doc\s+strings?|readme(?:\.md)?|"
    r"(?:docs?|documentation)(?:\s+(?:bug|error|fix|issue|link|mistake|oversight|ref|reference)s?)?)"
    r"|[^:,;]+\s+in\s+(?:[^\s,;]+\s+){0,2}"
    r"(?:comment|(?:code|doc)\s+comments|docstrings?|doc\s+strings?|readme(?:\.md)?|"
    r"docs?|documentation)"
    r")"
    r"(?=\s*(?:$|[.:(]|(?:about|for|in|of|on)\b))"
    r"|\b(?:typo|comment|docs?|documentation|docstring)\s+fix(?:es)?\b",
    re.IGNORECASE,
)
# "Fix typing", "fix mypy findings", "fix type hint for send_file". As above, it has to be the whole object
# of the fix: "fix type annotation parser" is about code, and so is "fix typing that Python 3.6 lacks".
_FIX_OBJECT = (
    r"\bfix(?:es|ed|ing)?:?\s+"
    r"(?:(?!(?:and|by|for|from|in|of|on|to|when|with)\b|(?!missing\b)\w+ing\b)[^\s:,;]+\s+){0,3}"
)
_FIX_OBJECT_END = r"(?=\s*(?:$|[.:(]|(?:about|for|in|of|on|with)\b))"
_TYPING_FIX_RE = re.compile(
    _FIX_OBJECT + r"(?:type[- ](?:hint(?:s|ing)?|annotations?)|typings"
    r"|(?:mypy|(?:based)?pyright|pytype)(?:\s+(?:strict|type|typing))?"
    r"\s+(?:complaint|error|failure|finding|issue|warning)s?)" + _FIX_OBJECT_END
    + r"|\b(?:typing|type[- ](?:hint|annotation)s?)\s+fix(?:es)?\b",
    re.IGNORECASE,
)
# Elsewhere, "typing" can be about a keyboard and an "annotation" can change what the code does.
_PYTHON_TYPING_FIX_RE = re.compile(
    _FIX_OBJECT + r"(?:typing(?:\s+(?:error|issue)s?)?|annotations?)" + _FIX_OBJECT_END, re.IGNORECASE
)
_REAL_BUG_GUARD_RE = re.compile(
    r"\b(?:crash(?:es|ed|ing)?|panic(?:s|ked)?|memory\s+leak|segfault|"
    r"null\s+pointer|off[- ]by[- ]one|edge[- ]?case|corrupt(?:ion|ed)?|"
    r"security|vulnerab|overflow|underflow|exception|deadlock|race)\b",
    re.IGNORECASE,
)
_HIGH_SEVERITY_SIGNALS: frozenset[str] = frozenset(
    {"revert", "regression", "race_condition", "workaround", "hotfix"}
)
_DOC_FILE_EXTENSIONS: frozenset[str] = frozenset(
    {".md", ".mdx", ".rst", ".txt", ".adoc", ".asciidoc", ".org"}
)
_DOC_FILE_BASENAMES: frozenset[str] = frozenset(
    {"readme", "license", "licence", "changelogs", "changes", "authors", "notice", "copying"}
)

_HASH_ISSUE_RE = re.compile(r"(?:^|[\s(\[,:])(#\d+)\b")
# "Fixes #12" closes an issue, and the issue can just as well be a feature request.
_CLOSING_REFERENCE_RE = re.compile(
    r"\bfix(?:es|ed)?:?\s+(?:https?://\S+|(?:[\w./-]*#|gh-|[A-Z][A-Z0-9]{1,9}-)\d+)", re.IGNORECASE
)
_TRACKER_ISSUE_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d+)\b")

_IGNORED_TRACKER_PREFIXES: frozenset[str] = frozenset(
    {
        "AES",
        "ANSI",
        "API",
        "ARM",
        "ASCII",
        "AV",
        "AWS",
        "BASE",
        "CLI",
        "CPU",
        "CSS",
        "CSV",
        "DNS",
        "EC",
        "ECMA",
        "ES",
        "GCP",
        "GPU",
        "GRPC",
        "GUI",
        "H",
        "HDD",
        "HDMI",
        "HTML",
        "HTTP",
        "IEEE",
        "IP",
        "IPV",
        "ISO",
        "JPEG",
        "JS",
        "JSON",
        "JWT",
        "MAC",
        "MIME",
        "MP",
        "MPEG",
        "OAUTH",
        "OIDC",
        "OS",
        "PCI",
        "PDF",
        "PEP",
        "PNG",
        "PY",
        "RAM",
        "REST",
        "RFC",
        "S",
        "SAML",
        "SDK",
        "SHA",
        "SQL",
        "SSD",
        "SSL",
        "TCP",
        "TLS",
        "TOML",
        "TS",
        "UDP",
        "USB",
        "UTF",
        "UUID",
        "V",
        "VP",
        "WIN",
        "X",
        "XML",
        "YAML",
    }
)


class GitMinerError(RuntimeError):
    """Raised when a git repository cannot be inspected."""


# Diffs have to look the same whatever the user's git settings are.
_DIFF_OPTIONS = (
    "--no-color",
    "--no-ext-diff",
    "--no-textconv",
    "--src-prefix=a/",
    "--dst-prefix=b/",
    "--unified=0",
    "--inter-hunk-context=0",
    "-M",
)


@dataclass(frozen=True)
class FileChange:
    """Single file status entry from `git log --name-status`."""

    status: str
    path: str
    canonical_path: str
    old_path: str | None = None


@dataclass(frozen=True)
class MinedCommit:
    """Parsed git commit with file changes and detected fragility signals."""

    commit_hash: str
    parents: tuple[str, ...]
    author_name: str
    author_email: str
    authored_at: str
    subject: str
    body: str
    is_merge: bool
    changes: tuple[FileChange, ...]
    canonical_files: tuple[str, ...]
    matched_signals: tuple[str, ...]
    issue_refs: tuple[str, ...]


@dataclass(frozen=True)
class MinedInvariant:
    """High-signal invariant extracted from git history."""

    file_path: str
    commit_hash: str
    signal_type: str
    confidence: float
    summary: str
    created_at: str
    symbol_id: str = ""


@dataclass(frozen=True)
class Anchor:
    """What a commit changed in one file."""

    symbol_ids: tuple[str, ...] = ()
    # A generator wrote the file, so a fix in it says nothing about the file itself.
    is_generated: bool = False


@dataclass(frozen=True)
class AnchorKey:
    """Everything that decides what a commit changed in a file, apart from the resolver."""

    commit_hash: str
    # A commit at the edge of a shallow clone has none, and seems to add every file.
    parents: tuple[str, ...]
    old_path: str
    file_path: str


@dataclass(frozen=True)
class MineResult:
    """Output of mining a git repository."""

    repo_root: Path
    commits: list[MinedCommit]
    invariants: list[MinedInvariant]
    # Reason to number of commits, and reason to number of different files.
    skipped_commits: dict[str, int] = field(default_factory=dict)
    skipped_files: dict[str, int] = field(default_factory=dict)
    # Old file path to the path the file has now.
    renames: dict[str, str] = field(default_factory=dict)
    # What the symbol resolver found. Pass it to the next call, which then only looks at new commits.
    anchors: dict[AnchorKey, Anchor] = field(default_factory=dict)


@dataclass(frozen=True)
class SignalClassification:
    """Classification output for a commit message."""

    primary_signal: str | None
    confidence: float
    matched_signals: tuple[str, ...]
    issue_refs: tuple[str, ...]


def _run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_path), *args],
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise GitMinerError("`git` executable not found in PATH.") from exc
    # Text mode would turn a lone "\r" into a line break and shift line numbers.
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        stdout=result.stdout.decode("utf-8", errors="replace"),
        stderr=result.stderr.decode("utf-8", errors="replace"),
    )


def _stream_records(repo_root: Path, args: list[str]) -> Iterator[str]:
    """Run git and yield its output between record separators, while git is still running."""
    separator = RECORD_SEP.encode()
    with (
        tempfile.TemporaryFile() as errors,
        subprocess.Popen(
            ["git", "-C", str(repo_root), *args], stdout=subprocess.PIPE, stderr=errors
        ) as process,
    ):
        assert process.stdout is not None
        try:
            rest = b""
            while block := process.stdout.read(_STREAM_BLOCK_SIZE):
                *records, rest = (rest + block).split(separator)
                for record in records:
                    yield record.decode("utf-8", errors="replace")
            if rest:
                yield rest.decode("utf-8", errors="replace")
        except GeneratorExit:
            process.kill()
            raise
        if process.wait() != 0:
            errors.seek(0)
            detail = errors.read().decode("utf-8", errors="replace").strip()
            raise GitMinerError(f"git {args[0]} failed in {repo_root}: {detail}")


def resolve_repo_root(repo_path: Path) -> Path:
    """Resolve the top-level git directory for a path."""
    target = Path(repo_path).expanduser().resolve()
    if not target.exists():
        raise GitMinerError(f"Repository path does not exist: {target}")
    probe = target if target.is_dir() else target.parent
    result = _run_git(probe, ["rev-parse", "--show-toplevel"])
    if result.returncode != 0:
        detail = result.stderr.strip() or "not a git repository"
        raise GitMinerError(f"Not a git repository ({target}): {detail}")
    return Path(result.stdout.strip()).resolve()


def _has_commits(repo_root: Path) -> bool:
    result = _run_git(repo_root, ["rev-parse", "--verify", "--quiet", "HEAD"])
    return result.returncode == 0 and bool(result.stdout.strip())


def _count_commits(repo_root: Path, max_commits: int | None) -> int:
    limit = [] if max_commits is None else ["-n", str(max_commits)]
    count = _run_git(repo_root, ["rev-list", "--count", *limit, "HEAD"])
    return int(count.stdout) if count.returncode == 0 else 0


def list_tracked_files(repo_root: Path) -> list[str]:
    """Return every file in the git index, relative to the repository root."""
    return [path for path in _run_git(repo_root, ["ls-files", "-z"]).stdout.split("\0") if path]


def count_commits_since(
    repo_root: Path, is_known: Callable[[str], bool], *, head: str = "HEAD"
) -> int | None:
    """Count the commits up to `head` after the newest known one, or return None if none is known.

    Looks for it on the main line only, and not further back than 1,000 commits.
    """
    main_line = _run_git(repo_root, ["rev-list", "--first-parent", "-n", "1000", head])
    if not main_line.stdout:
        # Without a commit, nothing can be missing.
        return 0
    newest = next((commit for commit in main_line.stdout.split() if is_known(commit)), None)
    if newest is None:
        return None
    count = _run_git(repo_root, ["rev-list", "--count", f"{newest}..{head}"])
    return int(count.stdout) if count.returncode == 0 else None


def extract_issue_refs(text: str) -> tuple[str, ...]:
    """Extract unique issue references like `#123` or `PROJ-456` from commit text."""
    seen: list[str] = []
    for match in _HASH_ISSUE_RE.finditer(text):
        ref = match.group(1)
        if ref not in seen:
            seen.append(ref)
    for match in _TRACKER_ISSUE_RE.finditer(text):
        ref = match.group(1)
        prefix = ref.split("-", 1)[0]
        if prefix in _IGNORED_TRACKER_PREFIXES:
            continue
        if ref not in seen:
            seen.append(ref)
    return tuple(seen)


def _keyword_scores(text: str) -> dict[str, float]:
    """Score the signals whose keywords appear in `text`."""
    # Temporary line to see an annotation here.
    scores: dict[str, float] = {}
    if _REGRESSION_RE.search(text):
        scores["regression"] = 0.90
    if _RACE_RE.search(_RACE_JOB_NAME_RE.sub("", text)):
        scores["race_condition"] = 0.90
    if _WORKAROUND_RE.search(text):
        scores["workaround"] = 0.85
    if _HOTFIX_RE.search(text):
        scores["hotfix"] = 0.88
    if _BUGFIX_RE.search(text):
        scores["bugfix"] = 0.75
    return scores


def classify_commit_message(subject: str, body: str = "") -> SignalClassification:
    """Classify a commit's subject and body into fragility/regression signals."""
    # Temporary line to see an annotation here.
    subject_scores = _keyword_scores(subject)
    if _CONVENTIONAL_FIX_RE.search(subject):
        subject_scores["bugfix"] = 0.80
    # Git writes "This reverts commit ..." itself, so it is as good as a subject.
    if _EXPLICIT_REVERT_SUBJECT_RE.search(subject) or _EXPLICIT_REVERT_BODY_RE.search(body):
        subject_scores["revert"] = 0.95
    elif _GENERAL_REVERT_RE.search(subject):
        subject_scores["revert"] = 0.85

    body_keywords = _CLOSING_REFERENCE_RE.sub("", body)
    if _HOUSEKEEPING_PREFIX_RE.search(subject):
        body_keywords = ""
    body_scores = {
        signal: score - BODY_ONLY_PENALTY
        for signal, score in _keyword_scores(body_keywords).items()
        if signal not in subject_scores
    }

    if _WORKAROUND_REMOVED_RE.search(subject):
        subject_scores.pop("workaround", None)
        body_scores.pop("workaround", None)

    # An issue number is a link, not evidence. Squash merges put one on every commit.
    issue_refs = extract_issue_refs(f"{subject}\n{body}")

    # A body often mentions problems the commit isn't about, so the subject decides first.
    matched_signals = tuple(
        signal
        for scores in (subject_scores, body_scores)
        for signal in SIGNAL_PRIORITY
        if signal in scores
    )
    if not matched_signals:
        return SignalClassification(
            primary_signal=None,
            confidence=0.0,
            matched_signals=(),
            issue_refs=issue_refs,
        )

    primary = matched_signals[0]
    base_confidence = (subject_scores or body_scores)[primary]
    boost = 0.04 * max(0, len(subject_scores) - 1)
    return SignalClassification(
        primary_signal=primary,
        confidence=min(0.99, round(base_confidence + boost, 2)),
        matched_signals=matched_signals,
        issue_refs=issue_refs,
    )


def _is_doc_file(file_path: str) -> bool:
    p = Path(file_path)
    if p.suffix.lower() in _DOC_FILE_EXTENSIONS:
        return True
    stem = p.stem.lower()
    return stem in _DOC_FILE_BASENAMES and p.suffix == ""


def _only_fixes_typing(subject: str, files: Sequence[str]) -> bool:
    if _TYPING_FIX_RE.search(subject):
        return True
    has_python = any(file_path.endswith((".py", ".pyi")) for file_path in files)
    return has_python and _PYTHON_TYPING_FIX_RE.search(subject) is not None


def is_noise_commit(
    subject: str,
    body: str,
    canonical_files: Sequence[str],
    classification: SignalClassification,
) -> bool:
    """Return True for pure typo, formatting, typing, or docs-only commits."""
    if canonical_files and all(_is_doc_file(f) for f in canonical_files):
        return True

    if _NOISE_PREFIX_RE.search(subject) and classification.primary_signal != "revert":
        return True

    # "Fix broken example" reads as a regression, so this comes before the severity check.
    if (
        classification.primary_signal in ("bugfix", "regression")
        and _TEXT_FIX_RE.search(subject)
        and not _REAL_BUG_GUARD_RE.search(subject)
    ):
        return True

    if (
        classification.primary_signal == "bugfix"
        and _only_fixes_typing(subject, canonical_files)
        and not _REAL_BUG_GUARD_RE.search(f"{subject}\n{body}")
    ):
        return True

    if classification.primary_signal in _HIGH_SEVERITY_SIGNALS:
        return False

    if _NOISE_SUBJECT_RE.search(subject):
        full_text = f"{subject}\n{body}"
        if not _REAL_BUG_GUARD_RE.search(full_text):
            return True

    return False


def _normalize_git_path(path: str) -> str:
    normalized = path.replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def _split_diff_by_file(raw_diff: str) -> dict[str, str]:
    """Split unified `git show` / `git diff` output into per-file diff chunks."""
    return {
        _normalize_git_path(file_diff.path): "\n".join(file_diff.lines) + "\n"
        for file_diff in split_files(raw_diff)
    }


def get_file_at_commit(
    repo_root: Path, commit_hash: str, file_path: str, *, batch: GitBatch | None = None
) -> str | None:
    """Return file contents at `<commit_hash>:<file_path>`, or None if unavailable/binary.

    To read many files, pass a `batch`: it asks one git process instead of starting one per file.
    """
    norm = _normalize_git_path(file_path)
    if batch is None:
        with GitBatch(repo_root) as single:
            content = single.read_file(commit_hash, norm)
    else:
        content = batch.read_file(commit_hash, norm)
    if content is None or b"\x00" in content:
        return None
    return content.decode("utf-8", errors="replace")


def get_staged_file(repo_root: Path, file_path: str) -> str | None:
    """Return staged file contents from the git index (`:<file_path>`), or None."""
    norm = _normalize_git_path(file_path)
    result = _run_git(repo_root, ["show", f":{norm}"])
    if result.returncode != 0 or "\x00" in result.stdout:
        return None
    return result.stdout


def is_in_git(repo_root: Path, file_path: str, commit: str = "") -> bool:
    """Return True if a commit has this file, or the git index if no commit is given."""
    name = f"{commit}:{_normalize_git_path(file_path)}"
    return _run_git(repo_root, ["cat-file", "-e", name]).returncode == 0


def get_commit_file_diffs(
    repo_root: Path, commit_hash: str, *, context_lines: int = 0, batch: GitBatch | None = None
) -> dict[str, str]:
    """Return per-file unified diffs for a single commit (handles root and merge commits).

    `commit_hash` has to be a full hash. A `batch` always needs the same `context_lines`.
    """
    options = [*_DIFF_OPTIONS, f"--unified={context_lines}"]
    if batch is None:
        with GitBatch(repo_root) as single:
            diff = single.read_diff(commit_hash, options)
    else:
        diff = batch.read_diff(commit_hash, options)
    return _split_diff_by_file(diff.decode("utf-8", errors="replace"))


def is_shallow(repo_root: Path) -> bool:
    """Return True if this clone has only part of the history."""
    return _run_git(repo_root, ["rev-parse", "--is-shallow-repository"]).stdout.strip() == "true"


def find_branch_start(repo_root: Path, base: str) -> str:
    """Return the commit where the current branch left `base`."""
    commit = _run_git(
        repo_root, ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{base}^{{commit}}"]
    ).stdout.strip()
    start = _run_git(repo_root, ["merge-base", commit, "HEAD"]).stdout.strip() if commit else ""
    if start:
        return start
    problem = (
        f"The current branch and {base} have no commit in common."
        if commit
        else f"There is no branch or commit called {base}."
    )
    if is_shallow(repo_root):
        problem += (
            " This clone has only part of the history. Run `git fetch --unshallow`, or set "
            "`fetch-depth: 0` for actions/checkout."
        )
    raise GitMinerError(problem)


def list_commits_after(repo_root: Path, start: str) -> set[str]:
    """Return the hashes of the commits on the current branch that aren't in `start`."""
    return set(_run_git(repo_root, ["rev-list", f"{start}..HEAD"]).stdout.split())


def get_branch_diff(repo_root: Path, start: str) -> str:
    """Return what the commits after `start` changed, without uncommitted changes."""
    return _run_diff(repo_root, [start, "HEAD"])


def get_working_tree_diff(repo_root: Path, *, staged: bool = False) -> str:
    """Return `-U0` unified git diff for unstaged or staged (`--cached`) changes."""
    return _run_diff(repo_root, ["--cached"] if staged else [])


def get_uncommitted_diff(repo_root: Path) -> str:
    """Return the `-U0` diff of everything that isn't committed yet, staged or not."""
    # Without a commit there is no HEAD, and nothing that could have broken before.
    return _run_diff(repo_root, ["HEAD"]) if _has_commits(repo_root) else ""


def _run_diff(repo_root: Path, args: list[str]) -> str:
    result = _run_git(repo_root, ["diff", *_DIFF_OPTIONS, *args])
    if result.returncode != 0:
        detail = result.stderr.strip() or "git diff failed"
        raise GitMinerError(f"git diff failed in {repo_root}: {detail}")
    return result.stdout


def get_staged_renames(repo_root: Path) -> dict[str, str]:
    """Return the new path of every file renamed in the staged changes, with its old path."""
    return {
        file_diff.path: file_diff.old_path
        for file_diff in split_files(get_working_tree_diff(repo_root, staged=True))
        if file_diff.old_path
    }


def _parse_name_status_z(
    raw_files_section: str,
    rename_map: dict[str, str],
) -> tuple[tuple[FileChange, ...], tuple[str, ...]]:
    """Parse NUL-delimited `--name-status -z` tokens while tracking file renames."""
    cleaned = raw_files_section.lstrip("\r\n\x00")
    if not cleaned:
        return (), ()

    tokens = [tok for tok in cleaned.split("\x00") if tok]
    changes: list[FileChange] = []
    canonical_seen: list[str] = []

    idx = 0
    total = len(tokens)
    while idx < total:
        status = tokens[idx]
        idx += 1
        code = status[0] if status else ""
        if code in ("R", "C"):
            if idx + 1 >= total:
                break
            old_path = _normalize_git_path(tokens[idx])
            new_path = _normalize_git_path(tokens[idx + 1])
            idx += 2
            canonical = rename_map.get(new_path, new_path)
            if code == "R" and old_path:
                rename_map[old_path] = canonical
            changes.append(
                FileChange(
                    status=status,
                    path=new_path,
                    canonical_path=canonical,
                    old_path=old_path,
                )
            )
            if canonical and canonical not in canonical_seen:
                canonical_seen.append(canonical)
        else:
            if idx >= total:
                break
            path = _normalize_git_path(tokens[idx])
            idx += 1
            canonical = rename_map.get(path, path)
            changes.append(
                FileChange(
                    status=status,
                    path=path,
                    canonical_path=canonical,
                )
            )
            if canonical and canonical not in canonical_seen:
                canonical_seen.append(canonical)

    return tuple(changes), tuple(canonical_seen)


def _build_invariant_summary(
    subject: str,
    classification: SignalClassification,
) -> str:
    extras: list[str] = []
    secondary = [
        sig
        for sig in classification.matched_signals
        if sig != classification.primary_signal
    ]
    if secondary:
        extras.append(f"also: {', '.join(secondary)}")
    missing_refs = [ref for ref in classification.issue_refs if ref not in subject]
    if missing_refs:
        extras.append(f"refs: {', '.join(missing_refs)}")
    if not extras:
        return subject
    return f"{subject} [{'; '.join(extras)}]"


def _skip_reason(file_path: str, ignore: IgnoreRules) -> str | None:
    """Return why a file gets no scars, or None. The user's patterns win over the built-in list."""
    decision = ignore.decide(file_path)
    if decision is None:
        return skipped_file_kind(file_path)
    return "ignored files" if decision else None


def _group_by_merge(commits: Sequence[MinedCommit]) -> dict[str, str]:
    """Map each merge into the main line, and every commit it brought in, to the merge's hash."""
    by_hash = {commit.commit_hash: commit for commit in commits}
    main_line: list[MinedCommit] = []
    current = commits[0] if commits else None
    while current is not None:
        main_line.append(current)
        current = by_hash.get(current.parents[0]) if current.parents else None

    groups: dict[str, str] = {}
    seen = {commit.commit_hash for commit in main_line}
    # Oldest first, so each commit belongs to the first merge that contains it.
    for merge in reversed(main_line):
        if not merge.is_merge:
            continue
        groups[merge.commit_hash] = merge.commit_hash
        pending = list(merge.parents[1:])
        while pending:
            commit = by_hash.get(pending.pop())
            if commit is None or commit.commit_hash in seen:
                continue
            seen.add(commit.commit_hash)
            groups[commit.commit_hash] = merge.commit_hash
            pending.extend(commit.parents)
    return groups


def _drop_merged_twice(
    invariants: list[MinedInvariant], commits: Sequence[MinedCommit]
) -> list[MinedInvariant]:
    """Drop what a merge says about a file if a commit it brought in already says it."""
    groups = _group_by_merge(commits)
    merges = {commit.commit_hash for commit in commits if commit.is_merge}
    covered = {
        (groups[inv.commit_hash], inv.file_path)
        for inv in invariants
        if inv.commit_hash in groups and inv.commit_hash not in merges
    }
    return [
        inv
        for inv in invariants
        if inv.commit_hash not in merges
        or (groups.get(inv.commit_hash), inv.file_path) not in covered
    ]


class _AnchorFinder:
    """Finds the symbols that commits changed, by comparing their diffs with the code."""

    def __init__(
        self,
        repo_root: Path,
        symbol_resolver: SymbolResolver | None,
        batch: GitBatch,
        known: Mapping[AnchorKey, Anchor],
    ) -> None:
        self._repo_root = repo_root
        self._batch = batch
        self._symbol_resolver = symbol_resolver
        self._known = known
        self.found: dict[AnchorKey, Anchor] = {}
        # The diffs of the commit that was asked about last.
        self._diffs_of = ""
        self._diffs: dict[str, str] = {}

    def find(self, commit: MinedCommit, change: FileChange | None, file_path: str) -> Anchor:
        """Return what a commit changed in a file, which is called `file_path` now."""
        if self._symbol_resolver is None or change is None or change.status.startswith("D"):
            return Anchor()
        key = AnchorKey(commit.commit_hash, commit.parents, change.path, file_path)
        anchor = self._known.get(key)
        if anchor is None:
            anchor = self._look(commit, change, file_path, self._symbol_resolver)
        if anchor is None:
            # Nothing to read. That can be a damaged repository, so the next scan tries again.
            return Anchor()
        self.found[key] = anchor
        return anchor

    def _look(
        self, commit: MinedCommit, change: FileChange, file_path: str, resolver: SymbolResolver
    ) -> Anchor | None:
        if self._diffs_of != commit.commit_hash:
            self._diffs = get_commit_file_diffs(
                self._repo_root, commit.commit_hash, batch=self._batch
            )
            self._diffs_of = commit.commit_hash
        file_diff = self._diffs.get(change.path, "")
        if not file_diff:
            return None
        source = get_file_at_commit(
            self._repo_root, commit.commit_hash, change.path, batch=self._batch
        )
        if source is None:
            return None
        symbol_ids = resolver(file_path, source, file_diff)
        return Anchor(
            symbol_ids=tuple(dict.fromkeys(symbol_id for symbol_id in symbol_ids if symbol_id)),
            is_generated=has_generated_header(source),
        )


def mine_repository(
    repo_path: str | Path,
    *,
    max_commits: int | None = None,
    hotspot_threshold: int = 3,
    symbol_resolver: SymbolResolver | None = None,
    ignore: IgnoreRules | None = None,
    known_anchors: Mapping[AnchorKey, Anchor] | None = None,
    on_progress: ProgressCallback | None = None,
) -> MineResult:
    """Mine git log for high-signal regression, revert, workaround, and hotspot invariants.

    `known_anchors` are the `anchors` of an earlier result with the same resolver. The result is the
    same with or without them, because reading the log and weighing it always starts from scratch.
    `on_progress` is called before each commit, with the number of commits done and of all commits.
    """
    repo_root = resolve_repo_root(Path(repo_path))
    if not _has_commits(repo_root):
        return MineResult(repo_root=repo_root, commits=[], invariants=[])

    cmd = [
        "log",
        "--no-color",
        "--encoding=UTF-8",
        "--root",
        "-M",
        "--diff-merges=first-parent",
        "--name-status",
        "-z",
        f"--format={GIT_LOG_FORMAT}",
    ]
    if max_commits is not None:
        if max_commits <= 0:
            return MineResult(repo_root=repo_root, commits=[], invariants=[])
        cmd.extend(["-n", str(max_commits)])

    ignore = ignore or IgnoreRules()
    commits: list[MinedCommit] = []
    invariants: list[MinedInvariant] = []
    skipped_commits: Counter[str] = Counter()
    skipped_paths: dict[str, str] = {}
    rename_map: dict[str, str] = {}

    total = _count_commits(repo_root, max_commits) if on_progress is not None else 0

    with GitBatch(repo_root) as batch:
        finder = _AnchorFinder(repo_root, symbol_resolver, batch, known_anchors or {})
        for chunk in _stream_records(repo_root, cmd):
            if not chunk:
                continue
            parts = chunk.split(FIELD_SEP, 7)
            if len(parts) < 8:
                continue
            commit_hash = parts[0].strip()
            if not commit_hash:
                continue
            if on_progress is not None:
                on_progress(len(commits), total)
            parents = tuple(p for p in parts[1].strip().split() if p)
            author_name = parts[2].strip()
            author_email = parts[3].strip()
            authored_at = parts[4].strip()
            subject = parts[5].strip()
            body = parts[6].strip()
            raw_files_section = parts[7]

            is_merge = len(parents) > 1
            changes, canonical_files = _parse_name_status_z(raw_files_section, rename_map)
            classification = classify_commit_message(subject, body)

            mined_commit = MinedCommit(
                commit_hash=commit_hash,
                parents=parents,
                author_name=author_name,
                author_email=author_email,
                authored_at=authored_at,
                subject=subject,
                body=body,
                is_merge=is_merge,
                changes=changes,
                canonical_files=canonical_files,
                matched_signals=classification.matched_signals,
                issue_refs=classification.issue_refs,
            )
            commits.append(mined_commit)

            if is_maintenance_bot(author_name, author_email):
                skipped_commits["bots"] += 1
                continue

            if classification.primary_signal is None or not canonical_files:
                continue

            scar_files: list[str] = []
            for file_path in canonical_files:
                reason = _skip_reason(file_path, ignore)
                if reason is None:
                    scar_files.append(file_path)
                else:
                    skipped_paths[file_path] = reason
            if not scar_files:
                continue
            if is_noise_commit(subject, body, scar_files, classification):
                skipped_commits["docs, typing or formatting"] += 1
                continue

            summary = _build_invariant_summary(subject, classification)

            # Map each canonical path to its FileChange at this commit for AST anchoring.
            change_by_canonical: dict[str, FileChange] = {}
            for change in changes:
                if change.canonical_path and change.canonical_path not in change_by_canonical:
                    change_by_canonical[change.canonical_path] = change

            for file_path in scar_files:
                anchor = finder.find(mined_commit, change_by_canonical.get(file_path), file_path)
                if anchor.is_generated and ignore.decide(file_path) is None:
                    skipped_paths[file_path] = "generated files"
                    continue

                for sym_id in anchor.symbol_ids or ("",):
                    invariants.append(
                        MinedInvariant(
                            file_path=file_path,
                            commit_hash=commit_hash,
                            signal_type=classification.primary_signal,
                            confidence=classification.confidence,
                            summary=summary,
                            created_at=authored_at,
                            symbol_id=sym_id,
                        )
                    )

    invariants = _drop_merged_twice(invariants, commits)

    if hotspot_threshold > 0:
        commits_by_hash = {commit.commit_hash: commit for commit in commits}
        # File path and symbol ID (empty for the file as a whole) to its commits, newest first.
        hotspot_commits: dict[tuple[str, str], list[MinedCommit]] = defaultdict(list)
        for inv in invariants:
            for spot in {"", inv.symbol_id}:
                fixes = hotspot_commits[inv.file_path, spot]
                if not fixes or fixes[-1].commit_hash != inv.commit_hash:
                    fixes.append(commits_by_hash[inv.commit_hash])
        for (file_path, symbol_id), fix_commits in sorted(hotspot_commits.items()):
            if len(fix_commits) >= hotspot_threshold:
                latest = fix_commits[0]
                confidence = min(
                    0.95,
                    round(0.70 + 0.05 * (len(fix_commits) - hotspot_threshold + 1), 2),
                )
                invariants.append(
                    MinedInvariant(
                        file_path=file_path,
                        commit_hash=latest.commit_hash,
                        signal_type="hotspot",
                        confidence=confidence,
                        summary=(
                            f"Repeated-fix hotspot: {len(fix_commits)} fix/regression commits "
                            f"touched {symbol_id or file_path} (latest: {latest.subject})"
                        ),
                        created_at=latest.authored_at,
                        symbol_id=symbol_id,
                    )
                )

    return MineResult(
        repo_root=repo_root,
        commits=commits,
        invariants=invariants,
        skipped_commits=dict(skipped_commits.most_common()),
        skipped_files=dict(Counter(skipped_paths.values()).most_common()),
        renames={old: new for old, new in rename_map.items() if old != new},
        anchors=finder.found,
    )
