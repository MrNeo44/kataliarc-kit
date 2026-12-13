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
from kataliarc.catalog import approve_labels
from kataliarc.rag import OpenAIEmbedder, OpenAIVectorStoreRetriever
from kataliarc.toulmin import (
    QUALITY_MODEL,
    build_design_prompt,
    build_toulmin_input,
    canonical_attribute,
    load_tactic_catalog,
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


def test_toulmin_retrieves_by_scenario_and_candidate_tactic_and_preserves_provenance(tmp_path, mock_embeddings):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    (artifacts / "context.json").write_text(json.dumps({
        "constraints": ["Must keep data consistent"],
        "quality_scenarios": [{"id": "S1", "quality_attribute": "performance", "description": "P95 under 200ms"}],
    }), encoding="utf-8")
    mock_embeddings(lambda text: [1, 0])
    retriever = FakeRetriever()
    result = build_toulmin_input(
        artifacts,
        tmp_path,
        {"rag": {"enabled": True, "vector_store_id": "vs-test", "max_results": 3}},
        retriever=retriever,
    )

    assert retriever.queries
    assert "scenario" in retriever.queries[0][0].lower()
    assert any("Architectural tactic mechanism" in query for query, _ in retriever.queries)
    assert result["rag"]["status"] == "retrieved"
    evidence = result["rag"]["results"][0]
    assert evidence["historical_claim_status"] == "documentada"
    assert evidence["transfer_to_current_repository_status"] == "inferencia/hipótesis"
    assert len(evidence["retrieved_via"]) > 1
    assert result["safety"]["rag_store_was_modified"] is False


def test_semantic_catalog_ranks_full_text_across_attributes_and_skips_blocked_scenarios(tmp_path, mock_embeddings):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    scenario = {
        "id": "S1",
        "quality_attribute": "Disponibilidad",
        "description": "Keep hypothetical reservations available after a replica fails",
        "stimulus": "A replica fails",
        "environment": "During checkout",
        "artifact": "Reservation database",
        "response": "Resume writes",
        "response_measure": "Within 30 seconds",
    }
    (artifacts / "context.json").write_text(json.dumps({
        "business_requirements": [{"id": "BR-01", "critical": True, "evidence_status": "desconocida"}],
        "quality_scenarios": [
            scenario,
            {"id": "S2", "quality_attribute": "availability", "description": "Hypothetical blocked scenario", "source_refs": ["BR-01"]},
        ],
    }), encoding="utf-8")
    tied = {
        "id": "TEST-Z",
        "name": "Fail over to standby",
        "target_attributes": ["fault-tolerance"],
        "mechanism": "Activate a standby after detecting a fault.",
        "conditions": ["A synchronized standby is available.", "Failover is rehearsed."],
        "limitations": ["Pending writes can be lost."],
        "source_refs": ["test:validated-entry"],
    }
    first = {**tied, "id": "TEST-A", "name": "Redirect writes", "target_attributes": ["performance"]}
    near = {**tied, "id": "TEST-B", "name": "Separate write paths"}
    outside_limit = {**tied, "id": "TEST-C", "name": "Restrict write load"}
    below_threshold = {**tied, "id": "TEST-D", "name": "Record metrics", "target_attributes": ["availability"]}
    tactics = [tied, near, outside_limit, below_threshold, first]
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(json.dumps({"source": {}, "tactics": tactics}), encoding="utf-8")
    scenario_text = "\n".join(
        scenario[field] for field in ("quality_attribute", "description", "stimulus", "environment", "artifact", "response", "response_measure")
    )
    tied_text = "\n".join([
        tied["name"], tied["mechanism"], *tied["target_attributes"], *tied["conditions"], *tied["limitations"],
    ])
    vectors = {
        tied["name"]: [2, 0], first["name"]: [1, 0], near["name"]: [2, 1],
        outside_limit["name"]: [1, 1], below_threshold["name"]: [0, 1], "Disponibilidad": [1, 0],
    }
    requests = mock_embeddings(lambda text: vectors[text.splitlines()[0]])
    config = {"toulmin": {"semantic_cutoff": "fixed", "semantic_top_k": 3, "semantic_min_score": 0.1}}

    result = build_toulmin_input(artifacts, tmp_path, config, catalog_path=catalog_path)
    catalog = result["tactic_catalog"]
    actual = catalog["candidate_tactics_by_scenario"]
    assert actual["S1"] == [
        {**first, "match_type": "semantic", "score": 1.0, "matched_label": None},
        {**tied, "match_type": "semantic", "score": 1.0, "matched_label": None},
        {**near, "match_type": "semantic", "score": 0.8944, "matched_label": None},
    ]
    assert actual["S2"] == []
    assert result["quality_scenarios"][0]["canonical_quality_attribute"] == "availability"
    assert requests[0]["input"][0] == tied_text
    assert requests[1]["input"] == [scenario_text]
    assert catalog["semantic_search"] == {
        "status": "ok", "model": "text-embedding-3-small",
        "catalog_sha256": hashlib.sha256(catalog_path.read_bytes()).hexdigest(), "top_k": 3, "warnings": [],
        "labels": {"tactics_with_approved_labels": 0, "total_tactics": 5},
        "cutoffs": [{
            "scenario_id": "S1", "method": "fixed", "k_min": 3, "k_max": 15, "buffer": 2,
            "cut_index": None, "largest_gap": None, "selected": 3,
            "scores": [
                {"id": "TEST-A", "score": 1.0},
                {"id": "TEST-Z", "score": 1.0},
                {"id": "TEST-B", "score": 0.8944},
                {"id": "TEST-C", "score": 0.7071},
                {"id": "TEST-D", "score": 0.0},
            ],
        }],
    }
    assert "full_summary" not in catalog

    config["toulmin"]["semantic_top_k"] = 8
    result = build_toulmin_input(artifacts, tmp_path, config, catalog_path=catalog_path)
    assert [tactic["id"] for tactic in result["tactic_catalog"]["candidate_tactics_by_scenario"]["S1"]] == [
        "TEST-A", "TEST-Z", "TEST-B", "TEST-C",
    ]
    assert len(requests) == 3  # Only the scenario was re-embedded after changing top_k.


@pytest.mark.parametrize(("scores", "options", "cut_index", "largest_gap", "selected"), [
    pytest.param([0.82, 0.79, 0.74, 0.71, 0.52, 0.50, 0.49], {"semantic_top_k": 1}, 4, 0.19, 6, id="largest-gap"),
    pytest.param(
        [0.99, 0.79, 0.76, 0.74, 0.70, 0.69, 0.08],
        {"semantic_k_min": 3, "semantic_k_max": 4}, 4, 0.04, 4, id="bounded-range",
    ),
    pytest.param([0.97, 0.94, 0.90, 0.80, 0.70, 0.68], {}, 3, 0.1, 5, id="earliest-tied-gap"),
    pytest.param([0.82, 0.79, 0.74], {}, None, None, 3, id="at-minimum"),
    pytest.param(
        [0.95, 0.90, 0.86, 0.85, 0.83, 0.60, 0.59],
        {"semantic_min_score": 0.8}, 4, 0.02, 5, id="filter-before-gap",
    ),
    pytest.param([0.8, 0.7, 0.6, 0.4], {"semantic_min_score": 0.65}, None, None, 2, id="below-minimum"),
    pytest.param([0.8, 0.7, 0.6, 0.4], {"semantic_min_score": 0.9}, None, None, 0, id="all-filtered"),
])
def test_semantic_catalog_applies_adaptive_cutoff(
    tmp_path, mock_embeddings, scores, options, cut_index, largest_gap, selected,
):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    scenario = {"id": "S1", "description": "Restore a hypothetical service after a replica fails."}
    (artifacts / "context.json").write_text(json.dumps({"quality_scenarios": [scenario]}), encoding="utf-8")
    scores_by_id = {f"T-{index:02}": score for index, score in enumerate(scores, start=1)}
    tactics = [{"id": identifier, "name": identifier} for identifier in reversed(scores_by_id)]
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(json.dumps({"source": {}, "tactics": tactics}), encoding="utf-8")

    def vector_for(text):
        if text == scenario["description"]:
            return [1, 0]
        score = scores_by_id[text]
        return [score, math.sqrt(1 - score * score)]

    mock_embeddings(vector_for)
    package = build_toulmin_input(artifacts, tmp_path, {"toulmin": options}, catalog_path=catalog_path)
    catalog = package["tactic_catalog"]
    cutoffs = catalog["semantic_search"]["cutoffs"]
    expected_scores = [{"id": identifier, "score": score} for identifier, score in scores_by_id.items()]
    assert catalog["semantic_search"]["status"] == "ok"
    assert cutoffs == [{
        "scenario_id": "S1", "method": "largest_gap",
        "k_min": options.get("semantic_k_min", 3), "k_max": options.get("semantic_k_max", 15), "buffer": 2,
        "cut_index": cut_index, "largest_gap": largest_gap, "selected": selected, "scores": expected_scores,
    }]
    assert [{"id": item["id"], "score": item["score"]} for item in catalog["candidate_tactics_by_scenario"]["S1"]] == (
        expected_scores[:selected]
    )
    assert "full_summary" not in catalog


@pytest.mark.parametrize("options", [
    {"semantic_k_min": 5, "semantic_k_max": 4},
    {"semantic_k_min": 0},
    {"semantic_k_min": 3.0},
    {"semantic_k_max": "15"},
    {"semantic_k_max": True},
    {"semantic_buffer": -1},
    {"semantic_buffer": 1.5},
    {"semantic_cutoff": "unknown"},
    {"semantic_cutoff": "fixed", "semantic_top_k": "8"},
])
def test_invalid_semantic_cutoff_config_reports_error_before_embedding(tmp_path, monkeypatch, options):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    (artifacts / "context.json").write_text(json.dumps({
        "quality_scenarios": [{"id": "S1", "description": "Hypothetical recovery"}],
    }), encoding="utf-8")
    monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.delenv("OPENAI_VECTOR_STORE_ID", raising=False)
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Invalid config skips embeddings"))

    catalog = build_toulmin_input(artifacts, tmp_path, {"toulmin": options})["tactic_catalog"]
    assert catalog["candidate_tactics_by_scenario"] == {"S1": []}
    search = catalog["semantic_search"]
    assert search["status"] == "error"
    assert search["cutoffs"] == []
    assert search["warnings"] and "Invalid Toulmin config" in search["warnings"][0]


def test_semantic_catalog_uses_approved_labels_and_refreshes_cache_after_approval(tmp_path, mock_embeddings):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    scenario = "A hypothetical service gets a traffic spike."
    (artifacts / "context.json").write_text(json.dumps({
        "quality_scenarios": [{"id": "S1", "description": scenario}],
    }), encoding="utf-8")
    approved = {
        "status": "approved", "approved_by": "Reviewer", "approved_at": "2026-12-12",
        "es": ["muchos usuarios al mismo tiempo", "cola saturada"],
        "en": ["many users at the same time"],
    }
    proposed = {"status": "proposed", "es": ["pico de tráfico"], "en": ["traffic spike"]}
    tactics = [
        {"id": "T-01", "name": "Hypothetical request admission", "mechanism": "Limit active work.", "problem_labels": approved},
        {"id": "T-02", "name": "Hypothetical request buffering", "mechanism": "Queue requests.", "problem_labels": proposed},
        {"id": "T-03", "name": "Hypothetical recovery", "mechanism": "Restore a replica."},
    ]
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(json.dumps({"source": {}, "tactics": tactics}), encoding="utf-8")
    vectors = {
        scenario: [1, 0],
        "Hypothetical request admission": [3, 4],
        "Hypothetical request buffering": [4, 3],
        "Hypothetical recovery": [0, 1],
        "muchos usuarios al mismo tiempo": [1, 2],
        "cola saturada": [0, 1],
        "many users at the same time": [2, 1],
        "pico de tráfico": [1, 2],
        "traffic spike": [1, 0],
    }
    requests = mock_embeddings(lambda text: vectors[text.splitlines()[0]])
    cache_path = artifacts / "cache" / "catalog-embeddings.json"

    first = build_toulmin_input(artifacts, tmp_path, {}, catalog_path=catalog_path)["tactic_catalog"]
    assert first["semantic_search"]["labels"] == {"tactics_with_approved_labels": 1, "total_tactics": 3}
    assert requests[0]["input"] == [
        "Hypothetical request admission\nLimit active work.\nmuchos usuarios al mismo tiempo\ncola saturada\nmany users at the same time",
        "Hypothetical request buffering\nQueue requests.",
        "Hypothetical recovery\nRestore a replica.",
        *approved["es"], *approved["en"],
    ]
    assert [(item["id"], item["score"], item["matched_label"]) for item in first["candidate_tactics_by_scenario"]["S1"]] == [
        ("T-02", 0.8, None),
        ("T-01", 0.6, {"text": "many users at the same time", "lang": "en", "score": 0.8944}),
        ("T-03", 0.0, None),
    ]
    assert "problem_labels" not in first["candidate_tactics_by_scenario"]["S1"][0]
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert len(cache["embeddings"]) == 6
    assert build_toulmin_input(artifacts, tmp_path, {}, catalog_path=catalog_path)["tactic_catalog"] == first
    assert len(requests) == 3 and requests[-1]["input"] == [scenario]

    proposal = tmp_path / "labels.json"
    proposal.write_text(json.dumps({"tactics": [{"id": "T-02", "problem_labels": proposed}]}), encoding="utf-8")
    assert approve_labels(catalog_path, proposal, "Reviewer") == (["T-02"], [])
    second = build_toulmin_input(artifacts, tmp_path, {}, catalog_path=catalog_path)["tactic_catalog"]
    assert len(requests) == 5
    assert requests[3]["input"][1] == "Hypothetical request buffering\nQueue requests.\npico de tráfico\ntraffic spike"
    assert requests[3]["input"][-2:] == ["pico de tráfico", "traffic spike"]
    previous_sha = first["semantic_search"]["catalog_sha256"]
    assert second["semantic_search"]["catalog_sha256"] != previous_sha
    new_cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert new_cache["catalog_sha256"] == second["semantic_search"]["catalog_sha256"]
    assert len(new_cache["embeddings"]) == 8
    assert second["semantic_search"]["labels"] == {"tactics_with_approved_labels": 2, "total_tactics": 3}
    assert second["candidate_tactics_by_scenario"]["S1"][0]["matched_label"] == {
        "text": "traffic spike", "lang": "en", "score": 1.0,
    }


def test_iso_25010_attributes_are_normalized_for_scenario_metadata():
    characteristics = QUALITY_MODEL["characteristics"]
    assert len(characteristics) == 9
    assert sum(len(item["subcharacteristics"]) for item in characteristics) == 40
    for characteristic in characteristics:
        for attribute in (characteristic, *characteristic["subcharacteristics"]):
            for label in (attribute["id"], *attribute["aliases"]):
                assert canonical_attribute(label) == attribute["id"]


def test_catalog_embedding_cache_refreshes_when_the_catalog_or_model_changes(tmp_path, mock_embeddings):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    (artifacts / "context.json").write_text(json.dumps({
        "quality_scenarios": [{"id": "S1", "description": "Hypothetical recovery", "environment": " "}],
    }), encoding="utf-8")
    catalog_path = tmp_path / "catalog.json"
    catalog = load_tactic_catalog()
    catalog["tactics"] = catalog["tactics"][:2]
    contents = json.dumps(catalog)
    catalog_path.write_text(contents, encoding="utf-8")
    requests = mock_embeddings(lambda text: [1, 0])
    config = {"toulmin": {"embedding_model": "text-embedding-3-small"}}
    cache_path = artifacts / "cache" / "catalog-embeddings.json"

    build_toulmin_input(artifacts, tmp_path, config, catalog_path=catalog_path)
    assert requests[1]["input"] == ["Hypothetical recovery"]
    assert len(requests) == 2
    build_toulmin_input(artifacts, tmp_path, config, catalog_path=catalog_path)
    assert len(requests) == 3
    assert requests[2] == requests[1]

    config["toulmin"]["embedding_model"] = "text-embedding-3-large"
    build_toulmin_input(artifacts, tmp_path, config, catalog_path=catalog_path)
    assert len(requests) == 5
    assert [request["model"] for request in requests[3:5]] == ["text-embedding-3-large"] * 2

    catalog_path.write_text(contents + "\n", encoding="utf-8")
    build_toulmin_input(artifacts, tmp_path, config, catalog_path=catalog_path)
    assert len(requests) == 7
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert cache["model"] == "text-embedding-3-large"
    assert cache["catalog_sha256"] == hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    assert len(cache["embeddings"]) == len(catalog["tactics"])


@pytest.mark.parametrize("enabled", [False, True])
def test_semantic_catalog_skips_without_a_key_or_when_rag_is_disabled(tmp_path, monkeypatch, enabled):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    (artifacts / "context.json").write_text(json.dumps({
        "quality_scenarios": [{"id": "S1", "quality_attribute": "availability", "description": "Hypothetical recovery"}],
    }), encoding="utf-8")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    if not enabled:
        monkeypatch.setenv("OPENAI_API_KEY", "unused-test-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: pytest.fail("Embeddings must be skipped"))

    catalog = build_toulmin_input(artifacts, tmp_path, {"rag": {"enabled": enabled}})["tactic_catalog"]
    assert catalog["candidate_tactics_by_scenario"] == {"S1": []}
    assert "full_summary" not in catalog
    assert catalog["semantic_search"]["status"] == "skipped"
    assert ("OPENAI_API_KEY" if enabled else "--no-rag") in catalog["semantic_search"]["warnings"][0]
    assert catalog["semantic_search"]["cutoffs"] == []


def test_semantic_api_failure_preserves_scenario_adr_retrieval(tmp_path, monkeypatch):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    (artifacts / "context.json").write_text(json.dumps({
        "quality_scenarios": [{"id": "S1", "quality_attribute": "availability", "description": "Hypothetical recovery"}],
    }), encoding="utf-8")

    def open_request(request, *, timeout):
        raise HTTPError(request.full_url, 429, "private API detail", None, None)

    monkeypatch.setenv("OPENAI_API_KEY", "test-embeddings-key")
    monkeypatch.setattr(catalog_search, "OpenAIEmbedder", lambda key: OpenAIEmbedder(key, opener=open_request))
    result = build_toulmin_input(
        artifacts, tmp_path, {"rag": {"enabled": True, "vector_store_id": "vs-test"}}, retriever=FakeRetriever(),
    )
    catalog = result["tactic_catalog"]
    assert catalog["candidate_tactics_by_scenario"] == {"S1": []}
    assert "full_summary" not in catalog
    assert catalog["semantic_search"]["status"] == "error"
    assert catalog["semantic_search"]["cutoffs"] == []
    assert catalog["semantic_search"]["warnings"] == ["OpenAI embeddings request failed (HTTP 429)."]
    assert result["rag"]["status"] == "retrieved"
    assert [(query["scenario_id"], query["tactic_id"]) for query in result["rag"]["queries"]] == [("S1", None)]


def test_tactics_schema_accepts_legacy_records_and_checks_candidate_origin():
    path = Path(cli.__file__).parent / "resources" / "schemas" / "tactics.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    legacy = {"id": "T-01", "name": "Hypothetical tactic"}
    valid_tactics = [
        legacy,
        {**legacy, "candidate_origin": {"match_type": "semantic", "score": 0.8765}},
        {**legacy, "candidate_origin": {"match_type": "derived", "justification": "The concurrent writes need a new mechanism."}},
    ]
    assert validator.is_valid({**cli.FILES["tactics.json"], "tactics": valid_tactics})
    for origin in (
        None, {"match_type": "attribute"}, {"match_type": "semantic"},
        {"match_type": "semantic", "score": None},
        {"match_type": "agent", "score": None, "justification": "The mechanism reduces recovery time."},
        {"match_type": "derived", "score": None, "justification": "   "},
    ):
        assert not validator.is_valid({**cli.FILES["tactics.json"], "tactics": [{**legacy, "candidate_origin": origin}]})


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


def test_toulmin_searches_scenarios_without_catalog_tactics_before_tactic_queries(tmp_path, mock_embeddings):
    artifacts = tmp_path / ".kataliarc"
    artifacts.mkdir()
    (artifacts / "context.json").write_text(json.dumps({
        "quality_scenarios": [
            {"id": "S1", "quality_attribute": "Disponibilidad", "description": "Recover after a fault"},
            {"id": "S2", "quality_attribute": "Adecuación funcional", "description": "Cover a required task"},
        ],
    }), encoding="utf-8")
    mock_embeddings(lambda text: [0, 1] if text.startswith("Adecuación funcional\n") else [1, 0])

    result = build_toulmin_input(
        artifacts,
        tmp_path,
        {
            "rag": {"enabled": True, "vector_store_id": "vs-test", "max_queries": 2},
            "toulmin": {"semantic_min_score": 0.5},
        },
        retriever=FakeRetriever(),
    )

    assert result["tactic_catalog"]["candidate_tactics_by_scenario"]["S1"]
    assert result["tactic_catalog"]["candidate_tactics_by_scenario"]["S2"] == []
    assert [(query["scenario_id"], query["tactic_id"]) for query in result["rag"]["queries"]] == [
        ("S1", None),
        ("S2", None),
    ]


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


@pytest.mark.parametrize(("language", "no_repeat_questions", "no_restate", "applicability", "empty_search"), [
    (
        "en", "Do not ask the user again.", "Do not restate catalog tactics or ADR content",
        "justify applicability in the T4 argument", "If there are no candidates (search skipped or empty)",
    ),
    (
        "es", "No vuelvas a preguntar al usuario.", "No repitas tácticas del catálogo ni contenido de los ADR",
        "Justifica la aplicabilidad en el argumento de T4", "Si la búsqueda se omitió o no produjo candidatas",
    ),
])
def test_design_prompt_orders_tacit_and_explicit_sources(language, no_repeat_questions, no_restate, applicability, empty_search):
    prompt = build_design_prompt(Path(".kataliarc/toulmin-input.json"), language)
    steps = re.findall(r"^[a-d]\. .+$", prompt, re.MULTILINE)
    assert [step[:2] for step in steps] == ["a.", "b.", "c.", "d."]
    user_step, model_step, explicit_step, design_step = steps
    assert all(fragment in user_step for fragment in (
        "tacit_elicitation", "ProjectExperience (EXP-NN)", "project_context", "solution", "observed_outcome",
        '"user answer during kataliarc toulmin design"', '"inferencia/hipótesis"', "not_elicited", no_repeat_questions,
    ))
    assert all(fragment in model_step for fragment in (
        "ExpertHeuristic (HEU-NN)", '"Model knowledge with no citable source"', '"inferencia/hipótesis"', no_restate,
    ))
    assert explicit_step.index("tactic_catalog.candidate_tactics_by_scenario") < explicit_step.index("rag.results")
    assert applicability in explicit_step
    assert empty_search in explicit_step
    assert explicit_step.index("matched_label") < explicit_step.index("backing")
    reason = "reason the candidate was retrieved" if language == "en" else "explicar por qué se recuperó la candidata"
    assert reason in explicit_step
    assert "full_summary" not in prompt
    assert "Candidate selection" not in prompt
    assert "match_type agent" not in design_step
    assert all(fragment in design_step for fragment in (
        "tactics.json", "alternatives.md", "EXP-NN", "HEU-NN", "source_refs", "candidate_origin", "semantic", "derived",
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
    context["quality_scenarios"] = [{"id": "S1", "quality_attribute": "availability", "description": "Hypothetical recovery"}]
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
            calls.append((agent, prompt, cwd, package))
            return ProviderResult()

    monkeypatch.setattr(cli, "AgentProvider", Provider)
    assert cli.run_stage("design", True, repository=repo, ask_user=False) == 0
    assert calls and "toulmin-input.json" in calls[0][1]
    assert calls[0][1].startswith("Delegate the phase below to the `toulmin` subagent")
    assert calls[0][2] == project
    catalog = calls[0][3]["tactic_catalog"]
    assert catalog["semantic_search"]["status"] == "ok"
    [cutoff] = catalog["semantic_search"]["cutoffs"]
    assert (cutoff["method"], cutoff["cut_index"], cutoff["selected"]) == ("largest_gap", 3, 5)
    assert len(catalog["candidate_tactics_by_scenario"]["S1"]) == 5
    assert all(candidate["match_type"] == "semantic" for candidate in catalog["candidate_tactics_by_scenario"]["S1"])
    embeddings_request_count = len(requests)

    assert cli.run_stage("design", True, repository=repo, rag_enabled=False, ask_user=False) == 0
    package = calls[1][3]
    assert package["rag"]["status"] == "disabled"
    assert package["tactic_catalog"]["semantic_search"]["status"] == "skipped"
    assert "--no-rag" in package["tactic_catalog"]["semantic_search"]["warnings"][0]
    assert package["tactic_catalog"]["candidate_tactics_by_scenario"] == {"S1": []}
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
    assert data["tactic_catalog"]["candidate_tactics_by_scenario"]["QS-01"] == []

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


def test_role_action_cli_rejects_unmapped_pair():
    import pytest
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["pohl", "design"])
    assert exc.value.code == 2
