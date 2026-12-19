"""B04-T1 tests for retrieval feature flags, typed contracts, and deterministic fake embedding client."""

from __future__ import annotations

import math
import uuid

import pytest


def test_b04_settings_defaults_disabled_and_isolated():
    from app.config import Settings, get_settings, scoped_settings

    s = Settings()
    assert s.retrieval_enabled is False
    assert s.retrieval_shadow_mode is False
    assert s.embedding_provider == "fake"
    assert s.embedding_model == "fake-b04-384"
    assert s.embedding_dimensions == 384
    assert s.retrieval_rrf_k == 60
    assert s.retrieval_lexical_k == 12
    assert s.retrieval_vector_k == 12
    assert s.retrieval_budget_per_app == 6

    base = get_settings(refresh=True)
    assert base.retrieval_enabled is False
    assert base.retrieval_shadow_mode is False

    with scoped_settings(base=base) as scoped:
        scoped.retrieval_enabled = True
        scoped.retrieval_shadow_mode = True
        assert get_settings().retrieval_enabled is True
        assert get_settings().retrieval_shadow_mode is True

    assert get_settings().retrieval_enabled is False
    assert get_settings().retrieval_shadow_mode is False


def test_b04_settings_env_overrides_and_clamps(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("VERA_RETRIEVAL_ENABLED", "true")
    monkeypatch.setenv("VERA_RETRIEVAL_SHADOW_MODE", "true")
    monkeypatch.setenv("VERA_EMBEDDING_PROVIDER", "openai")
    monkeypatch.setenv("VERA_EMBEDDING_MODEL", "text-embedding-3-small")
    monkeypatch.setenv("VERA_EMBEDDING_DIMENSIONS", "384")
    monkeypatch.setenv("VERA_RETRIEVAL_RRF_K", "0")
    monkeypatch.setenv("VERA_RETRIEVAL_LEXICAL_K", "-5")
    monkeypatch.setenv("VERA_RETRIEVAL_VECTOR_K", "20")
    monkeypatch.setenv("VERA_RETRIEVAL_BUDGET_PER_APP", "0")

    s = Settings()
    assert s.retrieval_enabled is True
    assert s.retrieval_shadow_mode is True
    assert s.embedding_provider == "openai"
    assert s.embedding_model == "text-embedding-3-small"
    assert s.embedding_dimensions == 384
    assert s.retrieval_rrf_k >= 1
    assert s.retrieval_lexical_k >= 1
    assert s.retrieval_vector_k == 20
    assert s.retrieval_budget_per_app >= 1


def test_b04_contracts_and_deterministic_fake_embedding_client():
    from app.config import Settings
    from app.retrieval.contracts import (
        FusedCandidate,
        RetrievalQuery,
        RetrievalScope,
        ScoredCandidate,
        SelectedPassage,
        ShadowRetrievalTrace,
    )
    from app.retrieval.embeddings import (
        DeterministicFakeEmbeddingClient,
        EmbeddingProviderError,
        cosine_similarity,
        get_embedding_client,
    )

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    app_id = uuid.uuid4()
    src_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    pas_id = uuid.uuid4()

    scope = RetrievalScope(
        workspace_id=ws_id,
        job_id=job_id,
        job_version_id=uuid.uuid4(),
        application_ids=(app_id,),
        source_ids=(src_id,),
        source_version_ids=(sv_id,),
        actor_user_id=uuid.uuid4(),
        permission_revision=1,
    )
    q = RetrievalQuery(
        query_text="Who operated a Kafka consumer in production?",
        requirement_id="req_kafka",
        skill="Kafka",
        aliases=("kafka consumer", "event streaming"),
    )
    sc = ScoredCandidate(
        passage_id=pas_id,
        workspace_id=ws_id,
        job_id=job_id,
        application_id=app_id,
        source_id=src_id,
        source_version_id=sv_id,
        source_kind="resume",
        source_version=1,
        chunking_version="b03.chunk.v1",
        passage_index=0,
        char_start=0,
        char_end=48,
        redacted_text="Operated a Kafka consumer in production replay.",
        text_sha256="a" * 64,
        score=0.9,
        rank=1,
        retriever="lexical",
    )
    fused = FusedCandidate(candidate=sc, rrf_score=1.0 / 61.0, lexical_rank=1, vector_rank=None)
    selected = SelectedPassage(fused=fused, neighbors=())
    trace = ShadowRetrievalTrace(
        trace_id="tr_test",
        workspace_id=ws_id,
        job_id=job_id,
        application_budgets={str(app_id): 6},
        selected_by_application={str(app_id): (selected,)},
        lexical_count=1,
        vector_count=0,
        duration_ms=1.5,
        estimated_cost_usd=0.0,
    )
    assert scope.application_ids == (app_id,)
    assert q.expanded_terms()
    assert trace.lexical_count == 1

    client = DeterministicFakeEmbeddingClient(dimensions=384, model_name="fake-b04-384")
    res1 = client.embed_texts(["Operated a Kafka consumer in production."])
    res2 = client.embed_texts(["Operated a Kafka consumer in production."])
    assert res1.vectors == res2.vectors
    assert len(res1.vectors[0]) == 384
    norm = math.sqrt(sum(v * v for v in res1.vectors[0]))
    assert abs(norm - 1.0) < 1e-5
    assert res1.estimated_cost_usd == 0.0

    q_vec = client.embed_query("Kafka consumer production")
    related_vec = client.embed_texts(["Built and operated Kafka consumer groups in production"]).vectors[0]
    unrelated_vec = client.embed_texts(["Watercolor landscape painting and ceramics studio"]).vectors[0]
    assert cosine_similarity(q_vec, related_vec) > cosine_similarity(q_vec, unrelated_vec)

    with pytest.raises(ValueError):
        client.embed_texts([])
    with pytest.raises(ValueError):
        client.embed_texts(["   "])

    # Factory respects provider config and fails closed on missing OpenAI key
    fake_client = get_embedding_client(Settings())
    assert isinstance(fake_client, DeterministicFakeEmbeddingClient)

    openai_settings = Settings(embedding_provider="openai", openai_api_key="")
    with pytest.raises(EmbeddingProviderError):
        get_embedding_client(openai_settings)
