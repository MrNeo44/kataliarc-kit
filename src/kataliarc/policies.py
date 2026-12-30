"""Validate Toulmin's hypotheses, tactics, and alternatives."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

_SCHEMAS = Path(__file__).resolve().parent / "resources" / "schemas"
_POLICY_MIGRATION = (
    "Update .kataliarc/policies.json to the policies.schema.json format. Add a countermeasures array with "
    "CM-NN IDs and replace obstacle_id on each policy with countermeasure_id. Then rerun kataliarc toulmin match."
)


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


def _legacy_policy_format(data: object) -> bool:
    if not isinstance(data, dict):
        return False
    policies = data.get("policies", [])
    return "countermeasures" not in data or (
        isinstance(policies, list)
        and any(isinstance(policy, dict) and "obstacle_id" in policy for policy in policies)
    )


def load_policies(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if _legacy_policy_format(data):
        raise ValueError(_POLICY_MIGRATION)
    return data


def validate_policies(data: object, scenarios: list[dict], settings: dict) -> list[str]:
    if _legacy_policy_format(data):
        return [_POLICY_MIGRATION]
    schema = json.loads((_SCHEMAS / "policies.schema.json").read_text(encoding="utf-8"))
    errors = _schema_errors(data, schema, "policies.json")
    if errors:
        return errors

    readiness = {scenario["id"]: scenario["scenario_readiness"] for scenario in scenarios}
    obstacles, countermeasures, policies = data["obstacles"], data["countermeasures"], data["policies"]
    obstacle_ids = {obstacle["id"] for obstacle in obstacles}
    countermeasure_ids = {item["id"] for item in countermeasures}
    for kind, hypotheses in (("obstacle", obstacles), ("countermeasure", countermeasures), ("policy", policies)):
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
    for countermeasure in countermeasures:
        obstacle_id = countermeasure["obstacle_id"]
        if obstacle_id not in obstacle_ids:
            errors.append(f"policies.json: {countermeasure['id']} references unknown obstacle {obstacle_id}")
    for policy in policies:
        countermeasure_id = policy["countermeasure_id"]
        if countermeasure_id not in countermeasure_ids:
            errors.append(f"policies.json: {policy['id']} references unknown countermeasure {countermeasure_id}")

    obstacles_per_scenario = Counter(item["scenario_id"] for item in obstacles)
    countermeasures_per_obstacle = Counter(item["obstacle_id"] for item in countermeasures)
    policies_per_countermeasure = Counter(item["countermeasure_id"] for item in policies)
    for kind, parents, counts, maximum in (
        ("obstacles", (sid for sid, status in readiness.items() if status != "blocked"),
         obstacles_per_scenario, settings["obstacle_max_per_scenario"]),
        ("countermeasures", sorted(obstacle_ids), countermeasures_per_obstacle, settings["countermeasure_max_per_obstacle"]),
        ("policies", sorted(countermeasure_ids), policies_per_countermeasure, settings["policy_max_per_countermeasure"]),
    ):
        errors.extend(
            f"policies.json: {parent} requires 1 to {maximum} {kind}, found {counts[parent]}"
            for parent in parents if not 1 <= counts[parent] <= maximum
        )
    return errors


def policies_sha256(hypotheses: dict) -> str:
    data = {key: hypotheses[key] for key in ("obstacles", "countermeasures", "policies")}
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def policy_paths(hypotheses: dict) -> dict[str, dict[str, str]]:
    """Index each policy by its full design path for matching and assembly."""
    scenarios = {item["id"]: item["scenario_id"] for item in hypotheses["obstacles"]}
    obstacles = {item["id"]: item["obstacle_id"] for item in hypotheses["countermeasures"]}
    paths = {}
    for policy in hypotheses["policies"]:
        countermeasure_id = policy["countermeasure_id"]
        obstacle_id = obstacles[countermeasure_id]
        paths[policy["id"]] = {
            "scenario_id": scenarios[obstacle_id], "obstacle_id": obstacle_id,
            "countermeasure_id": countermeasure_id, "policy_id": policy["id"],
        }
    return paths


def policy_obstacle_ids(hypotheses: dict) -> dict[str, str]:
    return {key: path["obstacle_id"] for key, path in policy_paths(hypotheses).items()}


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
    tactic_id: str, origin: dict, satisfied: set[str], matches: dict,
    paths: dict[str, dict[str, str]], adr_links: dict[str, set[str]],
) -> list[str]:
    matched_policies = set()
    errors = []
    for match_id in origin.get("policy_match_ids", []):
        match = matches.get(match_id)
        policy_id = match.get("policy_id") if match else None
        if (
            not isinstance(policy_id, str) or policy_id not in paths
            or match.get("tactic_id") != tactic_id
            or any(match.get(key) != value for key, value in paths[policy_id].items())
        ):
            errors.append(f"tactics.json: {tactic_id} has no current match {match_id}; rerun Toulmin match if needed")
        else:
            matched_policies.add(policy_id)
    for evidence_id in origin.get("adr_evidence_ids", []):
        linked_policies = adr_links.get(evidence_id, set())
        if not linked_policies.intersection(satisfied):
            errors.append(f"tactics.json: {tactic_id} has no kept ADR assessment for {evidence_id} and a satisfied policy")
        matched_policies.update(linked_policies)
    errors.extend(
        f"tactics.json: {tactic_id} has no current within-cutoff match for satisfied policy {policy_id} or kept ADR evidence for it"
        for policy_id in sorted(satisfied - matched_policies)
    )
    return errors


def _adr_assessment_links(
    tactics: dict, policy_ids: set[str], report: dict,
) -> tuple[dict[str, dict[str, set[str]]], set[str], list[str]]:
    retrieved = {
        (match["policy_id"], match["evidence_id"]) for match in report.get("adr_matches", [])
        if isinstance(match, dict) and match.get("within_cutoff") is True
        and isinstance(match.get("policy_id"), str) and isinstance(match.get("evidence_id"), str)
    }
    tactic_ids = {item["id"] for item in tactics.get("tactics", []) if isinstance(item.get("id"), str)}
    links: dict[str, dict[str, set[str]]] = {}
    generalized = set()
    seen = set()
    errors = []
    for entry in tactics.get("adr_assessments", []):
        policy_id, evidence_id = entry["policy_id"], entry["evidence_id"]
        pair = (policy_id, evidence_id)
        if pair in seen:
            errors.append(f"tactics.json: duplicate ADR assessment for {policy_id} and {evidence_id}")
        seen.add(pair)
        tactic_id = entry.get("generalized_to")
        if policy_id not in policy_ids:
            errors.append(f"tactics.json: ADR assessment references unknown policy_id {policy_id}")
        elif pair not in retrieved:
            errors.append(f"tactics.json: ADR assessment references unknown or excluded evidence_id {evidence_id} for {policy_id}")
        if tactic_id is not None and tactic_id not in tactic_ids:
            errors.append(f"tactics.json: ADR assessment generalized_to references unknown tactic {tactic_id}")
        if entry["status"] == "kept" and policy_id in policy_ids and pair in retrieved and tactic_id in tactic_ids:
            generalized.add(tactic_id)
            if entry["relation"] in ("supports", "warns"):
                links.setdefault(tactic_id, {}).setdefault(evidence_id, set()).add(policy_id)
    return links, generalized, errors


def _alternative_assignments(alternative: dict, policies_by_tactic: dict[str, set[str]]) -> tuple[dict, list[str]]:
    alternative_id = alternative["id"]
    members = alternative.get("tactic_ids", [])
    assignments = {}
    errors = []
    if "policy_assignments" in alternative:
        declared = alternative["policy_assignments"]
        if set(declared.values()) != set(members):
            errors.append(f"tactics.json: {alternative_id} policy_assignments must account for exactly its member tactics")
        for policy_id, tactic_id in declared.items():
            if policy_id not in policies_by_tactic.get(tactic_id, ()):
                errors.append(f"tactics.json: {alternative_id} assigns {policy_id} to unsupported tactic {tactic_id}")
            elif tactic_id in members:
                assignments[policy_id] = tactic_id
        return assignments, errors

    for tactic_id in members:
        for policy_id in sorted(policies_by_tactic.get(tactic_id, ())):
            first_tactic = assignments.setdefault(policy_id, tactic_id)
            if tactic_id != first_tactic:
                errors.append(f"tactics.json: {alternative_id} uses both {first_tactic} and {tactic_id} for {policy_id}")
    return assignments, errors


def _alternative_coverage_errors(
    alternative: dict, covered: set[str], obstacle_scenarios: dict[str, str], mandatory: set[str], *, assembled: bool,
) -> list[str]:
    alternative_id = alternative["id"]
    errors = []
    if "covered_obstacle_ids" not in alternative:
        errors.append(f"tactics.json: {alternative_id} needs covered_obstacle_ids")
    declared = set(alternative.get("covered_obstacle_ids", []))
    retained_obstacles = obstacle_scenarios.keys()
    if declared - retained_obstacles:
        errors.append(f"tactics.json: {alternative_id} lists unknown or discarded obstacles: {', '.join(sorted(declared - retained_obstacles))}")
    if declared - covered:
        errors.append(f"tactics.json: {alternative_id} lists obstacles without a member tactic: {', '.join(sorted(declared - covered))}")

    uncovered = {obstacle_scenarios[obstacle_id] for obstacle_id in retained_obstacles - covered}
    missing_mandatory = mandatory - (set(obstacle_scenarios.values()) - uncovered)
    if missing_mandatory:
        errors.append(f"tactics.json: {alternative_id} leaves mandatory scenarios uncovered: {', '.join(sorted(missing_mandatory))}")

    if assembled:
        if covered - declared:
            errors.append(f"tactics.json: {alternative_id} must list every covered obstacle in covered_obstacle_ids")
        if set(alternative.get("uncovered_scenario_ids", [])) != uncovered:
            errors.append(f"tactics.json: {alternative_id} must record exactly its uncovered scenarios in uncovered_scenario_ids")
        recorded_losses = {
            scenario_id for tradeoff in alternative.get("tradeoffs", []) if tradeoff["origin"] in ("priority_conflict", "tactic_discard")
            for scenario_id in tradeoff["negative_effects"]
            if scenario_id in tradeoff["affected_scenario_ids"]
        }
        if uncovered - recorded_losses:
            errors.append(
                f"tactics.json: {alternative_id} has uncovered scenarios without a trade-off: {', '.join(sorted(uncovered - recorded_losses))}"
            )
    elif retained_obstacles - declared:
        errors.append(f"tactics.json: {alternative_id} is missing obstacles: {', '.join(sorted(retained_obstacles - declared))}")
    return errors


def validate_policy_coverage(
    tactics: dict, hypotheses: dict, report: dict, *, scenarios: list[dict] | None = None,
) -> list[str]:
    schema = json.loads((_SCHEMAS / "tactics.schema.json").read_text(encoding="utf-8"))
    # The CLI already validates scenario arguments and the other tactics.json sections.
    coverage_schema = {
        **{key: schema[key] for key in ("type", "$defs", "if", "then")},
        "properties": {
            key: schema["properties"][key] for key in (
                "tactics", "alternatives", "discarded_policies", "discarded_countermeasures", "discarded_obstacles", "redundancy_resolutions",
                "adr_assessments", "discarded_tactics", "discarded_alternatives", "tactic_interactions",
            )
        },
    }
    errors = _schema_errors(tactics, coverage_schema, "tactics.json")
    if errors:
        return errors

    if report and report.get("policies_sha256") != policies_sha256(hypotheses):
        return ["policy-matches.json: hypotheses changed; rerun Toulmin match to get current matches and redundancy warnings"]

    obstacle_scenarios = {obstacle["id"]: obstacle["scenario_id"] for obstacle in hypotheses["obstacles"]}
    obstacle_ids = set(obstacle_scenarios)
    countermeasure_obstacles = {item["id"]: item["obstacle_id"] for item in hypotheses["countermeasures"]}
    paths = policy_paths(hypotheses)
    adr_links, generalized, adr_errors = _adr_assessment_links(tactics, set(paths), report)
    errors.extend(adr_errors)
    catalog_ids = {tactic_id for tactic_id in report.get("catalog_tactic_ids", []) if isinstance(tactic_id, str)}
    discarded_obstacles, obstacle_errors = _recorded_discards(
        tactics.get("discarded_obstacles", []), "obstacle_id", obstacle_ids,
    )
    discarded_countermeasures, countermeasure_errors = _recorded_discards(
        tactics.get("discarded_countermeasures", []), "countermeasure_id", set(countermeasure_obstacles),
    )
    discarded_policies, policy_errors = _recorded_discards(
        tactics.get("discarded_policies", []), "policy_id", set(paths),
    )
    errors.extend(obstacle_errors + countermeasure_errors + policy_errors)
    retained_obstacles = obstacle_ids - discarded_obstacles
    retained_countermeasures = {
        item_id: obstacle_id for item_id, obstacle_id in countermeasure_obstacles.items()
        if item_id not in discarded_countermeasures and obstacle_id in retained_obstacles
    }
    retained_policy_records = [
        policy for policy in hypotheses["policies"]
        if policy["id"] not in discarded_policies and policy["countermeasure_id"] in retained_countermeasures
    ]
    retained_policies = {
        policy["id"]: retained_countermeasures[policy["countermeasure_id"]]
        for policy in retained_policy_records
    }
    errors.extend(
        f"tactics.json: retained obstacle {obstacle_id} needs at least one retained countermeasure"
        for obstacle_id in sorted(retained_obstacles - set(retained_countermeasures.values()))
    )
    errors.extend(
        f"tactics.json: retained countermeasure {countermeasure_id} needs at least one retained policy"
        for countermeasure_id in sorted(
            retained_countermeasures.keys() - {policy["countermeasure_id"] for policy in retained_policy_records}
        )
    )
    errors.extend(_redundancy_errors(
        tactics.get("redundancy_resolutions", []),
        report.get("redundancy_warnings", []), retained_obstacles | retained_countermeasures.keys() | retained_policies.keys(),
    ))

    matches = {}
    if report.get("status") == "ok":
        matches = {
            match["id"]: match for match in report.get("matches", [])
            if isinstance(match, dict) and isinstance(match.get("id"), str) and match.get("within_cutoff") is True
        }

    policies_by_tactic: dict[str, set[str]] = {}
    evidence_only_tactics = set()
    known_scenarios = {scenario["id"] for scenario in scenarios} if scenarios is not None else None
    for tactic in tactics.get("tactics", []):
        tactic_id = tactic.get("id")
        if not isinstance(tactic_id, str) or not tactic_id.strip():
            errors.append("tactics.json: each proposed tactic needs an ID")
            continue
        if tactic_id in policies_by_tactic:
            errors.append(f"tactics.json: duplicate tactic ID {tactic_id}")
        if known_scenarios is not None:
            errors.extend(
                f"tactics.json: {tactic_id} harms unknown scenario {scenario_id}"
                for scenario_id in sorted({harm["scenario_id"] for harm in tactic.get("harms", [])} - known_scenarios)
            )
        policies_by_tactic[tactic_id] = set()
        origin = tactic.get("candidate_origin")
        if origin is None:
            if tactic_id in generalized:
                evidence_only_tactics.add(tactic_id)
            else:
                errors.append(f"tactics.json: {tactic_id} needs candidate_origin and satisfies_policy_ids")
            continue
        satisfied = set(tactic["satisfies_policy_ids"])
        if origin["match_type"] == "policy":
            errors.extend(_catalog_origin_errors(
                tactic_id, origin, satisfied, matches, paths,
                adr_links.get(tactic_id, {}) if tactic_id in catalog_ids else {},
            ))
        elif "policy_id" in origin and origin["policy_id"] not in satisfied:
            errors.append(f"tactics.json: {tactic_id} candidate_origin.policy_id must be one of its satisfied policies")
        policies_by_tactic[tactic_id] = satisfied & retained_policies.keys()
        errors.extend(
            f"tactics.json: {tactic_id} satisfies unknown or discarded policy {policy_id}"
            for policy_id in sorted(satisfied - retained_policies.keys())
        )
    satisfied_policies = set().union(*policies_by_tactic.values())
    errors.extend(
        f"tactics.json: retained policy {policy_id} must be satisfied by a tactic or discarded"
        for policy_id in sorted(retained_policies.keys() - satisfied_policies)
    )

    alternatives = tactics.get("alternatives", [])
    assembled = "discarded_tactics" in tactics or "discarded_alternatives" in tactics or any(
        "policy_assignments" in item or "uncovered_scenario_ids" in item for item in alternatives
    )
    retained_obstacle_scenarios = {key: obstacle_scenarios[key] for key in retained_obstacles}
    mandatory = {
        item["id"] for item in (scenarios or []) if item.get("mandatory") is True and item.get("scenario_readiness") != "blocked"
    }
    represented = {tactic_id for alternative in tactics.get("discarded_alternatives", []) for tactic_id in alternative["tactic_ids"]}
    discarded_ids, discard_errors = _recorded_discards(
        tactics.get("discarded_tactics", []), "tactic_id",
        {tactic_id for tactic_id, policies in policies_by_tactic.items() if policies},
    )
    errors.extend(discard_errors)
    represented.update(discarded_ids)
    for alternative in alternatives:
        alternative_id = alternative["id"]
        members = alternative.get("tactic_ids", [])
        for tactic_id in sorted(discarded_ids.intersection(members)):
            errors.append(f"tactics.json: {alternative_id} uses discarded tactic {tactic_id}")
        for tactic_id in sorted(evidence_only_tactics.intersection(members)):
            errors.append(f"tactics.json: {alternative_id} uses {tactic_id} without a chosen policy assignment")
        assignments, assignment_errors = _alternative_assignments(alternative, policies_by_tactic)
        errors.extend(assignment_errors)
        covered = {retained_policies[policy_id] for policy_id in assignments}
        covered_countermeasures = {paths[key]["countermeasure_id"] for key in assignments}
        if "covered_countermeasure_ids" in alternative and set(alternative["covered_countermeasure_ids"]) != covered_countermeasures:
            errors.append(f"tactics.json: {alternative_id} must record exactly its covered countermeasures in covered_countermeasure_ids")
        errors.extend(_alternative_coverage_errors(alternative, covered, retained_obstacle_scenarios, mandatory, assembled=assembled))
        represented.update(members)
        for tradeoff in alternative.get("tradeoffs", []):
            if tradeoff["origin"] == "tradeoff_point":
                if tradeoff["favored_tactic_id"] not in members:
                    errors.append(f"tactics.json: {alternative_id} cites a trade-off point for a nonmember tactic")
                continue
            removed = tradeoff["removed_tactic_id"]
            if (tradeoff["origin"] == "tactic_discard") != (removed in discarded_ids):
                errors.append(f"tactics.json: {alternative_id} trade-off origin disagrees with discarded_tactics for {removed}")
            if removed in members or not policies_by_tactic.get(removed):
                errors.append(f"tactics.json: {alternative_id} has an invalid removed tactic {removed} in a trade-off")
            else:
                represented.add(removed)
    if assembled:
        errors.extend(
            f"tactics.json: candidate tactic {tactic_id} is missing from alternatives, discards, and trade-offs"
            for tactic_id, assigned in sorted(policies_by_tactic.items()) if assigned and tactic_id not in represented
        )
    return errors
