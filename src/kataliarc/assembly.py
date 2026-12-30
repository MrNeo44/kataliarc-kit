"""Assemble policy assignments and resolve unmitigated tactic conflicts."""

from collections import defaultdict
from itertools import product

from .policies import policy_paths


_PRIORITIES = {"A": 3, "M": 2, "B": 1}
_MANDATORY = 4
_UNKNOWN = 0
DEFAULT_ALTERNATIVES_WARNING = 50


def _unmitigated_conflicts(interactions: list[dict], candidate_ids: set[str]) -> list[tuple[str, str, str]]:
    conflicts = []
    for interaction in interactions:
        if not isinstance(interaction, dict) or interaction.get("kind") != "negative":
            continue
        if interaction.get("mitigations") != []:
            continue
        members = interaction.get("tactic_ids")
        interaction_id = interaction.get("id")
        if (
            not isinstance(members, list) or len(members) != 2
            or any(not isinstance(member, str) or not member for member in members)
            or members[0] == members[1] or not isinstance(interaction_id, str) or not interaction_id.strip()
        ):
            raise ValueError("tactics.json: an unmitigated negative interaction requires an id and two distinct tactic_ids")
        first, second = sorted(members)
        if first in candidate_ids and second in candidate_ids:
            conflicts.append((first, second, interaction_id))
    if len({interaction_id for _, _, interaction_id in conflicts}) != len(conflicts):
        raise ValueError("tactics.json: unmitigated negative interactions require distinct IDs")
    return sorted(conflicts)


def _scenario_rank(scenario: dict) -> int:
    if scenario.get("mandatory") is True:
        return _MANDATORY
    priority = scenario.get("priority")
    return _PRIORITIES.get(priority, _UNKNOWN) if isinstance(priority, str) else _UNKNOWN


def _resolve_combination(assignments, conflicts, ranks):
    pending = [(assignments, ())]
    while pending:
        current, losses = pending.pop()
        members = set(current.values())
        conflict = next((pair for pair in conflicts if pair[0] in members and pair[1] in members), None)
        if conflict is None:
            yield current, losses, None
            continue
        first, second, interaction_id = conflict
        first_rank, second_rank = ranks[first], ranks[second]
        if first_rank == second_rank == _MANDATORY:
            yield current, losses, interaction_id
            continue
        undecided = min(first_rank, second_rank) == _UNKNOWN and max(first_rank, second_rank) < _MANDATORY
        if first_rank == second_rank or undecided:
            choices = ((first, second), (second, first))
        else:
            choices = ((first, second),) if first_rank > second_rank else ((second, first),)
        for favored, removed in reversed(choices):
            remaining = {policy: tactic for policy, tactic in current.items() if tactic != removed}
            pending.append((remaining, losses + ((interaction_id, favored, removed),)))


def _discard_tradeoffs(
    discards: list[dict], discard_losses: dict[str, set[str]], covered: set[str], obstacle_scenarios: dict[str, str],
):
    """Trace only the T2 losses that leave an obstacle uncovered in this alternative."""
    for item in discards:
        lost = discard_losses[item["tactic_id"]]
        uncovered = {obstacle_scenarios[obs] for obs in lost - covered}
        if not uncovered:
            continue
        protected = item["harmed_scenario_ids"]
        yield {
            "description": f"Discarded {item['tactic_id']} in T2. " + " ".join(item["reasons"]),
            "positive_effects": protected,
            "negative_effects": sorted(uncovered),
            "affected_scenario_ids": sorted(uncovered.union(protected)),
            "origin": "tactic_discard",
            "removed_tactic_id": item["tactic_id"],
        }


def assemble_alternatives(
    tactics: dict, hypotheses: dict, scenarios: list[dict], analysis: dict,
) -> tuple[list[dict], list[dict]]:
    """Build all variants from validated policies and supported candidate tactics."""
    candidates = defaultdict(set)
    tactic_scenarios = defaultdict(set)
    obstacle_scenarios = {item["id"]: item["scenario_id"] for item in hypotheses["obstacles"]}
    paths = policy_paths(hypotheses)
    excluded = {item["tactic_id"] for item in analysis["discarded_tactics"]}
    empty_policies = set(analysis["policies_without_tactics"])
    discard_losses = defaultdict(set)
    for tactic in tactics["tactics"]:
        tactic_id = tactic["id"]
        for policy_id in tactic.get("satisfies_policy_ids", []):
            if tactic_id in excluded:
                if policy_id in empty_policies:
                    discard_losses[tactic_id].add(paths[policy_id]["obstacle_id"])
                continue
            candidates[policy_id].add(tactic_id)
            tactic_scenarios[tactic_id].add(paths[policy_id]["scenario_id"])
    if not candidates:
        return [], []
    scenario_ranks = {scenario["id"]: _scenario_rank(scenario) for scenario in scenarios}
    ranks = {tactic: max(scenario_ranks[sid] for sid in ids) for tactic, ids in tactic_scenarios.items()}
    conflicts = _unmitigated_conflicts(tactics.get("tactic_interactions", []), set(ranks))
    retained_obstacles = {paths[policy_id]["obstacle_id"] for policy_id in candidates.keys() | empty_policies}
    policies = sorted(candidates)

    alternatives = {}
    discarded = {}
    for combination in product(*(sorted(candidates[policy_id]) for policy_id in policies)):
        assignments = dict(zip(policies, combination))
        for remaining, losses, conflict_id in _resolve_combination(assignments, conflicts, ranks):
            if conflict_id is not None:
                members = tuple(sorted(set(combination)))
                discarded[members, conflict_id] = {
                    "tactic_ids": list(members),
                    "reason": "unresolvable_mandatory_conflict",
                    "interaction_id": conflict_id,
                }
                continue
            members = tuple(sorted(set(remaining.values())))
            _, tradeoffs = alternatives.setdefault(members, (remaining, {}))
            tradeoffs.update(dict.fromkeys(losses))

    points = {point["tactic_id"]: point for point in analysis["tradeoff_points"]}
    assembled = []
    for index, (members, (assignments, losses)) in enumerate(sorted(alternatives.items()), start=1):
        covered = {paths[policy_id]["obstacle_id"] for policy_id in assignments}
        tradeoffs = [
            {
                "description": f"Kept {favored} and removed {removed} to resolve {interaction_id}.",
                "positive_effects": sorted(tactic_scenarios[favored]),
                "negative_effects": sorted(tactic_scenarios[removed]),
                "affected_scenario_ids": sorted(tactic_scenarios[favored] | tactic_scenarios[removed]),
                "origin": "priority_conflict",
                "interaction_id": interaction_id,
                "favored_tactic_id": favored,
                "removed_tactic_id": removed,
            }
            for interaction_id, favored, removed in losses
        ]
        tradeoffs.extend(_discard_tradeoffs(analysis["discarded_tactics"], discard_losses, covered, obstacle_scenarios))
        for tactic_id in members:
            if tactic_id not in points:
                continue
            point = points[tactic_id]
            positive = point["favored_scenario_ids"]
            harmed = point["harmed_scenario_ids"]
            tradeoffs.append({
                "description": " ".join(point["reasons"]),
                "positive_effects": positive,
                "negative_effects": harmed,
                "affected_scenario_ids": sorted(set(positive) | set(harmed)),
                "origin": "tradeoff_point",
                "tradeoff_point_id": point["id"],
                "favored_tactic_id": tactic_id,
            })
        for number, tradeoff in enumerate(tradeoffs, start=1):
            tradeoff["id"] = f"ALT-{index:02d}-TO-{number:02d}"
        assembled.append({
            "id": f"ALT-{index:02d}",
            "tactic_ids": list(members),
            "policy_assignments": assignments,
            "covered_obstacle_ids": sorted(covered),
            "covered_countermeasure_ids": sorted({paths[key]["countermeasure_id"] for key in assignments}),
            "uncovered_scenario_ids": sorted({obstacle_scenarios[item] for item in retained_obstacles - covered}),
            "tradeoffs": tradeoffs,
        })
    return assembled, [item for _, item in sorted(discarded.items())]
