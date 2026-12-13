"""Rank catalog tactics by the similarity of their mechanisms to a scenario."""
from __future__ import annotations

import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

from .catalog import LABEL_LANGUAGES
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


def _cosine(query: list[float], document: list[float]) -> float:
    score = math.fsum(query_value * document_value for query_value, document_value in zip(query, document))
    return max(-1.0, min(1.0, score))


def _best_label(query: list[float], labels: list[tuple[str, str, list[float]]]) -> dict | None:
    matches = ((_cosine(query, vector), lang, text) for lang, text, vector in labels)
    best = max(matches, key=lambda match: match[0], default=None)
    if best is None:
        return None
    score, lang, text = best
    return {"text": text, "lang": lang, "score": round(score, 4)}


def _rank_tactics(
    query: list[float], documents: list[list[float]], tactics: list[dict],
) -> list[tuple[float, dict]]:
    matches = [(_cosine(query, document), tactic) for tactic, document in zip(tactics, documents)]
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


def search_catalog(
    artifacts_dir: Path, scenarios: list[dict], tactics: list[dict], catalog_sha256: str, config: dict,
) -> tuple[dict[str, list[dict]], dict]:
    candidates: dict[str, list[dict]] = {scenario["id"]: [] for scenario in scenarios}
    approved_labels = {}
    for tactic in tactics:
        labels = tactic.get("problem_labels", {})
        if labels.get("status") == "approved":
            approved_labels[tactic["id"]] = [(lang, text) for lang in LABEL_LANGUAGES for text in labels[lang]]
    options = config.get("toulmin")
    if not isinstance(options, dict):
        options = {}
    model = options.get("embedding_model", _DEFAULT_MODEL)
    method = options.get("semantic_cutoff", "largest_gap")
    k_min = options.get("semantic_k_min", 3)
    k_max = options.get("semantic_k_max", 15)
    buffer = options.get("semantic_buffer", 2)
    top_k = options.get("semantic_top_k", _DEFAULT_TOP_K)
    min_score = options.get("semantic_min_score")
    warnings: list[str] = []
    cutoffs: list[dict] = []
    report = {
        "status": "skipped",
        "model": model if isinstance(model, str) else _DEFAULT_MODEL,
        "catalog_sha256": catalog_sha256,
        "labels": {"tactics_with_approved_labels": len(approved_labels), "total_tactics": len(tactics)},
        "cutoffs": cutoffs,
        "warnings": warnings,
    }
    if method == "fixed":
        report["top_k"] = top_k if type(top_k) is int else _DEFAULT_TOP_K

    rag = config.get("rag")
    if isinstance(rag, dict) and not rag.get("enabled", True):
        warnings.append("Semantic catalog search is disabled by --no-rag or rag.enabled.")
        return candidates, report
    if (
        not isinstance(model, str) or not model.strip()
        or (method == "fixed" and (type(top_k) is not int or top_k < 0))
        or (min_score is not None and (type(min_score) not in (int, float) or not -math.inf < min_score < math.inf))
    ):
        report["status"] = "error"
        warnings.append(
            "Invalid Toulmin config. Set an embedding model name, a nonnegative integer semantic_top_k for fixed mode, "
            "and a finite semantic_min_score or null."
        )
        return candidates, report
    if (
        method not in ("largest_gap", "fixed")
        or any(type(value) is not int for value in (k_min, k_max, buffer))
        or not 1 <= k_min <= k_max
        or buffer < 0
    ):
        report["status"] = "error"
        warnings.append(
            "Invalid Toulmin config. Set semantic_cutoff to largest_gap or fixed, use integer bounds satisfying "
            "1 <= semantic_k_min <= semantic_k_max, and set semantic_buffer to a nonnegative integer."
        )
        return candidates, report

    queries = {}
    for scenario in scenarios:
        if scenario["scenario_readiness"] != "blocked":
            text = _embedding_text(scenario, _SCENARIO_FIELDS)
            if text:
                queries[scenario["id"]] = text
    if not queries or not tactics or (method == "fixed" and top_k == 0):
        return candidates, report

    api_key = configured_value("OPENAI_API_KEY", artifacts_dir.parent)
    if not api_key:
        warnings.append("OPENAI_API_KEY is not configured in the process environment or the KatalIArc project .env file.")
        return candidates, report

    cache_path = artifacts_dir / "cache" / "catalog-embeddings.json"
    label_entries = [
        (identifier, lang, text)
        for identifier, labels in approved_labels.items()
        for lang, text in labels
    ]
    vector_count = len(tactics) + len(label_entries)
    try:
        embedder = OpenAIEmbedder(api_key)
        vectors = _read_cache(cache_path, catalog_sha256, model, vector_count)
        if vectors is None:
            documents = []
            for tactic in tactics:
                parts = [_embedding_text(tactic, _TACTIC_FIELDS)]
                parts.extend(text for _, text in approved_labels.get(tactic["id"], []))
                documents.append("\n".join(part for part in parts if part))
            documents.extend(text for _, _, text in label_entries)
            embeddings = embedder.embed(documents, model=model)
            vectors = _unit_embeddings(embeddings, vector_count)
            try:
                _write_cache(cache_path, catalog_sha256, model, embeddings)
            except OSError:
                warnings.append("Could not write the catalog embeddings cache.")
        query_vectors = _unit_embeddings(embedder.embed(list(queries.values()), model=model), len(queries))
        if len(query_vectors[0]) != len(vectors[0]):
            raise RAGError("Scenario and catalog embeddings have different dimensions.")
    except RAGError as exc:
        report["status"] = "error"
        warnings.append(str(exc))
        return candidates, report

    catalog_vectors = vectors[:len(tactics)]
    label_vectors: dict[str, list[tuple[str, str, list[float]]]] = {}
    for (identifier, lang, label), embedding in zip(label_entries, vectors[len(tactics):]):
        label_vectors.setdefault(identifier, []).append((lang, label, embedding))

    for scenario_id, vector in zip(queries, query_vectors):
        ranked = _rank_tactics(vector, catalog_vectors, tactics)
        eligible = [score for score, _ in ranked if min_score is None or score >= min_score]
        if method == "fixed":
            cut_index, largest_gap = None, None
            selected = min(top_k, len(eligible))
        else:
            cut_index, largest_gap, selected = _largest_gap_cutoff(eligible, k_min, k_max, buffer)
        for score, tactic in ranked[:selected]:
            identifier = tactic["id"]
            candidate = {
                **tactic,
                "match_type": "semantic",
                "score": round(score, 4),
                "matched_label": _best_label(vector, label_vectors.get(identifier, [])),
            }
            if identifier not in approved_labels:
                candidate.pop("problem_labels", None)
            candidates[scenario_id].append(candidate)
        cutoffs.append({
            "scenario_id": scenario_id,
            "method": method,
            "k_min": k_min,
            "k_max": k_max,
            "buffer": buffer,
            "cut_index": cut_index,
            "largest_gap": round(largest_gap, 4) if largest_gap is not None else None,
            "selected": selected,
            "scores": [{"id": tactic["id"], "score": round(score, 4)} for score, tactic in ranked],
        })
    report["status"] = "ok"
    return candidates, report
