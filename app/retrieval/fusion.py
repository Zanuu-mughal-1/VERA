"""Reciprocal Rank Fusion (RRF), overlap deduplication, diverse budgeted selection, and neighbor context (`app/retrieval/fusion.py`)."""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import text

from app.retrieval.contracts import (
    EmbeddingClient,
    FusedCandidate,
    RetrievalQuery,
    RetrievalScope,
    ScoredCandidate,
    SelectedPassage,
    ShadowRetrievalTrace,
)
from app.retrieval.lexical import _row_to_scored, search_lexical_memory, search_lexical_postgres
from app.retrieval.vector import search_vector_memory, search_vector_postgres

_NEGATION_CUE_RE = re.compile(
    r"(?i)\b(?:not|no\s+longer|never|without|did\s+not|didn't|do\s+not|don't|"
    r"have\s+not|haven't|has\s+not|hasn't|however|only\s+lab|only\s+demo|academic\s+only|"
    r"no\s+production|lacks?|deprecated|withdrawn|revoked)\b"
)
_DATE_CUE_RE = re.compile(
    r"(?i)(?:\b(?:19|20)\d{2}(?:[-/](?:0?[1-9]|1[0-2]))?\b|\b(?:present|current|ended|until|since)\b)"
)


def has_negation_cue(text_value: str) -> bool:
    return bool(_NEGATION_CUE_RE.search(text_value or ""))


def has_date_boundary_cue(text_value: str) -> bool:
    return bool(_DATE_CUE_RE.search(text_value or ""))


def reciprocal_rank_fusion(
    lexical_hits: Sequence[ScoredCandidate],
    vector_hits: Sequence[ScoredCandidate],
    *,
    rrf_k: int = 60,
) -> list[FusedCandidate]:
    """Fuse lexical and vector candidate lists using RRF `sum(1 / (rrf_k + rank))`."""

    k = max(1, int(rrf_k))
    grouped: dict[uuid.UUID, dict[str, Any]] = {}

    for cand in lexical_hits:
        entry = grouped.setdefault(
            cand.passage_id,
            {
                "candidate": cand,
                "rrf": 0.0,
                "lex_rank": None,
                "vec_rank": None,
                "lex_score": None,
                "vec_score": None,
            },
        )
        entry["rrf"] += 1.0 / (k + max(1, int(cand.rank)))
        entry["lex_rank"] = cand.rank if entry["lex_rank"] is None else min(entry["lex_rank"], cand.rank)
        entry["lex_score"] = cand.score

    for cand in vector_hits:
        entry = grouped.setdefault(
            cand.passage_id,
            {
                "candidate": cand,
                "rrf": 0.0,
                "lex_rank": None,
                "vec_rank": None,
                "lex_score": None,
                "vec_score": None,
            },
        )
        entry["rrf"] += 1.0 / (k + max(1, int(cand.rank)))
        entry["vec_rank"] = cand.rank if entry["vec_rank"] is None else min(entry["vec_rank"], cand.rank)
        entry["vec_score"] = cand.score

    fused = [
        FusedCandidate(
            candidate=item["candidate"],
            rrf_score=float(item["rrf"]),
            lexical_rank=item["lex_rank"],
            vector_rank=item["vec_rank"],
            lexical_score=item["lex_score"],
            vector_score=item["vec_score"],
        )
        for item in grouped.values()
    ]
    fused.sort(
        key=lambda f: (
            -f.rrf_score,
            f.candidate.passage_index,
            str(f.candidate.passage_id),
        )
    )
    return fused


def _span_overlap_ratio(a: ScoredCandidate, b: ScoredCandidate) -> float:
    if (
        a.application_id != b.application_id
        or a.source_id != b.source_id
        or a.source_version_id != b.source_version_id
    ):
        return 0.0
    len_a = max(0, a.char_end - a.char_start)
    len_b = max(0, b.char_end - b.char_start)
    if len_a == 0 or len_b == 0:
        return 0.0
    overlap = max(0, min(a.char_end, b.char_end) - max(a.char_start, b.char_start))
    if overlap <= 0:
        return 0.0
    return overlap / float(min(len_a, len_b))


def deduplicate_overlapping_spans(
    fused_candidates: Sequence[FusedCandidate],
    *,
    overlap_threshold: float = 0.5,
) -> list[FusedCandidate]:
    """Collapse heavily overlapping passages from the same version unless one carries contrary negation."""

    kept: list[FusedCandidate] = []
    for item in fused_candidates:
        cand = item.candidate
        cand_neg = has_negation_cue(cand.redacted_text)
        is_duplicate = False
        for existing in kept:
            if _span_overlap_ratio(existing.candidate, cand) >= overlap_threshold:
                if has_negation_cue(existing.candidate.redacted_text) != cand_neg:
                    # Preserve contrary evidence even when spans overlap
                    continue
                is_duplicate = True
                break
        if not is_duplicate:
            kept.append(item)
    return kept


def _to_scored_candidate(rec: ScoredCandidate | Mapping[str, Any], scope: RetrievalScope) -> ScoredCandidate:
    if isinstance(rec, ScoredCandidate):
        return rec
    txt = str(rec["redacted_text"])
    pas_id = rec.get("passage_id") or rec.get("id")
    return ScoredCandidate(
        passage_id=pas_id,
        workspace_id=rec.get("workspace_id", scope.workspace_id),
        job_id=rec.get("job_id", scope.job_id),
        application_id=rec["application_id"],
        source_id=rec["source_id"],
        source_version_id=rec["source_version_id"],
        source_kind=str(rec.get("source_kind", "resume")),
        source_version=int(rec.get("source_version", 1)),
        chunking_version=str(rec.get("chunking_version", "b03.chunk.v1")),
        passage_index=int(rec["passage_index"]),
        char_start=int(rec.get("char_start", 0)),
        char_end=int(rec.get("char_end", len(txt))),
        redacted_text=txt,
        text_sha256=str(
            rec.get("redacted_text_sha256")
            or rec.get("text_sha256")
            or hashlib.sha256(txt.encode("utf-8")).hexdigest()
        ),
        score=float(rec.get("score", 0.0)),
        rank=int(rec.get("rank", 1)),
        retriever=str(rec.get("retriever", "neighbor")),
        page_number=rec.get("page_number"),
        page_start=rec.get("page_start"),
        page_end=rec.get("page_end"),
        paragraph_start=rec.get("paragraph_start"),
        paragraph_end=rec.get("paragraph_end"),
        heading_path=rec.get("heading_path"),
        section_kind=str(rec.get("section_kind") or "general"),
        section_title=rec.get("section_title") or rec.get("section_name"),
    )


def _corpus_neighbor_index(
    corpus_passages: Sequence[ScoredCandidate | Mapping[str, Any]],
    scope: RetrievalScope,
) -> dict[tuple[uuid.UUID, uuid.UUID, uuid.UUID, int], ScoredCandidate]:
    idx: dict[tuple[uuid.UUID, uuid.UUID, uuid.UUID, int], ScoredCandidate] = {}
    for raw in corpus_passages:
        if isinstance(raw, Mapping):
            if raw.get("workspace_id", scope.workspace_id) != scope.workspace_id:
                continue
            if raw.get("job_id", scope.job_id) != scope.job_id:
                continue
            if raw.get("status", "active") != "active" or bool(raw.get("is_withdrawn", False)):
                continue
            if str(raw.get("processing_state", "chunked")) in {"purged", "failed", "needs_attention"}:
                continue
        sc = _to_scored_candidate(raw, scope)
        if sc.application_id not in scope.application_ids:
            continue
        if sc.source_id not in scope.source_ids:
            continue
        idx[(sc.application_id, sc.source_id, sc.source_version_id, sc.passage_index)] = sc
    return idx


def select_diverse_top_k(
    fused_candidates: Sequence[FusedCandidate],
    *,
    scope: RetrievalScope,
    budget_per_app: int = 6,
    corpus_passages: Sequence[ScoredCandidate | Mapping[str, Any]] = (),
) -> dict[str, list[SelectedPassage]]:
    """Select up to `budget_per_app` passages per application with source/section diversity,
    contrary-evidence retention, and neighboring context expansion near negation/date boundaries.
    """

    cap = max(1, min(int(budget_per_app), 6))
    neighbor_map = _corpus_neighbor_index(corpus_passages, scope)

    by_app: dict[uuid.UUID, list[FusedCandidate]] = {app_id: [] for app_id in scope.application_ids}
    for fc in fused_candidates:
        if fc.candidate.application_id in by_app:
            by_app[fc.candidate.application_id].append(fc)

    out: dict[str, list[SelectedPassage]] = {}
    for app_id in scope.application_ids:
        pool = by_app.get(app_id, [])
        chosen: list[FusedCandidate] = []
        chosen_ids: set[uuid.UUID] = set()
        seen_buckets: set[tuple[uuid.UUID, str]] = set()

        # Pass 1: diversify across (source_id, section_kind)
        for item in pool:
            if len(chosen) >= cap:
                break
            bucket = (item.candidate.source_id, item.candidate.section_kind)
            if bucket not in seen_buckets:
                chosen.append(item)
                chosen_ids.add(item.candidate.passage_id)
                seen_buckets.add(bucket)

        # Ensure highest-ranked contrary/negated candidate is retained if one exists
        neg_candidates = [item for item in pool if has_negation_cue(item.candidate.redacted_text)]
        if neg_candidates and not any(has_negation_cue(c.candidate.redacted_text) for c in chosen):
            top_neg = neg_candidates[0]
            if len(chosen) >= cap:
                chosen.pop()
                chosen_ids = {c.candidate.passage_id for c in chosen}
            chosen.append(top_neg)
            chosen_ids.add(top_neg.candidate.passage_id)

        # Pass 2: fill remaining budget in pure RRF order
        for item in pool:
            if len(chosen) >= cap:
                break
            if item.candidate.passage_id not in chosen_ids:
                chosen.append(item)
                chosen_ids.add(item.candidate.passage_id)

        chosen.sort(key=lambda f: (-f.rrf_score, f.candidate.passage_index, str(f.candidate.passage_id)))

        selected_items: list[SelectedPassage] = []
        for fc in chosen[:cap]:
            c = fc.candidate
            c_has_neg = has_negation_cue(c.redacted_text)
            c_has_date = has_date_boundary_cue(c.redacted_text)
            neighbors: list[ScoredCandidate] = []
            for offset in (-1, 1):
                nb_key = (c.application_id, c.source_id, c.source_version_id, c.passage_index + offset)
                nb = neighbor_map.get(nb_key)
                if nb is None or nb.passage_id == c.passage_id:
                    continue
                if (
                    c_has_neg
                    or c_has_date
                    or has_negation_cue(nb.redacted_text)
                    or has_date_boundary_cue(nb.redacted_text)
                ):
                    neighbors.append(nb)

            selected_items.append(
                SelectedPassage(
                    fused=fc,
                    neighbors=tuple(neighbors),
                    contains_negation=c_has_neg or any(has_negation_cue(n.redacted_text) for n in neighbors),
                    context_expanded=bool(neighbors),
                )
            )
        out[str(app_id)] = selected_items

    return out


def hybrid_retrieve_scoped(
    *,
    scope: RetrievalScope,
    query: RetrievalQuery,
    passages: Sequence[Mapping[str, Any]],
    embedding_records: Sequence[Mapping[str, Any]],
    embedding_client: EmbeddingClient,
    rrf_k: int = 60,
    lexical_top_k: int = 12,
    vector_top_k: int = 12,
    budget_per_app: int = 6,
    index_version: str = "b04.idx.v1",
    trace_id: Optional[str] = None,
) -> ShadowRetrievalTrace:
    """Execute end-to-end scoped lexical + vector search, RRF, dedup, and budgeted selection."""

    t0 = time.perf_counter()
    lex_hits = search_lexical_memory(passages, scope=scope, query=query, top_k=min(12, lexical_top_k))
    query_vec = embedding_client.embed_query(" ".join(query.expanded_terms()) or query.query_text)
    vec_hits = search_vector_memory(
        embedding_records,
        scope=scope,
        query_vector=query_vec,
        embedding_model=embedding_client.model_name,
        index_version=index_version,
        top_k=min(12, vector_top_k),
    )

    fused = reciprocal_rank_fusion(lex_hits, vec_hits, rrf_k=rrf_k)
    deduped = deduplicate_overlapping_spans(fused)
    selected = select_diverse_top_k(
        deduped,
        scope=scope,
        budget_per_app=budget_per_app,
        corpus_passages=passages,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    budgets = {str(app_id): min(6, int(budget_per_app)) for app_id in scope.application_ids}

    return ShadowRetrievalTrace(
        trace_id=trace_id or f"b04-shadow-{uuid.uuid4().hex[:12]}",
        workspace_id=scope.workspace_id,
        job_id=scope.job_id,
        application_budgets=budgets,
        selected_by_application={k: tuple(v) for k, v in selected.items()},
        lexical_count=len(lex_hits),
        vector_count=len(vec_hits),
        duration_ms=round(elapsed_ms, 3),
        estimated_cost_usd=0.0 if embedding_client.model_name.startswith("fake-") else 0.00002,
        embedding_model=embedding_client.model_name,
        index_version=index_version,
    )


def hybrid_retrieve_postgres_scoped(
    conn: Any,
    *,
    scope: RetrievalScope,
    query: RetrievalQuery,
    embedding_client: EmbeddingClient,
    rrf_k: int = 60,
    lexical_top_k: int = 12,
    vector_top_k: int = 12,
    budget_per_app: int = 6,
    index_version: str = "b04.idx.v1",
    trace_id: Optional[str] = None,
) -> ShadowRetrievalTrace:
    """Run live PostgreSQL FTS and pgvector search under a previously authorized scope."""

    t0 = time.perf_counter()
    lex_hits = search_lexical_postgres(
        conn, scope=scope, query=query, top_k=min(12, lexical_top_k)
    )
    if scope.source_ids:
        query_vec = embedding_client.embed_query(" ".join(query.expanded_terms()) or query.query_text)
        vec_hits = search_vector_postgres(
            conn,
            scope=scope,
            query_vector=query_vec,
            embedding_model=embedding_client.model_name,
            index_version=index_version,
            top_k=min(12, vector_top_k),
        )
    else:
        vec_hits = []

    fused = reciprocal_rank_fusion(lex_hits, vec_hits, rrf_k=rrf_k)
    deduped = deduplicate_overlapping_spans(fused)
    # First select the primary passages. Then fetch only immediate neighbors
    # needed to restore date or negation context, under the same server scope.
    primary = select_diverse_top_k(
        deduped, scope=scope, budget_per_app=budget_per_app
    )
    corpus: list[ScoredCandidate] = [hit for hit in (*lex_hits, *vec_hits)]
    for app_passages in primary.values():
        for selected_passage in app_passages:
            candidate = selected_passage.fused.candidate
            if not (
                has_negation_cue(candidate.redacted_text)
                or has_date_boundary_cue(candidate.redacted_text)
            ):
                continue
            for neighbor_index in (candidate.passage_index - 1, candidate.passage_index + 1):
                rows = conn.execute(
                    text(
                        """
                        SELECT sp.id, sp.source_id, sp.source_version_id, sp.application_id,
                               sp.passage_index, sp.redacted_text, sp.section_title, sp.section_kind,
                               sp.page_number, sp.paragraph_start, sp.paragraph_end, sp.char_start,
                               sp.char_end, s.kind AS source_kind, sv.version AS source_version,
                               sp.chunking_version, sp.text_sha256, 0.0 AS score
                        FROM public.source_passages sp
                        JOIN public.sources s
                          ON s.workspace_id = sp.workspace_id AND s.job_id = sp.job_id AND s.id = sp.source_id
                        JOIN public.source_versions sv
                          ON sv.workspace_id = sp.workspace_id AND sv.job_id = sp.job_id AND sv.id = sp.source_version_id
                        WHERE sp.workspace_id = :ws_id
                          AND sp.job_id = :job_id
                          AND sp.application_id = :app_id
                          AND sp.source_id = ANY(:src_ids)
                          AND sp.source_version_id = ANY(:sv_ids)
                          AND sp.source_id = :source_id
                          AND sp.source_version_id = :source_version_id
                          AND sp.passage_index = :passage_index
                          AND s.status = 'active'
                          AND s.is_withdrawn IS FALSE
                          AND sv.version = s.current_version
                          AND sv.processing_state = 'chunked'
                        LIMIT 1
                        """
                    ),
                    {
                        "ws_id": scope.workspace_id,
                        "job_id": scope.job_id,
                        "app_id": candidate.application_id,
                        "src_ids": list(scope.source_ids),
                        "sv_ids": list(scope.source_version_ids),
                        "source_id": candidate.source_id,
                        "source_version_id": candidate.source_version_id,
                        "passage_index": neighbor_index,
                    },
                ).all()
                corpus.extend(
                    _row_to_scored(row, rank=1, scope=scope)
                    for row in rows
                )

    selected = select_diverse_top_k(
        deduped,
        scope=scope,
        budget_per_app=budget_per_app,
        corpus_passages=corpus,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    budgets = {str(app_id): min(6, int(budget_per_app)) for app_id in scope.application_ids}
    return ShadowRetrievalTrace(
        trace_id=trace_id or f"b04-shadow-{uuid.uuid4().hex[:12]}",
        workspace_id=scope.workspace_id,
        job_id=scope.job_id,
        application_budgets=budgets,
        selected_by_application={key: tuple(items) for key, items in selected.items()},
        lexical_count=len(lex_hits),
        vector_count=len(vec_hits),
        duration_ms=round(elapsed_ms, 3),
        estimated_cost_usd=0.0 if embedding_client.model_name.startswith("fake-") else 0.00002,
        embedding_model=embedding_client.model_name,
        index_version=index_version,
    )


__all__ = [
    "deduplicate_overlapping_spans",
    "has_date_boundary_cue",
    "has_negation_cue",
    "hybrid_retrieve_scoped",
    "hybrid_retrieve_postgres_scoped",
    "reciprocal_rank_fusion",
    "select_diverse_top_k",
]
