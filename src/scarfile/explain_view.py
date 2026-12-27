"""Turn an explain report into text for the terminal."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from scarfile.explain import CommitReport, Place, Report
from scarfile.ranking import RankedScar
from scarfile.store import PinnedRule

SIGNAL_STYLES: dict[str, str] = {
    "pinned": "bold white on red",
    "revert": "bold red",
    "regression": "red",
    "race_condition": "bold magenta",
    "hotfix": "bold yellow",
    "workaround": "yellow",
    "hotspot": "bold dark_orange",
    "bugfix": "cyan",
}

_RISK_STYLES: dict[str, str] = {"high": "bold red", "medium": "bold yellow", "low": "bold green"}


_MIN_BODY_WIDTH = 24

DIFF_LINES_SHOWN = 40

# Diff lines by commit hash, file path and symbol ID.
Diffs = Mapping[tuple[str, str, str], Sequence[str]]


def render_report(
    report: Report, *, width: int | None = None, scores: bool = False, diffs: Diffs | None = None
) -> Text:
    """Lay out a report. Lines wrap at `width`, or never if it's None. Diffs never wrap."""
    blocks = [_summary(report, width)]
    if report.rules:
        blocks.append(_rules(report.rules, width))
    blocks.extend(_place(place, width, scores=scores, diffs=diffs or {}) for place in report.places)
    if hint := _hidden(report):
        blocks.append(_hanging(Text(""), Text(hint, style="dim"), width))
    return Text("\n\n").join(blocks)


def render_commit(
    report: CommitReport,
    *,
    width: int | None = None,
    scores: bool = False,
    diffs: Diffs | None = None,
) -> Text:
    """Lay out what one commit was about and where it left scars."""
    commit = report.commit
    title = _hanging(
        Text.assemble((commit.commit_hash[:8], "bold"), "  "), Text(commit.subject, "bold"), width
    )
    facts = f"{commit.authored_at[:10]} by {commit.author_name}"
    if not report.scars:
        reason = Text("It left no scars, so scarfile doesn't see it as a fix or it was skipped.")
        return Text("\n\n").join([Text("\n").join([title, Text(facts)]), reason])

    signal = report.scars[0].detail.invariant.signal_type
    facts_line = Text.assemble(f"{facts}, ", (signal.replace("_", " "), SIGNAL_STYLES.get(signal, "")))
    blocks = [Text("\n").join([title, facts_line])]
    if commit.body:
        lines = commit.body.splitlines()
        blocks.append(
            Text("\n").join(_hanging(Text("  "), Text(line), width) if line else Text() for line in lines)
        )

    places = [Text("Scars", style="bold")]
    for scar in report.scars:
        inv = scar.detail.invariant
        line = _hanging(Text("  "), Text(inv.symbol_id or inv.file_path, "magenta"), width)
        places.append(line)
        if scores:
            places.append(_hanging(Text("    "), Text(scar.score.breakdown, style="dim"), width))
        places.extend(_diff(scar, diffs or {}))
    if report.hidden_scars:
        places.append(Text(f"  and {report.hidden_scars} more. Add --all to see them.", style="dim"))
    blocks.append(Text("\n").join(places))
    if diffs is None:
        blocks.append(Text("Add --diff to see what changed.", style="dim"))
    return Text("\n\n").join(blocks)


def _hanging(prefix: Text, body: Text, width: int | None) -> Text:
    """Put `body` after `prefix`, and indent the lines it wraps to by the same amount."""
    if width is None:
        return prefix + body
    indent = cell_len(prefix.plain)
    if indent and width - indent < _MIN_BODY_WIDTH:
        # Too narrow for two columns, so the body goes below the prefix.
        prefix.rstrip()
        indent = 4
        prefix = prefix + Text("\n" + " " * indent) if prefix else Text(" " * indent)
    lines = body.wrap(Console(width=width), max(1, width - indent))
    for line in lines:
        line.rstrip()
    return prefix + Text("\n" + " " * indent).join(lines)


def _summary(report: Report, width: int | None) -> Text:
    title = Text(report.target, style="bold")
    lines = []
    if report.history is None:
        lines.append(title)
        if report.is_scanned:
            lines.append(Text("Nothing broke here in the history that was scanned."))
    else:
        risk = report.history.risk
        lines.append(Text.assemble(title, ": ", (f"{risk} risk", _RISK_STYLES[risk])))
        count = len(report.history.scars)
        times = "once" if count == 1 else f"{count} times"
        lines.append(
            Text(
                f"Broke {times}, last on {report.history.last_date}: {report.history.reason}."
                if count > 1
                else f"Broke {times}, on {report.history.last_date}: {report.history.reason}."
            )
        )
    if report.rules:
        count = len(report.rules)
        lines.append(Text(f"{count} pinned rule{'' if count == 1 else 's'} to keep."))
    return Text("\n").join(_hanging(Text(""), line, width) for line in lines)


def _rules(rules: Sequence[PinnedRule], width: int | None) -> Text:
    lines = [Text("Pinned rules", style="bold")]
    for rule in rules:
        where = rule.symbol_id.partition("::")[2] or "Whole file"
        body = Text.assemble((where, "magenta"), f": {rule.rule}")
        lines.append(_hanging(Text.assemble("  ", (rule.id, "dim"), "  "), body, width))
    return Text("\n").join(lines)


def _hidden(report: Report) -> str:
    if report.hidden_places:
        places = len(report.hidden_places)
        scars = sum(len(place.scars) for place in report.hidden_places)
        return (
            f"{places} more place{'' if places == 1 else 's'} with "
            f"{scars} scar{'' if scars == 1 else 's'}. Add --all to see everything."
        )
    if any(place.hidden_scars for place in report.places):
        return "Add --all to see everything."
    return ""


def _place(place: Place, width: int | None, *, scores: bool, diffs: Diffs) -> Text:
    heading = Text(place.name, style="bold magenta")
    facts = []
    if place.is_hotspot:
        facts.append("hotspot")
    if place.history is not None:
        facts += [place.history.reason, f"last {place.history.last_date}"]
    lines = [_hanging(Text(""), Text.assemble(heading, ("  " + ", ".join(facts), "")), width)]

    signals = {scar.detail.invariant.signal_type for scar in place.scars}
    # The heading already says so if all of them are plain bugfixes.
    signal_width = 0 if signals <= {"bugfix"} else max(len(signal) for signal in signals)
    for scar in place.scars:
        lines.append(_scar(scar, width, signal_width=signal_width, scores=scores))
        lines.extend(_diff(scar, diffs))
    if place.hidden_scars:
        lines.append(Text(f"  and {place.hidden_scars} more", style="dim"))
    return Text("\n").join(lines)


def _diff(scar: RankedScar, diffs: Diffs) -> list[Text]:
    inv = scar.detail.invariant
    diff = diffs.get((inv.commit_hash, inv.file_path, inv.symbol_id), ())
    styles = {"+": "green", "-": "red", "@": "cyan"}
    lines = [Text(f"    {line}", style=styles.get(line[:1], "")) for line in diff[:DIFF_LINES_SHOWN]]
    if len(diff) > DIFF_LINES_SHOWN:
        more = len(diff) - DIFF_LINES_SHOWN
        lines.append(Text(f"    {more} more lines, see git show {inv.commit_hash[:8]}", style="dim"))
    return lines


def _scar(scar: RankedScar, width: int | None, *, signal_width: int, scores: bool) -> Text:
    inv = scar.detail.invariant
    prefix = Text.assemble(
        "  ", (inv.commit_hash[:8], "dim"), "  ", (scar.detail.authored_at[:10], "dim"), "  "
    )
    if signal_width:
        name = inv.signal_type.replace("_", " ").ljust(signal_width)
        prefix.append(name, style=SIGNAL_STYLES.get(inv.signal_type, "white")).append("  ")
    is_hotspot = inv.signal_type == "hotspot"
    title = Text(inv.summary if is_hotspot else scar.detail.commit_subject)
    line = _hanging(prefix, title, width)
    if scores:
        indent = Text(" " * cell_len(prefix.plain))
        line = Text("\n").join(
            [line, _hanging(indent, Text(scar.score.breakdown, style="dim"), width)]
        )
    return line
