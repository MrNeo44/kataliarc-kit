import json
import hashlib
from pathlib import Path
import subprocess
import sys
import io

import pytest
from jsonschema import Draft202012Validator

if sys.version_info < (3, 11):
    import tomli as tomllib
else:
    import tomllib

from kataliarc import cli
from kataliarc.providers import AgentProvider, AgentResult, CodexProvider
from kataliarc.adapters import ADAPTERS
from kataliarc.adapters.codex import CODEX_INSTRUCTIONS, CodexAdapter
from kataliarc.evaluation import evidence_ids
from kataliarc.wizard import BANNER, render_banner, select_agent


def test_init_is_idempotent_and_installs_codex_integration(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    before = (tmp_path / ".kataliarc/context.json").read_text()
    assert cli.init("codex") == 0
    assert (tmp_path / ".kataliarc/context.json").read_text() == before
    instructions = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert instructions == CODEX_INSTRUCTIONS
    assert "delegate the requested work to the matching subagent" in instructions
    skill = tmp_path / ".agents/skills/kataliarc-pohl/SKILL.md"
    assert "name: kataliarc-pohl" in skill.read_text()
    assert "description:" in skill.read_text()
    for role in ("pohl", "toulmin", "walton"):
        path = tmp_path / ".codex/agents" / f"{role}.toml"
        agent = tomllib.loads(path.read_text(encoding="utf-8"))
        assert agent["name"] == role
        assert agent["description"]
        assert f"kataliarc-{role}" in agent["developer_instructions"]


@pytest.mark.parametrize("upgrade_command", ["init", "update"])
def test_codex_upgrade_adds_and_tracks_toulmin_and_walton(tmp_path, monkeypatch, capsys, upgrade_command):
    from kataliarc.management import doctor, update

    pohl = ".codex/agents/pohl.toml"
    old_instructions = "<!-- KatalIArc managed -->\nFollow the installed skills.\n"
    instructions = tmp_path / "AGENTS.md"
    with monkeypatch.context() as legacy:
        legacy.setattr(CodexAdapter, "extra_files", {pohl: CodexAdapter.extra_files[pohl]})
        legacy.setattr(CodexAdapter, "instruction_files", {"AGENTS.md": old_instructions})
        assert cli.init("codex", tmp_path) == 0
    original_pohl = (tmp_path / pohl).read_bytes()
    missing = [".codex/agents/toulmin.toml", ".codex/agents/walton.toml"]
    assert doctor(tmp_path) == 1
    report = capsys.readouterr().out
    assert all(relative in report for relative in missing)
    if upgrade_command == "init":
        assert cli.init("codex", tmp_path) == 0
        assert instructions.read_text(encoding="utf-8") == old_instructions
    else:
        assert update(tmp_path, dry_run=True) == 0
        report = capsys.readouterr().out
        assert "UPDATE AGENTS.md" in report
        assert instructions.read_text(encoding="utf-8") == old_instructions
        for relative in missing:
            assert f"UPDATE {relative}" in report
            assert not (tmp_path / relative).exists()
        assert update(tmp_path, yes=True) == 0
        assert instructions.read_text(encoding="utf-8") == CODEX_INSTRUCTIONS
    manifest = json.loads((tmp_path / ".kataliarc/managed-files.json").read_text(encoding="utf-8"))
    for relative in missing:
        assert manifest["files"][relative] == hashlib.sha256((tmp_path / relative).read_bytes()).hexdigest()
    assert (tmp_path / pohl).read_bytes() == original_pohl
    assert doctor(tmp_path) == 0


def test_validate_accepts_empty_init(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    assert cli.validate() == 0


def test_validate_accepts_tactics_with_and_without_legacy_interactions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    artifacts = tmp_path / ".kataliarc"
    tactics_path = artifacts / "tactics.json"
    tactics = cli.load_json(tactics_path)
    legacy_key = "_".join(("pattern", "tactic", "interactions"))
    assert legacy_key not in tactics
    legacy_id = "legacy-interaction"
    legacy_tactics = {**tactics, legacy_key: [{"id": legacy_id}]}
    schema_paths = (
        Path(__file__).resolve().parents[1] / "schemas/tactics.schema.json",
        artifacts / "schemas/tactics.schema.json",
    )
    for schema_path in schema_paths:
        schema = cli.load_json(schema_path)
        assert legacy_key not in schema["properties"]
        validator = Draft202012Validator(schema)
        validator.validate(tactics)
        validator.validate(legacy_tactics)

    assert cli.validate() == 0
    tactics_path.write_text(json.dumps(legacy_tactics), encoding="utf-8")
    assert cli.validate() == 0
    context = cli.load_json(artifacts / "context.json")
    assert legacy_id not in evidence_ids(context, cli.load_json(tactics_path), artifacts)


def test_validate_accepts_source_evidence_and_legacy_entries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    context_path = Path(".kataliarc/context.json")
    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["business_needs"] = [{"evidence_status": "desconocida"}]
    context["business_goals"] = [
        "Hypothetical legacy goal",
        {
            "evidence_status": "inferencia/hipótesis",
            "assumption": "Hypothetical adoption target",
            "risk": "The target may change",
            "impact": "Capacity estimates remain provisional",
        },
    ]
    context["business_requirements"] = [
        "Hypothetical legacy requirement",
        {"provenance": "Hypothetical project brief", "evidence_status": "documentada"},
    ]
    context["architectural_context"] = {"provenance": "Hypothetical project notes"}
    context["constraints"] = ["Hypothetical legacy constraint", {"description": "Hypothetical constraint"}]
    context_path.write_text(json.dumps(context), encoding="utf-8")
    assert cli.validate() == 0


def test_validate_rejects_unknown_business_requirement_evidence_status(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    context_path = Path(".kataliarc/context.json")
    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["business_requirements"] = [{"evidence_status": "verified"}]
    context_path.write_text(json.dumps(context), encoding="utf-8")
    assert cli.validate() == 1
    assert "context.json.business_requirements[0].evidence_status" in capsys.readouterr().err


def test_validate_rejects_an_assumed_critical_source(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    path = Path(".kataliarc/context.json")
    context = json.loads(path.read_text(encoding="utf-8"))
    context["business_requirements"] = [{
        "id": "BR-01",
        "description": "Hypothetical regulatory requirement",
        "critical": True,
        "evidence_status": "inferencia/hipótesis",
    }]
    path.write_text(json.dumps(context), encoding="utf-8")
    assert cli.validate() == 1
    assert "business_requirements[0].evidence_status: critical source records cannot be assumed" in capsys.readouterr().err


@pytest.mark.parametrize("missing_field", ["risk", "impact"])
def test_validate_rejects_incomplete_noncritical_assumption(tmp_path, monkeypatch, capsys, missing_field):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    path = Path(".kataliarc/context.json")
    context = json.loads(path.read_text(encoding="utf-8"))
    source = {
        "id": "BG-01", "critical": False, "evidence_status": "inferencia/hipótesis",
        "assumption": "Hypothetical adoption target",
        "risk": "The target may change",
        "impact": "Capacity estimates remain provisional",
    }
    del source[missing_field]
    context["business_goals"] = [source]
    path.write_text(json.dumps(context), encoding="utf-8")
    assert cli.validate() == 1
    assert f"business_goals[0]: inferred source records require {missing_field}" in capsys.readouterr().err


@pytest.mark.parametrize("field", ["stimulus", "environment", "response", "response_measure"])
def test_validate_warns_only_for_unrecorded_scenario_gaps(tmp_path, monkeypatch, capsys, field):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    path = Path(".kataliarc/context.json")
    context = cli.load_json(path)
    scenario = {
        "id": "QS-01", "description": "Notify the patient", "quality_attribute": "performance",
        "priority": "pendiente", "mandatory": False, "stimulus": "The lab uploads a result.",
        "environment": "During peak hours", "response": "Notify the patient.",
        "response_measure": {"metric": "delivery time", "value": 2, "unit": "min"},
    }
    context["quality_scenarios"] = [scenario]
    capsys.readouterr()

    def validate_scenario():
        path.write_text(json.dumps(context), encoding="utf-8")
        assert cli.validate() == 0
        return capsys.readouterr().err

    assert validate_scenario() == ""
    del scenario[field]
    scenario["missing_information"] = [f"Confirm {field} with the client."]
    warning = validate_scenario()
    assert "Warning:" in warning and "QS-01" in warning and field in warning
    assert len(warning.splitlines()) == 1

    scenario["missing_information"] = [f"{field}: Clarify delivery. Checked the lab brief. Testing is pending."]
    assert validate_scenario() == ""


def test_validate_distinguishes_response_from_measure_and_preserves_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    path = Path(".kataliarc/context.json")
    context = cli.load_json(path)
    context["quality_scenarios"] = [
        {
            "id": "QS-01", "description": "Send a notice", "quality_attribute": "performance",
            "priority": "M", "priority_confirmed_by": "Lab director", "mandatory": False,
            "stimulus": "Upload", "environment": "Normal load",
            "response": "  ", "missing_information": ["response_measure: How soon must the notice arrive?"],
        },
        {
            "id": "QS-02", "description": "Display the result", "quality_attribute": "performance",
            "priority": "X", "mandatory": False, "stimulus": "Open", "environment": "Normal load",
            "response": "Display the result", "response_measure": " ",
            "missing_information": ["response: What must the portal show?"],
        },
    ]
    path.write_text(json.dumps(context), encoding="utf-8")
    assert cli.validate() == 1
    warnings = [line for line in capsys.readouterr().err.splitlines() if line.startswith("Warning:")]
    assert len(warnings) == 2
    assert "QS-01" in warnings[0] and "response" in warnings[0] and "response_measure" not in warnings[0]
    assert "QS-02" in warnings[1] and "response_measure" in warnings[1]


def test_validate_rejects_unknown_scenario_source_id(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    path = Path(".kataliarc/context.json")
    context = json.loads(path.read_text(encoding="utf-8"))
    context["architectural_context"] = {"id": "CTX-01"}
    context["quality_scenarios"] = [{
        "id": "QS-01", "description": "Hypothetical quality scenario", "quality_attribute": "availability",
        "priority": "pendiente", "mandatory": False, "source_refs": ["CTX-01", "missing-id"],
    }]
    path.write_text(json.dumps(context), encoding="utf-8")
    assert cli.validate() == 1
    assert capsys.readouterr().err.splitlines()[-1] == (
        "- context.json.quality_scenarios[0].source_refs: unknown source ID 'missing-id'"
    )


def test_validate_checks_references_and_priorities(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    ctx = Path(".kataliarc/context.json")
    data = json.loads(ctx.read_text())
    data["quality_scenarios"] = [{"id": "S1", "priority": "X"}]
    ctx.write_text(json.dumps(data))
    tactics = Path(".kataliarc/tactics.json")
    t = json.loads(tactics.read_text())
    t["scenario_arguments"] = [{"scenario_id": "S2", "claim": "x"}]
    tactics.write_text(json.dumps(t))
    assert cli.validate() == 1


def test_validate_checks_utility_tree_references_and_attribute_grouping(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    context_path = Path(".kataliarc/context.json")
    context = json.loads(context_path.read_text())
    context["quality_scenarios"] = [{
        "id": "S1", "description": "Recover within 30 seconds", "quality_attribute": "availability",
        "priority": "pendiente", "mandatory": False,
    }]
    context_path.write_text(json.dumps(context), encoding="utf-8")
    tree_path = Path(".kataliarc/utility-tree.json")
    tree_path.write_text(json.dumps({"quality_attributes": [{"name": "performance", "scenario_ids": ["S1"]}]}), encoding="utf-8")
    assert cli.validate() == 1
    tree_path.write_text(json.dumps({"quality_attributes": [{"name": "availability", "scenario_ids": ["S1"]}]}), encoding="utf-8")
    assert cli.validate() == 0


def test_validate_accepts_legacy_utility_tree_as_references_and_recommends_conversion(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    context_path = Path(".kataliarc/context.json")
    context = json.loads(context_path.read_text())
    context["quality_scenarios"] = [{
        "id": "S1", "description": "Recover within 30 seconds", "quality_attribute": "availability",
        "priority": "pendiente", "mandatory": False,
    }]
    context_path.write_text(json.dumps(context), encoding="utf-8")
    tree_path = Path(".kataliarc/utility-tree.json")
    tree_path.write_text(json.dumps({"quality_attributes": [{"name": "availability", "scenarios": [{"id": "S1", "description": "old duplicate"}]}]}), encoding="utf-8")
    assert cli.validate() == 0
    assert "convert branches to scenario_ids" in capsys.readouterr().out


def test_help_entrypoint():
    env = dict(__import__("os").environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run([sys.executable, "-m", "kataliarc.cli", "--help"], capture_output=True, text=True, env=env)
    assert result.returncode == 0
    assert "pohl elicit" in result.stdout


def test_agent_missing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    monkeypatch.setattr("kataliarc.providers.shutil.which", lambda _: None)
    assert cli.run_stage("design", True) == 2


def _prepare_design_project(tmp_path, monkeypatch, language="en"):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", tmp_path, language=language, no_banner=True, no_music=True) == 0
    artifacts = tmp_path / ".kataliarc"
    context_path = artifacts / "context.json"
    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["business_requirements"] = [{
        "id": "BR-01",
        "description": "Hypothetical compliance requirement",
        "critical": True,
        "evidence_status": "desconocida",
    }]
    context["quality_scenarios"] = [
        {"id": "QS-01", "quality_attribute": "availability", "description": "Hypothetical order recovery"},
        {"id": "QS-02", "quality_attribute": "security", "description": "Hypothetical blocked audit", "source_refs": ["BR-01"]},
        {
            "id": "QS-03", "quality_attribute": "performance", "description": "Hypothetical checkout latency",
            "missing_information": ["Confirm expected traffic"],
        },
    ]
    context_path.write_text(json.dumps(context), encoding="utf-8")
    return artifacts


def _run_design_cli(monkeypatch, artifacts, *flags):
    inputs_at_launch = []

    def run(self, agent, prompt, cwd):
        path = artifacts / "toulmin-input.json"
        inputs_at_launch.append(json.loads(path.read_text(encoding="utf-8")))
        return AgentResult(0)

    monkeypatch.setattr(AgentProvider, "run", run)
    monkeypatch.setattr(sys, "argv", ["kataliarc", "toulmin", "design", "--no-rag", *flags])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    [package] = inputs_at_launch
    return package["tacit_elicitation"]


@pytest.mark.parametrize(("language", "questions"), [
    ("en", [
        "1. Have you encountered a similar scenario? Where and in what context? (Press Enter if not)",
        "2. How did you solve it?",
        "3. What outcome did you observe?",
    ]),
    ("es", [
        "1. ¿Has visto un escenario parecido? ¿Dónde y en qué contexto? (Enter si no lo has visto)",
        "2. ¿Cómo lo resolviste?",
        "3. ¿Qué resultado observaste?",
    ]),
])
def test_design_cli_records_complete_answers_and_discards_partial_answers(tmp_path, monkeypatch, capsys, language, questions):
    artifacts = _prepare_design_project(tmp_path, monkeypatch, language)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    prompts = []
    answers = iter([
        "Hypothetical order service with two regions",
        "Routed traffic to the standby region",
        "Recovered in 30 seconds",
        "Hypothetical checkout service",
        "   ",
        "Latency decreased",
    ])

    def answer(prompt):
        prompts.append(prompt.rstrip())
        return next(answers)

    monkeypatch.setattr("builtins.input", answer)
    assert _run_design_cli(monkeypatch, artifacts) == [
        {
            "scenario_id": "QS-01",
            "status": "elicited",
            "reason": "answered",
            "project_context": "Hypothetical order service with two regions",
            "solution": "Routed traffic to the standby region",
            "observed_outcome": "Recovered in 30 seconds",
            "provenance": "user answer during kataliarc toulmin design",
            "evidence_status": "inferencia/hipótesis",
        },
        {"scenario_id": "QS-03", "status": "not_elicited", "reason": "incomplete"},
    ]
    assert prompts == questions * 2
    output = capsys.readouterr().out
    assert "QS-01 — availability\nHypothetical order recovery" in output
    assert "QS-03 — performance\nHypothetical checkout latency" in output
    assert "Hypothetical blocked audit" not in output


@pytest.mark.parametrize("answer", ["No", "", "  ", "n.", "NUNCA!", "Ninguno…", "Never.", "NONE?!"])
def test_design_skips_followups_only_for_the_unseen_scenario(tmp_path, monkeypatch, answer):
    artifacts = _prepare_design_project(tmp_path, monkeypatch, "es")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    prompts = []
    context = "No en este rubro, pero sí en un banco"
    answers = iter([answer, context, "Agregamos una réplica.", "La consulta tardó un segundo."])

    def respond(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr("builtins.input", respond)
    first, following = _run_design_cli(monkeypatch, artifacts)
    assert [prompt.split(".")[0] for prompt in prompts] == ["1", "1", "2", "3"]
    assert first == {"scenario_id": "QS-01", "status": "not_elicited", "reason": "not_seen"}
    assert following["scenario_id"] == "QS-03"
    assert following["status"] == "elicited"
    assert following["project_context"] == context


@pytest.mark.parametrize(("solution", "outcome"), [
    ("No.", "Recovery took a minute"),
    ("Switched regions", "NONE!"),
    ("Switched regions", ""),
])
def test_design_discards_incomplete_experience(monkeypatch, solution, outcome):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    answers = iter(["An order service", solution, outcome])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    scenarios = [{"id": "QS-01", "scenario_readiness": "ready"}]
    assert cli._elicit_tacit_knowledge(scenarios, "en", ask_user=True) == [
        {"scenario_id": "QS-01", "status": "not_elicited", "reason": "incomplete"},
    ]


@pytest.mark.parametrize(("stdin_is_tty", "stdout_is_tty", "flags"), [
    (True, True, ["--no-ask"]),
    (False, True, []),
    (True, False, []),
])
def test_design_cli_skips_elicitation(tmp_path, monkeypatch, stdin_is_tty, stdout_is_tty, flags):
    artifacts = _prepare_design_project(tmp_path, monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: stdin_is_tty)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: stdout_is_tty)
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail(f"Unexpected question: {prompt}"))

    assert _run_design_cli(monkeypatch, artifacts, *flags) == [
        {"scenario_id": "QS-01", "status": "not_elicited", "reason": "not_asked"},
        {"scenario_id": "QS-03", "status": "not_elicited", "reason": "not_asked"},
    ]


@pytest.mark.parametrize("language", ["en", "es"])
def test_new_project_design_skips_repository_by_default(tmp_path, monkeypatch, capsys, language):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", tmp_path, language=language, no_banner=True, no_music=True) == 0
    artifacts = tmp_path / ".kataliarc"
    monkeypatch.setattr("kataliarc.toulmin.analyze_repository", lambda *a, **kw: pytest.fail("Unexpected scan"))
    prompts = []

    def run(self, agent, prompt, cwd):
        prompts.append(prompt)
        return AgentResult(0)

    monkeypatch.setattr(AgentProvider, "run", run)
    monkeypatch.setattr(sys, "argv", ["kataliarc", "toulmin", "design", "--no-ask", "--no-rag"])
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 0
    output = capsys.readouterr()
    [prompt] = prompts
    data = (artifacts / "toulmin-input.json").read_text()
    assert "repository" not in json.loads(data)
    assert not (artifacts / "repository-analysis.json").exists()
    assert "REPO-" not in data + prompt + output.out + output.err
    for word in ("repository", "repositorio", "findings", "hallazgos"):
        assert word not in (prompt + output.out + output.err).lower()


@pytest.mark.parametrize("snapshot", ["managed", "legacy", "user"])
def test_design_without_repo_retires_old_findings(tmp_path, monkeypatch, snapshot):
    artifacts = _prepare_design_project(tmp_path, monkeypatch)
    (tmp_path / "service.py").write_text("def handle_request(): pass\n")
    _run_design_cli(monkeypatch, artifacts, "--repo", str(tmp_path), "--no-ask")
    path = artifacts / "repository-analysis.json"
    analysis = cli.load_json(path)
    [finding] = analysis["findings"]
    assert finding["source"]["path"] == "service.py"
    assert finding["id"] in evidence_ids({}, {}, artifacts)
    if snapshot != "managed":
        del analysis["managed_by"]
        if snapshot == "user":
            analysis["note"] = "User edits"
        path.write_text(json.dumps(analysis))
    before = path.read_bytes()

    _run_design_cli(monkeypatch, artifacts, "--no-ask")
    assert finding["id"] not in evidence_ids({}, {}, artifacts)
    assert "REPO-" not in (artifacts / "toulmin-input.json").read_text()
    if snapshot == "user":
        assert path.read_bytes() == before
    else:
        assert not path.exists()


def test_design_cli_stops_asking_after_eof(tmp_path, monkeypatch):
    artifacts = _prepare_design_project(tmp_path, monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    answers = iter(["Hypothetical prior case", EOFError()])

    def answer(prompt):
        response = next(answers)
        if isinstance(response, EOFError):
            raise response
        return response

    monkeypatch.setattr("builtins.input", answer)
    assert _run_design_cli(monkeypatch, artifacts) == [
        {"scenario_id": "QS-01", "status": "not_elicited", "reason": "incomplete"},
        {"scenario_id": "QS-03", "status": "not_elicited", "reason": "not_asked"},
    ]


def test_pohl_field_guide_and_skill_copies():
    package = Path(cli.__file__).parent
    process = (package / "resources/metamodel/process.md").read_text(encoding="utf-8")
    step = process.split("\n4. ", 1)[1].split("\n5. ", 1)[0]
    guide = step.split("Field guide", 1)[1]
    fields = {
        "business_needs.description", "business_goals.description", "success_measure",
        "business_requirements.description", "architectural_context", "constraints.description", "mandatory",
        "source", "stimulus", "artifact", "environment", "response", "response_measure", "acceptance_criteria",
    }
    for field in fields:
        assert f"`{field}`" in guide
    installed = package.parents[1] / ".agents/skills/kataliarc-pohl/SKILL.md"
    template = package / "templates/skills/pohl/SKILL.md"
    assert installed.read_bytes() == template.read_bytes()
    instructions = template.read_text(encoding="utf-8").split("\n3. ", 1)[1].split("\n4. ", 1)[0]
    assert "Field guide" in instructions and "process.md" in instructions
    assert "Hypothetical example" in instructions
    assert "When the lab uploads a result, the patient gets a notice." in instructions
    assert "Within how many minutes must the notice arrive?" in instructions
    assert "| Field | What to look for |" not in instructions
    for prompts in (cli.PROMPTS, cli.PROMPTS_EN):
        assert ".kataliarc/metamodel/process.md" in prompts["elicit"]


@pytest.mark.parametrize("provider", ["codex", "gemini"])
def test_elicitation_routes_to_pohl_subagent_only_in_codex(tmp_path, monkeypatch, provider):
    assert cli.init(provider, tmp_path, language="en") == 0
    calls = []

    def run(self, agent, prompt, cwd):
        calls.append((agent, prompt, cwd))
        return AgentResult(0)

    monkeypatch.setattr(AgentProvider, "run", run)
    assert cli.run_stage("elicit", True) == 0
    [(agent, prompt, cwd)] = calls
    assert (agent, cwd) == (provider, tmp_path)
    if provider == "codex":
        assert prompt.startswith("Delegate the phase below to the `pohl` subagent")
        assert "apply the `kataliarc-pohl` skill" in prompt
        assert prompt.endswith(cli.PROMPTS_EN["elicit"])
    else:
        assert prompt == cli.PROMPTS_EN["elicit"]


def test_codex_adapter_simulated(tmp_path, monkeypatch):
    monkeypatch.setattr("kataliarc.providers.shutil.which", lambda _: "/usr/bin/codex")
    calls = []

    class Result:
        returncode = 0

    def fake_run(args, cwd, check):
        calls.append((args, cwd, check))
        return Result()

    monkeypatch.setattr("kataliarc.providers.subprocess.run", fake_run)
    result = CodexProvider().run("revise artifacts", tmp_path)
    assert result.returncode == 0
    assert calls == [(["/usr/bin/codex", "exec", "revise artifacts"], tmp_path, False)]


def test_banner_exact_and_disabled():
    class TTY(io.StringIO):
        @property
        def encoding(self):
            return "utf-8"
        def isatty(self):
            return True
    stream = TTY()
    render_banner(stream)
    assert stream.getvalue() == BANNER + "\n\n"
    hidden = TTY()
    render_banner(hidden, enabled=False)
    assert hidden.getvalue() == ""


def test_selector_non_tty_choices():
    output = io.StringIO()
    assert select_agent(io.StringIO("3\n"), output) == "gemini"
    assert "OpenAI Codex" in output.getvalue()


def test_selector_arrow_navigation(monkeypatch):
    import kataliarc.wizard as wizard
    from prompt_toolkit.keys import Keys

    class FakeEvent:
        def __init__(self, app): self.app = app

    class FakeApplication:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            FakeApplication.last_app = self
        def run(self):
            bindings = self.kwargs["key_bindings"]
            down = bindings.get_bindings_for_keys((Keys.Down,))[0]
            down.handler(FakeEvent(self))
            control = self.kwargs["layout"].container.content
            fragments = control.text()
            self.rendered_after_down = "".join(fragment[1] for fragment in fragments)
            enter = bindings.get_bindings_for_keys((Keys.Enter,))[0]
            enter.handler(FakeEvent(self))
            return self.result
        def exit(self, *, result=None, exception=None): self.result = result

    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setattr(wizard, "detect_agents", lambda: {"codex": "/bin/codex", "claude": None, "gemini": None, "copilot": "/bin/copilot"})
    monkeypatch.setattr(wizard, "Application", FakeApplication)

    class TerminalInput:
        def isatty(self): return True

    assert select_agent(TerminalInput(), io.StringIO()) == "claude"
    assert "● Claude Code (not installed)" in FakeApplication.last_app.rendered_after_down


def test_each_adapter_installs_native_skills_and_preserves_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    roots = {"codex": ".agents/skills", "claude": ".claude/skills", "gemini": ".gemini/skills", "copilot": ".github/skills"}
    for agent, skill_root in roots.items():
        target = tmp_path / skill_root / "kataliarc-pohl" / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("custom", encoding="utf-8")
        assert cli.init(agent) == 0
        assert target.read_text(encoding="utf-8") == "custom"
        assert (tmp_path / skill_root / "kataliarc-walton" / "SKILL.md").exists()
        assert json.loads((tmp_path / ".kataliarc/config.json").read_text())["agent"] == agent
    assert (tmp_path / "CLAUDE.md").exists()
    assert (tmp_path / "GEMINI.md").exists()
    assert (tmp_path / ".gemini/commands/kataliarc/status.toml").exists()
    assert (tmp_path / ".github/agents/kataliarc-review.agent.md").exists()
    assert tomllib.loads((tmp_path / ".gemini/commands/kataliarc/status.toml").read_text())["prompt"]
    copilot_agent = (tmp_path / ".github/agents/kataliarc-review.agent.md").read_text()
    assert copilot_agent.startswith("---\nname: kataliarc-review\ndescription:")
    assert "\n---\n" in copilot_agent


def test_skill_frontmatter_and_provider_specific_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for agent, adapter in ADAPTERS.items():
        assert cli.init(agent) == 0
        skill = tmp_path / adapter().skill_root / "kataliarc-walton" / "SKILL.md"
        content = skill.read_text(encoding="utf-8")
        assert content.startswith("---\nname: kataliarc-walton\ndescription:")
        assert "\n---\n" in content
        assert not (tmp_path / adapter().skill_root / "kataliarc-kazman").exists()


def test_init_noninteractive_no_banner_and_idempotent_user_data(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)
    assert cli.init("codex", no_banner=False) == 0
    context = tmp_path / ".kataliarc/context.json"
    context.write_text('{"preserved": true}\n', encoding="utf-8")
    custom = tmp_path / "AGENTS.md"
    custom.write_text("custom instructions\n", encoding="utf-8")
    assert cli.init("codex") == 0
    assert json.loads(context.read_text())["preserved"] is True
    assert custom.read_text() == "custom instructions\n"


def test_init_update_preserves_customized_skills_and_updates_managed_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.init("gemini") == 0
    managed = tmp_path / "GEMINI.md"
    managed.write_text(managed.read_text() + "\nold generated text\n", encoding="utf-8")
    custom = tmp_path / ".gemini/skills/kataliarc-pohl/SKILL.md"
    custom.write_text("my edited skill", encoding="utf-8")
    user_file = tmp_path / "GEMINI.md.user-backup"
    user_file.write_text("untouched", encoding="utf-8")
    assert cli.init("gemini", overwrite=True) == 0
    assert "old generated text" not in managed.read_text(encoding="utf-8")
    assert custom.read_text(encoding="utf-8") == "my edited skill"
    assert user_file.read_text(encoding="utf-8") == "untouched"


def test_agent_provider_commands_and_missing_tool(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr("kataliarc.providers.shutil.which", lambda name: f"/bin/{name}")

    class Result:
        returncode = 0

    monkeypatch.setattr("kataliarc.providers.subprocess.run", lambda args, cwd, check: (calls.append(args) or Result()))
    for key, prefix in {"codex": "exec", "claude": "-p", "gemini": "-p", "copilot": "-p"}.items():
        assert AgentProvider().run(key, "prompt", tmp_path).returncode == 0
        assert calls[-1][1] == prefix
    monkeypatch.setattr("kataliarc.providers.shutil.which", lambda _: None)
    assert AgentProvider().run("gemini", "prompt", tmp_path).returncode == 2


def test_cli_init_flag_and_commands_help(tmp_path):
    env = dict(__import__("os").environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    init = subprocess.run([sys.executable, "-m", "kataliarc.cli", "init", "--agent", "claude", "--directory", str(tmp_path), "--no-banner"], capture_output=True, text=True, env=env)
    assert init.returncode == 0
    help_result = subprocess.run([sys.executable, "-m", "kataliarc.cli", "--help"], capture_output=True, text=True, env=env)
    assert help_result.returncode == 0
    for command in ("init", "pohl elicit", "toulmin design", "walton questions", "walton decide"):
        assert command in help_result.stdout
    for command in ("validate", "status", "decide", "doctor", "update"):
        topic = subprocess.run([sys.executable, "-m", "kataliarc.cli", "help", command], capture_output=True, text=True, env=env)
        assert topic.returncode == 0
        assert f"kataliarc {command}" in topic.stdout
    assert "kazman" not in help_result.stdout
    for retired_alias in ("elicit", "prioritize", "design", "evaluate", "review"):
        assert "{" + retired_alias not in help_result.stdout


def test_doctor_json_and_update_dry_run_and_conflict_preservation(tmp_path, monkeypatch, capsys):
    from kataliarc.management import doctor, update
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    capsys.readouterr()
    assert doctor(tmp_path, as_json=True) == 0
    result = json.loads(capsys.readouterr().out)
    assert all(item["status"] in {"OK", "WARNING", "ERROR"} for item in result)
    skill = tmp_path / ".agents/skills/kataliarc-pohl/SKILL.md"
    skill.write_text("my local customization", encoding="utf-8")
    original = skill.read_text(encoding="utf-8")
    agent = tmp_path / ".codex/agents/walton.toml"
    custom_agent = agent.read_text(encoding="utf-8") + "\n# My local customization\n"
    agent.write_text(custom_agent, encoding="utf-8")
    assert update(tmp_path, dry_run=True, yes=True) == 0
    assert skill.read_text(encoding="utf-8") == original
    assert agent.read_text(encoding="utf-8") == custom_agent
    assert update(tmp_path, yes=True) == 0
    assert skill.read_text(encoding="utf-8") == original
    assert agent.read_text(encoding="utf-8") == custom_agent
    report = capsys.readouterr().out
    assert "CONFLICT (preserved) .agents/skills/kataliarc-pohl/SKILL.md" in report
    assert "CONFLICT (preserved) .codex/agents/walton.toml" in report


def test_doctor_is_read_only_and_configures_knowledge_paths(tmp_path, monkeypatch):
    from kataliarc.management import doctor
    monkeypatch.chdir(tmp_path)
    assert cli.init("gemini", language="en") == 0
    config = json.loads((tmp_path / ".kataliarc/config.json").read_text())
    config["knowledge_sources"] = [{"type": "local", "path": str(tmp_path / "missing"), "evidence_status": "unverified"}]
    (tmp_path / ".kataliarc/config.json").write_text(json.dumps(config))
    manifest = (tmp_path / ".kataliarc/managed-files.json").read_bytes()
    assert doctor(tmp_path) == 0
    assert (tmp_path / ".kataliarc/managed-files.json").read_bytes() == manifest


def test_update_updates_packaged_resources_and_backs_up(tmp_path, monkeypatch):
    from kataliarc.management import update
    monkeypatch.chdir(tmp_path)
    assert cli.init("claude") == 0
    managed = tmp_path / ".kataliarc/schemas/context.schema.json"
    resource = Path(cli.__file__).resolve().parent / "resources/schemas/context.schema.json"
    original = resource.read_bytes()
    resource.write_bytes(original + b"\n")
    try:
        assert update(tmp_path, yes=True) == 0
    finally:
        resource.write_bytes(original)
    assert managed.with_name("context.schema.json.kataliarc-backup").is_file()


def test_update_installs_new_packaged_model_in_existing_project(tmp_path, capsys):
    from kataliarc.management import update

    assert cli.init("codex", tmp_path) == 0
    relative = ".kataliarc/metamodel/iso-25010-2023.json"
    model = tmp_path / relative
    expected = model.read_bytes()
    model.unlink()
    manifest_path = tmp_path / ".kataliarc/managed-files.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["files"][relative]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    context = tmp_path / ".kataliarc/context.json"
    original_context = context.read_bytes()

    assert update(tmp_path, dry_run=True) == 0
    assert f"UPDATE {relative}" in capsys.readouterr().out
    assert not model.exists()
    assert update(tmp_path, yes=True) == 0
    assert model.read_bytes() == expected
    assert json.loads(manifest_path.read_text(encoding="utf-8"))["files"][relative] == hashlib.sha256(expected).hexdigest()
    assert context.read_bytes() == original_context


def test_update_removes_unmodified_obsolete_kazman_skill(tmp_path, monkeypatch, capsys):
    from kataliarc.management import update
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    capsys.readouterr()
    legacy_skill = tmp_path / ".agents/skills/kataliarc-kazman/SKILL.md"
    legacy_skill.parent.mkdir(parents=True)
    legacy_skill.write_text("<!-- KatalIArc managed -->\nold skill", encoding="utf-8")
    manifest_path = tmp_path / ".kataliarc/managed-files.json"
    manifest = json.loads(manifest_path.read_text())
    rel = str(legacy_skill.relative_to(tmp_path))
    manifest["files"][rel] = hashlib.sha256(legacy_skill.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    assert update(tmp_path, yes=True) == 0
    assert not legacy_skill.exists()
    assert rel not in json.loads(manifest_path.read_text())["files"]


def test_update_archives_the_retired_managed_walton_resources(tmp_path, monkeypatch):
    import hashlib

    from kataliarc.management import update

    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    manifest_path = tmp_path / ".kataliarc/managed-files.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    paths = [".kataliarc/metamodel/walton-rubric.json", ".kataliarc/schemas/walton-rubric.schema.json"]
    for name in paths:
        resource = tmp_path / name
        resource.write_text("{}", encoding="utf-8")
        manifest["files"][name] = hashlib.sha256(resource.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert update(tmp_path, yes=True) == 0
    for name in paths:
        assert not (tmp_path / name).exists()
        assert (tmp_path / f"{name}.kataliarc-backup").read_text(encoding="utf-8") == "{}"
    assert (tmp_path / ".kataliarc/metamodel/walton-schemes.json").is_file()


def test_cli_all_workflow_commands_and_noninteractive_guard(tmp_path):
    env = dict(__import__("os").environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    init = subprocess.run([sys.executable, "-m", "kataliarc.cli", "init", "--agent", "copilot", "--directory", str(tmp_path), "--language", "en"], capture_output=True, text=True, env=env)
    assert init.returncode == 0
    for command in ("validate", "status"):
        result = subprocess.run([sys.executable, "-m", "kataliarc.cli", command], cwd=tmp_path, capture_output=True, text=True, env=env)
        assert result.returncode == 0, f"{command}: {result.stderr}"
    for role, action in (
        ("pohl", "elicit"), ("pohl", "prioritize"), ("toulmin", "design"),
        ("walton", "questions"), ("walton", "evaluate"), ("walton", "decide"),
    ):
        result = subprocess.run([sys.executable, "-m", "kataliarc.cli", role, action, "--help"], cwd=tmp_path, capture_output=True, text=True, env=env)
        assert result.returncode == 0, f"{role} {action}: {result.stderr}"
    questions = subprocess.run(
        [sys.executable, "-m", "kataliarc.cli", "walton", "questions"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
    )
    assert questions.returncode == 0, questions.stderr
    assert json.loads((tmp_path / ".kataliarc/walton-questions.json").read_text())["arguments"] == []
    assert subprocess.run([sys.executable, "-m", "kataliarc.cli", "kazman", "evaluate"], cwd=tmp_path, capture_output=True, text=True, env=env).returncode == 2
    for retired_alias in ("elicit", "prioritize", "design", "evaluate", "review"):
        result = subprocess.run([sys.executable, "-m", "kataliarc.cli", retired_alias], cwd=tmp_path, capture_output=True, text=True, env=env)
        assert result.returncode == 2, f"legacy alias {retired_alias} is still registered"
    assert subprocess.run([sys.executable, "-m", "kataliarc.cli", "decide", "--help"], cwd=tmp_path, capture_output=True, text=True, env=env).returncode == 0
    assert subprocess.run([sys.executable, "-m", "kataliarc.cli", "doctor", "--json"], cwd=tmp_path, capture_output=True, text=True, env=env).returncode == 0
    assert subprocess.run([sys.executable, "-m", "kataliarc.cli", "update", "--dry-run"], cwd=tmp_path, capture_output=True, text=True, env=env).returncode == 0
    missing = subprocess.run([sys.executable, "-m", "kataliarc.cli", "init"], cwd=tmp_path, input="", capture_output=True, text=True, env=env)
    assert missing.returncode == 2
    assert "indica --agent" in missing.stderr


def test_global_install_uses_user_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert cli.init("codex", tmp_path, global_scope=True) == 0
    assert (tmp_path / ".agents/skills/kataliarc-pohl/SKILL.md").is_file()
    assert (tmp_path / ".codex/AGENTS.md").read_text(encoding="utf-8") == CODEX_INSTRUCTIONS
    for role in ("pohl", "toulmin", "walton"):
        assert (tmp_path / ".codex/agents" / f"{role}.toml").is_file()
    config = json.loads((tmp_path / ".kataliarc/config.json").read_text())
    assert config["scope"] == "user"


def test_old_business_problem_field_requires_explicit_rename(tmp_path, monkeypatch, capsys):
    root = _prepare_design_project(tmp_path, monkeypatch)
    path = root / "context.json"
    context = cli.load_json(path)
    context["business_problems"] = []
    path.write_text(json.dumps(context))
    assert cli.validate() != 0
    assert "business_problems to business_needs" in capsys.readouterr().err
    assert cli.run_stage("design", True) != 0
    assert "business_problems to business_needs" in capsys.readouterr().err
    assert "business_problems" in cli.load_json(path)


@pytest.mark.parametrize(
    "priority, confirmed_by, warning, status",
    [
        ("A", None, True, "pending"),
        ("M", "", True, "pending"),
        ("B", "   ", True, "pending"),
        ("A", "Alex Rivera", False, "confirmed"),
        ("M", "Lab director", False, "confirmed"),
        ("B", "Client representative", False, "confirmed"),
        ("pendiente", None, False, "pending"),
        ("pendiente", "Lab director", False, "pending"),
    ],
)
def test_scenario_priority_confirmation(tmp_path, monkeypatch, capsys, priority, confirmed_by, warning, status):
    from kataliarc.toulmin import collect_scenarios

    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    root = Path(".kataliarc")
    path = root / "context.json"
    context = cli.load_json(path)
    scenario = {
        "id": "QS-01", "description": "Notify the patient", "quality_attribute": "performance",
        "priority": priority, "mandatory": False, "stimulus": "Upload", "environment": "Peak load",
        "response": "Send the notice", "response_measure": "Within two minutes",
    }
    if confirmed_by is not None:
        scenario["priority_confirmed_by"] = confirmed_by
    context["quality_scenarios"] = [scenario]
    path.write_text(json.dumps(context))
    capsys.readouterr()
    assert cli.validate() == 0
    stderr = capsys.readouterr().err
    if warning:
        assert "Warning:" in stderr and "QS-01" in stderr and "priority_confirmed_by" in stderr
    else:
        assert stderr == ""

    scenarios, _, _ = collect_scenarios(root)
    assert scenarios[0]["customer_confirmation_status"] == status

    # Ignore stale status values that a project may have saved in context.json.
    scenario["customer_confirmation_status"] = "pending" if status == "confirmed" else "confirmed"
    path.write_text(json.dumps(context))
    scenarios, _, _ = collect_scenarios(root)
    assert scenarios[0]["customer_confirmation_status"] == status


def test_scenario_difficulty_is_optional_and_validated(tmp_path, monkeypatch, capsys):
    from kataliarc.toulmin import collect_scenarios

    root = _prepare_design_project(tmp_path, monkeypatch)
    path = root / "context.json"
    context = cli.load_json(path)
    context["quality_scenarios"][1]["difficulty"] = "A"
    path.write_text(json.dumps(context))
    scenarios, _, _ = collect_scenarios(root)
    assert [s["difficulty"] for s in scenarios] == ["pendiente", "A", "pendiente"]
    assert cli._context_source_errors(context) == []
    context["quality_scenarios"][0]["difficulty"] = "X"
    path.write_text(json.dumps(context))
    assert cli.run_stage("design", True) == 2
    assert "difficulty" in capsys.readouterr().err


def test_managed_role_instructions_and_schema_copies_match_the_package():
    from kataliarc.adapters.codex import CodexAdapter

    source = Path(cli.__file__).parent
    root = source.parents[1]
    for role in ("pohl", "toulmin", "walton"):
        installed = root / f".agents/skills/kataliarc-{role}/SKILL.md"
        assert installed.read_bytes() == (source / f"templates/skills/{role}/SKILL.md").read_bytes()
    for name, body in {**CodexAdapter.instruction_files, **CodexAdapter.extra_files}.items():
        assert (root / name).read_text() == body
    for schema in (source / "resources/schemas").glob("*.schema.json"):
        assert (root / "schemas" / schema.name).read_bytes() == schema.read_bytes()
