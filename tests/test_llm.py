from types import SimpleNamespace
from typing import Any

import litellm
import pytest

from remindly_core import llm
from remindly_core.config import Settings


async def test_complete_uses_the_model_for_the_task(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def fake_acompletion(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return SimpleNamespace(
            model=kwargs["model"],
            choices=[
                SimpleNamespace(message=SimpleNamespace(content="casual"), finish_reason="stop")
            ],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3),
        )

    monkeypatch.setattr(litellm, "acompletion", fake_acompletion)
    monkeypatch.setattr(litellm, "completion_cost", lambda **_: 0.0001)
    settings.llm_classify_model = "anthropic/claude-haiku-5-5"

    result = await llm.complete(settings, "classify", [{"role": "user", "content": "lol"}])

    assert seen["model"] == "anthropic/claude-haiku-5-5"
    assert seen["metadata"]["task"] == "classify"
    assert "temperature" not in seen  # newer Claude models reject it
    assert result.text == "casual"
    assert (result.input_tokens, result.output_tokens) == (12, 3)


async def test_complete_wraps_provider_errors(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(**_: Any) -> Any:
        raise RuntimeError("rate limited")

    monkeypatch.setattr(litellm, "acompletion", boom)
    with pytest.raises(llm.LLMError, match=r"judge call .* failed: rate limited"):
        await llm.complete(settings, "judge", [{"role": "user", "content": "x"}])


async def test_embed_checks_dimensions(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_aembedding(**_: Any) -> Any:
        return SimpleNamespace(data=[{"embedding": [0.0] * 8}])

    monkeypatch.setattr(litellm, "aembedding", fake_aembedding)
    with pytest.raises(llm.LLMError, match="expected 1024"):
        await llm.embed(settings, ["hello"])


async def test_embed_rejects_mismatched_setting(settings: Settings) -> None:
    settings.embedding_dimensions = 384
    with pytest.raises(llm.LLMError, match="needs a migration"):
        await llm.embed(settings, ["hello"])


async def test_embed_empty_is_free(settings: Settings) -> None:
    assert await llm.embed(settings, []) == []


async def test_rate_limit_becomes_retryable(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def limited(**kwargs: Any) -> Any:
        raise litellm.exceptions.RateLimitError(
            "slow down", llm_provider="groq", model=kwargs["model"]
        )

    monkeypatch.setattr(litellm, "acompletion", limited)
    with pytest.raises(llm.LLMRateLimited) as info:
        await llm.complete(settings, "extract", [{"role": "user", "content": "x"}])
    assert info.value.retry_after >= 1


async def test_running_out_of_tokens_is_an_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def cut_off(**kwargs: Any) -> Any:
        return SimpleNamespace(
            model=kwargs["model"],
            choices=[
                SimpleNamespace(message=SimpleNamespace(content='{"fa'), finish_reason="length")
            ],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=50),
        )

    monkeypatch.setattr(litellm, "acompletion", cut_off)
    with pytest.raises(llm.LLMError, match="ran out of tokens"):
        await llm.complete(settings, "extract", [{"role": "user", "content": "x"}], max_tokens=50)


async def test_token_budget_waits_when_the_minute_is_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr("remindly_core.llm.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("remindly_core.llm.asyncio.sleep", fake_sleep)
    budget = llm.TokenBudget(per_minute=1000)

    await budget.acquire(600)
    clock[0] += 10
    await budget.acquire(300)  # 900 in the window: no wait
    assert slept == []
    await budget.acquire(300)  # would be 1200: waits until the first call ages out
    assert slept and sum(slept) >= 49


async def test_embed_tells_voyage_what_the_text_is(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def fake_aembedding(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return SimpleNamespace(data=[{"embedding": [0.0] * 1024}])

    monkeypatch.setattr(litellm, "aembedding", fake_aembedding)
    await llm.embed(settings, ["launch moved"], "query")
    assert (seen["model"], seen["input_type"], seen["dimensions"]) == (
        "voyage/voyage-3.5-lite",
        "query",
        1024,
    )


async def test_embedding_rate_limits_are_retryable(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def limited(**kwargs: Any) -> Any:
        raise litellm.exceptions.RateLimitError("3 RPM", llm_provider="voyage", model="x")

    monkeypatch.setattr(litellm, "aembedding", limited)
    with pytest.raises(llm.LLMRateLimited):
        await llm.embed(settings, ["x"])
