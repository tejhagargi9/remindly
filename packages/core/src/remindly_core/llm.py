"""LLM access through LiteLLM, so the provider is a config change, not a code change.

Each step of the check engine has its own model setting (classify, extract,
judge) because they have different quality and cost needs. Call `complete()`
with the task name rather than a model string.

Notes for Claude models (current defaults):
- Don't send `temperature`/`top_p`: newer Claude models reject them.
- Thinking is always on for Claude Opus 5.5; control depth with effort, not by
  disabling thinking.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Literal

# LiteLLM's default "DEV" mode loads ./.env into os.environ on import, which
# leaks every secret into the process environment. Settings reads .env instead,
# and configure_llm() passes only the provider keys LiteLLM needs.
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

import litellm

from remindly_core.config import Settings
from remindly_core.models import EMBEDDING_DIMENSIONS

Task = Literal["classify", "extract", "judge"]

_callbacks_configured = False


class LLMError(Exception):
    """An LLM or embedding call failed or returned something unusable."""


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float | None


def configure_llm(settings: Settings) -> None:
    """One-time LiteLLM setup: tracing to Langfuse when it's configured."""
    global _callbacks_configured
    if _callbacks_configured:
        return
    _callbacks_configured = True
    litellm.drop_params = False  # fail loudly on unsupported params instead of silently dropping
    for env_name, value in (
        ("GROQ_API_KEY", settings.groq_api_key),
        ("ANTHROPIC_API_KEY", settings.anthropic_api_key),
        ("VOYAGE_API_KEY", settings.voyage_api_key),
    ):
        if value is not None:
            os.environ.setdefault(env_name, value.get_secret_value())
    if settings.langfuse_enabled:
        assert settings.langfuse_secret_key is not None
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key or "")
        os.environ.setdefault(
            "LANGFUSE_SECRET_KEY", settings.langfuse_secret_key.get_secret_value()
        )
        os.environ.setdefault("LANGFUSE_HOST", settings.langfuse_host)
        litellm.success_callback = ["langfuse"]
        litellm.failure_callback = ["langfuse"]


def model_for(settings: Settings, task: Task) -> str:
    return {
        "classify": settings.llm_classify_model,
        "extract": settings.llm_extract_model,
        "judge": settings.llm_judge_model,
    }[task]


async def complete(
    settings: Settings,
    task: Task,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 16000,
    metadata: dict[str, Any] | None = None,
    **kwargs: Any,
) -> Completion:
    """Run one chat completion for `task`. Extra kwargs pass straight to LiteLLM."""
    configure_llm(settings)
    model = model_for(settings, task)
    try:
        response = await litellm.acompletion(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            metadata={"task": task, **(metadata or {})},
            **kwargs,
        )
    except Exception as exc:
        raise LLMError(f"{task} call to {model} failed: {exc}") from exc

    choice = response.choices[0]
    text = choice.message.content or ""
    usage = getattr(response, "usage", None)
    try:
        cost: float | None = litellm.completion_cost(completion_response=response)
    except Exception:
        cost = None  # unknown pricing for this model; not worth failing the call
    return Completion(
        text=text,
        model=response.model or model,
        input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
        output_tokens=getattr(usage, "completion_tokens", 0) or 0,
        cost_usd=cost,
    )


async def embed(settings: Settings, texts: list[str]) -> list[list[float]]:
    """Embed texts. Fails if the model's vectors don't fit the database column."""
    if not texts:
        return []
    if settings.embedding_dimensions != EMBEDDING_DIMENSIONS:
        raise LLMError(
            f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions} but the database column "
            f"holds {EMBEDDING_DIMENSIONS}. Change both together (needs a migration)."
        )
    configure_llm(settings)
    try:
        response = await litellm.aembedding(
            model=settings.embedding_model,
            input=texts,
            dimensions=settings.embedding_dimensions,
        )
    except Exception as exc:
        raise LLMError(f"Embedding call to {settings.embedding_model} failed: {exc}") from exc

    vectors: list[list[float]] = [item["embedding"] for item in response.data]
    bad = {len(v) for v in vectors} - {EMBEDDING_DIMENSIONS}
    if bad:
        raise LLMError(
            f"Embedding model returned {bad} dimensions, expected {EMBEDDING_DIMENSIONS}"
        )
    return vectors
