"""Nondeterminism masks learned from measurements.

The reference is run more than once on the same input in differently named scratch
directories.  Wherever the replicate outputs differ, the differing tokens are classified
(timestamp, path, address-like token, number) and the line they sit on becomes a *line
template*: the unchanged tokens are kept literally, the varying ones become typed holes.
A template is applied to both sides before comparison and only blanks a line that matches
it completely, so a mask never hides more than the measured variation plus a value of the
same type in the same context.  A hole is also no wider than the measured values justify:
a timestamp hole keeps their layout (separators and digit groups), a number hole accepts
only integers when every measured value was one, and an address hole requires the ``0x``
prefix when every measured value had it.  Replicates whose lines are equal as a multiset
but differ in order yield an ``unordered`` mask for that stream.  Variation that fits none
of these is reported as unexplained and the input is treated as flaky; it is never masked.

Runs can agree by chance, and an output of two lines in varying order does so half the
time.  ``runs_for_line_order`` says how many runs of an input make such agreement unlikely;
exploration and grading use it to decide how often to run an input again once line order
has been seen to vary elsewhere or a candidate differs in line order alone.

A template that contains a literal word is shared by the inputs of its behavior class.  In
a shared template a typed value that did *not* vary (the ``3`` in ``sorted 3 lines in
<number> ms``) matches any value of its type but is left in place and compared exactly, so
the template also covers an input with another count whose two timings happened to be
equal.  A template without a literal word applies to its own input and line only.

The one substitution not learned from replicate differences is the scratch path itself: the
tool chose that path, so its literal occurrences are replaced by ``<SCRATCH>``.
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from behaves_like.model import Observation, text_of
from behaves_like.runner import SCRATCH_TOKEN

_TS = (
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?"
    r"|(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r" [ \d]\d \d{2}:\d{2}:\d{2} \d{4}"
)
_PATH = r"(?:/[\w.+@~-]+){2,}/?"
_ADDR = r"0[xX][0-9a-fA-F]+|\b(?=[0-9a-f]*[a-f])(?=[a-f]*[0-9])[0-9a-f]{8,}\b"
_NUM = r"(?:(?<![\w.])-)?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
_LEX = re.compile(
    f"(?P<timestamp>{_TS})|(?P<path>{_PATH})|(?P<address>{_ADDR})|(?P<number>{_NUM})"
    r"|(?P<word>\w+)|(?P<space>[ \t]+)|(?P<other>.)",
    re.DOTALL,
)
_HOLES = {
    "timestamp": _TS,
    "path": r"\S+",
    "address": r"0[xX][0-9a-fA-F]+|[0-9a-fA-F]+",
    "number": r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?",
}
_TYPED = {"timestamp": _TS, "path": _PATH, "address": _ADDR, "number": _NUM}
VALUE_KINDS = ("timestamp", "path", "address", "number")
_CLOCK_HINT = re.compile(f"{_TS}|\\b1\\d{{9}}(?:\\d{{3}})?\\b")
MASK_KINDS = ("timestamp", "path", "address", "number", "unordered")
CHANCE = 0.01  # accepted probability that an output in varying line order agrees every time


@dataclass(frozen=True)
class Mask:
    """One learned mask, with the evidence it was learned from."""

    kind: str  # one of MASK_KINDS, or several hole kinds joined by "+"
    stream: str  # "stdout" | "stderr" | "file:<path>"
    pattern: str = ""  # regex a whole line must match; named groups are the masked spans
    shape: str = ""  # the template as shown to people, holes written as <kind>
    line: int | None = None  # set when the template has no literal context: this line only
    evidence: tuple[str, ...] = ()  # sample values that were seen to differ

    @property
    def shared(self) -> bool:
        """Whether the mask applies to every input of the behavior class or only to its own."""
        return self.line is None

    def describe(self) -> str:
        where = f"{self.stream}" + (f" line {self.line + 1}" if self.line is not None else "")
        if self.kind == "unordered":
            return f"unordered lines in {where}: line order differed between reference runs"
        if not self.pattern:
            return f"path in {where}: scratch directory path replaced by {SCRATCH_TOKEN}"
        seen = ", ".join(repr(e) for e in self.evidence)
        return f"{self.kind} in {where}: {self.shape!r} (differing values seen: {seen})"

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind, "stream": self.stream}
        if self.pattern:
            out["pattern"] = self.pattern
            out["shape"] = self.shape
        if self.line is not None:
            out["line"] = self.line
        if self.evidence:
            out["evidence"] = list(self.evidence)
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Mask:
        line = data.get("line")
        return cls(
            kind=str(data["kind"]),
            stream=str(data["stream"]),
            pattern=str(data.get("pattern", "")),
            shape=str(data.get("shape", "")),
            line=int(line) if line is not None else None,
            evidence=tuple(str(e) for e in data.get("evidence", [])),
        )


def tokens(text: str) -> list[tuple[str, str]]:
    """``text`` split into (kind, token) pairs: a kind of VALUE_KINDS, word, space or other."""
    return [(match.lastgroup or "other", match.group()) for match in _LEX.finditer(text)]


def _blanked(text: str) -> list[str]:
    """The lines of ``text`` in sorted order, every typed value replaced by its kind."""
    return sorted(
        "".join(f"<{kind}>" if kind in VALUE_KINDS else token for kind, token in tokens(line))
        for line in text.split("\n")
    )


def runs_for_line_order(distinct: int) -> int:
    """Runs after which agreement of an output with ``distinct`` different lines is not chance.

    If the lines came out in a uniformly random order, all of that many runs would agree with
    probability at most CHANCE: 8 runs for two lines, 4 for three, 3 for four, 2 from five on.
    """
    if distinct < 2:
        return 1
    orders = math.factorial(min(distinct, 12))
    return 1 + math.ceil(math.log(1 / CHANCE) / math.log(orders))


def reordered_lines(expected: Observation, actual: Observation) -> int | None:
    """The smallest number of different lines in a stream that the two observations have in
    different orders, or None when no stream differs in line order alone."""
    one, other = streams_of(expected), streams_of(actual)
    fewest: int | None = None
    for name in one.keys() & other.keys():
        rows, others = one[name].split("\n"), other[name].split("\n")
        if rows != others and sorted(rows) == sorted(others):
            distinct = len({row for row in rows if row})
            fewest = distinct if fewest is None else min(fewest, distinct)
    return fewest


def only_values_differ(expected: Observation, actual: Observation) -> bool:
    """Whether two observations are equal up to typed values and line order.

    That is the only kind of difference a learned mask can remove, so a divergence for which
    this is false is real whatever further reference runs would show.
    """
    if expected.status != actual.status:
        return False
    one, other = streams_of(expected), streams_of(actual)
    if one.keys() != other.keys():
        return False
    return all(
        one[name].count("\n") == other[name].count("\n")
        and _blanked(one[name]) == _blanked(other[name])
        for name in one
    )


def streams_of(obs: Observation, canonical: bool = True) -> dict[str, str]:
    """The text streams of an observation: stdout, stderr and one per file with content.

    With ``canonical`` the run's own scratch path is replaced by ``<SCRATCH>``.
    """
    streams = {"stdout": text_of(obs.stdout), "stderr": text_of(obs.stderr)}
    for change in obs.files:
        if change.state is not None and change.state.kind in ("file", "symlink"):
            streams["file:" + change.path] = text_of(change.state.content)
    if canonical and obs.root and obs.root != SCRATCH_TOKEN:
        streams = {name: text.replace(obs.root, SCRATCH_TOKEN) for name, text in streams.items()}
    return streams


def scratch_path_masks(obs: Observation) -> list[Mask]:
    """Record, for the mask report, each stream in which the scratch path occurred."""
    if not obs.root:
        return []
    raw = streams_of(obs, canonical=False)
    return [
        Mask("path", name, evidence=(obs.root,))
        for name, text in raw.items()
        if obs.root in text or SCRATCH_TOKEN in text
    ]


def clock_sensitive(obs: Observation) -> bool:
    """Whether any output contains a token that looks like a date, time or epoch value."""
    return any(_CLOCK_HINT.search(text) for text in streams_of(obs).values())


_LAYOUT = re.compile(r"(?P<digits>\d+)|(?P<letters>[A-Za-z]+)|(?P<other>.)", re.DOTALL)


def _layout(text: str) -> str:
    """Pattern for timestamps laid out like ``text``: the same separators and digit groups of
    the same width (a single digit may become two); names may change."""
    parts = []
    for match in _LAYOUT.finditer(text):
        if match.lastgroup == "digits":
            width = len(match.group())
            parts.append(r"\d{1,2}" if width == 1 else rf"\d{{{width}}}")
        elif match.lastgroup == "letters":
            parts.append("[A-Za-z]+")
        else:
            parts.append(re.escape(match.group()))
    return "".join(parts)


def _hole(kind: str, texts: Sequence[str]) -> str:
    """Pattern for a varying token: what its kind allows, narrowed to the form that all the
    measured values share (a timestamp layout, a plain integer, a 0x prefix)."""
    if kind == "timestamp":
        layouts = {_layout(text) for text in texts}
        if len(layouts) == 1:
            return layouts.pop()
    elif kind == "number" and all(re.fullmatch(r"-?\d+", text) for text in texts):
        return r"-?\d+"
    elif kind == "address" and all(text[:2] in ("0x", "0X") for text in texts):
        return r"0[xX][0-9a-fA-F]+"
    return _HOLES[kind]


def _template(stream: str, index: int, variants: Sequence[str]) -> Mask | None:
    """Line template explaining why ``variants`` (the same line in each replicate) differ."""
    lexed = [list(_LEX.finditer(v)) for v in variants]
    if len({len(tokens) for tokens in lexed}) != 1:
        return None
    exact: list[str] = []  # pattern and shape with unvarying typed values kept literally
    exact_shape: list[str] = []
    general: list[str] = []  # the same with unvarying typed values matching any such value
    general_shape: list[str] = []
    kinds: list[str] = []
    evidence: list[str] = []
    context = False
    for position in range(len(lexed[0])):
        tokens = [row[position] for row in lexed]
        texts = sorted({t.group() for t in tokens})
        types = {str(t.lastgroup) for t in tokens}
        if len(texts) == 1:
            kind = str(tokens[0].lastgroup)
            context = context or kind == "word"
            exact.append(re.escape(texts[0]))
            exact_shape.append(texts[0])
            general.append(f"(?:{_TYPED[kind]})" if kind in _TYPED else exact[-1])
            general_shape.append(f"{{{kind}}}" if kind in _TYPED else texts[0])
            continue
        if types == {"space"}:
            hole, shown = r"[ \t]+", " "
        else:
            if len(types) == 1 and next(iter(types)) in _HOLES:
                kind = next(iter(types))
            elif types <= {"address", "number"}:
                kind = "address"
            else:
                return None
            hole, shown = f"(?P<{kind}_{len(kinds)}>{_hole(kind, texts)})", f"<{kind}>"
            kinds.append(kind)
            evidence.extend(texts[:2])
        for parts, shape in ((exact, exact_shape), (general, general_shape)):
            parts.append(hole)
            shape.append(shown)
    if not kinds:
        return None
    return Mask(
        kind="+".join(sorted(set(kinds))),
        stream=stream,
        pattern="".join(general if context else exact),
        shape="".join(general_shape if context else exact_shape),
        line=None if context else index,
        evidence=tuple(evidence[:4]),
    )


def learn_masks(replicates: Sequence[Observation]) -> tuple[list[Mask], list[str]]:
    """Learn masks from replicate runs of one input.

    Returns the masks and a list of unexplained differences (empty when every difference
    between the replicates is covered by a typed mask).
    """
    masks: list[Mask] = []
    unexplained: list[str] = []
    if len({obs.status for obs in replicates}) > 1:
        statuses = ", ".join(sorted({obs.status for obs in replicates}))
        unexplained.append(f"exit status varies between runs ({statuses})")
    all_streams = [streams_of(obs) for obs in replicates]
    names = sorted({name for streams in all_streams for name in streams})
    for name in names:
        if any(name not in streams for streams in all_streams):
            unexplained.append(f"{name}: present in some runs only")
            continue
        texts = [streams[name] for streams in all_streams]
        if len(set(texts)) == 1:
            continue
        rows = [text.split("\n") for text in texts]
        learned: list[Mask] | None = None
        if len({len(row) for row in rows}) == 1:
            learned = []
            for index in range(len(rows[0])):
                variants = [row[index] for row in rows]
                if len(set(variants)) == 1:
                    continue
                template = _template(name, index, variants)
                if template is None:
                    learned = None
                    break
                if template not in learned:
                    learned.append(template)
        if learned is not None:
            masks.extend(learned)
        elif len({tuple(sorted(row)) for row in rows}) == 1:
            other = next(row for row in rows if row != rows[0])
            sample = next(a for a, b in zip(rows[0], other, strict=True) if a != b)
            masks.append(Mask("unordered", name, evidence=(sample,)))
        else:
            unexplained.append(f"{name}: runs differ in a way no typed mask explains")
    return masks, unexplained


@functools.lru_cache(maxsize=4096)
def _compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.DOTALL)


def _blank(line: str, match: re.Match[str]) -> str:
    pieces: list[str] = []
    cursor = 0
    spans = sorted((match.span(name), name) for name in match.groupdict())
    for (start, end), name in spans:
        pieces.append(line[cursor:start])
        pieces.append(f"<{name.rsplit('_', 1)[0]}>")
        cursor = end
    pieces.append(line[cursor:])
    return "".join(pieces)


def matches_template(line: str, mask: Mask) -> bool:
    """Whether ``line`` has the form of the line template ``mask`` (false for other masks)."""
    return bool(mask.pattern) and _compiled(mask.pattern).fullmatch(line) is not None


def apply_masks(text: str, stream: str, masks: Sequence[Mask]) -> str:
    """Canonical form of one stream under the given masks."""
    relevant = [m for m in masks if m.stream == stream and (m.pattern or m.kind == "unordered")]
    if not relevant:
        return text
    lines = text.split("\n")
    templates = [(m, _compiled(m.pattern)) for m in relevant if m.pattern]
    if templates:
        for index, line in enumerate(lines):
            for mask, regex in templates:
                if mask.line is not None and mask.line != index:
                    continue
                match = regex.fullmatch(line)
                if match is not None:
                    lines[index] = _blank(line, match)
                    break
    if any(m.kind == "unordered" for m in relevant):
        if lines and lines[-1] == "":
            lines = [*sorted(lines[:-1]), ""]
        else:
            lines.sort()
    return "\n".join(lines)


def masked_streams(obs: Observation, masks: Sequence[Mask], masking: bool = True) -> dict[str, str]:
    """All streams of ``obs`` in canonical form (raw text when ``masking`` is off)."""
    if not masking:
        return streams_of(obs, canonical=False)
    return {name: apply_masks(text, name, masks) for name, text in streams_of(obs).items()}
