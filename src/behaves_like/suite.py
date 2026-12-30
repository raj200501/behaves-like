"""Suites: saved test inputs with the reference's observed behavior, and replaying them.

A suite is everything needed to grade a candidate without the reference and without the
generator: the inputs, the reference observation for each, the behavior class of each input
and the masks learned for each class.  Suites are plain JSON (see docs/SCHEMA.md) and contain
no timestamps or machine-specific paths, so the same seed and budget produce the same file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from behaves_like.comparison import Divergence, compare_observations
from behaves_like.masking import Mask
from behaves_like.model import Case, Observation, RunConfig
from behaves_like.runner import resolve_command, run_case

SUITE_SCHEMA = "behaves-like/suite/1"


@dataclass
class SuiteCase:
    id: str
    case: Case
    expected: Observation  # reference observation, scratch path canonicalized
    class_id: str
    origin: str = "seed"  # "seed" | "generated" | "mutated" | "minimized"
    masks: tuple[Mask, ...] = ()  # masks measured on this input that only apply to it
    flaky: tuple[str, ...] = ()  # unexplained reference variation; such cases are not scored

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "class": self.class_id,
            "origin": self.origin,
            "input": self.case.to_json(),
            "expected": self.expected.to_json(),
        }
        if self.masks:
            out["masks"] = [m.to_json() for m in self.masks]
        if self.flaky:
            out["flaky"] = list(self.flaky)
        return out

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SuiteCase:
        return cls(
            id=str(data["id"]),
            case=Case.from_json(data["input"]),
            expected=Observation.from_json(data["expected"]),
            class_id=str(data["class"]),
            origin=str(data.get("origin", "seed")),
            masks=tuple(Mask.from_json(m) for m in data.get("masks", [])),
            flaky=tuple(str(x) for x in data.get("flaky", [])),
        )


@dataclass
class BehaviorClass:
    id: str
    fingerprint: str
    masks: list[Mask] = field(default_factory=list)  # masks shared by every input of the class

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "fingerprint": self.fingerprint,
            "masks": [m.to_json() for m in self.masks],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> BehaviorClass:
        return cls(
            id=str(data["id"]),
            fingerprint=str(data["fingerprint"]),
            masks=[Mask.from_json(m) for m in data.get("masks", [])],
        )


@dataclass
class Suite:
    reference: str
    cases: list[SuiteCase] = field(default_factory=list)
    classes: list[BehaviorClass] = field(default_factory=list)  # in order of discovery
    config: dict[str, Any] = field(default_factory=dict)  # seed, budget, strategy, run limits
    grammar: dict[str, Any] = field(default_factory=dict)  # what interface discovery found
    notes: list[str] = field(default_factory=list)
    reference_runs: int = 0

    def class_by_id(self, class_id: str) -> BehaviorClass:
        for cls in self.classes:
            if cls.id == class_id:
                return cls
        raise KeyError(class_id)

    def masks_for(self, case: SuiteCase) -> list[Mask]:
        """Masks in force for one input: those of its class plus its own."""
        return [*self.class_by_id(case.class_id).masks, *case.masks]

    def all_masks(self) -> list[tuple[str, Mask]]:
        """Every mask with the class or case it belongs to, for review."""
        out = [(cls.id, mask) for cls in self.classes for mask in cls.masks]
        out += [(case.id, mask) for case in self.cases for mask in case.masks]
        return out

    def run_config(self) -> RunConfig:
        return RunConfig.from_json(self.config.get("run", {}))

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": SUITE_SCHEMA,
            "reference": self.reference,
            "config": self.config,
            "grammar": self.grammar,
            "notes": self.notes,
            "reference_runs": self.reference_runs,
            "classes": [c.to_json() for c in self.classes],
            "cases": [c.to_json() for c in self.cases],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Suite:
        if data.get("schema") != SUITE_SCHEMA:
            raise ValueError(f"not a behaves-like suite (schema {data.get('schema')!r})")
        for key in ("cases", "classes"):
            items = data.get(key, [])
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise ValueError(f"malformed suite: {key!r} must be a list of objects")
        try:
            suite = cls(
                reference=str(data.get("reference", "")),
                cases=[SuiteCase.from_json(c) for c in data.get("cases", [])],
                classes=[BehaviorClass.from_json(c) for c in data.get("classes", [])],
                config=dict(data.get("config", {})),
                grammar=dict(data.get("grammar", {})),
                notes=[str(n) for n in data.get("notes", [])],
                reference_runs=int(data.get("reference_runs", 0)),
            )
            # What grading reads later must be usable now: the stored limits and
            # environment, the wait between clock-sensitive runs, every mask pattern.
            suite.run_config()
            float(suite.config.get("clock_wait", 0.0))
            for _, mask in suite.all_masks():
                re.compile(mask.pattern)
        except KeyError as exc:
            raise ValueError(f"malformed suite: missing key {exc}") from exc
        except (TypeError, AttributeError, ValueError, re.error) as exc:
            raise ValueError(f"malformed suite: {exc}") from exc
        defined = {behavior.id for behavior in suite.classes}
        for case in suite.cases:
            if case.class_id not in defined:
                raise ValueError(
                    f"malformed suite: input {case.id} belongs to class {case.class_id}, "
                    "which the suite does not define"
                )
        return suite

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_json(), indent=1, sort_keys=True) + "\n")

    @classmethod
    def load(cls, path: Path) -> Suite:
        try:
            data = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}: not valid JSON ({exc})") from exc
        if not isinstance(data, dict):
            raise ValueError(f"{path}: not a behaves-like suite")
        try:
            return cls.from_json(data)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc


@dataclass(frozen=True)
class CaseResult:
    """Outcome of one input for one candidate."""

    case: SuiteCase
    actual: Observation
    divergence: Divergence | None

    @property
    def agrees(self) -> bool:
        return self.divergence is None


def run_suite(
    suite: Suite,
    candidate: str | Sequence[str],
    *,
    stderr: str = "exact",
    masking: bool = True,
    jobs: int = 1,
) -> list[CaseResult]:
    """Run ``candidate`` on every input of ``suite`` and compare with the stored behavior."""
    argv = list(resolve_command(candidate)) if isinstance(candidate, str) else list(candidate)
    config = suite.run_config()

    def one(case: SuiteCase) -> CaseResult:
        actual = run_case(argv, case.case, config, label="cand")
        masks = suite.masks_for(case) if masking else []
        divergence = compare_observations(
            case.expected, actual, masks, stderr=stderr, masking=masking
        )
        return CaseResult(case, actual, divergence)

    if jobs <= 1:
        return [one(case) for case in suite.cases]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        return list(pool.map(one, suite.cases))
