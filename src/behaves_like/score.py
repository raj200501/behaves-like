"""Scoring: class-weighted agreement, raw case agreement, intervals and grader strength.

The headline score is the share of reference behavior classes on which the candidate agrees
with the reference on every input of the class.  A class counts once however many inputs
landed in it, so the score does not move when the generator emits many near-duplicate
inputs; raw case agreement, reported next to it, does.

Intervals are percentile bootstrap intervals.  The statistic is a proportion of n units
(classes, or cases), and the bootstrap distribution of such a proportion is exactly
Binomial(n, p)/n, so the percentiles are computed in closed form instead of by simulation:
the result is what an infinite number of resamples would give, and it is deterministic.
A bootstrap interval collapses to a point when every unit agrees (or none does); for that
case ``zero_failure_bound`` gives the exact one-sided 95 % upper bound on the disagreement
rate that is still compatible with seeing no disagreement in n units.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Proportion:
    agree: int
    total: int
    low: float
    high: float

    @property
    def value(self) -> float:
        return self.agree / self.total if self.total else 1.0

    @property
    def width(self) -> float:
        return self.high - self.low

    def to_json(self) -> dict[str, Any]:
        if not self.total:  # nothing was scored: there is no proportion to report
            return {"agree": 0, "total": 0, "score": None, "low": None, "high": None}
        return {
            "agree": self.agree,
            "total": self.total,
            "score": round(self.value, 6),
            "low": round(self.low, 6),
            "high": round(self.high, 6),
        }


def bootstrap_interval(agree: int, total: int, confidence: float = 0.95) -> tuple[float, float]:
    """Exact percentile bootstrap interval for a proportion ``agree / total``."""
    if total <= 0:
        return (1.0, 1.0)
    p = agree / total
    if agree in (0, total):
        return (p, p)
    alpha = (1.0 - confidence) / 2.0
    log_p, log_q = math.log(p), math.log(1.0 - p)
    cumulative = 0.0
    low: int | None = None
    high = total
    for k in range(total + 1):
        log_pmf = (
            math.lgamma(total + 1)
            - math.lgamma(k + 1)
            - math.lgamma(total - k + 1)
            + k * log_p
            + (total - k) * log_q
        )
        cumulative += math.exp(log_pmf)
        if low is None and cumulative >= alpha:
            low = k
        if cumulative >= 1.0 - alpha:
            high = k
            break
    return ((low or 0) / total, high / total)


def proportion(agree: int, total: int, confidence: float = 0.95) -> Proportion:
    low, high = bootstrap_interval(agree, total, confidence)
    return Proportion(agree, total, low, high)


def zero_failure_bound(total: int, confidence: float = 0.95) -> float:
    """Largest disagreement rate still compatible with zero disagreements in ``total`` units."""
    if total <= 0:
        return 1.0
    return float(1.0 - (1.0 - confidence) ** (1.0 / total))


@dataclass(frozen=True)
class ClassTally:
    class_id: str
    cases: int
    agree: int

    @property
    def agrees(self) -> bool:
        return self.agree == self.cases


@dataclass(frozen=True)
class Score:
    classes: Proportion  # share of behavior classes with full agreement (headline)
    cases: Proportion  # share of inputs with agreement
    tallies: tuple[ClassTally, ...]
    confidence: float = 0.95

    @property
    def perfect(self) -> bool:
        return self.classes.agree == self.classes.total

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "confidence": self.confidence,
            "classes": self.classes.to_json(),
            "cases": self.cases.to_json(),
        }
        if self.perfect and self.classes.total:
            out["zero_failure_bound"] = {
                "classes": round(zero_failure_bound(self.classes.total, self.confidence), 6),
                "cases": round(zero_failure_bound(self.cases.total, self.confidence), 6),
            }
        return out


def score_outcomes(outcomes: Iterable[tuple[str, bool]], confidence: float = 0.95) -> Score:
    """Score a candidate from ``(class id, agrees)`` pairs, one per scored input."""
    per_class: dict[str, list[int]] = {}
    for class_id, agrees in outcomes:
        tally = per_class.setdefault(class_id, [0, 0])
        tally[0] += 1
        tally[1] += 1 if agrees else 0
    tallies = tuple(ClassTally(cid, n, ok) for cid, (n, ok) in sorted(per_class.items()))
    class_agree = sum(1 for t in tallies if t.agrees)
    case_total = sum(t.cases for t in tallies)
    case_agree = sum(t.agree for t in tallies)
    return Score(
        classes=proportion(class_agree, len(tallies), confidence),
        cases=proportion(case_agree, case_total, confidence),
        tallies=tallies,
        confidence=confidence,
    )


def saturation(class_ids: Sequence[str], window: int = 100) -> list[int]:
    """New behavior classes found in each consecutive window of inputs (last may be partial)."""
    seen: set[str] = set()
    curve: list[int] = []
    for start in range(0, len(class_ids), window):
        fresh = 0
        for class_id in class_ids[start : start + window]:
            if class_id not in seen:
                seen.add(class_id)
                fresh += 1
        curve.append(fresh)
    return curve
