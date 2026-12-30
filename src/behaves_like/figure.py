"""The results figure shown in the README, drawn from the committed benchmark results.

``python3 -m behaves_like.figure RESULTS_JSON OUTPUT_SVG`` reads the file that
``behaves-like bench`` writes and draws one line chart: the share of planted divergences
detected within each input budget, one line per generation strategy.

A marker is the mean over the runs, exactly as the summary of the results reports it and
as the detection table prints it.  The thin bar through a marker spans the lowest and the
highest run; those are read off the run records by the rule the benchmark uses for the
summary, and the bar is left out where the file holds no record of the single runs.
Nothing else is plotted.

The two series share every budget, so they are drawn a few pixels to either side of it;
otherwise their range bars would lie on top of each other.

The same results file always gives the same bytes: coordinates have one fixed number
format, and the file carries no date and no generated identifier.  The picture is
self-contained (no style sheet, no script, no font or image to fetch) and paints its own
background, so it reads the same wherever it is shown.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from behaves_like.benchmark import BENCH_SCHEMA
from behaves_like.exploration import STRATEGIES

EXIT_OK = 0
EXIT_ERROR = 2

WIDTH, HEIGHT = 720, 400
#: The plot area: the left and right ends of the grid lines, the 1.0 line and the 0.0 line.
LEFT, RIGHT, TOP, BOTTOM = 74, 566, 84, 324
#: Room between the ends of the horizontal axis and the first and the last budget.
INSET = 30
#: Half the distance between the two series at one budget.
DODGE = 5.0
Y_TICKS = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)

FONT = "system-ui, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
INK = "#1f2328"
MUTED = "#57606a"
AXIS = "#57606a"
GRID = "#e4e7eb"
SURFACE = "#ffffff"


class FigureError(ValueError):
    """The results file is not a benchmark result this figure can be drawn from."""


@dataclass(frozen=True)
class Point:
    """The detection rate of one strategy at one budget."""

    budget: int
    mean: float
    lowest: float | None
    highest: float | None


@dataclass(frozen=True)
class Series:
    """One line of the figure: a strategy and its detection rate at each budget."""

    strategy: str
    points: tuple[Point, ...]


@dataclass(frozen=True)
class Style:
    """How one series is told from the other, with and without color."""

    color: str
    marker: str
    dash: str


#: Blue and vermillion of the Okabe-Ito palette, which stay apart under the common forms of
#: color blindness; marker shape and dash pattern carry the same distinction without color.
STYLES = dict(
    zip(
        STRATEGIES,
        (Style("#0072B2", "circle", ""), Style("#D55E00", "square", "6 4")),
        strict=True,
    )
)


def load_results(path: Path) -> dict[str, Any]:
    """The benchmark results in ``path``; `FigureError` if it is not such a file."""
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise FigureError(f"cannot read {path}: {exc.strerror or exc}") from exc
    except ValueError as exc:
        raise FigureError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(result, dict) or result.get("schema") != BENCH_SCHEMA:
        raise FigureError(f"{path} is not a {BENCH_SCHEMA} results file")
    return result


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _budgets(result: dict[str, Any]) -> list[int]:
    """The grid of budgets, checked to be distinct positive integers in rising order."""
    budgets = result["config"]["budgets"]
    if not isinstance(budgets, list) or not budgets:
        raise FigureError("config.budgets is not a list of budgets")
    if not all(isinstance(b, int) and not isinstance(b, bool) and b > 0 for b in budgets):
        raise FigureError("config.budgets holds something other than positive integers")
    if sorted(set(budgets)) != budgets:
        raise FigureError("config.budgets is not in rising order")
    return budgets


def _per_run(result: dict[str, Any], strategy: str, budget: int) -> list[float]:
    """The detection rate at ``budget`` in each run of ``strategy``, one value per seed.

    A planted divergence counts as detected when its first diverging input is among the
    first ``budget`` inputs, and a rate is rounded to four decimals: that is how the
    benchmark fills its summary.  The list is empty when the file holds no run records.
    """
    by_seed: dict[int, list[float]] = {}
    for program in result.get("programs", []):
        for run in program["runs"]:
            if run["strategy"] != strategy:
                continue
            found = by_seed.setdefault(run["seed"], [])
            for candidate in run["candidates"]:
                if candidate["truth"] == "divergent":
                    first = candidate["first_failure"]
                    found.append(1.0 if first is not None and first <= budget else 0.0)
    return [round(statistics.fmean(found), 4) for _, found in sorted(by_seed.items()) if found]


def detection_series(result: dict[str, Any]) -> list[Series]:
    """What the figure plots: per strategy and budget the mean and the range of the runs.

    The means are the entries of ``summary.detection``.  Raises `FigureError` when the
    results lack a part the figure needs.
    """
    try:
        budgets = _budgets(result)
        series = []
        for strategy in STRATEGIES:
            points = []
            for budget in budgets:
                mean = result["summary"]["detection"][strategy][str(budget)]
                if not _is_number(mean) or not 0.0 <= mean <= 1.0:
                    raise FigureError(f"detection of {strategy} at {budget} is not a rate")
                runs = _per_run(result, strategy, budget)
                lowest, highest = (min(runs), max(runs)) if runs else (None, None)
                points.append(Point(budget, float(mean), lowest, highest))
            series.append(Series(strategy, tuple(points)))
    except (KeyError, TypeError, AttributeError) as exc:
        raise FigureError(f"the results lack a part the figure needs ({exc!r})") from exc
    return series


def _n(value: float) -> str:
    """A coordinate in the one number format of the file: two decimals, zeros trimmed."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _x(budget: int, budgets: Sequence[int]) -> float:
    """Where a budget lies on the horizontal axis, which is logarithmic."""
    first, last = math.log2(budgets[0]), math.log2(budgets[-1])
    share = (math.log2(budget) - first) / (last - first) if last > first else 0.5
    return LEFT + INSET + share * (RIGHT - LEFT - 2 * INSET)


def _y(rate: float) -> float:
    """Where a detection rate lies on the vertical axis, which runs from 0 to 1."""
    return BOTTOM - rate * (BOTTOM - TOP)


def _spread(positions: Sequence[float], gap: float) -> list[float]:
    """``positions`` (rising) moved apart to at least ``gap``, about the same middle."""
    moved: list[float] = []
    for position in positions:
        moved.append(max(position, moved[-1] + gap) if moved else position)
    shift = (sum(moved) - sum(positions)) / len(positions) if positions else 0.0
    return [position - shift for position in moved]


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _text(x: float, y: float, content: str, **attributes: str) -> str:
    extra = "".join(f' {name.replace("_", "-")}="{value}"' for name, value in attributes.items())
    return f'<text x="{_n(x)}" y="{_n(y)}"{extra}>{escape(content)}</text>'


def _marker(style: Style, x: float, y: float) -> str:
    """The mark of one mean, ringed in the background color so that it stays legible."""
    ring = f'fill="{style.color}" stroke="{SURFACE}" stroke-width="1.5"'
    if style.marker == "circle":
        return f'<circle cx="{_n(x)}" cy="{_n(y)}" r="4.5" {ring}/>'
    return f'<rect x="{_n(x - 4)}" y="{_n(y - 4)}" width="8" height="8" {ring}/>'


def _summary_line(result: dict[str, Any]) -> str:
    """What was measured, in the words of the detection table."""
    parts = []
    total = result["summary"].get("variants", {}).get("total")
    if isinstance(total, int):
        programs = _plural(len(result.get("programs", [])), "fixture program")
        parts.append(f"{_plural(total, 'planted divergence')} in {programs}")
    runs = result["config"].get("runs")
    if isinstance(runs, int):
        parts.append(f"mean of {_plural(runs, 'run')}")
    return "; ".join(parts)


def _description(series: Sequence[Series], measured: str) -> str:
    """The text alternative: what the axes are and every plotted mean."""
    budgets = ", ".join(str(point.budget) for point in series[0].points)
    lines = [
        "Line chart of the share of planted divergences detected (vertical axis, 0 to 1) "
        f"within the first {budgets} generated inputs (horizontal axis, logarithmic), "
        "one line per generation strategy.",
    ]
    if measured:
        lines.append(f"Measured on {measured}.")
    for one in series:
        means = ", ".join(f"{point.mean:.3f}" for point in one.points)
        lines.append(f"{one.strategy}: {means}.")
    if any(point.lowest is not None for one in series for point in one.points):
        lines.append("A thin vertical bar through each point spans the lowest and highest run.")
    return " ".join(lines)


def _frame(budgets: Sequence[int]) -> list[str]:
    """Grid lines, axis lines, tick marks, tick labels and axis titles."""
    parts = [f'<g id="grid" stroke="{GRID}" stroke-width="1">']
    for tick in Y_TICKS[1:]:
        parts.append(f'<line x1="{LEFT}" y1="{_n(_y(tick))}" x2="{RIGHT}" y2="{_n(_y(tick))}"/>')
    parts.append("</g>")
    parts.append(f'<g id="axes" stroke="{AXIS}" stroke-width="1" fill="none">')
    parts.append(f'<path d="M{LEFT} {TOP}V{BOTTOM}H{RIGHT}"/>')
    for budget in budgets:
        x = _n(_x(budget, budgets))
        parts.append(f'<line x1="{x}" y1="{BOTTOM}" x2="{x}" y2="{BOTTOM + 5}"/>')
    parts.append("</g>")
    parts.append(f'<g id="tick-labels" font-size="12" fill="{MUTED}">')
    for tick in Y_TICKS:
        parts.append(_text(LEFT - 8, _y(tick) + 4, f"{tick:.1f}", text_anchor="end"))
    for budget in budgets:
        parts.append(_text(_x(budget, budgets), BOTTOM + 20, str(budget), text_anchor="middle"))
    parts.append("</g>")
    middle_x, middle_y = (LEFT + RIGHT) / 2, (TOP + BOTTOM) / 2
    parts.append(f'<g id="axis-titles" font-size="12" fill="{INK}" text-anchor="middle">')
    parts.append(_text(middle_x, BOTTOM + 44, "Generated inputs (log scale)"))
    parts.append(
        _text(
            24,
            middle_y,
            "Share of planted divergences detected",
            transform=f"rotate(-90 24 {_n(middle_y)})",
        )
    )
    parts.append("</g>")
    return parts


def _series(one: Series, offset: float, budgets: Sequence[int]) -> list[str]:
    """The range bars, the line and the markers of one strategy."""
    style = STYLES[one.strategy]
    places = [(_x(point.budget, budgets) + offset, point) for point in one.points]
    parts = [f'<g id="series-{one.strategy}">']
    bars = "".join(
        f"M{_n(x - 3)} {_n(_y(end))}H{_n(x + 3)}"
        for x, point in places
        if point.lowest is not None and point.highest is not None
        for end in (point.highest, point.lowest)
    ) + "".join(
        f"M{_n(x)} {_n(_y(point.highest))}V{_n(_y(point.lowest))}"
        for x, point in places
        if point.lowest is not None and point.highest is not None
    )
    if bars:
        parts.append(
            f'<path id="range-{one.strategy}" d="{bars}" fill="none" stroke="{style.color}" '
            'stroke-width="1.25"/>'
        )
    route = " ".join(f"{_n(x)},{_n(_y(point.mean))}" for x, point in places)
    dash = f' stroke-dasharray="{style.dash}"' if style.dash else ""
    parts.append(
        f'<polyline id="line-{one.strategy}" points="{route}" fill="none" stroke="{style.color}" '
        f'stroke-width="2" stroke-linejoin="round" stroke-linecap="round"{dash}/>'
    )
    for x, point in places:
        spread = ""
        if point.lowest is not None and point.highest is not None:
            spread = f" (runs {point.lowest:.3f} to {point.highest:.3f})"
        label = f"{one.strategy}, {point.budget} inputs: {point.mean:.3f}{spread}"
        parts.append(f"<g><title>{escape(label)}</title>{_marker(style, x, _y(point.mean))}</g>")
    parts.append("</g>")
    return parts


def _end_labels(series: Sequence[Series]) -> list[str]:
    """Each strategy named at the end of its line, with the value of its last point."""
    order = sorted(range(len(series)), key=lambda i: (-series[i].points[-1].mean, i))
    heights = _spread([_y(series[i].points[-1].mean) for i in order], 18.0)
    parts = [f'<g id="end-labels" font-size="12" fill="{INK}">']
    for i, y in zip(order, heights, strict=True):
        one, style = series[i], STYLES[series[i].strategy]
        dash = f' stroke-dasharray="{style.dash}"' if style.dash else ""
        parts.append(
            f'<line x1="{RIGHT + 8}" y1="{_n(y)}" x2="{RIGHT + 36}" y2="{_n(y)}" '
            f'stroke="{style.color}" stroke-width="2" stroke-linecap="round"{dash}/>'
        )
        parts.append(_marker(style, RIGHT + 22, y))
        parts.append(_text(RIGHT + 43, y + 4, f"{one.strategy} {one.points[-1].mean:.3f}"))
    parts.append("</g>")
    return parts


def render_svg(result: dict[str, Any]) -> str:
    """The figure for one benchmark result, as the text of a standalone SVG file."""
    series = detection_series(result)
    budgets = [point.budget for point in series[0].points]
    try:
        measured = _summary_line(result)
    except (KeyError, TypeError, AttributeError) as exc:
        raise FigureError(f"the results lack a part the figure needs ({exc!r})") from exc
    ranged = any(point.lowest is not None for one in series for point in one.points)
    subtitle = measured + ("; bars span the lowest and highest run" if ranged else "")
    title = "Detection rate by number of generated inputs"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
        f'viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-labelledby="figure-title figure-desc" '
        f'font-family="{FONT}">',
        f'<title id="figure-title">{escape(title)}</title>',
        f'<desc id="figure-desc">{escape(_description(series, measured))}</desc>',
        f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{SURFACE}"/>',
        _text(16, 30, title, font_size="16", font_weight="600", fill=INK),
    ]
    if subtitle:
        subtitle = subtitle[0].upper() + subtitle[1:] + "."
        parts.append(_text(16, 50, subtitle, font_size="12", fill=MUTED))
    parts.extend(_frame(budgets))
    offsets = [(index - (len(series) - 1) / 2) * 2 * DODGE for index in range(len(series))]
    for one, offset in zip(series, offsets, strict=True):
        parts.extend(_series(one, offset, budgets))
    parts.extend(_end_labels(series))
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Write the figure for ``RESULTS_JSON`` to ``OUTPUT_SVG``; the exit status."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 2:
        print("usage: python3 -m behaves_like.figure RESULTS_JSON OUTPUT_SVG", file=sys.stderr)
        return EXIT_ERROR
    source, target = Path(arguments[0]), Path(arguments[1])
    try:
        svg = render_svg(load_results(source))
        target.write_text(svg, encoding="utf-8")
    except FigureError as exc:
        print(f"behaves-like figure: error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"behaves-like figure: error: cannot write {target}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
