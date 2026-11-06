"""Provider adapters and the model registry (``harness/models.yaml``)."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

import yaml

from .base import Provider

MODELS_FILE = Path(__file__).resolve().parent.parent / "models.yaml"


def load_models(path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(Path(path or MODELS_FILE).read_text()) or {}
    return dict(data.get("models") or {})


def resolve_model(model_id: str, path: str | Path | None = None) -> dict[str, Any]:
    """The fixed per-model config (provider, API model name, reasoning settings). Recorded with every result."""
    if model_id.startswith("mock-"):
        return {"provider": "mock", "model": model_id, "policy": model_id.removeprefix("mock-")}
    models = load_models(path)
    if model_id not in models:
        near = difflib.get_close_matches(model_id, models, n=3)
        raise KeyError(
            f"model '{model_id}' is not in {path or MODELS_FILE}"
            + (f"; did you mean {', '.join(near)}?" if near else f"; known: {', '.join(sorted(models))}")
        )
    return {"id": model_id, **models[model_id]}


def make_provider(cfg: dict[str, Any]) -> Provider:
    kind = cfg["provider"]
    if kind == "mock":
        from .mock import MockProvider

        return MockProvider(cfg.get("policy", "idle"))
    if kind == "anthropic":
        from .anthropic_ import AnthropicProvider

        return AnthropicProvider(cfg)
    if kind == "openai":
        from .openai_responses import OpenAIResponsesProvider

        return OpenAIResponsesProvider(cfg)
    if kind == "openai-chat":
        from .openai_chat import OpenAIChatProvider

        return OpenAIChatProvider(cfg)
    raise KeyError(f"unknown provider '{kind}' (anthropic | openai | openai-chat | mock)")
