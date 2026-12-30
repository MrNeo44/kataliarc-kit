import json
import sys
from pathlib import Path

import pytest

from kataliarc import cli
from kataliarc.adr import (
    compose_sections,
    create_proposals,
    load_adr,
    metadata_for,
    transition,
    update_indexing,
    validate_record,
)
from kataliarc.rag import RAGError
from kataliarc.toulmin import _accepted_adr_hits, build_policy_matches
from kataliarc.evaluation import SCHEMES_VERSION


def initialize(tmp_path, monkeypatch, *, rag=False):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", rag_vector_store_id="vs-test" if rag else None) == 0
    return tmp_path / ".kataliarc"


def prepare_analysis(root: Path):
    context = json.loads((root / "context.json").read_text())
    context["business_goals"] = ["Reduce checkout abandonment"]
    context["business_requirements"] = ["Checkout remains available"]
    context["constraints"] = ["Must preserve payment audit trail"]
    context["references"] = ["EV-RECOVERY"]
    context["quality_scenarios"] = [{
        "id": "QA-01", "description": "Checkout recovers within 30 seconds", "quality_attribute": "availability",
        "priority": "A", "mandatory": False, "acceptance_criteria": "Recovery under 30s",
    }]
    (root / "context.json").write_text(json.dumps(context), encoding="utf-8")
    (root / "utility-tree.json").write_text(json.dumps({"quality_attributes": [{"name": "availability", "scenario_ids": ["QA-01"]}]}), encoding="utf-8")
    tactics = json.loads((root / "tactics.json").read_text())
    tactics["tactics"] = [{"id": "T-01", "name": "Health check", "source_refs": ["catalog:health-check"]}]
    tactics["scenario_arguments"] = [{
        "id": "ARG-01", "scenario_id": "QA-01", "tactic_id": "T-01", "claim": "Use health checks", "grounds": ["Failure detected"],
        "warrant": "Detection enables recovery", "backing": ["catalog entry"], "qualifier": "likely",
        "rebuttal": "Detection does not ensure recovery",
    }]
    tactics["alternatives"] = [
        {"id": "ALT-01", "description": "Replicated service", "tactic_ids": ["T-01"]},
        {"id": "ALT-02", "description": "Single service", "tactic_ids": ["T-01"]},
    ]
    (root / "tactics.json").write_text(json.dumps(tactics), encoding="utf-8")

    def assessment(alternative_id):
        supported = {
            "result": "SATISFIED",
            "answer": "The recovery trace supports the claim.",
            "evidence_refs": [{"kind": "DIRECTA", "reference": "EV-RECOVERY"}],
        }
        return {
            "alternative_id": alternative_id, "scenario_id": "QA-01",
            "argument_assessments": [{
                "argument_ref": "ARG-01", "schemes": ["tactic", "cause_to_effect"], "answers": [
                    {"scheme": "tactic", "cq_id": "CQ1", **supported},
                    {"scheme": "tactic", "cq_id": "CQ2", "result": "OPEN",
                     "answer": "Further failover testing is needed.", "evidence_refs": []},
                    {"scheme": "cause_to_effect", "cq_id": "CQ1", **supported},
                    {"scheme": "cause_to_effect", "cq_id": "CQ2", **supported},
                    {"scheme": "cause_to_effect", "cq_id": "CQ3", **supported},
                ],
            }],
        }
    evaluation = {"schemes_version": SCHEMES_VERSION, "assessments": [assessment("ALT-01"), assessment("ALT-02")]}
    (root / "evaluation.json").write_text(json.dumps(evaluation), encoding="utf-8")
    decision = {"selected_alternative_id": "ALT-01", "status": "provisional"}
    (root / "decision.json").write_text(json.dumps(decision), encoding="utf-8")


def create_one(root: Path):
    prepare_analysis(root)
    return create_proposals(root)[0]


def test_walton_decide_persists_scheme_answers_and_open_cqs(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch)
    prepare_analysis(root)
    assert cli.run_stage("decide", True) == 0
    adr = load_adr(root, "ADR-001")
    validate_record(adr)
    assert adr["status"] == "PROPOSED"
    assert adr["indexing"]["status"] == "NOT_REQUESTED"
    assert (root / "decisions/ADR-001.md").is_file()
    sections = adr["current_version"]["sections"]
    assert sections["quality_scenarios"][0]["id"] == "QA-01"
    assert sections["toulmin_arguments"][0]["claim"] == "Use health checks"
    first = sections["alternative_results"][0]
    assert (first["value"], first["action"], first["rule"]) == ("INCIERTO", "POSPONER", "R2")
    assert first["scenario_assessments"][0]["argument_assessments"][0]["schemes"] == ["tactic", "cause_to_effect"]
    assert first["open_cqs"][0]["answer"] == "Further failover testing is needed."
    assert first["open_cqs"][0]["argument_ref"] == "ARG-01"
    assert first["open_cqs"][0]["scheme"] == "tactic"
    assert "evaluation_iterations" not in sections
    assert "recommendation" not in sections["comparison"]
    assert sections["alternatives_considered"]["discarded"] == []


def test_adr_records_t2_discards_and_reasons_separately_from_assembly(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch)
    prepare_analysis(root)
    path = root / "tactics.json"
    tactics = cli.load_json(path)
    discard = {
        "tactic_id": "T-02", "favored_scenario_ids": ["QA-02"], "harmed_scenario_ids": ["QA-01"],
        "reasons": ["Slower checks delay failover."], "rule": "harms_more_relevant_scenario",
    }
    tactics["tactics"].append({"id": "T-02", "name": "Long polling interval"})
    tactics["discarded_tactics"] = [discard]
    path.write_text(json.dumps(tactics), encoding="utf-8")
    [record] = create_proposals(root)
    version = load_adr(root, record["adr_id"])["current_version"]
    considered = version["sections"]["alternatives_considered"]
    assert considered["discarded_tactics"] == [discard]
    assert considered["discarded_during_assembly"] == []
    assert [tactic["id"] for tactic in version["sections"]["selected_tactics"]] == ["T-01"]
    markdown = (root / "decisions" / "ADR-001.md").read_text(encoding="utf-8")
    assert '"discarded_tactics"' in markdown
    assert discard["rule"] in markdown
    assert discard["reasons"][0] in markdown


def test_proposed_adr_cites_reviewed_policy_evidence(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch)
    prepare_analysis(root)
    tactics_path = root / "tactics.json"
    tactics = json.loads(tactics_path.read_text(encoding="utf-8"))
    hypotheses = {
        "obstacles": [{"id": "OBS-01", "scenario_id": "QA-01"}],
        "countermeasures": [{"id": "CM-01", "obstacle_id": "OBS-01", "strategy": "mitigate"}],
        "policies": [{"id": "POL-01", "countermeasure_id": "CM-01"}],
    }
    (root / "policies.json").write_text(json.dumps(hypotheses), encoding="utf-8")
    tactics["tactics"][0]["satisfies_policy_ids"] = ["POL-01"]
    tactics["tactics"].append({"id": "T-02", "name": "A hypothetical unchosen tactic"})
    tactics["adr_assessments"] = [
        {"policy_id": "POL-01", "evidence_id": "ADR-kept", "status": "kept"},
        {"policy_id": "POL-01", "evidence_id": "ADR-discarded", "status": "discarded"},
        {"policy_id": "POL-02", "evidence_id": "ADR-discarded", "status": "kept"},
    ]
    tactics_path.write_text(json.dumps(tactics), encoding="utf-8")
    evidence_ids = ["ADR-kept", "ADR-discarded", "ADR-unreviewed"]
    report = {
        "adr_matches": [{"policy_id": "POL-01", "evidence_id": eid, "within_cutoff": True} for eid in evidence_ids],
        "rag": {"results": [{"evidence_id": eid, "filename": f"{eid}.md", "attributes": {}} for eid in evidence_ids]},
    }
    (root / "policy-matches.json").write_text(json.dumps(report), encoding="utf-8")

    version = create_proposals(root)[0]["current_version"]
    assert {"policy-matches.json", "policies.json"} <= set(version["source_artifacts"])
    assert version["sections"]["evidence_and_references"]["design_hypotheses"] == hypotheses
    sections = version["sections"]
    assert [item["id"] for item in sections["selected_tactics"]] == ["T-01"]
    refs = sections["evidence_and_references"]["historical_adr_refs"]
    assert [item["evidence_id"] for item in refs] == ["ADR-kept"]


def test_policy_based_adr_selects_tactics_from_its_alternative(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch)
    prepare_analysis(root)
    tactics_path = root / "tactics.json"
    tactics = json.loads(tactics_path.read_text(encoding="utf-8"))
    tactics["tactics"] = [{"id": tid, "satisfies_policy_ids": ["POL-01"]} for tid in ("T-01", "T-02", "T-03")]
    tactics["alternatives"][0]["tactic_ids"] = ["T-01"]
    tactics["alternatives"][1]["tactic_ids"] = ["T-02"]
    tactics_path.write_text(json.dumps(tactics), encoding="utf-8")
    evaluation_path = root / "evaluation.json"
    evaluation = json.loads(evaluation_path.read_text(encoding="utf-8"))
    tactics["scenario_arguments"].append({**tactics["scenario_arguments"][0], "id": "ARG-02", "tactic_id": "T-02"})
    tactics_path.write_text(json.dumps(tactics), encoding="utf-8")
    evaluation["assessments"][1]["argument_assessments"][0]["argument_ref"] = "ARG-02"
    evaluation_path.write_text(json.dumps(evaluation), encoding="utf-8")
    (root / "decision.json").write_text('{"selected_alternative_id": "ALT-02"}', encoding="utf-8")
    sections = compose_sections(root)
    assert [item["id"] for item in sections["selected_tactics"]] == ["T-02"]
    (root / "decision.json").write_text('{"selected_alternative_id": null}', encoding="utf-8")
    assert compose_sections(root)["selected_tactics"] == []


def test_proposed_and_rejected_adrs_are_never_indexed(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch, rag=True)
    adr = create_one(root)
    assert adr["status"] == "PROPOSED"
    assert adr["indexing"]["status"] == "NOT_REQUESTED"
    assert cli.decide_action(reject="ADR-001", actor="reviewer", note="Needs a stronger recovery argument") == 0
    record = load_adr(root, "ADR-001")
    assert record["status"] == "REJECTED"
    assert record["indexing"]["status"] == "NOT_REQUESTED"
    assert record["approval_history"][0]["action"] == "REJECTED"


def test_acceptance_is_persisted_before_index_and_records_metadata(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch, rag=True)
    create_one(root)
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key")
    calls = []

    class FakeIndexer:
        def __init__(self, api_key, vector_store_id):
            assert (api_key, vector_store_id) == ("mock-key", "vs-test")
        def index_accepted_adr(self, **kwargs):
            calls.append(kwargs)
            kwargs["on_uploaded"]("file-remote-1")
            return {"file_id": "file-remote-1", "status": "completed"}

    monkeypatch.setattr(cli, "OpenAIVectorStoreRetriever", FakeIndexer)
    workers = []
    monkeypatch.setattr(cli.subprocess, "Popen", lambda command, **kwargs: workers.append((command, kwargs)))
    assert cli.decide_action(accept="ADR-001", actor="Diego") == 0
    record = load_adr(root, "ADR-001")
    assert record["status"] == "ACCEPTED"
    assert record["approval_history"][0]["actor"] == "Diego"
    assert record["approval_history"][0]["version"] == 1
    assert record["indexing"]["status"] == "PENDING"
    assert len(workers) == 1
    assert workers[0][0][-2:] == ["--index-adr-worker", "ADR-001"]
    assert calls == []  # Approval returns before any network/indexing work.
    assert cli._index_accepted_adr("ADR-001") == 0  # Simulate the detached worker.
    record = load_adr(root, "ADR-001")
    assert record["indexing"]["status"] == "INDEXED"
    assert record["indexing"]["file_id"] == "file-remote-1"
    attrs = calls[0]["attributes"]
    for key in ("adr_id", "adr_version", "project_id", "source_type", "decision_status", "accepted_at", "quality_scenario_ids", "tactic_ids", "schemes_version", "origin", "index_key"):
        assert key in attrs
    assert attrs["decision_status"] == "ACCEPTED"
    assert "QA-01" in calls[0]["document"]
    assert "T-01" in attrs["tactic_ids"]


def test_local_retry_of_indexed_version_is_idempotent(tmp_path, monkeypatch, capsys):
    root = initialize(tmp_path, monkeypatch, rag=True)
    create_one(root)
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key")
    calls = []

    class FakeIndexer:
        def __init__(self, *args): pass
        def index_accepted_adr(self, **kwargs):
            calls.append(kwargs)
            return {"file_id": "file-remote-1", "status": "completed"}

    monkeypatch.setattr(cli, "OpenAIVectorStoreRetriever", FakeIndexer)
    workers = []
    monkeypatch.setattr(cli.subprocess, "Popen", lambda command, **kwargs: workers.append(command))
    assert cli.decide_action(accept="ADR-001", actor="approver") == 0
    assert load_adr(root, "ADR-001")["indexing"]["status"] == "PENDING"
    assert cli._index_accepted_adr("ADR-001") == 0
    assert cli.decide_action(retry_index="ADR-001") == 0
    assert len(calls) == 1
    assert len(workers) == 1
    assert "already INDEXED" in capsys.readouterr().out


def test_remote_index_failure_does_not_revert_acceptance_and_retry_recovers(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch, rag=True)
    create_one(root)
    monkeypatch.setenv("OPENAI_API_KEY", "mock-key")
    attempts = []

    class FakeIndexer:
        def __init__(self, *args): pass
        def index_accepted_adr(self, **kwargs):
            attempts.append(kwargs)
            if len(attempts) == 1:
                raise RAGError("simulated remote failure")
            return {"file_id": "file-retry-2", "status": "completed"}

    monkeypatch.setattr(cli, "OpenAIVectorStoreRetriever", FakeIndexer)
    workers = []
    monkeypatch.setattr(cli.subprocess, "Popen", lambda command, **kwargs: workers.append(command))
    assert cli.decide_action(accept="ADR-001", actor="approver") == 0
    assert cli._index_accepted_adr("ADR-001") == 1
    failed = load_adr(root, "ADR-001")
    assert failed["status"] == "ACCEPTED"
    assert failed["indexing"]["status"] == "FAILED"
    assert cli.decide_action(retry_index="ADR-001") == 0
    assert cli._index_accepted_adr("ADR-001") == 0
    assert len(workers) == 2
    recovered = load_adr(root, "ADR-001")
    assert recovered["status"] == "ACCEPTED"
    assert recovered["indexing"]["status"] == "INDEXED"


def test_request_changes_preserves_version_and_next_walton_run_adds_version(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch)
    create_one(root)
    assert cli.decide_action(request_changes="ADR-001", actor="reviewer", note="Clarify rollback") == 0
    pending = load_adr(root, "ADR-001")
    assert pending["status"] == "UNDER_REVIEW"
    prepare_analysis(root)
    revised = create_proposals(root)[0]
    assert revised["adr_id"] == "ADR-001"
    assert len(revised["versions"]) == 2
    assert revised["current_version"]["version"] == 2
    assert revised["status"] == "PROPOSED"


def test_repeating_the_same_evaluation_reuses_its_adr(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch)
    first = create_one(root)
    assert create_proposals(root)[0]["adr_id"] == first["adr_id"]
    assert len(list((root / "decisions").glob("ADR-*.json"))) == 1


def test_cli_decide_show_and_history_expose_approval_and_versions(tmp_path, monkeypatch, capsys):
    root = initialize(tmp_path, monkeypatch)
    create_one(root)
    capsys.readouterr()
    assert cli.decide_action(request_changes="ADR-001", actor="reviewer", note="Please clarify") == 0
    capsys.readouterr()
    assert cli.decide_action(history="ADR-001") == 0
    history = json.loads(capsys.readouterr().out)
    assert history["lifecycle"][-1]["status"] == "UNDER_REVIEW"
    assert history["versions"][0]["version"] == 1
    assert cli.decide_action(show="ADR-001") == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["status"] == "UNDER_REVIEW"


def test_superseded_accepted_adr_is_not_retrieved_as_current(tmp_path, monkeypatch):
    root = initialize(tmp_path, monkeypatch)
    first = create_one(root)
    transition(root, first["adr_id"], "accept", actor="user")
    (root / "context.md").write_text("Updated hypothetical checkout context.", encoding="utf-8")
    second = create_proposals(root)[0]
    transition(root, second["adr_id"], "accept", actor="user", supersedes=first["adr_id"])
    records = [load_adr(root, "ADR-001"), load_adr(root, "ADR-002")]
    hits = []
    for record in records:
        attrs = metadata_for(record, json.loads((root / "config.json").read_text())["project_id"])
        hits.append({"attributes": attrs, "text": record["adr_id"]})
    hits[0]["attributes"]["decision_status"] = "ACCEPTED"  # The remote index may still hold the old status.
    accepted = _accepted_adr_hits(hits, root)
    assert [hit["text"] for hit in accepted] == ["ADR-002"]
    assert records[0]["status"] == "SUPERSEDED"


def test_toulmin_retrieves_accepted_katalIarc_and_external_but_filters_proposed(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    root = initialize(tmp_path, monkeypatch)
    create_one(root)
    context = json.loads((root / "context.json").read_text())
    context["quality_scenarios"] = [{"id": "QA-01", "quality_attribute": "availability", "description": "Recover"}]
    (root / "context.json").write_text(json.dumps(context), encoding="utf-8")
    evidence = {"evidence_status": "inferencia/hipótesis", "provenance": "agent"}
    (root / "policies.json").write_text(json.dumps({
        "obstacles": [{"id": "OBS-01", "scenario_id": "QA-01", "description": "A replica fails.", **evidence}],
        "countermeasures": [{
            "id": "CM-01", "obstacle_id": "OBS-01", "strategy": "reduce",
            "description": "Limit the duration of the interruption.", **evidence,
        }],
        "policies": [{"id": "POL-01", "countermeasure_id": "CM-01", "description": "A healthy replica takes over.", **evidence}],
    }), encoding="utf-8")
    # Create a second valid proposal with a remote-like accepted state without making an API request.
    second = create_proposals(root)[0]
    transition(root, second["adr_id"], "accept", actor="reviewer")
    project_id = json.loads((root / "config.json").read_text())["project_id"]
    hit_proposed = {"file_id": "f1", "filename": "proposal.md", "score": 0.9, "text": "proposal must be excluded", "attributes": {"origin": "kataliarc", "decision_status": "PROPOSED", "adr_id": "ADR-001", "adr_version": 1, "project_id": project_id}}
    hit_accepted = {"file_id": "f2", "filename": "accepted.md", "score": 0.8, "text": "accepted historical claim", "attributes": {"origin": "kataliarc", "decision_status": "ACCEPTED", "adr_id": second["adr_id"], "adr_version": 1, "project_id": project_id}}
    hit_external = {"file_id": "f3", "filename": "external.md", "score": 0.7, "text": "external ADR", "attributes": {"source_type": "external_adr"}}

    class FakeSearch:
        def search(self, query, *, max_results=10):
            return [hit_proposed, hit_accepted, hit_external]

    result = build_policy_matches(root, {"rag": {"enabled": True, "vector_store_id": "vs"}}, retriever=FakeSearch())
    texts = [item["text"] for item in result["rag"]["results"]]
    assert "proposal must be excluded" not in texts
    assert "accepted historical claim" in texts
    assert "external ADR" in texts


def test_walton_instructions_trace_critical_question_evidence():
    skill = Path(__file__).parents[1] / "src/kataliarc/templates/skills/walton/SKILL.md"
    text = skill.read_text(encoding="utf-8")
    assert "walton-schemes.json" in text
    assert "walton-questions.json" in text
    assert "policy-matches.json" in text
    assert "Historical ADRs are contextual evidence" in text
    assert "qualify its applicability to the current design" in text


def test_remote_index_retry_finds_existing_stable_index_key_without_duplicate_upload():
    from kataliarc.rag import OpenAIVectorStoreRetriever

    index_key = "stable-index-key"
    calls = []

    class Response:
        def __init__(self, payload): self.payload = payload
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return json.dumps(self.payload).encode()

    def opener(request, timeout):
        calls.append(request)
        assert request.get_method() == "GET"
        return Response({"data": [{"id": "file-existing", "status": "completed", "attributes": {"index_key": index_key}}], "has_more": False})

    adapter = OpenAIVectorStoreRetriever("mock-key", "vs-test", opener=opener)
    result = adapter.index_accepted_adr(filename="ADR-001.md", document="Accepted ADR", attributes={"index_key": index_key})
    assert result["file_id"] == "file-existing"
    assert len(calls) == 1


def test_problem_statement_links_measures_to_retained_obstacles_and_reads_legacy(tmp_path, monkeypatch):
    from kataliarc.adr import render_markdown
    from jsonschema import Draft202012Validator

    root = initialize(tmp_path, monkeypatch)
    prepare_analysis(root)
    context = cli.load_json(root / "context.json")
    scenario = context["quality_scenarios"][0]
    scenario["response_measure"] = {"metric": "recovery", "value": 30, "unit": "s"}
    (root / "context.json").write_text(json.dumps(context))
    obstacles = [{"id": oid, "scenario_id": scenario["id"]} for oid in ("OBS-01", "OBS-02")]
    (root / "policies.json").write_text(json.dumps({"obstacles": obstacles, "countermeasures": [], "policies": []}))
    tactics = cli.load_json(root / "tactics.json")
    tactics["discarded_obstacles"] = [{"obstacle_id": "OBS-02", "justification": "Duplicate cause."}]
    (root / "tactics.json").write_text(json.dumps(tactics))
    [record] = create_proposals(root)
    sections = record["current_version"]["sections"]
    assert sections["problem_statement"] == [{
        "scenario_id": scenario["id"], "description": scenario["description"],
        "response_measure": scenario["response_measure"], "obstacles": [obstacles[0]],
    }]
    assert "architectural_problem" not in sections
    schema = Draft202012Validator(cli.load_json(root / "schemas/adr.schema.json"))
    schema.validate(record)
    for version in [record["current_version"], *record["versions"]]:
        version["sections"].pop("problem_statement", None)
        version["sections"]["architectural_problem"] = "Legacy recovery problem"
    (root / "decisions/ADR-001.json").write_text(json.dumps(record))
    legacy = load_adr(root, "ADR-001")
    validate_record(legacy)
    schema.validate(legacy)
    assert "Legacy recovery problem" in render_markdown(legacy)


@pytest.mark.parametrize("cause", ["missing_information", "missing_knowledge", "search_gap", "no_feasible_solution", None])
def test_change_request_reaches_design_and_only_missing_information_reaches_pohl(
    tmp_path, monkeypatch, cause,
):
    root = initialize(tmp_path, monkeypatch)
    create_one(root)
    note = "Confirm the client's recovery target."
    args = ["kataliarc", "decide", "--request-changes", "ADR-001", "--note", note]
    if cause:
        args.extend(["--cause", cause])
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    expected = {"adr_id": "ADR-001", "version": 1, "note": note, "cause": cause}
    assert load_adr(root, "ADR-001")["history"][-1]["cause"] == cause

    prompts = []

    def capture(self, agent, prompt, cwd):
        prompts.append(prompt)
        return cli.AgentResult(0)

    monkeypatch.setattr(cli.AgentProvider, "run", capture)
    assert cli.run_stage("elicit", True) == 0
    if cause == "missing_information":
        assert json.dumps(expected, ensure_ascii=False) in prompts[0]
    else:
        assert note not in prompts[0]
    assert cli.run_stage("design", True, rag_enabled=False, ask_user=False) == 0
    assert json.loads((root / "toulmin-input.json").read_text())["change_request"] == expected
    assert "change_request" in prompts[1] and "tactics.md" in prompts[1]
    assert "no candidates in the catalog, ADRs, or experience" in prompts[1] or "candidatas en el catálogo, los ADR ni la experiencia" in prompts[1]

    create_proposals(root)
    assert cli.run_stage("design", True, rag_enabled=False, ask_user=False) == 0
    assert "change_request" not in json.loads((root / "toulmin-input.json").read_text())


def test_warning_compares_the_last_two_requests_across_versions(tmp_path, monkeypatch, capsys):
    root = initialize(tmp_path, monkeypatch)
    create_one(root)
    for cause, warning in [
        ("search_gap", False), ("search_gap", True), ("missing_knowledge", False),
        (None, False), (None, False), ("missing_knowledge", False),
    ]:
        assert cli.decide_action(request_changes="ADR-001", note="Revisit recovery", cause=cause) == 0
        assert ("Investigate the cause" in capsys.readouterr().err) == warning
        create_proposals(root)
    assert load_adr(root, "ADR-001")["current_version"]["version"] == 7


def test_change_request_requires_feedback_and_restricts_cause(tmp_path, monkeypatch, capsys):
    root = initialize(tmp_path, monkeypatch)
    create_one(root)
    assert cli.decide_action(request_changes="ADR-001", cause="search_gap", note="  ") == 2
    assert "--note" in capsys.readouterr().err
    assert cli.decide_action(accept="ADR-001", cause="search_gap") == 2
    assert cli.decide_action(request_changes="ADR-001", cause="unknown", note="Review") == 2
    assert load_adr(root, "ADR-001")["status"] == "PROPOSED"
