"""The benchmark fixture programs do what their manifests claim."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from behaves_like.comparison import compare_observations
from behaves_like.discover import load_seeds, load_spec
from behaves_like.exploration import measure
from behaves_like.masking import learn_masks
from behaves_like.model import Case, RunConfig
from behaves_like.runner import resolve_command, run_case

PROGRAMS = Path(__file__).resolve().parent.parent / "bench" / "programs"
MANIFESTS = sorted(PROGRAMS.glob("*/manifest.json"))
CATEGORIES = {
    *("flag-handling", "edge-case", "error-handling"),
    *("ordering", "trailing-newline", "large-input"),
}
RUN = RunConfig(timeout=20.0)


def load(path: Path) -> dict:
    return json.loads(path.read_text())


def command(base: Path, relative: str) -> str:
    return f"{sys.executable} {base / relative}"


def test_there_are_fixture_programs() -> None:
    assert len(MANIFESTS) >= 2
    assert all(load(path)["name"] == path.parent.name for path in MANIFESTS)


@pytest.mark.parametrize("path", MANIFESTS, ids=lambda p: p.parent.name)
def test_manifest_is_complete(path: Path) -> None:
    manifest, base = load(path), path.parent
    divergent = [c for c in manifest["candidates"] if c["truth"] == "divergent"]
    equivalent = [c for c in manifest["candidates"] if c["truth"] == "equivalent"]
    assert len(divergent) >= 6 and 1 <= len(equivalent) <= 2
    assert len({c["id"] for c in manifest["candidates"]}) == len(manifest["candidates"])
    assert {c["category"] for c in divergent} <= CATEGORIES
    assert {c["subtlety"] for c in divergent} == {1, 2, 3}  # graded subtlety
    assert all(c["description"] and (base / c["path"]).is_file() for c in manifest["candidates"])
    assert (base / manifest["reference"]).is_file()
    grammar = load_spec(base / manifest["spec"])
    assert grammar.flags and load_seeds(base / manifest["seeds"])
    for entry in manifest["nondeterminism"]:
        assert set(entry) == {"feature", "stream", "kind"}


@pytest.mark.parametrize("path", MANIFESTS, ids=lambda p: p.parent.name)
def test_witnesses_diverge_and_equivalents_agree(path: Path) -> None:
    manifest, base = load(path), path.parent
    reference = list(resolve_command(command(base, manifest["reference"])))
    divergent = [c for c in manifest["candidates"] if c["truth"] == "divergent"]
    equivalent = [c for c in manifest["candidates"] if c["truth"] == "equivalent"]
    inputs = [Case.from_json(c["witness"]) for c in divergent]
    inputs += [Case(args=("--help",)), *load_seeds(base / manifest["seeds"])]
    inputs += list(load_spec(base / manifest["spec"]).seeds)
    measured = []
    for case in inputs:
        replicates = measure(reference, case, RUN, clock_wait=1.1)
        masks, unexplained = learn_masks(replicates)
        assert not unexplained, f"reference is flaky on {case.describe()}: {unexplained}"
        measured.append((case, replicates[0], masks))
    for candidate, (case, expected, masks) in zip(divergent, measured, strict=False):
        actual = run_case(command(base, candidate["path"]), case, RUN)
        found = compare_observations(expected, actual, masks)
        assert found is not None, f"{candidate['id']}: the witness does not show a divergence"
    for candidate in equivalent:
        for case, expected, masks in measured:
            actual = run_case(command(base, candidate["path"]), case, RUN)
            found = compare_observations(expected, actual, masks)
            assert found is None, f"{candidate['id']} on {case.describe()}: {found.describe()}"
