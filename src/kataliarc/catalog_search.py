"""Rank catalog tactics by the similarity of their mechanisms to a scenario."""
from __future__ import annotations

import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from .rag import OpenAIEmbedder, RAGError, configured_value

_DEFAULT_MODEL = "text-embedding-3-small"
_DEFAULT_TOP_K = 8
_SCENARIO_FIELDS = (
    "quality_attribute", "description", "stimulus", "environment", "artifact", "response", "response_measure",
)
_TACTIC_FIELDS = ("name", "mechanism", "target_attributes", "conditions", "limitations")


def _embedding_text(record: dict, fields: tuple[str, ...]) -> str:
    parts = []
    for field in fields:
        value = record.get(field)
        items = value if isinstance(value, list) else [value]
        parts.extend(str(item).strip() for item in items if item not in (None, "", [], {}))
    return "\n".join(part for part in parts if part)


def _unit_embeddings(vectors: object, count: int) -> list[list[float]]:
    error = "Semantic catalog search received invalid embedding vectors."
    if not isinstance(vectors, list) or len(vectors) != count:
        raise RAGError(error)
    normalized = []
    for vector in vectors:
        if not isinstance(vector, list) or not vector or any(type(value) not in (int, float) for value in vector):
            raise RAGError(error)
        if normalized and len(vector) != len(normalized[0]):
            raise RAGError(error)
        try:
            length = math.hypot(*vector)
        except OverflowError:
            raise RAGError(error) from None
        if not math.isfinite(length) or length == 0:
            raise RAGError(error)
        normalized.append([value / length for value in vector])
    return normalized


def _read_cache(path: Path, catalog_sha256: str, model: str, count: int) -> list[list[float]] | None:
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(cache, dict) and (cache.get("catalog_sha256"), cache.get("model")) == (catalog_sha256, model):
            return _unit_embeddings(cache.get("embeddings"), count)
    except (OSError, ValueError, RAGError):
        pass
    return None


def _write_cache(path: Path, catalog_sha256: str, model: str, embeddings: list[list[float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temporary:
            json.dump(
                {"catalog_sha256": catalog_sha256, "model": model, "embeddings": embeddings},
                temporary, separators=(",", ":"), allow_nan=False,
            )
        Path(temporary.name).replace(path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def _rank_tactics(
    query: list[float], documents: list[list[float]], tactics: list[dict], top_k: int, min_score: float | None,
) -> list[dict]:
    matches = []
    for tactic, document in zip(tactics, documents):
        score = math.fsum(query_value * document_value for query_value, document_value in zip(query, document))
        score = max(-1.0, min(1.0, score))
        if min_score is None or score >= min_score:
            matches.append((score, tactic))
    matches.sort(key=lambda match: (-match[0], match[1]["id"]))
    return [
        {**tactic, "match_type": "semantic", "score": round(score, 4)}
        for score, tactic in matches[:top_k]
    ]


def search_catalog(
    artifacts_dir: Path, scenarios: list[dict], tactics: list[dict], catalog_sha256: str, config: dict,
) -> tuple[dict[str, list[dict]], dict]:
    candidates: dict[str, list[dict]] = {scenario["id"]: [] for scenario in scenarios}
    options = config.get("toulmin")
    if not isinstance(options, dict):
        options = {}
    model = options.get("embedding_model", _DEFAULT_MODEL)
    top_k = options.get("semantic_top_k", _DEFAULT_TOP_K)
    min_score = options.get("semantic_min_score")
    warnings: list[str] = []
    report = {
        "status": "skipped",
        "model": model if isinstance(model, str) else _DEFAULT_MODEL,
        "catalog_sha256": catalog_sha256,
        "top_k": top_k if type(top_k) is int else _DEFAULT_TOP_K,
        "warnings": warnings,
    }

    rag = config.get("rag")
    if isinstance(rag, dict) and not rag.get("enabled", True):
        warnings.append("Semantic catalog search is disabled by --no-rag or rag.enabled.")
        return candidates, report
    if (
        not isinstance(model, str) or not model.strip()
        or type(top_k) is not int or top_k < 0
        or (min_score is not None and (type(min_score) not in (int, float) or not -math.inf < min_score < math.inf))
    ):
        report["status"] = "error"
        warnings.append("Invalid Toulmin config. Set a model name, a nonnegative integer top_k and a finite min_score or null.")
        return candidates, report

    queries = {}
    for scenario in scenarios:
        if scenario["scenario_readiness"] != "blocked":
            text = _embedding_text(scenario, _SCENARIO_FIELDS)
            if text:
                queries[scenario["id"]] = text
    if not queries or not tactics or top_k == 0:
        return candidates, report

    api_key = configured_value("OPENAI_API_KEY", artifacts_dir.parent)
    if not api_key:
        warnings.append("OPENAI_API_KEY is not configured in the process environment or the KatalIArc project .env file.")
        return candidates, report

    cache_path = artifacts_dir / "cache" / "catalog-embeddings.json"
    try:
        embedder = OpenAIEmbedder(api_key)
        catalog_vectors = _read_cache(cache_path, catalog_sha256, model, len(tactics))
        if catalog_vectors is None:
            documents = [_embedding_text(tactic, _TACTIC_FIELDS) for tactic in tactics]
            embeddings = embedder.embed(documents, model=model)
            catalog_vectors = _unit_embeddings(embeddings, len(tactics))
            try:
                _write_cache(cache_path, catalog_sha256, model, embeddings)
            except OSError:
                warnings.append("Could not write the catalog embeddings cache.")
        query_vectors = _unit_embeddings(embedder.embed(list(queries.values()), model=model), len(queries))
        if len(query_vectors[0]) != len(catalog_vectors[0]):
            raise RAGError("Scenario and catalog embeddings have different dimensions.")
    except RAGError as exc:
        report["status"] = "error"
        warnings.append(str(exc))
        return candidates, report

    for scenario_id, vector in zip(queries, query_vectors):
        candidates[scenario_id] = _rank_tactics(vector, catalog_vectors, tactics, top_k, min_score)
    report["status"] = "ok"
    return candidates, report
