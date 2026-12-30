"""Masks are learned from measured differences only, and hide nothing else."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from behaves_like.comparison import compare_observations
from behaves_like.masking import (
    apply_masks,
    clock_sensitive,
    learn_masks,
    matches_template,
    scratch_path_masks,
)
from behaves_like.model import FileChange, FileState, Observation


def obs(stdout: str = "", stderr: str = "", root: str = "/tmp/bl-a-1", **kw: object) -> Observation:
    return Observation(stdout=stdout.encode(), stderr=stderr.encode(), root=root, **kw)  # type: ignore[arg-type]


def test_identical_replicates_yield_no_masks() -> None:
    assert learn_masks([obs("a 1\nb 2\n"), obs("a 1\nb 2\n")]) == ([], [])


@given(st.text(max_size=200), st.text(max_size=50))
def test_no_evidence_no_mask_property(out: str, err: str) -> None:
    first = Observation(
        stdout=out.encode("utf-8", "surrogatepass"), stderr=err.encode("utf-8", "surrogatepass")
    )
    masks, unexplained = learn_masks([first, first, first])
    assert masks == [] and unexplained == []
    assert apply_masks(out, "stdout", masks) == out


def test_number_mask_is_a_line_template_with_literal_context() -> None:
    runs = [obs(stderr=f"sorted 5 lines in {ms} ms\n") for ms in ("0.012", "0.034", "1.250")]
    masks, unexplained = learn_masks(runs)
    assert unexplained == [] and len(masks) == 1
    mask = masks[0]
    assert (mask.kind, mask.stream, mask.shared) == ("number", "stderr", True)
    assert mask.shape == "sorted {number} lines in <number> ms"
    assert set(mask.evidence) <= {"0.012", "0.034", "1.250"}
    # a candidate with another elapsed time agrees; one that changes the fixed part does not
    assert compare_observations(runs[0], obs(stderr="sorted 5 lines in 9.999 ms\n"), masks) is None
    wrong = compare_observations(runs[0], obs(stderr="sorted 6 lines in 0.012 ms\n"), masks)
    assert wrong is not None and wrong.signature == "stderr:content"


def test_shared_template_covers_other_counts_but_never_hides_them() -> None:
    runs = [obs(stderr=f"sorted 5 lines in {ms} ms\n") for ms in ("0.012", "0.034")]
    masks, _ = learn_masks(runs)
    # another input of the class whose two timings happened to be equal: the timing is
    # masked there too, the count next to it is still compared
    seven = obs(stderr="sorted 7 lines in 0.050 ms\n")
    assert matches_template("sorted 7 lines in 0.050 ms", masks[0])
    assert not matches_template("sorted seven lines in 0.050 ms", masks[0])
    assert compare_observations(seven, obs(stderr="sorted 7 lines in 0.071 ms\n"), masks) is None
    assert (
        compare_observations(seven, obs(stderr="sorted 8 lines in 0.050 ms\n"), masks) is not None
    )
    assert apply_masks("sorted 7 lines in 0.050 ms\n", "stderr", masks) == (
        "sorted 7 lines in <number> ms\n"
    )


def test_timestamp_mask_does_not_hide_other_timestamps_in_the_output() -> None:
    body = "2024-02-29 Thursday\n2025-01-01 Wednesday\n"
    runs = [obs(f"# generated 2026-12-30T09:10:0{i}Z\n{body}") for i in range(3)]
    masks, unexplained = learn_masks(runs)
    assert unexplained == [] and [m.kind for m in masks] == ["timestamp"]
    later = obs(f"# generated 2027-01-01T00:00:00Z\n{body}")
    assert compare_observations(runs[0], later, masks) is None
    wrong_data = obs(
        "# generated 2026-12-30T09:10:00Z\n2024-03-01 Thursday\n2025-01-01 Wednesday\n"
    )
    found = compare_observations(runs[0], wrong_data, masks)
    assert found is not None and "line 2" in found.differences[0].detail


def test_template_without_literal_context_is_anchored_to_its_line() -> None:
    runs = [obs(f"{pid}\n100\n") for pid in ("4242", "4250")]
    masks, _ = learn_masks(runs)
    assert len(masks) == 1 and masks[0].line == 0 and not masks[0].shared
    assert apply_masks("7\n100\n", "stdout", masks) == "<number>\n100\n"
    assert compare_observations(runs[0], obs("4242\n101\n"), masks) is not None


def test_address_and_path_tokens_are_typed() -> None:
    runs = [
        obs(f"node <Node at 0x7f{h}> saved to /var/tmp/job{n}/out.txt\n")
        for h, n in (("aa10", "1"), ("bb20", "2"), ("cc30", "3"))
    ]
    masks, unexplained = learn_masks(runs)
    assert unexplained == [] and masks[0].kind == "address+path"
    assert masks[0].shape == "node <Node at <address>> saved to <path>"


def test_scratch_path_is_replaced_and_reported() -> None:
    first = obs(stderr="wrote /tmp/bl-a-1/work/out.json (3 rows)\n", root="/tmp/bl-a-1")
    second = obs(stderr="wrote /tmp/bl-bb-22/work/out.json (3 rows)\n", root="/tmp/bl-bb-22")
    assert learn_masks([first, second]) == ([], [])  # equal once the scratch path is canonical
    assert [m.kind for m in scratch_path_masks(first)] == ["path"]
    assert compare_observations(first, second) is None
    raw = compare_observations(first, second, masking=False)
    assert raw is not None and raw.signature == "stderr:content"


def test_unordered_lines_are_compared_as_a_multiset() -> None:
    runs = [obs("b\na\nc\n"), obs("c\nb\na\n")]
    masks, unexplained = learn_masks(runs)
    assert unexplained == [] and [m.kind for m in masks] == ["unordered"]
    assert compare_observations(runs[0], obs("a\nc\nb\n"), masks) is None
    assert compare_observations(runs[0], obs("a\nc\nd\n"), masks) is not None


def test_variation_no_typed_mask_explains_is_flagged_not_masked() -> None:
    masks, unexplained = learn_masks([obs("result apple\n"), obs("result banana\n")])
    assert masks == [] and unexplained == ["stdout: runs differ in a way no typed mask explains"]
    flaky_status = [obs("x\n"), Observation(exit_code=1, stdout=b"x\n", root="/tmp/bl-a-1")]
    assert learn_masks(flaky_status)[1] == ["exit status varies between runs (exit:0, exit:1)"]


def test_masks_cover_file_contents() -> None:
    def run(stamp: str) -> Observation:
        state = FileState("file", 0o644, f"built {stamp}\nrow\n".encode())
        return Observation(files=(FileChange("out.txt", "created", state),), root="/tmp/x")

    masks, _ = learn_masks([run("10:00:01"), run("10:00:02")])
    assert masks[0].stream == "file:out.txt" and masks[0].kind == "timestamp"
    assert compare_observations(run("10:00:01"), run("23:59:59"), masks) is None


def test_clock_hint() -> None:
    assert clock_sensitive(obs("at 2026-12-30 09:00\n")) and clock_sensitive(obs("t=1798620000\n"))
    assert not clock_sensitive(obs("3 lines, 12 words\n"))


def differs(masks: list, expected: Observation, actual: Observation) -> bool:
    return compare_observations(expected, actual, masks) is not None


def test_a_timestamp_mask_keeps_the_layout_of_the_measured_values() -> None:
    first = obs("# generated 2026-12-30T10:40:12Z\n")
    masks, unexplained = learn_masks([first, obs("# generated 2026-12-30T10:40:14Z\n")])
    assert not unexplained and [m.shape for m in masks] == ["# generated <timestamp>"]
    assert not differs(masks, first, obs("# generated 2027-01-02T23:59:59Z\n"))  # another time
    for other_layout in (
        "# generated 2026-12-30 10:40:13\n",  # a space for the T and no zone
        "# generated 2026-12-30T10:40Z\n",  # no seconds
        "# generated 2026-12-30T10:40:13.250Z\n",  # a fraction
        "# generated 2026-12-30\n",  # the date alone
    ):
        assert differs(masks, first, obs(other_layout)), other_layout


def test_names_inside_a_timestamp_may_change_and_short_fields_may_grow() -> None:
    first = obs("built Wed Dec 30 09:05:03 2026\nat 9:05:03\n")
    masks, unexplained = learn_masks([first, obs("built Wed Dec 30 09:05:04 2026\nat 9:05:04\n")])
    assert not unexplained and len(masks) == 2
    assert not differs(masks, first, obs("built Thu Dec 31 10:00:00 2026\nat 10:00:00\n"))
    assert differs(masks, first, obs("built Thu Dec 31 10:00 2026\nat 10:00:00\n"))


def test_replicates_with_different_timestamp_layouts_give_the_general_hole() -> None:
    first = obs("at 9:59:59\n")
    masks, unexplained = learn_masks([first, obs("at 10:00:00\n")])
    assert not unexplained
    assert not differs(masks, first, obs("at 10:00:00.5\n"))  # no common layout was measured


def test_integer_and_prefixed_holes_keep_their_form() -> None:
    first = obs("worker 4711 at 0x7f3a2c1d9e80 took 12 ms\n")
    masks, unexplained = learn_masks([first, obs("worker 52 at 0x55d0c8a1b2f0 took 9 ms\n")])
    assert not unexplained and len(masks) == 1
    assert not differs(masks, first, obs("worker 7 at 0x1000 took 100 ms\n"))
    assert differs(masks, first, obs("worker 7.5 at 0x1000 took 100 ms\n"))  # not an integer
    assert differs(masks, first, obs("worker 7 at 1000aaaa took 100 ms\n"))  # no 0x prefix
    assert differs(masks, first, obs("worker 7 at 0x1000 took 1e2 ms\n"))
    fractional = obs("took 0.028 ms\n")
    masks, _ = learn_masks([fractional, obs("took 0.031 ms\n")])
    assert not differs(masks, fractional, obs("took 1 ms\n"))  # a fraction can be absent


def test_line_order_evidence_may_come_from_a_later_replicate() -> None:
    same = obs("a\nb\nc\n")
    masks, unexplained = learn_masks([same, same, obs("c\na\nb\n")])
    assert not unexplained and [(m.kind, m.stream) for m in masks] == [("unordered", "stdout")]
    assert masks[0].evidence == ("a",)
    assert compare_observations(same, obs("b\nc\na\n"), masks) is None
    assert compare_observations(same, obs("b\nc\nc\n"), masks) is not None
