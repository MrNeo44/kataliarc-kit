"""Match architectural policies to the mechanism text of catalog tactics."""
from __future__ import annotations

import json
from itertools import combinations
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from warnings import warn

from .policies import policy_paths
from .rag import OpenAIEmbedder, RAGError, configured_value

POLICY_DEFAULTS = {
    "embedding_model": "text-embedding-3-small",
    "obstacle_max_per_scenario": 4,
    "countermeasure_max_per_obstacle": 3,
    "policy_max_per_countermeasure": 3,
    "redundancy_threshold": 0.90,
    "policy_k_min": 1,
    "policy_k_max": 5,
    "policy_buffer": 1,
}
_DEPRECATED_SETTINGS = {
    "mechanism_max_per_scenario": "obstacle_max_per_scenario",
    "mechanism_k_min": "policy_k_min",
    "mechanism_k_max": "policy_k_max",
    "mechanism_buffer": "policy_buffer",
}
_TACTIC_TEXT_FIELDS = ["mechanism"]


def check_retired_policy_limits(options: dict, source: str) -> None:
    for key in ("policy_max_per_obstacle", "mechanism_max_per_obstacle"):
        if key in options:
            raise ValueError(
                f"{source}: replace {key} with countermeasure_max_per_obstacle and policy_max_per_countermeasure."
            )


def policy_settings(config: dict) -> dict:
    options = config.get("toulmin")
    options = options.copy() if isinstance(options, dict) else {}
    check_retired_policy_limits(options, "config.json toulmin")
    for old, new in _DEPRECATED_SETTINGS.items():
        if old in options:
            warn(f"Toulmin config {old} is deprecated. Use {new}.", FutureWarning, stacklevel=2)
            options.setdefault(new, options[old])
    settings = {key: options.get(key, default) for key, default in POLICY_DEFAULTS.items()}
    model = settings["embedding_model"]
    max_obstacles = settings["obstacle_max_per_scenario"]
    max_countermeasures = settings["countermeasure_max_per_obstacle"]
    max_policies = settings["policy_max_per_countermeasure"]
    threshold = settings["redundancy_threshold"]
    k_min = settings["policy_k_min"]
    k_max = settings["policy_k_max"]
    buffer = settings["policy_buffer"]
    if not isinstance(model, str) or not model.strip():
        raise ValueError("Invalid Toulmin config: embedding_model must be a nonempty string.")
    if (
        any(type(value) is not int for value in (max_obstacles, max_countermeasures, max_policies, k_min, k_max, buffer))
        or min(max_obstacles, max_countermeasures, max_policies) < 1
        or not 1 <= k_min <= k_max or buffer < 0
    ):
        raise ValueError(
            "Invalid Toulmin config: use integer limits with positive obstacle_max_per_scenario, "
            "countermeasure_max_per_obstacle, and policy_max_per_countermeasure. "
            "Use 1 <= policy_k_min <= policy_k_max and policy_buffer >= 0."
        )
    if type(threshold) not in (int, float) or not -1 <= threshold <= 1:
        raise ValueError("Invalid Toulmin config: redundancy_threshold must be a number between -1 and 1.")
    return settings


def _unit_embeddings(vectors: object, count: int) -> list[list[float]]:
    error = "Policy matching received invalid embedding vectors."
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


def _cosine(first: list[float], second: list[float]) -> float:
    score = math.fsum(left * right for left, right in zip(first, second))
    return max(-1.0, min(1.0, score))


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


def _redundancy_warnings(
    kind: str, hypotheses: list[dict], vectors: list[list[float]], parent_key: str, threshold: float,
) -> list[dict]:
    groups: dict[str, list[tuple[str, list[float]]]] = {}
    for hypothesis, vector in zip(hypotheses, vectors):
        groups.setdefault(hypothesis[parent_key], []).append((hypothesis["id"], vector))
    warnings = []
    for group in groups.values():
        for (first_id, first), (second_id, second) in combinations(sorted(group), 2):
            score = _cosine(first, second)
            if score >= threshold or math.isclose(score, threshold, rel_tol=0.0, abs_tol=1e-15):
                warnings.append({"kind": kind, "ids": [first_id, second_id], "score": round(score, 4)})
    return sorted(warnings, key=lambda warning: warning["ids"])


def match_catalog(
    artifacts_dir: Path,
    hypotheses: dict,
    tactics: list[dict],
    catalog_sha256: str,
    settings: dict,
    *,
    enabled: bool,
) -> dict:
    model = settings["embedding_model"]
    k_min = settings["policy_k_min"]
    k_max = settings["policy_k_max"]
    buffer = settings["policy_buffer"]
    threshold = settings["redundancy_threshold"]
    policies = hypotheses["policies"]
    countermeasures = hypotheses["countermeasures"]
    obstacles = hypotheses["obstacles"]
    obstacle_scenarios = {obstacle["id"]: obstacle["scenario_id"] for obstacle in obstacles}
    candidates: dict[str, dict[str, dict]] = {scenario_id: {} for scenario_id in obstacle_scenarios.values()}
    warnings: list[str] = []
    cutoffs: list[dict] = []
    matches: list[dict] = []
    cache_key = {"catalog_sha256": catalog_sha256, "model": model, "text_fields": _TACTIC_TEXT_FIELDS}
    report = {
        **cache_key,
        "status": "skipped",
        "matches": matches,
        "cutoffs": cutoffs,
        "redundancy_threshold": threshold,
        "redundancy_warnings": [],
        "candidates_by_scenario": {scenario_id: [] for scenario_id in candidates},
        "warnings": warnings,
    }
    if not enabled:
        warnings.append("Policy matching is disabled by --no-rag or rag.enabled.")
        return report
    if not policies or not tactics:
        warnings.append("Policy matching requires at least one policy and one catalog tactic.")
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
        queries = [hypothesis["description"] for hypothesis in (*policies, *countermeasures, *obstacles)]
        query_vectors = _unit_embeddings(embedder.embed(queries, model=model), len(queries))
        if len(query_vectors[0]) != len(catalog_vectors[0]):
            raise RAGError("Policy and catalog embeddings have different dimensions.")
    except RAGError as exc:
        report["status"] = "error"
        warnings.append(str(exc))
        return report

    policy_vectors = query_vectors[:len(policies)]
    start = len(policies)
    end = start + len(countermeasures)
    countermeasure_vectors = query_vectors[start:end]
    obstacle_vectors = query_vectors[end:]
    paths = policy_paths(hypotheses)
    report["redundancy_warnings"] = [
        *_redundancy_warnings("obstacle", obstacles, obstacle_vectors, "scenario_id", threshold),
        *_redundancy_warnings("countermeasure", countermeasures, countermeasure_vectors, "obstacle_id", threshold),
        *_redundancy_warnings("policy", policies, policy_vectors, "countermeasure_id", threshold),
    ]
    for policy, vector in zip(policies, policy_vectors):
        path = paths[policy["id"]]
        ranked = _rank_tactics(vector, catalog_vectors, tactics)
        cut_index, largest_gap, selected = _largest_gap_cutoff([score for score, _ in ranked], k_min, k_max, buffer)
        scenario_candidates = candidates[path["scenario_id"]]
        for rank, (score, tactic) in enumerate(ranked[:selected], start=1):
            match_id = f"PM-{len(matches) + 1:02d}"
            matches.append({
                "id": match_id,
                **path,
                "tactic_id": tactic["id"],
                "score": round(score, 4),
                "rank": rank,
                "within_cutoff": True,
                "embedding_model": model,
            })
            candidate = scenario_candidates.setdefault(tactic["id"], {**tactic, "policy_match_ids": []})
            candidate["policy_match_ids"].append(match_id)
        cutoffs.append({
            **path,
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
