"""Provider-specific model calls and tool continuation formats."""

import logging
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from openai import AsyncOpenAI

from .usage import track_api_call


PUBLIC_SEARCH_DOMAINS = ("prts.wiki", "ak.hypergryph.com", "arknights.hypergryph.com")
MODEL_WAIT_SECONDS = 300.0
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: str
    call_id: str


@dataclass(frozen=True)
class ModelTurn:
    text: str
    calls: list[ToolCall]
    replay: list[dict]
    citations: list[dict[str, str]] = field(default_factory=list)


class ModelProvider(Protocol):
    client: AsyncOpenAI
    requires_tool_reasoning_replay: bool
    supports_web_search: bool
    supports_public_search: bool

    async def request(self, instructions: str, history: list[dict], tools: list[dict], *, compact: bool = False) -> ModelTurn:
        ...

    async def probe(self) -> dict:
        ...

    def tool_result(self, call_id: str, output: str) -> dict:
        ...


@dataclass(frozen=True)
class OpenAIProvider:
    client: AsyncOpenAI
    model: str
    service_tier: str
    reasoning_effort: str
    requires_tool_reasoning_replay = False
    supports_web_search = True
    supports_public_search = False

    async def request(self, instructions: str, history: list[dict], tools: list[dict], *, compact: bool = False) -> ModelTurn:
        native_search_only = len(tools) == 1 and tools[0]["type"] == "web_search"
        output_limit = 1500 if compact else 7500
        with track_api_call() as meter:
            response = await self.client.responses.create(
                model=self.model,
                service_tier=self.service_tier,
                reasoning={"effort": self.reasoning_effort},
                instructions=instructions,
                input=history,
                tools=tools,
                include=["reasoning.encrypted_content"],
                **({"tool_choice": "required", "max_tool_calls": 3} if native_search_only else {}),
                max_output_tokens=output_limit,
                store=False,
            )
        report = self._report(response, output_limit)
        if meter is not None:
            meter.record_openai(report)
        self._check_response(response)
        calls = [
            ToolCall(item.name, item.arguments, item.call_id)
            for item in response.output if item.type == "function_call"
        ]
        replay = [item.model_dump(exclude_none=True) for item in response.output]
        citations = {}
        for item in response.output:
            if item.type != "message":
                continue
            for block in item.content:
                if block.type != "output_text":
                    continue
                for annotation in block.annotations:
                    if annotation.type == "url_citation":
                        citations.setdefault(annotation.url, {"url": annotation.url, "title": annotation.title})
        return ModelTurn(response.output_text, calls, replay, list(citations.values()))

    async def probe(self) -> dict:
        output_limit = 512
        with track_api_call() as meter:
            response = await self.client.responses.create(
                model=self.model,
                service_tier=self.service_tier,
                reasoning={"effort": self.reasoning_effort},
                input="Reply with OK only.",
                max_output_tokens=output_limit,
                store=False,
            )
        report = self._report(response, output_limit)
        if meter is not None:
            meter.record_openai(report)
        self._check_response(response)
        return {**report, "reply": response.output_text}

    def _report(self, response, output_limit: int) -> dict:
        usage = response.usage
        input_details = usage.input_tokens_details if usage else None
        details = usage.output_tokens_details if usage else None
        report = {
            "provider": "openai",
            "endpoint": "/v1/responses",
            "model": response.model,
            "requested_tier": self.service_tier,
            "served_tier": response.service_tier,
            "requested_reasoning_effort": self.reasoning_effort,
            "served_reasoning_effort": response.reasoning.effort if response.reasoning else None,
            "reasoning_tokens": details.reasoning_tokens if details else None,
            "input_tokens": usage.input_tokens if usage else None,
            "cached_input_tokens": getattr(input_details, "cached_tokens", None),
            "cache_write_tokens": getattr(input_details, "cache_write_tokens", None),
            "output_tokens": usage.output_tokens if usage else None,
            "max_output_tokens": output_limit,
            "function_calls_requested": sum(item.type == "function_call" for item in response.output),
            "status": response.status,
        }
        LOGGER.info("Model response %s", report)
        return report

    def tool_result(self, call_id: str, output: str) -> dict:
        return {"type": "function_call_output", "call_id": call_id, "output": output}

    def _check_response(self, response) -> None:
        if response.status != "completed":
            raise ValueError(f"Response status: {response.status}")
        expected_tier = {"fast": "priority"}.get(self.service_tier, self.service_tier)
        if expected_tier in {"default", "ultrafast", "priority"} and response.service_tier != expected_tier:
            raise ValueError(f"API served the request on tier {response.service_tier!r}")


@dataclass(frozen=True)
class DeepSeekProvider:
    client: AsyncOpenAI
    model: str
    reasoning_effort: str = "high"
    thinking: bool = True
    supports_web_search = False
    supports_public_search = True

    @property
    def requires_tool_reasoning_replay(self) -> bool:
        return self.thinking

    async def request(self, instructions: str, history: list[dict], tools: list[dict], *, compact: bool = False) -> ModelTurn:
        completion = await self._create(
            [{"role": "system", "content": instructions}, *history], tools,
            800 if compact else 4500, thinking=self.thinking and not compact,
        )
        choice = self._choice(completion)
        message = choice.message
        replay = {"role": "assistant", "content": message.content}
        reasoning = getattr(message, "reasoning_content", None)
        if reasoning is not None:
            replay["reasoning_content"] = reasoning

        calls = []
        if message.tool_calls:
            replay["tool_calls"] = []
            for call in message.tool_calls:
                if call.type != "function":
                    raise ValueError(f"Unexpected DeepSeek tool type: {call.type}")
                calls.append(ToolCall(call.function.name, call.function.arguments, call.id))
                replay["tool_calls"].append({
                    "type": "function",
                    "id": call.id,
                    "function": {"name": call.function.name, "arguments": call.function.arguments},
                })
        return ModelTurn(message.content or "", calls, [replay])

    async def probe(self) -> dict:
        completion = await self._create([{"role": "user", "content": "Reply with OK only."}], [], 512, thinking=self.thinking)
        choice = self._choice(completion)
        return {
            "provider": "deepseek",
            "model": completion.model,
            "thinking": self.thinking,
            "reply": choice.message.content or "",
        }

    def tool_result(self, call_id: str, output: str) -> dict:
        return {"role": "tool", "tool_call_id": call_id, "content": output}

    async def search_public(self, query: str) -> dict:
        """Return leads from the official standalone Search API for source verification."""
        terms = " ".join(query.split())
        if not terms:
            raise ValueError("请提供检索词")
        domains = " OR ".join(f"site:{domain}" for domain in PUBLIC_SEARCH_DOMAINS)
        with track_api_call() as meter:
            payload = await self.client.post(
                "/v1/tools/search",
                cast_to=object,
                body={"query": f"{terms[:127 - len(domains)]} {domains}", "count": 6, "need_content": False},
                options={"timeout": 12.0},
            )
        if meter is not None:
            meter.missing_usage["搜索接口未返回模型用量"] += 1
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ValueError("DeepSeek returned an invalid search response")

        results = {}
        for item in payload["results"]:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or len(url) > 2000 or any(char.isspace() for char in url):
                continue
            try:
                address = urlsplit(url)
                allowed = (
                    address.scheme == "https"
                    and address.hostname in PUBLIC_SEARCH_DOMAINS
                    and address.port in {None, 443}
                    and address.username is None
                )
            except ValueError:
                continue
            if allowed and url not in results:
                results[url] = {
                    "title": str(item.get("title") or "")[:180],
                    "url": url,
                    "snippet": str(item.get("snippet") or "")[:450],
                    "date": str(item["date"])[:40] if item.get("date") else None,
                }
                if len(results) == 4:
                    break
        return {"provider": "deepseek", "results": list(results.values()), "verified": False}

    async def _create(self, messages: list[dict], tools: list[dict], max_tokens: int, *, thinking: bool):
        request: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}},
        }
        if thinking:
            request["reasoning_effort"] = self.reasoning_effort
        if tools:
            if any(tool["type"] != "function" for tool in tools):
                raise ValueError("DeepSeek Chat Completions expects function tools in this application")
            request["tools"] = [
                {
                    "type": "function",
                    "function": {key: tool[key] for key in ("name", "description", "parameters") if key in tool},
                }
                for tool in tools
            ]
        with track_api_call() as meter:
            completion = await self.client.chat.completions.create(**request)
        if meter is not None:
            usage = completion.usage
            meter.record_response(
                model=completion.model, effort=self.reasoning_effort if thinking else None,
                input_tokens=usage.prompt_tokens if usage else None, output_tokens=usage.completion_tokens if usage else None,
                reasoning_tokens=getattr(usage.completion_tokens_details, "reasoning_tokens", None) if usage else None,
            )
        return completion

    @staticmethod
    def _choice(completion):
        if not completion.choices:
            raise ValueError("DeepSeek returned no choices")
        choice = completion.choices[0]
        if choice.finish_reason not in {"stop", "tool_calls"}:
            raise ValueError(f"DeepSeek completion status: {choice.finish_reason}")
        return choice
