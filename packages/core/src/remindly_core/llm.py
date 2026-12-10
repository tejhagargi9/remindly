"""LLM and embedding access.

Chat models go through LiteLLM, so the provider is a config change, not a code
change. Each step of the pipeline has its own model setting (classify,
extract, judge); call `complete()` with the task name.

Calls are paced by a token budget per model (LLM_TOKENS_PER_MINUTE), because
free tiers (Groq: 8,000 tokens/min per model) are easy to exceed. When
the provider still says "slow down", `LLMRateLimited` carries how long to wait
so the caller (an arq job) can retry later instead of failing.

Embeddings use Voyage (voyage-3.5-lite) through LiteLLM.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Literal

# Belt and braces: remindly_core/__init__.py already sets this (see there).
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

import litellm

from remindly_core.config import Settings
from remindly_core.models import EMBEDDING_DIMENSIONS

Task = Literal["classify", "extract", "judge"]

_callbacks_configured = False


class LLMError(Exception):
    """An LLM or embedding call failed or returned something unusable."""


class LLMRateLimited(LLMError):
    """The provider asked us to slow down. Retry after `retry_after` seconds."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float | None


class TokenBudget:
    """At most `per_minute` estimated tokens in any 60 s window (one model)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        # [time, tokens] entries; lists so a call can correct its own entry.
        self._spent: deque[list[float]] = deque()
        self._lock = asyncio.Lock()

    def _used(self, now: float) -> float:
        while self._spent and now - self._spent[0][0] >= 60:
            self._spent.popleft()
        return sum(tokens for _, tokens in self._spent)

    async def acquire(self, tokens: int, max_wait: float | None = None) -> list[float]:
        """Reserve tokens, waiting for the window to free up. Raises LLMRateLimited
        instead if that would take longer than `max_wait` seconds (interactive calls)."""
        tokens = min(tokens, self.per_minute)
        waited = 0.0
        while True:
            async with self._lock:
                now = time.monotonic()
                if self._used(now) + tokens <= self.per_minute:
                    entry = [now, float(tokens)]
                    self._spent.append(entry)
                    return entry
                delay = max(0.05, 60 - (now - self._spent[0][0]))
            if max_wait is not None and waited + delay > max_wait:
                raise LLMRateLimited("Token budget for this minute is spent", delay)
            await asyncio.sleep(delay)
            waited += delay

    def record(self, entry: list[float], actual: int) -> None:
        """Replace a reservation (an upper bound) with the real usage, so unused
        output tokens are available to the next call straight away."""
        entry[1] = float(min(actual, self.per_minute))


# Providers limit each model separately (Groq: per model), so one budget per model.
_budgets: dict[str, TokenBudget] = {}


def _get_budget(settings: Settings, model: str) -> TokenBudget:
    budget = _budgets.get(model)
    if budget is None or budget.per_minute != settings.llm_tokens_per_minute:
        budget = _budgets[model] = TokenBudget(settings.llm_tokens_per_minute)
    return budget


def estimate_tokens(text: str) -> int:
    """Rough token count (about 3.5 characters per token for English chat)."""
    return int(len(text) / 3.5) + 1


def configure_llm(settings: Settings) -> None:
    """One-time LiteLLM setup: provider keys and Langfuse tracing."""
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


def _retry_after(exc: Exception, default: float = 30.0) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    try:
        return max(1.0, float(headers.get("retry-after", default)))
    except (TypeError, ValueError):
        return default


async def complete(
    settings: Settings,
    task: Task,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 16000,
    metadata: dict[str, Any] | None = None,
    model: str | None = None,
    max_wait: float | None = None,
    request_timeout: float | None = None,
    **kwargs: Any,
) -> Completion:
    """Run one chat completion for `task`. Extra kwargs pass straight to LiteLLM
    (e.g. `response_format` for strict JSON, `reasoning_effort`).

    `model` overrides the task's configured model (e.g. a fallback). `max_wait`
    caps how long to wait for the token budget; `request_timeout` caps the request.
    Both are for interactive calls; background jobs leave them unset."""
    configure_llm(settings)
    model = model or model_for(settings, task)
    estimated = estimate_tokens("".join(str(m.get("content", "")) for m in messages)) + max_tokens
    budget = _get_budget(settings, model)

    entry = await budget.acquire(estimated, max_wait=max_wait)
    try:
        response = await litellm.acompletion(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            metadata={"task": task, **(metadata or {})},
            **({"timeout": request_timeout} if request_timeout else {}),
            **kwargs,
        )
    except litellm.exceptions.RateLimitError as exc:
        raise LLMRateLimited(f"{task} call to {model} was rate limited", _retry_after(exc)) from exc
    except Exception as exc:
        raise LLMError(f"{task} call to {model} failed: {exc}") from exc

    choice = response.choices[0]
    text = choice.message.content or ""
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "prompt_tokens", 0) or 0
    output_tokens = getattr(usage, "completion_tokens", 0) or 0
    budget.record(entry, input_tokens + output_tokens)
    if getattr(choice, "finish_reason", None) == "length":
        raise LLMError(f"{task} call to {model} ran out of tokens (max_tokens={max_tokens})")
    try:
        cost: float | None = litellm.completion_cost(completion_response=response)
    except Exception:
        cost = None  # unknown pricing for this model; not worth failing the call
    return Completion(
        text=text,
        model=response.model or model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost,
    )


EmbedInput = Literal["document", "query"]


async def embed(
    settings: Settings, texts: list[str], input_type: EmbedInput | None = None
) -> list[list[float]]:
    """Embed texts. `input_type` tells retrieval models (Voyage) whether these are
    stored documents (facts) or search queries; it improves matching.

    Fails if the model's vectors don't fit the database column."""
    if not texts:
        return []
    if settings.embedding_dimensions != EMBEDDING_DIMENSIONS:
        raise LLMError(
            f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions} but the database column "
            f"holds {EMBEDDING_DIMENSIONS}. Change both together (needs a migration)."
        )
    configure_llm(settings)
    model = settings.embedding_model
    extra: dict[str, Any] = {}
    if input_type and model.startswith("voyage/"):
        extra["input_type"] = input_type
    try:
        response = await litellm.aembedding(
            model=model, input=texts, dimensions=settings.embedding_dimensions, **extra
        )
    except litellm.exceptions.RateLimitError as exc:
        raise LLMRateLimited(
            f"Embedding call to {model} was rate limited", _retry_after(exc, 60)
        ) from exc
    except Exception as exc:
        raise LLMError(f"Embedding call to {model} failed: {exc}") from exc
    vectors = [item["embedding"] for item in response.data]

    bad = {len(v) for v in vectors} - {EMBEDDING_DIMENSIONS}
    if bad:
        raise LLMError(
            f"Embedding model returned {bad} dimensions, expected {EMBEDDING_DIMENSIONS}"
        )
    return vectors
