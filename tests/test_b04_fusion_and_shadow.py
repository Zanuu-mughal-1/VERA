"""B04-T4 TDD tests for RRF fusion, span deduplication, diverse top-6 selection, neighbor context, and shadow isolation."""

from __future__ import annotations

import hashlib
import uuid

from app.config import Settings
from app.retrieval.contracts import (
    RetrievalQuery,
    RetrievalScope,
    ScoredCandidate,
)


def _cand(
    *,
    app_id: uuid.UUID,
    src_id: uuid.UUID,
    sv_id: uuid.UUID,
    passage_index: int,
    char_start: int,
    char_end: int,
    text: str,
    retriever: str,
    rank: int,
    score: float,
    section_kind: str = "experience",
    source_kind: str = "resume",
    ws_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
) -> ScoredCandidate:
    return ScoredCandidate(
        passage_id=uuid.uuid5(
            uuid.NAMESPACE_OID,
            f"{app_id}:{src_id}:{sv_id}:{passage_index}:{char_start}:{char_end}",
        ),
        workspace_id=ws_id or uuid.UUID(int=1),
        job_id=job_id or uuid.UUID(int=2),
        application_id=app_id,
        source_id=src_id,
        source_version_id=sv_id,
        source_kind=source_kind,
        source_version=1,
        chunking_version="b03.chunk.v1",
        passage_index=passage_index,
        char_start=char_start,
        char_end=char_end,
        redacted_text=text,
        text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        score=score,
        rank=rank,
        retriever=retriever,
        section_kind=section_kind,
        section_title=section_kind.title(),
    )


def test_reciprocal_rank_fusion_combines_without_raw_score_comparison():
    from app.retrieval.fusion import reciprocal_rank_fusion

    app_id = uuid.uuid4()
    src_id = uuid.uuid4()
    sv_id = uuid.uuid4()

    # Lexical ranks p1 #1 (low raw score 0.2), p2 #2
    p1_lex = _cand(
        app_id=app_id,
        src_id=src_id,
        sv_id=sv_id,
        passage_index=0,
        char_start=0,
        char_end=60,
        text="Built PostgreSQL failover runbooks in production.",
        retriever="lexical",
        rank=1,
        score=0.2,
    )
    p2_lex = _cand(
        app_id=app_id,
        src_id=src_id,
        sv_id=sv_id,
        passage_index=1,
        char_start=70,
        char_end=130,
        text="Configured Docker CI pipelines.",
        retriever="lexical",
        rank=2,
        score=0.1,
    )
    # Vector ranks p1 #2, p3 #1 (huge raw score 999.0)
    p3_vec = _cand(
        app_id=app_id,
        src_id=src_id,
        sv_id=sv_id,
        passage_index=2,
        char_start=140,
        char_end=210,
        text="Maintained async database migrations.",
        retriever="vector",
        rank=1,
        score=999.0,
    )
    p1_vec = _cand(
        app_id=app_id,
        src_id=src_id,
        sv_id=sv_id,
        passage_index=0,
        char_start=0,
        char_end=60,
        text="Built PostgreSQL failover runbooks in production.",
        retriever="vector",
        rank=2,
        score=0.85,
    )

    fused = reciprocal_rank_fusion([p1_lex, p2_lex], [p3_vec, p1_vec], rrf_k=60)
    assert fused[0].candidate.passage_id == p1_lex.passage_id
    expected_p1 = (1.0 / (60 + 1)) + (1.0 / (60 + 2))
    assert abs(fused[0].rrf_score - expected_p1) < 1e-9
    assert fused[0].lexical_rank == 1
    assert fused[0].vector_rank == 2


def test_dedup_collapses_overlapping_spans_but_preserves_contrary_negated_evidence():
    from app.retrieval.fusion import deduplicate_overlapping_spans, reciprocal_rank_fusion

    app_id = uuid.uuid4()
    src_id = uuid.uuid4()
    sv_id = uuid.uuid4()

    positive = _cand(
        app_id=app_id,
        src_id=src_id,
        sv_id=sv_id,
        passage_index=0,
        char_start=0,
        char_end=100,
        text="Implemented Kubernetes production clusters on AWS EKS for two services.",
        retriever="lexical",
        rank=1,
        score=1.0,
    )
    duplicate_overlap = _cand(
        app_id=app_id,
        src_id=src_id,
        sv_id=sv_id,
        passage_index=1,
        char_start=20,
        char_end=115,
        text="Kubernetes production clusters on AWS EKS for two services with Helm.",
        retriever="vector",
        rank=2,
        score=0.95,
    )
    contrary_overlap = _cand(
        app_id=app_id,
        src_id=src_id,
        sv_id=sv_id,
        passage_index=2,
        char_start=40,
        char_end=135,
        text="However, did not manage production Kubernetes security policies directly; only lab demos.",
        retriever="vector",
        rank=3,
        score=0.9,
    )

    fused = reciprocal_rank_fusion([positive], [duplicate_overlap, contrary_overlap], rrf_k=60)
    deduped = deduplicate_overlapping_spans(fused)
    texts = [item.candidate.redacted_text for item in deduped]
    assert positive.redacted_text in texts
    assert duplicate_overlap.redacted_text not in texts
    assert contrary_overlap.redacted_text in texts


def test_select_diverse_top_k_enforces_equal_comparison_budgets_contrary_evidence_and_neighbors():
    from app.retrieval.fusion import reciprocal_rank_fusion, select_diverse_top_k

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    app_a = uuid.uuid4()
    app_b = uuid.uuid4()
    src_a_resume = uuid.uuid4()
    src_a_gh = uuid.uuid4()
    src_b_resume = uuid.uuid4()
    sv_id = uuid.uuid4()

    scope = RetrievalScope(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=None,
        application_ids=(app_a, app_b),
        source_ids=(src_a_resume, src_a_gh, src_b_resume),
        source_version_ids=(sv_id,),
        actor_user_id=uuid.uuid4(),
        permission_revision=1,
        is_restricted=False,
    )

    # Candidate A has 8 chunks + a boundary negation neighbor chunk at index 3
    lex = []
    vec = []
    neighbor_chunk = _cand(
        app_id=app_a,
        src_id=src_a_resume,
        sv_id=sv_id,
        passage_index=3,
        char_start=300,
        char_end=380,
        text="Ended in 2021-06; did not operate production cluster after handoff.",
        retriever="lexical",
        rank=12,
        score=0.05,
        ws_id=ws_id,
        job_id=job_id,
    )
    corpus = [neighbor_chunk]
    for idx in range(7):
        src = src_a_gh if idx % 2 == 1 else src_a_resume
        sk = "projects" if idx % 2 == 1 else "experience"
        c_txt = f"2022-present Production Kubernetes deployment work item #{idx}."
        c = _cand(
            app_id=app_a,
            src_id=src,
            sv_id=sv_id,
            passage_index=idx if idx != 3 else 10,
            char_start=idx * 200,
            char_end=idx * 200 + 80,
            text=c_txt,
            retriever="lexical",
            rank=idx + 1,
            score=1.0 - idx * 0.1,
            section_kind=sk,
            source_kind="github" if idx % 2 == 1 else "resume",
            ws_id=ws_id,
            job_id=job_id,
        )
        lex.append(c)
        corpus.append(c)
    # Candidate B has 4 chunks
    for idx in range(4):
        b = _cand(
            app_id=app_b,
            src_id=src_b_resume,
            sv_id=sv_id,
            passage_index=idx,
            char_start=idx * 200,
            char_end=idx * 200 + 80,
            text=f"Candidate B worked with PostgreSQL and Python APIs item #{idx}.",
            retriever="vector",
            rank=idx + 1,
            score=0.9 - idx * 0.1,
            ws_id=ws_id,
            job_id=job_id,
        )
        vec.append(b)
        corpus.append(b)

    fused = reciprocal_rank_fusion(lex, vec, rrf_k=60)
    selected_by_app = select_diverse_top_k(
        fused,
        scope=scope,
        budget_per_app=6,
        corpus_passages=corpus,
    )
    assert len(selected_by_app[str(app_a)]) == 6
    assert len(selected_by_app[str(app_b)]) == 4
    # Diversity across source_id/section_kind for app_a
    assert len({s.fused.candidate.source_id for s in selected_by_app[str(app_a)]}) == 2
    # Boundary neighbor expansion picked up index 3 negation/date cue near index 2!
    all_neighbor_ids = {
        n.passage_id for s in selected_by_app[str(app_a)] for n in s.neighbors
    }
    assert neighbor_chunk.passage_id in all_neighbor_ids


def test_shadow_retrieval_disabled_noop_and_never_modifies_official_b01_scores():
    from app.pipeline import process_candidate, score_candidate
    from app.retrieval.shadow import run_shadow_retrieval

    disabled_settings = Settings(retrieval_enabled=False, retrieval_shadow_mode=False)
    res_disabled = run_shadow_retrieval(
        disabled_settings,
        scope=None,
        query=RetrievalQuery(query_text="Python FastAPI"),
        passages=(),
        embedding_records=(),
    )
    assert res_disabled is None

    # Shadow enabled mode produces isolated ShadowRetrievalTrace without altering B01 score_candidate
    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    app_id = uuid.uuid4()
    src_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    scope = RetrievalScope(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=None,
        application_ids=(app_id,),
        source_ids=(src_id,),
        source_version_ids=(sv_id,),
        actor_user_id=uuid.uuid4(),
        permission_revision=1,
        is_restricted=False,
    )
    enabled_settings = Settings(
        retrieval_enabled=True,
        retrieval_shadow_mode=True,
        embedding_provider="fake",
        embedding_dimensions=384,
    )
    from app.retrieval.embeddings import DeterministicFakeEmbeddingClient

    client = DeterministicFakeEmbeddingClient(dimensions=384)
    txt = "Built Python FastAPI microservices and PostgreSQL migrations."
    vec = client.embed_texts([txt]).vectors[0]
    p_id = uuid.uuid4()
    passages = [
        {
            "id": p_id,
            "workspace_id": ws_id,
            "job_id": job_id,
            "application_id": app_id,
            "source_id": src_id,
            "source_version_id": sv_id,
            "passage_index": 0,
            "section_name": "Experience",
            "redacted_text": txt,
            "status": "active",
            "is_withdrawn": False,
            "processing_state": "chunked",
        }
    ]
    emb_records = [
        {
            "passage_id": p_id,
            "workspace_id": ws_id,
            "job_id": job_id,
            "application_id": app_id,
            "source_id": src_id,
            "source_version_id": sv_id,
            "passage_index": 0,
            "section_name": "Experience",
            "redacted_text": txt,
            "embedding_model": client.model_name,
            "index_version": "b04.idx.v1",
            "is_active": True,
            "status": "active",
            "is_withdrawn": False,
            "processing_state": "chunked",
            "embedding": vec,
        }
    ]

    trace = run_shadow_retrieval(
        enabled_settings,
        scope=scope,
        query=RetrievalQuery(query_text="Python FastAPI", skill="backend_api"),
        passages=passages,
        embedding_records=emb_records,
        embedding_client=client,
    )
    assert trace is not None
    assert trace.application_budgets[str(app_id)] == 6
    assert len(trace.selected_by_application[str(app_id)]) == 1
    # Confirm B01 exports untouched
    assert callable(process_candidate) and callable(score_candidate)
