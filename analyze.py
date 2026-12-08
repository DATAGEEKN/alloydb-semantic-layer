"""Summarise results/text2sql_*.json: accuracy per mode, per-question grid, why each miss failed.

    python analyze.py                # tables only
    python analyze.py --chart        # also writes accuracy_by_mode.png (needs matplotlib)

A miss is classed as:
  wrong table       the query read a look-alike table and got the wrong answer
  SQL error         the query did not run
  wrong definition  the right tables, but the wrong business rule (fare vs total, missing filter, ...)
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODES = ["schema", "comments", "semantic"]
MODE_LABELS = {"schema": "Schema only", "comments": "+ comments", "semantic": "+ semantic layer"}


def load_runs() -> list[dict]:
    runs = []
    for path in sorted((ROOT / "results").glob("text2sql_*.json")):
        run = json.loads(path.read_text())
        if run["model"] != "fake":
            run["file"] = path.name
            run["label"] = run["model"].split("@")[0]
            runs.append(run)
    return runs


def why(record: dict) -> str:
    if record["used_lookalike"]:
        return "wrong table"
    if record["error"]:
        return "SQL error"
    return "wrong definition"


def report(run: dict) -> None:
    recs = run["records"]
    print(f"\n{run['label']}  ({run['model']}, repeats={run['repeats']}, {run['file']})")
    print(f"{'mode':<18}{'correct':>9}{'wrong table':>13}{'wrong definition':>18}{'SQL error':>11}")
    for mode in MODES:
        rs = [r for r in recs if r["mode"] == mode]
        misses = Counter(why(r) for r in rs if not r["correct"])
        acc = sum(r["correct"] for r in rs) / len(rs) * 100
        print(f"{MODE_LABELS[mode]:<18}{acc:8.1f}%{misses['wrong table']:>13}"
              f"{misses['wrong definition']:>18}{misses['SQL error']:>11}")

    grid = defaultdict(dict)
    for r in recs:
        grid[r["question_id"]].setdefault(r["mode"], []).append(r)
    print("\nquestion  " + "  ".join(f"{m:<10}" for m in MODES) + "  misses")
    for qid in sorted(grid):
        cells, notes = [], []
        for mode in MODES:
            rs = grid[qid][mode]
            ok = sum(r["correct"] for r in rs)
            cells.append(f"{ok}/{len(rs):<8}")
            for reason, n in Counter(why(r) for r in rs if not r["correct"]).items():
                notes.append(f"{mode}: {reason} x{n}")
        print(f"{qid:<10}" + "  ".join(cells) + "  " + "; ".join(notes))


def chart(runs: list[dict], out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch, Patch

    ink, ink2, grid_c, base_c = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
    colours = ["#257de0", "#f47230"]  # categorical slots 1-2, validated light-mode pair
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 13})

    fig, ax = plt.subplots(figsize=(12, 6.75), dpi=200)
    fig.patch.set_facecolor("white")
    n = len(runs)
    width, gap = 0.34, 0.02
    xs = range(len(MODES))
    for i, run in enumerate(runs):
        accs = []
        for mode in MODES:
            rs = [r for r in run["records"] if r["mode"] == mode]
            accs.append(sum(r["correct"] for r in rs) / len(rs) * 100)
        offset = (i - (n - 1) / 2) * (width + gap)
        for x, acc in zip(xs, accs):
            left = x + offset - width / 2
            # 4px-style rounded top, square at the baseline
            ax.add_patch(FancyBboxPatch((left, 0), width, acc, boxstyle="round,pad=0,rounding_size=0.03",
                                        mutation_aspect=40, linewidth=0, facecolor=colours[i]))
            ax.add_patch(plt.Rectangle((left, 0), width, min(acc, 3), linewidth=0, facecolor=colours[i]))
            ax.text(x + offset, acc + 1.5, f"{acc:.0f}%" if acc == 100 else f"{acc:.1f}%",
                    ha="center", va="bottom", color=ink, fontsize=13, fontweight="bold")

    ax.set_xlim(-0.6, len(MODES) - 0.4)
    ax.set_ylim(0, 110)
    ax.set_xticks(list(xs), [MODE_LABELS[m] for m in MODES], color=ink, fontsize=14)
    ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"], color=ink2, fontsize=12)
    ax.yaxis.grid(True, color=grid_c, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(base_c)
    ax.tick_params(axis="both", length=0, pad=8)
    ax.set_ylabel("Answers matching the gold query", color=ink2, fontsize=12)
    handles = [Patch(facecolor=colours[i], label=run["label"]) for i, run in enumerate(runs)]
    ax.legend(handles=handles, loc="lower left", frameon=False, fontsize=12, labelcolor=ink, ncols=n,
              bbox_to_anchor=(-0.01, 1.0), handlelength=1.2, handleheight=1.0)
    reps = runs[0]["repeats"]
    fig.text(0.075, 0.95, "Text-to-SQL accuracy on AlloyDB: what the agent sees changes the answer",
             ha="left", va="top", color=ink, fontsize=17, fontweight="bold")
    fig.text(0.075, 0.895, f"16 questions x {reps} runs per mode, Gemini on Vertex AI (thinking: low, temperature 0)",
             ha="left", va="top", color=ink2, fontsize=12)
    fig.subplots_adjust(left=0.075, right=0.97, top=0.78, bottom=0.1)
    fig.savefig(out, facecolor="white")
    print(f"\nwrote {out.relative_to(ROOT)}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--chart", action="store_true")
    a = p.parse_args()
    runs = load_runs()
    if not runs:
        raise SystemExit("No results/text2sql_*.json from a real model yet. Run agent.py first.")
    for run in runs:
        report(run)
    if a.chart:
        chart(runs, ROOT / "accuracy_by_mode.png")


if __name__ == "__main__":
    main()
