"""Match proposed mechanisms to the mechanism text of catalog tactics."""
from __future__ import annotations

import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from .rag import OpenAIEmbedder, RAGError, configured_value

MECHANISM_DEFAULTS = {
    "embedding_model": "text-embedding-3-small",
    "mechanism_max_per_scenario": 5,
    "mechanism_k_min": 1,
    "mechanism_k_max": 5,
    "mechanism_buffer": 1,
}
_TACTIC_TEXT_FIELDS = ["mechanism"]


def mechanism_settings(config: dict) -> dict:
    options = config.get("toulmin")
    if not isinstance(options, dict):
        options = {}
    settings = {key: options.get(key, default) for key, default in MECHANISM_DEFAULTS.items()}
    model = settings["embedding_model"]
    maximum = settings["mechanism_max_per_scenario"]
    k_min = settings["mechanism_k_min"]
    k_max = settings["mechanism_k_max"]
    buffer = settings["mechanism_buffer"]
    if not isinstance(model, str) or not model.strip():
        raise ValueError("Invalid Toulmin config: embedding_model must be a nonempty string.")
    if (
        any(type(value) is not int for value in (maximum, k_min, k_max, buffer))
        or maximum < 1 or not 1 <= k_min <= k_max or buffer < 0
    ):
        raise ValueError(
            "Invalid Toulmin config: mechanism settings must be integers with "
            "mechanism_max_per_scenario >= 1, 1 <= mechanism_k_min <= mechanism_k_max, "
            "and mechanism_buffer >= 0."
        )
    return settings


def _unit_embeddings(vectors: object, count: int) -> list[list[float]]:
    error = "Mechanism matching received invalid embedding vectors."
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


def _read_cache(path: Path, cache_key: dict, count: int) -> list[list[float]] | None:
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(cache, dict) and all(cache.get(key) == value for key, value in cache_key.items()):
            return _unit_embeddings(cache.get("embeddings"), count)
    except (OSError, ValueError, RAGError):
        pass
    return None


def _write_cache(path: Path, cache_key: dict, embeddings: list[list[float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temporary:
            json.dump(
                {**cache_key, "embeddings": embeddings},
                temporary, separators=(",", ":"), allow_nan=False,
            )
        Path(temporary.name).replace(path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def _rank_tactics(
    query: list[float], documents: list[list[float]], tactics: list[dict],
) -> list[tuple[float, dict]]:
    matches = []
    for tactic, document in zip(tactics, documents):
        score = math.fsum(query_value * document_value for query_value, document_value in zip(query, document))
        matches.append((max(-1.0, min(1.0, score)), tactic))
    matches.sort(key=lambda match: (-match[0], match[1]["id"]))
    return matches


def _largest_gap_cutoff(
    scores: list[float], k_min: int, k_max: int, buffer: int,
) -> tuple[int | None, float | None, int]:
    count = len(scores)
    if count <= k_min:
        return None, None, count
    gaps = [
        scores[index - 1] - scores[index]
        for index in range(k_min, min(k_max, count - 1) + 1)
    ]
    largest_gap = max(gaps)
    # Equal drops can differ by a few bits after subtracting cosine scores.
    offset = next(
        offset for offset, gap in enumerate(gaps)
        if math.isclose(gap, largest_gap, rel_tol=0.0, abs_tol=1e-15)
    )
    cut_index = k_min + offset
    return cut_index, gaps[offset], min(cut_index + buffer, k_max, count)


def match_catalog(
    artifacts_dir: Path,
    mechanisms: list[dict],
    tactics: list[dict],
    catalog_sha256: str,
    settings: dict,
    *,
    enabled: bool,
) -> dict:
    model = settings["embedding_model"]
    k_min = settings["mechanism_k_min"]
    k_max = settings["mechanism_k_max"]
    buffer = settings["mechanism_buffer"]
    candidates: dict[str, dict[str, dict]] = {mechanism["scenario_id"]: {} for mechanism in mechanisms}
    warnings: list[str] = []
    cutoffs: list[dict] = []
    matches: list[dict] = []
    cache_key = {"catalog_sha256": catalog_sha256, "model": model, "text_fields": _TACTIC_TEXT_FIELDS}
    report = {
        **cache_key,
        "status": "skipped",
        "matches": matches,
        "cutoffs": cutoffs,
        "candidates_by_scenario": {scenario_id: [] for scenario_id in candidates},
        "warnings": warnings,
    }
    if not enabled:
        warnings.append("Mechanism matching is disabled by --no-rag or rag.enabled.")
        return report
    if not mechanisms or not tactics:
        warnings.append("Mechanism matching requires at least one mechanism and one catalog tactic.")
        return report

    api_key = configured_value("OPENAI_API_KEY", artifacts_dir.parent)
    if not api_key:
        warnings.append("OPENAI_API_KEY is not configured in the process environment or the KatalIArc project .env file.")
        return report

    cache_path = artifacts_dir / "cache" / "catalog-embeddings.json"
    try:
        embedder = OpenAIEmbedder(api_key)
        catalog_vectors = _read_cache(cache_path, cache_key, len(tactics))
        if catalog_vectors is None:
            documents = [tactic["mechanism"] for tactic in tactics]
            embeddings = embedder.embed(documents, model=model)
            catalog_vectors = _unit_embeddings(embeddings, len(tactics))
            try:
                _write_cache(cache_path, cache_key, embeddings)
            except OSError:
                warnings.append("Could not write the catalog embeddings cache.")
        queries = [mechanism["description"] for mechanism in mechanisms]
        query_vectors = _unit_embeddings(embedder.embed(queries, model=model), len(queries))
        if len(query_vectors[0]) != len(catalog_vectors[0]):
            raise RAGError("Mechanism and catalog embeddings have different dimensions.")
    except RAGError as exc:
        report["status"] = "error"
        warnings.append(str(exc))
        return report

    for mechanism, vector in zip(mechanisms, query_vectors):
        ranked = _rank_tactics(vector, catalog_vectors, tactics)
        cut_index, largest_gap, selected = _largest_gap_cutoff([score for score, _ in ranked], k_min, k_max, buffer)
        scenario_candidates = candidates[mechanism["scenario_id"]]
        for rank, (score, tactic) in enumerate(ranked[:selected], start=1):
            match_id = f"MM-{len(matches) + 1:02d}"
            matches.append({
                "id": match_id,
                "mechanism_id": mechanism["id"],
                "tactic_id": tactic["id"],
                "score": round(score, 4),
                "rank": rank,
                "within_cutoff": True,
                "embedding_model": model,
            })
            candidate = scenario_candidates.setdefault(tactic["id"], {**tactic, "mechanism_match_ids": []})
            candidate["mechanism_match_ids"].append(match_id)
        cutoffs.append({
            "mechanism_id": mechanism["id"],
            "method": "largest_gap",
            "k_min": k_min,
            "k_max": k_max,
            "buffer": buffer,
            "cut_index": cut_index,
            "largest_gap": round(largest_gap, 4) if largest_gap is not None else None,
            "selected": selected,
            "scores": [{"id": tactic["id"], "score": round(score, 4)} for score, tactic in ranked],
        })
    report["status"] = "ok"
    report["candidates_by_scenario"] = {
        scenario_id: [tactics_by_id[tactic_id] for tactic_id in sorted(tactics_by_id)]
        for scenario_id, tactics_by_id in candidates.items()
    }
    return report
