"""Replay measured scores through the installed Asterion workflow, entirely offline."""

import argparse
import csv
import json
from pathlib import Path

from asterion import Assessment, Extension, MetricGoal, Task, Workflow


def read_scores() -> tuple[int, ...]:
    with Path(__file__).with_name("scores.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or any(int(row["round"]) != i for i, row in enumerate(rows, start=1)):
        raise ValueError("Expected consecutive rounds starting with 1.")
    return tuple(int(row["steps"]) for row in rows)


def replay(
    scores: tuple[int, ...], rounds: int, patience: int, min_delta: int = 0, goal: int | None = None
):
    """The solver yields a row index. The assessor reads its independently measured score."""
    if not 1 <= rounds <= len(scores):
        raise ValueError("The requested prefix is outside the published trace.")

    def lookup(_task, _context, output):
        return Assessment(score=scores[int(output) - 1])

    def next_row(_task, _context, versions):
        return str(len(versions) + 1)

    extension = Extension(
        "trace", "1", "Replay", lookup, solve=next_row, metric="steps", direction="min"
    )
    task = Task(
        instructions="Select the lowest measured score from the trace.",
        mode="review",
        strategy="adaptive",
        rounds=rounds,
        patience=patience,
        min_delta=min_delta,
        goal=None if goal is None else MetricGoal(name="steps", direction="min", value=goal),
    )
    run = Workflow(task, extension=extension, local=True)
    winner = run.run_local()
    if not winner or not winner["ok"]:
        raise RuntimeError("Expected all observations to have passed the original checks.")
    return {
        "used": len(run.versions),
        "best_round": winner["round"],
        "steps": winner["metric"]["value"],
        "stop_reason": run.stop_reason,
    }


def main():
    scores = read_scores()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--rounds", type=int, default=len(scores), help="Maximum observed prefix length"
    )
    parser.add_argument(
        "--patience", type=int, default=4, help="Consecutive rounds without meaningful gain"
    )
    parser.add_argument("--min-delta", type=int, default=0, help="Cumulative improvement in steps")
    parser.add_argument("--goal", type=int, help="Stop at this many steps or fewer")
    args = parser.parse_args()
    if not 1 <= args.rounds <= len(scores):
        parser.error(f"Only {len(scores)} observations are available. Select a nonempty prefix.")
    if not 1 <= args.patience <= (2**53 - 2) // 2 or not 0 <= args.min_delta <= 2**53 - 1:
        parser.error("Expected a valid positive patience and a nonnegative minimum improvement.")
    if args.goal is not None and not 0 <= args.goal <= 2**53 - 1:
        parser.error("Expected a valid nonnegative goal in steps.")
    print(json.dumps(replay(scores, **vars(args))))


if __name__ == "__main__":
    main()
