"""Remember which scars someone has reviewed, in `.scarfile/reviews.json`.

A review belongs to one version of the code. It stores a fingerprint of the function or file, and
stops counting as soon as that changes, so the next change gets a warning again.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from scarfile.ast_anchor import extract_symbols
from scarfile.diff_text import split_lines
from scarfile.store import load_json_list
from scarfile.symbol_names import is_same_symbol

DEFAULT_REVIEWS_RELATIVE_PATH = Path(".scarfile") / "reviews.json"


@dataclass(frozen=True)
class Review:
    """One reviewed scar: what a commit fixed in a symbol, or in a file if `symbol_id` is empty."""

    commit_hash: str
    file_path: str
    symbol_id: str
    fingerprint: str
    reason: str
    created_at: str

    @property
    def place(self) -> tuple[str, str, str]:
        """Return what identifies the scar."""
        return self.commit_hash, self.file_path, self.symbol_id


def fingerprint(source: str, file_path: str, symbol_id: str) -> str:
    """Hash the code of a symbol, or of the whole file without one.

    Line endings and spaces at the end of a line don't count, since git may change them on checkout.
    """
    lines = [line.rstrip() for line in split_lines(source)]
    spans = [
        (symbol.start_line, symbol.end_line)
        for symbol in extract_symbols(source, file_path)
        if symbol_id and is_same_symbol(symbol_id, symbol.symbol_id)
    ]
    code = [line for start, end in spans for line in lines[start - 1 : end]] or lines
    return hashlib.sha256("\n".join(code).strip().encode("utf-8", errors="replace")).hexdigest()[:16]


class ReviewStore:
    """Reads and writes the reviews."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> list[Review]:
        """Return every review, or an empty list if there is no file."""
        return [
            Review(**{name: str(item.get(name) or "") for name in Review.__dataclass_fields__})
            for item in load_json_list(self.path)
        ]

    def add(self, reviews: Iterable[Review]) -> None:
        """Save reviews. A new one replaces the old one for the same scar."""
        merged = {review.place: review for review in self.load()}
        merged.update({review.place: review for review in reviews})
        self._save(list(merged.values()))

    def _save(self, reviews: Sequence[Review]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps([asdict(review) for review in reviews], indent=2) + "\n"
        self.path.write_text(text, encoding="utf-8", newline="\n")
