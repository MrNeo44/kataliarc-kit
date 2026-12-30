"""Evaluate individual tactics before resolving interactions during assembly."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json

from .assembly import _MANDATORY, _UNKNOWN, _scenario_rank
from .policies import policies_sha256, policy_paths


def _discard_rule(favored_rank: int, harmed_rank: int) -> str | None:
    if harmed_rank == _MANDATORY:
        return "harms_mandatory_scenario"
    if favored_rank != _UNKNOWN and harmed_rank > favored_rank:
        return "harms_more_relevant_scenario"
    return None


def analyze_tradeoffs(tactics: dict, hypotheses: dict, scenarios: list[dict]) -> dict:
    """Apply T2 to each adapted tactic and mark points on the surviving set."""
    candidates = sorted(
        (tactic for tactic in tactics["tactics"] if tactic.get("satisfies_policy_ids")),
        key=lambda tactic: tactic["id"],
    )
    missing = [tactic["id"] for tactic in candidates if "harms" not in tactic]
    if missing:
        raise ValueError(
            f"tactics.json: record harms for {', '.join(missing)}. "
            "Use an empty list only after checking that the tactic harms no scenario."
        )

    ranks = {scenario["id"]: _scenario_rank(scenario) for scenario in scenarios}
    obstacle_scenarios = {item["id"]: item["scenario_id"] for item in hypotheses["obstacles"]}
    paths = policy_paths(hypotheses)
    obstacle_tactics = defaultdict(set)
    assigned_policies = set()
    surviving_policies = set()
    discarded_tactics = []
    tradeoff_points = []
    for tactic in candidates:
        tactic_id = tactic["id"]
        policies = tactic["satisfies_policy_ids"]
        assigned_policies.update(policies)
        obstacles = {paths[policy_id]["obstacle_id"] for policy_id in policies}
        favored = {obstacle_scenarios[obstacle_id] for obstacle_id in obstacles}
        harms = [
            harm for harm in tactic["harms"]
            if any(scenario_id != harm["scenario_id"] for scenario_id in favored)
        ]
        if harms:
            harms.sort(key=lambda item: (item["scenario_id"], item["reason"]))
            harmed = {harm["scenario_id"] for harm in harms}
            effects = {
                "tactic_id": tactic_id,
                "favored_scenario_ids": sorted(favored),
                "harmed_scenario_ids": sorted(harmed),
                "reasons": [harm["reason"] for harm in harms],
            }
            rule = _discard_rule(
                max(ranks[sid] for sid in favored),
                max(ranks[sid] for sid in harmed),
            )
            if rule:
                discarded_tactics.append({**effects, "rule": rule})
                continue
            tradeoff_points.append({"id": f"TP-{len(tradeoff_points) + 1:02d}", **effects})

        surviving_policies.update(policies)
        for obstacle_id in obstacles:
            obstacle_tactics[obstacle_id].add(tactic_id)

    unique_coverage = defaultdict(list)
    for obstacle_id, covering_tactics in obstacle_tactics.items():
        if len(covering_tactics) == 1:
            tactic_id, = covering_tactics
            unique_coverage[tactic_id, obstacle_scenarios[obstacle_id]].append(obstacle_id)
    sensitivity_points = [
        {
            "id": f"SP-{index:02d}",
            "tactic_id": tactic_id,
            "scenario_id": scenario_id,
            "obstacle_ids": sorted(obstacles),
        }
        for index, ((tactic_id, scenario_id), obstacles) in enumerate(sorted(unique_coverage.items()), start=1)
    ]

    analysis_inputs = {
        name: tactics.get(name, [])
        for name in ("tactics", "tactic_interactions", "discarded_obstacles", "discarded_countermeasures", "discarded_policies")
    }
    encoded = json.dumps(analysis_inputs, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {
        "policies_sha256": policies_sha256(hypotheses),
        "tactics_sha256": hashlib.sha256(encoded).hexdigest(),
        "discarded_tactics": discarded_tactics,
        "policies_without_tactics": sorted(assigned_policies - surviving_policies),
        "sensitivity_points": sensitivity_points,
        "tradeoff_points": tradeoff_points,
    }
