# Contributing

## Setup

```bash
python -m venv .venv && . .venv/bin/activate
python -m pip install -e ".[dev]"
```

## Checks

Every change must pass the same commands CI runs:

```bash
ruff check .
ruff format --check .
mypy --strict src
pytest
behaves-like bench --smoke --out bench-smoke
```

The property tests run the same examples on every machine. To try them on new examples,
run them under the randomized profile, which prints the seed it used; the same seed
repeats the run:

```bash
pytest -m hypothesis --hypothesis-profile=randomized
pytest -m hypothesis --hypothesis-profile=randomized --hypothesis-seed=12345
```

CI runs this as a job of its own, so a property that fails on new examples shows up there
with its seed and not as a failure of the deterministic test jobs.

## Ground rules

- Runtime code uses the Python standard library only. Development tools go under the
  `dev` extra.
- The tool only ever runs commands and reads what they print and write. It does not look
  inside programs.
- Anything random takes a `random.Random` argument. The same seed and budget must give the
  same suite; `tests/test_exploration.py` checks this.
- A number in the README must be produced by a command in the repository. If you change
  generation, masking, comparison, minimization or scoring, re-run
  `behaves-like bench --budget 400 --runs 3` and update `bench/results/` and the README
  tables together. `tests/test_readme.py` fails when the quickstart output or the tables in
  the README differ from what the commands print and from the committed results.
- A test must not be decided by the wall clock, by run-to-run variation of a program or
  by chance. Make it deterministic, or bound its failure probability below one in a
  million and write the arithmetic next to it.
- Record design decisions and their trade-offs in `docs/DESIGN.md`.

## Adding a fixture program

Create `bench/programs/<name>/` with `reference.py`, `variants/`, `equivalents/`,
`spec.toml`, `seeds/` and `manifest.json` (see an existing fixture). Each variant carries
exactly one planted divergence and a witness input; each equivalent must be observably
identical to the reference on every input. `tests/test_fixtures.py` checks the witnesses
and runs the equivalents against the seeds and witnesses.

## Before a release

From a fresh clone, in a clean virtual environment:

1. `python3 -m pip install -e .`, then the three quickstart commands of the README exactly
   as written. Their output must be what the README shows, with exit status 0, 1 and 0.
2. `python3 -m pip install -e ".[dev]"`, then the checks above, on every supported Python
   version that is at hand.
3. `sh examples/demo.sh` must end with exit status 0 in under a minute.
4. No temporary or debug files are tracked, no markers of unfinished work are left in the
   code, and `git status` is clean after all of the above has run.
