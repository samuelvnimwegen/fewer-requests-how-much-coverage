"""Shared look of every figure in the paper, so all figures read as one set."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt


class PaperStyle:
    """Sizes, fonts and colours for figures in a two column IEEE paper."""

    # IEEEtran prints a full text block 7.16 in wide.
    PAGE_WIDTH = 7.16

    # Okabe and Ito palette, which stays readable for colour blind readers and in grey print.
    COLOURS = {
        "reduce": "#0072B2",
        "random": "#8C8C8C",
        "greedy": "#E69F00",
        "fast": "#009E73",
    }

    OUTPUT_DIR = Path(__file__).resolve().parent.parent / "out"

    @classmethod
    def apply(cls) -> None:
        """Set the matplotlib defaults that every figure script shares."""
        plt.rcParams.update(
            {
                "font.family": "serif",
                "font.serif": ["TeX Gyre Termes", "Nimbus Roman", "Times New Roman", "STIXGeneral", "DejaVu Serif"],
                "mathtext.fontset": "stix",
                "font.size": 8,
                "axes.titlesize": 8,
                "axes.labelsize": 8,
                "xtick.labelsize": 7.5,
                "ytick.labelsize": 7.5,
                "legend.fontsize": 7.5,
                "axes.linewidth": 0.6,
                "xtick.major.width": 0.6,
                "ytick.major.width": 0.6,
                "lines.linewidth": 1.1,
                "axes.spines.top": False,
                "axes.spines.right": False,
                "axes.grid": True,
                "grid.linewidth": 0.3,
                "grid.color": "#D0D0D0",
                "legend.frameon": False,
                "pdf.fonttype": 42,
                "savefig.bbox": "tight",
                "savefig.pad_inches": 0.02,
            }
        )

    @classmethod
    def save(cls, figure: "plt.Figure", name: str) -> Path:
        """Write a figure as PDF into the shared output folder.

        Returns:
            The path of the written file.
        """
        cls.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = cls.OUTPUT_DIR / f"{name}.pdf"
        figure.savefig(path)
        plt.close(figure)
        return path
