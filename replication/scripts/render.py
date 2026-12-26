"""Draw coverage loss and tied pick comparisons for RQ2."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.gridspec import SubplotSpec
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator
from style import PaperStyle

DATA = Path(__file__).resolve().parent.parent / "out"
SMALL = 7.5


class Rows:
    """Reads one CSV table of the data folder."""

    @staticmethod
    def of(name: str) -> list[dict[str, str]]:
        """Read every row of a table.

        Returns:
            The rows as dicts of text.
        """
        with (DATA / name).open(newline="") as handle:
            return list(csv.DictReader(handle))


@dataclass(slots=True)
class Cell:
    """The loss of one arm at one budget, as percentages of the suite's items."""

    budget: int
    centre: float
    low: float
    lower_quarter: float
    upper_quarter: float
    high: float


class CoveragePanel:
    """Small multiples, one per suite, with the share of items each version loses at each budget."""

    # Reduce and Greedy lose the same items in most cells, so their marks must stay readable on top of each other.
    MARKS = {
        "Random": {"colour": "random", "marker": "v", "line": "-", "size": 3.4, "width": 1.0, "fill": True, "order": 2},
        "FAST++": {"colour": "fast", "marker": "^", "line": "-", "size": 3.4, "width": 1.0, "fill": True, "order": 3},
        "Reduce": {"colour": "reduce", "marker": "o", "line": "-", "size": 3.4, "width": 2.0, "fill": True, "order": 4},
        "Greedy": {
            "colour": "greedy",
            "marker": "s",
            "line": (0, (2.5, 2.5)),
            "size": 6.0,
            "width": 1.1,
            "fill": False,
            "order": 5,
        },
    }
    LEGEND = ("Reduce", "Greedy", "FAST++", "Random")
    SHIFT = {"Random": -0.09, "FAST++": 0.09, "Reduce": 0.0, "Greedy": 0.0}

    def __init__(self) -> None:
        """Group the coverage table by suite and version."""
        self._cells: dict[str, dict[str, list[Cell]]] = defaultdict(lambda: defaultdict(list))
        self._items: dict[str, str] = {}
        for row in Rows.of("rq2_coverage_eight.csv"):
            self._cells[row["suite"]][row["version"]].append(
                Cell(
                    int(row["budget"]),
                    *(
                        100 * float(row[key])
                        for key in (
                            "centre_share",
                            "low_share",
                            "lower_quarter_share",
                            "upper_quarter_share",
                            "high_share",
                        )
                    ),
                )
            )
            self._items[row["suite"]] = row["items_full"]

    def draw(self, figure: Figure, place: SubplotSpec) -> None:
        """Draw a grid of two rows of suites that share both axes."""
        suites = list(self._cells)
        columns = (len(suites) + 1) // 2
        grid = place.subgridspec(2, columns, hspace=0.42, wspace=0.1)
        top = max(cell.high for versions in self._cells.values() for cells in versions.values() for cell in cells)
        first = None
        for number, suite in enumerate(suites):
            axes = figure.add_subplot(grid[number // columns, number % columns], sharex=first, sharey=first)
            first = first or axes
            self._suite(axes, suite)
            axes.set_ylim(-0.07 * top, 1.05 * top)
            axes.yaxis.set_major_locator(MaxNLocator(nbins=4, integer=True))
            axes.tick_params(labelbottom=number // columns == 1, labelleft=number % columns == 0, length=2, pad=2)
            if number // columns == 1 and number % columns == columns // 2:
                axes.set_xlabel("Tests kept (% of the full suite)", labelpad=2)
        box = place.get_position(figure)
        figure.text(
            box.x0 - 0.052,
            (box.y0 + box.y1) / 2,
            "Coverage items lost (%)",
            rotation=90,
            va="center",
            ha="center",
            fontsize=8,
        )
        figure.text(
            box.x0 - 0.06, 0.985, "(a) Items lost, eight criteria", va="top", ha="left", fontsize=8, fontweight="bold"
        )
        figure.legend(
            handles=[self._handle(version) for version in self.LEGEND],
            loc="upper right",
            bbox_to_anchor=(box.x1, 0.985),
            ncol=4,
            fontsize=SMALL,
            handlelength=1.7,
            columnspacing=0.8,
            handletextpad=0.5,
            borderpad=0,
            borderaxespad=0,
        )

    def _suite(self, axes: Axes, suite: str) -> None:
        """Draw the four versions of one suite, with the largest budget on the left."""
        for version, mark in self.MARKS.items():
            cells = sorted(self._cells[suite][version], key=lambda cell: -cell.budget)
            places = [number + self.SHIFT[version] for number in range(len(cells))]
            colour = PaperStyle.COLOURS[mark["colour"]]
            if version in ("Random", "FAST++"):
                axes.vlines(
                    places,
                    [cell.low for cell in cells],
                    [cell.high for cell in cells],
                    color=colour,
                    linewidth=0.7,
                    zorder=1,
                )
            if version == "FAST++":
                axes.vlines(
                    places,
                    [cell.lower_quarter for cell in cells],
                    [cell.upper_quarter for cell in cells],
                    color=colour,
                    linewidth=2.4,
                    zorder=1,
                )
            axes.plot(
                places,
                [cell.centre for cell in cells],
                color=colour,
                linestyle=mark["line"],
                linewidth=mark["width"],
                marker=mark["marker"],
                markersize=mark["size"],
                markerfacecolor=colour if mark["fill"] else "none",
                markeredgecolor=colour,
                markeredgewidth=1.0,
                zorder=mark["order"],
                clip_on=False,
            )
            axes.set_xticks(range(len(cells)), [str(cell.budget) for cell in cells])
        axes.set_xlim(-0.3, 2.3)
        axes.set_title(suite, fontsize=SMALL, pad=2.5)
        axes.text(0.04, 0.93, f"{self._items[suite]} items", transform=axes.transAxes, fontsize=7, va="top", ha="left")
        axes.grid(axis="x", visible=False)

    def _handle(self, version: str) -> Line2D:
        """Make the legend mark of one version.

        Returns:
            A line with the marker of the version.
        """
        mark = self.MARKS[version]
        colour = PaperStyle.COLOURS[mark["colour"]]
        return Line2D(
            [],
            [],
            color=colour,
            linestyle=mark["line"],
            linewidth=mark["width"],
            marker=mark["marker"],
            markersize=min(mark["size"], 4.5),
            markerfacecolor=colour if mark["fill"] else "none",
            markeredgecolor=colour,
            label=version,
        )


class StripPanel:
    """Tied mean minus Random mean at half size, one dot per suite, for labelled groups and for inserted faults."""

    ROWS = (
        ("Labelled Bug", "Labelled Bug"),
        ("Benchmark FastAPI", "Bench. FastAPI"),
        ("Benchmark NestJS", "Bench. NestJS"),
        ("Benchmark Todo", "Bench. Todo"),
        ("Restful Booker", "Restful Booker"),
        ("FastAPI developer", "FastAPI dev."),
        ("Fineract held out", "Fineract held out"),
    )
    SPREAD = 0.32

    def __init__(self) -> None:
        """Group the suites of the strip table by row."""
        self._rows: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in Rows.of("rq2_ties_strip.csv"):
            self._rows[row["row"]].append(row)

    def draw(self, figure: Figure, place: SubplotSpec) -> None:
        """Draw a range line and a dot per suite, with an open mark for Random of the same lengths."""
        axes = figure.add_subplot(place)
        labelled, inserted = PaperStyle.COLOURS["greedy"], PaperStyle.COLOURS["reduce"]
        for number, (key, _) in enumerate(self.ROWS):
            suites = self._rows[key]
            colour = labelled if key == "Labelled Bug" else inserted

            # Suites of one row sit at small vertical offsets so that their range lines do not hide each other.
            for index, suite in enumerate(suites):
                height = number + (self.SPREAD * (2 * index / (len(suites) - 1) - 1) if len(suites) > 1 else 0.0)
                axes.plot(
                    [float(suite["low"]), float(suite["high"])],
                    [height, height],
                    color=colour,
                    linewidth=0.6,
                    alpha=0.7,
                )
                axes.plot(
                    float(suite["gap_size"]),
                    height,
                    linestyle="none",
                    marker="o",
                    markersize=2.6,
                    color=colour,
                    zorder=4,
                )
                if suite["gap_length"]:
                    axes.plot(
                        float(suite["gap_length"]),
                        height,
                        linestyle="none",
                        marker="D",
                        markersize=2.6,
                        markerfacecolor="white",
                        markeredgecolor="black",
                        markeredgewidth=0.6,
                        zorder=5,
                    )
        axes.axvline(0, color="black", linewidth=0.7)
        axes.axhline(0.5, color="0.6", linewidth=0.5)
        axes.set_yticks(
            range(len(self.ROWS)), [f"{label} ({len(self._rows[key])})" for key, label in self.ROWS], fontsize=6.5
        )
        axes.set_ylim(len(self.ROWS) - 0.5, -0.5)
        axes.set_xlim(-75, 45)
        axes.set_xlabel("Tied mean minus Random mean (points)", labelpad=2)
        axes.tick_params(length=2, pad=2)
        axes.grid(axis="y", visible=False)
        box = axes.get_position()
        left = box.x0 - 0.135
        figure.text(left, 0.985, "(b) Tied picks at half size", va="top", ha="left", fontsize=8, fontweight="bold")
        figure.legend(
            handles=[
                Line2D([], [], linestyle="none", marker="o", markersize=3.2, color=labelled, label="Labelled groups"),
                Line2D([], [], linestyle="none", marker="o", markersize=3.2, color=inserted, label="Inserted faults"),
                Line2D(
                    [],
                    [],
                    linestyle="none",
                    marker="D",
                    markersize=3.2,
                    markerfacecolor="white",
                    markeredgecolor="black",
                    markeredgewidth=0.6,
                    label="Same lengths",
                ),
            ],
            loc="upper left",
            bbox_to_anchor=(left, 0.90),
            ncol=3,
            fontsize=SMALL,
            handlelength=0.8,
            columnspacing=0.8,
            handletextpad=0.3,
            borderpad=0,
            borderaxespad=0,
        )


class Rq2Figure:
    """Puts the two panels side by side over the full text width."""

    HEIGHT = 1.65

    @classmethod
    def build(cls) -> Path:
        """Draw and save the figure.

        Returns:
            The path of the PDF.
        """
        PaperStyle.apply()
        figure = plt.figure(figsize=(PaperStyle.PAGE_WIDTH, cls.HEIGHT))
        left = figure.add_gridspec(1, 1, left=0.07, right=0.545, top=0.78, bottom=0.155)
        right = figure.add_gridspec(1, 1, left=0.715, right=0.98, top=0.76, bottom=0.155)
        CoveragePanel().draw(figure, left[0])
        StripPanel().draw(figure, right[0])
        return PaperStyle.save(figure, "fig_rq2")


if __name__ == "__main__":
    print(Rq2Figure.build())
