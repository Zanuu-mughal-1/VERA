"""Server-side evaluation policy shared by the workspace and worker."""
from dataclasses import dataclass
from typing import Optional

from app.config import Settings


@dataclass(frozen=True)
class Evaluation:
    provider: str
    model: Optional[str]
    reason: Optional[str] = None

    @property
    def available(self) -> bool:
        return self.reason is None


def resolve_evaluation(settings: Settings) -> Evaluation:
    providers = {
        "openai": (settings.openai_api_key, settings.openai_model),
        "anthropic": (settings.anthropic_api_key, settings.anthropic_model),
    }
    ready = [name for name, (key, _) in providers.items() if key.strip()]
    if not ready:
        # The local model adapter will supply its own readiness check next phase.
        return Evaluation("local", None, "AI review is unavailable. No provider is configured.")
    selected = settings.provider
    if selected in ("auto", "mock", "") and len(ready) == 1:
        selected = ready[0]
    if selected not in ready or not providers[selected][1].strip():
        return Evaluation("unavailable", None, "Ask your administrator to select a configured AI provider and model.")
    return Evaluation(selected, providers[selected][1])
