import json
import sys

import pytest

from kataliarc import cli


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
                    "id": tactic, "satisfies_policy_ids": [],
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
    assert cli.toulmin_assemble() == 0
    result = cli.load_json(root / "tactics.json")
    assert cli._validate_toulmin_policies(result) == []
    return result


def test_assemble_cli_builds_the_cartesian_product_in_reproducible_order(project, monkeypatch):
    root = project([("T-B", "T-A"), ("T-D", "T-C")])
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


def test_architect_difficulty_does_not_break_a_priority_tie(project):
    root = project([("T-A",), ("T-B",)], priorities=("M", "M"), interactions=[_interaction("T-A", "T-B")])
    path = root / "context.json"
    context = cli.load_json(path)
    for values in (("A", "B"), ("B", "A")):
        for scenario, difficulty in zip(context["quality_scenarios"], values):
            scenario["difficulty"] = difficulty
        _write(path, context)
        assert [item["tactic_ids"] for item in _assemble(root)["alternatives"]] == [["T-A"], ["T-B"]]
