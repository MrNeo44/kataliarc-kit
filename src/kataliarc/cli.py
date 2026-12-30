"""CLI KatalIArc Kit. Las fases guardan contratos locales revisables."""
import argparse
import getpass
import json
from pathlib import Path
import re
import sys
import subprocess
from tempfile import NamedTemporaryFile
from typing import Any, Optional
import unicodedata
import uuid
from datetime import datetime, timezone

from jsonschema import Draft202012Validator

from .adapters import ADAPTERS, get_adapter
from .assembly import DEFAULT_ALTERNATIVES_WARNING, assemble_alternatives
from .catalog_search import policy_settings
from .policies import load_policies, policies_path, validate_policies, validate_policy_coverage
from .providers import AgentProvider, AgentResult
from .wizard import AGENTS, clear_terminal, play_retro_music, render_banner, select_agent, select_language, select_choice
from .management import MANIFEST, doctor as run_doctor, update as run_update
from .models import (
    SOURCE_LIST_FIELDS,
    blocked_scenarios,
    check_context_fields,
    priority_is_confirmed,
    source_records,
)
from .toulmin import (
    TACIT_USER_PROVENANCE,
    build_design_prompt,
    build_policy_matches,
    build_toulmin_input,
    collect_scenarios,
    remove_managed_analysis,
    write_managed_json,
)
from .tradeoff_analysis import analyze_tradeoffs
from .rag import OpenAIVectorStoreRetriever, RAGError, configured_value, load_rag_settings
from .adr import (
    CHANGE_CAUSES,
    approval_history as get_approval_history,
    create_proposals,
    index_document_text,
    list_adrs,
    load_adr,
    markdown_path as adr_markdown_path,
    metadata_for as adr_metadata,
    pending_change_request,
    repeated_change_cause,
    transition as transition_adr,
    update_indexing,
    validate_record as validate_adr_record,
)
from .evaluation import SCHEMES_VERSION, build_walton_questions, finalize_evaluation, load_schemes, validate_evaluation
import hashlib

ROOT = Path.cwd()
DATA = ROOT / ".kataliarc"
FILES: dict[str, Any] = {
    "context.json": {"business_needs": [], "business_goals": [], "business_requirements": [], "constraints": [], "quality_attributes": [], "quality_scenarios": [], "references": []},
    "utility-tree.json": {"quality_attributes": []},
    "tactics.json": {"scenario_arguments": [], "tactics": [], "tactic_interactions": [], "alternatives": []},
    "evaluation.json": {"schemes_version": SCHEMES_VERSION, "assessments": []},
    "decision.json": {"selected_alternative_id": None, "status": "indeterminado"},
}
MD_FILES = {
    "context.md": "# Contexto\n\nDescribe aquí el problema, objetivos y contexto proporcionados por el cliente.\n",
    "utility-tree.md": "# Árbol de utilidad\n\nPrioridades A/M/B pendientes de confirmación del cliente representante.\n",
    "tactics.md": "# Tácticas y argumentos\n\nCompleta los argumentos y condiciones para todos los escenarios.\n",
    "alternatives.md": "# Alternativas arquitectónicas\n\nDescribe cómo cada alternativa combina tácticas.\n",
    "evaluation.md": "# Evaluación cualitativa\n\nRegistra aquí las respuestas a las preguntas críticas.\n",
    "decision.md": "# Decisión\n\nEstado inicial: indeterminado.\n",
    "decisions/ADR-001.md": "# ADR-001: Decisión arquitectónica\n\n- Estado: propuesto\n- Contexto: pendiente\n- Decisión: pendiente\n- Alternativas: pendiente\n- Trade-offs y preguntas abiertas: pendiente\n",
}
MD_FILES_EN = {
    "context.md": "# Context\n\nDescribe the problem, goals, and context provided by the client.\n",
    "utility-tree.md": "# Utility tree\n\nA/M/B priorities pending confirmation by the client representative.\n",
    "tactics.md": "# Tactics and arguments\n\nComplete the arguments and conditions for every scenario.\n",
    "alternatives.md": "# Architectural alternatives\n\nDescribe how each alternative combines tactics.\n",
    "evaluation.md": "# Qualitative evaluation\n\nRecord the answers to the critical questions here.\n",
    "decision.md": "# Decision\n\nInitial status: undetermined.\n",
    "decisions/ADR-001.md": "# ADR-001: Architecture decision\n\n- Status: proposed\n- Context: pending\n- Decision: pending\n- Alternatives: pending\n- Trade-offs and open questions: pending\n",
}


def write_new(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        return False
    path.write_text(content, encoding="utf-8")
    return True


def write_json(path: Path, data: Any) -> bool:
    return write_new(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def init(agent: str, project: Optional[Path] = None, *, overwrite: bool = False, interactive: bool = False, no_banner: bool = False, no_music: bool = False, confirm: bool = True, language: Optional[str] = None, global_scope: bool = False, rag_vector_store_id: Optional[str] = None) -> int:
    global ROOT, DATA
    ROOT = (project or Path.cwd()).resolve()
    DATA = ROOT / ".kataliarc"
    show_banner = not no_banner and (interactive or getattr(sys.stdout, "isatty", lambda: False)())
    if show_banner:
        clear_terminal()
    render_banner(enabled=show_banner)
    if not no_music and getattr(sys.stdout, "isatty", lambda: False)():
        play_retro_music()
    was_initialized = DATA.exists()
    if language is None:
        try:
            language = json.loads((DATA / "config.json").read_text(encoding="utf-8")).get("language", "es")
        except (OSError, json.JSONDecodeError):
            language = "es"
    if was_initialized and interactive:
        print("KatalIArc ya está inicializado; se conservarán los artefactos existentes." if language == "es" else "KatalIArc is already initialized; existing artifacts will be preserved.")
    if interactive:
        try:
            agent = select_agent()
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        selected = dict(AGENTS)[agent]
        location = select_choice("Installation location:", [
            ("project", "Current project"),
            ("directory", "Another project directory"),
            ("global", "Global user installation"),
        ])
        if location == "directory":
            proposed = input(f"Project directory [{ROOT}]: ").strip()
            if proposed:
                ROOT = Path(proposed).expanduser().resolve()
        elif location == "global":
            ROOT = Path.home().resolve()
            global_scope = True
        if location in {"directory", "global"}:
            DATA = ROOT / ".kataliarc"
        try:
            language = select_language()
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print("\nKatalIArc Installation\n")
        print(f"Provider       : {selected}\nLocation       : {'Global user installation' if global_scope else ROOT}\nLanguage       : {'Spanish' if language == 'es' else 'English'}")
        if agent == "codex":
            print("Codex subagents: Pohl, Toulmin, Walton")
        print("Skills         : kataliarc-pohl, kataliarc-toulmin, kataliarc-walton")
        proceed = select_choice("Proceed with installation?", [("yes", "Yes"), ("no", "No")], default=0) if confirm else "yes"
        if proceed != "yes":
            print("Inicialización cancelada.")
            return 0
    if agent not in ADAPTERS:
        print(f"Proveedor no soportado: {agent}", file=sys.stderr)
        return 2
    if ROOT.exists() and not ROOT.is_dir():
        print(f"La ruta del proyecto no es un directorio: {ROOT}", file=sys.stderr)
        return 2
    show_progress = interactive and getattr(sys.stdout, "isatty", lambda: False)()
    progress_labels = ["Metamodelo", "Flujo de trabajo", "Integración del proveedor", "Esquemas y contratos JSON"]

    def progress(step: int) -> None:
        if not show_progress:
            return
        width = 18
        bar = "█" * width
        color = "\033[36m" if "NO_COLOR" not in __import__("os").environ else ""
        reset = "\033[0m" if color else ""
        label = progress_labels[step - 1]
        sys.stdout.write(f"{color}{bar}{reset} 100%  {label} — OK\n")
        sys.stdout.flush()
    if show_progress:
        # prompt_toolkit can leave the cursor on its final hint line after Enter.
        sys.stdout.write("\nInstalando KatalIArc...\n")
        sys.stdout.flush()
    ROOT.mkdir(parents=True, exist_ok=True)
    adapter = get_adapter(agent)
    if global_scope:
        adapter.configure_global()
    created = []
    try:
        for name, data in FILES.items():
            if write_json(DATA / name, data):
                created.append(str(DATA / name))
        for name, text in (MD_FILES_EN if language == "en" else MD_FILES).items():
            if write_new(DATA / name, text):
                created.append(str(DATA / name))
        package_root = Path(__file__).resolve().parent / "resources"
        installed_resource_paths = []
        for dirname, resources in (("schemas", package_root / "schemas"), ("metamodel", package_root / "metamodel")):
            for item in resources.glob("*"):
                target = DATA / dirname / item.name
                if item.is_file() and write_new(target, item.read_text(encoding="utf-8")):
                    created.append(str(target))
                    installed_resource_paths.append(target)
        progress(1)
        progress(2)
        installed_adapter_paths = adapter.install(ROOT, Path(__file__).resolve().parent, overwrite=overwrite)
        created.extend(str(path) for path in installed_adapter_paths)
        progress(3)
        config = DATA / "config.json"
        previous = {}
        if config.exists():
            try:
                previous = json.loads(config.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                if not overwrite:
                    raise ValueError(f"Configuración existente inválida: {config}; usa --update para reemplazarla")
        current = {**previous, "agent": agent, "language": language or "es", "version": "0.2.0", "scope": "user" if global_scope else "project", "project_id": previous.get("project_id") or str(uuid.uuid4())}
        if rag_vector_store_id:
            prior_rag = previous.get("rag", {}) if isinstance(previous.get("rag", {}), dict) else {}
            current["rag"] = {**prior_rag, "enabled": True, "vector_store_id": rag_vector_store_id}
        if not config.exists() or overwrite or current != previous:
            config.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            created.append(str(config))
        managed = {}
        # Record installed integration resources with a content hash. User artifacts are intentionally excluded.
        for relative in list(adapter.instruction_files) + list(adapter.extra_files):
            path = ROOT / relative
            if path.is_file() and path in installed_adapter_paths:
                managed[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        for skill in ("pohl", "toulmin", "walton"):
            relative = f"{adapter.skill_root}/kataliarc-{skill}/SKILL.md"
            path = ROOT / relative
            if path.is_file() and path in installed_adapter_paths:
                managed[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in ("schemas", "metamodel"):
            for path in (DATA / folder).glob("*"):
                if path.is_file() and path in installed_resource_paths:
                    relative = str(path.relative_to(ROOT))
                    managed[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest = DATA / MANIFEST
        if not manifest.exists():
            manifest.write_text(json.dumps({"version": "0.2.0", "files": managed}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        elif overwrite or managed:
            prior = load_json(manifest)
            prior["version"] = "0.2.0"
            prior["files"].update({k: v for k, v in managed.items() if k not in prior["files"]})
            manifest.write_text(json.dumps(prior, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        progress(4)
    except (OSError, ValueError, KeyError) as exc:
        if show_progress:
            sys.stdout.write("\n")
        print(f"No se pudo completar la instalación: {exc}", file=sys.stderr)
        return 2
    executable = __import__("shutil").which(adapter.executable)
    if not executable:
        print(f"Aviso: no se encontró {adapter.executable} en PATH. KatalIArc quedó instalado, pero esa herramienta externa debe instalarse por separado.")
    validation_errors = []
    for required in [*FILES, *MD_FILES_EN, "config.json"]:
        if not (DATA / required).is_file():
            validation_errors.append(f"falta {DATA / required}")
    config_data = load_json(DATA / "config.json")
    if config_data.get("agent") not in ADAPTERS or config_data.get("language") not in {"es", "en"}:
        validation_errors.append("config.json contiene agente o idioma inválido")
    schema_dir = Path(__file__).resolve().parent / "resources" / "schemas"
    for schema_name in ("context.schema.json", "utility-tree.schema.json", "tactics.schema.json", "evaluation.schema.json", "adr.schema.json"):
        schema_path = schema_dir / schema_name
        try:
            if not isinstance(load_json(schema_path), dict):
                validation_errors.append(f"schema inválido: {schema_path}")
        except ValueError as exc:
            validation_errors.append(str(exc))
    if validation_errors:
        if show_progress:
            sys.stdout.write("\n")
        print("Validación de instalación fallida: " + "; ".join(validation_errors), file=sys.stderr)
        return 2
    if show_progress:
        print("████████████████████████ 100% instalado")
        print("Todo está OK.")
    print(f"Inicialización lista ({len(created)} archivos nuevos o actualizados). Proyecto: {DATA}")
    print("Validación de instalación correcta: rutas y configuración comprobadas.")
    print("Commands: kataliarc pohl elicit|prioritize, toulmin design|match|analyze|assemble, walton questions|evaluate|decide, decide --help, validate, status")
    print(f"Comienza con: kataliarc pohl elicit (proveedor seleccionado: {adapter.label})")
    if show_progress:
        input("Presiona Enter para continuar...")
    return 0


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def _context_source_errors(context: dict) -> list[str]:
    try:
        check_context_fields(context)
    except ValueError as exc:
        return [str(exc)]
    schema_path = Path(__file__).resolve().parent / "resources" / "schemas" / "context.schema.json"
    schema = load_json(schema_path)
    properties = schema["properties"]
    source_schema = {
        "type": "object",
        "$defs": schema["$defs"],
        "properties": {
            **{name: properties[name] for name in (*SOURCE_LIST_FIELDS, "architectural_context")},
            "quality_scenarios": {
                "type": "array",
                "items": {"properties": {
                    key: properties["quality_scenarios"]["items"]["properties"][key]
                    for key in ("source_refs", "difficulty", "priority_confirmed_by")
                }},
            },
        },
    }
    errors = [
        f"context.json{error.json_path[1:]}: {error.message}"
        for error in Draft202012Validator(source_schema).iter_errors(context)
    ]
    if errors:
        return errors

    records = list(source_records(context))
    source_ids = {record["id"] for _, record in records if isinstance(record.get("id"), str) and record["id"]}
    for path, record in records:
        if record.get("evidence_status") != "inferencia/hipótesis":
            continue
        if record.get("critical") is True:
            errors.append(f"context.json.{path}.evidence_status: critical source records cannot be assumed")
            continue
        missing = [name for name in ("assumption", "risk", "impact") if not record.get(name, "").strip()]
        if missing:
            errors.append(f"context.json.{path}: inferred source records require {', '.join(missing)}")
    for index, scenario in enumerate(context.get("quality_scenarios", [])):
        if isinstance(scenario, dict):
            for ref in scenario.get("source_refs", []):
                if ref not in source_ids:
                    errors.append(f"context.json.quality_scenarios[{index}].source_refs: unknown source ID {ref!r}")
    return errors


def _load_policy_inputs(path: Path) -> tuple[dict, dict, list[dict], dict]:
    config_path = DATA / "config.json"
    config = load_json(config_path) if config_path.exists() else {}
    if not isinstance(config, dict):
        raise ValueError("config.json: expected a JSON object")
    settings = policy_settings(config)
    scenarios, _, _ = collect_scenarios(DATA)
    hypotheses = load_policies(path)
    errors = validate_policies(hypotheses, scenarios, settings)
    if errors:
        raise ValueError("\n".join(errors))
    matches_path = DATA / "policy-matches.json"
    report = load_json(matches_path) if matches_path.exists() else {}
    if not isinstance(report, dict) or any(
        not isinstance(report.get(key, []), list) for key in ("matches", "redundancy_warnings", "adr_matches", "catalog_tactic_ids")
    ):
        raise ValueError("policy-matches.json: expected lists for matches, redundancy warnings, and catalog IDs")
    return config, hypotheses, scenarios, report


def _validate_toulmin_policies(tactics: dict) -> list[str]:
    try:
        path = policies_path(DATA)
    except ValueError as exc:
        return [str(exc)]
    if not path.exists():
        config_path = DATA / "config.json"
        if config_path.is_file():
            try:
                config = load_json(config_path)
                if not isinstance(config, dict):
                    return ["config.json: expected a JSON object"]
                policy_settings(config)
            except ValueError as exc:
                return [str(exc)]
        covers_hypotheses = any(
            isinstance(item, dict) and ("covered_obstacle_ids" in item or "covered_countermeasure_ids" in item or "covered_mechanism_ids" in item)
            for item in tactics.get("alternatives", [])
        )
        origins = (item.get("candidate_origin") for item in tactics.get("tactics", []) if isinstance(item, dict))
        has_policy_origins = any(
            isinstance(origin, dict) and (
                origin.get("match_type") in ("policy", "mechanism") or "policy_id" in origin or "mechanism_id" in origin
            )
            for origin in origins
        )
        has_policy_assignments = any(
            isinstance(item, dict) and ("satisfies_policy_ids" in item or "realizes_mechanism_ids" in item)
            for item in tactics.get("tactics", [])
        )
        if covers_hypotheses or has_policy_origins or has_policy_assignments or {
            "discarded_mechanisms", "discarded_policies", "discarded_countermeasures", "discarded_obstacles",
            "redundancy_resolutions", "discarded_tactics", "discarded_alternatives",
        }.intersection(tactics) or tactics.get("adr_assessments"):
            return ["tactics.json: obstacle, countermeasure, and policy references require policies.json"]
        return []
    try:
        _, hypotheses, scenarios, report = _load_policy_inputs(path)
        return validate_policy_coverage(tactics, hypotheses, report, scenarios=scenarios)
    except (OSError, ValueError) as exc:
        return [str(exc)]


def _warn_scenario_gaps(scenario: dict) -> None:
    gaps = scenario.get("missing_information", [])
    if not isinstance(gaps, list):
        gaps = []
    for field in ("stimulus", "environment", "response", "response_measure"):
        value = scenario.get(field)
        if field == "response_measure" and isinstance(value, dict):
            value = value.get("metric")
        if isinstance(value, str) and value.strip():
            continue
        if any(isinstance(gap, str) and re.match(rf"\s*{field}\b", gap) for gap in gaps):
            continue
        print(
            f"Warning: context.json: scenario {scenario.get('id', '?')} is missing {field}. "
            "Provide the value or record the gap in missing_information.",
            file=sys.stderr,
        )


def validate() -> int:
    errors: list[str] = []
    legacy_utility_tree = False
    for name in FILES:
        p = DATA / name
        try:
            data = load_json(p)
            if not isinstance(data, dict):
                errors.append(f"{p}: se esperaba un objeto JSON")
        except ValueError as exc:
            errors.append(str(exc))
    if not errors and (DATA / "context.json").exists():
        context = load_json(DATA / "context.json")
        for key in FILES["context.json"]:
            if key == "business_needs" and key not in context:
                continue
            if not isinstance(context.get(key), list):
                errors.append(f"context.json: {key} debe ser una lista")
        if not errors:
            errors.extend(_context_source_errors(context))
        scenarios = context.get("quality_scenarios", [])
        ids = [s.get("id") for s in scenarios if isinstance(s, dict)]
        valid = set(ids)
        scenarios_by_id = {str(s.get("id")): s for s in scenarios if isinstance(s, dict) and s.get("id")}
        if len(ids) != len(set(ids)):
            errors.append("context.json: ids de escenario duplicados")
        for scenario in scenarios:
            if not isinstance(scenario, dict):
                errors.append("context.json: cada quality_scenario debe ser un objeto")
                continue
            _warn_scenario_gaps(scenario)
            for field in ("id", "description", "quality_attribute", "priority", "mandatory"):
                if field not in scenario:
                    errors.append(f"context.json: escenario sin campo {field}")
            priority = scenario.get("priority", "pendiente")
            if priority not in {"A", "M", "B", "pendiente"}:
                errors.append(f"{scenario.get('id')}: prioridad debe ser A, M, B o pendiente")
            elif priority != "pendiente" and not priority_is_confirmed(scenario):
                print(
                    f"Warning: context.json: scenario {scenario.get('id', '?')} has priority {priority} "
                    "but no priority_confirmed_by. Record the client representative's name or role.",
                    file=sys.stderr,
                )
        utility = load_json(DATA / "utility-tree.json")
        branches = utility.get("quality_attributes", [])
        if not isinstance(branches, list):
            errors.append("utility-tree.json: quality_attributes debe ser una lista")
        else:
            seen_references = set()
            for branch in branches:
                if not isinstance(branch, dict):
                    errors.append("utility-tree.json: each quality attribute branch must be an object")
                    continue
                branch_name = branch.get("name") or branch.get("quality_attribute") or branch.get("attribute")
                if not isinstance(branch_name, str):
                    errors.append("utility-tree.json: each branch must contain its quality-attribute name")
                    continue
                scenario_ids = branch.get("scenario_ids")
                if not isinstance(scenario_ids, list):
                    legacy_scenarios = branch.get("scenarios")
                    if isinstance(legacy_scenarios, list):
                        legacy_utility_tree = True
                        scenario_ids = [item.get("id") for item in legacy_scenarios if isinstance(item, dict)]
                    else:
                        errors.append("utility-tree.json: each branch must contain scenario_ids as a list")
                        continue
                for scenario_id in scenario_ids:
                    if not isinstance(scenario_id, str):
                        errors.append("utility-tree.json: scenario IDs must be strings")
                        continue
                    if scenario_id not in valid:
                        errors.append(f"utility-tree.json: referencia a escenario inexistente {scenario_id}")
                    elif scenarios_by_id[str(scenario_id)].get("quality_attribute") != branch_name:
                        errors.append(f"utility-tree.json: escenario {scenario_id} está bajo un atributo de calidad distinto")
                    if scenario_id in seen_references:
                        errors.append(f"utility-tree.json: referencia duplicada a escenario {scenario_id}")
                    seen_references.add(scenario_id)
        tactic_data = load_json(DATA / "tactics.json")
        for key in FILES["tactics.json"]:
            if not isinstance(tactic_data.get(key), list):
                errors.append(f"tactics.json: {key} debe ser una lista")
        if not errors:
            errors.extend(_validate_toulmin_policies(tactic_data))
        for arg in tactic_data.get("scenario_arguments", []):
            sid = arg.get("scenario_id")
            if sid not in valid:
                errors.append(f"tactics.json: argumento refiere escenario inexistente {sid}")
            for key in ("claim", "grounds", "warrant", "backing", "qualifier", "rebuttal"):
                if key not in arg:
                    errors.append(f"tactics.json: argumento de {sid} no contiene {key}")
        evaluation = load_json(DATA / "evaluation.json")
        if evaluation.get("assessments") or "alternative_results" in evaluation or "comparison" in evaluation:
            errors.extend(validate_evaluation(evaluation, context, tactic_data, artifacts_dir=DATA))
    decisions_dir = DATA / "decisions"
    for path in decisions_dir.glob("ADR-*.json") if decisions_dir.is_dir() else []:
        try:
            validate_adr_record(load_json(path))
        except ValueError as exc:
            errors.append(f"{path}: {exc}")
    if errors:
        print("Validación fallida:", file=sys.stderr)
        print("\n".join(f"- {e}" for e in errors), file=sys.stderr)
        return 1
    print("Validación correcta: JSON legible, estructura base y referencias comprobadas.")
    if legacy_utility_tree:
        print("Migration note: utility-tree.json still contains copied scenarios. Run 'kataliarc pohl prioritize' to convert branches to scenario_ids; context.json remains the source of truth.")
    return 0


PROMPTS = {
    "elicit": (
        "Lee .kataliarc/context.md, .kataliarc/context.json y las fuentes relevantes suministradas para el proyecto. "
        "Resuelve con esas fuentes las dudas sobre requisitos que puedas aclarar y registra su procedencia en context.json. "
        "Revisa cada entidad y escenario campo por campo con la guía de campos de .kataliarc/metamodel/process.md "
        "y pregunta solo por los vacíos que las fuentes no resuelvan. "
        "Registra las dudas pendientes y su impacto. "
        "Pregunta al arquitecto por la dificultad técnica de cada escenario (A, M o B). "
        "Si no responde, deja difficulty en pendiente."
    ),
    "prioritize": (
        "Pide al representante del cliente que confirme la prioridad de cada escenario (A, M o B). "
        "Si el usuario no es el representante, pídele que lo consulte. "
        "Registra en context.json la prioridad y el nombre o rol de quien la confirmó en priority_confirmed_by. "
        "Sin confirmación, deja priority en pendiente y omite priority_confirmed_by. "
        "Organiza utility-tree.json como ramas por atributo con scenario_ids únicamente. "
        "Si encuentras el formato antiguo con escenarios copiados, conviértelo preservando sus IDs y orden. "
        "No copies descripciones, restricciones ni prioridades."
    ),
    "design": (
        "Lista los escenarios con scenario_readiness blocked y sus IDs de origen en blocked_by. "
        "Exclúyelos del diseño de tácticas y alternativas. T1: recopila experiencia y heurísticas. "
        "Identifica obstáculos, contramedidas y políticas. Ejecuta kataliarc toulmin match. "
        "Revisa las tácticas con Q1–Q4 y los fragmentos de ADR con Q2–Q3. "
        "Adapta cada táctica en mechanism. Deja los daños a otros escenarios para T2. "
        "T2: registra cada daño individual en harms con scenario_id y reason. "
        "Toda táctica asignada a una política necesita `harms`. "
        "Usa `[]` solo después de comprobar que no daña ningún escenario. "
        "El Kit se detiene si falta el campo. "
        "Ejecuta kataliarc toulmin analyze. "
        "El Kit compara las relevancias máximas. Descarta la táctica si daña un escenario obligatorio "
        "o si el daño supera el beneficio con ambas prioridades conocidas. La dificultad no influye. "
        "Revisa discarded_tactics y vuelve a T1 para buscar otra táctica por cada ID de policies_without_tactics. "
        "T3: registra las interacciones y ejecuta kataliarc toulmin assemble. El Kit combina las tácticas restantes "
        "por política y resuelve los choques por relevancia. Explica cada alternativa y sus trade-offs tactic_discard. "
        "T4: desarrolla los argumentos de Toulmin. "
        "Distingue hipótesis de evidencia y mantén provisional el diseño basado en supuestos."
    ),
    "evaluate": (
        "Evalúa los argumentos de Toulmin de cada alternativa y escenario no bloqueado. "
        "Ejecuta kataliarc walton questions y lee .kataliarc/walton-questions.json. "
        "Copia schemes_version y los schemes de cada argument_ref en la alternativa y el escenario correspondientes. "
        "Responde todas las preguntas críticas en el orden del listado, sin agregar, quitar ni reordenar preguntas. "
        "En evaluation.json registra scheme, cq_id, answer, evidence_refs y result "
        "(SATISFIED, DEFEATED, OPEN o MITIGATED). Cita evidencia DIRECTA para DEFEATED y registra la mitigación en mitigation para MITIGATED. "
        "Aplica S5 a los trade-offs de origen tactic_discard, priority_conflict y tradeoff_point. "
        "Escribe solo las evaluaciones de argumentos y las respuestas. El comando walton decide calcula los resultados."
    ),
}
PROMPTS_EN = {
    "elicit": (
        "Read .kataliarc/context.md, .kataliarc/context.json, and the relevant sources supplied for the project. "
        "Use those sources to resolve requirement gaps wherever possible and cite their provenance in context.json. "
        "Follow the Field guide in .kataliarc/metamodel/process.md for each entity and scenario. "
        "Check one field at a time and ask only about gaps the sources leave open. "
        "Record open questions and their impact. "
        "Ask the architect to estimate the technical difficulty of each scenario (A, M or B). "
        "If the architect does not answer, set difficulty to pendiente."
    ),
    "prioritize": (
        "Ask the client representative to confirm each scenario's priority (A, M or B). "
        "If the user is not the representative, ask them to consult the representative. "
        "Record the priority in context.json and the confirmer's name or role in priority_confirmed_by. "
        "Without confirmation, set priority to pendiente and omit priority_confirmed_by. "
        "Build utility-tree.json as quality-attribute branches containing scenario_ids only. "
        "Convert any legacy branches with copied scenarios. Preserve their IDs and order. "
        "Do not copy descriptions, constraints, or priorities."
    ),
    "design": (
        "List every scenario with scenario_readiness blocked and its blocked_by source IDs. Exclude blocked scenarios from tactic and "
        "alternative design. T1: elicit experience and heuristics. "
        "Identify obstacles, countermeasures and policies. Run kataliarc toulmin match. "
        "Review tactics with Q1–Q4 and ADR fragments with Q2–Q3. "
        "Adapt each tactic in mechanism. Leave harm to other scenarios for T2. "
        "T2: list each tactic's individual harms with scenario_id and reason in harms. "
        "Every tactic assigned to a policy needs `harms`. "
        "Use `[]` only after checking that it harms no scenario. "
        "The kit stops if the field is missing. "
        "Run kataliarc toulmin analyze. "
        "The kit compares the highest relevance on each side. It discards a tactic if it harms a mandatory scenario "
        "or if harm outranks benefit and both ranks are known. Difficulty has no effect. "
        "Review discarded_tactics and return to T1 to find a replacement for each ID in policies_without_tactics. "
        "T3: record interactions and run kataliarc toulmin assemble. The kit combines the surviving tactics by policy "
        "and resolves clashes by relevance. Explain each alternative and its tactic_discard trade-offs. "
        "T4: construct the Toulmin arguments. "
        "Distinguish hypotheses from evidence and keep design based on assumptions provisional."
    ),
    "evaluate": (
        "Evaluate Toulmin's arguments for each alternative and non-blocked scenario. "
        "Run kataliarc walton questions and read .kataliarc/walton-questions.json. "
        "Copy schemes_version and the schemes for each argument_ref in the corresponding alternative and scenario. "
        "Answer every listed critical question in order. Do not add, remove, or reorder questions. "
        "In evaluation.json record scheme, cq_id, answer, evidence_refs, and result "
        "(SATISFIED, DEFEATED, OPEN, or MITIGATED). Cite DIRECTA evidence for DEFEATED and fill in mitigation for MITIGATED. "
        "Apply S5 compensation questions to tactic_discard, priority_conflict and tradeoff_point. "
        "Write the argument assessments and answers. The walton decide command calculates the outcomes."
    ),
}
ROLE_ACTIONS = {
    "pohl": ("elicit", "prioritize"),
    "toulmin": ("design", "match", "analyze", "assemble"),
    "walton": ("questions", "evaluate", "decide"),
}


def _save_json(path: Path, content: dict) -> None:
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temporary:
            json.dump(content, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
        Path(temporary.name).replace(path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def _blocked_scenario_lines(blocked: dict[str, dict]) -> list[str]:
    if not blocked:
        return []
    return [
        "", "## Escenarios bloqueados / Blocked scenarios", "", "```json",
        json.dumps(list(blocked.values()), ensure_ascii=False, indent=2), "```",
    ]


def _write_managed_section(path: Path, name: str, lines: list[str], default_content: str = "") -> None:
    content = path.read_text(encoding="utf-8") if path.is_file() else default_content
    start, end = f"<!-- {name} -->", f"<!-- /{name} -->"
    section = "\n".join([start, *lines, "", end]) if lines else ""
    if start in content and end in content.split(start, 1)[1]:
        prefix, rest = content.split(start, 1)
        content = prefix + section + rest.split(end, 1)[1]
    elif section:
        content = content.rstrip() + "\n\n" + section + "\n"
    else:
        return
    path.write_text(content, encoding="utf-8")


def walton_questions() -> int:
    path = DATA / "walton-questions.json"
    try:
        context = load_json(DATA / "context.json")
        source_errors = _context_source_errors(context)
        if source_errors:
            raise ValueError("\n".join(source_errors))
        tactics = load_json(DATA / "tactics.json")
        selection = build_walton_questions(context, tactics, artifacts_dir=DATA)
        _save_json(path, selection)
    except (OSError, ValueError) as exc:
        print(f"Could not select Walton's critical questions: {exc}", file=sys.stderr)
        return 1
    count = sum(len(argument["questions"]) for argument in selection["arguments"])
    print(f"Selected {count} critical questions. Wrote {path}.")
    return 0


def walton_decide() -> int:
    try:
        context = load_json(DATA / "context.json")
        tactics = load_json(DATA / "tactics.json")
        source_errors = _context_source_errors(context)
        if source_errors:
            raise ValueError("\n".join(source_errors))
        evaluation = finalize_evaluation(load_json(DATA / "evaluation.json"), context, tactics, artifacts_dir=DATA)
        blocked = blocked_scenarios(context)
        if not evaluation["alternative_results"] and not blocked:
            raise ValueError("Record at least one architectural alternative before evaluating.")

        decision = load_json(DATA / "decision.json")
        if not isinstance(decision, dict):
            raise ValueError("decision.json must contain an object")
        decision.update(alternative_results=evaluation["alternative_results"], comparison=evaluation["comparison"])
        if blocked:
            decision["blocked_scenarios"] = list(blocked.values())
        else:
            decision.pop("blocked_scenarios", None)
        _save_json(DATA / "evaluation.json", evaluation)
        _save_json(DATA / "decision.json", decision)
        proposals = create_proposals(DATA, evaluation)

        lines = ["## Resultados de Walton / Walton outcomes", ""]
        for result in evaluation["alternative_results"]:
            summary = f"{result['alternative_id']} {result['value']} → {result['action']} ({result['rule']})"
            lines.append(f"- {summary}")
            print(summary)
            if result["action"] == "MODIFICAR":
                for item in result["mitigations"]:
                    mitigation = f"{item['argument_ref']}/{item['cq_id']} · {item['mitigation']}"
                    lines.append(f"  - {mitigation}")
                    print(f"  {mitigation}")
        lines.extend(("", "## Comparación por escenario / Scenario comparison", ""))
        for scenario in evaluation["comparison"]["scenarios"]:
            entries = ", ".join(f"{aid} {value}" for aid, value in scenario["alternatives"].items())
            lines.append(f"- **{scenario['scenario_id']}** — {entries or '—'}")
        for item in evaluation["comparison"]["tradeoffs"]:
            left = ", ".join(item["left_better_scenario_ids"])
            right = ", ".join(item["right_better_scenario_ids"])
            lines.append(f"- **{item['left_alternative_id']}** ↑ {left} · **{item['right_alternative_id']}** ↑ {right}")
        lines.extend(_blocked_scenario_lines(blocked))
        _write_managed_section(DATA / "decision.md", "walton-results", lines, default_content="# Walton\n")
        for proposal in proposals:
            print(f"ADR {proposal['status']}: {adr_markdown_path(DATA, proposal['adr_id'])} (v{proposal['current_version']['version']}).")
    except (OSError, ValueError) as exc:
        print(f"Walton evaluation validation failed: {exc}", file=sys.stderr)
        return 1
    return 0


_TACIT_QUESTIONS = {
    "es": (
        "1. ¿Has visto un escenario parecido? ¿Dónde y en qué contexto? (Enter si no lo has visto)",
        "2. ¿Cómo lo resolviste?",
        "3. ¿Qué resultado observaste?",
    ),
    "en": (
        "1. Have you encountered a similar scenario? Where and in what context? (Press Enter if not)",
        "2. How did you solve it?",
        "3. What outcome did you observe?",
    ),
}


def _has_tacit_answer(answer: str) -> bool:
    while answer and unicodedata.category(answer[-1]).startswith("P"):
        answer = answer[:-1].rstrip()
    return answer.casefold() not in {"", "no", "n", "nunca", "ninguno", "never", "none"}


def _elicit_tacit_knowledge(scenarios: list[dict], language: str, *, ask_user: bool) -> list[dict]:
    interactive = ask_user and sys.stdin.isatty() and sys.stdout.isatty()
    questions = _TACIT_QUESTIONS["en" if language == "en" else "es"]
    elicitation = []
    for scenario in scenarios:
        if scenario["scenario_readiness"] == "blocked":
            continue
        scenario_id = scenario["id"]
        record = {"scenario_id": scenario_id, "status": "not_elicited", "reason": "not_asked"}
        elicitation.append(record)
        if not interactive:
            continue

        print(f"\n{scenario_id} — {scenario.get('quality_attribute') or ''}")
        print(scenario.get("description") or "")
        record["reason"] = "incomplete"
        try:
            project_context = input(f"{questions[0]} ").strip()
            if not _has_tacit_answer(project_context):
                record["reason"] = "not_seen"
                continue
            solution = input(f"{questions[1]} ").strip()
            observed_outcome = input(f"{questions[2]} ").strip()
        except EOFError:
            interactive = False
            continue

        if _has_tacit_answer(solution) and _has_tacit_answer(observed_outcome):
            record.update(
                status="elicited",
                reason="answered",
                project_context=project_context,
                solution=solution,
                observed_outcome=observed_outcome,
                provenance=TACIT_USER_PROVENANCE,
                evidence_status="inferencia/hipótesis",
            )
    return elicitation


def run_stage(
    stage: str,
    with_agent: bool,
    *,
    repository: Optional[Path] = None,
    rag_enabled: bool = True,
    provider_override: Optional[str] = None,
    ask_user: bool = True,
) -> int:
    if not DATA.exists():
        print("No existe .kataliarc/. Ejecuta kataliarc init --agent codex.", file=sys.stderr)
        return 2
    try:
        if (DATA / "context.json").is_file():
            check_context_fields(load_json(DATA / "context.json"))
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if stage == "questions":
        return walton_questions()
    if stage == "decide":
        return walton_decide()
    if with_agent:
        agent = provider_override or "codex"
        if provider_override is None:
            try:
                agent = json.loads((DATA / "config.json").read_text(encoding="utf-8")).get("agent", agent)
            except (OSError, json.JSONDecodeError):
                pass
        try:
            language = json.loads((DATA / "config.json").read_text(encoding="utf-8")).get("language", "es")
        except (OSError, json.JSONDecodeError):
            language = "es"
        prompts = PROMPTS_EN if language == "en" else PROMPTS
        prompt = prompts[stage]
        if stage == "elicit":
            request = pending_change_request(DATA)
            if request and request["cause"] == "missing_information":
                instruction = (
                    "Read this change_request as reviewer feedback. Check project sources first. "
                    "Record the resolution or open question and cite the ADR version in context.json."
                    if language == "en" else
                    "Lee este change_request como comentario de revisión. Revisa primero las fuentes del proyecto. "
                    "Registra la respuesta o pregunta abierta y cita la versión del ADR en context.json."
                )
                prompt += f"\n\n{instruction}\n{json.dumps(request, ensure_ascii=False)}"
        blocked = {}
        if stage in {"design", "evaluate"}:
            try:
                context = load_json(DATA / "context.json")
                source_errors = _context_source_errors(context)
                if source_errors:
                    raise ValueError("\n".join(source_errors))
                blocked = blocked_scenarios(context)
            except (OSError, ValueError) as exc:
                print(f"Could not use the recorded scenario sources: {exc}", file=sys.stderr)
                return 2 if stage == "design" else 1
            if blocked and stage != "design":
                heading = "Blocked scenarios in context.json" if language == "en" else "Escenarios bloqueados en context.json"
                prompt += f"\n\n{heading}\n{json.dumps(list(blocked.values()), ensure_ascii=False, indent=2)}"
        if stage == "design":
            config = {}
            try:
                config = json.loads((DATA / "config.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
            rag_config = config.get("rag", {}) if isinstance(config.get("rag", {}), dict) else {}
            config = {**config, "rag": {**rag_config, "enabled": rag_enabled and rag_config.get("enabled", True)}}
            try:
                input_data = build_toulmin_input(DATA, repository, config)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                print(f"Could not prepare the Toulmin input: {exc}", file=sys.stderr)
                return 2
            analysis_path = DATA / "repository-analysis.json"
            input_path = DATA / "toulmin-input.json"
            try:
                previous_repository = None
                if input_path.is_file():
                    previous_input = load_json(input_path)
                    if not isinstance(previous_input, dict) or previous_input.get("managed_by") != input_data["managed_by"]:
                        raise ValueError(f"Refusing to replace user-managed artifact: {input_path}")
                    # Older versions left the standalone snapshot unmarked.
                    previous_repository = previous_input.get("repository")
                input_data["tacit_elicitation"] = _elicit_tacit_knowledge(
                    input_data["quality_scenarios"], language, ask_user=ask_user,
                )
                if repository is not None:
                    write_managed_json(analysis_path, input_data["repository"], previous_content=previous_repository)
                write_managed_json(input_path, input_data)
                if repository is None:
                    remove_managed_analysis(analysis_path, previous_repository)
            except (OSError, ValueError) as exc:
                print(f"Could not prepare the Toulmin input: {exc}", file=sys.stderr)
                return 2
            prompt = build_design_prompt(input_path, language, has_repository=repository is not None)
            retrieval = input_data["rag"]
            if repository is not None:
                print(f"Repository analysis: {len(input_data['repository']['findings'])} findings.")
            print(
                f"Policy selection: {input_data['policy_selection']['status']}. ADR retrieval: {retrieval['status']}."
            )
            for warning in retrieval["warnings"]:
                print(f"RAG warning: {warning}", file=sys.stderr)
            for item in blocked.values():
                print(f"{item['scenario_id']} blocked by {', '.join(item['blocked_by'])}.")
            scenarios = input_data["quality_scenarios"]
            if scenarios and all(scenario["scenario_readiness"] == "blocked" for scenario in scenarios):
                print("All scenarios are blocked. Open questions for Pohl:" if language == "en"
                      else "Todos los escenarios están bloqueados. Preguntas abiertas para Pohl:")
                for question in input_data["open_questions"]:
                    print(f"- {question}")
                return 0
        provider = AgentProvider()

        def run_phase(phase: str, phase_prompt: str) -> AgentResult:
            if agent == "codex":
                role = next(role for role, actions in ROLE_ACTIONS.items() if phase in actions)
                phase_prompt = (
                    f"Delegate the phase below to the `{role}` subagent and wait for its result. "
                    f"If you cannot start that subagent, apply the `kataliarc-{role}` skill in the current session.\n\n"
                    f"{phase_prompt}"
                )
            return provider.run(agent, phase_prompt, ROOT)

        if stage != "evaluate":
            result = run_phase(stage, prompt)
            if result.error:
                print(result.error, file=sys.stderr)
            return result.returncode

        path = DATA / "evaluation.json"
        try:
            load_schemes(DATA)
            prior = path.read_bytes()
            tactics = load_json(DATA / "tactics.json")
            if not isinstance(tactics, dict):
                raise ValueError("tactics.json must contain an object")
            if not tactics.get("alternatives") and not blocked:
                raise ValueError("Record at least one architectural alternative before evaluating.")
        except (OSError, ValueError) as exc:
            print(f"Could not prepare the Walton evaluation: {exc}", file=sys.stderr)
            return 1

        result = run_phase(stage, prompt)
        if result.error:
            print(result.error, file=sys.stderr)
        if result.returncode != 0:
            path.write_bytes(prior)
            return result.returncode
        try:
            draft = load_json(path)
            if not isinstance(draft, dict):
                raise ValueError("evaluation.json must contain an object")
            draft.pop("alternative_results", None)
            draft.pop("comparison", None)
            errors = validate_evaluation(draft, context, tactics, artifacts_dir=DATA)
            if errors:
                raise ValueError("\n".join(errors))
            _save_json(path, draft)
        except (OSError, ValueError) as exc:
            path.write_bytes(prior)
            print(f"Walton evaluation validation failed: {exc}", file=sys.stderr)
            return 1
        return 0
    if stage == "elicit":
        print("Edita .kataliarc/context.md y context.json con datos confirmados por el cliente.")
    elif stage == "prioritize":
        print("Update confirmed priorities in context.json; keep utility-tree.json as ID references only.")
    else:
        outputs = {"design": ["tactics.json", "tactics.md", "alternatives.md"], "evaluate": ["evaluation.json", "evaluation.md"]}[stage]
        print(f"Completa artefactos de {stage}: " + ", ".join(str(DATA / x) for x in outputs))
    return 0


def toulmin_match(*, rag_enabled: bool = True) -> int:
    config_path = DATA / "config.json"
    output_path = DATA / "policy-matches.json"
    try:
        config = load_json(config_path) if config_path.exists() else {}
        if not isinstance(config, dict):
            raise ValueError("config.json: expected a JSON object")
        report = build_policy_matches(DATA, config, rag_enabled=rag_enabled)
        write_managed_json(output_path, report)
    except (OSError, ValueError) as exc:
        print(f"Could not match Toulmin policies: {exc}", file=sys.stderr)
        return 2
    print(
        f"Policy matching: {report['status']} ({len(report['matches'])} matches, "
        f"{len(report['redundancy_warnings'])} redundancy warnings). Saved {output_path}."
    )
    for warning in report["warnings"] + report["rag"]["warnings"]:
        print(warning, file=sys.stderr)
    return 0


def _read_tactics_for_assembly(path: Path, hypotheses: dict, report: dict, scenarios: list[dict]) -> tuple[dict, dict]:
    tactics = load_json(path)
    if not isinstance(tactics, dict) or not isinstance(tactics.get("tactics"), list):
        raise ValueError("tactics.json: expected an object with a tactics array")
    inputs = {key: value for key, value in tactics.items() if key not in ("alternatives", "discarded_tactics", "discarded_alternatives")}
    errors = validate_policy_coverage(inputs, hypotheses, report, scenarios=scenarios)
    if errors:
        raise ValueError("\n".join(errors))
    return tactics, inputs


def _verify_analysis_inputs(tactics: dict, hypotheses: dict, scenarios: list[dict]) -> None:
    if load_json(DATA / "tactics.json") != tactics or load_policies(policies_path(DATA)) != hypotheses:
        raise ValueError("tactics.json or policies.json changed during processing. Run kataliarc toulmin analyze again.")
    if collect_scenarios(DATA)[0] != scenarios:
        raise ValueError("context.json changed during processing. Run kataliarc toulmin analyze again.")


def toulmin_analyze() -> int:
    path = DATA / "tradeoff-analysis.json"
    try:
        _, hypotheses, scenarios, report = _load_policy_inputs(policies_path(DATA))
        tactics, inputs = _read_tactics_for_assembly(DATA / "tactics.json", hypotheses, report, scenarios)
        analysis = analyze_tradeoffs(inputs, hypotheses, scenarios)
        _verify_analysis_inputs(tactics, hypotheses, scenarios)
        _save_json(path, analysis)
    except (OSError, ValueError) as exc:
        print(f"Could not analyze Toulmin trade-offs: {exc}", file=sys.stderr)
        return 2
    print(
        f"Discarded {len(analysis['discarded_tactics'])} tactics. "
        f"Marked {len(analysis['sensitivity_points'])} sensitivity points and "
        f"{len(analysis['tradeoff_points'])} trade-off points. Saved {path}."
    )
    if analysis["policies_without_tactics"]:
        print(
            f"Warning: policies without tactics: {', '.join(analysis['policies_without_tactics'])}. "
            "Return to T1 to find or derive another tactic for each policy.",
            file=sys.stderr,
        )
    return 0


def toulmin_assemble() -> int:
    path = DATA / "tactics.json"
    analysis_path = DATA / "tradeoff-analysis.json"
    stale_analysis = "tradeoff-analysis.json is stale. Run kataliarc toulmin analyze before assembling."
    try:
        config, hypotheses, scenarios, report = _load_policy_inputs(policies_path(DATA))
        rag = config.get("rag", {})
        threshold = rag.get("alternatives_warning", DEFAULT_ALTERNATIVES_WARNING) if isinstance(rag, dict) else DEFAULT_ALTERNATIVES_WARNING
        if type(threshold) is not int or threshold < 0:
            raise ValueError("rag.alternatives_warning must be a nonnegative integer")
        tactics, inputs = _read_tactics_for_assembly(path, hypotheses, report, scenarios)
        analysis = analyze_tradeoffs(inputs, hypotheses, scenarios)
        if not analysis_path.is_file():
            raise ValueError("tradeoff-analysis.json is missing. Run kataliarc toulmin analyze before assembling.")
        if load_json(analysis_path) != analysis:
            raise ValueError(stale_analysis)
        alternatives, discarded = assemble_alternatives(inputs, hypotheses, scenarios, analysis)
        if not alternatives and not discarded:
            raise ValueError("No candidate tactics remain after T2. Return to T1 to find or derive another tactic.")
        output = {
            **inputs,
            "discarded_tactics": analysis["discarded_tactics"],
            "alternatives": alternatives,
            "discarded_alternatives": discarded,
        }
        errors = validate_policy_coverage(output, hypotheses, report, scenarios=scenarios)
        if errors:
            raise ValueError("\n".join(errors))
        _verify_analysis_inputs(tactics, hypotheses, scenarios)
        if load_json(analysis_path) != analysis:
            raise ValueError(stale_analysis)
        _save_json(path, output)
    except (OSError, ValueError) as exc:
        print(f"Could not assemble Toulmin alternatives: {exc}", file=sys.stderr)
        return 2

    for interaction_id in sorted({item["interaction_id"] for item in discarded}):
        print(f"Warning: {interaction_id} caused an unresolvable mandatory conflict. The architect must review it.", file=sys.stderr)
    if len(alternatives) > threshold:
        print(
            f"Warning: {len(alternatives)} alternatives exceed rag.alternatives_warning ({threshold}). The architect should review them.",
            file=sys.stderr,
        )
    print(f"Assembled {len(alternatives)} alternatives and discarded {len(discarded)} combinations. Saved {path}.")
    return 0


def status() -> int:
    if not DATA.exists():
        print("Proyecto no inicializado. Ejecuta kataliarc init --agent codex.")
        return 1
    for name in [*FILES, *MD_FILES]:
        p = DATA / name
        print(f"{'ok' if p.exists() else 'pendiente'}  {p}")
    scenarios = []
    try:
        scenarios = load_json(DATA / "context.json").get("quality_scenarios", [])
    except ValueError:
        pass
    waiting = [s.get("id", "?") for s in scenarios if s.get("priority", "pendiente") == "pendiente"]
    if waiting:
        print("Prioridad pendiente (confirmación del cliente): " + ", ".join(waiting))
    for record in list_adrs(DATA):
        print(f"ADR {record['adr_id']}  {record['status']}  v{record['current_version']['version']}  RAG:{record.get('indexing', {}).get('status', 'NOT_REQUESTED')}")
    return 0


def rag_test(query: str, max_results: int = 3) -> int:
    """Make exactly one read-only search request to the configured ADR vector store."""
    config_path = DATA / "config.json"
    try:
        config = load_json(config_path)
    except ValueError as exc:
        print(f"Could not load KatalIArc configuration: {exc}", file=sys.stderr)
        return 2
    rag_config = config.get("rag", {}) if isinstance(config.get("rag", {}), dict) else {}
    if rag_config.get("enabled") is False:
        print("RAG is disabled in .kataliarc/config.json.", file=sys.stderr)
        return 2
    settings = load_rag_settings(config, DATA.parent)
    if not settings["vector_store_id"]:
        print("No vector store ID configured. Set OPENAI_VECTOR_STORE_ID or run init with --rag-vector-store-id.", file=sys.stderr)
        return 2
    api_key = configured_value("OPENAI_API_KEY", DATA.parent)
    if not api_key:
        print("OPENAI_API_KEY is not configured in the environment or project .env file.", file=sys.stderr)
        return 2
    if not 1 <= max_results <= 5:
        print("--max-results must be between 1 and 5 for a connection check.", file=sys.stderr)
        return 2
    try:
        results = OpenAIVectorStoreRetriever(api_key, settings["vector_store_id"]).search(query, max_results=max_results)
    except (RAGError, ValueError) as exc:
        print(f"Vector store search failed: {exc}", file=sys.stderr)
        return 1
    print(f"Vector store search succeeded; {len(results)} result(s).")
    for index, result in enumerate(results, 1):
        source = result.get("adr_id") or result.get("filename") or result.get("file_id") or "source unavailable"
        source = "".join(character for character in str(source) if character.isprintable()).replace("\n", " ").replace("\r", " ")
        score = result.get("score")
        score_text = f" (score: {score})" if score is not None else ""
        print(f"{index}. {source}{score_text}")
    if not results:
        print("The request succeeded, but no text chunks matched this query.")
    return 0


def _adr_actor(value: Optional[str]) -> str:
    return value.strip() if value and value.strip() else getpass.getuser()


def _project_id() -> str:
    path = DATA / "config.json"
    config = load_json(path)
    project_id = config.get("project_id")
    if not project_id:
        project_id = str(uuid.uuid4())
        config["project_id"] = project_id
        path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return str(project_id)


def _index_accepted_adr(adr_id: str) -> int:
    """Background worker: index only after local acceptance is already durable."""
    try:
        record = load_adr(DATA, adr_id)
        validate_adr_record(record)
        if record["status"] != "ACCEPTED":
            raise ValueError("Only ACCEPTED ADRs can be indexed.")
        config = load_json(DATA / "config.json")
        settings = load_rag_settings(config, DATA.parent)
        if not settings.get("vector_store_id"):
            raise RAGError("No vector store ID is configured.")
        api_key = configured_value("OPENAI_API_KEY", DATA.parent)
        if not api_key:
            raise RAGError("OPENAI_API_KEY is not configured.")
        update_indexing(DATA, adr_id, "PENDING")
        update_indexing(DATA, adr_id, "INDEXING")
        record = load_adr(DATA, adr_id)
        metadata = adr_metadata(record, _project_id())
        retriever = OpenAIVectorStoreRetriever(api_key, settings["vector_store_id"])
        filename = f"kataliarc-{record['adr_id']}-v{record['current_version']['version']}.md"

        def remember_file(file_id: str) -> None:
            update_indexing(DATA, adr_id, "INDEXING", file_id=file_id)

        result = retriever.index_accepted_adr(
            filename=filename,
            document=index_document_text(record),
            attributes=metadata,
            existing_file_id=record.get("indexing", {}).get("file_id"),
            on_uploaded=remember_file,
        )
        update_indexing(DATA, adr_id, "INDEXED", file_id=result["file_id"], remote={"file_id": result["file_id"], "vector_store_id": settings["vector_store_id"], "index_key": metadata["index_key"], "indexed_at": datetime.now(timezone.utc).isoformat()})
        print(f"{adr_id} remains ACCEPTED; indexing is INDEXED ({result['file_id']}).")
        return 0
    except (OSError, ValueError, RAGError) as exc:
        try:
            current = load_adr(DATA, adr_id)
            if current.get("status") == "ACCEPTED":
                update_indexing(DATA, adr_id, "FAILED", detail=str(exc))
        except (OSError, ValueError):
            pass
        print(f"{adr_id} acceptance is retained; indexing FAILED: {exc}", file=sys.stderr)
        return 1


def _queue_adr_indexing(adr_id: str, *, supersedes: Optional[str] = None) -> int:
    """Launch a detached worker and return without waiting for remote vectorization."""
    try:
        record = load_adr(DATA, adr_id)
        if record.get("status") != "ACCEPTED":
            raise ValueError("Only ACCEPTED ADRs can be queued for indexing.")
        update_indexing(DATA, adr_id, "PENDING", detail="Asynchronous indexing worker queued.")
        command = [sys.executable, "-m", "kataliarc.cli", "--index-adr-worker", adr_id]
        if supersedes:
            command.extend(("--supersede-adr-worker", supersedes))
        subprocess.Popen(
            command,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        print(f"{adr_id} is ACCEPTED; asynchronous indexing started (PENDING).")
        return 0
    except (OSError, ValueError) as exc:
        try:
            record = load_adr(DATA, adr_id)
            if record.get("status") == "ACCEPTED":
                update_indexing(DATA, adr_id, "FAILED", detail=f"Could not start asynchronous index worker: {exc}")
        except (OSError, ValueError):
            pass
        print(f"{adr_id} approval is retained; indexing worker could not start: {exc}", file=sys.stderr)
        return 1


def _supersede_remote(adr_id: str) -> None:
    """Mark a superseded local ADR in remote metadata when possible."""
    record = load_adr(DATA, adr_id)
    resources = record.get("indexing", {}).get("remote_resources", [])
    if not resources:
        return
    try:
        config = load_json(DATA / "config.json")
        settings = load_rag_settings(config, DATA.parent)
        api_key = configured_value("OPENAI_API_KEY", DATA.parent)
        if not api_key or not settings.get("vector_store_id"):
            raise RAGError("RAG credentials or vector store are not configured.")
        retriever = OpenAIVectorStoreRetriever(api_key, settings["vector_store_id"])
        attrs = adr_metadata(record, str(config.get("project_id", "unknown")))
        for item in resources:
            updated = retriever.update_attributes(item["file_id"], attrs)
            if not isinstance(updated.get("attributes"), dict) or updated["attributes"].get("decision_status") != "SUPERSEDED":
                raise RAGError("Remote ADR status update was not confirmed.")
    except (OSError, ValueError, RAGError) as exc:
        update_indexing(DATA, adr_id, "FAILED", detail=f"ADR is superseded locally; remote status update failed: {exc}")
        print(f"Warning: {adr_id} is SUPERSEDED locally, but remote retrieval metadata could not be updated.", file=sys.stderr)


def decide_action(
    *, show: Optional[str] = None, accept: Optional[str] = None, reject: Optional[str] = None,
    request_changes: Optional[str] = None, history: Optional[str] = None, retry_index: Optional[str] = None,
    actor: Optional[str] = None, note: str = "", cause: Optional[str] = None, supersedes: Optional[str] = None,
) -> int:
    selected = [("show", show), ("accept", accept), ("reject", reject), ("request changes", request_changes), ("history", history), ("retry index", retry_index)]
    actions = [(name, value) for name, value in selected if value]
    if len(actions) != 1:
        print("Choose exactly one ADR action.", file=sys.stderr)
        return 2
    action, adr_id = actions[0]
    try:
        if cause is not None and action != "request changes":
            raise ValueError("--cause requires --request-changes.")
        if action == "show":
            record = load_adr(DATA, adr_id)
            validate_adr_record(record)
            print(json.dumps({"adr_id": record["adr_id"], "status": record["status"], "version": record["current_version"]["version"], "indexing": record["indexing"], "markdown": str(adr_markdown_path(DATA, adr_id))}, indent=2, ensure_ascii=False))
            return 0
        if action == "history":
            record = load_adr(DATA, adr_id)
            print(json.dumps({
                "lifecycle": get_approval_history(DATA, adr_id),
                "approvals": record.get("approval_history", []),
                "versions": [{"version": item.get("version"), "title": item.get("title"), "created_at": item.get("created_at")} for item in record.get("versions", [])],
                "indexing_attempts": record.get("indexing", {}).get("attempts", []),
            }, indent=2, ensure_ascii=False))
            return 0
        if action == "retry index":
            record = load_adr(DATA, adr_id)
            if record.get("status") != "ACCEPTED":
                raise ValueError("Only ACCEPTED ADRs can be reindexed.")
            if record.get("indexing", {}).get("status") == "INDEXED":
                print(f"{adr_id} is already INDEXED; no duplicate was created.")
                return 0
            return _queue_adr_indexing(adr_id, supersedes=record.get("supersedes"))
        op = {"accept": "accept", "reject": "reject", "request changes": "request-changes"}[action]
        old_adr = supersedes
        if op == "accept" and old_adr:
            old_adr = old_adr.upper()
        record = transition_adr(DATA, adr_id, op, actor=_adr_actor(actor), note=note, cause=cause, supersedes=old_adr)
        if op == "request-changes" and repeated_change_cause(record):
            print(
                f"Warning: the last two change requests for {record['adr_id']} cite {cause}. "
                "Investigate the cause before redesigning.",
                file=sys.stderr,
            )
        print(f"{record['adr_id']} v{record['current_version']['version']}: {record['status']}.")
        if op == "accept":
            return _queue_adr_indexing(adr_id, supersedes=old_adr)
        return 0
    except (OSError, ValueError) as exc:
        print(f"ADR action failed: {exc}", file=sys.stderr)
        return 2


_TOULMIN_MATCH_HELP = "Busca tácticas cuyo mecanismo satisface cada política"
_TOULMIN_ANALYZE_HELP = "Descarta tácticas que dañan un escenario obligatorio o de mayor relevancia y marca los puntos de sensibilidad y trade-off de las restantes"
_TOULMIN_ASSEMBLE_HELP = "Ensambla las combinaciones de tácticas por política"
_WALTON_QUESTIONS_HELP = "Selecciona las preguntas críticas de cada argumento con las reglas S1–S5"


def build_public_help_parser() -> argparse.ArgumentParser:
    """Build the concise, user-facing help view with standard argparse formatting."""
    parser = argparse.ArgumentParser(
        prog="kataliarc help",
        description="Flujo local de apoyo a decisiones de arquitectura",
    )
    commands = parser.add_subparsers(dest="command")
    help_rows = (
        ("init", "Inicializa artefactos e integración del proyecto"),
        ("help", "Muestra los comandos disponibles"),
        ("pohl elicit", "Recoge contexto y escenarios"),
        ("pohl prioritize", "Organiza prioridades confirmadas"),
        ("toulmin design", "Propone tácticas y alternativas"),
        ("toulmin match", _TOULMIN_MATCH_HELP),
        ("toulmin analyze", _TOULMIN_ANALYZE_HELP),
        ("toulmin assemble", _TOULMIN_ASSEMBLE_HELP),
        ("walton questions", _WALTON_QUESTIONS_HELP),
        ("walton evaluate", "Responde las preguntas críticas de los argumentos"),
        ("walton decide", "Calcula valores, reglas y acciones, compara alternativas y registra el ADR"),
    )
    for command, description in help_rows:
        commands.add_parser(command, help=description)
    return parser


def build_parser() -> argparse.ArgumentParser:
    class KatalIArcParser(argparse.ArgumentParser):
        def format_help(self) -> str:
            if self.prog == "kataliarc":
                return build_public_help_parser().format_help()
            return super().format_help()

    parser = KatalIArcParser(
        prog="kataliarc",
        description="Flujo local de apoyo a decisiones de arquitectura",
    )
    parser.add_argument("--index-adr-worker", metavar="ADR_ID", help=argparse.SUPPRESS)
    parser.add_argument("--supersede-adr-worker", metavar="ADR_ID", help=argparse.SUPPRESS)
    parser.add_argument("--init", "-init", dest="command", action="store_const", const="init", help="Inicia el asistente de configuración")
    subs = parser.add_subparsers(dest="command")
    p = subs.add_parser("init", help="Inicializa artefactos e integración del proyecto")
    p.add_argument("--agent", choices=["codex", "claude", "gemini", "copilot"])
    p.add_argument("--directory", type=Path, help="Directorio del proyecto (predeterminado: directorio actual)")
    p.add_argument("--no-banner", action="store_true", help="No mostrar el banner")
    p.add_argument("--update", action="store_true", help="Actualizar archivos de integración de KatalIArc existentes")
    p.add_argument("--language", choices=["es", "en"], help="Idioma de los artefactos iniciales")
    p.add_argument("--no-music", action="store_true", help="Silencia la melodía retro durante el inicio")
    p.add_argument("--rag-vector-store-id", help="ID of an existing OpenAI vector store for Toulmin retrieval")
    p.add_argument("--global", action="store_true", dest="global_scope", help="Instala la integración en el directorio de usuario")
    subs.add_parser("validate", help="Valida JSON y trazabilidad entre artefactos")
    subs.add_parser("status", help="Muestra artefactos y prioridades pendientes")
    rag_parser = subs.add_parser("rag-test", help="Checks one read-only query against the configured ADR vector store")
    rag_parser.add_argument("--query", default="architecture decision records", help="Search text sent to the vector store")
    rag_parser.add_argument("--max-results", type=int, default=3, help="Maximum results to return (1–5)")
    doctor_parser = subs.add_parser("doctor", help="Diagnostica la instalación sin modificar archivos")
    doctor_parser.add_argument("--json", action="store_true", dest="as_json", help="Imprime resultados JSON sin color")
    doctor_parser.add_argument("--global", action="store_true", dest="global_scope", help="Diagnostica la instalación de usuario")
    update_parser = subs.add_parser("update", help="Actualiza recursos locales gestionados de forma segura")
    update_parser.add_argument("--dry-run", action="store_true", help="Muestra cambios sin escribir")
    update_parser.add_argument("--yes", "-y", action="store_true", help="Aplica cambios sin interacción")
    update_parser.add_argument("--global", action="store_true", dest="global_scope", help="Actualiza la instalación de usuario")
    p = subs.add_parser("decide", help="Manage ADR review, approval, and indexing")
    actions = p.add_mutually_exclusive_group(required=True)
    actions.add_argument("--show", metavar="ADR_ID", help="Show a persisted ADR and its lifecycle/indexing state")
    actions.add_argument("--accept", metavar="ADR_ID", help="Explicitly accept the current ADR version and queue asynchronous RAG indexing")
    actions.add_argument("--reject", metavar="ADR_ID", help="Reject an ADR proposal")
    actions.add_argument("--request-changes", metavar="ADR_ID", help="Move a proposal to UNDER_REVIEW with feedback")
    actions.add_argument("--history", metavar="ADR_ID", help="Show ADR lifecycle and approval history")
    actions.add_argument("--retry-index", metavar="ADR_ID", help="Retry indexing an accepted ADR")
    p.add_argument("--approver", help="Approval actor recorded with acceptance")
    p.add_argument("--note", default="", help="Approval/rejection/revision note")
    p.add_argument("--cause", choices=CHANGE_CAUSES, help="Reason for requesting changes")
    p.add_argument("--supersedes", help="Accepted ADR ID replaced by the newly accepted ADR")
    for role, actions in ROLE_ACTIONS.items():
        action_summary = "; ".join(f"kataliarc {role} {action}" for action in actions)
        role_parser = subs.add_parser(role, help=f"Acciones: {action_summary}")
        role_actions = role_parser.add_subparsers(dest="role_action", required=True)
        for action in actions:
            if action == "match":
                action_parser = role_actions.add_parser(action, help=_TOULMIN_MATCH_HELP, description=_TOULMIN_MATCH_HELP)
            elif action == "analyze":
                action_parser = role_actions.add_parser(action, help=_TOULMIN_ANALYZE_HELP, description=_TOULMIN_ANALYZE_HELP)
            elif action == "assemble":
                action_parser = role_actions.add_parser(action, help=_TOULMIN_ASSEMBLE_HELP, description=_TOULMIN_ASSEMBLE_HELP)
            elif action == "questions":
                action_parser = role_actions.add_parser(action, help=_WALTON_QUESTIONS_HELP, description=_WALTON_QUESTIONS_HELP)
            elif action == "decide":
                action_parser = role_actions.add_parser(action, help="Calcula las acciones, compara las alternativas y registra el ADR")
            else:
                action_parser = role_actions.add_parser(action, help=f"Invoca {role} para la fase {action}")
            if action == "design":
                action_parser.add_argument("--repo", type=Path, help="Existing system repository for read-only analysis (optional)")
                action_parser.add_argument("--no-ask", action="store_true", help="Run Toulmin without asking about prior project experience")
            if action in {"design", "match"}:
                action_parser.add_argument("--no-rag", action="store_true", help="Skip policy matching and historical ADR retrieval")

    help_parser = subs.add_parser("help", help="Muestra los comandos disponibles")
    help_parser.add_argument("topic", nargs="?", help="Comando del que se quiere ver la ayuda detallada")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "help":
        if args.topic:
            subparsers = next(action for action in parser._actions if isinstance(action, argparse._SubParsersAction))
            if args.topic not in subparsers.choices:
                parser.error(f"comando desconocido para help: {args.topic}")
            subparsers.choices[args.topic].print_help()
        else:
            parser.print_help()
        return
    if args.index_adr_worker:
        if args.supersede_adr_worker:
            _supersede_remote(args.supersede_adr_worker)
        raise SystemExit(_index_accepted_adr(args.index_adr_worker))
    if args.command is None:
        build_parser().error("se requiere un comando (por ejemplo: init, validate, status)")
    if args.command == "init":
        interactive = args.agent is None and sys.stdin.isatty() and sys.stdout.isatty()
        if args.agent is None and not interactive:
            build_parser().error("en una terminal no interactiva indica --agent; usa --directory y --language si corresponde")
        result = init(args.agent or "codex", Path.home() if args.global_scope else args.directory, overwrite=args.update, interactive=interactive, no_banner=args.no_banner, no_music=args.no_music, confirm=interactive, language=args.language, global_scope=args.global_scope, rag_vector_store_id=args.rag_vector_store_id)
    else:
        if args.command == "validate":
            result = validate()
        elif args.command == "status":
            result = status()
        elif args.command == "rag-test":
            result = rag_test(args.query, args.max_results)
        elif args.command == "doctor":
            result = run_doctor(Path.home() if args.global_scope else Path.cwd(), as_json=args.as_json)
        elif args.command == "update":
            result = run_update(Path.home() if args.global_scope else Path.cwd(), dry_run=args.dry_run, yes=args.yes)
        elif args.command == "decide":
            result = decide_action(
                show=args.show, accept=args.accept, reject=args.reject, request_changes=args.request_changes,
                history=args.history, retry_index=args.retry_index, actor=args.approver, note=args.note,
                cause=args.cause, supersedes=args.supersedes,
            )
        elif args.command in ROLE_ACTIONS:
            stage = args.role_action
            if stage == "match":
                result = toulmin_match(rag_enabled=not args.no_rag)
            elif stage == "analyze":
                result = toulmin_analyze()
            elif stage == "assemble":
                result = toulmin_assemble()
            else:
                result = run_stage(
                    stage, True, repository=getattr(args, "repo", None),
                    rag_enabled=not getattr(args, "no_rag", False), ask_user=not getattr(args, "no_ask", False),
                )
        else:
            result = 2
    raise SystemExit(result)


if __name__ == "__main__":
    main()
