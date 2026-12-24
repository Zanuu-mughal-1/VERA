"""Runtime configuration.

Everything tunable lives here so no module reads os.environ directly.
Python 3.9 compatible: no PEP 604 unions anywhere in this project.
"""

from __future__ import annotations

import os
from concurrent.futures import Executor, Future
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterator, List, Optional, TypeVar

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional
    pass


_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off"}


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


def _env_bool(key: str, default: bool) -> bool:
    raw = os.environ.get(key, "").strip().lower()
    if not raw:
        return default
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    return default


def _env_int(key: str, default: int) -> int:
    raw = os.environ.get(key, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except (ValueError, TypeError):
        return default


@dataclass
class Settings:
    # "openai" | "anthropic" | "mock"
    provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "mock").lower())

    openai_api_key: str = field(default_factory=lambda: _env("OPENAI_API_KEY"))
    openai_model: str = field(default_factory=lambda: _env("OPENAI_MODEL", "gpt-4o-mini"))

    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY"))
    anthropic_model: str = field(
        default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    )

    github_token: str = field(default_factory=lambda: _env("GITHUB_TOKEN"))

    max_retries: int = 3
    request_timeout: int = 90

    # Scoring weights. Must sum to 100.
    weight_must_have: float = 70.0
    weight_nice_to_have: float = 10.0
    weight_experience: float = 15.0
    weight_external: float = 5.0

    # Optional B02 PostgreSQL persistence, session, and trusted-proxy settings.
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL"))
    database_migration_url: str = field(
        default_factory=lambda: _env("DATABASE_MIGRATION_URL")
    )
    database_admin_url: str = field(default_factory=lambda: _env("DATABASE_ADMIN_URL"))
    session_secret_key: str = field(default_factory=lambda: _env("SESSION_SECRET_KEY"))
    session_cookie_secure: bool = field(
        default_factory=lambda: _env_bool("SESSION_COOKIE_SECURE", True)
    )
    trusted_proxy_count: int = field(
        default_factory=lambda: max(0, _env_int("TRUSTED_PROXY_COUNT", 0))
    )
    trusted_proxy_cidrs: str = field(
        default_factory=lambda: _env("TRUSTED_PROXY_CIDRS")
    )
    workspace_requests_enabled: bool = field(
        default_factory=lambda: _env_bool("VERA_WORKSPACE_REQUESTS", False)
    )
    paid_workspace_ids: str = field(default_factory=lambda: _env("VERA_PAID_WORKSPACE_IDS"))

    rate_limit_hmac_key: str = field(
        default_factory=lambda: _env("RATE_LIMIT_HMAC_KEY")
    )
    # Optional B03 restricted source storage directory (outside public frontend/).
    source_storage_root: str = field(
        default_factory=lambda: _env("VERA_SOURCE_STORAGE_ROOT")
    )
    # Optional B04 retrieval & embedding flags (both disabled by default).
    retrieval_enabled: bool = field(
        default_factory=lambda: _env_bool("VERA_RETRIEVAL_ENABLED", False)
    )
    retrieval_shadow_mode: bool = field(
        default_factory=lambda: _env_bool("VERA_RETRIEVAL_SHADOW_MODE", False)
    )
    embedding_provider: str = field(
        default_factory=lambda: (_env("VERA_EMBEDDING_PROVIDER", "fake") or "fake").lower()
    )
    embedding_model: str = field(
        default_factory=lambda: _env("VERA_EMBEDDING_MODEL", "fake-b04-384") or "fake-b04-384"
    )
    embedding_dimensions: int = field(
        default_factory=lambda: max(1, _env_int("VERA_EMBEDDING_DIMENSIONS", 384))
    )
    retrieval_rrf_k: int = field(
        default_factory=lambda: max(1, _env_int("VERA_RETRIEVAL_RRF_K", 60))
    )
    retrieval_lexical_k: int = field(
        default_factory=lambda: max(1, _env_int("VERA_RETRIEVAL_LEXICAL_K", 12))
    )
    retrieval_vector_k: int = field(
        default_factory=lambda: max(1, _env_int("VERA_RETRIEVAL_VECTOR_K", 12))
    )
    retrieval_budget_per_app: int = field(
        default_factory=lambda: max(1, _env_int("VERA_RETRIEVAL_BUDGET_PER_APP", 6))
    )

    def db_configured(self) -> bool:
        return bool(self.database_url)

    def trusted_proxy_cidr_list(self) -> List[str]:
        return [
            entry.strip()
            for entry in self.trusted_proxy_cidrs.split(",")
            if entry.strip()
        ]

    def model_name(self) -> str:
        if self.provider == "openai":
            return self.openai_model
        if self.provider == "anthropic":
            return self.anthropic_model
        return "mock-heuristic"

    def is_configured(self) -> bool:
        if self.provider == "openai":
            return bool(self.openai_api_key)
        if self.provider == "anthropic":
            return bool(self.anthropic_api_key)
        return True  # mock always works

    def describe(self) -> Dict[str, str]:
        return {
            "provider": self.provider,
            "model": self.model_name(),
            "configured": "yes" if self.is_configured() else "no",
        }


_settings: Optional[Settings] = None
_task_settings: ContextVar[Optional[Settings]] = ContextVar(
    "vera_task_settings", default=None
)
_T = TypeVar("_T")


def get_settings(refresh: bool = False) -> Settings:
    """Return task-local scoped Settings if active (unless refresh=True), else global Settings."""
    global _settings
    if not refresh:
        scoped = _task_settings.get()
        if scoped is not None:
            return scoped
    if _settings is None or refresh:
        _settings = Settings()
    return _settings


@contextmanager
def scoped_settings(
    provider: Optional[str] = None,
    model: Optional[str] = None,
    base: Optional[Settings] = None,
) -> Iterator[Settings]:
    """Bind an isolated Settings clone via ContextVar for task/request execution."""
    parent = base if base is not None else get_settings()
    cloned = replace(parent)
    if provider:
        cloned.provider = provider.strip().lower()
    if model:
        if cloned.provider == "openai":
            cloned.openai_model = model
        elif cloned.provider == "anthropic":
            cloned.anthropic_model = model
    token = _task_settings.set(cloned)
    try:
        yield cloned
    finally:
        _task_settings.reset(token)


def run_in_scoped_executor(
    executor: Executor,
    fn: Callable[..., _T],
    *args: Any,
    **kwargs: Any,
) -> Future[_T]:
    """Submit a callable to a thread pool preserving the active ContextVar settings."""
    ctx = copy_context()
    return executor.submit(ctx.run, fn, *args, **kwargs)


def override(provider: Optional[str] = None, model: Optional[str] = None) -> Settings:
    """Used by the Streamlit sidebar to switch provider without a restart."""
    s = get_settings()
    if provider:
        s.provider = provider.lower()
    if model:
        if s.provider == "openai":
            s.openai_model = model
        elif s.provider == "anthropic":
            s.anthropic_model = model
    return s
