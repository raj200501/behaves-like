"""The results figure is drawn from the committed benchmark results: the committed file is
compared with a fresh rendering, read back as XML, and its points are checked against the
detection table, so that the picture cannot drift from the numbers beside it."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from behaves_like.benchmark import BENCH_SCHEMA
from behaves_like.figure import BOTTOM, TOP, detection_series, main, render_svg

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results"
FIGURE = RESULTS / "detection.svg"
SVG = "{http://www.w3.org/2000/svg}"
REGENERATE = "python3 -m behaves_like.figure bench/results/results.json bench/results/detection.svg"


def committed_results() -> dict[str, Any]:
    result: dict[str, Any] = json.loads((RESULTS / "results.json").read_text())
    return result


def detection_table() -> tuple[list[str], dict[str, list[str]]]:
    """The detection table of ``results.md``: its budgets and the printed row per strategy."""
    text = (RESULTS / "results.md").read_text()
    caption = "Share of planted divergences detected within an input budget"
    table = text.split(caption, 1)[1].split("\n\n")[1]
    header, _, *rows = (
        [cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()
    )
    assert header[0] == "strategy"
    return header[1:], {row[0]: row[1:] for row in rows}


def height_of(rate: float) -> float:
    """Where the vertical axis of the figure puts a detection rate."""
    return BOTTOM - rate * (BOTTOM - TOP)


def drawn_points(root: ET.Element, strategy: str) -> list[tuple[str, str, float]]:
    """Per point of one series: its budget, the mean it states and the height of its marker."""
    (group,) = [g for g in root.iter(f"{SVG}g") if g.get("id") == f"series-{strategy}"]
    points = []
    for point in group.findall(f"{SVG}g"):
        stated = re.fullmatch(
            rf"{strategy}, (\d+) inputs: (\d\.\d{{3}})(?: \(runs \d\.\d{{3}} to \d\.\d{{3}}\))?",
            point.findtext(f"{SVG}title") or "",
        )
        assert stated is not None
        (marker,) = [child for child in point if child.tag != f"{SVG}title"]
        if marker.tag == f"{SVG}circle":
            height = float(marker.attrib["cy"])
        else:
            height = float(marker.attrib["y"]) + float(marker.attrib["height"]) / 2
        points.append((stated[1], stated[2], height))
    return points


def test_committed_figure_is_what_the_committed_results_give() -> None:
    result = committed_results()
    drawn = render_svg(result)
    assert drawn == FIGURE.read_text(), f"the figure is stale; run {REGENERATE}"
    assert drawn == render_svg(committed_results())
    assert result["environment"]["date"] not in drawn


def test_figure_is_a_standalone_svg_with_title_description_and_both_series() -> None:
    root = ET.fromstring(FIGURE.read_text())
    assert root.tag == f"{SVG}svg"
    assert (root.get("width"), root.get("height")) == ("720", "400")
    assert root.get("viewBox") == "0 0 720 400"
    title, description = root.findtext(f"{SVG}title"), root.findtext(f"{SVG}desc")
    assert title and description and "planted divergences" in description
    background = next(child for child in root if child.tag not in (f"{SVG}title", f"{SVG}desc"))
    assert background.tag == f"{SVG}rect" and background.get("fill") == "#ffffff"
    assert (background.get("width"), background.get("height")) == ("720", "400")
    # nothing that a page would have to supply, and nothing that runs
    tags = {element.tag.removeprefix(SVG) for element in root.iter()}
    assert tags <= {
        "svg",
        "title",
        "desc",
        "rect",
        "g",
        "line",
        "path",
        "polyline",
        "circle",
        "text",
    }
    for element in root.iter():
        assert not any("href" in name or name in ("style", "class") for name in element.attrib)
        assert not any("url(" in value or "://" in value for value in element.attrib.values())
    shown = [text.text for text in root.iter(f"{SVG}text")]
    budgets, table = detection_table()
    assert title in shown and set(budgets) <= set(shown)
    assert {"0.0", "0.2", "0.4", "0.6", "0.8", "1.0"} <= set(shown)
    (grid,) = [g for g in root.iter(f"{SVG}g") if g.get("id") == "grid"]
    assert [float(line.attrib["y1"]) for line in grid] == [
        height_of(rate) for rate in (0.2, 0.4, 0.6, 0.8, 1.0)
    ]
    lines, markers = {}, {}
    for strategy in table:
        (group,) = [g for g in root.iter(f"{SVG}g") if g.get("id") == f"series-{strategy}"]
        (line,) = group.findall(f"{SVG}polyline")
        assert len(line.attrib["points"].split()) == len(budgets) == len(group.findall(f"{SVG}g"))
        lines[strategy] = (line.get("stroke"), line.get("stroke-dasharray"))
        markers[strategy] = {
            child.tag.removeprefix(SVG) for point in group.findall(f"{SVG}g") for child in point
        }
    # two colors that stay apart for color-blind readers, and two ways to tell without color
    assert lines == {"novelty": ("#0072B2", None), "random": ("#D55E00", "6 4")}
    assert markers == {"novelty": {"title", "circle"}, "random": {"title", "rect"}}


def test_plotted_means_are_the_values_of_the_detection_table() -> None:
    budgets, table = detection_table()
    result = committed_results()
    assert budgets == [str(budget) for budget in result["config"]["budgets"]]
    root = ET.fromstring(FIGURE.read_text())
    description = root.findtext(f"{SVG}desc") or ""
    shown = [text.text for text in root.iter(f"{SVG}text")]
    scale = BOTTOM - TOP
    for series in detection_series(result):
        printed = table[series.strategy]
        assert [f"{point.mean:.3f}" for point in series.points] == printed
        drawn = drawn_points(root, series.strategy)
        assert [(budget, mean) for budget, mean, _ in drawn] == list(
            zip(budgets, printed, strict=True)
        )
        for (_, mean, height), point in zip(drawn, series.points, strict=True):
            # the marker sits where the axis puts the mean, which the table rounds
            assert abs(height - height_of(point.mean)) <= 0.005
            assert abs(height - height_of(float(mean))) <= 0.0005 * scale + 0.005
        assert f"{series.strategy}: {', '.join(printed)}." in description
        assert f"{series.strategy} {printed[-1]}" in shown  # the value at the last budget


def test_range_bars_span_the_lowest_and_highest_run() -> None:
    result = committed_results()
    summary = result["summary"]
    for series in detection_series(result):
        for point in series.points:
            assert point.lowest is not None and point.highest is not None
            assert point.lowest <= point.mean <= point.highest
        last = series.points[-1]
        per_run = summary["detection_per_run"][series.strategy]
        assert (round(last.lowest or 0.0, 4), round(last.highest or 0.0, 4)) == (
            min(per_run),
            max(per_run),
        )
    summary_only = {key: value for key, value in result.items() if key != "programs"}
    for series in detection_series(summary_only):
        assert all(point.lowest is None and point.highest is None for point in series.points)
    assert 'id="range-' in FIGURE.read_text() and 'id="range-' not in render_svg(summary_only)
    assert ET.fromstring(render_svg(summary_only)).tag == f"{SVG}svg"


def test_command_writes_the_figure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "figure.svg"
    assert main([str(RESULTS / "results.json"), str(out)]) == 0
    assert out.read_text() == FIGURE.read_text()
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_module_run_gives_the_same_bytes_every_time(tmp_path: Path) -> None:
    written = []
    for seed in ("1", "2"):
        out = tmp_path / f"figure-{seed}.svg"
        source = os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")])
        done = subprocess.run(
            [sys.executable, "-m", "behaves_like.figure", str(RESULTS / "results.json"), str(out)],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": source},
        )
        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
        written.append(out.read_bytes())
    assert written[0] == written[1] == FIGURE.read_bytes()


def test_missing_results_file_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "figure.svg"
    assert main([str(tmp_path / "absent.json"), str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.count("\n") == 1
    assert "absent.json" in captured.err and not out.exists()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("{", "not valid JSON"),
        ("[]", "results file"),
        (json.dumps({"schema": "behaves-like/suite/1"}), "results file"),
        (json.dumps({"schema": BENCH_SCHEMA}), "lack"),
        (json.dumps({"schema": BENCH_SCHEMA, "config": {"budgets": []}}), "budgets"),
        (
            json.dumps(
                {
                    "schema": BENCH_SCHEMA,
                    "config": {"budgets": [25]},
                    "summary": {"detection": {"novelty": {"25": "0.6"}, "random": {"25": 0.5}}},
                }
            ),
            "not a rate",
        ),
    ],
)
def test_malformed_results_file_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str, message: str
) -> None:
    source, out = tmp_path / "results.json", tmp_path / "figure.svg"
    source.write_text(content)
    assert main([str(source), str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.count("\n") == 1
    assert message in captured.err and not out.exists()


def test_wrong_number_of_arguments_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(RESULTS / "results.json")]) == 2
    assert capsys.readouterr().err.startswith("usage: python3 -m behaves_like.figure ")
