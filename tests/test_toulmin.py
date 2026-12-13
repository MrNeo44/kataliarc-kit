from collections import Counter
import hashlib
import io
import json
import math
from pathlib import Path
import re
from urllib.error import HTTPError

import pytest
from jsonschema import Draft202012Validator

from kataliarc import catalog_search, cli
from kataliarc.mechanisms import validate_mechanism_coverage
from kataliarc.rag import OpenAIEmbedder, OpenAIVectorStoreRetriever
from kataliarc.toulmin import (
    QUALITY_MODEL,
    build_design_prompt,
    build_mechanism_matches,
    build_toulmin_input,
    canonical_attribute,
    load_tactic_catalog,
    write_managed_json,
)


class FakeRetriever:
    def __init__(self):
        self.queries = []

    def search(self, query, *, max_results=10):
        self.queries.append((query, max_results))
        return [{
            "file_id": "file-adr-1",
            "filename": "ADR-001.md",
            "score": 0.82,
            "text": "Historical decision: use a cache with bounded invalidation.",
            "source_ref": {"filename": "ADR-001.md"},
        }]


@pytest.fixture
def mock_embeddings(monkeypatch):
    def install(vector_for):
        requests = []

        def open_request(request, *, timeout):
            assert request.full_url == "https://api.openai.com/v1/embeddings"
            assert request.get_method() == "POST"
            assert request.get_header("Authorization") == "Bearer test-embeddings-key"
            payload = json.loads(request.data)
            assert payload["encoding_format"] == "float"
            requests.append(payload)
            rows = [{"index": index, "embedding": vector_for(text)} for index, text in enumerate(payload["input"])]
            return io.BytesIO(json.dumps({"data": list(reversed(rows))}).encode("utf-8"))

        monkeypatch.setenv("OPENAI_API_KEY", "test-embeddings-key")
        monkeypatch.delenv("OPENAI_VECTOR_STORE_ID", raising=False)
        monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: OpenAIEmbedder(key, opener=open_request))
        return requests

    return install


def mechanism(index, description="Move writes to a healthy replica.", scenario_id="QS-02"):
    return {
        "id": f"MEC-{index:02d}",
        "scenario_id": scenario_id,
        "description": description,
        "evidence_status": "inferencia/hipótesis",
        "provenance": "agent",
    }


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def mechanism_project(tmp_path, mechanisms=None):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir(exist_ok=True)
    write_json(artifacts / "context.json", {
        **cli.FILES["context.json"],
        "quality_scenarios": [{
            "id": "QS-02",
            "quality_attribute": "availability",
            "description": "Hypothetical recovery after a replica fails.",
            "priority": "pendiente",
            "mandatory": False,
        }],
    })
    write_json(artifacts / "mechanisms.json", {"mechanisms": mechanisms if mechanisms is not None else [mechanism(1)]})
    return artifacts


def test_toulmin_retrieves_adrs_in_two_steps_and_preserves_provenance(tmp_path, mock_embeddings):
    mechanisms = [mechanism(1), mechanism(2, "Prevent the failed replica from accepting writes.")]
    artifacts = mechanism_project(tmp_path, mechanisms)
    requests = mock_embeddings(lambda text: [1, 0])
    retriever = FakeRetriever()
    config = {"rag": {"enabled": True, "vector_store_id": "vs-test", "max_results": 3, "max_queries": 3}}

    design = build_toulmin_input(artifacts, tmp_path, config, retriever=retriever)
    write_managed_json(artifacts / "toulmin-input.json", design)
    assert requests == []
    assert [(query["scenario_id"], query["tactic_id"]) for query in design["rag"]["queries"]] == [("QS-02", None)]
    assert "tactic_catalog" not in design

    report = build_mechanism_matches(artifacts, config, retriever=retriever)
    assert len(retriever.queries) == 3
    assert "scenario" in retriever.queries[0][0].lower()
    assert all("Architectural tactic mechanism" in query for query, _ in retriever.queries[1:])
    assert all(limit == 3 for _, limit in retriever.queries)
    assert report["rag"]["status"] == "retrieved"
    candidates = report["candidates_by_scenario"]["QS-02"]
    assert len(candidates) == 2
    assert all(len(candidate["mechanism_match_ids"]) == 2 for candidate in candidates)
    assert [query["tactic_id"] for query in report["rag"]["queries"]] == [candidate["id"] for candidate in candidates]
    assert [query["id"] for query in report["rag"]["queries"]] == ["RAG-Q002", "RAG-Q003"]
    evidence = report["rag"]["results"][0]
    assert evidence["evidence_id"] == design["rag"]["results"][0]["evidence_id"]
    assert evidence["historical_claim_status"] == "documentada"
    assert evidence["transfer_to_current_repository_status"] == "inferencia/hipótesis"
    assert len(evidence["retrieved_via"]) == 2
    assert design["safety"]["rag_store_was_modified"] is False


def test_matching_uses_only_mechanism_text_and_deduplicates_union(tmp_path, mock_embeddings):
    mechanisms = [mechanism(1), mechanism(2, "Fence the failed replica.")]
    artifacts = mechanism_project(tmp_path, mechanisms)
    context_path = artifacts / "context.json"
    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["business_requirements"] = [{"id": "BR-01", "critical": True, "evidence_status": "desconocida"}]
    context["quality_scenarios"].append({"id": "QS-03", "source_refs": ["BR-01"], "description": "Blocked scenario"})
    write_json(context_path, context)
    first = {
        "id": "T-01", "name": "Fictional first tactic", "mechanism": "Transfer control to a healthy replica.",
        "target_attributes": ["security"], "conditions": ["One healthy replica"], "limitations": ["Maintains quorum"],
    }
    tied = {**first, "id": "T-02", "name": "Fictional second tactic", "mechanism": "Redirect writes to a healthy node."}
    near = {**first, "id": "T-03", "name": "Fictional third tactic", "mechanism": "Route requests through a failover endpoint."}
    catalog_path = tmp_path / "catalog.json"
    write_json(catalog_path, {"source": {}, "tactics": [near, tied, first]})
    requests = mock_embeddings(lambda text: [2, 1] if text == near["mechanism"] else [1, 0])

    result = build_mechanism_matches(artifacts, {}, catalog_path=catalog_path)

    assert result["status"] == "ok"
    assert result["catalog_sha256"] == hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    assert [request["input"] for request in requests] == [
        [near["mechanism"], tied["mechanism"], first["mechanism"]],
        [item["description"] for item in mechanisms],
    ]
    assert result["text_fields"] == ["mechanism"]
    assert [cutoff["selected"] for cutoff in result["cutoffs"]] == [3, 3]
    assert [match["tactic_id"] for match in result["matches"]] == ["T-01", "T-02", "T-03"] * 2
    assert result["candidates_by_scenario"] == {"QS-02": [
        {**first, "mechanism_match_ids": ["MM-01", "MM-04"]},
        {**tied, "mechanism_match_ids": ["MM-02", "MM-05"]},
        {**near, "mechanism_match_ids": ["MM-03", "MM-06"]},
    ]}


@pytest.mark.parametrize(("scores", "options", "cut_index", "largest_gap", "selected"), [
    pytest.param([0.82, 0.78, 0.74, 0.52, 0.49], {}, 3, 0.22, 4, id="largest-gap"),
    pytest.param(
        [0.99, 0.79, 0.76, 0.74, 0.70, 0.69, 0.08],
        {"mechanism_k_min": 3, "mechanism_k_max": 4}, 4, 0.04, 4, id="bounded-range",
    ),
    pytest.param([0.97, 0.94, 0.90, 0.80, 0.70, 0.68], {}, 3, 0.1, 4, id="earliest-tied-gap"),
    pytest.param([0.82, 0.79, 0.74], {"mechanism_k_min": 3}, None, None, 3, id="at-minimum"),
])
def test_mechanism_cutoff_records_all_scores_and_emits_only_selected_matches(
    tmp_path, mock_embeddings, scores, options, cut_index, largest_gap, selected,
):
    artifacts = mechanism_project(tmp_path)
    scores_by_id = {f"T-{index:02d}": score for index, score in enumerate(scores, start=1)}
    tactics = [{"id": identifier, "name": f"Tactic {identifier}", "mechanism": identifier} for identifier in reversed(scores_by_id)]
    catalog_path = tmp_path / "catalog.json"
    write_json(catalog_path, {"source": {}, "tactics": tactics})

    def vector_for(text):
        if text == mechanism(1)["description"]:
            return [1, 0]
        score = scores_by_id[text]
        return [score, math.sqrt(1 - score * score)]

    mock_embeddings(vector_for)
    report = build_mechanism_matches(artifacts, {"toulmin": options}, catalog_path=catalog_path)
    expected_scores = [{"id": identifier, "score": score} for identifier, score in scores_by_id.items()]
    assert report["status"] == "ok"
    assert report["cutoffs"] == [{
        "mechanism_id": "MEC-01", "method": "largest_gap",
        "k_min": options.get("mechanism_k_min", 1), "k_max": options.get("mechanism_k_max", 5), "buffer": 1,
        "cut_index": cut_index, "largest_gap": largest_gap, "selected": selected, "scores": expected_scores,
    }]
    assert report["matches"] == [
        {
            "id": f"MM-{rank:02d}", "mechanism_id": "MEC-01", "tactic_id": item["id"],
            "score": item["score"], "rank": rank, "within_cutoff": True, "embedding_model": "text-embedding-3-small",
        }
        for rank, item in enumerate(expected_scores[:selected], start=1)
    ]


@pytest.mark.parametrize("options", [
    {"mechanism_k_min": 5, "mechanism_k_max": 4},
    {"mechanism_k_min": 0},
    {"mechanism_k_min": 3.0},
    {"mechanism_k_max": "15"},
    {"mechanism_k_max": True},
    {"mechanism_buffer": -1},
    {"mechanism_buffer": 1.5},
    {"mechanism_max_per_scenario": 0},
    {"embedding_model": ""},
])
def test_invalid_mechanism_config_is_rejected_before_embedding(tmp_path, monkeypatch, options):
    artifacts = mechanism_project(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Invalid config skips embeddings"))
    with pytest.raises(ValueError, match="Invalid Toulmin config"):
        build_mechanism_matches(artifacts, {"toulmin": options})


@pytest.mark.parametrize(("items", "maximum", "message"), [
    ([], 1, "requires 1 to 1 mechanisms"),
    ([mechanism(1), mechanism(2)], 1, "found 2"),
    ([mechanism(1, scenario_id="QS-99")], 5, "unknown scenario QS-99"),
    ([mechanism(1), mechanism(1)], 5, "duplicate mechanism ID MEC-01"),
    ([{**mechanism(1), "evidence_status": "documentada"}], 5, "inferencia/hipótesis"),
    ([{**mechanism(1), "provenance": "user"}], 5, "agent"),
    ([mechanism(1, description="  ")], 5, ".description"),
    ([{**mechanism(1), "id": "MEC-1"}], 5, ".id"),
])
def test_match_validates_mechanisms_before_retrieval(tmp_path, monkeypatch, items, maximum, message):
    artifacts = mechanism_project(tmp_path, items)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Invalid hypotheses skip embeddings"))
    with pytest.raises(ValueError, match=message):
        build_mechanism_matches(artifacts, {"toulmin": {"mechanism_max_per_scenario": maximum}})


def test_iso_25010_attributes_are_normalized_for_scenario_metadata():
    characteristics = QUALITY_MODEL["characteristics"]
    assert len(characteristics) == 9
    assert sum(len(item["subcharacteristics"]) for item in characteristics) == 40
    for characteristic in characteristics:
        for attribute in (characteristic, *characteristic["subcharacteristics"]):
            for label in (attribute["id"], *attribute["aliases"]):
                assert canonical_attribute(label) == attribute["id"]


def test_catalog_embedding_cache_refreshes_when_hash_model_or_text_fields_change(tmp_path, mock_embeddings):
    artifacts = mechanism_project(tmp_path)
    catalog_path = tmp_path / "catalog.json"
    catalog = load_tactic_catalog()
    catalog["tactics"] = catalog["tactics"][:2]
    contents = json.dumps(catalog)
    catalog_path.write_text(contents, encoding="utf-8")
    requests = mock_embeddings(lambda text: [1, 0])
    config = {"toulmin": {"embedding_model": "text-embedding-3-small"}}
    cache_path = artifacts / "cache" / "catalog-embeddings.json"

    build_mechanism_matches(artifacts, config, catalog_path=catalog_path)
    assert requests[1]["input"] == [mechanism(1)["description"]]
    assert len(requests) == 2
    build_mechanism_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 3
    assert requests[2] == requests[1]

    config["toulmin"]["embedding_model"] = "text-embedding-3-large"
    build_mechanism_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 5
    assert [request["model"] for request in requests[3:5]] == ["text-embedding-3-large"] * 2

    catalog_path.write_text(contents + "\n", encoding="utf-8")
    build_mechanism_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 7
    legacy_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    del legacy_cache["text_fields"]
    write_json(cache_path, legacy_cache)
    build_mechanism_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 9
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert cache["text_fields"] == ["mechanism"]
    assert cache["model"] == "text-embedding-3-large"
    assert cache["catalog_sha256"] == hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    assert len(cache["embeddings"]) == len(catalog["tactics"])


@pytest.mark.parametrize("enabled", [False, True])
def test_match_skips_without_a_key_or_when_rag_is_disabled(tmp_path, monkeypatch, enabled):
    artifacts = mechanism_project(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    if not enabled:
        monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Embeddings must be skipped"))

    report = build_mechanism_matches(artifacts, {"rag": {"enabled": enabled}})
    assert report["candidates_by_scenario"] == {"QS-02": []}
    assert report["status"] == "skipped"
    assert ("OPENAI_API_KEY" if enabled else "--no-rag") in report["warnings"][0]
    assert report["matches"] == report["cutoffs"] == report["rag"]["queries"] == []


def test_embedding_failure_preserves_scenario_adr_retrieval(tmp_path, monkeypatch):
    artifacts = mechanism_project(tmp_path)

    def open_request(request, *, timeout):
        raise HTTPError(request.full_url, 429, "private API detail", None, None)

    config = {"rag": {"enabled": True, "vector_store_id": "vs-test"}}
    monkeypatch.setenv("OPENAI_API_KEY", "test-embeddings-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: OpenAIEmbedder(key, opener=open_request))
    design = build_toulmin_input(artifacts, tmp_path, config, retriever=FakeRetriever())
    report = build_mechanism_matches(artifacts, config, retriever=FakeRetriever())
    assert report["candidates_by_scenario"] == {"QS-02": []}
    assert report["matches"] == report["cutoffs"] == []
    assert report["status"] == "error"
    assert report["warnings"] == ["OpenAI embeddings request failed (HTTP 429)."]
    assert design["rag"]["status"] == "retrieved"
    assert [(query["scenario_id"], query["tactic_id"]) for query in design["rag"]["queries"]] == [("QS-02", None)]


def test_tactics_schema_validates_origins_and_requires_coverage_for_new_alternatives():
    path = Path(cli.__file__).parent / "resources" / "schemas" / "tactics.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    legacy = {"id": "T-01", "name": "Hypothetical tactic"}
    derived = {"match_type": "derived", "mechanism_id": "MEC-02", "justification": "A new mechanism is required."}
    matched = {"match_type": "mechanism", "mechanism_match_ids": ["MM-01", "MM-02"]}
    valid_tactics = [legacy, {**legacy, "candidate_origin": matched}, {**legacy, "candidate_origin": derived}]
    example = {**cli.FILES["tactics.json"], "tactics": valid_tactics}
    assert validator.is_valid(example)
    alternative = {"id": "ALT-01", "tactic_ids": ["T-01"]}
    assert not validator.is_valid({**example, "alternatives": [alternative]})
    alternative["covered_mechanism_ids"] = ["MEC-01", "MEC-02"]
    assert validator.is_valid({**example, "alternatives": [alternative]})
    for origin in (
        None, {"match_type": "semantic", "score": 0.8},
        {"match_type": "mechanism", "mechanism_match_ids": []},
        {"match_type": "mechanism", "mechanism_match_ids": ["MM-01", "MM-01"]},
        {"match_type": "derived", "justification": "No mechanism ID."},
        {**derived, "justification": "  "},
    ):
        assert not validator.is_valid({**example, "tactics": [{**legacy, "candidate_origin": origin}]})


def test_bass_catalog_covers_tactic_figures_and_resolves_attributes():
    tactics = load_tactic_catalog()["tactics"]
    assert len({tactic["id"] for tactic in tactics}) == len(tactics)
    counts = Counter()
    for tactic in tactics:
        assert all(canonical_attribute(attribute) for attribute in tactic["target_attributes"])
        for reference in tactic["source_refs"]:
            figure = re.search(r"fig\. (\d+\.\d+)", reference)
            if figure:
                counts[figure[1]] += 1
    assert counts == {
        "4.3": 26, "5.3": 6, "6.3": 12, "7.3": 10, "8.3": 15,
        "9.3": 12, "10.3": 18, "11.3": 18, "12.4": 8, "13.3": 7,
    }


def test_match_uses_remaining_adr_query_budget_after_scenario_queries(tmp_path, mock_embeddings):
    artifacts = mechanism_project(tmp_path)
    requests = mock_embeddings(lambda text: [1, 0])
    config = {"rag": {"enabled": True, "vector_store_id": "vs-test", "max_queries": 1}}
    retriever = FakeRetriever()
    design = build_toulmin_input(artifacts, tmp_path, config, retriever=retriever)
    write_managed_json(artifacts / "toulmin-input.json", design)
    match = build_mechanism_matches(artifacts, config, retriever=retriever)
    assert len(retriever.queries) == 1
    assert requests and match["matches"]
    assert match["rag"]["queries"] == []
    assert "RAG query limit reached" in match["rag"]["warnings"][0]


def test_utility_tree_references_context_scenarios_without_copying_them(tmp_path):
    from kataliarc.toulmin import collect_scenarios

    (tmp_path / "context.json").write_text(json.dumps({
        "constraints": [],
        "quality_scenarios": [{"id": "S1", "quality_attribute": "availability", "description": "Recover within 30s", "priority": "pendiente", "mandatory": False}],
    }), encoding="utf-8")
    (tmp_path / "utility-tree.json").write_text(json.dumps({
        "quality_attributes": [{"name": "availability", "scenario_ids": ["S1"]}],
    }), encoding="utf-8")
    scenarios, _, _ = collect_scenarios(tmp_path)
    assert len(scenarios) == 1
    assert scenarios[0]["priority"] == "pendiente"
    assert scenarios[0]["mandatory"] is False
    assert scenarios[0]["origins"] == ["context.json", "utility-tree.json"]


def test_repository_scan_skips_environment_secrets_and_never_executes_code(tmp_path):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    (tmp_path / "app.py").write_text("class Service:\n    pass\n", encoding="utf-8")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=must-not-appear\n", encoding="utf-8")
    result = build_toulmin_input(artifacts, tmp_path, {"rag": {"enabled": False}})
    serialized = json.dumps(result)
    assert "must-not-appear" not in serialized
    assert ".env" not in serialized
    assert result["safety"]["repository_code_was_executed"] is False
    assert result["repository"]["read_only"] is True
    assert result["repository"]["findings"]


def test_vector_store_adapter_posts_to_search_endpoint_with_bounded_request():
    calls = []

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return json.dumps({"data": [{"file_id": "f1", "filename": "ADR.md", "score": 0.7, "content": [{"type": "text", "text": "Decision"}]}]}).encode()

    def opener(request, timeout):
        calls.append((request, timeout))
        return Response()

    retriever = OpenAIVectorStoreRetriever("secret", "vs/id", opener=opener)
    result = retriever.search("scenario", max_results=7)
    request, _ = calls[0]
    assert request.full_url.endswith("/v1/vector_stores/vs%2Fid/search")
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"query": "scenario", "max_num_results": 7}
    assert result[0]["text"] == "Decision"
    assert "secret" not in json.dumps(result)


@pytest.mark.parametrize(("language", "no_repeat_questions", "no_restate", "score_rule"), [
    (
        "en", "Do not ask the user again.", "Do not restate catalog tactics or ADR content",
        "After the cutoff, do not use scores to prefer one tactic over another.",
    ),
    (
        "es", "No vuelvas a preguntar al usuario.", "No repitas tácticas del catálogo ni contenido de los ADR",
        "Después del corte, no uses puntuaciones para preferir una táctica sobre otra.",
    ),
])
def test_design_prompt_orders_mechanisms_after_tacit_and_before_adrs(language, no_repeat_questions, no_restate, score_rule):
    prompt = build_design_prompt(Path(".kataliarc/toulmin-input.json"), language)
    steps = re.findall(r"^[a-e]\. .+$", prompt, re.MULTILINE)
    assert [step[:2] for step in steps] == ["a.", "b.", "c.", "d.", "e."]
    user_step, model_step, mechanisms_step, review_step, adr_step = steps
    assert all(fragment in user_step for fragment in (
        "tacit_elicitation", "ProjectExperience (EXP-NN)", "project_context", "solution", "observed_outcome",
        '"user answer during kataliarc toulmin design"', '"inferencia/hipótesis"', "not_elicited", no_repeat_questions,
    ))
    assert all(fragment in model_step for fragment in (
        "ExpertHeuristic (HEU-NN)", '"Model knowledge with no citable source"', '"inferencia/hipótesis"', no_restate,
    ))
    assert all(fragment in mechanisms_step for fragment in (
        "mechanism_max_per_scenario", "mechanisms.json", "kataliarc toulmin match", "--no-rag", "MEC-NN",
    ))
    assert "mechanism-matches.json" in review_step
    assert "discarded_mechanisms" in review_step
    assert all(fragment in adr_step for fragment in ("rag.results", "toulmin-input.json", "mechanism-matches.json"))
    assert "candidate_tactics_by_scenario" not in prompt
    assert all(fragment in prompt for fragment in (
        "tactics.json", "alternatives.md", "EXP-NN", "HEU-NN", "source_refs", "candidate_origin", "derived",
        "mechanism_match_ids", "covered_mechanism_ids", "→", score_rule,
    ))


def test_design_cli_prepares_inputs_and_invokes_provider_only_for_design(tmp_path, monkeypatch, mock_embeddings):
    project = tmp_path / "kataliarc-project"
    repo = tmp_path / "service"
    project.mkdir()
    repo.mkdir()
    monkeypatch.chdir(project)
    cli.init("codex", language="en")
    artifacts = project / ".kataliarc"
    context_path = artifacts / "context.json"
    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["quality_scenarios"] = [{"id": "QS-02", "quality_attribute": "availability", "description": "Hypothetical recovery"}]
    context_path.write_text(json.dumps(context), encoding="utf-8")
    (repo / "README.md").write_text("Service architecture overview", encoding="utf-8")
    (repo / "main.py").write_text("class Service:\n    pass\n", encoding="utf-8")
    monkeypatch.delenv("OPENAI_VECTOR_STORE_ID", raising=False)
    requests = mock_embeddings(lambda text: [1, 0])
    calls = []

    class ProviderResult:
        returncode = 0
        error = None

    class Provider:
        def run(self, agent, prompt, cwd):
            package = json.loads((artifacts / "toulmin-input.json").read_text(encoding="utf-8"))
            calls.append((agent, prompt, cwd, package, len(requests)))
            write_json(artifacts / "mechanisms.json", {"mechanisms": [mechanism(1)]})
            assert cli.toulmin_match() == 0
            return ProviderResult()

    monkeypatch.setattr(cli, "AgentProvider", Provider)
    assert cli.run_stage("design", True, repository=repo, ask_user=False) == 0
    assert calls and "toulmin-input.json" in calls[0][1]
    assert calls[0][1].startswith("Delegate the phase below to the `toulmin` subagent")
    assert calls[0][2] == project
    package = calls[0][3]
    assert package["mechanism_selection"] == {
        "status": "pending",
        "embedding_model": "text-embedding-3-small",
        "mechanism_max_per_scenario": 5,
        "mechanism_k_min": 1,
        "mechanism_k_max": 5,
        "mechanism_buffer": 1,
        "rag_enabled": True,
    }
    assert "tactic_catalog" not in package
    assert calls[0][4] == 0
    report = json.loads((artifacts / "mechanism-matches.json").read_text(encoding="utf-8"))
    assert report["status"] == "ok"
    [cutoff] = report["cutoffs"]
    assert (cutoff["method"], cutoff["cut_index"], cutoff["selected"]) == ("largest_gap", 1, 2)
    embeddings_request_count = len(requests)

    assert cli.run_stage("design", True, repository=repo, rag_enabled=False, ask_user=False) == 0
    package = calls[1][3]
    assert package["rag"]["status"] == "disabled"
    assert package["mechanism_selection"]["rag_enabled"] is False
    report = json.loads((artifacts / "mechanism-matches.json").read_text(encoding="utf-8"))
    assert report["status"] == "skipped"
    assert report["matches"] == report["rag"]["queries"] == []
    assert "--no-rag" in report["warnings"][0]
    assert len(requests) == embeddings_request_count
    assert package["repository"]["repository_path"] == str(repo.resolve())
    assert cli.run_stage("evaluate", False) == 0
    assert len(calls) == 2


def test_design_writes_blocked_scenario_and_critical_source_ids(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", language="en") == 0
    artifacts = tmp_path / ".kataliarc"
    path = artifacts / "context.json"
    context = json.loads(path.read_text(encoding="utf-8"))
    context["business_requirements"] = [{
        "id": "BR-01", "description": "Hypothetical regulatory requirement",
        "critical": True, "evidence_status": "desconocida",
    }]
    context["quality_scenarios"] = [{
        "id": "QS-01", "description": "Hypothetical recovery scenario", "quality_attribute": "availability",
        "source_refs": ["BR-01"], "evidence_status": "documentada",
        "missing_information": ["Confirm the requirements that apply"],
    }]
    path.write_text(json.dumps(context), encoding="utf-8")
    with monkeypatch.context() as blocked_run:
        blocked_run.setenv("OPENAI_API_KEY", "unused-test-key")
        blocked_run.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("A fully blocked design skips embeddings"))
        blocked_run.setattr(cli, "AgentProvider", lambda: pytest.fail("A fully blocked design should not start a provider"))
        assert cli.run_stage("design", True) == 0

    data = json.loads((artifacts / "toulmin-input.json").read_text(encoding="utf-8"))
    scenario = data["quality_scenarios"][0]
    assert scenario["scenario_readiness"] == "blocked"
    assert scenario["source_refs"] == scenario["blocked_by"] == ["BR-01"]
    assert scenario["evidence_status"] == "documentada"
    assert data["rag"]["queries"] == []
    assert "tactic_catalog" not in data
    write_json(artifacts / "mechanisms.json", {"mechanisms": [mechanism(1, scenario_id="QS-01")]})
    with pytest.raises(ValueError, match="references blocked scenario QS-01"):
        build_mechanism_matches(artifacts, {}, rag_enabled=False)

    analysis_path = artifacts / "repository-analysis.json"
    previous_analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    assert previous_analysis.pop("managed_by") == "kataliarc-toulmin"
    analysis_path.write_text(json.dumps(previous_analysis), encoding="utf-8")
    context["business_requirements"][0]["evidence_status"] = "documentada"
    context["quality_scenarios"][0]["missing_information"] = []
    path.write_text(json.dumps(context), encoding="utf-8")
    monkeypatch.setattr(cli.AgentProvider, "run", lambda *args: cli.AgentResult(0))

    assert cli.run_stage("design", True, rag_enabled=False) == 0

    data = json.loads((artifacts / "toulmin-input.json").read_text(encoding="utf-8"))
    assert data["quality_scenarios"][0]["scenario_readiness"] == "ready"
    assert "blocked_by" not in data["quality_scenarios"][0]
    assert json.loads(analysis_path.read_text(encoding="utf-8"))["managed_by"] == "kataliarc-toulmin"


def test_design_allows_scenarios_based_on_a_noncritical_assumption(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", language="en") == 0
    artifacts = tmp_path / ".kataliarc"
    path = artifacts / "context.json"
    context = json.loads(path.read_text(encoding="utf-8"))
    context["architectural_context"] = {
        "id": "CTX-01", "evidence_status": "inferencia/hipótesis",
        "assumption": "Hypothetical assumption about team availability",
        "risk": "Staffing may change",
        "impact": "Operational estimates remain provisional",
    }
    context["quality_scenarios"] = [
        {"id": "QS-01", "description": "Hypothetical scenario", "source_refs": ["CTX-01"]},
        {
            "id": "QS-02", "description": "Hypothetical scenario with an open question",
            "source_refs": ["CTX-01"], "missing_information": ["Confirm operating hours"],
        },
    ]
    path.write_text(json.dumps(context), encoding="utf-8")
    monkeypatch.setattr(cli.AgentProvider, "run", lambda *args: cli.AgentResult(0))

    assert cli.run_stage("design", True, rag_enabled=False) == 0

    scenarios = json.loads((artifacts / "toulmin-input.json").read_text(encoding="utf-8"))["quality_scenarios"]
    assert [scenario["scenario_readiness"] for scenario in scenarios] == ["ready", "pending"]
    assert all(scenario["source_refs"] == ["CTX-01"] and "blocked_by" not in scenario for scenario in scenarios)


def test_init_accepts_vector_store_id_without_persisting_credentials(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", rag_vector_store_id="vs-example") == 0
    config = json.loads((tmp_path / ".kataliarc/config.json").read_text(encoding="utf-8"))
    assert config["rag"]["vector_store_id"] == "vs-example"
    assert "api_key" not in json.dumps(config).lower()


def test_rag_test_makes_one_query_without_invoking_an_agent(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex", rag_vector_store_id="vs-example") == 0
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    calls = []

    class FakeSearch:
        def __init__(self, api_key, vector_store_id):
            assert api_key == "test-key"
            assert vector_store_id == "vs-example"
        def search(self, query, *, max_results):
            calls.append((query, max_results))
            return [{"adr_id": "ADR-007", "filename": "ADR-007.md", "score": 0.9, "text": "not printed"}]

    monkeypatch.setattr(cli, "OpenAIVectorStoreRetriever", FakeSearch)
    assert cli.rag_test("cache latency", 1) == 0
    output = capsys.readouterr().out
    assert calls == [("cache latency", 1)]
    assert "ADR-007" in output
    assert "not printed" not in output


def test_rag_test_fails_without_store_id_or_api_key_without_network(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert cli.rag_test("test") == 2
    assert "No vector store ID configured" in capsys.readouterr().err


def test_role_action_cli_routes_toulmin_design_to_configured_provider(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cli.init("gemini")
    calls = []
    monkeypatch.setattr(cli, "run_stage", lambda stage, with_agent, **kwargs: calls.append((stage, with_agent, kwargs)) or 0)
    monkeypatch.setattr("sys.argv", ["kataliarc", "toulmin", "design", "--repo", str(tmp_path), "--no-rag"])
    try:
        cli.main()
    except SystemExit as exc:
        assert exc.code == 0
    assert calls == [("design", True, {"repository": Path(tmp_path), "rag_enabled": False, "ask_user": True})]


def test_match_cli_no_rag_writes_skipped_report_without_a_provider(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    artifacts = mechanism_project(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(cli, "AgentProvider", lambda: pytest.fail("Match is a local command."))
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("No RAG means no embeddings."))
    monkeypatch.setattr("sys.argv", ["kataliarc", "toulmin", "match", "--no-rag"])

    with pytest.raises(SystemExit) as success:
        cli.main()
    assert success.value.code == 0
    output = artifacts / "mechanism-matches.json"
    before = output.read_text(encoding="utf-8")
    report = json.loads(before)
    assert report["status"] == "skipped"
    assert report["matches"] == []
    assert "--no-rag" in capsys.readouterr().err

    write_json(artifacts / "mechanisms.json", {"mechanisms": []})
    with pytest.raises(SystemExit) as invalid:
        cli.main()
    assert invalid.value.code == 2
    assert "requires 1 to 5 mechanisms" in capsys.readouterr().err
    assert output.read_text(encoding="utf-8") == before


def test_validate_checks_alternative_coverage_against_members_and_current_matches(
    tmp_path, monkeypatch, mock_embeddings, capsys,
):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    mechanisms = [mechanism(1), mechanism(2, "Fence the failed replica.")]
    artifacts = mechanism_project(tmp_path, mechanisms)
    mock_embeddings(lambda text: [1, 0])
    assert cli.toulmin_match() == 0
    report = json.loads((artifacts / "mechanism-matches.json").read_text(encoding="utf-8"))
    matched = report["matches"][0]
    derived = "T-DERIVED-01"
    alternative = {
        "id": "ALT-01",
        "tactic_ids": [matched["tactic_id"], derived],
        "covered_mechanism_ids": ["MEC-01", "MEC-02"],
    }
    tactics = {
        **cli.FILES["tactics.json"],
        "tactics": [
            {"id": matched["tactic_id"], "candidate_origin": {
                "match_type": "mechanism", "mechanism_match_ids": [matched["id"]],
            }},
            {"id": derived, "candidate_origin": {
                "match_type": "derived", "mechanism_id": "MEC-02", "justification": "A hypothetical fencing decision.",
            }},
        ],
        "alternatives": [alternative],
    }
    assert validate_mechanism_coverage(tactics, mechanisms, report) == []
    alternative["tactic_ids"].remove(derived)
    assert "without a member tactic: MEC-02" in " ".join(validate_mechanism_coverage(tactics, mechanisms, report))
    alternative["covered_mechanism_ids"].remove("MEC-02")
    write_json(artifacts / "tactics.json", tactics)
    assert cli.validate() == 1
    assert "ALT-01 is missing mechanisms: MEC-02" in capsys.readouterr().err

    tactics["tactics"].pop()
    tactics["discarded_mechanisms"] = [{"mechanism_id": "MEC-02", "justification": "Fencing is covered by the deployment environment."}]
    assert validate_mechanism_coverage(tactics, mechanisms, report) == []
    mechanisms[0]["description"] = "Activate a different replica."
    assert "no current match" in " ".join(validate_mechanism_coverage(tactics, mechanisms, report))


def test_mechanism_metamodel_and_toulmin_skill_mirror():
    root = Path(__file__).resolve().parents[1]
    package = root / "src/kataliarc"
    assert (package / "templates/skills/toulmin/SKILL.md").read_bytes() == (
        root / ".agents/skills/kataliarc-toulmin/SKILL.md"
    ).read_bytes()
    domain = json.loads((package / "resources/metamodel/domain.json").read_text(encoding="utf-8"))
    assert set(domain["entities"]["Mechanism"]["attributes"]) == {
        "id", "scenario_id", "description", "evidence_status", "provenance",
    }
    assert set(domain["entities"]["MechanismMatch"]["attributes"]) == {
        "id", "mechanism_id", "tactic_id", "score", "rank", "within_cutoff", "embedding_model",
    }
    assert domain["entities"]["ArchitecturalTactic"]["attributes"]["mechanism"] == "string"
    assert {
        ("QualityScenario", "Mechanism", "addressed_by"),
        ("Mechanism", "MechanismMatch", "has_match"),
        ("MechanismMatch", "ArchitecturalTactic", "points_to"),
    } <= {(item["from"], item["to"], item["name"]) for item in domain["relationships"]}


def test_role_action_cli_rejects_unmapped_pair():
    import pytest
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["pohl", "design"])
    assert exc.value.code == 2
