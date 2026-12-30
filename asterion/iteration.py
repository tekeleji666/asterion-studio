"""Explicit, replayable decisions from completed rounds. No extra model request."""

from __future__ import annotations

from decimal import Decimal, localcontext

from .evolution import rank
from .tasks import DEFAULT_PATIENCE


def goal_reached(task, version):
    goal = task.get("goal")
    metric = version.get("metric")
    return bool(
        goal
        and version.get("ok")
        and metric
        and metric["name"] == goal["name"]
        and metric["direction"] == goal["direction"]
        and (
            metric["value"] <= goal["value"]
            if goal["direction"] == "min"
            else metric["value"] >= goal["value"]
        )
    )


def revise_indices(version):
    raw = version["review"]["verdicts"]
    return [
        i
        for i, flag in enumerate(version.get("effective", raw), 1)
        if flag is False
        or (
            flag is None
            and i in version.get("manual_required", [])
            and i not in version.get("disputed", [])
            and raw[i - 1] is False
        )
    ]


def needs_confirmation(item, *, include_local=False):
    local_unknown = (
        include_local and item["review"].get("source") == "local" and None in item.get("effective", ())
    )
    return (
        bool(local_unknown or item.get("disputed") or item.get("manual_required"))
        and item.get("passed", False)
        and not revise_indices(item)
    )


def _progress(winner, anchor, threshold):
    """Only a better incumbent can reset patience. Ignore the stable age tie break."""
    if rank(winner)[:-1] <= rank(anchor)[:-1]:
        return False
    if not (winner["ok"] and anchor["ok"] and threshold):
        return True
    # Compare in metric units. Count cumulative gains since the last meaningful
    # improvement, even when each individual step is smaller than the threshold.
    with localcontext() as ctx:
        ctx.prec = 450
        gain = Decimal(str(winner["quality"])) - Decimal(str(anchor["quality"]))
        return gain >= Decimal(str(threshold))


def _blocked(item):
    # A reviewer may request input about an unresolved subjective requirement.
    # It cannot waive a failed check, override a measured fact or grant approval.
    review = item["review"]
    return (
        review.get("next_action") == "blocked"
        and bool(review["suggestion"].strip())
        and item["passed"]
        and not item["ok"]
        and not item.get("conflicts")
        and not item.get("disputed")
        and bool(revise_indices(item))
    )


def assess_round(run):
    """Snapshot at assessment time. Manual decisions never rewrite old explanations."""
    task, versions = run["task"], run["versions"]
    n = len(versions)
    last = versions[-1]
    winner = versions[run["best"] - 1]
    previous = versions[-2].get("iteration") if n > 1 else None
    anchor = versions[previous["anchor_round"] - 1] if previous else winner
    prior = previous["best_round"] if previous else None
    improved = bool(previous) and winner is last and _progress(winner, anchor, task.get("min_delta", 0))
    stale = previous["stale"] + 1 if previous and not improved else 0
    change = (
        "baseline"
        if not previous
        else "improved"
        if improved
        else "small_gain"
        if winner is last and prior != n
        else "repeated"
        if last.get("repeat_of") or last.get("equivalent_to")
        else "no_gain"
    )
    patience = task.get("patience", DEFAULT_PATIENCE)
    # An explicit revision is a separate one-round instruction, never a new loop.
    stop = None
    if (last.get("artifacts") or {}).get("unconfirmed"):
        stop = "external"
    elif goal_reached(task, winner):
        stop = "goal"
    elif needs_confirmation(last, include_local=True):
        stop = "confirmation"
    elif last["ok"] and not last.get("metric") and not task.get("goal"):
        stop = "accepted"
    elif run.get("revisions") and run["revisions"][-1]["round"] == n:
        stop = "revision"
    elif _blocked(last) and not winner["ok"]:
        stop = "blocked"
    elif n >= task["rounds"]:
        stop = "budget"
    elif stale >= patience:
        stop = "stalled"
    return {
        "action": "stop" if stop else "continue",
        "reason": stop or change,
        "change": change,
        "best_round": winner["round"],
        "previous_best_round": prior,
        "anchor_round": winner["round"] if improved else anchor["round"],
        "stale": stale,
        "patience": patience,
    }
