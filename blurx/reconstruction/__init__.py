"""Provider selection for contextual reconstruction."""

from __future__ import annotations

from ..config import AISettings
from ..fusion import FusedPage
from .base import ReconstructionOutcome, ReconstructionProvider
from .heuristic import HeuristicProvider
from .ollama import OllamaProvider


class DisabledProvider(ReconstructionProvider):
    name = "none"
    display_name = "Disabled"
    description = "Only OCR output is shown; no contextual predictions are made."

    def reconstruct(
        self, page: FusedPage, code, settings: AISettings
    ) -> ReconstructionOutcome:
        return ReconstructionOutcome(
            provider=self.name,
            status="disabled",
            message="Contextual reconstruction is disabled.",
        )


def get_provider(name: str, settings: AISettings) -> ReconstructionProvider:
    if name == "heuristic":
        return HeuristicProvider()
    if name == "ollama":
        return OllamaProvider(settings)
    return DisabledProvider()


def provider_statuses(settings: AISettings, *, check_remote: bool = True) -> list[dict]:
    statuses: list[dict] = []
    for provider in (DisabledProvider(), HeuristicProvider(), OllamaProvider(settings)):
        if provider.name == "ollama" and not check_remote:
            available, detail = True, "Not probed"
        else:
            try:
                available, detail = provider.available()
            except Exception as exc:  # pragma: no cover - defensive
                available, detail = False, str(exc)
        statuses.append(
            {
                "name": provider.name,
                "label": provider.display_name,
                "description": provider.description,
                "available": available,
                "detail": detail,
                "requires_network": provider.requires_network,
            }
        )
    return statuses
