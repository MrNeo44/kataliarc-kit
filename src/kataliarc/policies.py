"""Validate Toulmin's obstacles, policies, and chosen tactics."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

_SCHEMAS = Path(__file__).resolve().parent / "resources" / "schemas"


def policies_path(artifacts_dir: Path) -> Path:
    path = artifacts_dir / "policies.json"
    if not path.exists() and (artifacts_dir / "mechanisms.json").is_file():
        raise ValueError(
            "Rename .kataliarc/mechanisms.json to .kataliarc/policies.json and update the array, IDs, "
            "and references to the policies.schema.json format. Then rerun kataliarc toulmin match."
        )
    return path


def _schema_errors(data: object, schema: dict, filename: str) -> list[str]:
    return [
        f"{filename}{error.json_path[1:]}: {error.message}"
        for error in Draft202012Validator(schema).iter_errors(data)
    ]


def validate_policies(data: object, scenarios: list[dict], settings: dict) -> list[str]:
    schema = json.loads((_SCHEMAS / "policies.schema.json").read_text(encoding="utf-8"))
    errors = _schema_errors(data, schema, "policies.json")
    if errors:
        return errors

    readiness = {scenario["id"]: scenario["scenario_readiness"] for scenario in scenarios}
    obstacles, policies = data["obstacles"], data["policies"]
    obstacle_ids = {obstacle["id"] for obstacle in obstacles}
    for kind, hypotheses in (("obstacle", obstacles), ("policy", policies)):
        errors.extend(
            f"policies.json: duplicate {kind} ID {hypothesis_id}"
            for hypothesis_id, count in Counter(item["id"] for item in hypotheses).items() if count > 1
        )

    for obstacle in obstacles:
        obstacle_id, scenario_id = obstacle["id"], obstacle["scenario_id"]
        if scenario_id not in readiness:
            errors.append(f"policies.json: {obstacle_id} references unknown scenario {scenario_id}")
        elif readiness[scenario_id] == "blocked":
            errors.append(f"policies.json: {obstacle_id} references blocked scenario {scenario_id}")
    for policy in policies:
        if policy["obstacle_id"] not in obstacle_ids:
            errors.append(f"policies.json: {policy['id']} references unknown obstacle {policy['obstacle_id']}")

    obstacles_per_scenario = Counter(item["scenario_id"] for item in obstacles)
    policies_per_obstacle = Counter(item["obstacle_id"] for item in policies)
    for kind, parents, counts, maximum in (
        ("obstacles", (sid for sid, status in readiness.items() if status != "blocked"),
         obstacles_per_scenario, settings["obstacle_max_per_scenario"]),
        ("policies", sorted(obstacle_ids), policies_per_obstacle, settings["policy_max_per_obstacle"]),
    ):
        errors.extend(
            f"policies.json: {parent} requires 1 to {maximum} {kind}, found {counts[parent]}"
            for parent in parents if not 1 <= counts[parent] <= maximum
        )
    return errors


def policies_sha256(hypotheses: dict) -> str:
    data = {key: hypotheses[key] for key in ("obstacles", "policies")}
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _recorded_discards(items: list[dict], key: str, known_ids: set[str]) -> tuple[set[str], list[str]]:
    counts = Counter(item[key] for item in items)
    kind = key.removesuffix("_id")
    errors = [f"tactics.json: unknown discarded {kind} {item_id}" for item_id in counts if item_id not in known_ids]
    errors.extend(f"tactics.json: duplicate discarded {kind} {item_id}" for item_id, count in counts.items() if count > 1)
    return set(counts), errors


def _redundancy_errors(resolutions: list[dict], warnings: list[dict], retained_ids: set[str]) -> list[str]:
    expected = set()
    errors = []
    for warning in warnings:
        ids = warning.get("ids") if isinstance(warning, dict) else None
        if not isinstance(ids, list) or len(ids) != 2 or any(not isinstance(item, str) for item in ids) or ids[0] == ids[1]:
            errors.append("policy-matches.json: a redundancy warning requires two distinct IDs")
        else:
            expected.add(tuple(sorted(ids)))
    resolved = set()
    for resolution in resolutions:
        pair = tuple(sorted(resolution["ids"]))
        label = ", ".join(pair)
        if pair not in expected:
            errors.append(f"tactics.json: no current redundancy warning for {label}")
        if pair in resolved:
            errors.append(f"tactics.json: duplicate redundancy resolution for {label}")
        resolved.add(pair)
        if resolution["action"] == "merged" and retained_ids.issuperset(pair):
            errors.append(f"tactics.json: merged redundancy pair {label} still retains both hypotheses")
    errors.extend(
        f"tactics.json: unresolved redundancy warning for {', '.join(pair)}"
        for pair in sorted(expected - resolved)
    )
    return errors


def _catalog_origin_errors(
    tactic_id: str, match_ids: list[str], satisfied: set[str], matches: dict, policy_obstacles: dict[str, str],
) -> list[str]:
    matched_policies = set()
    errors = []
    for match_id in match_ids:
        match = matches.get(match_id)
        policy_id = match.get("policy_id") if match else None
        if (
            not isinstance(policy_id, str) or policy_id not in policy_obstacles
            or match.get("tactic_id") != tactic_id
            or match.get("obstacle_id") != policy_obstacles[policy_id]
        ):
            errors.append(f"tactics.json: {tactic_id} has no current match {match_id}; rerun Toulmin match if needed")
        else:
            matched_policies.add(policy_id)
    errors.extend(
        f"tactics.json: {tactic_id} has no current within-cutoff match for satisfied policy {policy_id}"
        for policy_id in sorted(satisfied - matched_policies)
    )
    return errors


def validate_policy_coverage(tactics: dict, hypotheses: dict, report: dict) -> list[str]:
    schema = json.loads((_SCHEMAS / "tactics.schema.json").read_text(encoding="utf-8"))
    # The CLI already validates scenario arguments and the other tactics.json sections.
    coverage_schema = {
        **{key: schema[key] for key in ("type", "$defs", "if", "then")},
        "properties": {
            key: schema["properties"][key] for key in (
                "tactics", "alternatives", "discarded_policies", "discarded_obstacles", "redundancy_resolutions",
            )
        },
    }
    errors = _schema_errors(tactics, coverage_schema, "tactics.json")
    if errors:
        return errors

    if report and report.get("policies_sha256") != policies_sha256(hypotheses):
        return ["policy-matches.json: hypotheses changed; rerun Toulmin match to get current matches and redundancy warnings"]

    obstacle_ids = {obstacle["id"] for obstacle in hypotheses["obstacles"]}
    policy_obstacles = {policy["id"]: policy["obstacle_id"] for policy in hypotheses["policies"]}
    discarded_obstacles, obstacle_errors = _recorded_discards(
        tactics.get("discarded_obstacles", []), "obstacle_id", obstacle_ids,
    )
    discarded_policies, policy_errors = _recorded_discards(
        tactics.get("discarded_policies", []), "policy_id", set(policy_obstacles),
    )
    errors.extend(obstacle_errors + policy_errors)
    retained_obstacles = obstacle_ids - discarded_obstacles
    retained_policies = {
        pid: obstacle_id for pid, obstacle_id in policy_obstacles.items()
        if pid not in discarded_policies and obstacle_id in retained_obstacles
    }
    errors.extend(
        f"tactics.json: retained obstacle {obstacle_id} needs at least one retained policy"
        for obstacle_id in sorted(retained_obstacles - set(retained_policies.values()))
    )
    errors.extend(_redundancy_errors(
        tactics.get("redundancy_resolutions", []),
        report.get("redundancy_warnings", []), retained_obstacles | retained_policies.keys(),
    ))

    matches = {}
    if report.get("status") == "ok":
        matches = {
            match["id"]: match for match in report.get("matches", [])
            if isinstance(match, dict) and isinstance(match.get("id"), str) and match.get("within_cutoff") is True
        }

    obstacles_by_tactic: dict[str, set[str]] = {}
    satisfied_by: dict[str, str] = {}
    for tactic in tactics.get("tactics", []):
        tactic_id = tactic.get("id")
        if not isinstance(tactic_id, str) or not tactic_id.strip():
            errors.append("tactics.json: each proposed tactic needs an ID")
            continue
        if tactic_id in obstacles_by_tactic:
            errors.append(f"tactics.json: duplicate tactic ID {tactic_id}")
        obstacles_by_tactic[tactic_id] = set()
        origin = tactic.get("candidate_origin")
        if origin is None:
            errors.append(f"tactics.json: {tactic_id} needs candidate_origin and satisfies_policy_ids")
            continue
        satisfied = set(tactic["satisfies_policy_ids"])
        if origin["match_type"] == "policy":
            errors.extend(_catalog_origin_errors(
                tactic_id, origin["policy_match_ids"], satisfied, matches, policy_obstacles,
            ))
        elif "policy_id" in origin and origin["policy_id"] not in satisfied:
            errors.append(f"tactics.json: {tactic_id} candidate_origin.policy_id must be one of its satisfied policies")
        for policy_id in sorted(satisfied):
            if policy_id not in retained_policies:
                errors.append(f"tactics.json: {tactic_id} satisfies unknown or discarded policy {policy_id}")
                continue
            chosen = satisfied_by.setdefault(policy_id, tactic_id)
            if chosen != tactic_id:
                errors.append(f"tactics.json: {policy_id} is claimed by both {chosen} and {tactic_id}")
            obstacles_by_tactic[tactic_id].add(retained_policies[policy_id])
    errors.extend(
        f"tactics.json: retained policy {policy_id} must be satisfied by a tactic or discarded"
        for policy_id in sorted(retained_policies.keys() - satisfied_by.keys())
    )

    for alternative in tactics.get("alternatives", []):
        alternative_id = alternative["id"]
        if "covered_obstacle_ids" not in alternative:
            errors.append(f"tactics.json: {alternative_id} needs covered_obstacle_ids")
        declared = set(alternative.get("covered_obstacle_ids", []))
        if retained_obstacles - declared:
            errors.append(f"tactics.json: {alternative_id} is missing obstacles: {', '.join(sorted(retained_obstacles - declared))}")
        if declared - retained_obstacles:
            errors.append(f"tactics.json: {alternative_id} lists unknown or discarded obstacles: {', '.join(sorted(declared - retained_obstacles))}")
        covered = set().union(*(obstacles_by_tactic.get(tactic_id, set()) for tactic_id in alternative.get("tactic_ids", [])))
        if declared - covered:
            errors.append(f"tactics.json: {alternative_id} lists obstacles without a member tactic: {', '.join(sorted(declared - covered))}")
    return errors
