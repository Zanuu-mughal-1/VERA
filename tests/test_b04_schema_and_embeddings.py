"""B04-T2 tests for DBA pgvector bootstrap SQL, B04Base schema, 0004 SQL generation, and embedding repository."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SQL_PGVECTOR_DBA = ROOT / "scripts" / "dba_bootstrap_b04_pgvector.sql"
MIGRATION_0004 = ROOT / "alembic" / "versions" / "0004_b04_retrieval.py"
MIGRATION_0005 = ROOT / "alembic" / "versions" / "0005_b04_relationship_integrity.py"


def _strip_sql_comments(sql_text: str) -> str:
    no_block = re.sub(r"/\*.*?\*/", "", sql_text, flags=re.DOTALL)
    return re.sub(r"--[^\r\n]*", "", no_block)


def test_dba_pgvector_bootstrap_script_contract():
    assert SQL_PGVECTOR_DBA.exists(), "Missing scripts/dba_bootstrap_b04_pgvector.sql"
    clean = _strip_sql_comments(SQL_PGVECTOR_DBA.read_text(encoding="utf-8"))
    stripped = clean.strip()
    assert stripped.startswith("BEGIN;")
    assert stripped.endswith("COMMIT;")
    assert "current_setting('is_superuser') <> 'on'" in clean
    assert "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public" in clean
    assert "WITH SCHEMA extensions" not in clean
    assert not re.search(r"\bPASSWORD\s+'", clean, flags=re.IGNORECASE)


def test_b04_metadata_preserves_b02_and_b03_tables():
    from app.db.models import Base as B02Base
    from app.storage.models import B03Base, B04Base

    assert len(B02Base.metadata.tables) == 15
    assert len(B03Base.metadata.tables) == 4
    assert set(B04Base.metadata.tables.keys()) == {"public.passage_embeddings"}

    tbl = B04Base.metadata.tables["public.passage_embeddings"]
    cols = {c.name.lower() for c in tbl.columns}
    assert {"workspace_id", "job_id", "source_id", "source_version_id", "application_id", "passage_id"} <= cols
    assert {"embedding_model", "embedding_dimensions", "preprocessing_version", "index_version", "is_active"} <= cols
    for banned in ("raw_resume", "raw_text", "redacted_text", "email", "phone", "raw_contact"):
        assert banned not in cols

    source = B03Base.metadata.tables["public.sources"]
    source_version = B03Base.metadata.tables["public.source_versions"]
    passage = B03Base.metadata.tables["public.source_passages"]
    assert "uq_sources_ws_job_id_app" in {c.name for c in source.constraints}
    assert "fk_source_versions_ws_job_src_app" in {c.name for c in source_version.constraints}
    assert "uq_source_versions_ws_job_id_src_app" in {c.name for c in source_version.constraints}
    assert "fk_source_passages_ws_job_sv_src_app" in {c.name for c in passage.constraints}
    assert "uq_source_passages_ws_job_id_src_sv_app" in {c.name for c in passage.constraints}
    assert "fk_passage_embeddings_ws_job_passage" in {c.name for c in tbl.constraints}


def test_alembic_0004_offline_upgrade_and_downgrade_sql(capsys):
    from alembic import command
    from alembic.config import Config

    assert MIGRATION_0004.exists()
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+psycopg://vera_migrator:offline@localhost:5432/vera_dev",
    )
    command.upgrade(cfg, "0003_b03_data_foundation:0004_b04_retrieval", sql=True)
    up_sql = capsys.readouterr().out
    assert "ADD COLUMN tsv tsvector GENERATED ALWAYS AS" in up_sql
    assert "COALESCE(section_title, '')" in up_sql
    assert "pg_catalog.coalesce" not in up_sql.lower()
    assert "section_name" not in up_sql
    assert "ix_source_passages_tsv" in up_sql
    assert "CREATE TABLE public.passage_embeddings" in up_sql
    assert "public.vector(384)" in up_sql
    assert "public.vector_cosine_ops" in up_sql
    assert "extensions.vector" not in up_sql
    assert "ix_passage_embeddings_hnsw_cosine" in up_sql
    assert "FORCE ROW LEVEL SECURITY" in up_sql
    assert "DELETE FROM public.passage_embeddings" in up_sql
    assert "pe_app_select" in up_sql

    command.downgrade(cfg, "0004_b04_retrieval:0003_b03_data_foundation", sql=True)
    down_sql = capsys.readouterr().out
    assert "DROP TABLE public.passage_embeddings" in down_sql
    assert "DROP INDEX" in down_sql
    assert "DROP COLUMN tsv" in down_sql


def test_alembic_0005_relationship_integrity_offline_upgrade_and_downgrade_sql(capsys):
    from alembic import command
    from alembic.config import Config

    assert MIGRATION_0005.exists()
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+psycopg://vera_migrator:offline@localhost:5432/vera_test",
    )
    command.upgrade(cfg, "0004_b04_retrieval:0005_b04_relationship_integrity", sql=True)
    up_sql = capsys.readouterr().out
    assert "0005 preflight found source_versions inconsistent with sources" in up_sql
    assert "uq_sources_ws_job_id_app" in up_sql
    assert "fk_source_versions_ws_job_src_app" in up_sql
    assert "fk_source_passages_ws_job_sv_src_app" in up_sql
    assert "uq_source_passages_ws_job_id_src_sv_app" in up_sql
    assert "ON DELETE CASCADE" in up_sql

    command.downgrade(cfg, "0005_b04_relationship_integrity:0004_b04_retrieval", sql=True)
    down_sql = capsys.readouterr().out
    assert "DROP CONSTRAINT fk_passage_embeddings_ws_job_passage" in down_sql
    assert "DROP CONSTRAINT fk_source_passages_ws_job_sv_src_app" in down_sql
    assert "DROP CONSTRAINT fk_source_versions_ws_job_src_app" in down_sql
    assert "ADD CONSTRAINT fk_passage_embeddings_ws_job_passage" in down_sql


def test_embedding_repository_enforces_redacted_only_and_atomic_publish(monkeypatch):
    from app.retrieval.embeddings import DeterministicFakeEmbeddingClient
    from app.storage.embeddings import (
        UnredactedEmbeddingError,
        assert_safe_redacted_passage_text,
        format_pgvector_literal,
        index_application_passages,
    )

    with pytest.raises(UnredactedEmbeddingError):
        assert_safe_redacted_passage_text("Reach me at candidate@example.com for details")
    with pytest.raises(UnredactedEmbeddingError):
        assert_safe_redacted_passage_text("mailto:secret@example.com")
    assert_safe_redacted_passage_text("[REDACTED] operated Kafka consumers at [EMAIL].")

    lit = format_pgvector_literal([0.1, -0.2, 0.3], expected_dim=3)
    assert lit == "[0.1,-0.2,0.3]"

    ws_id = uuid.uuid4()
    job_id = uuid.uuid4()
    app_id = uuid.uuid4()
    src_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    pas_id = uuid.uuid4()
    pas_id_2 = uuid.uuid4()
    pas_txt = "Operated Kafka consumers with dead-letter recovery in production."
    pas_sha = hashlib.sha256(pas_txt.encode("utf-8")).hexdigest()
    pas_txt_2 = "Maintained Kafka monitoring and alerting for production consumers."
    pas_sha_2 = hashlib.sha256(pas_txt_2.encode("utf-8")).hexdigest()

    class _FakeRes:
        def __init__(self, rows=None):
            self._rows = list(rows or [])

        def all(self):
            return list(self._rows)

    class _FakeConn:
        def __init__(self):
            self.rows = {}
            self.queries = []
            self.insert_count = 0
            self.fail_insert_at = None
            self.fail_activation = False

        @contextmanager
        def begin_nested(self):
            snapshot = deepcopy(self.rows)
            try:
                yield
            except Exception:
                self.rows = snapshot
                raise

        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            p = dict(params or {})
            self.queries.append((sql, p))
            if "pg_advisory_xact_lock" in sql:
                return _FakeRes([])
            if sql.startswith("SELECT sp.id") and "FROM public.source_passages sp" in sql and "JOIN public.sources s" in sql:
                return _FakeRes(
                    [
                        (
                            pas_id,
                            job_id,
                            src_id,
                            sv_id,
                            pas_txt,
                            pas_sha,
                            "b03.extract.v1",
                            "b03.redact.v1",
                            "b03.chunk.v1",
                        ),
                        (
                            pas_id_2,
                            job_id,
                            src_id,
                            sv_id,
                            pas_txt_2,
                            pas_sha_2,
                            "b03.extract.v1",
                            "b03.redact.v1",
                            "b03.chunk.v1",
                        ),
                    ]
                )
            if sql.startswith("INSERT INTO public.passage_embeddings"):
                self.insert_count += 1
                key = (p["ws_id"], p["pas_id"], p["model"], p["prep_ver"], p["idx_ver"])
                self.rows[key] = {
                    "is_active": False,
                    "emb": p["emb"],
                    "passage_id": p["pas_id"],
                    "prep_ver": p["prep_ver"],
                }
                if self.insert_count == self.fail_insert_at:
                    raise RuntimeError("database insert failed")
                return _FakeRes()
            if sql.startswith("UPDATE public.passage_embeddings SET is_active = false"):
                for k, v in self.rows.items():
                    if k[0] == p["ws_id"] and k[2] == p["model"]:
                        v["is_active"] = False
                return _FakeRes()
            if "UPDATE public.passage_embeddings" in sql and "SET is_active = true" in sql:
                for k, v in self.rows.items():
                    if v.get("prep_ver") is not None and v.get("prep_ver") not in {"old.prep", "previous.prep"}:
                        v["is_active"] = True
                if self.fail_activation:
                    raise RuntimeError("database activation failed")
                return _FakeRes()
            raise AssertionError(f"Unexpected SQL: {sql}")

    conn = _FakeConn()
    client = DeterministicFakeEmbeddingClient(dimensions=384, model_name="fake-b04-384")
    old_key = (ws_id, uuid.uuid4(), client.model_name, "old.prep", "b04.idx.old")
    conn.rows[old_key] = {"is_active": True, "emb": "old-vector"}
    same_index_old_prep_key = (ws_id, pas_id, client.model_name, "previous.prep", "b04.idx.v1")
    conn.rows[same_index_old_prep_key] = {
        "is_active": True,
        "emb": "stale-vector",
        "passage_id": pas_id,
        "prep_ver": "previous.prep",
    }
    res = index_application_passages(
        conn,
        workspace_id=ws_id,
        application_id=app_id,
        embedding_client=client,
        index_version="b04.idx.v1",
        activate=True,
    )
    assert res.indexed_count == 2
    assert res.activated is True
    assert conn.rows[old_key]["is_active"] is False
    assert conn.rows[same_index_old_prep_key]["is_active"] is False
    active_before_failures = deepcopy(conn.rows)
    assert sum(row["is_active"] for row in conn.rows.values()) == 2

    # If embedding provider fails mid-publish, existing active index remains active (no partial flip)
    class _BoomClient(DeterministicFakeEmbeddingClient):
        def embed_texts(self, texts):
            raise RuntimeError("provider down")

    with pytest.raises(RuntimeError):
        index_application_passages(
            conn,
            workspace_id=ws_id,
            application_id=app_id,
            embedding_client=_BoomClient(dimensions=384),
            index_version="b04.idx.v2",
            activate=True,
        )
    assert conn.rows == active_before_failures

    # A database failure after one insert rolls the savepoint back to the prior index.
    conn.insert_count = 0
    conn.fail_insert_at = 2
    with pytest.raises(RuntimeError, match="database insert failed"):
        index_application_passages(
            conn,
            workspace_id=ws_id,
            application_id=app_id,
            embedding_client=client,
            index_version="b04.idx.v3",
        )
    assert conn.rows == active_before_failures

    # Failure after switching flags also restores the old active state.
    conn.fail_insert_at = None
    conn.fail_activation = True
    with pytest.raises(RuntimeError, match="database activation failed"):
        index_application_passages(
            conn,
            workspace_id=ws_id,
            application_id=app_id,
            embedding_client=client,
            index_version="b04.idx.v4",
        )
    assert conn.rows == active_before_failures


def test_b04_sql_queries_match_actual_b03_columns():
    from app.storage.models import B03Base, B04Base, PgVectorType

    sp_cols = set(B03Base.metadata.tables["public.source_passages"].columns.keys()) | {"tsv"}
    sv_cols = set(B03Base.metadata.tables["public.source_versions"].columns.keys())
    s_cols = set(B03Base.metadata.tables["public.sources"].columns.keys())
    pe_cols = set(B04Base.metadata.tables["public.passage_embeddings"].columns.keys())

    assert PgVectorType(384).get_col_spec() == "public.vector(384)"

    # Guard specifically against previously observed B03 column mismatches
    assert "section_title" in sp_cols and "section_name" not in sp_cols
    assert "text_sha256" in sp_cols and "redacted_text_sha256" not in sp_cols
    assert "version" in sv_cols and "is_current" not in sv_cols
    assert "current_version" in s_cols

    sql_bearing_files = [
        MIGRATION_0004,
        SQL_PGVECTOR_DBA,
        ROOT / "app" / "storage" / "embeddings.py",
        ROOT / "app" / "retrieval" / "scope.py",
        ROOT / "app" / "retrieval" / "lexical.py",
        ROOT / "app" / "retrieval" / "vector.py",
    ]
    alias_map = {"sp": sp_cols, "sv": sv_cols, "s": s_cols, "pe": pe_cols}
    invalid_schema_qual_re = re.compile(r"\bpg_catalog\s*\.\s*(coalesce|nullif|greatest|least)\s*\(", re.I)

    for path in sql_bearing_files:
        src = path.read_text(encoding="utf-8")
        assert not invalid_schema_qual_re.search(src), f"Invalid pg_catalog keyword qualification in {path}"
        assert "extensions.vector" not in src, f"pgvector must live in public, not extensions ({path})"
        assert "sv.is_current" not in src, f"Invalid sv.is_current column in {path}"
        assert "sp.section_name" not in src, f"Invalid sp.section_name column in {path}"
        assert "sp.redacted_text_sha256" not in src, f"Invalid sp.redacted_text_sha256 column in {path}"
        if path == MIGRATION_0004:
            assert "section_name" not in src, "Invalid section_name in 0004_b04_retrieval.py"
            assert "public.vector(384)" in src
            assert "public.vector_cosine_ops" in src
            assert re.search(r"pg_catalog\.to_tsvector\(\s*'english'", src), "Generated tsv column must use immutable explicit 'english' regconfig"

        # Validate SQL-aliased column references (sp.<col>, sv.<col>, s.<col>, pe.<col>) inside triple-quoted SQL blocks
        for sql_block in re.findall(r'"""(.*?)"""', src, flags=re.DOTALL):
            if not any(kw in sql_block for kw in ("SELECT ", "ALTER TABLE ", "CREATE TABLE ", "DELETE FROM ", "UPDATE ")):
                continue
            for alias, col in re.findall(r"\b(sp|sv|s|pe)\.([a-z_][a-z0-9_]*)\b", sql_block):
                if col == "tsv" and path == MIGRATION_0004:
                    continue
                assert col in alias_map[alias], f"Unknown column {alias}.{col} in {path.name}"
