"""Use a public model session with the normal OpenAI configuration and routing."""

import asyncio
from contextlib import AsyncExitStack
from dataclasses import replace

from .providers import ModelProvider, OpenAIProvider


class SessionClients(AsyncExitStack):
    """Keep model sessions alive for the same lifetime as a configured provider."""

    def __init__(self, profile: str):
        super().__init__()
        self._profile = profile
        self._lock = asyncio.Lock()
        self._models: dict[tuple[str, str], ModelProvider] = {}

    async def get(self, model: str, effort: str) -> ModelProvider:
        from .personal import PersonalSession, open_personal

        async with self._lock:
            key = model, effort
            if key not in self._models:
                session = PersonalSession(profile=self._profile)
                self._models[key] = await self.enter_async_context(open_personal(session, model, effort=effort))
            return self._models[key]

    async def close(self):
        await self.aclose()
        self._models.clear()


class SessionProvider(OpenAIProvider):
    """Bind per-request options without accessing credentials or replacing the transport."""

    async def _bound(self) -> ModelProvider:
        provider = await self.client.get(self.model, self.reasoning_effort)
        if isinstance(provider, OpenAIProvider):
            return replace(provider, service_tier=self.service_tier, reasoning_effort=self.reasoning_effort,
                           response_format=self.response_format, input_token_limit=self.input_token_limit,
                           backup_proxy=self.backup_proxy, billing_db=self.billing_db)
        return provider

    async def request(self, instructions, history, tools, *, compact=False):
        provider = await self._bound()
        return await provider.request(instructions, history, tools, compact=compact)

    async def probe(self):
        provider = await self._bound()
        return {**await provider.probe(), "provider": "personal"}
