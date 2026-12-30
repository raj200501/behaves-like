"""The benchmark fixture programs do what their manifests claim."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from behaves_like import api
from behaves_like.comparison import compare_observations
from behaves_like.discover import load_seeds, load_spec
from behaves_like.model import Case, RunConfig
from behaves_like.runner import run_case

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


def run_dependent_only(case: Case, signature: str, declared: dict[str, str]) -> bool:
    """Whether a difference is confined to output that the manifest declares run-dependent.

    A value such as a duration can come out equal in every reference run of a short test;
    then no mask is learned for it, and an equivalent implementation whose value differs
    is reported.  That is the tool working as designed (nothing is masked without
    evidence), not a defect of the fixture, so this check of the fixtures leaves it out.
    """
    streams = {
        stream
        for flag, stream in declared.items()
        if any(arg == flag or arg.startswith(flag + "=") for arg in case.args)
    }
    return bool(streams) and all(part.split(":")[0] in streams for part in signature.split(";"))


def test_there_are_fixture_programs() -> None:
    assert len(MANIFESTS) >= 8
    assert all(load(path)["name"] == path.parent.name for path in MANIFESTS)
    # the benchmark summary counts variants by id across all programs
    ids = [c["id"] for path in MANIFESTS for c in load(path)["candidates"]]
    assert len(ids) == len(set(ids))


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
def test_witnesses_diverge_and_equivalents_agree(path: Path, tmp_path: Path) -> None:
    manifest, base = load(path), path.parent
    reference = command(base, manifest["reference"])
    divergent = [c for c in manifest["candidates"] if c["truth"] == "divergent"]
    equivalent = [c for c in manifest["candidates"] if c["truth"] == "equivalent"]
    inputs = [Case.from_json(c["witness"]) for c in divergent]
    inputs += [Case(args=("--help",)), *load_seeds(base / manifest["seeds"])]
    inputs += list(load_spec(base / manifest["spec"]).seeds)
    for number, case in enumerate(inputs):
        (tmp_path / f"{number:03d}.case.json").write_text(json.dumps(case.to_json()))
    suite = api.explore(reference, seeds=tmp_path, only_seeds=True, use_help=False, run=RUN)
    flaky = [(c.case.describe(), c.flaky) for c in suite.cases if c.flaky]
    assert not flaky, f"the reference is flaky: {flaky}"
    stored = {c.case.key(): c for c in suite.cases}
    for candidate in divergent:
        entry = stored[Case.from_json(candidate["witness"]).key()]
        actual = run_case(command(base, candidate["path"]), entry.case, RUN)
        found = compare_observations(entry.expected, actual, suite.masks_for(entry))
        assert found is not None, f"{candidate['id']}: the witness does not show a divergence"
    declared = {e["feature"].split()[0]: e["stream"] for e in manifest["nondeterminism"]}
    for candidate in equivalent:
        report = api.grade(
            suite, command(base, candidate["path"]), reference=reference, minimize=False
        )
        problems = [
            f"{f.case.describe()}: {f.divergence.describe()}"
            for f in report.findings
            if not run_dependent_only(f.case, f.signature, declared)
        ]
        assert not problems, f"{candidate['id']} diverges: {problems}"


def test_an_example_in_the_spec_reaches_a_combination_that_generation_missed(
    tmp_path: Path,
) -> None:
    """The remedy the README names for the planted divergences that no benchmark run found."""
    base = PROGRAMS / "tmpl"
    manifest = load(base / "manifest.json")
    variant = next(c for c in manifest["candidates"] if c["id"] == "v3-first-define-wins")
    reference, candidate = command(base, manifest["reference"]), command(base, variant["path"])

    def grade(spec: Path) -> api.Report:
        return api.compare(
            reference, candidate, spec=spec, only_seeds=True, use_help=False, run=RUN
        )

    # The listing example prints names in an order that varies from run to run; whether
    # two runs show that is chance, so this test leaves the example out.
    text = (base / manifest["spec"]).read_text()
    listing = text[text.index('[[example]]\nargs = ["--list-vars"]') :]
    assert listing.count("[[example]]") == 1
    plain = tmp_path / "plain.toml"
    plain.write_text(text.replace(listing, ""))
    assert grade(plain).agrees  # no example defines a name twice
    spec = tmp_path / "spec.toml"
    example = (
        '[[example]]\nargs = ["-D", "name=Ann", "-D", "name=Bob"]\nstdin = "Dear {{name}},\\n"\n'
    )
    spec.write_text(plain.read_text() + "\n" + example)
    report = grade(spec)
    assert not report.agrees and len(report.findings) == 1
    finding = report.findings[0]
    assert finding.signature == "stdout:content" and finding.one_minimal
    assert finding.case.args.count("-D") == 2  # both definitions are needed


def test_a_run_dependent_difference_is_only_excused_where_the_manifest_declares_it() -> None:
    declared = {"--stats": "stderr"}
    stats = Case(args=("-u", "--stats"), stdin=b"a\na\n")
    assert run_dependent_only(stats, "stderr:content", declared)
    assert not run_dependent_only(stats, "stderr:content;stdout:content", declared)
    assert not run_dependent_only(stats, "status:exit:0->exit:1", declared)
    assert not run_dependent_only(Case(args=("-u",)), "stderr:content", declared)
    assert not run_dependent_only(stats, "stderr:content", {})
