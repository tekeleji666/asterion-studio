"""Draw the measured trace. This script needs Matplotlib, never a model connection."""

import csv
from itertools import accumulate
from pathlib import Path

from matplotlib import font_manager, rc_context
from matplotlib.figure import Figure

HERE = Path(__file__).resolve().parent
INK, MUTED = "#172944", "#4B607E"
BLUE, GREEN = "#2354CF", "#04785F"


def font_name():
    for name in (
        "Microsoft YaHei",
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "PingFang SC",
        "WenQuanYi Zen Hei",
    ):
        try:
            font_manager.findfont(name, fallback_to_default=False)
        except ValueError:
            continue
        return name
    raise SystemExit("Install a Chinese font such as Noto Sans CJK SC and try again.")


def draw():
    with (HERE / "scores.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    x = [int(r["round"]) for r in rows]
    y = [int(r["steps"]) for r in rows]
    best = list(accumulate(y, min))
    if x != list(range(1, 13)) or best[6:10] != [213] * 4 or best[10:] != [205, 205]:
        raise ValueError("The annotations are specific to the published 12-round trace.")

    with rc_context(
        {"font.family": font_name(), "font.size": 11, "text.color": INK, "pdf.fonttype": 42}
    ):
        fig = Figure(figsize=(9.4, 4.45), facecolor="white")
        ax = fig.add_axes([0.083, 0.144, 0.882, 0.65])
        ax.set(xlim=(0.68, 12.35), ylim=(198, 249), xticks=x, yticks=range(200, 246, 10))
        ax.set_axisbelow(True)
        for spine in ax.spines.values():
            spine.set_visible(False)
        ax.tick_params(axis="both", length=0, pad=7, labelcolor=MUTED)
        ax.grid(axis="y", color="#DBE3F0", linewidth=0.8)
        ax.axvspan(7.5, 10.5, color="#EFF4FB", zorder=0)
        ax.plot(
            x,
            y,
            color=BLUE,
            marker="o",
            markersize=6.4,
            markeredgewidth=1.8,
            markerfacecolor="white",
            linewidth=1.95,
            label="当轮方案",
            zorder=4,
        )
        ax.step(x, best, color=GREEN, where="post", linewidth=2.3, label="历史最佳", zorder=3)
        ax.axhline(201, color="#966018", linestyle=(0, (4, 3)), linewidth=1.3, label="独立枚举最优 201")
        ax.text(9, 245, "连续 3 轮未改进", color=MUTED, ha="center", va="center", fontsize=10.7)
        for i in (1, 4, 7, 10, 11):
            xpos, ypos = x[i - 1], y[i - 1]
            ax.annotate(
                str(ypos),
                (xpos, ypos),
                xytext=(23 if i in (4, 7, 11) else 0, 8),
                textcoords="offset points",
                ha="center",
                va="bottom",
                color=BLUE if i == 10 else INK,
                weight="bold",
            )
        fig.text(0.038, 0.931, "12 轮候选与历史最佳", fontsize=15.4, weight="bold", va="center")
        fig.text(0.039, 0.851, "总步数越少越好", color=MUTED, fontsize=10.5, va="center")
        ax.legend(
            frameon=False,
            loc="center right",
            bbox_to_anchor=(1.005, 1.195),
            ncol=3,
            fontsize=10.5,
            handlelength=1.8,
            handletextpad=0.55,
            columnspacing=1.1,
        )
        ax.set_xlabel("迭代轮次", color=MUTED, labelpad=7)
        fig.savefig(HERE / "iteration.png", dpi=300, metadata={"Software": "Matplotlib"})
        fig.savefig(
            HERE / "iteration.pdf",
            metadata={
                "Title": "Asterion Studio - Iteration trace",
                "CreationDate": None,
                "ModDate": None,
            },
        )


if __name__ == "__main__":
    draw()
