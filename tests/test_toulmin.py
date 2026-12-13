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
from kataliarc.policies import validate_policy_coverage
from kataliarc.rag import OpenAIEmbedder, OpenAIVectorStoreRetriever
from kataliarc.toulmin import (
    QUALITY_MODEL,
    build_design_prompt,
    build_policy_matches,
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


def obstacle(index, description="The current replica stops accepting writes.", scenario_id="QS-02"):
    return {
        "id": f"OBS-{index:02d}",
        "scenario_id": scenario_id,
        "description": description,
        "evidence_status": "inferencia/hipótesis",
        "provenance": "agent",
    }


def policy(index, description="Writes reach a healthy replica after a failure.", obstacle_id="OBS-01"):
    return {
        "id": f"POL-{index:02d}",
        "obstacle_id": obstacle_id,
        "description": description,
        "evidence_status": "inferencia/hipótesis",
        "provenance": "agent",
    }


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def hypotheses(policies=None, obstacles=None):
    return {
        "obstacles": obstacles if obstacles is not None else [obstacle(1)],
        "policies": policies if policies is not None else [policy(1)],
    }


def policy_project(tmp_path, policies=None, obstacles=None):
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
    write_json(artifacts / "policies.json", hypotheses(policies, obstacles))
    return artifacts


def test_toulmin_retrieves_adrs_in_two_steps_and_preserves_provenance(tmp_path, mock_embeddings):
    policies = [policy(1), policy(2, "Prevent the failed replica from accepting writes.")]
    artifacts = policy_project(tmp_path, policies)
    requests = mock_embeddings(lambda text: [1, 0])
    retriever = FakeRetriever()
    config = {"rag": {"enabled": True, "vector_store_id": "vs-test", "max_results": 3, "max_queries": 3}}

    design = build_toulmin_input(artifacts, tmp_path, config, retriever=retriever)
    write_managed_json(artifacts / "toulmin-input.json", design)
    assert requests == []
    assert [(query["scenario_id"], query["tactic_id"]) for query in design["rag"]["queries"]] == [("QS-02", None)]
    assert "tactic_catalog" not in design

    report = build_policy_matches(artifacts, config, retriever=retriever)
    assert len(retriever.queries) == 3
    assert "scenario" in retriever.queries[0][0].lower()
    assert all("Architectural tactic mechanism" in query for query, _ in retriever.queries[1:])
    assert all(limit == 3 for _, limit in retriever.queries)
    assert report["rag"]["status"] == "retrieved"
    candidates = report["candidates_by_scenario"]["QS-02"]
    assert len(candidates) == 2
    assert all(len(candidate["policy_match_ids"]) == 2 for candidate in candidates)
    assert [query["tactic_id"] for query in report["rag"]["queries"]] == [candidate["id"] for candidate in candidates]
    assert [query["id"] for query in report["rag"]["queries"]] == ["RAG-Q002", "RAG-Q003"]
    evidence = report["rag"]["results"][0]
    assert evidence["evidence_id"] == design["rag"]["results"][0]["evidence_id"]
    assert evidence["historical_claim_status"] == "documentada"
    assert evidence["transfer_to_current_repository_status"] == "inferencia/hipótesis"
    assert len(evidence["retrieved_via"]) == 2
    assert design["safety"]["rag_store_was_modified"] is False


def test_matching_uses_only_mechanism_text_and_deduplicates_union(tmp_path, mock_embeddings):
    policies = [policy(1), policy(2, "Fence the failed replica.", "OBS-02")]
    obstacles = [obstacle(1), obstacle(2, "Both replicas attempt to accept writes.")]
    artifacts = policy_project(tmp_path, policies, obstacles)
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

    result = build_policy_matches(artifacts, {}, catalog_path=catalog_path)

    assert result["status"] == "ok"
    assert result["catalog_sha256"] == hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    assert [request["input"] for request in requests] == [
        [near["mechanism"], tied["mechanism"], first["mechanism"]],
        [item["description"] for item in policies + obstacles],
    ]
    assert result["text_fields"] == ["mechanism"]
    assert [cutoff["selected"] for cutoff in result["cutoffs"]] == [3, 3]
    assert [match["tactic_id"] for match in result["matches"]] == ["T-01", "T-02", "T-03"] * 2
    assert [match["obstacle_id"] for match in result["matches"]] == ["OBS-01"] * 3 + ["OBS-02"] * 3
    assert result["candidates_by_scenario"] == {"QS-02": [
        {**first, "policy_match_ids": ["PM-01", "PM-04"]},
        {**tied, "policy_match_ids": ["PM-02", "PM-05"]},
        {**near, "policy_match_ids": ["PM-03", "PM-06"]},
    ]}


@pytest.mark.parametrize(("threshold", "expected"), [
    (0.90, [
        {"kind": "obstacle", "ids": ["OBS-01", "OBS-02"], "score": 0.9},
        {"kind": "policy", "ids": ["POL-01", "POL-02"], "score": 0.9},
    ]),
    (0.901, []),
])
def test_redundancy_checks_only_siblings_with_inclusive_threshold(tmp_path, mock_embeddings, threshold, expected):
    obstacles = [obstacle(i, f"Obstacle {i}", "QS-02" if i < 4 else "QS-03") for i in range(1, 5)]
    policies = [
        policy(i, f"Policy {i}", f"OBS-{parent:02d}") for i, parent in enumerate([1, 1, 1, 2, 3, 4], start=1)
    ]
    artifacts = policy_project(tmp_path, policies, obstacles)
    context_path = artifacts / "context.json"
    context = json.loads(context_path.read_text(encoding="utf-8"))
    context["quality_scenarios"].append({"id": "QS-03", "description": "Another simulated scenario"})
    write_json(context_path, context)
    same, near, distinct = [1, 0, 0], [0.9, math.sqrt(1 - 0.9**2), 0], [0, 0, 1]
    vectors = dict(zip(
        [item["description"] for item in obstacles + policies],
        [same, near, distinct, same, same, near, distinct, same, distinct, near],
    ))
    requests = mock_embeddings(lambda desc: vectors.get(desc, distinct))
    report = build_policy_matches(artifacts, {"toulmin": {"redundancy_threshold": threshold}})
    assert report["redundancy_threshold"] == threshold
    assert report["redundancy_warnings"] == expected
    assert requests[-1]["input"] == [item["description"] for item in policies + obstacles]


@pytest.mark.parametrize(("scores", "options", "cut_index", "largest_gap", "selected"), [
    pytest.param([0.82, 0.78, 0.74, 0.52, 0.49], {}, 3, 0.22, 4, id="largest-gap"),
    pytest.param(
        [0.99, 0.79, 0.76, 0.74, 0.70, 0.69, 0.08],
        {"policy_k_min": 3, "policy_k_max": 4}, 4, 0.04, 4, id="bounded-range",
    ),
    pytest.param([0.97, 0.94, 0.90, 0.80, 0.70, 0.68], {}, 3, 0.1, 4, id="earliest-tied-gap"),
    pytest.param([0.82, 0.79, 0.74], {"policy_k_min": 3}, None, None, 3, id="at-minimum"),
])
def test_policy_cutoff_records_all_scores_and_emits_only_selected_matches(
    tmp_path, mock_embeddings, scores, options, cut_index, largest_gap, selected,
):
    artifacts = policy_project(tmp_path)
    scores_by_id = {f"T-{index:02d}": score for index, score in enumerate(scores, start=1)}
    tactics = [{"id": identifier, "name": f"Tactic {identifier}", "mechanism": identifier} for identifier in reversed(scores_by_id)]
    catalog_path = tmp_path / "catalog.json"
    write_json(catalog_path, {"source": {}, "tactics": tactics})

    def vector_for(text):
        if text not in scores_by_id:
            return [1, 0]
        score = scores_by_id[text]
        return [score, math.sqrt(1 - score * score)]

    mock_embeddings(vector_for)
    report = build_policy_matches(artifacts, {"toulmin": options}, catalog_path=catalog_path)
    expected_scores = [{"id": identifier, "score": score} for identifier, score in scores_by_id.items()]
    assert report["status"] == "ok"
    assert report["cutoffs"] == [{
        "policy_id": "POL-01", "method": "largest_gap",
        "k_min": options.get("policy_k_min", 1), "k_max": options.get("policy_k_max", 5), "buffer": 1,
        "cut_index": cut_index, "largest_gap": largest_gap, "selected": selected, "scores": expected_scores,
    }]
    assert report["matches"] == [
        {
            "id": f"PM-{rank:02d}", "policy_id": "POL-01", "obstacle_id": "OBS-01", "tactic_id": item["id"],
            "score": item["score"], "rank": rank, "within_cutoff": True, "embedding_model": "text-embedding-3-small",
        }
        for rank, item in enumerate(expected_scores[:selected], start=1)
    ]


@pytest.mark.parametrize("options", [
    {"policy_k_min": 5, "policy_k_max": 4},
    {"policy_k_min": 0},
    {"policy_k_min": 3.0},
    {"policy_k_max": "15"},
    {"policy_k_max": True},
    {"policy_buffer": -1},
    {"policy_buffer": 1.5},
    {"obstacle_max_per_scenario": 0},
    {"policy_max_per_obstacle": 0},
    {"policy_max_per_obstacle": True},
    {"redundancy_threshold": "0.9"},
    {"redundancy_threshold": 1.01},
    {"embedding_model": ""},
])
def test_invalid_policy_config_is_rejected_before_embedding(tmp_path, monkeypatch, options):
    artifacts = policy_project(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Invalid config skips embeddings"))
    with pytest.raises(ValueError, match="Invalid Toulmin config"):
        build_policy_matches(artifacts, {"toulmin": options})


@pytest.mark.parametrize(("items", "options", "message"), [
    (hypotheses(obstacles=[]), {}, "QS-02 requires 1 to 4 obstacles"),
    (hypotheses(obstacles=[obstacle(1), obstacle(2)]), {"obstacle_max_per_scenario": 1}, "QS-02 requires 1 to 1 obstacles, found 2"),
    (hypotheses(policies=[]), {}, "OBS-01 requires 1 to 3 policies"),
    (hypotheses([policy(1), policy(2)]), {"policy_max_per_obstacle": 1}, "OBS-01 requires 1 to 1 policies, found 2"),
    (hypotheses(obstacles=[obstacle(1, scenario_id="QS-99")]), {}, "unknown scenario QS-99"),
    (hypotheses([policy(1, obstacle_id="OBS-99")]), {}, "unknown obstacle OBS-99"),
    (hypotheses(obstacles=[obstacle(1), obstacle(1)]), {}, "duplicate obstacle ID OBS-01"),
    (hypotheses([policy(1), policy(1)]), {}, "duplicate policy ID POL-01"),
    (hypotheses([{**policy(1), "evidence_status": "documentada"}]), {}, "inferencia/hipótesis"),
    (hypotheses(obstacles=[{**obstacle(1), "provenance": "user"}]), {}, "agent"),
    (hypotheses([policy(1, description="  ")]), {}, ".description"),
    (hypotheses([{**policy(1), "id": "POL-1"}]), {}, ".id"),
    ({"policies": [policy(1)]}, {}, "'obstacles' is a required property"),
])
def test_match_validates_hypotheses_before_retrieval(tmp_path, monkeypatch, items, options, message):
    artifacts = policy_project(tmp_path)
    write_json(artifacts / "policies.json", items)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Invalid hypotheses skip embeddings"))
    with pytest.raises(ValueError, match=message):
        build_policy_matches(artifacts, {"toulmin": options})


@pytest.mark.parametrize(("explicit", "expected"), [({}, 2), ({"obstacle_max_per_scenario": 4}, 4)])
def test_legacy_per_scenario_limit_warns_and_aliases_the_obstacle_limit(tmp_path, explicit, expected):
    artifacts = policy_project(tmp_path)
    config = {"rag": {"enabled": False}, "toulmin": {"mechanism_max_per_scenario": 2, **explicit}}
    with pytest.warns(FutureWarning, match="mechanism_max_per_scenario is deprecated"):
        selection = build_toulmin_input(artifacts, tmp_path, config)["policy_selection"]
    assert selection["obstacle_max_per_scenario"] == expected
    assert selection["policy_max_per_obstacle"] == 3
    assert "mechanism_max_per_scenario" not in selection


@pytest.mark.parametrize(("old", "new", "alias_value", "explicit_value"), [
    ("mechanism_max_per_obstacle", "policy_max_per_obstacle", 2, 4),
    ("mechanism_k_min", "policy_k_min", 2, 3),
    ("mechanism_k_max", "policy_k_max", 4, 5),
    ("mechanism_buffer", "policy_buffer", 0, 2),
])
def test_deprecated_matching_keys_warn_and_use_policy_settings(old, new, alias_value, explicit_value):
    options = {old: alias_value}
    with pytest.warns(FutureWarning, match=f"{old} is deprecated. Use {new}"):
        settings = catalog_search.policy_settings({"toulmin": options})
    assert settings[new] == alias_value
    assert old not in settings
    assert options == {old: alias_value}
    with pytest.warns(FutureWarning, match=f"{old} is deprecated"):
        explicit = catalog_search.policy_settings({"toulmin": {**options, new: explicit_value}})
    assert explicit[new] == explicit_value


def test_match_preserves_no_rag_from_legacy_prepared_input(tmp_path, monkeypatch):
    artifacts = policy_project(tmp_path)
    write_json(artifacts / "toulmin-input.json", {"mechanism_selection": {"rag_enabled": False}})
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Legacy --no-rag disables matching"))
    with pytest.warns(FutureWarning, match="mechanism_selection is deprecated. Use policy_selection"):
        report = build_policy_matches(artifacts, {})
    assert report["status"] == "skipped"


def test_iso_25010_attributes_are_normalized_for_scenario_metadata():
    characteristics = QUALITY_MODEL["characteristics"]
    assert len(characteristics) == 9
    assert sum(len(item["subcharacteristics"]) for item in characteristics) == 40
    for characteristic in characteristics:
        for attribute in (characteristic, *characteristic["subcharacteristics"]):
            for label in (attribute["id"], *attribute["aliases"]):
                assert canonical_attribute(label) == attribute["id"]


def test_catalog_embedding_cache_refreshes_when_hash_model_or_text_fields_change(tmp_path, mock_embeddings):
    artifacts = policy_project(tmp_path)
    catalog_path = tmp_path / "catalog.json"
    catalog = load_tactic_catalog()
    catalog["tactics"] = catalog["tactics"][:2]
    contents = json.dumps(catalog)
    catalog_path.write_text(contents, encoding="utf-8")
    requests = mock_embeddings(lambda text: [1, 0])
    config = {"toulmin": {"embedding_model": "text-embedding-3-small"}}
    cache_path = artifacts / "cache" / "catalog-embeddings.json"

    build_policy_matches(artifacts, config, catalog_path=catalog_path)
    assert requests[1]["input"] == [policy(1)["description"], obstacle(1)["description"]]
    assert len(requests) == 2
    build_policy_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 3
    assert requests[2] == requests[1]

    config["toulmin"]["embedding_model"] = "text-embedding-3-large"
    build_policy_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 5
    assert [request["model"] for request in requests[3:5]] == ["text-embedding-3-large"] * 2

    catalog_path.write_text(contents + "\n", encoding="utf-8")
    build_policy_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 7
    legacy_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    del legacy_cache["text_fields"]
    write_json(cache_path, legacy_cache)
    build_policy_matches(artifacts, config, catalog_path=catalog_path)
    assert len(requests) == 9
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert cache["text_fields"] == ["mechanism"]
    assert cache["model"] == "text-embedding-3-large"
    assert cache["catalog_sha256"] == hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    assert len(cache["embeddings"]) == len(catalog["tactics"])


@pytest.mark.parametrize("enabled", [False, True])
def test_match_skips_without_a_key_or_when_rag_is_disabled(tmp_path, monkeypatch, enabled):
    artifacts = policy_project(tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    if not enabled:
        monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Embeddings must be skipped"))

    report = build_policy_matches(artifacts, {"rag": {"enabled": enabled}})
    assert report["candidates_by_scenario"] == {"QS-02": []}
    assert report["status"] == "skipped"
    assert ("OPENAI_API_KEY" if enabled else "--no-rag") in report["warnings"][0]
    assert report["matches"] == report["cutoffs"] == report["redundancy_warnings"] == report["rag"]["queries"] == []


def test_embedding_failure_preserves_scenario_adr_retrieval(tmp_path, monkeypatch):
    artifacts = policy_project(tmp_path)

    def open_request(request, *, timeout):
        raise HTTPError(request.full_url, 429, "private API detail", None, None)

    config = {"rag": {"enabled": True, "vector_store_id": "vs-test"}}
    monkeypatch.setenv("OPENAI_API_KEY", "test-embeddings-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: OpenAIEmbedder(key, opener=open_request))
    design = build_toulmin_input(artifacts, tmp_path, config, retriever=FakeRetriever())
    report = build_policy_matches(artifacts, config, retriever=FakeRetriever())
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
    derived = {
        "match_type": "derived", "policy_id": "POL-01", "justification": "The hypothetical tactic satisfies both policies.",
    }
    matched = {"match_type": "policy", "policy_match_ids": ["PM-01", "PM-02"]}
    proposed = {**legacy, "satisfies_policy_ids": ["POL-01", "POL-02"]}
    valid_tactics = [legacy, {**proposed, "candidate_origin": matched}, {**proposed, "candidate_origin": derived}]
    example = {**cli.FILES["tactics.json"], "tactics": valid_tactics}
    assert validator.is_valid(example)
    alternative = {"id": "ALT-01", "tactic_ids": ["T-01"]}
    assert not validator.is_valid({**example, "alternatives": [alternative]})
    alternative["covered_obstacle_ids"] = ["OBS-01", "OBS-02"]
    assert validator.is_valid({**example, "alternatives": [alternative]})
    assert not validator.is_valid({**example, "tactics": [{**legacy, "candidate_origin": matched}]})
    assert not validator.is_valid({
        **example, "tactics": [{**proposed, "candidate_origin": matched, "satisfies_policy_ids": []}],
    })
    for origin in (
        None, {"match_type": "semantic", "score": 0.8},
        {"match_type": "policy", "policy_match_ids": []},
        {"match_type": "policy", "policy_match_ids": ["PM-01", "PM-01"]},
        {"match_type": "derived"},
        {**derived, "justification": "  "},
    ):
        assert not validator.is_valid({**example, "tactics": [{**proposed, "candidate_origin": origin}]})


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
    artifacts = policy_project(tmp_path)
    requests = mock_embeddings(lambda text: [1, 0])
    config = {"rag": {"enabled": True, "vector_store_id": "vs-test", "max_queries": 1}}
    retriever = FakeRetriever()
    design = build_toulmin_input(artifacts, tmp_path, config, retriever=retriever)
    write_managed_json(artifacts / "toulmin-input.json", design)
    match = build_policy_matches(artifacts, config, retriever=retriever)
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


@pytest.mark.parametrize(("language", "no_repeat_questions", "no_restate", "score_rule", "no_boost", "policy_wording", "trace"), [
    (
        "en", "Do not ask the user again.", "Do not restate catalog tactics or ADR content",
        "After the cutoff, do not use scores to prefer one tactic over another.",
        "Retrieval by several policies adds no support for a tactic.",
        "what must hold in the system",
        "scenario → obstacle → policy → match (score) → tactic and its mechanism",
    ),
    (
        "es", "No vuelvas a preguntar al usuario.", "No repitas tácticas del catálogo ni contenido de los ADR",
        "Después del corte, no uses puntuaciones para preferir una táctica sobre otra.",
        "Recuperar una táctica mediante varias políticas no le da más respaldo.",
        "qué debe cumplirse en el sistema",
        "escenario → obstáculo → política → coincidencia (puntuación) → táctica y su mecanismo",
    ),
])
def test_design_prompt_orders_obstacles_and_policies_before_adrs(
    language, no_repeat_questions, no_restate, score_rule, no_boost, policy_wording, trace,
):
    prompt = build_design_prompt(Path(".kataliarc/toulmin-input.json"), language)
    steps = re.findall(r"^[abde]\. .+$|^c[123]\. .+$", prompt, re.MULTILINE)
    assert [step.split(".", 1)[0] for step in steps] == ["a", "b", "c1", "c2", "c3", "d", "e"]
    user_step, model_step, obstacles_step, policies_step, match_step, review_step, adr_step = steps
    assert all(fragment in user_step for fragment in (
        "tacit_elicitation", "ProjectExperience (EXP-NN)", "project_context", "solution", "observed_outcome",
        '"user answer during kataliarc toulmin design"', '"inferencia/hipótesis"', "not_elicited", no_repeat_questions,
    ))
    assert all(fragment in model_step for fragment in (
        "ExpertHeuristic (HEU-NN)", '"Model knowledge with no citable source"', '"inferencia/hipótesis"', no_restate,
    ))
    assert "obstacle_max_per_scenario" in obstacles_step
    assert all(fragment in policies_step for fragment in (
        "policy_max_per_obstacle", "policies.json", "OBS-NN", "POL-NN", policy_wording,
    ))
    assert all(fragment in match_step for fragment in ("kataliarc toulmin match", "--no-rag", "redundancy_resolutions"))
    assert "policy-matches.json" in review_step
    assert all(fragment in review_step for fragment in ("discarded_policies", "discarded_obstacles", no_boost))
    assert all(fragment in adr_step for fragment in ("rag.results", "toulmin-input.json", "policy-matches.json"))
    assert "candidate_tactics_by_scenario" not in prompt
    assert all(fragment in prompt for fragment in (
        "tactics.json", "alternatives.md", "EXP-NN", "HEU-NN", "source_refs", "candidate_origin", "derived",
        "policy_match_ids", "satisfies_policy_ids", "covered_obstacle_ids", trace, score_rule,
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
            write_json(artifacts / "policies.json", hypotheses())
            assert cli.toulmin_match() == 0
            return ProviderResult()

    monkeypatch.setattr(cli, "AgentProvider", Provider)
    assert cli.run_stage("design", True, repository=repo, ask_user=False) == 0
    assert calls and "toulmin-input.json" in calls[0][1]
    assert calls[0][1].startswith("Delegate the phase below to the `toulmin` subagent")
    assert calls[0][2] == project
    package = calls[0][3]
    assert package["policy_selection"] == {
        "status": "pending",
        "embedding_model": "text-embedding-3-small",
        "obstacle_max_per_scenario": 4,
        "policy_max_per_obstacle": 3,
        "redundancy_threshold": 0.90,
        "policy_k_min": 1,
        "policy_k_max": 5,
        "policy_buffer": 1,
        "rag_enabled": True,
    }
    assert "tactic_catalog" not in package
    assert calls[0][4] == 0
    report = json.loads((artifacts / "policy-matches.json").read_text(encoding="utf-8"))
    assert report["status"] == "ok"
    [cutoff] = report["cutoffs"]
    assert (cutoff["method"], cutoff["cut_index"], cutoff["selected"]) == ("largest_gap", 1, 2)
    embeddings_request_count = len(requests)

    assert cli.run_stage("design", True, repository=repo, rag_enabled=False, ask_user=False) == 0
    package = calls[1][3]
    assert package["rag"]["status"] == "disabled"
    assert package["policy_selection"]["rag_enabled"] is False
    report = json.loads((artifacts / "policy-matches.json").read_text(encoding="utf-8"))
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
    write_json(artifacts / "policies.json", hypotheses(obstacles=[obstacle(1, scenario_id="QS-01")]))
    with pytest.raises(ValueError, match="references blocked scenario QS-01"):
        build_policy_matches(artifacts, {}, rag_enabled=False)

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
    artifacts = policy_project(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(cli, "AgentProvider", lambda: pytest.fail("Match is a local command."))
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("No RAG means no embeddings."))
    monkeypatch.setattr("sys.argv", ["kataliarc", "toulmin", "match", "--no-rag"])

    with pytest.raises(SystemExit) as success:
        cli.main()
    assert success.value.code == 0
    output = artifacts / "policy-matches.json"
    before = output.read_text(encoding="utf-8")
    report = json.loads(before)
    assert report["status"] == "skipped"
    assert report["matches"] == []
    assert "--no-rag" in capsys.readouterr().err

    write_json(artifacts / "policies.json", hypotheses(policies=[]))
    with pytest.raises(SystemExit) as invalid:
        cli.main()
    assert invalid.value.code == 2
    assert "requires 1 to 3 policies" in capsys.readouterr().err
    assert output.read_text(encoding="utf-8") == before


def test_legacy_mechanisms_file_prompts_rename(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.init("codex") == 0
    artifacts = tmp_path / ".kataliarc"
    legacy_path = artifacts / "mechanisms.json"
    write_json(legacy_path, {"obstacles": [obstacle(1)], "mechanisms": [{**policy(1), "id": "MEC-01"}]})
    previous = legacy_path.read_bytes()
    message = "Rename .kataliarc/mechanisms.json to .kataliarc/policies.json"

    assert cli.toulmin_match(rag_enabled=False) == 2
    assert message in capsys.readouterr().err
    assert cli.validate() == 1
    assert message in capsys.readouterr().err
    with pytest.raises(ValueError, match=re.escape(message)):
        build_toulmin_input(artifacts, tmp_path, {"rag": {"enabled": False}})
    assert not (artifacts / "policy-matches.json").exists()
    assert (artifacts / "schemas/policies.schema.json").is_file()

    policy_project(tmp_path)
    assert cli.toulmin_match(rag_enabled=False) == 0
    assert legacy_path.read_bytes() == previous


def test_match_help_describes_policy_satisfaction(capsys):
    with pytest.raises(SystemExit) as result:
        cli.build_parser().parse_args(["toulmin", "match", "--help"])
    assert result.value.code == 0
    assert "Busca tácticas cuyo mecanismo satisface cada política" in capsys.readouterr().out


def test_validate_checks_alternative_coverage_against_members_and_current_matches(
    tmp_path, monkeypatch, mock_embeddings, capsys,
):
    monkeypatch.chdir(tmp_path)
    cli.init("codex")
    policies = [policy(1), policy(2, "Fence the failed replica.", "OBS-02")]
    obstacles = [obstacle(1), obstacle(2, "Both replicas try to accept writes.")]
    data = hypotheses(policies, obstacles)
    artifacts = policy_project(tmp_path, policies, obstacles)
    mock_embeddings(lambda text: [0, 1] if text == obstacles[1]["description"] else [1, 0])
    assert cli.toulmin_match() == 0
    report = json.loads((artifacts / "policy-matches.json").read_text(encoding="utf-8"))
    matched = report["matches"][0]
    derived = "T-DERIVED-01"
    alternative = {
        "id": "ALT-01",
        "tactic_ids": [matched["tactic_id"], derived],
        "covered_obstacle_ids": ["OBS-01", "OBS-02"],
    }
    tactics = {
        **cli.FILES["tactics.json"],
        "tactics": [
            {"id": matched["tactic_id"], "satisfies_policy_ids": ["POL-01"], "candidate_origin": {
                "match_type": "policy", "policy_match_ids": [matched["id"]],
            }},
            {"id": derived, "satisfies_policy_ids": ["POL-02"], "candidate_origin": {
                "match_type": "derived", "policy_id": "POL-02", "justification": "A hypothetical fencing decision.",
            }},
        ],
        "alternatives": [alternative],
    }
    assert validate_policy_coverage(tactics, data, report) == []
    alternative["tactic_ids"].remove(derived)
    assert "without a member tactic: OBS-02" in " ".join(validate_policy_coverage(tactics, data, report))
    alternative["covered_obstacle_ids"].remove("OBS-02")
    write_json(artifacts / "tactics.json", tactics)
    assert cli.validate() == 1
    assert "ALT-01 is missing obstacles: OBS-02" in capsys.readouterr().err

    tactics["tactics"].pop()
    tactics["discarded_obstacles"] = [{"obstacle_id": "OBS-02", "justification": "The deployment environment ensures a single writer."}]
    assert validate_policy_coverage(tactics, data, report) == []
    obstacles[0]["description"] = "A dependency fault prevents the replica from accepting writes."
    assert "hypotheses changed" in " ".join(validate_policy_coverage(tactics, data, report))


@pytest.fixture
def reviewed_obstacle_design(tmp_path, mock_embeddings):
    obstacle_items = [
        obstacle(1, "llegan demasiadas solicitudes juntas"),
        obstacle(2, "cada solicitud repite lecturas costosas"),
    ]
    policies = [
        policy(1, "limitar cuántas se procesan a la vez"),
        policy(2, "reutilizar el resultado de lecturas recientes", "OBS-02"),
        policy(3, "repartir la carga entre más instancias"),
    ]
    data = hypotheses(policies, obstacle_items)
    artifacts = policy_project(tmp_path, policies, obstacle_items)
    catalog = [
        {"id": "T-01", "name": "Bound concurrency", "mechanism": "Cap the number of requests processed concurrently."},
        {"id": "T-02", "name": "Cache reads", "mechanism": "Reuse cached results for repeated reads."},
        {"id": "T-03", "name": "Distribute load", "mechanism": "Route requests to additional service instances."},
    ]
    catalog_path = tmp_path / "catalog.json"
    write_json(catalog_path, {"source": {}, "tactics": catalog})
    basis = ([1, 0, 0], [0, 1, 0], [0, 0, 1])
    vectors = {
        **{item["description"]: vector for item, vector in zip(obstacle_items, basis)},
        **{item["description"]: vector for item, vector in zip(policies, basis)},
        **{tactic["mechanism"]: vector for tactic, vector in zip(catalog, basis)},
    }
    mock_embeddings(vectors.__getitem__)
    report = build_policy_matches(artifacts, {}, catalog_path=catalog_path)
    assert report["redundancy_warnings"] == []
    write_managed_json(artifacts / "policy-matches.json", report)
    match_ids = {(match["policy_id"], match["tactic_id"]): match["id"] for match in report["matches"]}
    tactics = {
        **cli.FILES["tactics.json"],
        "tactics": [
            {
                **tactic, "satisfies_policy_ids": [policy["id"]],
                "candidate_origin": {"match_type": "policy", "policy_match_ids": [match_ids[policy["id"], tactic["id"]]]},
            }
            for tactic, policy in zip(catalog, policies)
        ],
        "alternatives": [
            {"id": "ALT-01", "tactic_ids": ["T-01", "T-02"], "covered_obstacle_ids": ["OBS-01", "OBS-02"]},
            {"id": "ALT-02", "tactic_ids": ["T-03", "T-02"], "covered_obstacle_ids": ["OBS-01", "OBS-02"]},
        ],
    }
    write_json(artifacts / "tactics.json", tactics)
    return tactics, data, report


def test_two_alternatives_can_resolve_one_obstacle_with_different_policies(reviewed_obstacle_design):
    tactics, data, report = reviewed_obstacle_design
    assert validate_policy_coverage(tactics, data, report) == []


def test_one_catalog_tactic_can_satisfy_two_policies_with_both_matches(reviewed_obstacle_design):
    tactics, data, report = reviewed_obstacle_design
    tactic = tactics["tactics"][0]
    match = next(m for m in report["matches"] if m["tactic_id"] == "T-01" and m["policy_id"] == "POL-02")
    tactic["satisfies_policy_ids"].append("POL-02")
    tactics["tactics"] = [tactic]
    tactics["discarded_policies"] = [{"policy_id": "POL-03", "justification": "No spare instance is available."}]
    tactics["alternatives"] = [tactics["alternatives"][0]]
    tactics["alternatives"][0]["tactic_ids"] = ["T-01"]
    assert "no current within-cutoff match for satisfied policy POL-02" in " ".join(
        validate_policy_coverage(tactics, data, report)
    )
    tactic["candidate_origin"]["policy_match_ids"].append(match["id"])
    assert validate_policy_coverage(tactics, data, report) == []


def test_two_tactics_cannot_claim_the_same_policy(reviewed_obstacle_design):
    tactics, data, report = reviewed_obstacle_design
    tactics["tactics"].append({
        "id": "T-DERIVED-01", "satisfies_policy_ids": ["POL-01"],
        "candidate_origin": {"match_type": "derived", "justification": "A hypothetical admission rule."},
    })
    assert "POL-01 is claimed by both T-01 and T-DERIVED-01" in " ".join(
        validate_policy_coverage(tactics, data, report)
    )


def test_retained_policies_need_a_tactic_and_retained_obstacles_need_a_policy(reviewed_obstacle_design):
    tactics, data, report = reviewed_obstacle_design
    tactics["tactics"].pop()
    tactics["alternatives"].pop()
    assert "retained policy POL-03 must be satisfied by a tactic or discarded" in " ".join(
        validate_policy_coverage(tactics, data, report)
    )
    tactics["discarded_policies"] = [{"policy_id": "POL-03", "justification": "No spare instance is available."}]
    assert validate_policy_coverage(tactics, data, report) == []
    tactics["discarded_policies"].append({"policy_id": "POL-01", "justification": "The queue cannot accept a cap."})
    tactics["tactics"].pop(0)
    assert "retained obstacle OBS-01 needs at least one retained policy" in " ".join(
        validate_policy_coverage(tactics, data, report)
    )


def test_redundancy_warnings_need_a_unique_resolution(reviewed_obstacle_design):
    tactics, data, report = reviewed_obstacle_design
    report["redundancy_warnings"] = [{"kind": "policy", "ids": ["POL-01", "POL-03"], "score": 0.9}]
    assert "unresolved redundancy warning for POL-01, POL-03" in " ".join(validate_policy_coverage(tactics, data, report))
    resolution = {"ids": ["POL-03", "POL-01"], "action": "kept", "justification": "Concurrency and routing are different controls."}
    tactics["redundancy_resolutions"] = [resolution]
    assert validate_policy_coverage(tactics, data, report) == []
    tactics["redundancy_resolutions"].append({**resolution, "ids": ["POL-01", "POL-03"]})
    assert "duplicate redundancy resolution" in " ".join(validate_policy_coverage(tactics, data, report))
    tactics["redundancy_resolutions"].pop()
    resolution.update(action="merged", justification="Keep the concurrency control as the shared resolution.")
    assert "still retains both hypotheses" in " ".join(validate_policy_coverage(tactics, data, report))
    tactics["discarded_policies"] = [{"policy_id": "POL-03", "justification": "Merged into POL-01."}]
    tactics["tactics"].pop()
    tactics["alternatives"].pop()
    assert validate_policy_coverage(tactics, data, report) == []


def test_obstacle_metamodel_and_skill_mirrors():
    root = Path(__file__).resolve().parents[1]
    package = root / "src/kataliarc"
    for role in ("toulmin", "walton"):
        template = (package / f"templates/skills/{role}/SKILL.md").read_bytes()
        assert template == (root / f".agents/skills/kataliarc-{role}/SKILL.md").read_bytes()
        assert b"policies.json" in template
    assert b"architectural policies" in (package / "templates/skills/toulmin/SKILL.md").read_bytes()
    domain = json.loads((package / "resources/metamodel/domain.json").read_text(encoding="utf-8"))
    assert set(domain["entities"]["Obstacle"]["attributes"]) == {
        "id", "scenario_id", "description", "evidence_status", "provenance",
    }
    assert set(domain["entities"]["ArchitecturalPolicy"]["attributes"]) == {
        "id", "obstacle_id", "description", "evidence_status", "provenance",
    }
    assert set(domain["entities"]["PolicyMatch"]["attributes"]) == {
        "id", "policy_id", "obstacle_id", "tactic_id", "score", "rank", "within_cutoff", "embedding_model",
    }
    assert "Mechanism" not in domain["entities"]
    assert domain["entities"]["ArchitecturalTactic"]["attributes"]["mechanism"] == "string"
    assert domain["entities"]["ArchitecturalAlternative"]["attributes"]["covered_obstacle_ids"] == "string[]"
    diagram = (package / "resources/metamodel/domain.mmd").read_text(encoding="utf-8")
    alternative_class = re.search(r"(?ms)^  class ArchitecturalAlternative \{\n(.*?)^  }", diagram)
    assert alternative_class and "+string[] covered_obstacle_ids" in alternative_class[1]
    assert diagram.count("covered_obstacle_ids") == 1
    relationships = {(item["from"], item["to"], item["name"]): item for item in domain["relationships"]}
    assert {
        ("QualityScenario", "Obstacle", "threatened_by"),
        ("Obstacle", "ArchitecturalPolicy", "resolved_by"),
        ("ArchitecturalPolicy", "PolicyMatch", "has_match"),
        ("PolicyMatch", "ArchitecturalTactic", "points_to"),
    } <= relationships.keys()
    assert relationships["ArchitecturalPolicy", "ArchitecturalTactic", "satisfied_by"]["cardinality"] == {
        "architectural_policy": "0..*", "architectural_tactic": "0..1",
    }


def test_domain_diagram_shows_catalog_mechanism_as_conceptual():
    diagram = (Path(cli.__file__).parent / "resources/metamodel/domain.mmd").read_text(encoding="utf-8")
    assert "  class Mechanism {\n    <<conceptual>>\n    +string description\n  }" in diagram
    assert 'ArchitecturalTactic "1" --> "1" Mechanism : implements' in diagram
    assert 'ArchitecturalPolicy "0..*" ..> "0..1" Mechanism : satisfied by' in diagram
    assert (
        'note for Mechanism "Conceptual entity (Azimut: the construct that satisfies architectural policies). '
        "Stored as ArchitecturalTactic.mechanism because the catalog relation is one-to-one; "
        'not a separate entity in domain.json. Search compares each policy with this text."'
    ) in diagram


def test_retired_policy_identifiers_are_absent_from_source_and_skills():
    root = Path(__file__).resolve().parents[1]
    paths = [
        *(path for path in (root / "src").rglob("*") if path.suffix in {".py", ".json", ".md", ".mmd", ".toml"}),
        *(root / ".agents/skills").rglob("SKILL.md"),
    ]
    for path in paths:
        contents = path.read_text(encoding="utf-8")
        assert "MEC-" not in contents, path
        assert "MechanismMatch" not in contents, path


def test_role_action_cli_rejects_unmapped_pair():
    import pytest
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["pohl", "design"])
    assert exc.value.code == 2
