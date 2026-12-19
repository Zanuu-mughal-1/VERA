"""Held-out Recall@6 evaluation harness for VERA B04 (`T03`, `app/retrieval/eval.py`)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Union

from app.retrieval.contracts import EmbeddingClient, RetrievalQuery, RetrievalScope
from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
from app.retrieval.fusion import (
    deduplicate_overlapping_spans,
    has_negation_cue,
    hybrid_retrieve_scoped,
    reciprocal_rank_fusion,
    select_diverse_top_k,
)
from app.retrieval.lexical import search_lexical_memory


@dataclass(frozen=True)
class EvalRecallReport:
    dataset_version: str
    lexical_recovered: int
    lexical_total: int
    lexical_recall_at_6: float
    hybrid_recovered: int
    hybrid_total: int
    hybrid_recall_at_6: float
    per_source_kind: dict[str, dict[str, int]]
    contrary_preserved_count: int
    contrary_total: int
    unsupported_total: int
    unsupported_nonempty_lexical: int
    unsupported_nonempty_hybrid: int
    unsupported_high_confidence_hybrid: int


def evaluate_recall_at_6(
    dataset: Union[str, Path, Mapping[str, Any]],
    *,
    embedding_client: Optional[EmbeddingClient] = None,
) -> EvalRecallReport:
    """Run held-out Recall@6 evaluation comparing lexical-only vs scoped RRF hybrid retrieval."""

    if isinstance(dataset, (str, Path)):
        payload = json.loads(Path(dataset).read_text(encoding="utf-8"))
    else:
        payload = dict(dataset)

    client = embedding_client or DeterministicFakeEmbeddingClient(dimensions=384)
    ws_id = uuid.UUID("aaaaaaaa-0000-0000-0000-000000000001")
    job_id = uuid.UUID("bbbbbbbb-0000-0000-0000-000000000001")
    uid = uuid.UUID("cccccccc-0000-0000-0000-000000000001")

    lex_rec = 0
    lex_tot = 0
    hyb_rec = 0
    hyb_tot = 0
    contrary_ok = 0
    contrary_tot = 0
    unsup_tot = 0
    unsup_lex = 0
    unsup_hyb = 0
    unsup_hyb_high = 0
    per_source: dict[str, dict[str, int]] = {}

    for idx, case in enumerate(payload.get("cases", [])):
        app_id = uuid.uuid5(uuid.NAMESPACE_OID, f"eval-app-{idx}-{case['case_id']}")
        sv_map: dict[str, uuid.UUID] = {}
        passages: list[dict[str, Any]] = []
        emb_records: list[dict[str, Any]] = []
        expected_ids = {uuid.UUID(pid) for pid in case.get("expected_passage_ids", [])}
        kind_by_pid: dict[uuid.UUID, str] = {}

        src_ids: list[uuid.UUID] = []
        texts = [str(p["redacted_text"]) for p in case["passages"]]
        vecs = client.embed_texts(texts).vectors if texts else ()

        for p_raw, vec in zip(case["passages"], vecs):
            pid = uuid.UUID(p_raw["passage_id"])
            sid = uuid.UUID(p_raw["source_id"])
            if str(sid) not in sv_map:
                sv_map[str(sid)] = uuid.uuid5(uuid.NAMESPACE_OID, f"sv-{sid}")
                src_ids.append(sid)
            sv_id = sv_map[str(sid)]
            kind = str(p_raw.get("source_kind", "resume"))
            kind_by_pid[pid] = kind

            rec = {
                "id": pid,
                "passage_id": pid,
                "workspace_id": ws_id,
                "job_id": job_id,
                "application_id": app_id,
                "source_id": sid,
                "source_version_id": sv_id,
                "source_kind": kind,
                "passage_index": int(p_raw["passage_index"]),
                "char_start": int(p_raw["char_start"]),
                "char_end": int(p_raw["char_end"]),
                "page_number": p_raw.get("page_number"),
                "section_kind": p_raw.get("section_kind", "experience"),
                "section_name": p_raw.get("section_name", "Experience"),
                "redacted_text": p_raw["redacted_text"],
                "embedding_model": client.model_name,
                "index_version": "b04.idx.v1",
                "is_active": True,
                "status": "active",
                "is_withdrawn": False,
                "processing_state": "chunked",
                "embedding": vec,
            }
            passages.append(rec)
            emb_records.append(rec)

        scope = RetrievalScope(
            workspace_id=ws_id,
            job_id=job_id,
            job_version_id=None,
            application_ids=(app_id,),
            source_ids=tuple(src_ids),
            source_version_ids=tuple(sv_map.values()),
            actor_user_id=uid,
            permission_revision=1,
            is_restricted=False,
        )
        q_raw = case["query"]
        query = RetrievalQuery(
            query_text=q_raw["query_text"],
            skill=q_raw.get("skill"),
            aliases=tuple(q_raw.get("aliases", [])),
        )

        # Lexical-only top-6
        lex_hits = search_lexical_memory(passages, scope=scope, query=query, top_k=12)
        lex_fused = deduplicate_overlapping_spans(reciprocal_rank_fusion(lex_hits, [], rrf_k=60))
        lex_sel = select_diverse_top_k(lex_fused, scope=scope, budget_per_app=6, corpus_passages=passages)[str(app_id)]
        lex_pids = {s.fused.candidate.passage_id for s in lex_sel}

        # Hybrid (lexical + pgvector cosine + RRF + dedup + diverse top-6)
        trace = hybrid_retrieve_scoped(
            scope=scope,
            query=query,
            passages=passages,
            embedding_records=emb_records,
            embedding_client=client,
            rrf_k=60,
            lexical_top_k=12,
            vector_top_k=12,
            budget_per_app=6,
        )
        hyb_sel = trace.selected_by_application[str(app_id)]
        hyb_pids = {s.fused.candidate.passage_id for s in hyb_sel}

        if case.get("unsupported"):
            unsup_tot += 1
            if lex_pids:
                unsup_lex += 1
            if hyb_pids:
                unsup_hyb += 1
            if any((s.fused.vector_score or 0.0) >= 0.25 for s in hyb_sel):
                unsup_hyb_high += 1
            continue

        for exp_pid in expected_ids:
            kind = kind_by_pid.get(exp_pid, "resume")
            bucket = per_source.setdefault(
                kind, {"lexical_recovered": 0, "hybrid_recovered": 0, "total": 0}
            )
            bucket["total"] += 1
            lex_tot += 1
            hyb_tot += 1
            if exp_pid in lex_pids:
                lex_rec += 1
                bucket["lexical_recovered"] += 1
            if exp_pid in hyb_pids:
                hyb_rec += 1
                bucket["hybrid_recovered"] += 1

        if case.get("require_contrary_preserved"):
            contrary_tot += 1
            if any(has_negation_cue(s.fused.candidate.redacted_text) or s.contains_negation for s in hyb_sel):
                contrary_ok += 1

    return EvalRecallReport(
        dataset_version=str(payload.get("dataset_version", "b04.eval.v1")),
        lexical_recovered=lex_rec,
        lexical_total=lex_tot,
        lexical_recall_at_6=round(lex_rec / lex_tot, 4) if lex_tot else 0.0,
        hybrid_recovered=hyb_rec,
        hybrid_total=hyb_tot,
        hybrid_recall_at_6=round(hyb_rec / hyb_tot, 4) if hyb_tot else 0.0,
        per_source_kind=per_source,
        contrary_preserved_count=contrary_ok,
        contrary_total=contrary_tot,
        unsupported_total=unsup_tot,
        unsupported_nonempty_lexical=unsup_lex,
        unsupported_nonempty_hybrid=unsup_hyb,
        unsupported_high_confidence_hybrid=unsup_hyb_high,
    )


__all__ = ["EvalRecallReport", "evaluate_recall_at_6"]
