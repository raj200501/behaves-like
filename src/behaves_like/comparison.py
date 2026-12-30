"""Structural comparison of two observations after masking.

The result is either ``None`` (the candidate agrees) or a :class:`Divergence` made of typed
differences.  The joined difference kinds form the divergence *signature*, which is what
minimization preserves and what findings are grouped by.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from behaves_like.masking import Mask, masked_streams
from behaves_like.model import Observation, bytes_of, show

STDERR_MODES = ("exact", "presence", "ignore")


@dataclass(frozen=True)
class Difference:
    aspect: str  # "status" | "stdout" | "stderr" | "files"
    kind: str  # class of the difference; part of the signature
    detail: str  # explanation for people

    def to_json(self) -> dict[str, Any]:
        return {"aspect": self.aspect, "kind": self.kind, "detail": self.detail}


@dataclass(frozen=True)
class Divergence:
    differences: tuple[Difference, ...]

    @property
    def signature(self) -> str:
        return ";".join(sorted({f"{d.aspect}:{d.kind}" for d in self.differences}))

    def to_json(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "differences": [d.to_json() for d in self.differences],
        }

    def describe(self) -> str:
        return "\n".join(f"{d.aspect} [{d.kind}] {d.detail}" for d in self.differences)


def classify_text(expected: str, actual: str) -> str:
    """Name the way two unequal texts differ (most specific description first)."""
    if not actual:
        return "missing"
    if not expected:
        return "unexpected"
    if expected.rstrip("\n") == actual.rstrip("\n"):
        return "final-newline"
    want, got = expected.split("\n"), actual.split("\n")
    if sorted(want) == sorted(got):
        return "line-order"
    if [" ".join(line.split()) for line in want] == [" ".join(line.split()) for line in got]:
        return "whitespace"
    if expected.lower() == actual.lower():
        return "case"
    if len(want) != len(got):
        return "line-count"
    return "content"


def _first_difference(expected: str, actual: str) -> str:
    want, got = expected.split("\n"), actual.split("\n")
    for index in range(max(len(want), len(got))):
        a = want[index] if index < len(want) else None
        b = got[index] if index < len(got) else None
        if a != b:
            left = "<end of output>" if a is None else '"' + show(bytes_of(a), 160) + '"'
            right = "<end of output>" if b is None else '"' + show(bytes_of(b), 160) + '"'
            return f"line {index + 1}: expected {left}, got {right}"
    return "outputs differ"


def _text_difference(aspect: str, expected: str, actual: str, prefix: str = "") -> Difference:
    kind = classify_text(expected, actual)
    if kind == "final-newline":
        detail = (
            f"expected {len(expected) - len(expected.rstrip(chr(10)))} trailing newline(s), "
            f"got {len(actual) - len(actual.rstrip(chr(10)))}"
        )
    elif kind == "line-count":
        n_want = len(expected.split("\n")) - expected.endswith("\n")
        n_got = len(actual.split("\n")) - actual.endswith("\n")
        detail = f"expected {n_want} lines, got {n_got}; " + _first_difference(expected, actual)
    else:
        detail = _first_difference(expected, actual)
    return Difference(aspect, prefix + kind, detail)


def compare_observations(
    reference: Observation,
    candidate: Observation,
    masks: Sequence[Mask] = (),
    *,
    stderr: str = "exact",
    masking: bool = True,
) -> Divergence | None:
    """Compare a candidate observation against the reference one.

    ``masks`` are applied to both sides (``masking=False`` compares raw output and is only
    meant for measuring what masking buys).  ``stderr`` selects how stderr is compared:
    ``exact`` text, ``presence`` (empty or not) or ``ignore``.
    """
    if stderr not in STDERR_MODES:
        raise ValueError(f"stderr mode must be one of {STDERR_MODES}")
    found: list[Difference] = []
    if reference.status != candidate.status:
        found.append(
            Difference(
                "status",
                f"{reference.status}->{candidate.status}",
                f"expected {reference.status}, got {candidate.status}",
            )
        )
    want = masked_streams(reference, masks, masking)
    got = masked_streams(candidate, masks, masking)
    if want["stdout"] != got["stdout"]:
        found.append(_text_difference("stdout", want["stdout"], got["stdout"]))
    if stderr == "exact" and want["stderr"] != got["stderr"]:
        found.append(_text_difference("stderr", want["stderr"], got["stderr"]))
    elif stderr == "presence" and bool(want["stderr"].strip()) != bool(got["stderr"].strip()):
        kind = "missing" if want["stderr"].strip() else "unexpected"
        found.append(Difference("stderr", kind, _first_difference(want["stderr"], got["stderr"])))
    ref_files = {change.path: change for change in reference.files}
    cand_files = {change.path: change for change in candidate.files}
    for path in sorted(set(ref_files) | set(cand_files)):
        a, b = ref_files.get(path), cand_files.get(path)
        if b is None and a is not None:
            found.append(
                Difference("files", f"not-{a.change}", f"{path}: expected to be {a.change}")
            )
        elif a is None and b is not None:
            found.append(Difference("files", f"unexpectedly-{b.change}", f"{path}: was {b.change}"))
        elif a is not None and b is not None:
            if a.change != b.change:
                detail = f"{path}: expected {a.change}, got {b.change}"
                found.append(Difference("files", "change", detail))
            elif a.state is not None and b.state is not None:
                if a.state.kind != b.state.kind:
                    detail = f"{path}: expected a {a.state.kind}, got a {b.state.kind}"
                    found.append(Difference("files", "type", detail))
                    continue
                if a.state.mode != b.state.mode:
                    detail = f"{path}: expected mode {a.state.mode:04o}, got {b.state.mode:04o}"
                    found.append(Difference("files", "mode", detail))
                stream = "file:" + path
                if want.get(stream, "") != got.get(stream, ""):
                    diff = _text_difference("files", want.get(stream, ""), got.get(stream, ""))
                    detail = f"{path}: {diff.detail}"
                    found.append(Difference("files", "content-" + diff.kind, detail))
    return Divergence(tuple(found)) if found else None
