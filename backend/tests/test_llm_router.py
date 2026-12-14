import pytest
from app.engines.llm_router import LLMResult, MockAdapter, LLMRouter


@pytest.mark.asyncio
async def test_default_provider_routing():
    """Test that default provider is used when none specified."""
    adapter_a = MockAdapter("resp-a")
    adapter_b = MockAdapter("resp-b")
    router = LLMRouter(
        adapters={"a": adapter_a, "b": adapter_b},
        default="a"
    )

    result = await router.complete("sys", "user")
    assert result.text == "resp-a"
    assert result.model == "mock-model"


@pytest.mark.asyncio
async def test_explicit_provider_routing():
    """Test that explicit provider overrides default."""
    adapter_a = MockAdapter("resp-a")
    adapter_b = MockAdapter("resp-b")
    router = LLMRouter(
        adapters={"a": adapter_a, "b": adapter_b},
        default="a"
    )

    result = await router.complete("sys", "user", provider="b")
    assert result.text == "resp-b"
    assert result.model == "mock-model"


@pytest.mark.asyncio
async def test_unknown_provider_raises_keyerror():
    """Test that unknown provider raises KeyError."""
    router = LLMRouter(
        adapters={"a": MockAdapter("resp")},
        default="a"
    )

    with pytest.raises(KeyError):
        await router.complete("s", "u", provider="nope")


@pytest.mark.asyncio
async def test_json_mode_and_call_recording():
    """Test that json_mode and parameters are recorded in calls list."""
    adapter = MockAdapter("{}")
    router = LLMRouter(adapters={"mock": adapter}, default="mock")

    result = await router.complete(
        "sys1",
        "user1",
        temperature=0.2,
        max_tokens=99,
        json_mode=True
    )

    assert len(adapter.calls) == 1
    call = adapter.calls[0]
    assert call["system"] == "sys1"
    assert call["user"] == "user1"
    assert call["temperature"] == 0.2
    assert call["max_tokens"] == 99
    assert call["json_mode"] is True
    assert result.text == "{}"


@pytest.mark.asyncio
async def test_llm_result_fields():
    """Test that LLMResult fields are properly set."""
    adapter = MockAdapter("test response", model="custom-model")
    router = LLMRouter(adapters={"test": adapter}, default="test")

    result = await router.complete("system", "user")

    assert result.text == "test response"
    assert result.model == "custom-model"
    assert result.tokens_in == 0
    assert result.tokens_out == 0
    assert result.cost_usd == 0.0
    assert result.latency_ms == 0
