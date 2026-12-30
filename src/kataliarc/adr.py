"""Persistent ADR proposals, explicit approvals, and local lifecycle history."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any

from .evaluation import finalize_evaluation
from .models import blocked_scenarios


ADR_STATUSES = {"PROPOSED", "UNDER_REVIEW", "ACCEPTED", "REJECTED", "SUPERSEDED"}
CHANGE_CAUSES = ("missing_information", "missing_knowledge", "search_gap", "no_feasible_solution")
INDEX_STATUSES = {"NOT_REQUESTED", "PENDING", "INDEXING", "INDEXED", "FAILED"}
REQUIRED_SECTIONS = {
    "problem_statement", "business_context_and_objectives", "quality_scenarios", "constraints",
    "selected_tactics", "alternatives_considered", "toulmin_arguments", "evaluation_method", "evidence_and_references",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _clean_id(value: str) -> str:
    value = value.strip().upper()
    if not re.fullmatch(r"ADR-[0-9]{3,}", value):
        raise ValueError("ADR ID must have the form ADR-001.")
    return value


def adr_path(root: Path, adr_id: str) -> Path:
    return root / "decisions" / f"{_clean_id(adr_id)}.json"


def markdown_path(root: Path, adr_id: str) -> Path:
    return root / "decisions" / f"{_clean_id(adr_id)}.md"


def load_adr(root: Path, adr_id: str) -> dict:
    adr_id = _clean_id(adr_id)
    path = adr_path(root, adr_id)
    value = _read(path, None)
    if not isinstance(value, dict) or value.get("adr_id") != adr_id.upper():
        raise ValueError(f"ADR not found or invalid: {adr_id}")
    return value


def list_adrs(root: Path) -> list[dict]:
    result = []
    for path in sorted((root / "decisions").glob("ADR-*.json")):
        value = _read(path, None)
        if isinstance(value, dict) and value.get("adr_id") and value.get("status") in ADR_STATUSES:
            result.append(value)
    return result


def _source(root: Path, name: str, default: Any) -> Any:
    return _read(root / name, default)


def _historical_adr_refs(root: Path, tactics: dict) -> list[dict]:
    report = _source(root, "policy-matches.json", {})
    if isinstance(report, dict) and "adr_matches" in report:
        kept = {
            (item.get("policy_id"), item.get("evidence_id")) for item in tactics.get("adr_assessments", [])
            if isinstance(item, dict) and item.get("status") == "kept"
        }
        evidence_ids = {
            item.get("evidence_id") for item in report["adr_matches"]
            if isinstance(item, dict) and item.get("within_cutoff") is True
            and (item.get("policy_id"), item.get("evidence_id")) in kept
        }
    else:
        report = _source(root, "toulmin-input.json", {})
        evidence_ids = None
    rag = report.get("rag", {}) if isinstance(report, dict) else {}
    hits = rag.get("results", []) if isinstance(rag, dict) else []
    refs = []
    for hit in hits:
        if not isinstance(hit, dict) or not isinstance(hit.get("attributes"), dict):
            continue
        attrs = hit["attributes"]
        evidence_id = hit.get("evidence_id")
        if evidence_ids is None:
            if attrs.get("origin") != "kataliarc" or attrs.get("decision_status") != "ACCEPTED":
                continue
        elif evidence_id not in evidence_ids:
            continue
        refs.append({
            "adr_id": hit.get("adr_id") or attrs.get("adr_id"),
            "adr_version": attrs.get("adr_version"),
            "source": hit.get("filename") or hit.get("file_id"),
            **({"evidence_id": evidence_id} if evidence_id else {}),
            "transfer_status": "contextual claim; validate for this project",
        })
    return refs


def compose_sections(root: Path, evaluation: dict | None = None) -> dict:
    context = _source(root, "context.json", {})
    tactics = _source(root, "tactics.json", {})
    decision = _source(root, "decision.json", {})
    if evaluation is None:
        evaluation = finalize_evaluation(
            _source(root, "evaluation.json", {}), context, tactics, artifacts_dir=root,
        )
    blocked = blocked_scenarios(context)
    utility = _source(root, "utility-tree.json", {})
    branches = {
        scenario_id: branch.get("name") for branch in utility.get("quality_attributes", [])
        for scenario_id in branch.get("scenario_ids", [])
    }
    scenario_records = []
    for scenario in context.get("quality_scenarios", []):
        scenario_id = scenario["id"]
        record = {**scenario, "utility_tree_attribute": branches.get(scenario_id)}
        if scenario_id in blocked:
            record.update(scenario_readiness="blocked", blocked_by=blocked[scenario_id]["blocked_by"])
        scenario_records.append(record)

    hypotheses = _source(root, "policies.json", {})
    alternatives = tactics.get("alternatives", [])
    selected_id = decision.get("selected_alternative_id")
    selected = next((item for item in alternatives if item["id"] == selected_id), {})
    selected_ids = set(selected.get("tactic_ids", []))
    assessments = {}
    for row in evaluation["assessments"]:
        assessments.setdefault(row["alternative_id"], []).append(row)
    results = [
        {**row, "scenario_assessments": sorted(assessments.get(row["alternative_id"], []), key=lambda record: record["scenario_id"])}
        for row in evaluation["alternative_results"]
    ]
    discarded_ids = {row["alternative_id"] for row in results if row["action"] == "DESCARTAR"}
    obstacles = hypotheses.get("obstacles", [])
    discarded = {item["obstacle_id"] for item in tactics.get("discarded_obstacles", [])}
    context_notes = root / "context.md"
    return {
        "problem_statement": [
            {
                "scenario_id": scenario["id"],
                "description": scenario.get("description"),
                "response_measure": scenario.get("response_measure"),
                "obstacles": [
                    item for item in obstacles
                    if item["scenario_id"] == scenario["id"] and item["id"] not in discarded
                ],
            }
            for scenario in scenario_records
        ],
        "business_context_and_objectives": {
            "stakeholder_context_notes": context_notes.read_text(encoding="utf-8").strip() if context_notes.is_file() else "",
            "architectural_context": context.get("architectural_context", {}),
            "business_needs": context.get("business_needs", []),
            "business_goals": context.get("business_goals", []),
            "business_requirements": context.get("business_requirements", []),
            "references": context.get("references", []),
        },
        "quality_scenarios": scenario_records,
        "constraints": context.get("constraints", []),
        "selected_alternative_id": selected.get("id"),
        "selected_tactics": [item for item in tactics.get("tactics", []) if item["id"] in selected_ids],
        "alternatives_considered": {
            "all": alternatives,
            "discarded": [item for item in alternatives if item["id"] in discarded_ids],
            "discarded_tactics": tactics.get("discarded_tactics", []),
            "discarded_during_assembly": tactics.get("discarded_alternatives", []),
        },
        **({"blocked_scenarios": list(blocked.values())} if blocked else {}),
        "toulmin_arguments": tactics.get("scenario_arguments", []),
        "alternative_results": results,
        "comparison": evaluation["comparison"],
        "evaluation_method": {
            "kind": "critical_question_schemes",
            "schemes_version": evaluation["schemes_version"],
            **{key: evaluation[key] for key in ("skill_version", "model_version") if key in evaluation},
            "source": ".kataliarc/evaluation.json",
        },
        "evidence_and_references": {
            **({"design_hypotheses": {
                name: hypotheses.get(name, []) for name in ("obstacles", "countermeasures", "policies")
            }} if hypotheses else {}),
            "tactic_catalog_refs": [ref for tactic in tactics.get("tactics", []) for ref in tactic.get("source_refs", [])],
            "historical_adr_refs": _historical_adr_refs(root, tactics),
            "project_refs": context.get("references", []),
        },
    }


def _render_value(value: Any) -> str:
    if value in (None, "", [], {}):
        return "Not recorded."
    if isinstance(value, str):
        return value
    return "```json\n" + json.dumps(value, ensure_ascii=False, indent=2) + "\n```"


def render_markdown(record: dict) -> str:
    version = record["current_version"]
    sections = version["sections"]
    headings = {
        "problem_statement": "Problem statement",
        "architectural_problem": "Architectural problem",
        "business_context_and_objectives": "Business context and objectives",
        "quality_scenarios": "Quality scenarios and utility-tree grouping",
        "constraints": "Constraints",
        "selected_alternative_id": "Alternative selected by the decision maker",
        "selected_tactics": "Selected tactics",
        "alternatives_considered": "Alternatives considered and discarded",
        "blocked_scenarios": "Blocked scenarios and critical information",
        "toulmin_arguments": "Toulmin arguments",
        "alternative_results": "Scheme answers, values, actions, mitigations and open questions",
        "comparison": "Scenario comparison and trade-offs",
        "evaluation_method": "Evaluation method",
        "evidence_and_references": "Evidence and references",
    }
    approvals = [item for item in record.get("approval_history", []) if item.get("version") == version["version"]]
    approval = _render_value(approvals[-1]) if approvals else "No approval recorded for this version."
    lines = [f"# {record['adr_id']}: {version['title']}", "", f"- Status: **{record['status']}**", f"- Version: {version['version']}", f"- Proposed at: {version['created_at']}", f"- Approval: {approval}", ""]
    for key, value in sections.items():
        heading = headings.get(key, key.replace("_", " ").capitalize())
        lines.extend((f"## {heading}", "", _render_value(value), ""))
    lines.extend(("## Approval record", "", _render_value(record.get("approval_history", [])), "", "## Indexing", "", _render_value(record.get("indexing", {})), ""))
    return "\n".join(lines)


def _save(root: Path, record: dict) -> None:
    _write(adr_path(root, record["adr_id"]), record)
    markdown_path(root, record["adr_id"]).write_text(render_markdown(record), encoding="utf-8")


def _event(record: dict, status: str, actor: str, note: str = "", **extra: Any) -> None:
    record.setdefault("history", []).append({"status": status, "at": utc_now(), "actor": actor, "note": note, **extra})
    record["status"] = status
    record["updated_at"] = utc_now()


def _pending_review(records: list[dict]) -> dict | None:
    """Route feedback to the same proposal that the next revision will update."""
    return next((item for item in reversed(records) if item["status"] == "UNDER_REVIEW"), None)


def pending_change_request(root: Path) -> dict | None:
    record = _pending_review(list_adrs(root))
    if record is None:
        return None
    for event in reversed(record["history"]):
        if event["status"] == "UNDER_REVIEW":
            return {
                "adr_id": record["adr_id"],
                "version": event["version"],
                "note": event["note"],
                "cause": event.get("cause"),
            }
    return None


def repeated_change_cause(record: dict) -> bool:
    causes = [event.get("cause") for event in record["history"] if event["status"] == "UNDER_REVIEW"]
    return len(causes) >= 2 and causes[-1] is not None and causes[-1] == causes[-2]


def create_proposals(root: Path, evaluation: dict | None = None) -> list[dict]:
    """Propose one ADR for the evaluated alternatives while preserving approved versions."""
    sections = compose_sections(root, evaluation)
    existing = list_adrs(root)
    pending = _pending_review(existing)
    if pending is None:
        for record in reversed(existing):
            if record["status"] in {"PROPOSED", "ACCEPTED"} and record["current_version"]["sections"] == sections:
                return [record]
    sources = [
        "context.md", "context.json", "utility-tree.json", "tactics.json", "evaluation.json",
        "metamodel/walton-schemes.json", "decision.json", "toulmin-input.json", "policies.json", "policy-matches.json",
    ]
    version = {"created_at": utc_now(), "sections": sections, "source_artifacts": [name for name in sources if (root / name).is_file()]}
    if pending is not None:
        record = pending
        version.update(
            version=max(item["version"] for item in record["versions"]) + 1,
            title=record["current_version"]["title"],
        )
        record["versions"].append(version)
        record["current_version"] = version
        record["approval_history"] = []
        _event(record, "PROPOSED", "kataliarc", "Revision recorded from the critical-question evaluation", version=version["version"])
    else:
        number = max((int(item["adr_id"].split("-")[1]) for item in existing), default=0) + 1
        version.update(version=1, title="Architectural alternatives")
        record = {
            "adr_id": f"ADR-{number:03d}", "project_id": _source(root, "config.json", {}).get("project_id", "unknown"),
            "origin": "kataliarc", "created_at": version["created_at"], "current_version": version, "versions": [version],
            "approval_history": [],
        }
        _event(record, "PROPOSED", "kataliarc", "ADR proposal recorded from the critical-question evaluation")
    record["indexing"] = {"status": "NOT_REQUESTED", "attempts": [], "history": [], "remote_resources": []}
    _save(root, record)
    return [record]


def transition(
    root: Path, adr_id: str, action: str, *, actor: str = "local-user", note: str = "",
    cause: str | None = None, supersedes: str | None = None,
) -> dict:
    if cause is not None and (action != "request-changes" or cause not in CHANGE_CAUSES):
        raise ValueError("Use --cause with --request-changes and choose one of: " + ", ".join(CHANGE_CAUSES))
    record = load_adr(root, adr_id)
    status = record["status"]
    if action == "accept":
        if status not in {"PROPOSED", "UNDER_REVIEW"}:
            raise ValueError(f"Cannot accept an ADR in {status} state.")
        sections = record["current_version"].get("sections", {})
        if sections.get("recommendation_status") == "indeterminado" and sections.get("blocked_scenarios"):
            raise ValueError("Confirm the pending critical information and revise the ADR before acceptance.")
        version = record["current_version"]["version"]
        accepted_at = utc_now()
        record["approval_history"].append({"action": "ACCEPTED", "actor": actor, "version": version, "at": accepted_at, "note": note})
        _event(record, "ACCEPTED", actor, note, version=version)
        record["indexing"] = {"status": "PENDING", "attempts": record.get("indexing", {}).get("attempts", []), "history": record.get("indexing", {}).get("history", []) + [{"status": "PENDING", "at": accepted_at, "detail": "Explicit user approval requested indexing."}], "remote_resources": record.get("indexing", {}).get("remote_resources", []), "accepted_at": accepted_at}
        if supersedes:
            old = load_adr(root, supersedes)
            if old["status"] != "ACCEPTED":
                raise ValueError("Only an accepted ADR can be superseded.")
            _event(old, "SUPERSEDED", actor, f"Superseded by {record['adr_id']}.", superseded_by=record["adr_id"])
            _save(root, old)
            record["supersedes"] = old["adr_id"]
    elif action == "reject":
        if status not in {"PROPOSED", "UNDER_REVIEW"}:
            raise ValueError(f"Cannot reject an ADR in {status} state.")
        record["approval_history"].append({"action": "REJECTED", "actor": actor, "version": record["current_version"]["version"], "at": utc_now(), "note": note})
        _event(record, "REJECTED", actor, note, version=record["current_version"]["version"])
    elif action == "request-changes":
        if status not in {"PROPOSED", "UNDER_REVIEW"}:
            raise ValueError(f"Cannot request changes for an ADR in {status} state.")
        if not note.strip():
            raise ValueError("Provide feedback with --note when requesting changes.")
        _event(record, "UNDER_REVIEW", actor, note, version=record["current_version"]["version"], cause=cause)
    elif action == "supersede":
        if status != "ACCEPTED":
            raise ValueError("Only an accepted ADR can be superseded.")
        _event(record, "SUPERSEDED", actor, note)
    else:
        raise ValueError(f"Unsupported ADR action: {action}")
    _save(root, record)
    return record


def update_indexing(root: Path, adr_id: str, status: str, *, detail: str = "", remote: dict | None = None, file_id: str | None = None) -> dict:
    if status not in INDEX_STATUSES:
        raise ValueError(f"Invalid indexing status: {status}")
    record = load_adr(root, adr_id)
    if record.get("status") not in {"ACCEPTED", "SUPERSEDED"}:
        raise ValueError("Only accepted ADRs can have an indexing operation.")
    indexing = record.setdefault("indexing", {})
    indexing["status"] = status
    indexing["updated_at"] = utc_now()
    indexing.setdefault("history", []).append({"status": status, "at": indexing["updated_at"], "detail": detail})
    if file_id:
        indexing["file_id"] = file_id
    if detail:
        indexing["last_error"] = detail if status == "FAILED" else None
    if remote:
        indexing.setdefault("remote_resources", [])
        stable = remote.get("index_key")
        if not any(item.get("index_key") == stable for item in indexing["remote_resources"]):
            indexing["remote_resources"].append(remote)
    if status in {"INDEXING", "FAILED"}:
        indexing.setdefault("attempts", []).append({"status": status, "at": utc_now(), "detail": detail})
    _save(root, record)
    return record


def validate_record(record: dict) -> None:
    required = {"adr_id", "project_id", "origin", "status", "current_version", "versions", "history", "approval_history", "indexing"}
    missing = required - record.keys()
    if missing:
        raise ValueError("ADR JSON missing fields: " + ", ".join(sorted(missing)))
    if record["status"] not in ADR_STATUSES:
        raise ValueError("Invalid ADR lifecycle status.")
    if record["origin"] != "kataliarc" or not isinstance(record["project_id"], str) or not record["project_id"]:
        raise ValueError("ADR origin or project_id is invalid.")
    if not isinstance(record["current_version"], dict) or not isinstance(record["current_version"].get("sections"), dict):
        raise ValueError("ADR current_version must contain structured sections.")
    current = record["current_version"]
    if not isinstance(current.get("version"), int) or not isinstance(current.get("title"), str) or not isinstance(current.get("created_at"), str):
        raise ValueError("ADR current_version is missing version metadata.")
    sections = current["sections"]
    required_sections = REQUIRED_SECTIONS
    if "architectural_problem" in sections:
        required_sections = required_sections - {"problem_statement"}
    method = sections.get("evaluation_method", {})
    if not isinstance(method, dict):
        raise ValueError("ADR evaluation_method must contain an object.")
    if method.get("kind") == "critical_question_schemes":
        required_sections = required_sections | {"alternative_results", "comparison"}
    missing_sections = required_sections - sections.keys()
    if missing_sections:
        raise ValueError("ADR sections missing: " + ", ".join(sorted(missing_sections)))
    if record["indexing"].get("status") not in INDEX_STATUSES or not isinstance(record["indexing"].get("history", []), list):
        raise ValueError("Invalid ADR indexing status.")
    if record["status"] in {"ACCEPTED", "SUPERSEDED"} and not any(
        event.get("action") == "ACCEPTED" and event.get("version") == record["current_version"].get("version")
        for event in record.get("approval_history", [])
    ):
        raise ValueError("Accepted ADR version has no matching explicit approval record.")


def approval_history(root: Path, adr_id: str) -> list[dict]:
    return load_adr(root, adr_id).get("history", [])


def index_document_text(record: dict) -> str:
    """Build a retrieval projection while retaining the complete local ADR as source of truth."""
    return render_markdown(record)


def metadata_for(record: dict, project_id: str) -> dict:
    version = record["current_version"]
    sections = version["sections"]
    scenario_ids = [str(item.get("id")) for item in sections.get("quality_scenarios", []) if isinstance(item, dict) and item.get("id")]
    tactic_ids = [str(item.get("id")) for item in sections.get("selected_tactics", []) if isinstance(item, dict) and item.get("id")]
    evaluation = sections.get("evaluation_method", {})
    metadata = {
        "adr_id": record["adr_id"],
        "adr_version": version["version"],
        "project_id": project_id,
        "source_type": "kataliarc_accepted_adr",
        "decision_status": record["status"],
        "accepted_at": record.get("indexing", {}).get("accepted_at", ""),
        "quality_scenario_ids": json.dumps(scenario_ids, ensure_ascii=False, separators=(",", ":")),
        "tactic_ids": json.dumps(tactic_ids, ensure_ascii=False, separators=(",", ":")),
        **{key: evaluation[key] for key in ("schemes_version", "rubric_version") if key in evaluation},
        "origin": "kataliarc",
        "index_key": index_key(project_id, record["adr_id"], version["version"]),
    }
    for key, value in metadata.items():
        if len(key) > 64 or len(str(value)) > 512:
            raise ValueError(f"RAG metadata field exceeds provider limit: {key}")
    return metadata


def index_key(project_id: str, adr_id: str, version: int) -> str:
    import hashlib
    payload = f"{project_id}\0{adr_id}\0{version}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
