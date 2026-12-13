"""Validate Toulmin's mechanism hypotheses and their use in alternatives."""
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


def validate_mechanisms(data: object, scenarios: list[dict], maximum: int) -> list[str]:
    schema = json.loads((_SCHEMAS / "mechanisms.schema.json").read_text(encoding="utf-8"))
    errors = _schema_errors(data, schema, "mechanisms.json")
    if errors:
        return errors

    readiness = {scenario["id"]: scenario["scenario_readiness"] for scenario in scenarios}
    counts: Counter[str] = Counter()
    seen = set()
    for mechanism in data["mechanisms"]:
        mechanism_id, scenario_id = mechanism["id"], mechanism["scenario_id"]
        if mechanism_id in seen:
            errors.append(f"mechanisms.json: duplicate mechanism ID {mechanism_id}")
        seen.add(mechanism_id)
        if scenario_id not in readiness:
            errors.append(f"mechanisms.json: {mechanism_id} references unknown scenario {scenario_id}")
        elif readiness[scenario_id] == "blocked":
            errors.append(f"mechanisms.json: {mechanism_id} references blocked scenario {scenario_id}")
        else:
            counts[scenario_id] += 1
    for scenario_id, status in readiness.items():
        if status != "blocked" and not 1 <= counts[scenario_id] <= maximum:
            errors.append(
                f"mechanisms.json: {scenario_id} requires 1 to {maximum} mechanisms, found {counts[scenario_id]}"
            )
    return errors


def mechanisms_sha256(mechanisms: list[dict]) -> str:
    encoded = json.dumps(mechanisms, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_mechanism_coverage(tactics: dict, mechanisms: list[dict], report: dict) -> list[str]:
    schema = json.loads((_SCHEMAS / "tactics.schema.json").read_text(encoding="utf-8"))
    # The CLI already validates scenario arguments and the other tactics.json sections.
    coverage_schema = {
        **{key: schema[key] for key in ("type", "$defs", "if", "then")},
        "properties": {
            key: schema["properties"][key] for key in ("tactics", "alternatives", "discarded_mechanisms")
        },
    }
    errors = _schema_errors(tactics, coverage_schema, "tactics.json")
    if errors:
        return errors

    mechanism_ids = {mechanism["id"] for mechanism in mechanisms}
    discarded = set()
    for item in tactics.get("discarded_mechanisms", []):
        mechanism_id = item["mechanism_id"]
        if mechanism_id not in mechanism_ids:
            errors.append(f"tactics.json: unknown discarded mechanism {mechanism_id}")
        if mechanism_id in discarded:
            errors.append(f"tactics.json: duplicate discarded mechanism {mechanism_id}")
        discarded.add(mechanism_id)
    retained = mechanism_ids - discarded

    matches = {}
    if report.get("status") == "ok" and report.get("mechanisms_sha256") == mechanisms_sha256(mechanisms):
        matches = {
            match["id"]: match for match in report.get("matches", [])
            if isinstance(match, dict) and isinstance(match.get("id"), str) and match.get("within_cutoff") is True
        }

    served_by_tactic: dict[str, set[str]] = {}
    for tactic in tactics.get("tactics", []):
        tactic_id = tactic.get("id")
        if not isinstance(tactic_id, str) or not tactic_id.strip():
            errors.append("tactics.json: each proposed tactic needs an ID")
            continue
        if tactic_id in served_by_tactic:
            errors.append(f"tactics.json: duplicate tactic ID {tactic_id}")
        served = served_by_tactic.setdefault(tactic_id, set())
        origin = tactic.get("candidate_origin")
        if origin is None:
            errors.append(f"tactics.json: {tactic_id} needs candidate_origin")
            continue
        if origin["match_type"] == "derived":
            served.add(origin["mechanism_id"])
        else:
            for match_id in origin["mechanism_match_ids"]:
                match = matches.get(match_id)
                if not match or match.get("tactic_id") != tactic_id or not isinstance(match.get("mechanism_id"), str):
                    errors.append(f"tactics.json: {tactic_id} has no current match {match_id}; rerun Toulmin match if needed")
                else:
                    served.add(match["mechanism_id"])
        if served - retained:
            errors.append(f"tactics.json: {tactic_id} references unknown or discarded mechanisms: {', '.join(sorted(served - retained))}")

    for alternative in tactics.get("alternatives", []):
        alternative_id = alternative["id"]
        if "covered_mechanism_ids" not in alternative:
            errors.append(f"tactics.json: {alternative_id} needs covered_mechanism_ids")
        declared = set(alternative.get("covered_mechanism_ids", []))
        if retained - declared:
            errors.append(f"tactics.json: {alternative_id} is missing mechanisms: {', '.join(sorted(retained - declared))}")
        if declared - retained:
            errors.append(f"tactics.json: {alternative_id} lists unknown or discarded mechanisms: {', '.join(sorted(declared - retained))}")
        covered = set().union(*(served_by_tactic.get(tactic_id, set()) for tactic_id in alternative.get("tactic_ids", [])))
        if declared - covered:
            errors.append(f"tactics.json: {alternative_id} lists mechanisms without a member tactic: {', '.join(sorted(declared - covered))}")
    return errors
