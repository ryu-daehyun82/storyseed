import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from app.core.config import get_settings


@dataclass
class LLMResult:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms: int


MODEL_PRICES = {"gpt-4o": (0.0000025, 0.00001)}


class LLMAdapter(ABC):
    name: str

    @abstractmethod
    async def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> LLMResult:
        pass


class OpenAIAdapter(LLMAdapter):
    name = "openai"

    def __init__(self, api_key: str | None = None, model: str = "gpt-4o") -> None:
        if api_key is None:
            self.api_key = get_settings().openai_api_key
        else:
            self.api_key = api_key
        self.model = model

    async def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> LLMResult:
        if not self.api_key:
            raise RuntimeError("OpenAI API key is not configured")

        payload: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        start_time = time.perf_counter()
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
        end_time = time.perf_counter()

        response.raise_for_status()
        data = response.json()

        text = data["choices"][0]["message"]["content"]
        tokens_in = data["usage"]["prompt_tokens"]
        tokens_out = data["usage"].get("completion_tokens", 0)

        in_price, out_price = MODEL_PRICES.get(self.model, (0.0, 0.0))
        cost_usd = tokens_in * in_price + tokens_out * out_price

        latency_ms = int((end_time - start_time) * 1000)

        return LLMResult(
            text=text,
            model=self.model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
        )


class MockAdapter(LLMAdapter):
    name = "mock"

    def __init__(self, canned_response: str, model: str = "mock-model") -> None:
        self.canned_response = canned_response
        self.model = model
        self.calls: list[dict] = []

    async def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> LLMResult:
        self.calls.append(
            {
                "system": system,
                "user": user,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "json_mode": json_mode,
            }
        )
        return LLMResult(
            text=self.canned_response,
            model=self.model,
            tokens_in=0,
            tokens_out=0,
            cost_usd=0.0,
            latency_ms=0,
        )


class LLMRouter:
    def __init__(self, adapters: dict[str, LLMAdapter], default: str) -> None:
        self.adapters = adapters
        self.default = default

    async def complete(
        self,
        system: str,
        user: str,
        *,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        json_mode: bool = False,
        provider: str | None = None,
    ) -> LLMResult:
        adapter_name = provider or self.default
        adapter = self.adapters[adapter_name]
        return await adapter.complete(
            system=system,
            user=user,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )


def get_router() -> LLMRouter:
    return LLMRouter(adapters={"openai": OpenAIAdapter()}, default="openai")
