"""Select critical questions, validate answers, and consolidate their results."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from functools import lru_cache
from itertools import combinations
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator

from .models import blocked_scenarios, source_records


_RESOURCES = Path(__file__).resolve().parent / "resources"
SCHEMES_VERSION = "kataliarc-walton-schemes-v2"
_SCHEME_RULES = {
    "tactic": ("S1", "always", 2),
    "cause_to_effect": ("S2", "always", 3),
    "expert_opinion": ("S3", "backing_cites_heu", 6),
    "analogy": ("S4", "backing_cites_exp_or_retained_adr", 3),
    "compensation": ("S5", "alternative_has_tradeoff", 4),
}
DECISION_RULES = {
    "NO_CUMPLE": ("DESCARTAR", "R1"),
    "INCIERTO": ("POSPONER", "R2"),
    "REQUIERE_AJUSTE": ("MODIFICAR", "R3"),
    "CUMPLE": ("MANTENER", "R4"),
}
_VALUE_RANK = {value: rank for rank, value in enumerate(DECISION_RULES)}
_ANSWER_VALUES = {
    "DEFEATED": "NO_CUMPLE", "OPEN": "INCIERTO", "MITIGATED": "REQUIERE_AJUSTE", "SATISFIED": "CUMPLE",
}


def _worst(values: Iterable[str]) -> str:
    return min(values, key=_VALUE_RANK.__getitem__, default="INCIERTO")


def argument_value(answers: list[dict]) -> str:
    return _worst(_ANSWER_VALUES[answer["result"]] for answer in answers)


@lru_cache(maxsize=2)
def _validator(name: str) -> Draft202012Validator:
    schema = json.loads((_RESOURCES / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def _schema_errors(name: str, data: object) -> list[str]:
    return [f"{name}.json{error.json_path[1:]}: {error.message}" for error in _validator(name).iter_errors(data)]


def validate_schemes(catalog: dict) -> list[str]:
    errors = _schema_errors("walton-schemes", catalog)
    if errors:
        return errors
    scheme_ids = [item["id"] for item in catalog["schemes"]]
    if set(scheme_ids) != _SCHEME_RULES.keys() or len(scheme_ids) != len(set(scheme_ids)):
        errors.append("walton-schemes.json: expected each of the five scheme IDs exactly once")
    for scheme in catalog["schemes"]:
        scheme_id = scheme["id"]
        rule_id, condition, count = _SCHEME_RULES[scheme_id]
        if (scheme["rule_id"], scheme["when"]) != (rule_id, condition):
            errors.append(f"walton-schemes.json: {scheme_id} requires rule {rule_id} and condition {condition}")
        cq_ids = sorted(item["id"] for item in scheme["critical_questions"])
        if cq_ids != [f"CQ{number}" for number in range(1, count + 1)]:
            errors.append(f"walton-schemes.json: {scheme_id} requires CQ1 through CQ{count} exactly once")
    return errors


def load_schemes(artifacts_dir: Path | None = None) -> dict:
    directory = _RESOURCES if artifacts_dir is None else artifacts_dir
    path = directory / "metamodel" / "walton-schemes.json"
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"Could not load {path}. Run kataliarc update to install Walton's schemes.") from exc
    errors = validate_schemes(catalog)
    if errors:
        raise ValueError("\n".join(errors))
    return catalog


def _ids(rows: Iterable, key: str = "id") -> set[str]:
    if not isinstance(rows, Iterable):
        return set()
    return {row[key] for row in rows if isinstance(row, dict) and isinstance(row.get(key), str)}


def _read_artifact(directory: Path | None, filename: str) -> dict:
    if directory is None:
        return {}
    path = directory / filename
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def evidence_ids(context: dict, tactics: dict, artifacts_dir: Path | None = None) -> set[str]:
    """Resolve exact references against records saved outside the assessment itself."""
    found = _ids(record for _, record in source_records(context))
    found.update(_ids(context.get("quality_scenarios", [])))
    references = context.get("references", [])
    if isinstance(references, list):
        found.update(_ids(references))
        found.update(item for item in references if isinstance(item, str) and item.strip())
    for name in ("tactics", "tactic_interactions", "alternatives"):
        found.update(_ids(tactics.get(name, [])))
    for alternative in tactics.get("alternatives", []):
        if isinstance(alternative, dict) and isinstance(alternative.get("tradeoffs"), list):
            found.update(_ids(alternative["tradeoffs"]))
    if artifacts_dir is None:
        return found

    policies = _read_artifact(artifacts_dir, "policies.json")
    for name in ("obstacles", "countermeasures", "policies"):
        found.update(_ids(policies.get(name, [])))
    prepared = _read_artifact(artifacts_dir, "toulmin-input.json")
    repository = prepared.get("repository")
    if isinstance(repository, dict):
        found.update(_ids(repository.get("findings", [])))
    matches = _read_artifact(artifacts_dir, "policy-matches.json")
    found.update(_ids(item for item in matches.get("matches", []) if isinstance(item, dict) and item.get("within_cutoff") is True))
    found.update(item for item in matches.get("catalog_tactic_ids", []) if isinstance(item, str))
    for report in (matches, prepared):
        rag = report.get("rag", {})
        if isinstance(rag, dict):
            found.update(_ids(rag.get("results", []), "evidence_id"))
    for path in sorted((artifacts_dir / "decisions").glob("ADR-*.json")):
        record = _read_artifact(artifacts_dir, f"decisions/{path.name}")
        if record.get("status") == "ACCEPTED" and record.get("adr_id") == path.stem:
            found.add(path.stem)
    notes = artifacts_dir / "tactics.md"
    if notes.is_file():
        found.update(re.findall(
            r"^[ \t]*(?:#{1,6}[ \t]+|[-*][ \t]+)?[`*]*(?:(?:ProjectExperience|ExpertHeuristic)[ \t(]+)?(EXP-\d{2,}|HEU-\d{2,})\b",
            notes.read_text(encoding="utf-8"), re.MULTILINE,
        ))
    return found


def _applicable_arguments(tactics: dict, alternatives: dict, scenario_ids: set[str]) -> tuple[dict, list[str]]:
    expected = defaultdict(dict)
    errors = []
    seen = set()
    for index, argument in enumerate(tactics.get("scenario_arguments", [])):
        location = f"scenario_arguments[{index}]"
        if not isinstance(argument, dict):
            errors.append(f"tactics.json: {location} must be an object")
            continue
        ref = argument.get("id", location)
        if not isinstance(ref, str) or not ref.strip() or ref in seen:
            errors.append(f"tactics.json: {location} requires a distinct argument ID")
            continue
        seen.add(ref)
        scenario = argument.get("scenario_id")
        if not isinstance(scenario, str) or scenario not in scenario_ids:
            errors.append(f"tactics.json: {ref} references an unknown scenario")
            continue
        if "alternative_id" in argument:
            alternative_id = argument["alternative_id"]
            if not isinstance(alternative_id, str) or alternative_id not in alternatives:
                errors.append(f"tactics.json: {ref} references an unknown alternative")
            else:
                expected[alternative_id, scenario][ref] = argument
            continue
        tactic_id = argument.get("tactic_id")
        if not isinstance(tactic_id, str) or not tactic_id:
            errors.append(f"tactics.json: {ref} needs a tactic_id or alternative_id")
            continue
        for alternative_id, alternative in alternatives.items():
            if tactic_id in alternative.get("tactic_ids", []):
                expected[alternative_id, scenario][ref] = argument
    return expected, errors


def _question_plan(context: dict, tactics: dict, artifacts_dir: Path | None) -> tuple[dict, list[str], dict]:
    if not isinstance(context, dict) or not isinstance(tactics, dict):
        raise ValueError("Walton requires object artifacts for context and tactics")
    for artifact_name, artifact, keys in (
        ("context", context, ("quality_scenarios",)),
        ("tactics", tactics, ("alternatives", "scenario_arguments", "tactics")),
    ):
        if any(not isinstance(artifact.get(key, []), list) for key in keys):
            raise ValueError(f"{artifact_name}.json: expected arrays for {', '.join(keys)}")
    alternatives = {
        item["id"]: item for item in tactics.get("alternatives", [])
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
    }
    if len(alternatives) != len(tactics.get("alternatives", [])):
        raise ValueError("tactics.json: alternatives require distinct IDs")
    tactic_ids = _ids(tactics.get("tactics", []))
    for alternative_id, alternative in alternatives.items():
        members = alternative.get("tactic_ids", [])
        if not isinstance(members, list) or not all(isinstance(member, str) for member in members):
            raise ValueError(f"tactics.json: {alternative_id} tactic_ids must be an array of tactic IDs")
        if set(members) - tactic_ids:
            raise ValueError(f"tactics.json: {alternative_id} references unknown tactic IDs")
    scenario_ids = _ids(context.get("quality_scenarios", []))
    if len(scenario_ids) != len(context.get("quality_scenarios", [])) or "" in scenario_ids:
        raise ValueError("context.json: quality scenarios require distinct, nonempty IDs")
    eligible = scenario_ids - blocked_scenarios(context).keys()
    applicable, errors = _applicable_arguments(tactics, alternatives, scenario_ids)
    if errors:
        raise ValueError("\n".join(errors))

    catalog = sorted(load_schemes(artifacts_dir)["schemes"], key=lambda scheme: scheme["rule_id"])
    adr_matches = _read_artifact(artifacts_dir, "policy-matches.json").get("adr_matches", [])
    if not isinstance(adr_matches, list):
        raise ValueError("policy-matches.json: adr_matches must be an array")
    retained = [row for row in adr_matches if isinstance(row, dict) and row.get("within_cutoff") is True]
    retained_ids = (_ids(retained) | _ids(retained, "evidence_id")) - {""}
    adr_citations = "|".join(re.escape(ref) for ref in sorted(retained_ids))
    adr_pattern = re.compile(rf"(?<![\w-])(?:{adr_citations})(?![\w-])") if adr_citations else None

    selections = {}
    for (alternative_id, scenario_id), arguments in sorted(applicable.items()):
        if scenario_id not in eligible:
            continue
        records = {}
        selections[alternative_id, scenario_id] = records
        tradeoffs = alternatives[alternative_id].get("tradeoffs")
        # S5 also applies when T2 removed the tactic and T3 recorded its cost on the alternative.
        has_tradeoff = isinstance(tradeoffs, list) and bool(tradeoffs)
        for argument_ref, argument in sorted(arguments.items()):
            backing = json.dumps(argument.get("backing", []), ensure_ascii=False)
            conditions = {
                "always": True,
                "backing_cites_heu": bool(re.search(r"(?<![\w-])HEU-\d{2,}(?![\w-])", backing)),
                "backing_cites_exp_or_retained_adr": bool(
                    re.search(r"(?<![\w-])EXP-\d{2,}(?![\w-])", backing) or (adr_pattern and adr_pattern.search(backing))
                ),
                "alternative_has_tradeoff": has_tradeoff,
            }
            schemes = [scheme for scheme in catalog if conditions[scheme["when"]]]
            records[argument_ref] = {
                "argument_ref": argument_ref,
                "alternative_id": alternative_id,
                "scenario_id": scenario_id,
                "schemes": [scheme["id"] for scheme in schemes],
                "questions": [
                    {"scheme": scheme["id"], "cq_id": cq["id"], "question": cq["question"]}
                    for scheme in schemes for cq in sorted(scheme["critical_questions"], key=lambda cq: cq["id"])
                ],
            }
    return alternatives, sorted(eligible), selections


def build_walton_questions(context: dict, tactics: dict, *, artifacts_dir: Path | None = None) -> dict:
    """Build the ordered question list from the original argument and alternative records."""
    _, _, selections = _question_plan(context, tactics, artifacts_dir)
    return {
        "schemes_version": SCHEMES_VERSION,
        "arguments": [record for group in selections.values() for record in group.values()],
    }


def _comparison(results: list[dict], scenario_ids: list[str]) -> dict:
    survivors = [item for item in results if item["action"] != "DESCARTAR"]
    values = {
        row["alternative_id"]: {scenario["scenario_id"]: scenario["value"] for scenario in row["scenario_results"]}
        for row in survivors
    }
    tradeoffs = []
    for left, right in combinations(values, 2):
        left_better = [sid for sid in scenario_ids if _VALUE_RANK[values[left][sid]] > _VALUE_RANK[values[right][sid]]]
        right_better = [sid for sid in scenario_ids if _VALUE_RANK[values[right][sid]] > _VALUE_RANK[values[left][sid]]]
        if left_better and right_better:
            tradeoffs.append({
                "left_alternative_id": left, "right_alternative_id": right,
                "left_better_scenario_ids": left_better, "right_better_scenario_ids": right_better,
            })
    return {
        "scenarios": [{"scenario_id": sid, "alternatives": {aid: by_scenario[sid] for aid, by_scenario in values.items()}} for sid in scenario_ids],
        "tradeoffs": tradeoffs,
    }


def _consolidate(rows: dict, alternatives: dict, scenario_ids: list[str]) -> list[dict]:
    results = []
    for alternative_id, alternative in sorted(alternatives.items()):
        scenarios = []
        mitigations = []
        open_cqs = []
        for scenario_id in scenario_ids:
            arguments = []
            for argument in sorted(rows[alternative_id, scenario_id], key=lambda item: item["argument_ref"]):
                ref = argument["argument_ref"]
                arguments.append({"argument_ref": ref, "value": argument_value(argument["answers"])})
                for answer in argument["answers"]:
                    trace = {"scenario_id": scenario_id, "argument_ref": ref, "scheme": answer["scheme"]}
                    if answer["result"] == "MITIGATED":
                        mitigations.append({**trace, "cq_id": answer["cq_id"], "mitigation": answer["mitigation"]})
                    elif answer["result"] == "OPEN":
                        open_cqs.append({**trace, **answer})
            scenarios.append({"scenario_id": scenario_id, "value": _worst(item["value"] for item in arguments), "argument_results": arguments})
        value = _worst(item["value"] for item in scenarios)
        action, rule = DECISION_RULES[value]
        results.append({
            "alternative_id": alternative_id, "tactic_ids": sorted(alternative.get("tactic_ids", [])),
            "scenario_results": scenarios, "value": value, "action": action, "rule": rule,
            "mitigations": mitigations, "open_cqs": open_cqs, "tradeoffs": alternative.get("tradeoffs", []),
        })
    return results


def _checked_assessments(
    evaluation: dict, context: dict, tactics: dict, artifacts_dir: Path | None,
) -> tuple[dict, dict, dict, list[str]]:
    if isinstance(evaluation, dict) and evaluation.get("schemes_version") != SCHEMES_VERSION:
        raise ValueError("evaluation.json: run kataliarc walton evaluate to record the critical-question assessments for the installed schemes")
    if not isinstance(evaluation, dict):
        raise ValueError("evaluation.json must contain an object")
    draft = {key: value for key, value in evaluation.items() if key not in ("alternative_results", "comparison")}
    errors = _schema_errors("evaluation", draft)
    if errors:
        raise ValueError("\n".join(errors))
    alternatives, eligible, selections = _question_plan(context, tactics, artifacts_dir)
    references = evidence_ids(context, tactics, artifacts_dir)
    required_rows = {(aid, sid) for aid in alternatives for sid in eligible}
    rows = {}
    for row in draft["assessments"]:
        pair = (row["alternative_id"], row["scenario_id"])
        label = "/".join(pair)
        if pair not in required_rows:
            errors.append(f"evaluation.json: {label} references an unknown alternative or an unknown or blocked scenario")
            continue
        if pair in rows:
            errors.append(f"evaluation.json: duplicate assessment {label}")
            continue
        arguments = row["argument_assessments"]
        rows[pair] = arguments
        expected = selections.get(pair, {})
        assessed = set()
        for argument in arguments:
            ref = argument["argument_ref"]
            if ref in assessed or ref not in expected:
                errors.append(f"evaluation.json: {label} has a duplicate or inapplicable argument {ref}")
                continue
            assessed.add(ref)
            location = f"evaluation.json: {label}/{ref}"
            selection = expected[ref]
            if argument["schemes"] != selection["schemes"]:
                errors.append(f"{location} schemes must match the selection: {', '.join(selection['schemes'])}")
            required = [f"{cq['scheme']}/{cq['cq_id']}" for cq in selection["questions"]]
            answered = []
            for answer in argument["answers"]:
                question = f"{answer['scheme']}/{answer['cq_id']}"
                answered.append(question)
                for evidence in answer["evidence_refs"]:
                    if evidence["reference"] not in references:
                        errors.append(f"{location}/{question} references unknown evidence {evidence['reference']!r}")
            missing = set(required) - set(answered)
            extra = set(answered) - set(required)
            if missing:
                errors.append(f"{location} is missing CQ answers: {', '.join(sorted(missing))}")
            if extra:
                errors.append(f"{location} has answers outside the selected questions: {', '.join(sorted(extra))}")
            if len(answered) != len(set(answered)):
                errors.append(f"{location} has duplicate CQ answers")
            elif not missing and not extra and answered != required:
                errors.append(f"{location} CQ answers must follow the selected question order")
        if expected.keys() - assessed:
            errors.append(f"evaluation.json: {label} is missing arguments: {', '.join(sorted(expected.keys() - assessed))}")
    if required_rows - rows.keys():
        errors.append("evaluation.json: missing alternative/scenario coverage: " + ", ".join(f"{aid}/{sid}" for aid, sid in sorted(required_rows - rows.keys())))
    if errors:
        raise ValueError("\n".join(errors))
    return draft, rows, alternatives, eligible


def finalize_evaluation(evaluation: dict, context: dict, tactics: dict, *, artifacts_dir: Path | None = None) -> dict:
    """Calculate grades and comparison from complete, traceable CQ assessments."""
    draft, rows, alternatives, eligible = _checked_assessments(evaluation, context, tactics, artifacts_dir)
    results = _consolidate(rows, alternatives, eligible)
    return {**draft, "alternative_results": results, "comparison": _comparison(results, eligible)}


def validate_evaluation(evaluation: dict, context: dict, tactics: dict, *, artifacts_dir: Path | None = None) -> list[str]:
    computed_fields = ("alternative_results", "comparison")
    try:
        if isinstance(evaluation, dict) and any(key in evaluation for key in computed_fields):
            calculated = finalize_evaluation(evaluation, context, tactics, artifacts_dir=artifacts_dir)
            if any(evaluation.get(key) != calculated[key] for key in computed_fields):
                return ["evaluation.json: calculated outcomes differ from the CQ answers. Run kataliarc walton decide."]
        else:
            _checked_assessments(evaluation, context, tactics, artifacts_dir)
    except (OSError, ValueError) as exc:
        return str(exc).splitlines()
    return []
