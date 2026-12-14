from copy import deepcopy
import json
from pathlib import Path

import pytest

from kataliarc import cli, evaluation
from kataliarc.adr import load_adr
from kataliarc.evaluation import SCHEMES_VERSION, argument_value, finalize_evaluation, load_schemes, validate_evaluation, validate_schemes


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def example():
    return json.loads((ROOT / "examples/walton-combination.json").read_text(encoding="utf-8"))


def _inputs(example):
    return example["context"], example["tactics"]


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def _answers(result):
    answer = {"cq_id": "CQ1", "answer": "Hypothetical answer.", "result": result, "evidence_refs": []}
    if result == "DEFEATED":
        answer["evidence_refs"] = [{"kind": "DIRECTA", "reference": "EV-LOAD"}]
    if result == "MITIGATED":
        answer["mitigation"] = "Stagger replica warm-up."
    return [answer, {**answer, "cq_id": "CQ2"}]


def _initialize(tmp_path, monkeypatch, example):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", language="en") == 0
    root = tmp_path / ".kataliarc"
    for name in ("context", "tactics", "evaluation", "utility_tree"):
        data = example[name]
        filename = name.replace("_", "-") + ".json"
        if filename in cli.FILES:
            data = {**cli.FILES[filename], **data}
        _write(root / filename, data)
    return root


def test_schemes_have_their_sources_and_questions():
    catalog = load_schemes()
    assert catalog["version"] == SCHEMES_VERSION
    expected = {
        "tactic": ("2016", 2), "scenario": ("2016", 3), "compensation": ("2016", 4),
        "weakening": ("2016", 3), "expert_opinion": ("2008", 3), "analogy": ("2008", 3),
    }
    assert {scheme["id"] for scheme in catalog["schemes"]} == set(expected)
    for scheme in catalog["schemes"]:
        year, count = expected[scheme["id"]]
        assert year in scheme["source"]["reference"]
        assert scheme["source"]["url"].startswith("https://")
        assert scheme["premises"] and scheme["conclusion"]
        assert [question["id"] for question in scheme["critical_questions"]] == [f"CQ{i}" for i in range(1, count + 1)]
    catalog["schemes"][0]["critical_questions"].append(catalog["schemes"][0]["critical_questions"][0])
    assert any("CQ IDs must be distinct" in error for error in validate_schemes(catalog))


@pytest.mark.parametrize(("result", "value", "action", "rule"), [
    ("DEFEATED", "NO_CUMPLE", "DESCARTAR", "R1"),
    ("OPEN", "INCIERTO", "POSPONER", "R2"),
    ("MITIGATED", "REQUIERE_AJUSTE", "MODIFICAR", "R3"),
    ("SATISFIED", "CUMPLE", "MANTENER", "R4"),
])
def test_argument_values_and_actions(example, result, value, action, rule):
    answers = _answers(result)
    assert argument_value(answers) == value
    example["evaluation"]["assessments"][0]["argument_assessments"][0]["answers"] = answers
    [record] = finalize_evaluation(example["evaluation"], *_inputs(example))["alternative_results"]
    assert (record["value"], record["action"], record["rule"]) == (value, action, rule)


def test_every_argument_and_cq_must_be_assessed_exactly_once(example):
    draft = example["evaluation"]
    [argument] = draft["assessments"][0]["argument_assessments"]
    argument["answers"].pop()
    with pytest.raises(ValueError, match="missing CQ answers: CQ2"):
        finalize_evaluation(draft, *_inputs(example))
    argument["answers"].append(deepcopy(argument["answers"][0]))
    assert any("duplicate answer to CQ1" in error for error in validate_evaluation(draft, *_inputs(example)))
    draft["assessments"][0]["argument_assessments"] = []
    with pytest.raises(ValueError, match="missing arguments: ARG-01"):
        finalize_evaluation(draft, *_inputs(example))


def test_defeated_needs_direct_evidence_and_all_refs_must_resolve(example):
    draft = example["evaluation"]
    answers = _answers("DEFEATED")
    draft["assessments"][0]["argument_assessments"][0]["answers"] = answers
    answers[0]["evidence_refs"] = [{"kind": "ANALOGIA", "reference": "EV-LOAD"}]
    with pytest.raises(ValueError, match="evidence_refs"):
        finalize_evaluation(draft, *_inputs(example))
    answers[0]["evidence_refs"] = [{"kind": "DIRECTA", "reference": "EV-MISSING"}]
    with pytest.raises(ValueError, match="unknown evidence 'EV-MISSING'"):
        finalize_evaluation(draft, *_inputs(example))


def test_mitigated_answer_requires_a_concrete_mitigation(example):
    del example["evaluation"]["assessments"][0]["argument_assessments"][0]["answers"][1]["mitigation"]
    with pytest.raises(ValueError, match="mitigation"):
        finalize_evaluation(example["evaluation"], *_inputs(example))


def test_worst_value_consolidates_at_all_levels(example):
    draft = example["evaluation"]
    args = draft["assessments"][0]["argument_assessments"]
    example["tactics"]["scenario_arguments"].append({"id": "ARG-03", "scenario_id": "QS-01", "alternative_id": "ALT-003"})
    args.append({"argument_ref": "ARG-03", "scheme": "tactic", "answers": _answers("OPEN")})
    scenario_two = draft["assessments"][1]["argument_assessments"][0]["answers"]
    scenario_two[0] = _answers("DEFEATED")[0]
    [record] = finalize_evaluation(draft, *_inputs(example))["alternative_results"]
    assert record["scenario_results"][0]["argument_results"] == [
        {"argument_ref": "ARG-01", "value": "REQUIERE_AJUSTE"}, {"argument_ref": "ARG-03", "value": "INCIERTO"},
    ]
    assert [item["value"] for item in record["scenario_results"]] == ["INCIERTO", "NO_CUMPLE"]
    assert record["value"] == "NO_CUMPLE"


def test_comparison_keeps_survivors_and_reports_crossing_scenario_values(example):
    scenario_ids = ["QS-01", "QS-02"]
    results = [("SATISFIED", "MITIGATED"), ("MITIGATED", "SATISFIED"), ("DEFEATED", "SATISFIED")]
    tactics = example["tactics"]
    tactics.update(alternatives=[], scenario_arguments=[])
    assessments = []
    for number, outcomes in enumerate(results, start=1):
        alternative_id = f"ALT-0{number}"
        tactics["alternatives"].append({"id": alternative_id, "tactic_ids": ["T-CACHE"]})
        for sid, result in zip(scenario_ids, outcomes):
            ref = f"ARG-{alternative_id}-{sid}"
            tactics["scenario_arguments"].append({"id": ref, "alternative_id": alternative_id, "scenario_id": sid})
            assessments.append({
                "alternative_id": alternative_id, "scenario_id": sid,
                "argument_assessments": [{"argument_ref": ref, "scheme": "tactic", "answers": _answers(result)}],
            })
    evaluation = finalize_evaluation({"schemes_version": SCHEMES_VERSION, "assessments": assessments}, *_inputs(example))
    assert evaluation["comparison"] == {
        "scenarios": [
            {"scenario_id": "QS-01", "alternatives": {"ALT-01": "CUMPLE", "ALT-02": "REQUIERE_AJUSTE"}},
            {"scenario_id": "QS-02", "alternatives": {"ALT-01": "REQUIERE_AJUSTE", "ALT-02": "CUMPLE"}},
        ],
        "tradeoffs": [{
            "left_alternative_id": "ALT-01", "right_alternative_id": "ALT-02",
            "left_better_scenario_ids": ["QS-01"], "right_better_scenario_ids": ["QS-02"],
        }],
    }


def test_scenarios_without_arguments_stay_uncertain_and_blocked_scenarios_are_excluded(example):
    context, tactics = _inputs(example)
    context["business_requirements"] = [{"id": "BR-01", "critical": True, "evidence_status": "desconocida"}]
    context["quality_scenarios"][1]["source_refs"] = ["BR-01"]
    context["quality_scenarios"].append({"id": "QS-03", "priority": "pendiente"})
    draft = example["evaluation"]
    with pytest.raises(ValueError, match="blocked scenario"):
        finalize_evaluation(draft, context, tactics)
    draft["assessments"].pop()
    with pytest.raises(ValueError, match="coverage: ALT-003/QS-03"):
        finalize_evaluation(draft, context, tactics)
    draft["assessments"].append({"alternative_id": "ALT-003", "scenario_id": "QS-03", "argument_assessments": []})
    [result] = finalize_evaluation(draft, context, tactics)["alternative_results"]
    assert result["value"] == "INCIERTO"
    assert [row["scenario_id"] for row in result["scenario_results"]] == ["QS-01", "QS-03"]


def test_evidence_references_resolve_against_retained_fragments_and_heuristic_records(tmp_path, monkeypatch, example):
    root = _initialize(tmp_path, monkeypatch, example)
    _write(root / "policy-matches.json", {"rag": {"results": [{"evidence_id": "ADR-file-hash"}]}})
    (root / "tactics.md").write_text("### HEU-01 Observed condition\n", encoding="utf-8")
    answer = example["evaluation"]["assessments"][0]["argument_assessments"][0]["answers"][0]
    answer["evidence_refs"] = [
        {"kind": "ANALOGIA", "reference": "ADR-file-hash"}, {"kind": "INFERENCIA", "reference": "HEU-01"},
    ]
    assert validate_evaluation(example["evaluation"], *_inputs(example), artifacts_dir=root) == []


def test_evaluate_runs_only_walton_and_decide_calculates_mitigations_without_a_loop(tmp_path, monkeypatch, example, capsys):
    root = _initialize(tmp_path, monkeypatch, example)
    calls = []

    class Provider:
        def run(self, agent, prompt, cwd):
            calls.append(prompt)
            draft = deepcopy(example["evaluation"])
            draft["alternative_results"] = [{"action": "DESCARTAR"}]
            _write(root / "evaluation.json", draft)
            return cli.AgentResult(0)

    monkeypatch.setattr(cli, "AgentProvider", Provider)
    tactics_before = (root / "tactics.json").read_bytes()
    with monkeypatch.context() as collection_only:
        collection_only.setattr(evaluation, "_consolidate", lambda *args: pytest.fail("Evaluation must only collect CQ answers"))
        assert cli.run_stage("evaluate", True) == 0
    assert len(calls) == 1 and "walton-schemes.json" in calls[0]
    assert "alternative_results" not in cli.load_json(root / "evaluation.json")
    assert not (root / "decisions/ADR-001.json").exists()
    assert cli.run_stage("decide", True) == 0
    assert len(calls) == 1
    assert (root / "tactics.json").read_bytes() == tactics_before
    assert "MODIFICAR (R3)" in capsys.readouterr().out
    adr = load_adr(root, "ADR-001")
    [result] = adr["current_version"]["sections"]["alternative_results"]
    assert result["mitigations"][0]["mitigation"] == "Stagger cache warm-up before routing traffic to new replicas."


def test_walton_review_is_retired():
    with pytest.raises(SystemExit) as result:
        cli.build_parser().parse_args(["walton", "review"])
    assert result.value.code == 2
