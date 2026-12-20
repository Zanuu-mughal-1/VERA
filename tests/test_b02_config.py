"""Offline unit tests for B02-T1 configuration scaffolding and .env isolation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

import app.config as config_mod
from app.config import Settings, get_settings, override


def test_offline_settings_defaults():
    s = Settings()
    assert s.database_url == ""
    assert s.database_migration_url == ""
    assert s.database_admin_url == ""
    assert s.db_configured() is False
    assert s.session_secret_key == ""
    assert s.session_cookie_secure is True
    assert s.trusted_proxy_count == 0
    assert s.trusted_proxy_cidr_list() == []
    assert s.rate_limit_hmac_key == ""


def test_db_configured_reflects_database_url(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://vera_app:pw@localhost:5432/vera_dev")
    s = Settings()
    assert s.db_configured() is True


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", True),
        ("true", True),
        ("TRUE", True),
        ("yes", True),
        ("Yes", True),
        ("on", True),
        (" 1 ", True),
        ("0", False),
        ("false", False),
        ("FALSE", False),
        ("no", False),
        ("No", False),
        ("off", False),
        (" off ", False),
    ],
)
def test_env_bool_explicit_literals(monkeypatch, raw, expected):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", raw)
    assert config_mod._env_bool("SESSION_COOKIE_SECURE", True) is expected
    assert config_mod._env_bool("SESSION_COOKIE_SECURE", False) is expected


@pytest.mark.parametrize("raw", ["", "   ", "maybe", "2", "invalid", "trueish"])
def test_env_bool_invalid_or_empty_falls_back_to_default(monkeypatch, raw):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", raw)
    assert config_mod._env_bool("SESSION_COOKIE_SECURE", True) is True
    assert config_mod._env_bool("SESSION_COOKIE_SECURE", False) is False
    assert Settings().session_cookie_secure is True


@pytest.mark.parametrize("raw", ["", "   ", "abc", "1.5", "none"])
def test_env_int_invalid_or_empty_falls_back_to_default(monkeypatch, raw):
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", raw)
    assert config_mod._env_int("TRUSTED_PROXY_COUNT", 0) == 0
    assert config_mod._env_int("TRUSTED_PROXY_COUNT", 3) == 3
    assert Settings().trusted_proxy_count == 0


def test_trusted_proxy_count_clamps_negative_values(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "-4")
    assert config_mod._env_int("TRUSTED_PROXY_COUNT", 0) == -4
    assert Settings().trusted_proxy_count == 0

    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "2")
    assert Settings().trusted_proxy_count == 2


def test_trusted_proxy_cidr_list_parses_and_strips(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_CIDRS", " 10.0.0.0/8 , , 192.168.1.0/24 ,  ")
    assert Settings().trusted_proxy_cidr_list() == ["10.0.0.0/8", "192.168.1.0/24"]


def test_b01_settings_behaviour_preserved():
    s = get_settings()
    assert s.provider == "mock"
    assert s.model_name() == "mock-heuristic"
    assert s.is_configured() is True
    assert s.describe() == {
        "provider": "mock",
        "model": "mock-heuristic",
        "configured": "yes",
    }
    assert (
        s.weight_must_have
        + s.weight_nice_to_have
        + s.weight_experience
        + s.weight_external
    ) == 100.0

    overridden = override(provider="openai", model="gpt-4o")
    assert overridden.provider == "openai"
    assert overridden.model_name() == "gpt-4o"


def test_dotenv_cannot_leak_b02_settings_into_offline_tests(tmp_path: Path):
    # conftest.py pre-blanks these keys so python-dotenv load_dotenv() cannot inject .env values.
    for key in (
        "DATABASE_URL",
        "DATABASE_MIGRATION_URL",
        "DATABASE_ADMIN_URL",
        "SESSION_SECRET_KEY",
        "SESSION_COOKIE_SECURE",
        "TRUSTED_PROXY_COUNT",
        "TRUSTED_PROXY_CIDRS",
        "RATE_LIMIT_HMAC_KEY",
    ):
        assert key in os.environ
        assert os.environ[key] == ""

    tmp_env = tmp_path / ".env"
    tmp_env.write_text(
        "\n".join(
            [
                "DATABASE_URL=postgresql+psycopg://user:pw@localhost:5432/prod_db",
                "DATABASE_MIGRATION_URL=postgresql+psycopg://migrator:pw@localhost:5432/prod_db",
                "DATABASE_ADMIN_URL=postgresql+psycopg://admin:pw@localhost:5432/prod_db",
                "SESSION_SECRET_KEY=super-secret-value-that-must-not-leak-1234",
                "SESSION_COOKIE_SECURE=false",
                "TRUSTED_PROXY_COUNT=2",
                "TRUSTED_PROXY_CIDRS=10.0.0.0/8",
                "RATE_LIMIT_HMAC_KEY=super-secret-hmac-that-must-not-leak-1234",
            ]
        ),
        encoding="utf-8",
    )

    load_dotenv(dotenv_path=tmp_env)
    s = get_settings(refresh=True)

    assert s.database_url == ""
    assert s.database_migration_url == ""
    assert s.database_admin_url == ""
    assert s.db_configured() is False
    assert s.session_secret_key == ""
    assert s.session_cookie_secure is True
    assert s.trusted_proxy_count == 0
    assert s.trusted_proxy_cidr_list() == []
    assert s.rate_limit_hmac_key == ""


def test_pytest_ini_registers_pg_marker_alongside_b01():
    ini_text = (Path(__file__).resolve().parents[1] / "pytest.ini").read_text(
        encoding="utf-8"
    )
    assert "testpaths = tests" in ini_text
    assert "b01:" in ini_text
    assert "pg:" in ini_text

