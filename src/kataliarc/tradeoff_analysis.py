"""Mark scenario sensitivity and trade-off points before assembly."""

from collections import defaultdict
import hashlib
import json

from .policies import policies_sha256, policy_paths


def analyze_tradeoffs(tactics: dict, hypotheses: dict) -> dict:
    """Find points from validated kept tactics and their policy assignments."""
    obstacle_scenarios = {item["id"]: item["scenario_id"] for item in hypotheses["obstacles"]}
    paths = policy_paths(hypotheses)
    tactic_scenarios = defaultdict(set)
    obstacle_tactics = defaultdict(set)
    for tactic in tactics["tactics"]:
        obstacles = {paths[policy_id]["obstacle_id"] for policy_id in tactic.get("satisfies_policy_ids", [])}
        for obstacle_id in obstacles:
            tactic_scenarios[tactic["id"]].add(obstacle_scenarios[obstacle_id])
            obstacle_tactics[obstacle_id].add(tactic["id"])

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

    tradeoff_points = []
    for tactic in sorted(tactics["tactics"], key=lambda item: item["id"]):
        tactic_id = tactic["id"]
        favored = tactic_scenarios[tactic_id]
        harms = [
            harm for harm in tactic.get("harms", [])
            if any(scenario_id != harm["scenario_id"] for scenario_id in favored)
        ]
        if harms:
            harms.sort(key=lambda item: (item["scenario_id"], item["reason"]))
            tradeoff_points.append({
                "id": f"TP-{len(tradeoff_points) + 1:02d}",
                "tactic_id": tactic_id,
                "favored_scenario_ids": sorted(favored),
                "harmed_scenario_ids": sorted({harm["scenario_id"] for harm in harms}),
                "reasons": [harm["reason"] for harm in harms],
            })

    analysis_inputs = {
        name: tactics.get(name, [])
        for name in ("tactics", "tactic_interactions", "discarded_obstacles", "discarded_countermeasures", "discarded_policies")
    }
    encoded = json.dumps(analysis_inputs, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {
        "policies_sha256": policies_sha256(hypotheses),
        "tactics_sha256": hashlib.sha256(encoded).hexdigest(),
        "sensitivity_points": sensitivity_points,
        "tradeoff_points": tradeoff_points,
    }
