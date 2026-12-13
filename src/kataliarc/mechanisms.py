"""Validate Toulmin's obstacles, mechanisms, and chosen tactics."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

_SCHEMAS = Path(__file__).resolve().parent / "resources" / "schemas"


def _schema_errors(data: object, schema: dict, filename: str) -> list[str]:
    return [
        f"{filename}{error.json_path[1:]}: {error.message}"
        for error in Draft202012Validator(schema).iter_errors(data)
    ]


def validate_mechanisms(data: object, scenarios: list[dict], settings: dict) -> list[str]:
    schema = json.loads((_SCHEMAS / "mechanisms.schema.json").read_text(encoding="utf-8"))
    errors = _schema_errors(data, schema, "mechanisms.json")
    if errors:
        return errors

    readiness = {scenario["id"]: scenario["scenario_readiness"] for scenario in scenarios}
    obstacles, mechanisms = data["obstacles"], data["mechanisms"]
    obstacle_ids = {obstacle["id"] for obstacle in obstacles}
    for kind, hypotheses in (("obstacle", obstacles), ("mechanism", mechanisms)):
        errors.extend(
            f"mechanisms.json: duplicate {kind} ID {hypothesis_id}"
            for hypothesis_id, count in Counter(item["id"] for item in hypotheses).items() if count > 1
        )

    for obstacle in obstacles:
        obstacle_id, scenario_id = obstacle["id"], obstacle["scenario_id"]
        if scenario_id not in readiness:
            errors.append(f"mechanisms.json: {obstacle_id} references unknown scenario {scenario_id}")
        elif readiness[scenario_id] == "blocked":
            errors.append(f"mechanisms.json: {obstacle_id} references blocked scenario {scenario_id}")
    for mechanism in mechanisms:
        if mechanism["obstacle_id"] not in obstacle_ids:
            errors.append(f"mechanisms.json: {mechanism['id']} references unknown obstacle {mechanism['obstacle_id']}")

    obstacles_per_scenario = Counter(item["scenario_id"] for item in obstacles)
    mechanisms_per_obstacle = Counter(item["obstacle_id"] for item in mechanisms)
    for kind, parents, counts, maximum in (
        ("obstacles", (sid for sid, status in readiness.items() if status != "blocked"),
         obstacles_per_scenario, settings["obstacle_max_per_scenario"]),
        ("mechanisms", sorted(obstacle_ids), mechanisms_per_obstacle, settings["mechanism_max_per_obstacle"]),
    ):
        errors.extend(
            f"mechanisms.json: {parent} requires 1 to {maximum} {kind}, found {counts[parent]}"
            for parent in parents if not 1 <= counts[parent] <= maximum
        )
    return errors


def mechanisms_sha256(hypotheses: dict) -> str:
    data = {key: hypotheses[key] for key in ("obstacles", "mechanisms")}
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
            errors.append("mechanism-matches.json: a redundancy warning requires two distinct IDs")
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
    tactic_id: str, match_ids: list[str], realized: set[str], matches: dict, mechanism_obstacles: dict[str, str],
) -> list[str]:
    matched_mechanisms = set()
    errors = []
    for match_id in match_ids:
        match = matches.get(match_id)
        mechanism_id = match.get("mechanism_id") if match else None
        if (
            not isinstance(mechanism_id, str) or mechanism_id not in mechanism_obstacles
            or match.get("tactic_id") != tactic_id
            or match.get("obstacle_id") != mechanism_obstacles[mechanism_id]
        ):
            errors.append(f"tactics.json: {tactic_id} has no current match {match_id}; rerun Toulmin match if needed")
        else:
            matched_mechanisms.add(mechanism_id)
    errors.extend(
        f"tactics.json: {tactic_id} has no current within-cutoff match for realized mechanism {mechanism_id}"
        for mechanism_id in sorted(realized - matched_mechanisms)
    )
    return errors


def validate_mechanism_coverage(tactics: dict, hypotheses: dict, report: dict) -> list[str]:
    schema = json.loads((_SCHEMAS / "tactics.schema.json").read_text(encoding="utf-8"))
    # The CLI already validates scenario arguments and the other tactics.json sections.
    coverage_schema = {
        **{key: schema[key] for key in ("type", "$defs", "if", "then")},
        "properties": {
            key: schema["properties"][key] for key in (
                "tactics", "alternatives", "discarded_mechanisms", "discarded_obstacles", "redundancy_resolutions",
            )
        },
    }
    errors = _schema_errors(tactics, coverage_schema, "tactics.json")
    if errors:
        return errors

    if report and report.get("mechanisms_sha256") != mechanisms_sha256(hypotheses):
        return ["mechanism-matches.json: hypotheses changed; rerun Toulmin match to get current matches and redundancy warnings"]

    obstacle_ids = {obstacle["id"] for obstacle in hypotheses["obstacles"]}
    mechanism_obstacles = {mechanism["id"]: mechanism["obstacle_id"] for mechanism in hypotheses["mechanisms"]}
    discarded_obstacles, obstacle_errors = _recorded_discards(
        tactics.get("discarded_obstacles", []), "obstacle_id", obstacle_ids,
    )
    discarded_mechanisms, mechanism_errors = _recorded_discards(
        tactics.get("discarded_mechanisms", []), "mechanism_id", set(mechanism_obstacles),
    )
    errors.extend(obstacle_errors + mechanism_errors)
    retained_obstacles = obstacle_ids - discarded_obstacles
    retained_mechanisms = {
        mid: obstacle_id for mid, obstacle_id in mechanism_obstacles.items()
        if mid not in discarded_mechanisms and obstacle_id in retained_obstacles
    }
    errors.extend(
        f"tactics.json: retained obstacle {obstacle_id} needs at least one retained mechanism"
        for obstacle_id in sorted(retained_obstacles - set(retained_mechanisms.values()))
    )
    errors.extend(_redundancy_errors(
        tactics.get("redundancy_resolutions", []),
        report.get("redundancy_warnings", []), retained_obstacles | retained_mechanisms.keys(),
    ))

    matches = {}
    if report.get("status") == "ok":
        matches = {
            match["id"]: match for match in report.get("matches", [])
            if isinstance(match, dict) and isinstance(match.get("id"), str) and match.get("within_cutoff") is True
        }

    obstacles_by_tactic: dict[str, set[str]] = {}
    realized_by: dict[str, str] = {}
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
            errors.append(f"tactics.json: {tactic_id} needs candidate_origin and realizes_mechanism_ids")
            continue
        realized = set(tactic["realizes_mechanism_ids"])
        if origin["match_type"] == "mechanism":
            errors.extend(_catalog_origin_errors(
                tactic_id, origin["mechanism_match_ids"], realized, matches, mechanism_obstacles,
            ))
        elif "mechanism_id" in origin and origin["mechanism_id"] not in realized:
            errors.append(f"tactics.json: {tactic_id} candidate_origin.mechanism_id must be one of its realized mechanisms")
        for mechanism_id in sorted(realized):
            if mechanism_id not in retained_mechanisms:
                errors.append(f"tactics.json: {tactic_id} realizes unknown or discarded mechanism {mechanism_id}")
                continue
            chosen = realized_by.setdefault(mechanism_id, tactic_id)
            if chosen != tactic_id:
                errors.append(f"tactics.json: {mechanism_id} is claimed by both {chosen} and {tactic_id}")
            obstacles_by_tactic[tactic_id].add(retained_mechanisms[mechanism_id])
    errors.extend(
        f"tactics.json: retained mechanism {mechanism_id} must be realized by a tactic or discarded"
        for mechanism_id in sorted(retained_mechanisms.keys() - realized_by.keys())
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
