"""Render a :class:`behaves_like.api.Report` as text, JSON or JUnit XML."""

from __future__ import annotations

import json
import textwrap
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape, quoteattr

from behaves_like import __version__
from behaves_like.model import Observation, bytes_of, show
from behaves_like.score import zero_failure_bound

if TYPE_CHECKING:
    from behaves_like.api import Finding, Report
    from behaves_like.masking import Mask

FORMATS = ("text", "json", "junit")


def not_graded(report: Report) -> str:
    """Why ``report`` carries no verdict (only meaningful when ``report.graded`` is false)."""
    if not report.results:
        return "there are no inputs: nothing was generated and no seed input was given"
    return "no input could be scored: the reference disagreed with itself on every input"


def _clean(text: str) -> str:
    """``text`` without characters that cannot be written as UTF-8 (bytes that were not valid
    UTF-8 in a program's output are held as lone surrogates); they are shown as ``\\xNN``."""
    if text.isascii():
        return text
    return "".join(show(bytes_of(ch), 8) if "\ud800" <= ch <= "\udfff" else ch for ch in text)


def _observation_line(obs: Observation) -> str:
    parts = [obs.status]
    if obs.stdout:
        parts.append(f'stdout="{show(obs.stdout, 160)}"')
    if obs.stderr:
        parts.append(f'stderr="{show(obs.stderr, 160)}"')
    for change in obs.files:
        content = ""
        if change.state is not None and change.state.kind == "file":
            content = f'="{show(change.state.content, 80)}"'
        parts.append(f"{change.change} {change.path}{content}")
    return " ".join(parts)


def _finding_lines(index: int, finding: Finding) -> list[str]:
    classes = " ".join(finding.class_ids[:6])
    if len(finding.class_ids) > 6:
        classes += f" and {len(finding.class_ids) - 6} more"
    minimal = "one-minimal" if finding.one_minimal else "not minimized"
    lines = [
        f"[{index}] {finding.signature}",
        f"    seen on {finding.inputs_with_signature} input(s)"
        + (f" in {len(finding.class_ids)} class(es): {classes}" if classes else ""),
        f"    reproducer ({finding.size} units, from {finding.original_size}, {minimal}): "
        + finding.case.describe(),
    ]
    lines += [f"    {d.aspect} [{d.kind}] {d.detail}" for d in finding.divergence.differences]
    lines.append("    expected: " + _observation_line(finding.expected))
    lines.append("    actual:   " + _observation_line(finding.actual))
    return lines


WIDTH = 88  # the sentences of the text report are wrapped to this width


def wrapped(text: str, indent: str = "  ") -> list[str]:
    """A sentence of the report as lines of at most WIDTH characters, later lines indented.

    Only the tool's own sentences are wrapped.  Lines that show data (a reproducer, an
    observation, a mask) are printed whole: a break inside them would change what they say.
    """
    lines = textwrap.wrap(
        text, width=WIDTH, subsequent_indent=indent, break_long_words=False, break_on_hyphens=False
    )
    return lines or [text]


def _mask_lines(masks: list[tuple[str, Mask]], limit: int = 12) -> list[str]:
    """The mask report: one entry per distinct mask with the classes or inputs it applies to."""
    groups: dict[tuple[str, str, str, int | None], list[tuple[str, Mask]]] = {}
    for scope, mask in masks:
        groups.setdefault((mask.kind, mask.stream, mask.shape, mask.line), []).append((scope, mask))
    lines = wrapped(
        f"masks learned from reference runs: {len(groups)} "
        "(<type> is masked; {type} is any value of that type, compared as is)"
    )
    for members in list(groups.values())[:limit]:
        scopes = [scope for scope, _ in members]
        more = f" and {len(scopes) - 6} more" if len(scopes) > 6 else ""
        lines.append(f"  {members[0][1].describe()}")
        lines.append(f"    applies to {len(scopes)}: {' '.join(scopes[:6])}{more}")
    if len(groups) > limit:
        lines.append(f"  ... {len(groups) - limit} more in the JSON report")
    return lines


def render_text(report: Report) -> str:
    suite, score = report.suite, report.score
    flaky = len(report.results) - len(report.scored)
    lines = [
        f"behaves-like {__version__}",
        f"reference: {report.reference}",
        f"candidate: {report.candidate}",
        "",
        f"inputs: {len(report.results)} ({len(report.scored)} scored, {flaky} flaky)   "
        f"behavior classes: {len(suite.classes)}",
        f"runs: {report.reference_runs} reference, {report.candidate_runs} candidate",
        "new classes per 100 inputs: " + ", ".join(str(n) for n in report.saturation()),
    ]
    masks = suite.all_masks() if report.masking else []
    if not report.masking:
        lines.append("masks: disabled (raw comparison)")
    elif masks:
        lines += _mask_lines(masks)
    else:
        lines.append("masks learned from reference runs: none (reference output was stable)")
    for note in suite.notes:
        lines += wrapped(f"note: {note}", "      ")
    unscored = [c for c in suite.cases if c.flaky]
    if unscored:
        lines.append(f"flaky inputs (excluded from the score): {len(unscored)}")
        for entry in unscored[:5]:
            lines.append(f"  {entry.id} {entry.case.describe()}: {'; '.join(entry.flaky)}")
        if len(unscored) > 5:
            lines.append(f"  ... {len(unscored) - 5} more in the JSON report")
    percent = round(score.confidence * 100)
    lines.append("")
    if report.graded:
        lines += [
            "score",
            f"  classes agreeing: {score.classes.agree}/{score.classes.total} = "
            f"{score.classes.value:.3f}  ({percent}% bootstrap interval "
            f"{score.classes.low:.3f}-{score.classes.high:.3f})",
            f"  inputs agreeing:  {score.cases.agree}/{score.cases.total} = "
            f"{score.cases.value:.3f}  ({percent}% bootstrap interval "
            f"{score.cases.low:.3f}-{score.cases.high:.3f})",
        ]
    else:
        lines.append("score: none (no input was scored)")
    if score.perfect and score.classes.total:
        bound = zero_failure_bound(score.classes.total, score.confidence)
        noun = "class" if score.classes.total == 1 else "classes"
        lines += wrapped(
            f"  no disagreement seen; with {score.classes.total} {noun} that is compatible "
            f"with up to {bound:.1%} of classes disagreeing ({percent}% bound)",
            "  ",
        )
    lines.append("")
    if report.findings:
        lines.append(f"divergences: {len(report.findings)} distinct")
        for index, finding in enumerate(report.findings, start=1):
            lines += _finding_lines(index, finding)
        if len({finding.signature for finding in report.findings}) < len(report.findings):
            lines += wrapped(
                "entries with the same kind of difference stay separate because their minimized "
                "inputs differ; they can be one defect that is reached in more than one way, "
                "such as two spellings of an option"
            )
        lines.append("")
    if report.not_reproduced:
        lines += [
            f"{report.not_reproduced} diverging input(s) did not diverge again when both "
            "programs were run once more: the candidate's own output may vary between runs",
            "",
        ]
    if not report.graded:
        lines += wrapped(f"result: NOT GRADED, {not_graded(report)}")
    elif not score.perfect:
        lines.append("result: DIVERGES")
    else:
        lines.append("result: AGREES on every behavior class exercised")
    return _clean("\n".join(lines) + "\n")


def render_json(report: Report) -> str:
    return json.dumps(report.to_json(), indent=1, sort_keys=True) + "\n"


def render_junit(report: Report) -> str:
    """One test case per behavior class; a class fails when any of its inputs diverges."""
    by_class: dict[str, list[str]] = {}
    for result in report.scored:
        if result.divergence is not None:
            by_class.setdefault(result.case.class_id, []).append(
                f"{result.case.id}: {result.divergence.signature}\n"
                f"  input: {result.case.case.describe()}\n"
                f"  {result.divergence.describe()}"
            )
    failures = len(by_class)
    errors = 0 if report.graded else 1
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<testsuite name="behaves-like" tests="{len(report.suite.classes) + errors}" '
        f'failures="{failures}" errors="{errors}" time="{report.elapsed:.3f}">',
        "  <properties>",
        f'    <property name="reference" value={quoteattr(report.reference)}/>',
        f'    <property name="candidate" value={quoteattr(report.candidate)}/>',
    ]
    if report.graded:
        out += [
            f'    <property name="class_score" value="{report.score.classes.value:.6f}"/>',
            f'    <property name="case_score" value="{report.score.cases.value:.6f}"/>',
        ]
    out.append("  </properties>")
    for cls in report.suite.classes:
        name = quoteattr(f"{cls.id} {cls.fingerprint}")
        problems = by_class.get(cls.id)
        if not problems:
            out.append(f'  <testcase classname="behaves-like" name={name}/>')
            continue
        message = quoteattr(f"{len(problems)} input(s) diverge")
        body = escape("\n".join(problems[:5]))
        out.append(f'  <testcase classname="behaves-like" name={name}>')
        out.append(f"    <failure message={message}>{body}</failure>")
        out.append("  </testcase>")
    if not report.graded:
        out.append('  <testcase classname="behaves-like" name="verdict">')
        out.append(f"    <error message={quoteattr(not_graded(report))}/>")
        out.append("  </testcase>")
    out.append("</testsuite>")
    text = _clean("\n".join(out) + "\n")
    return "".join(ch if ch in "\n\t" or ord(ch) >= 0x20 else "?" for ch in text)


def render(report: Report, fmt: str) -> str:
    if fmt == "json":
        return render_json(report)
    if fmt == "junit":
        return render_junit(report)
    return render_text(report)
