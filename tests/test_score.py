from __future__ import annotations

import random

from hypothesis import given
from hypothesis import strategies as st

from behaves_like.score import (
    bootstrap_interval,
    proportion,
    saturation,
    score_outcomes,
    zero_failure_bound,
)

OUTCOMES = st.lists(
    st.tuples(st.sampled_from(["k1", "k2", "k3", "k4", "k5"]), st.booleans()),
    min_size=1,
    max_size=40,
)


@given(OUTCOMES, st.lists(st.tuples(st.integers(0, 39), st.integers(1, 30)), max_size=6))
def test_class_score_ignores_near_duplicate_inputs(
    outcomes: list[tuple[str, bool]], copies: list[tuple[int, int]]
) -> None:
    """Emitting more inputs like existing ones moves raw agreement, never the class score."""
    padded = list(outcomes)
    for index, count in copies:
        padded += [outcomes[index % len(outcomes)]] * count
    before, after = score_outcomes(outcomes), score_outcomes(padded)
    assert after.classes == before.classes  # value and interval
    assert [t.agrees for t in after.tallies] == [t.agrees for t in before.tallies]
    assert after.cases.total == before.cases.total + sum(count for _, count in copies)


def test_duplicates_do_move_raw_case_agreement() -> None:
    outcomes = [("k1", True), ("k2", False)]
    padded = outcomes + [("k2", False)] * 98
    assert score_outcomes(outcomes).cases.value == 0.5
    assert score_outcomes(padded).cases.value == 0.01
    assert score_outcomes(outcomes).classes.value == score_outcomes(padded).classes.value == 0.5


def test_scores_and_tallies() -> None:
    result = score_outcomes([("a", True), ("a", True), ("b", True), ("b", False), ("c", True)])
    assert (result.classes.agree, result.classes.total) == (2, 3)
    assert (result.cases.agree, result.cases.total) == (4, 5)
    assert not result.perfect and "zero_failure_bound" not in result.to_json()
    perfect = score_outcomes([("a", True), ("b", True)])
    assert perfect.perfect and perfect.to_json()["zero_failure_bound"]["classes"] > 0.7


def test_exact_bootstrap_matches_simulation() -> None:
    agree, total = 37, 50
    low, high = bootstrap_interval(agree, total)
    rng = random.Random(7)
    sample = [1] * agree + [0] * (total - agree)
    means = sorted(sum(rng.choices(sample, k=total)) / total for _ in range(20000))
    assert abs(means[int(0.025 * len(means))] - low) <= 0.02
    assert abs(means[int(0.975 * len(means))] - high) <= 0.02
    assert low < agree / total < high


@given(st.integers(1, 400), st.data())
def test_interval_brackets_the_estimate(total: int, data: st.DataObject) -> None:
    agree = data.draw(st.integers(0, total))
    p = proportion(agree, total)
    assert 0.0 <= p.low <= p.value <= p.high <= 1.0
    if agree in (0, total):
        assert p.width == 0.0  # the bootstrap cannot express uncertainty at the boundary


def test_interval_narrows_with_more_units() -> None:
    widths = [proportion(n * 8 // 10, n).width for n in (10, 40, 160, 640)]
    assert widths == sorted(widths, reverse=True)


def test_zero_failure_bound() -> None:
    assert abs(zero_failure_bound(30) - 0.0950) < 1e-3  # close to the rule of three (3/30)
    assert zero_failure_bound(0) == 1.0


def test_saturation_counts_new_classes_per_window() -> None:
    ids = ["a"] * 60 + ["b"] * 40 + ["a", "c"] * 50 + ["d"]
    assert saturation(ids, 100) == [2, 1, 1]
    assert saturation([], 100) == []
