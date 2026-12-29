"""Bounded, reproducible parent exploration for improved candidates.

SPDX-License-Identifier: Apache-2.0
Adapted from EvoAgent, agentsdk/memory/evolution/boltzmann.py.
Changes: bounded elite-pool diversity, deterministic standard-library sampling,
feasibility filtering and a separate, stable final ranking. See licenses/Apache-2.0.txt.
"""

import math
import random
from statistics import fmean

from .comparison import group


def diversity(sampled_solutions: list[str]) -> float:
    diversity_scores = []
    for i in range(len(sampled_solutions)):
        for j in range(i + 1, len(sampled_solutions)):
            s1 = sampled_solutions[i]
            s2 = sampled_solutions[j]

            # Use efficient diversity calculation
            len_diff = abs(len(s1) - len(s2)) / max(1, max(len(s1), len(s2)))
            line_diff = abs(s1.count("\n") - s2.count("\n")) / max(
                1, max(s1.count("\n"), s2.count("\n"))
            )
            char_diff = len(set(s1).symmetric_difference(set(s2))) / max(
                1, max(len(set(s1)), len(set(s2)))
            )

            # Combine metrics with weights
            combined_score = 0.4 * len_diff + 0.3 * line_diff + 0.3 * char_diff
            diversity_scores.append(combined_score)

    return min(1.0, fmean(diversity_scores)) if diversity_scores else 0.0


def _adaptive_temperature_by_diversity(
    current_temp: float,
    diversity: float,
    min_temp: float = 0.5,
    max_temp: float = 2.0,
    base_temp: float = 1.0,
) -> float:
    """
    Adaptively adjust temperature based on population diversity with smoother transitions.

    Args:
        current_temp: Current temperature value.
        diversity: Current diversity score (0-1).
        min_temp: Minimum allowed temperature.
        max_temp: Maximum allowed temperature.
        base_temp: Baseline temperature to scale from.

    Returns:
        Adjusted temperature value within [min_temp, max_temp] range.
    """
    # Sigmoid adjustment for smoother transitions
    adjustment_factor = 1 + (2 * diversity - 1)  # Maps 0-1 diversity to 0-2 adjustment

    # Apply adjustment with bounds
    new_temp = base_temp * adjustment_factor
    new_temp = max(min_temp, min(max_temp, new_temp))

    # Blend with current temperature for stability (20% weight to current)
    blended_temp = 0.8 * new_temp + 0.2 * current_temp

    return blended_temp


def rank(v):
    """Eligibility first, then independently verified objective and stable tie breaks."""
    checks = v["checks"]
    flags = v.get("effective")
    if flags is None:
        flags = v["review"]["verdicts"] if v["review"] else []
    count = sum(c["ok"] for c in checks)
    feasible = count == len(checks)
    pending = v.get("manual_required", [])
    # Only break ties between unconfirmed versions. Never grant eligibility.
    if pending:
        flags = [
            v["review"]["verdicts"][i - 1]
            if flag is None and i in pending and i not in v.get("disputed", [])
            else flag
            for i, flag in enumerate(flags, 1)
        ]
    eligible = v.get("ok") or (pending and feasible and all(x is True for x in flags))
    quality = v.get("quality") if eligible else None
    return (
        bool(v.get("ok")),
        feasible,
        count / len(checks),
        quality if quality is not None else -math.inf,
        sum(x is True for x in flags),
        -v["round"],
    )


def parent(versions: list[dict], *, explore: bool):
    """Sample only among feasible distinct alternatives. Never affects the final winner."""
    if not versions:
        return None
    best = max(versions, key=rank)
    if not explore or not best["ok"] or len(versions) < 2:
        return best
    unique = {}
    for v in sorted(versions, key=rank, reverse=True):
        if v["ok"]:
            unique.setdefault(group(v), v)
            # Bound pairwise diversity work as the archive grows. Every
            # approved solution is still eligible for final selection.
            if len(unique) >= 12:
                break
    candidates = list(unique.values())
    if len(candidates) < 2:
        return best
    temp = _adaptive_temperature_by_diversity(1.0, diversity([v["output"] for v in candidates]))
    weights = [math.exp(-i / temp) for i in range(len(candidates))]
    # Stable across resumes and process restarts, independent of Python hash randomisation.
    rng = random.Random("|".join(str(v["round"]) for v in candidates) + f":{len(versions)}")
    return rng.choices(candidates, weights=weights, k=1)[0]
