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
