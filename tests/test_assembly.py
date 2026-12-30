import json
import sys

import pytest

from kataliarc import cli
from kataliarc.policies import policies_sha256


def _write(path, content):
    path.write_text(json.dumps(content), encoding="utf-8")


def _interaction(first, second, *, interaction_id="INT-01", mitigations=()):
    return {"id": interaction_id, "kind": "negative", "tactic_ids": [first, second], "mitigations": list(mitigations)}


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / ".kataliarc"
    root.mkdir()
    monkeypatch.setattr(cli, "DATA", root)

    def prepare(candidates, *, priorities=(), mandatory=(), interactions=(), warning=None):
        for name, initial in cli.FILES.items():
            _write(root / name, initial)
        scenarios = []
        hypotheses = {"obstacles": [], "countermeasures": [], "policies": []}
        tactics = {}
        evidence = {"evidence_status": "inferencia/hipótesis", "provenance": "agent"}
        for index, choices in enumerate(candidates, start=1):
            scenario, obstacle, countermeasure, policy = (f"{prefix}-{index:02d}" for prefix in ("QS", "OBS", "CM", "POL"))
            scenarios.append({
                "id": scenario, "description": f"Hypothetical scenario {index}", "quality_attribute": "availability",
                "priority": priorities[index - 1] if index <= len(priorities) else "pendiente", "mandatory": index in mandatory,
            })
            hypotheses["obstacles"].append({"id": obstacle, "scenario_id": scenario, "description": f"Obstacle {index}", **evidence})
            hypotheses["countermeasures"].append({
                "id": countermeasure, "obstacle_id": obstacle, "strategy": "prevent",
                "description": f"Countermeasure {index}", **evidence,
            })
            hypotheses["policies"].append({
                "id": policy, "countermeasure_id": countermeasure, "description": f"Policy {index}", **evidence,
            })
            for tactic in choices:
                record = tactics.setdefault(tactic, {
                    "id": tactic, "satisfies_policy_ids": [], "harms": [],
                    "candidate_origin": {"match_type": "derived", "justification": "Hypothetical derived tactic support."},
                })
                record["satisfies_policy_ids"].append(policy)
        _write(root / "context.json", {**cli.FILES["context.json"], "quality_scenarios": scenarios})
        _write(root / "policies.json", hypotheses)
        _write(root / "tactics.json", {
            **cli.FILES["tactics.json"], "tactics": list(tactics.values()), "tactic_interactions": list(interactions),
        })
        _write(root / "config.json", {"rag": {} if warning is None else {"alternatives_warning": warning}})
        return root

    return prepare


def _assemble(root):
    assert cli.toulmin_analyze() == 0
    assert cli.toulmin_assemble() == 0
    result = cli.load_json(root / "tactics.json")
    assert cli._validate_toulmin_policies(result) == []
    return result


def test_analyze_reports_all_unreviewed_candidates_in_id_order(project, capsys):
    root = project([("T-B", "T-C", "T-A")])
    path = root / "tactics.json"
    data = cli.load_json(path)
    for tactic in data["tactics"]:
        if tactic["id"] != "T-C":
            del tactic["harms"]
    _write(path, data)
    before = path.read_bytes()

    assert cli.toulmin_analyze() == 2
    assert capsys.readouterr().err.endswith(
        "tactics.json: record harms for T-A, T-B. "
        "Use an empty list only after checking that the tactic harms no scenario.\n"
    )
    assert not (root / "tradeoff-analysis.json").exists()
    assert path.read_bytes() == before


def test_analyze_preserves_previous_report_when_a_new_tactic_lacks_harms(project):
    root = project([("T-A",)])
    assert cli.toulmin_analyze() == 0
    report = root / "tradeoff-analysis.json"
    before = report.read_bytes()
    path = root / "tactics.json"
    data = cli.load_json(path)
    added = {**data["tactics"][0], "id": "T-B"}
    del added["harms"]
    data["tactics"].append(added)
    _write(path, data)

    assert cli.toulmin_analyze() == 2
    assert report.read_bytes() == before


def test_analyze_accepts_explicit_empty_harms(project):
    root = project([("T-A",), ("T-B",)])
    assert cli.toulmin_analyze() == 0
    report = cli.load_json(root / "tradeoff-analysis.json")
    assert report["discarded_tactics"] == []
    assert report["tradeoff_points"] == []


def test_analyze_skips_an_evidence_only_tactic_without_harms(project):
    root = project([("T-A",)])
    path = root / "tactics.json"
    data = cli.load_json(path)
    data["tactics"].append({"id": "T-EVIDENCE"})
    data["adr_assessments"] = [{
        "policy_id": "POL-01", "evidence_id": "ADR-01", "decision": "Limit requests.",
        "conditions": ["Peak traffic"], "observed_outcome": None, "status": "kept",
        "reason": "The constraint applies here.", "generalized_to": "T-EVIDENCE", "relation": "derives",
    }]
    _write(path, data)
    _write(root / "policy-matches.json", {
        "policies_sha256": policies_sha256(cli.load_json(root / "policies.json")),
        "adr_matches": [{"policy_id": "POL-01", "evidence_id": "ADR-01", "within_cutoff": True}],
    })

    assert cli.toulmin_analyze() == 0
    [point] = cli.load_json(root / "tradeoff-analysis.json")["sensitivity_points"]
    assert point["tactic_id"] == "T-A"


def test_assemble_requires_harms_before_replacing_tactics(project, capsys):
    root = project([("T-A",)])
    assert cli.toulmin_analyze() == 0
    path = root / "tactics.json"
    data = cli.load_json(path)
    del data["tactics"][0]["harms"]
    _write(path, data)
    before = path.read_bytes()

    assert cli.toulmin_assemble() == 2
    assert "record harms for T-A." in capsys.readouterr().err
    assert path.read_bytes() == before


def test_validate_allows_t1_to_save_tactics_before_harm_review(project):
    root = project([("T-A",)])
    path = root / "tactics.json"
    data = cli.load_json(path)
    del data["tactics"][0]["harms"]
    _write(path, data)
    assert cli.validate() == 0


def test_assemble_cli_builds_the_cartesian_product_in_reproducible_order(project, monkeypatch):
    root = project([("T-B", "T-A"), ("T-D", "T-C")])
    assert cli.toulmin_analyze() == 0
    monkeypatch.setattr(sys, "argv", ["kataliarc", "toulmin", "assemble"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    output = cli.load_json(root / "tactics.json")
    alternatives = output["alternatives"]
    assert [alt["id"] for alt in alternatives] == ["ALT-01", "ALT-02", "ALT-03", "ALT-04"]
    assert [alt["tactic_ids"] for alt in alternatives] == [["T-A", "T-C"], ["T-A", "T-D"], ["T-B", "T-C"], ["T-B", "T-D"]]
    assert all(alt["covered_obstacle_ids"] == ["OBS-01", "OBS-02"] for alt in alternatives)
    for index, tactic in enumerate(reversed(output["tactics"])):
        tactic["score"] = index
    output["tactics"].reverse()
    _write(root / "tactics.json", output)
    assert _assemble(root)["alternatives"] == alternatives


def test_policy_assignments_distinguish_eligibility_from_the_tactic_used(project):
    root = project([("T-A", "T-B"), ("T-A", "T-C")])
    output = _assemble(root)
    assert len(output["alternatives"]) == 4
    both = next(item for item in output["alternatives"] if item["tactic_ids"] == ["T-A", "T-B"])
    assert both["policy_assignments"] == {"POL-01": "T-B", "POL-02": "T-A"}


def test_analyze_cli_marks_only_unique_obstacle_coverage_and_cross_scenario_harms(project, monkeypatch):
    root = project([("T-A",), ("T-B", "T-C")])
    tactics_path = root / "tactics.json"
    tactics = cli.load_json(tactics_path)
    tactics["tactics"][0]["harms"] = [{"scenario_id": "QS-02", "reason": "Hypothetical queue contention."}]
    _write(tactics_path, tactics)
    before = tactics_path.read_bytes()

    monkeypatch.setattr(sys, "argv", ["kataliarc", "toulmin", "analyze"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0

    report = cli.load_json(root / "tradeoff-analysis.json")
    assert report["sensitivity_points"] == [
        {"id": "SP-01", "tactic_id": "T-A", "scenario_id": "QS-01", "obstacle_ids": ["OBS-01"]},
    ]
    assert report["tradeoff_points"] == [{
        "id": "TP-01", "tactic_id": "T-A", "favored_scenario_ids": ["QS-01"],
        "harmed_scenario_ids": ["QS-02"], "reasons": ["Hypothetical queue contention."],
    }]
    assert tactics_path.read_bytes() == before
    assert cli.toulmin_assemble() == 0
    assert cli.load_json(root / "tradeoff-analysis.json") == report


@pytest.mark.parametrize("changed_file", ["tactics.json", "policies.json"])
def test_assembly_requires_refreshing_stale_analysis(project, capsys, changed_file):
    root = project([("T-A",), ("T-B",)])
    assert cli.toulmin_analyze() == 0
    analysis_path = root / "tradeoff-analysis.json"
    previous_report = analysis_path.read_bytes()
    changed = cli.load_json(root / changed_file)
    if changed_file == "tactics.json":
        changed["tactics"][0]["harms"] = [{"scenario_id": "QS-02", "reason": "Hypothetical queue contention."}]
    else:
        changed["countermeasures"][0]["description"] = "Hypothetical revised countermeasure."
    _write(root / changed_file, changed)
    tactics_path = root / "tactics.json"
    previous_tactics = tactics_path.read_bytes()

    assert cli.toulmin_assemble() == 2
    assert "tradeoff-analysis.json is stale. Run kataliarc toulmin analyze" in capsys.readouterr().err
    assert tactics_path.read_bytes() == previous_tactics
    assert analysis_path.read_bytes() == previous_report
    assert len(_assemble(root)["alternatives"]) == 1
    assert analysis_path.read_bytes() != previous_report


def test_mitigated_clash_keeps_both_tactics(project):
    root = project([("T-A",), ("T-B",)], mandatory=(1, 2), interactions=[_interaction("T-A", "T-B", mitigations=("Use separate queues",))])
    [alternative] = _assemble(root)["alternatives"]
    assert alternative["tactic_ids"] == ["T-A", "T-B"]
    assert alternative["tradeoffs"] == alternative["uncovered_scenario_ids"] == []


@pytest.mark.parametrize(("priorities", "mandatory"), [(("A", "B"), ()), (("B", "pendiente"), (1,))])
def test_unequal_priorities_remove_the_lower_rank_and_record_the_loss(project, priorities, mandatory):
    root = project([("T-A",), ("T-B",)], priorities=priorities, mandatory=mandatory, interactions=[_interaction("T-A", "T-B")])
    [alternative] = _assemble(root)["alternatives"]
    assert alternative["policy_assignments"] == {"POL-01": "T-A"}
    assert alternative["tactic_ids"] == ["T-A"]
    assert alternative["covered_obstacle_ids"] == ["OBS-01"]
    assert alternative["uncovered_scenario_ids"] == ["QS-02"]
    [tradeoff] = alternative["tradeoffs"]
    assert tradeoff["origin"] == "priority_conflict"
    assert tradeoff["interaction_id"] == "INT-01"
    assert tradeoff["removed_tactic_id"] == "T-B"
    assert tradeoff["positive_effects"] == ["QS-01"]
    assert tradeoff["negative_effects"] == ["QS-02"]
    assert tradeoff["affected_scenario_ids"] == ["QS-01", "QS-02"]


@pytest.mark.parametrize("priorities", [("M", "M"), ("pendiente", "A"), ("B", "pendiente")])
def test_equal_or_unknown_nonmandatory_priorities_produce_both_variants(project, priorities):
    root = project([("T-A",), ("T-B",)], priorities=priorities, interactions=[_interaction("T-A", "T-B")])
    alternatives = _assemble(root)["alternatives"]
    assert [item["tactic_ids"] for item in alternatives] == [["T-A"], ["T-B"]]
    assert [item["uncovered_scenario_ids"] for item in alternatives] == [["QS-02"], ["QS-01"]]


def test_assembly_resolves_conflicts_by_priority_regardless_of_difficulty(project):
    root = project([("T-A",), ("T-B",)], priorities=("A", "B"), interactions=[_interaction("T-A", "T-B")])
    original = _assemble(root)
    assert original["alternatives"][0]["tactic_ids"] == ["T-A"]
    context_path = root / "context.json"
    context = cli.load_json(context_path)
    context["quality_scenarios"][0]["difficulty"] = "B"
    context["quality_scenarios"][1]["difficulty"] = "A"
    _write(context_path, context)

    assert cli.toulmin_assemble() == 0
    assert cli.load_json(root / "tactics.json") == original


def test_mandatory_conflict_is_recorded_and_warns_the_architect(project, capsys):
    root = project([("T-A",), ("T-B",)], mandatory=(1, 2), interactions=[_interaction("T-A", "T-B")])
    result = _assemble(root)
    assert result["alternatives"] == []
    assert result["discarded_alternatives"] == [{
        "tactic_ids": ["T-A", "T-B"], "reason": "unresolvable_mandatory_conflict", "interaction_id": "INT-01",
    }]
    warning = capsys.readouterr().err
    assert "INT-01" in warning and "architect must review" in warning


def test_multiple_clashes_resolve_in_pair_order_and_skip_removed_members(project):
    root = project([("T-A",), ("T-B",), ("T-C",), ("T-D",)], priorities=("A", "M", "M", "B"), interactions=[
        _interaction("T-B", "T-C", interaction_id="INT-01"),
        _interaction("T-A", "T-D", interaction_id="INT-02"),
        _interaction("T-A", "T-B", interaction_id="INT-03"),
    ])
    [alternative] = _assemble(root)["alternatives"]
    assert alternative["tactic_ids"] == ["T-A", "T-C"]
    assert {item["removed_tactic_id"] for item in alternative["tradeoffs"]} == {"T-B", "T-D"}
    assert alternative["uncovered_scenario_ids"] == ["QS-02", "QS-04"]


def test_rank_uses_best_scenario_for_a_tactic_satisfying_several_policies(project):
    root = project([("T-A",), ("T-B",), ("T-A",)], priorities=("B", "M", "A"), interactions=[_interaction("T-A", "T-B")])
    [alternative] = _assemble(root)["alternatives"]
    assert alternative["tactic_ids"] == ["T-A"]
    assert alternative["tradeoffs"][0]["positive_effects"] == ["QS-01", "QS-03"]


def test_duplicate_alternatives_retain_all_removed_candidate_traces(project):
    root = project([("T-A",), ("T-B", "T-C")], priorities=("A", "B"), interactions=[
        _interaction("T-A", "T-B", interaction_id="INT-01"), _interaction("T-A", "T-C", interaction_id="INT-02"),
    ])
    [alternative] = _assemble(root)["alternatives"]
    assert alternative["tactic_ids"] == ["T-A"]
    assert {item["removed_tactic_id"] for item in alternative["tradeoffs"]} == {"T-B", "T-C"}


def test_validate_rejects_a_mandatory_scenario_left_uncovered(project):
    root = project([("T-A",), ("T-B",)], priorities=("A", "B"), interactions=[_interaction("T-A", "T-B")])
    result = _assemble(root)
    context = cli.load_json(root / "context.json")
    context["quality_scenarios"][1]["mandatory"] = True
    _write(root / "context.json", context)
    assert "ALT-01 leaves mandatory scenarios uncovered: QS-02" in " ".join(cli._validate_toulmin_policies(result))


def test_uncovered_scenarios_need_both_an_explicit_list_and_a_tradeoff(project):
    root = project([("T-A",), ("T-B",)], priorities=("A", "B"), interactions=[_interaction("T-A", "T-B")])
    result = _assemble(root)
    result["alternatives"][0].update(uncovered_scenario_ids=[], tradeoffs=[])
    errors = cli._validate_toulmin_policies(result)
    assert any("exactly its uncovered scenarios" in error for error in errors)
    assert any("uncovered scenarios without a trade-off: QS-02" in error for error in errors)


def test_cli_validate_checks_assembled_coverage_before_walton(project):
    root = project([("T-A",), ("T-B",)], priorities=("A", "B"), interactions=[_interaction("T-A", "T-B")])
    result = _assemble(root)
    assert cli.validate() == 0
    result["alternatives"][0]["tradeoffs"] = []
    _write(root / "tactics.json", result)
    assert cli.validate() == 1


def test_validate_rejects_a_candidate_without_an_alternative_or_removal_trace(project):
    root = project([("T-A", "T-B")])
    result = _assemble(root)
    result["alternatives"].pop()
    assert "candidate tactic T-B is missing" in " ".join(cli._validate_toulmin_policies(result))


def test_missing_policy_candidate_errors_without_overwriting_tactics(project, capsys):
    root = project([("T-A",), ()])
    previous = (root / "tactics.json").read_bytes()
    assert cli.toulmin_assemble() == 2
    assert "retained policy POL-02" in capsys.readouterr().err
    assert (root / "tactics.json").read_bytes() == previous


def test_size_warning_keeps_every_alternative(project, capsys):
    root = project([("T-A", "T-B"), ("T-C", "T-D")], warning=1)
    assert len(_assemble(root)["alternatives"]) == 4
    warning = capsys.readouterr().err
    assert "4 alternatives" in warning and "architect should review" in warning


def test_assembly_requires_analysis_even_when_there_are_no_harms(project, capsys):
    root = project([("T-A",)])
    before = (root / "tactics.json").read_bytes()
    assert cli.toulmin_assemble() == 2
    assert "tradeoff-analysis.json is missing. Run kataliarc toulmin analyze" in capsys.readouterr().err
    assert (root / "tactics.json").read_bytes() == before
    assert not (root / "tradeoff-analysis.json").exists()


def test_only_alternatives_with_the_point_trigger_walton_compensation(project):
    root = project([("T-A", "T-B"), ("T-C",)], priorities=("A", "B"))
    path = root / "tactics.json"
    tactics = cli.load_json(path)
    tactics["tactics"][0]["harms"] = [{"scenario_id": "QS-02", "reason": "More contention."}]
    tactics["scenario_arguments"] = [{"id": "ARG-01", "tactic_id": "T-C", "scenario_id": "QS-02"}]
    _write(path, tactics)
    result = _assemble(root)
    affected, unaffected = result["alternatives"]
    [tradeoff] = affected["tradeoffs"]
    assert tradeoff == {
        "id": "ALT-01-TO-01", "origin": "tradeoff_point", "tradeoff_point_id": "TP-01",
        "favored_tactic_id": "T-A", "description": "More contention.",
        "positive_effects": ["QS-01"], "negative_effects": ["QS-02"],
        "affected_scenario_ids": ["QS-01", "QS-02"],
    }
    assert unaffected["tradeoffs"] == []
    (root / "metamodel").mkdir()
    _write(root / "metamodel" / "walton-schemes.json", cli.load_schemes())
    assert cli.walton_questions() == 0
    questions = cli.load_json(root / "walton-questions.json")
    left, right = questions["arguments"]
    assert left["schemes"] == ["tactic", "cause_to_effect", "compensation"]
    assert right["schemes"] == ["tactic", "cause_to_effect"]


def test_harm_to_the_only_covered_scenario_does_not_create_a_tradeoff(project):
    root = project([("T-A",)])
    path = root / "tactics.json"
    tactics = cli.load_json(path)
    tactics["tactics"][0]["harms"] = [{"scenario_id": "QS-01", "reason": "Within the same scenario."}]
    _write(path, tactics)
    [alternative] = _assemble(root)["alternatives"]
    assert alternative["tradeoffs"] == []
    assert cli.load_json(root / "tradeoff-analysis.json")["tradeoff_points"] == []


def test_analysis_rejects_harms_without_a_known_scenario_or_reason(project, capsys):
    root = project([("T-A",)])
    path = root / "tactics.json"
    tactics = cli.load_json(path)
    for harm in ({"scenario_id": "QS-01"}, {"scenario_id": "QS-99", "reason": "Unknown scenario."}):
        tactics["tactics"][0]["harms"] = [harm]
        _write(path, tactics)
        assert cli.toulmin_analyze() == 2
        assert "tactics.json" in capsys.readouterr().err
        assert not (root / "tradeoff-analysis.json").exists()


def test_assembly_checks_the_marked_points_even_if_the_hashes_are_intact(project, capsys):
    root = project([("T-A",), ("T-B",)])
    assert cli.toulmin_analyze() == 0
    path = root / "tradeoff-analysis.json"
    report = cli.load_json(path)
    report["sensitivity_points"].pop()
    _write(path, report)
    assert cli.toulmin_assemble() == 2
    assert "tradeoff-analysis.json is stale" in capsys.readouterr().err
    assert cli.load_json(root / "tactics.json")["alternatives"] == []


def test_tradeoff_point_is_omitted_when_priority_conflict_removes_its_tactic(project):
    root = project([("T-A",), ("T-B",), ("T-C",)], priorities=("M", "A", "B"),
                   interactions=[_interaction("T-A", "T-B")])
    path = root / "tactics.json"
    tactics = cli.load_json(path)
    tactics["tactics"][0]["harms"] = [{"scenario_id": "QS-03", "reason": "More contention."}]
    _write(path, tactics)
    [alternative] = _assemble(root)["alternatives"]
    assert alternative["tactic_ids"] == ["T-B", "T-C"]
    [tradeoff] = alternative["tradeoffs"]
    assert tradeoff["origin"] == "priority_conflict"
    assert tradeoff["removed_tactic_id"] == "T-A"


def test_architect_difficulty_does_not_break_a_priority_tie(project):
    root = project([("T-A",), ("T-B",)], priorities=("M", "M"), interactions=[_interaction("T-A", "T-B")])
    path = root / "context.json"
    context = cli.load_json(path)
    for values in (("A", "B"), ("B", "A")):
        for scenario, difficulty in zip(context["quality_scenarios"], values):
            scenario["difficulty"] = difficulty
        _write(path, context)
        assert [item["tactic_ids"] for item in _assemble(root)["alternatives"]] == [["T-A"], ["T-B"]]


def _record_harms(root, harms):
    path = root / "tactics.json"
    data = cli.load_json(path)
    for tactic in data["tactics"]:
        if tactic["id"] in harms:
            tactic["harms"] = [
                {"scenario_id": scenario_id, "reason": f"Delays {scenario_id}."}
                for scenario_id in harms[tactic["id"]]
            ]
    _write(path, data)


@pytest.mark.parametrize("priorities", [("A", "M"), ("M", "M"), ("pendiente", "A"), ("M", "pendiente")])
def test_t2_keeps_ties_lower_harms_and_unconfirmed_priorities(project, priorities):
    root = project([("T-A",), ("T-B",)], priorities=priorities)
    _record_harms(root, {"T-A": ["QS-02"]})
    result = _assemble(root)
    assert result["discarded_tactics"] == []
    [alternative] = result["alternatives"]
    assert alternative["tactic_ids"] == ["T-A", "T-B"]
    [tradeoff] = alternative["tradeoffs"]
    assert tradeoff["origin"] == "tradeoff_point"
    assert tradeoff["favored_tactic_id"] == "T-A"


def test_t2_discard_leaves_an_explicit_loss_and_can_be_reversed(project, capsys):
    root = project([("T-A",), ("T-B",)], priorities=("M", "A"), interactions=[_interaction("T-A", "T-B")])
    _record_harms(root, {"T-A": ["QS-02"]})
    path = root / "tactics.json"
    initial = path.read_bytes()
    assert cli.toulmin_analyze() == 0
    assert path.read_bytes() == initial
    messages = capsys.readouterr()
    assert "Discarded 1" in messages.out
    assert "POL-01" in messages.err and "T1" in messages.err
    report = cli.load_json(root / "tradeoff-analysis.json")
    assert report["discarded_tactics"] == [{
        "tactic_id": "T-A", "favored_scenario_ids": ["QS-01"], "harmed_scenario_ids": ["QS-02"],
        "reasons": ["Delays QS-02."], "rule": "harms_more_relevant_scenario",
    }]
    assert report["policies_without_tactics"] == ["POL-01"]
    assert report["tradeoff_points"] == []
    assert [item["tactic_id"] for item in report["sensitivity_points"]] == ["T-B"]
    assert cli.toulmin_assemble() == 0
    result = cli.load_json(path)
    assert result["discarded_tactics"] == report["discarded_tactics"]
    [alternative] = result["alternatives"]
    assert alternative["tactic_ids"] == ["T-B"]
    assert alternative["uncovered_scenario_ids"] == ["QS-01"]
    [loss] = alternative["tradeoffs"]
    assert loss["origin"] == "tactic_discard"
    assert loss["removed_tactic_id"] == "T-A"
    assert loss["positive_effects"] == ["QS-02"]
    assert loss["negative_effects"] == ["QS-01"]
    assert loss["affected_scenario_ids"] == ["QS-01", "QS-02"]
    assert cli.validate() == 0
    alternative["tactic_ids"].append("T-A")
    _write(path, result)
    assert cli.validate() == 1
    assert "uses discarded tactic T-A" in capsys.readouterr().err

    context = cli.load_json(root / "context.json")
    context["quality_scenarios"][0]["priority"] = "A"
    _write(root / "context.json", context)
    before = path.read_bytes()
    assert cli.toulmin_assemble() == 2
    assert "tradeoff-analysis.json is stale" in capsys.readouterr().err
    assert path.read_bytes() == before
    result = _assemble(root)
    assert result["discarded_tactics"] == []
    assert len(result["alternatives"]) == 2


def test_discard_recomputes_sensitivity_and_preserves_a_replacement(project):
    root = project([("T-A", "T-B"), ("T-C",)], priorities=("M", "A"))
    _record_harms(root, {"T-A": ["QS-02"]})
    result = _assemble(root)
    report = cli.load_json(root / "tradeoff-analysis.json")
    assert report["policies_without_tactics"] == []
    assert [point["tactic_id"] for point in report["sensitivity_points"]] == ["T-B", "T-C"]
    [alternative] = result["alternatives"]
    assert alternative["tactic_ids"] == ["T-B", "T-C"]
    assert alternative["tradeoffs"] == []
    assert alternative["uncovered_scenario_ids"] == []
    assert cli.validate() == 0


@pytest.mark.parametrize("mandatory", [(2,), (1, 2)])
def test_t2_mandatory_harm_overrides_even_a_mandatory_benefit(project, mandatory):
    root = project([("T-A",), ("T-B",)], mandatory=mandatory)
    _record_harms(root, {"T-A": ["QS-02"]})
    assert cli.toulmin_analyze() == 0
    [discard] = cli.load_json(root / "tradeoff-analysis.json")["discarded_tactics"]
    assert discard["rule"] == "harms_mandatory_scenario"
    before = (root / "tactics.json").read_bytes()
    assert cli.toulmin_assemble() == (2 if 1 in mandatory else 0)
    if 1 in mandatory:
        assert (root / "tactics.json").read_bytes() == before


def test_t2_uses_highest_relevance_on_both_sides(project):
    root = project([("T-A",), ("T-B",), ("T-A",), ("T-C",)], priorities=("B", "M", "A", "B"))
    _record_harms(root, {"T-A": ["QS-02"], "T-C": ["QS-02", "QS-03"]})
    result = _assemble(root)
    [discard] = result["discarded_tactics"]
    assert discard["tactic_id"] == "T-C"
    assert discard["harmed_scenario_ids"] == ["QS-02", "QS-03"]
    [point] = cli.load_json(root / "tradeoff-analysis.json")["tradeoff_points"]
    assert point["favored_scenario_ids"] == ["QS-01", "QS-03"]


def test_no_candidates_after_analysis_preserves_tactics(project, capsys):
    root = project([("T-A",), ("T-B",)], mandatory=(1, 2))
    _record_harms(root, {"T-A": ["QS-02"], "T-B": ["QS-01"]})
    before = (root / "tactics.json").read_bytes()
    assert cli.toulmin_analyze() == 0
    assert cli.load_json(root / "tradeoff-analysis.json")["policies_without_tactics"] == ["POL-01", "POL-02"]
    assert cli.toulmin_assemble() == 2
    assert "No candidate tactics remain" in capsys.readouterr().err
    assert (root / "tactics.json").read_bytes() == before


def test_discard_traces_only_the_policy_that_lost_coverage(project):
    root = project([("T-A", "T-B"), ("T-A",), ("T-C",)], priorities=("B", "M", "A"))
    _record_harms(root, {"T-A": ["QS-03"]})
    output = _assemble(root)
    [alternative] = output["alternatives"]
    assert alternative["policy_assignments"] == {"POL-01": "T-B", "POL-03": "T-C"}
    assert alternative["uncovered_scenario_ids"] == ["QS-02"]
    [loss] = alternative["tradeoffs"]
    assert loss["negative_effects"] == ["QS-02"]
    assert loss["positive_effects"] == ["QS-03"]
    assert cli.validate() == 0


def test_t2_ignores_difficulty_and_self_harm_and_renumbers_surviving_points(project):
    root = project([("T-A", "T-B"), ("T-C",)], priorities=("M", "A"), mandatory=(2,))
    _record_harms(root, {"T-A": ["QS-02"], "T-C": ["QS-02", "QS-01"]})
    assert cli.toulmin_analyze() == 0
    report = cli.load_json(root / "tradeoff-analysis.json")
    [point] = report["tradeoff_points"]
    assert point["id"] == "TP-01"
    assert point["tactic_id"] == "T-C"
    assert point["harmed_scenario_ids"] == ["QS-01"]
    context = cli.load_json(root / "context.json")
    for scenario, difficulty in zip(context["quality_scenarios"], ("A", "B")):
        scenario["difficulty"] = difficulty
    _write(root / "context.json", context)
    assert cli.toulmin_assemble() == 0
    assert cli.toulmin_analyze() == 0
    assert cli.load_json(root / "tradeoff-analysis.json") == report
