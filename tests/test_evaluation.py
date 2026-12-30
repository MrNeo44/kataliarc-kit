from copy import deepcopy
import json
from pathlib import Path

import pytest

from kataliarc import cli, evaluation
from kataliarc.adr import load_adr
from kataliarc.evaluation import (
    SCHEMES_VERSION,
    argument_value,
    build_walton_questions,
    finalize_evaluation,
    load_schemes,
    validate_evaluation,
    validate_schemes,
)


ROOT = Path(__file__).resolve().parents[1]
BASE_SCHEMES = ["tactic", "cause_to_effect"]


@pytest.fixture
def example():
    return json.loads((ROOT / "examples/walton-combination.json").read_text(encoding="utf-8"))


def _inputs(example):
    return example["context"], example["tactics"]


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def _answers(result):
    answer = {"answer": "Hypothetical answer.", "result": result, "evidence_refs": []}
    if result == "DEFEATED":
        answer["evidence_refs"] = [{"kind": "DIRECTA", "reference": "EV-LOAD"}]
    if result == "MITIGATED":
        answer["mitigation"] = "Stagger replica warm-up."
    return [
        {**answer, "scheme": scheme, "cq_id": f"CQ{number}"}
        for scheme, count in zip(BASE_SCHEMES, (2, 3))
        for number in range(1, count + 1)
    ]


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
        "tactic": ("S1", "always", "2016", 2),
        "cause_to_effect": ("S2", "always", "2008", 3),
        "expert_opinion": ("S3", "backing_cites_heu", "2008", 6),
        "analogy": ("S4", "backing_cites_exp_or_retained_adr", "2008", 3),
        "compensation": ("S5", "alternative_has_tradeoff", "2016", 4),
    }
    assert [scheme["id"] for scheme in catalog["schemes"]] == list(expected)
    for scheme in catalog["schemes"]:
        rule_id, condition, year, count = expected[scheme["id"]]
        assert (scheme["rule_id"], scheme["when"]) == (rule_id, condition)
        assert year in scheme["source"]["reference"]
        assert scheme["source"]["url"].startswith("https://")
        assert scheme["premises"] and scheme["conclusion"]
        assert [question["id"] for question in scheme["critical_questions"]] == [f"CQ{i}" for i in range(1, count + 1)]
    catalog["schemes"][0]["critical_questions"].append(catalog["schemes"][0]["critical_questions"][0])
    assert any("requires CQ1 through CQ2 exactly once" in error for error in validate_schemes(catalog))


@pytest.mark.parametrize(("backing", "tradeoffs", "additional_schemes", "count"), [
    (["Hypothetical catalog entry"], [], [], 5),
    (["The engineer cites HEU-01."], [], ["expert_opinion"], 11),
    (["The observed outcome is recorded in EXP-01."], [], ["analogy"], 8),
    ([{"reference": "ADR-retained.md-hash"}], [], ["analogy"], 8),
    (["See match AM-01."], [], ["analogy"], 8),
    (["ADR-outside-cutoff", "ADR-unmatched", "EXP-01-other", "XHEU-01"], [], [], 5),
    ([], [{"id": "TR-01"}], ["compensation"], 9),
    (["HEU-01", "EXP-01", "ADR-retained.md-hash"], [{"id": "TR-01"}],
     ["expert_opinion", "analogy", "compensation"], 18),
])
def test_walton_question_selection(example, tmp_path, monkeypatch, backing, tradeoffs, additional_schemes, count):
    context, tactics = _inputs(example)
    argument = tactics["scenario_arguments"][0]
    argument.update(
        id="TAC-01", backing=backing,
        source_refs=["EXP-02", "HEU-02", "ADR-retained.md-hash"],
    )
    tactics["scenario_arguments"] = [argument]
    tactics["alternatives"][0]["tradeoffs"] = tradeoffs
    root = _initialize(tmp_path, monkeypatch, example)
    _write(root / "policy-matches.json", {"adr_matches": [
        {"id": "AM-01", "evidence_id": "ADR-retained.md-hash", "within_cutoff": True},
        {"id": "AM-02", "evidence_id": "ADR-outside-cutoff", "within_cutoff": False},
    ]})
    selection = build_walton_questions(context, tactics, artifacts_dir=root)
    [record] = selection["arguments"]
    assert selection["schemes_version"] == SCHEMES_VERSION
    assert (record["argument_ref"], record["alternative_id"], record["scenario_id"]) == ("TAC-01", "ALT-003", "QS-01")
    expected = BASE_SCHEMES + additional_schemes
    assert record["schemes"] == expected
    assert len(record["questions"]) == count
    assert record["questions"] == [
        {"scheme": scheme["id"], "cq_id": cq["id"], "question": cq["question"]}
        for scheme in load_schemes()["schemes"] if scheme["id"] in expected
        for cq in scheme["critical_questions"]
    ]


def test_walton_compensation_traces_the_cost_of_a_t2_discard(example, tmp_path, monkeypatch):
    context, tactics = _inputs(example)
    [alternative] = tactics["alternatives"]
    tradeoff = {
        "id": "ALT-003-TO-01", "origin": "tactic_discard", "removed_tactic_id": "T-SCALE",
        "positive_effects": ["QS-02"], "negative_effects": ["QS-01"],
        "affected_scenario_ids": ["QS-01", "QS-02"], "description": "Protect consistency.",
    }
    alternative.update(tactic_ids=["T-CACHE"], uncovered_scenario_ids=["QS-01"], tradeoffs=[tradeoff])
    tactics["discarded_tactics"] = [{
        "tactic_id": "T-SCALE", "favored_scenario_ids": ["QS-01"], "harmed_scenario_ids": ["QS-02"],
        "reasons": ["The new replica can serve stale reads."], "rule": "harms_mandatory_scenario",
    }]
    tactics["scenario_arguments"][0]["tactic_id"] = "T-SCALE"
    root = _initialize(tmp_path, monkeypatch, example)
    assert cli.walton_questions() == 0
    [selected] = cli.load_json(root / "walton-questions.json")["arguments"]
    assert selected["argument_ref"] == "ARG-02"
    assert selected["schemes"] == BASE_SCHEMES + ["compensation"]
    questions = [item for item in selected["questions"] if item["scheme"] == "compensation"]
    assert [item["cq_id"] for item in questions] == ["CQ1", "CQ2", "CQ3", "CQ4"]

    draft = example["evaluation"]
    uncovered, protected = draft["assessments"]
    uncovered["argument_assessments"] = []
    [argument] = protected["argument_assessments"]
    argument["schemes"] = selected["schemes"]
    costs = [
        (tradeoff["id"], "The project has no estimate for the cost of missing the latency target."),
        ("T-CACHE", "The retained cache lacks a maintenance cost estimate."),
        ("T-SCALE", "No benchmark compares the latency of other scaling tactics."),
        ("QS-02", "The project has not quantified the benefit of protecting consistency."),
    ]
    for question, (reference, answer) in zip(questions, costs):
        argument["answers"].append({
            "scheme": "compensation", "cq_id": question["cq_id"], "result": "OPEN", "answer": answer,
            "evidence_refs": [{"kind": "INFERENCIA", "reference": reference}],
        })
    _write(root / "evaluation.json", draft)
    final = finalize_evaluation(cli.load_json(root / "evaluation.json"), context, tactics, artifacts_dir=root)
    [result] = final["alternative_results"]
    assert result["tradeoffs"] == [tradeoff]
    assert result["open_cqs"][-1]["evidence_refs"] == [{"kind": "INFERENCIA", "reference": "QS-02"}]


def test_walton_questions_command_writes_deterministic_id_order(example, tmp_path, monkeypatch):
    context, tactics = _inputs(example)
    tactics["alternatives"].append({
        "id": "ALT-001", "tactic_ids": ["T-CACHE"], "tradeoffs": [{"id": "TR-01"}],
    })
    tactics["scenario_arguments"][0]["tactic_id"] = "T-SCALE"
    tactics["scenario_arguments"].append({
        "id": "ARG-00", "alternative_id": "ALT-003", "scenario_id": "QS-01",
    })
    root = _initialize(tmp_path, monkeypatch, example)
    monkeypatch.setattr(cli, "AgentProvider", lambda: pytest.fail("Questions must run without a provider"))
    assert cli.run_stage("questions", True) == 0
    path = root / "walton-questions.json"
    original = path.read_bytes()
    assert cli.run_stage("questions", True) == 0
    assert path.read_bytes() == original
    for records in (context["quality_scenarios"], tactics["alternatives"], tactics["scenario_arguments"]):
        records.reverse()
    _write(root / "context.json", context)
    _write(root / "tactics.json", tactics)
    assert cli.run_stage("questions", True) == 0
    assert path.read_bytes() == original
    records = json.loads(original)["arguments"]
    assert [(row["alternative_id"], row["scenario_id"], row["argument_ref"]) for row in records] == [
        ("ALT-001", "QS-02", "ARG-02"),
        ("ALT-003", "QS-01", "ARG-00"),
        ("ALT-003", "QS-01", "ARG-01"),
        ("ALT-003", "QS-02", "ARG-02"),
    ]
    assert records[0]["schemes"] == BASE_SCHEMES + ["compensation"]
    assert all(record["schemes"] == BASE_SCHEMES for record in records[1:])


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
    with pytest.raises(ValueError, match="missing CQ answers: cause_to_effect/CQ3"):
        finalize_evaluation(draft, *_inputs(example))
    argument["answers"].append(deepcopy(argument["answers"][0]))
    assert any("duplicate CQ answers" in error for error in validate_evaluation(draft, *_inputs(example)))
    draft["assessments"][0]["argument_assessments"] = []
    with pytest.raises(ValueError, match="missing arguments: ARG-01"):
        finalize_evaluation(draft, *_inputs(example))


def test_assessment_must_match_the_selected_schemes_and_question_order(example):
    draft = example["evaluation"]
    [argument] = draft["assessments"][0]["argument_assessments"]
    argument["schemes"].append("analogy")
    with pytest.raises(ValueError, match="schemes must match the selection"):
        finalize_evaluation(draft, *_inputs(example))
    argument["schemes"].pop()
    answers = argument["answers"]
    answers.append({**answers[0], "scheme": "analogy"})
    with pytest.raises(ValueError, match="answers outside the selected questions: analogy/CQ1"):
        finalize_evaluation(draft, *_inputs(example))
    answers.pop()
    answers[0], answers[1] = answers[1], answers[0]
    with pytest.raises(ValueError, match="CQ answers must follow the selected question order"):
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


def test_walton_uses_only_repository_findings_in_current_design(tmp_path, monkeypatch, example):
    root = _initialize(tmp_path, monkeypatch, example)
    draft = example["evaluation"]
    answers = _answers("DEFEATED")
    draft["assessments"][0]["argument_assessments"][0]["answers"] = answers
    ref = "REPO-1-1-3-service.py"
    answers[0]["evidence_refs"] = [{"kind": "DIRECTA", "reference": ref}]
    analysis = {"findings": [{"id": ref}]}
    _write(root / "repository-analysis.json", analysis)
    _write(root / "toulmin-input.json", {"repository": analysis})
    finalize_evaluation(draft, *_inputs(example), artifacts_dir=root)

    _write(root / "toulmin-input.json", {})
    with pytest.raises(ValueError, match=f"unknown evidence '{ref}'"):
        finalize_evaluation(draft, *_inputs(example), artifacts_dir=root)


def test_mitigated_answer_requires_a_concrete_mitigation(example):
    del example["evaluation"]["assessments"][0]["argument_assessments"][0]["answers"][1]["mitigation"]
    with pytest.raises(ValueError, match="mitigation"):
        finalize_evaluation(example["evaluation"], *_inputs(example))


def test_worst_value_consolidates_at_all_levels(example):
    draft = example["evaluation"]
    args = draft["assessments"][0]["argument_assessments"]
    example["tactics"]["scenario_arguments"].append({"id": "ARG-03", "scenario_id": "QS-01", "alternative_id": "ALT-003"})
    args.append({"argument_ref": "ARG-03", "schemes": BASE_SCHEMES, "answers": _answers("OPEN")})
    scenario_two = draft["assessments"][1]["argument_assessments"][0]["answers"]
    scenario_two[-1] = _answers("DEFEATED")[-1]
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
                "argument_assessments": [{"argument_ref": ref, "schemes": BASE_SCHEMES, "answers": _answers(result)}],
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
    assert {row["scenario_id"] for row in build_walton_questions(context, tactics)["arguments"]} == {"QS-01"}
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
            assert cli.run_stage("questions", True) == 0
            selections = cli.load_json(root / "walton-questions.json")["arguments"]
            draft = deepcopy(example["evaluation"])
            assert len(draft["assessments"]) == len(selections)
            for row, selection in zip(draft["assessments"], selections):
                [argument] = row["argument_assessments"]
                assert argument["schemes"] == selection["schemes"]
                assert [(ans["scheme"], ans["cq_id"]) for ans in argument["answers"]] == [
                    (cq["scheme"], cq["cq_id"]) for cq in selection["questions"]
                ]
            draft["alternative_results"] = [{"action": "DESCARTAR"}]
            _write(root / "evaluation.json", draft)
            return cli.AgentResult(0)

    monkeypatch.setattr(cli, "AgentProvider", Provider)
    tactics_before = (root / "tactics.json").read_bytes()
    with monkeypatch.context() as collection_only:
        collection_only.setattr(evaluation, "_consolidate", lambda *args: pytest.fail("Evaluation must only collect CQ answers"))
        assert cli.run_stage("evaluate", True) == 0
    assert len(calls) == 1 and "kataliarc walton questions" in calls[0] and "walton-questions.json" in calls[0]
    assert "alternative_results" not in cli.load_json(root / "evaluation.json")
    assert not (root / "decisions/ADR-001.json").exists()
    assert cli.run_stage("decide", True) == 0
    assert len(calls) == 1
    assert (root / "tactics.json").read_bytes() == tactics_before
    assert "MODIFICAR (R3)" in capsys.readouterr().out
    adr = load_adr(root, "ADR-001")
    [result] = adr["current_version"]["sections"]["alternative_results"]
    assert result["scenario_assessments"][0]["argument_assessments"][0]["schemes"] == BASE_SCHEMES
    assert result["mitigations"][0]["scheme"] == "tactic"
    assert result["mitigations"][0]["mitigation"] == "Stagger cache warm-up before routing traffic to new replicas."


def test_walton_review_is_retired():
    with pytest.raises(SystemExit) as result:
        cli.build_parser().parse_args(["walton", "review"])
    assert result.value.code == 2
