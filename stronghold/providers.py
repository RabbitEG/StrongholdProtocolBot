"""Provider-specific model calls and tool continuation formats."""

import json
import logging
import re
import unicodedata
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from time import monotonic
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, DefaultAsyncHttpxClient

from .answer_receipt import record_answer_event
from .battle_engine import BATTLE_NAME
from .progress import notify_progress
from .usage import OPENAI_LONG_CONTEXT_TOKENS, provider_call


PUBLIC_SEARCH_DOMAINS = ("prts.wiki", "ak.hypergryph.com", "arknights.hypergryph.com")
MODEL_WAIT_SECONDS = 30 * 60.0
OPENAI_INPUT_LIMIT = OPENAI_LONG_CONTEXT_TOKENS - 1
OPENAI_OUTPUT_LIMIT = 128_000 // 2
DEEPSEEK_OUTPUT_LIMIT = 393_216 // 2
_INPUT_COUNT_ARGUMENTS = (
    "model", "instructions", "input", "tools", "reasoning", "text", "tool_choice", "parallel_tool_calls", "truncation",
)
LOGGER = logging.getLogger(__name__)


_DSML_TAG = re.compile(
    r"<\s*/?\s*\|\s*\|?\s*DSML\s*\|\s*\|?\s*(?:function[_\s]*calls?|calls?|invoke|parameter)\b",
    re.I,
)


def contains_invalid_tool_markup(text: object) -> bool:
    """Identify leaked DeepSeek protocol tags, never interpret their contents."""
    return isinstance(text, str) and bool(_DSML_TAG.search(unicodedata.normalize("NFKC", text)))


def _small_text_input(body, limit):
    """Screen only self-contained text. Remote counting remains authoritative near the cap."""
    history = body.get("input")
    tools = body.get("tools", [])
    if not isinstance(history, list) or not isinstance(tools, list) or "previous_response_id" in body:
        return False
    if any(t.get("type") != "function" for t in tools):
        return False
    for item in history:
        if not isinstance(item, dict):
            return False
        kind = item.get("type", "message")
        if kind == "message":
            content = item.get("content")
            if not isinstance(content, str) and not (
                isinstance(content, list) and all(isinstance(part, dict) and
                part.get("type") in {"input_text", "output_text"} for part in content)
            ):
                return False
        elif kind == "function_call_output":
            if not isinstance(item.get("output"), str):
                return False
        elif kind == "reasoning":
            if not item.get("encrypted_content"):
                return False
        elif kind != "function_call":
            return False
    # Count the entire serialized payload, including replay and schemas, in UTF-8
    # bytes. Leave extra room for hidden framing, tool conversion and normalization.
    size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
    return size + 8192 + 128 * len(history) + 512 * len(tools) <= limit * 3 // 4


async def validate_flash_response(response: httpx.Response):
    """Detect HTTP 200 keep-alive only / torn JSON while the SDK still owns retries."""
    if response.status_code != 200 or not response.request.url.path.endswith("/chat/completions"):
        return
    if "text/event-stream" in response.headers.get("content-type", ""):
        return
    await response.aread()
    try:
        body = response.json()
    except ValueError:
        reason = "truncated_json" if response.content.strip() else "empty_body"
    else:
        if not isinstance(body, dict) or body.get("error") or body.get("usage"):
            return
        if body.get("choices"):
            return
        reason = "missing_choices"
    record_answer_event("model_transport_error", provider="deepseek", reason=reason)
    raise httpx.RemoteProtocolError("Incomplete DeepSeek response: " + reason, request=response.request)


@dataclass
class _ProxySession:
    resources: AsyncExitStack
    backup_clients: dict[AsyncOpenAI, AsyncOpenAI] = field(default_factory=dict)


_PROXY_SESSION: ContextVar[_ProxySession | None] = ContextVar("openai_proxy_session", default=None)


@asynccontextmanager
async def proxy_session():
    """Keep the backup connection pool for the rest of this answer."""
    async with AsyncExitStack() as resources:
        token = _PROXY_SESSION.set(_ProxySession(resources))
        try:
            yield
        finally:
            _PROXY_SESSION.reset(token)


class IncompleteModelResponse(ValueError):
    def __init__(self, reason: str | None):
        super().__init__(f"Model response incomplete: {reason}")
        self.reason = reason


class ModelInputLimitExceeded(IncompleteModelResponse):
    def __init__(self, input_tokens: int, limit: int):
        super().__init__("max_input_tokens")
        self.input_tokens = input_tokens
        self.limit = limit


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
    model: str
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
    response_format: dict[str, Any] | None = None
    backup_proxy: httpx.Proxy | None = field(default=None, repr=False)
    input_token_limit: int | None = None
    billing_db: str | None = field(default=None, repr=False)
    requires_tool_reasoning_replay = False
    supports_web_search = True
    supports_public_search = False

    async def request(self, instructions: str, history: list[dict], tools: list[dict], *, compact: bool = False) -> ModelTurn:
        native_search_only = len(tools) == 1 and tools[0]["type"] == "web_search"
        battle_only = len(tools) == 1 and tools[0].get("name") == BATTLE_NAME
        output_limit = 1500 if compact else OPENAI_OUTPUT_LIMIT
        has_tool_results = any(item.get("type") == "function_call_output" for item in history)
        response, report = await self._responses(
            output_limit,
            model=self.model,
            service_tier=self.service_tier,
            reasoning={"effort": self.reasoning_effort},
            instructions=instructions,
            input=history,
            tools=tools,
            include=["reasoning.encrypted_content"],
            **({"tool_choice": "required", "max_tool_calls": 3} if native_search_only else {}),
            **({"tool_choice": "required"} if battle_only else {}),
            **({"parallel_tool_calls": True} if any(t.get("type") == "function" for t in tools) else {}),
            **({"text": {"format": self.response_format}} if self.response_format is not None else {}),
            max_output_tokens=output_limit,
            store=False,
        )
        if (
            not tools and not compact and has_tool_results and self.reasoning_effort == "max"
            and report["status"] == "incomplete" and report["incomplete_reason"] == "max_output_tokens"
        ):
            record_answer_event("model_fallback", reason="max_output_tokens", reasoning_effort="high")
            return await replace(self, reasoning_effort="high").request(
                instructions + "\n根据本次工具已经返回的结果写出正文。指出尚未得到结果的部分。",
                history, tools, compact=compact,
            )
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
        response, report = await self._responses(
            512, model=self.model, service_tier=self.service_tier, reasoning={"effort": self.reasoning_effort},
            input="Reply with OK only.", max_output_tokens=512, store=False,
        )
        self._check_response(response)
        return {**report, "reply": response.output_text}

    async def _responses(self, output_limit: int, **arguments):
        async def check_input(client):
            if self.input_token_limit is None:
                return
            started = monotonic()
            body = {key: arguments[key] for key in _INPUT_COUNT_ARGUMENTS if key in arguments}
            if _small_text_input(body, self.input_token_limit):
                record_answer_event("model_input_screen", method="local_bytes", limit=self.input_token_limit,
                                    duration_s=round(monotonic() - started, 3))
                return
            count = await client.post(
                "/responses/input_tokens", cast_to=object,
                body=body,
            )
            input_tokens = count.get("input_tokens") if isinstance(count, dict) else None
            if type(input_tokens) is not int or input_tokens < 0:
                raise IncompleteModelResponse("input_token_count_unavailable")
            allowed = input_tokens <= self.input_token_limit
            record_answer_event("model_input_count", input_tokens=input_tokens, limit=self.input_token_limit,
                                allowed=allowed, duration_s=round(monotonic() - started, 2))
            if not allowed:
                raise ModelInputLimitExceeded(input_tokens, self.input_token_limit)

        checked = False

        async def send(client):
            nonlocal checked
            if not checked:
                await check_input(client)
                checked = True
            async with provider_call(self.billing_db, "openai", self.model) as meter:
                started = monotonic()
                response = await client.responses.create(**arguments)
                report = self._report(response, output_limit, monotonic() - started)
                if meter is not None:
                    meter.record_openai(report)
            return response, report

        async def send_backup(client, *, switched: bool):
            try:
                result = await send(client)
            except APIConnectionError as error:
                response_timeout = isinstance(error, APITimeoutError) and not isinstance(error.__cause__, httpx.ConnectTimeout)
                record_answer_event("proxy_failover", outcome="response_timeout" if response_timeout else "connection_failed")
                await notify_progress("proxy_timeout" if response_timeout else "proxy_failed")
                raise
            except APIStatusError as error:
                record_answer_event("proxy_failover", outcome="http_response", status=error.status_code)
                await notify_progress("proxy_responded")
                raise
            if switched:
                record_answer_event("proxy_failover", outcome="recovered")
                await notify_progress("proxy_restored")
            return result

        session = _PROXY_SESSION.get()
        if session is not None and (client := session.backup_clients.get(self.client)) is not None:
            return await send_backup(client, switched=False)
        try:
            return await send(self.client)
        except APIConnectionError as error:
            if self.backup_proxy is None or (
                isinstance(error, APITimeoutError) and not isinstance(error.__cause__, httpx.ConnectTimeout)
            ):
                raise
            retries = self.client.max_retries
            record_answer_event("proxy_failover", outcome="switching", retries=retries)
            LOGGER.warning("OpenAI connection failed after %s retries, trying the configured backup proxy", retries)
            await notify_progress("proxy_switch")
            backup = self.client.with_options(
                max_retries=0, http_client=DefaultAsyncHttpxClient(proxy=self.backup_proxy, trust_env=False),
            )
            if session is None:
                async with backup:
                    return await send_backup(backup, switched=True)
            await session.resources.enter_async_context(backup)
            session.backup_clients[self.client] = backup
            return await send_backup(backup, switched=True)

    def _report(self, response, output_limit: int, duration: float | None = None) -> dict:
        usage = response.usage
        input_details = usage.input_tokens_details if usage else None
        details = usage.output_tokens_details if usage else None
        report = {
            "provider": "openai",
            "endpoint": "/v1/responses",
            "duration_s": round(duration, 3) if duration is not None else None,
            "model": response.model or self.model,
            "response_id": response.id,
            "created_at": response.created_at,
            "web_search_calls": sum(item.type == "web_search_call" and getattr(item, "status", None) == "completed"
                                    for item in response.output),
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
            "incomplete_reason": getattr(response.incomplete_details, "reason", None),
        }
        LOGGER.info("Model response %s", report)
        record_answer_event("model_response", **report)
        return report

    def tool_result(self, call_id: str, output: str) -> dict:
        return {"type": "function_call_output", "call_id": call_id, "output": output}

    def _check_response(self, response) -> None:
        if response.status == "incomplete":
            raise IncompleteModelResponse(getattr(response.incomplete_details, "reason", None))
        if response.status != "completed":
            raise ValueError(f"Response status: {response.status}")
        fast = {"fast", "priority"}
        accepted = fast if self.service_tier in fast else {self.service_tier}
        if self.service_tier in fast | {"default", "ultrafast"} and response.service_tier not in accepted:
            raise ValueError(f"API served the request on tier {response.service_tier!r}")


@dataclass(frozen=True)
class DeepSeekProvider:
    client: AsyncOpenAI
    model: str
    reasoning_effort: str = "high"
    thinking: bool = True
    think_in_compact_replies: bool = False
    billing_currency: str = "USD"
    billing_db: str | None = field(default=None, repr=False)
    supports_web_search = False
    supports_public_search = True

    @property
    def requires_tool_reasoning_replay(self) -> bool:
        return self.thinking

    async def request(self, instructions: str, history: list[dict], tools: list[dict], *, compact: bool = False) -> ModelTurn:
        messages = [{"role": "system", "content": instructions}, *history]
        thinking = self.thinking and (not compact or self.think_in_compact_replies)
        if compact:
            output_limit = 8192 if thinking else (4500 if self.think_in_compact_replies else 800)
        else:
            output_limit = DEEPSEEK_OUTPUT_LIMIT // 2
        completion = await self._create(messages, tools, output_limit, thinking=thinking)
        if completion.choices and completion.choices[0].finish_reason == "length":
            retry_limit = min(output_limit * 2, DEEPSEEK_OUTPUT_LIMIT)
            LOGGER.info("DeepSeek output truncated at %d tokens, retrying the turn with %d", output_limit, retry_limit)
            record_answer_event("model_fallback", reason="max_output_tokens", max_output_tokens=retry_limit)
            completion = await self._create(messages, tools, retry_limit, thinking=thinking)
        choice = self._choice(completion)
        message = choice.message
        contaminated = contains_invalid_tool_markup(message.content)
        if contaminated and not message.tool_calls:
            record_answer_event("model_fallback", reason="invalid_tool_markup")
            # The broken response is neither parsed nor replayed. The retry
            # uses the original conversation and receives only a format hint.
            retry_messages = [*messages, {"role": "user", "content": (
                "上一次回复的格式无效。请重新处理上一个问题。需要工具时使用接口原生工具调用，"
                "不要把工具调用标记或参数输出为正文；不需要工具时直接给出正常答复。"
            )}]
            completion = await self._create(retry_messages, tools, output_limit, thinking=thinking)
            choice = self._choice(completion)
            message = choice.message
            contaminated = contains_invalid_tool_markup(message.content)
            if contaminated and not message.tool_calls:
                raise IncompleteModelResponse("invalid_tool_markup")
        replay = {"role": "assistant", "content": None if contaminated else message.content}
        reasoning = getattr(message, "reasoning_content", None)
        if reasoning is not None:
            replay["reasoning_content"] = "" if contains_invalid_tool_markup(reasoning) else reasoning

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
        return ModelTurn("" if contaminated else (message.content or ""), calls, [replay])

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
        async with provider_call(self.billing_db, "deepseek", "search") as meter:
            payload = await self.client.post(
                "/v1/tools/search",
                cast_to=object,
                body={"query": f"{terms[:127 - len(domains)]} {domains}", "count": 6, "need_content": False},
                options={"timeout": 12.0},
            )
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                raise ValueError("DeepSeek returned an invalid search response")
            if meter is not None:
                meter.record_search({"model": "search"}, currency=self.billing_currency)
            record_answer_event("search_response", provider="deepseek", currency=self.billing_currency)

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
            if not thinking and len(tools) == 1 and tools[0].get("name") == BATTLE_NAME:
                request["tool_choice"] = "required"
        async with provider_call(self.billing_db, "deepseek", self.model) as meter:
            started = monotonic()
            completion = await self.client.chat.completions.create(**request)
            usage = completion.usage
            cached = getattr(usage, "prompt_cache_hit_tokens", None)
            if cached is None and usage:
                cached = getattr(usage.prompt_tokens_details, "cached_tokens", None)
            report = {
                "model": completion.model or self.model,
                "response_id": completion.id,
                "duration_s": round(monotonic() - started, 3),
                "input_tokens": usage.prompt_tokens if usage else None,
                "output_tokens": usage.completion_tokens if usage else None,
                "reasoning_tokens": getattr(usage.completion_tokens_details, "reasoning_tokens", None) if usage else None,
                "effort": self.reasoning_effort if thinking else None,
                "cached_input_tokens": cached,
                "uncached_input_tokens": getattr(usage, "prompt_cache_miss_tokens", None),
                "created_at": completion.created,
                "max_output_tokens": max_tokens,
                "finish_reason": completion.choices[0].finish_reason if completion.choices else None,
            }
            if meter is not None:
                meter.record_deepseek(report, currency=self.billing_currency)
        record_answer_event("model_response", provider="deepseek", **report)
        return completion

    @staticmethod
    def _choice(completion):
        if not completion.choices:
            raise ValueError("DeepSeek returned no choices")
        choice = completion.choices[0]
        if choice.finish_reason == "length":
            raise IncompleteModelResponse("max_output_tokens")
        if choice.finish_reason not in {"stop", "tool_calls"}:
            raise ValueError(f"DeepSeek completion status: {choice.finish_reason}")
        return choice


def with_reasoning_effort(provider: ModelProvider, effort: str | None) -> ModelProvider:
    """Reuse the existing client with an immutable request-only provider."""
    if effort is None:
        return provider
    if isinstance(provider, OpenAIProvider):
        return replace(provider, reasoning_effort=effort)
    if isinstance(provider, DeepSeekProvider):
        return replace(provider, reasoning_effort=effort, thinking=True, think_in_compact_replies=True)
    raise ValueError("当前模型不支持单次推理强度设置。")
