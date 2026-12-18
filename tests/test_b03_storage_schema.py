"""B03-T1 tests for config, restricted object store, B03 metadata, 0003 migration, and PostgreSQL RLS/immutability."""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEST_DB_SUFFIX_RE = re.compile(r"^.*_test$")


def _require_pg_test_urls() -> tuple[str, str]:
    admin_url = (os.environ.get("TEST_DATABASE_ADMIN_URL") or "").strip()
    app_url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not admin_url or not app_url:
        pytest.skip("TEST_DATABASE_ADMIN_URL and TEST_DATABASE_URL are required for live @pytest.mark.pg tests")
    from urllib.parse import urlparse

    for label, u in (("TEST_DATABASE_ADMIN_URL", admin_url), ("TEST_DATABASE_URL", app_url)):
        db_name = urlparse(u).path.lstrip("/")
        if not TEST_DB_SUFFIX_RE.match(db_name):
            pytest.fail(f"Refusing @pytest.mark.pg test against non-_test DB {label}={db_name!r}", pytrace=False)
    return admin_url, app_url


def test_b03_config_source_storage_root(monkeypatch, tmp_path):
    from app.config import Settings, get_settings

    assert Settings().source_storage_root == ""
    monkeypatch.setenv("VERA_SOURCE_STORAGE_ROOT", str(tmp_path / "sources"))
    assert Settings().source_storage_root == str(tmp_path / "sources")
    get_settings(refresh=True)

    from app.storage.object_store import SourceStorageError, get_source_storage_root

    assert get_source_storage_root().name == "sources"

    with pytest.raises(SourceStorageError):
        get_source_storage_root(ROOT / "frontend" / "static")


def test_b03_metadata_preserves_b02_15_tables_and_enforces_fks_and_zero_pii():
    from app.db.models import Base as B02Base
    from app.storage.models import B03Base

    assert len(B02Base.metadata.tables) == 15
    expected_b03 = {
        "public.sources",
        "public.source_versions",
        "public.source_passages",
        "public.source_purge_tasks",
    }
    assert set(B03Base.metadata.tables.keys()) == expected_b03

    banned_columns = {
        "raw_resume",
        "resume_bytes",
        "resume_text",
        "raw_text",
        "name",
        "email",
        "phone",
        "location",
        "candidate_name",
        "full_name",
        "display_name",
        "contact_name",
        "address",
        "raw_contact",
        "embedding",
        "vector",
    }
    for tbl_name, tbl in B03Base.metadata.tables.items():
        col_names = {c.name.lower() for c in tbl.columns}
        overlap = col_names & banned_columns
        assert not overlap, f"Disallowed PII/vector column(s) in {tbl_name}: {overlap}"
        assert "workspace_id" in col_names
        if tbl_name != "public.sources":
            assert "source_id" in col_names
        for fk in tbl.foreign_keys:
            assert "." in fk.target_fullname


def test_object_store_immutability_path_containment_and_purge(tmp_path):
    from app.storage.object_store import (
        SourceImmutabilityError,
        SourceIntegrityError,
        SourceStorageError,
        build_source_object_key,
        purge_source_object,
        read_verified_source_object,
        write_immutable_source_object,
    )

    ws_id = uuid.uuid4()
    src_id = uuid.uuid4()
    payload_v1 = b"%PDF-1.4\nSynthetic source v1 content"
    import hashlib

    sha_v1 = hashlib.sha256(payload_v1).hexdigest()
    key = build_source_object_key(
        workspace_id=ws_id,
        source_id=src_id,
        version=1,
        content_sha256=sha_v1,
        suffix=".pdf",
    )

    # First write succeeds
    path1, created1 = write_immutable_source_object(
        object_key=key,
        data=payload_v1,
        expected_sha256=sha_v1,
        storage_root=tmp_path,
    )
    assert created1 is True
    assert path1.is_file()

    # Exact duplicate write is idempotent
    path2, created2 = write_immutable_source_object(
        object_key=key,
        data=payload_v1,
        expected_sha256=sha_v1,
        storage_root=tmp_path,
    )
    assert created2 is False
    assert path2 == path1

    # Conflicting bytes for same immutable object_key fails closed
    with pytest.raises(SourceImmutabilityError):
        write_immutable_source_object(
            object_key=key,
            data=b"tampered bytes",
            expected_sha256=hashlib.sha256(b"tampered bytes").hexdigest(),
            storage_root=tmp_path,
        )

    assert read_verified_source_object(object_key=key, expected_sha256=sha_v1, storage_root=tmp_path) == payload_v1

    # On-disk corruption triggers integrity failure
    path1.write_bytes(b"corrupted")
    with pytest.raises(SourceIntegrityError):
        read_verified_source_object(object_key=key, expected_sha256=sha_v1, storage_root=tmp_path)

    # Path traversal rejected
    for bad_key in ("../escape.pdf", "a/../../b.pdf", "/abs/path.pdf", "bad\x00.pdf", "ws/src/weird.exe"):
        with pytest.raises(SourceStorageError):
            read_verified_source_object(object_key=bad_key, expected_sha256=sha_v1, storage_root=tmp_path)

    # Purge removes file and stays idempotent
    assert purge_source_object(object_key=key, storage_root=tmp_path) is True
    assert not path1.exists()
    assert purge_source_object(object_key=key, storage_root=tmp_path) is False


def test_alembic_0003_offline_sql_generation(capsys):
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option(
        "sqlalchemy.url",
        "postgresql+psycopg://vera_migrator:offline@localhost:5432/vera_dev",
    )
    command.upgrade(cfg, "0003_b03_data_foundation", sql=True)
    sql = capsys.readouterr().out
    assert "CREATE TABLE public.sources" in sql
    assert "CREATE TABLE public.source_versions" in sql
    assert "CREATE TABLE public.source_passages" in sql
    assert "CREATE TABLE public.source_purge_tasks" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "trg_03_bump_perm_rev_sources" in sql


@pytest.mark.pg
def test_pg_0003_b03_migration_rls_immutability_and_revocation():
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.exc import DBAPIError

    from app.auth.sessions import dispose_auth_engines
    from app.db.session import attach_rls_reset_listeners, bind_rls_context

    dispose_auth_engines()
    admin_url, app_url = _require_pg_test_urls()
    admin_engine = sa.create_engine(admin_url)

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", admin_url.replace("%", "%%"))
    cfg.attributes["vera_require_test_db"] = True

    # Ensure 0002 -> 0003 -> 0002 -> 0003 clean roundtrip
    command.upgrade(cfg, "0003_b03_data_foundation")
    command.downgrade(cfg, "0002_security_rls_and_functions")
    command.upgrade(cfg, "0003_b03_data_foundation")

    app_engine = sa.create_engine(app_url)
    attach_rls_reset_listeners(app_engine)

    b03_tables = ("sources", "source_versions", "source_passages", "source_purge_tasks")

    ws1 = uuid.uuid4()
    ws2 = uuid.uuid4()
    u_granted = uuid.uuid4()
    u_ungranted_admin = uuid.uuid4()
    u_ws2 = uuid.uuid4()
    job_id = uuid.uuid4()
    cand_id = uuid.uuid4()
    app_id = uuid.uuid4()
    src_id = uuid.uuid4()
    sv_id = uuid.uuid4()
    pas_id = uuid.uuid4()

    with admin_engine.connect() as conn:
        owners = conn.execute(
            sa.text(
                "SELECT tablename, tableowner, rowsecurity FROM pg_catalog.pg_tables "
                "WHERE schemaname = 'public' AND tablename = ANY(:t)"
            ),
            {"t": list(b03_tables)},
        ).all()
        assert {r[0] for r in owners} == set(b03_tables)
        for tbl, owner, rls_on in owners:
            assert owner == "vera_test_owner", f"{tbl} owner={owner}"
            assert rls_on is True, f"{tbl} rowsecurity off"

        force_rows = conn.execute(
            sa.text(
                "SELECT c.relname, c.relforcerowsecurity "
                "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relname = ANY(:t)"
            ),
            {"t": list(b03_tables)},
        ).all()
        for tbl, forced in force_rows:
            assert forced is True, f"{tbl} missing FORCE ROW LEVEL SECURITY"

        # Operator must have zero privileges on source evidence tables
        for tbl in b03_tables:
            assert conn.execute(
                sa.text("SELECT pg_catalog.has_table_privilege('vera_operator', :t, 'SELECT')"),
                {"t": f"public.{tbl}"},
            ).scalar_one() is False

    # Setup isolated test workspace, users, restricted job, candidate, application
    with admin_engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
        conn.execute(
            sa.text("INSERT INTO public.workspaces (id, slug, name) VALUES (:w1, :s1, 'B03 WS1'), (:w2, :s2, 'B03 WS2')"),
            {"w1": ws1, "s1": f"b03w1-{ws1.hex[:8]}", "w2": ws2, "s2": f"b03w2-{ws2.hex[:8]}"},
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.users (id, email, password_hash) VALUES "
                "(:u1, :e1, 'h'), (:u2, :e2, 'h'), (:u3, :e3, 'h')"
            ),
            {
                "u1": u_granted,
                "e1": f"g-{u_granted.hex[:8]}@synthetic.vera.invalid",
                "u2": u_ungranted_admin,
                "e2": f"ua-{u_ungranted_admin.hex[:8]}@synthetic.vera.invalid",
                "u3": u_ws2,
                "e3": f"w2-{u_ws2.hex[:8]}@synthetic.vera.invalid",
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.workspace_memberships (workspace_id, user_id, role) VALUES "
                "(:w1, :u1, 'recruiter'), (:w1, :u2, 'admin'), (:w2, :u3, 'owner')"
            ),
            {"w1": ws1, "u1": u_granted, "u2": u_ungranted_admin, "w2": ws2, "u3": u_ws2},
        )
        conn.execute(
            sa.text("INSERT INTO public.jobs (id, workspace_id, title, is_restricted) VALUES (:j, :w, 'B03 Restricted', true)"),
            {"j": job_id, "w": ws1},
        )
        conn.execute(
            sa.text("INSERT INTO public.job_grants (workspace_id, job_id, user_id, job_role) VALUES (:w, :j, :u, 'job_recruiter')"),
            {"w": ws1, "j": job_id, "u": u_granted},
        )
        conn.execute(
            sa.text("INSERT INTO public.candidates (id, workspace_id, synthetic_label) VALUES (:c, :w, 'SYN-001')"),
            {"c": cand_id, "w": ws1},
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.applications (id, workspace_id, job_id, candidate_id, display_label) "
                "VALUES (:a, :w, :j, :c, 'CAND-001')"
            ),
            {"a": app_id, "w": ws1, "j": job_id, "c": cand_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.sources (id, workspace_id, job_id, application_id, kind, source_key, current_version, status) "
                "VALUES (:s, :w, :j, :a, 'resume', 'resume-primary', 1, 'active')"
            ),
            {"s": src_id, "w": ws1, "j": job_id, "a": app_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.source_versions ("
                "  id, workspace_id, job_id, source_id, application_id, version, kind, content_sha256, object_key,"
                "  byte_size, mime_type, extraction_version, redaction_version, chunking_version,"
                "  processing_state, redacted_text, redacted_text_sha256"
                ") VALUES ("
                "  :sv, :w, :j, :s, :a, 1, 'resume', :h1, 'ws/src/v1.pdf', 120, 'application/pdf',"
                "  'b03.extract.v1', 'b03.redact.v1', 'b03.chunk.v1', 'chunked', 'Operated Kafka consumer', :h2"
                ")"
            ),
            {
                "sv": sv_id,
                "w": ws1,
                "j": job_id,
                "s": src_id,
                "a": app_id,
                "h1": "a" * 64,
                "h2": "b" * 64,
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO public.source_passages ("
                "  id, workspace_id, job_id, source_id, source_version_id, application_id,"
                "  redaction_version, chunking_version, passage_index, section_kind, redacted_text,"
                "  text_sha256, char_start, char_end, token_count"
                ") VALUES ("
                "  :p, :w, :j, :s, :sv, :a, 'b03.redact.v1', 'b03.chunk.v1', 0, 'experience',"
                "  'Operated Kafka consumer', :h, 0, 23, 3"
                ")"
            ),
            {"p": pas_id, "w": ws1, "j": job_id, "s": src_id, "sv": sv_id, "a": app_id, "h": "b" * 64},
        )

    try:
        # 1. RLS isolation check: granted sees 1 passage, ungranted workspace admin sees 0, ws2 sees 0
        with app_engine.begin() as app_conn:
            bind_rls_context(app_conn, user_id=u_granted, workspace_id=ws1)
            assert app_conn.execute(sa.text("SELECT count(*) FROM public.source_passages")).scalar_one() == 1

        with app_engine.begin() as app_conn:
            bind_rls_context(app_conn, user_id=u_ungranted_admin, workspace_id=ws1)
            assert app_conn.execute(sa.text("SELECT count(*) FROM public.sources")).scalar_one() == 0
            assert app_conn.execute(sa.text("SELECT count(*) FROM public.source_passages")).scalar_one() == 0

        with app_engine.begin() as app_conn:
            bind_rls_context(app_conn, user_id=u_ws2, workspace_id=ws2)
            assert app_conn.execute(sa.text("SELECT count(*) FROM public.sources")).scalar_one() == 0
            assert app_conn.execute(sa.text("SELECT count(*) FROM public.source_passages")).scalar_one() == 0

        # 2. Immutability trigger rejects content mutation on chunked source_versions
        with app_engine.begin() as app_conn:
            bind_rls_context(app_conn, user_id=u_granted, workspace_id=ws1)
            with pytest.raises(DBAPIError):
                app_conn.execute(
                    sa.text("UPDATE public.source_versions SET redacted_text = 'tampered' WHERE id = :sv"),
                    {"sv": sv_id},
                )

        # 2b. Purge helper must fail closed on active unrevoked source
        with app_engine.begin() as app_conn:
            bind_rls_context(app_conn, user_id=u_granted, workspace_id=ws1)
            with pytest.raises(DBAPIError):
                app_conn.execute(
                    sa.text("SELECT public.purge_revoked_source_passages(:w, :s)"),
                    {"w": ws1, "s": src_id},
                )

        # 3. Revoking source bumps permission_revision and immediately hides source_passages via RLS
        with admin_engine.connect() as conn:
            rev_before = conn.execute(
                sa.text("SELECT permission_revision FROM public.workspaces WHERE id = :w"), {"w": ws1}
            ).scalar_one()

        with app_engine.begin() as app_conn:
            bind_rls_context(app_conn, user_id=u_granted, workspace_id=ws1)
            app_conn.execute(
                sa.text("UPDATE public.sources SET status = 'revoked', is_withdrawn = true WHERE id = :s"),
                {"s": src_id},
            )
            assert app_conn.execute(
                sa.text("SELECT count(*) FROM public.source_passages WHERE source_id = :s"), {"s": src_id}
            ).scalar_one() == 0

        with admin_engine.connect() as conn:
            rev_after = conn.execute(
                sa.text("SELECT permission_revision FROM public.workspaces WHERE id = :w"), {"w": ws1}
            ).scalar_one()
            assert rev_after > rev_before
    finally:
        with admin_engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL ROLE vera_test_owner"))
            conn.execute(sa.text("DELETE FROM public.source_purge_tasks WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.source_passages WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.source_versions WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.sources WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.applications WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.candidates WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.job_grants WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.jobs WHERE workspace_id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(sa.text("DELETE FROM public.workspaces WHERE id IN (:w1, :w2)"), {"w1": ws1, "w2": ws2})
            conn.execute(
                sa.text("DELETE FROM public.users WHERE id IN (:u1, :u2, :u3)"),
                {"u1": u_granted, "u2": u_ungranted_admin, "u3": u_ws2},
            )
