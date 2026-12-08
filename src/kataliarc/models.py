"""Tipos del metamodelo declarativo (contrato serializado en JSON)."""
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal, Optional

Priority = Literal["A", "M", "B", "pendiente"]
EvidenceStatus = Literal["documentada", "inferencia/hipótesis", "desconocida"]
SOURCE_LIST_FIELDS = ("business_problems", "business_goals", "business_requirements", "constraints")


@dataclass
class QualityScenario:
    id: str
    description: str
    quality_attribute: str
    priority: Priority = "pendiente"
    acceptance_criteria: Optional[str] = None
    known_context: list[str] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    mandatory: bool = False
    source_refs: list[str] = field(default_factory=list)


@dataclass
class ArchitecturalArgument:
    claim: str
    grounds: list[str] = field(default_factory=list)
    warrant: str = ""
    backing: list[str] = field(default_factory=list)
    qualifier: str = ""
    rebuttal: str = ""
    source_refs: list[str] = field(default_factory=list)
    evidence_status: EvidenceStatus = "desconocida"


@dataclass
class DecisionOutcome:
    selected_alternative_id: Optional[str] = None
    status: Literal["definitivo", "provisional", "indeterminado"] = "indeterminado"
    tradeoffs: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    unresolved_questions: list[str] = field(default_factory=list)
    rationale: str = ""


def source_records(context: dict) -> Iterator[tuple[str, dict]]:
    """Yield structured source records and their paths, including the singleton context."""
    for name in SOURCE_LIST_FIELDS:
        entries = context.get(name, [])
        if isinstance(entries, list):
            for index, entry in enumerate(entries):
                if isinstance(entry, dict):
                    yield f"{name}[{index}]", entry
    architectural_context = context.get("architectural_context")
    if isinstance(architectural_context, dict):
        yield "architectural_context", architectural_context


def blocked_scenarios(context: dict) -> dict[str, dict]:
    """Trace blocked scenarios to unconfirmed critical records in the current context."""
    if not isinstance(context, dict):
        return {}
    unconfirmed = {
        record["id"]: record
        for _, record in source_records(context)
        if isinstance(record.get("id"), str) and record["id"]
        and record.get("critical") is True and record.get("evidence_status") != "documentada"
    }
    blocked = {}
    scenarios = context.get("quality_scenarios", [])
    if not unconfirmed or not isinstance(scenarios, list):
        return blocked
    for scenario in scenarios:
        if not isinstance(scenario, dict) or not scenario.get("id"):
            continue
        refs = scenario.get("source_refs", [])
        if not isinstance(refs, list):
            continue
        ids = list(dict.fromkeys(ref for ref in refs if isinstance(ref, str) and ref in unconfirmed))
        if ids:
            scenario_id = str(scenario["id"])
            blocked[scenario_id] = {
                "scenario_id": scenario_id,
                "scenario_readiness": "blocked",
                "blocked_by": ids,
                "critical_sources": [unconfirmed[ref] for ref in ids],
                "missing_information": scenario.get("missing_information", []),
                "mandatory": scenario.get("mandatory") is True,
                "priority": scenario.get("priority", "pendiente"),
            }
    return blocked


def requires_indeterminate_recommendation(blocked: dict[str, dict]) -> bool:
    return any(scenario["mandatory"] or scenario["priority"] == "A" for scenario in blocked.values())


def blocked_tactic_ids(tactics: dict, blocked: dict[str, dict]) -> set[str]:
    if not blocked:
        return set()
    arguments = tactics.get("scenario_arguments", [])
    if not isinstance(arguments, list):
        return set()
    return {
        argument["tactic_id"]
        for argument in arguments
        if isinstance(argument, dict) and isinstance(argument.get("scenario_id"), str)
        and argument["scenario_id"] in blocked and isinstance(argument.get("tactic_id"), str)
    }
