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
            choices=[SimpleNamespace(message=SimpleNamespace(content="casual"))],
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
    settings.embedding_dimensions = 1536
    with pytest.raises(llm.LLMError, match="needs a migration"):
        await llm.embed(settings, ["hello"])


async def test_embed_empty_is_free(settings: Settings) -> None:
    assert await llm.embed(settings, []) == []
