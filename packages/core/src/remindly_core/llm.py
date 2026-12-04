"""LLM and embedding access.

Chat models go through LiteLLM, so the provider is a config change, not a code
change. Each step of the pipeline has its own model setting (classify,
extract, judge); call `complete()` with the task name.

Calls are paced by a shared token budget (LLM_TOKENS_PER_MINUTE) and run one at
a time, because free tiers (Groq: 8,000 tokens/min) are easy to exceed. When
the provider still says "slow down", `LLMRateLimited` carries how long to wait
so the caller (an arq job) can retry later instead of failing.

Embeddings with a `local/` model run on this machine with fastembed: free, no
key, no network after the first model download.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

# Belt and braces: remindly_core/__init__.py already sets this (see there).
os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

import litellm

from remindly_core.config import Settings
from remindly_core.models import EMBEDDING_DIMENSIONS

if TYPE_CHECKING:
    from fastembed import TextEmbedding

Task = Literal["classify", "extract", "judge"]

LOCAL_PREFIX = "local/"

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
    """At most `per_minute` estimated tokens in any 60 s window, one call at a time."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._spent: deque[tuple[float, int]] = deque()
        self._lock = asyncio.Lock()

    def _used(self, now: float) -> int:
        while self._spent and now - self._spent[0][0] >= 60:
            self._spent.popleft()
        return sum(tokens for _, tokens in self._spent)

    async def acquire(self, tokens: int) -> None:
        tokens = min(tokens, self.per_minute)
        while True:
            now = time.monotonic()
            if self._used(now) + tokens <= self.per_minute:
                self._spent.append((now, tokens))
                return
            await asyncio.sleep(max(0.05, 60 - (now - self._spent[0][0])))

    def record(self, estimated: int, actual: int) -> None:
        """Correct the last estimate once the real usage is known."""
        if self._spent and actual > estimated:
            when, _ = self._spent[-1]
            self._spent[-1] = (when, min(actual, self.per_minute))


_budget: TokenBudget | None = None
_call_lock = asyncio.Lock()


def _get_budget(settings: Settings) -> TokenBudget:
    global _budget
    if _budget is None or _budget.per_minute != settings.llm_tokens_per_minute:
        _budget = TokenBudget(settings.llm_tokens_per_minute)
    return _budget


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
    **kwargs: Any,
) -> Completion:
    """Run one chat completion for `task`. Extra kwargs pass straight to LiteLLM
    (e.g. `response_format` for strict JSON, `reasoning_effort`)."""
    configure_llm(settings)
    model = model_for(settings, task)
    estimated = estimate_tokens("".join(str(m.get("content", "")) for m in messages)) + max_tokens
    budget = _get_budget(settings)

    async with _call_lock:
        await budget.acquire(estimated)
        try:
            response = await litellm.acompletion(
                model=model,
                messages=messages,
                max_tokens=max_tokens,
                metadata={"task": task, **(metadata or {})},
                **kwargs,
            )
        except litellm.exceptions.RateLimitError as exc:
            raise LLMRateLimited(
                f"{task} call to {model} was rate limited", _retry_after(exc)
            ) from exc
        except Exception as exc:
            raise LLMError(f"{task} call to {model} failed: {exc}") from exc

    choice = response.choices[0]
    text = choice.message.content or ""
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "prompt_tokens", 0) or 0
    output_tokens = getattr(usage, "completion_tokens", 0) or 0
    budget.record(estimated, input_tokens + output_tokens)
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


_local_models: dict[str, TextEmbedding] = {}


def _local_model(name: str) -> TextEmbedding:
    if name not in _local_models:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:  # e.g. Windows without the Visual C++ runtime
            raise LLMError(
                f"Local embeddings need fastembed/onnxruntime, which failed to load: {exc}. "
                "Run the worker in Docker, or install the Microsoft Visual C++ Redistributable."
            ) from exc
        _local_models[name] = TextEmbedding(name)
    return _local_models[name]


async def embed(settings: Settings, texts: list[str]) -> list[list[float]]:
    """Embed texts. Fails if the model's vectors don't fit the database column."""
    if not texts:
        return []
    if settings.embedding_dimensions != EMBEDDING_DIMENSIONS:
        raise LLMError(
            f"EMBEDDING_DIMENSIONS={settings.embedding_dimensions} but the database column "
            f"holds {EMBEDDING_DIMENSIONS}. Change both together (needs a migration)."
        )
    model = settings.embedding_model
    if model.startswith(LOCAL_PREFIX):
        name = model.removeprefix(LOCAL_PREFIX)
        # fastembed is CPU-bound and synchronous: keep it off the event loop.
        vectors = await asyncio.to_thread(
            lambda: [v.tolist() for v in _local_model(name).embed(texts)]
        )
    else:
        configure_llm(settings)
        try:
            response = await litellm.aembedding(
                model=model, input=texts, dimensions=settings.embedding_dimensions
            )
        except Exception as exc:
            raise LLMError(f"Embedding call to {model} failed: {exc}") from exc
        vectors = [item["embedding"] for item in response.data]

    bad = {len(v) for v in vectors} - {EMBEDDING_DIMENSIONS}
    if bad:
        raise LLMError(
            f"Embedding model returned {bad} dimensions, expected {EMBEDDING_DIMENSIONS}"
        )
    return vectors
