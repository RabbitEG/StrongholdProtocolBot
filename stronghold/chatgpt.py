"""Personal ChatGPT plan access. No QQ routing or API-key fallback."""
import asyncio
import os
from contextlib import asynccontextmanager
from time import monotonic

import httpx
from openai import APIStatusError, AsyncOpenAI

from .answer_receipt import record_answer_event
from .chatgpt_auth import RESOURCE, ChatGPTSession
from .providers import MODEL_WAIT_SECONDS, IncompleteModelResponse, OpenAIProvider
from .settings import _openai_proxy


def _failure(code):
    if code == "subscription_sharing_usage_limit_exceeded":
        return RuntimeError("ChatGPT 订阅或应用额度已用完，请在 ChatGPT 设置中查看用量")
    if code == "subscription_sharing_usage_unavailable":
        return RuntimeError("暂时无法查询 ChatGPT 额度，请稍后重试")
    if code == "subscription_sharing_unsupported_capability":
        return RuntimeError("ChatGPT 订阅接口不支持这次请求的模型、参数或工具")
    return RuntimeError("ChatGPT 请求失败，未取得完整回复")


class ChatGPTProvider(OpenAIProvider):
    """Reuse Stronghold's Responses history, tool calls, results and citations."""

    async def _responses(self, output_limit, **arguments):
        # The plan endpoint rejects API Platform limits and tier selection.
        for field in ("max_output_tokens", "max_tool_calls", "service_tier"):
            arguments.pop(field, None)
        history = arguments["input"]
        if isinstance(history, str):
            history = [{"role": "user", "content": history}]
        arguments["input"] = [dict(item, role="developer") if item.get("role") == "system" else item
                              for item in history]
        tools = arguments.pop("tools", [])
        functions = [t for t in tools if t["type"] == "function"]
        grouped = [t for t in tools if t["type"] != "function"]
        if functions:
            grouped.append({"type": "namespace", "name": "stronghold",
                            "description": "卫戍协议资料查询和本地计算", "tools": functions})
        if grouped:
            arguments["tools"] = grouped
        started = monotonic()
        try:
            stream = await self.client.responses.create(**arguments, stream=True)
        except APIStatusError as error:
            if error.status_code in (401, 403):
                raise RuntimeError("ChatGPT 授权不可用，请检查订阅权限并重新登录") from None
            if str(error.code).startswith("subscription_sharing_"):
                raise _failure(error.code) from None
            raise
        async with stream:
            async for event in stream:
                if event.type == "response.completed":
                    response = event.response
                    self._check_response(response)
                    if any(item.type == "function_call" and getattr(item, "namespace", None) != "stronghold"
                           for item in response.output):
                        raise RuntimeError("ChatGPT 返回了未授权的工具命名空间")
                    usage = response.usage
                    report = dict(provider="chatgpt", model=response.model, status=response.status,
                                  duration_s=round(monotonic() - started, 3),
                                  input_tokens=usage.input_tokens if usage else None,
                                  output_tokens=usage.output_tokens if usage else None)
                    record_answer_event("model_response", **report)
                    return response, report
                if event.type == "response.failed":
                    raise _failure(getattr(event.response.error, "code", None))
                if event.type == "error":
                    raise _failure(event.code)
                if event.type == "response.incomplete":
                    raise IncompleteModelResponse(getattr(event.response.incomplete_details, "reason", None))
        raise IncompleteModelResponse("stream_interrupted")


async def models(session):
    token = await asyncio.to_thread(session.access_token)
    async with httpx.AsyncClient(proxy=session.proxy, timeout=20) as client:
        response = await client.get(RESOURCE + "/models", headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        return {item["slug"]: item["display_name"] for item in response.json()["models"]
                if item.get("visibility") == "list"}


@asynccontextmanager
async def open_chatgpt(session: ChatGPTSession, model: str, effort="low"):
    """Open a personal provider with per-request credential renewal."""
    if os.getenv("OPENAI_CUSTOM_HEADERS"):
        raise ValueError("使用 ChatGPT 订阅时请移除 OPENAI_CUSTOM_HEADERS")
    if model not in await models(session):
        raise ValueError("此账号没有该模型，请用 chatgpt models 查看可用模型")

    async def credential():
        return await asyncio.to_thread(session.access_token)

    async with AsyncOpenAI(api_key=credential, base_url=RESOURCE, max_retries=0,
                           timeout=httpx.Timeout(MODEL_WAIT_SECONDS, connect=8),
                           http_client=httpx.AsyncClient(proxy=session.proxy)) as client:
        client.organization = client.project = None
        yield ChatGPTProvider(client, model=model, service_tier="auto", reasoning_effort=effort)


async def run(options):
    from .assistant import Assistant, Conversation
    from .battle_engine import BattleEngine
    from .simulation_pool import simulation_pool
    from .store import KnowledgeStore

    session = ChatGPTSession(options.profile, proxy=_openai_proxy("OPENAI_PROXY_URL", None))
    try:
        if options.action == "login":
            await asyncio.to_thread(session.login, options.port)
            return "ChatGPT 已授权，配置名为 " + options.profile
        if options.action == "logout":
            if await asyncio.to_thread(session.logout):
                return "ChatGPT 已退出"
            return "本机已退出，远端撤销未确认。请在 ChatGPT 设置中断开连接。"
        if options.action == "models":
            return await models(session)
        async with open_chatgpt(session, options.model, options.effort) as provider:
            if options.action == "probe":
                return await provider.probe()
            try:
                engine = BattleEngine.configured()
            except ValueError:
                engine = None
            assistant = Assistant(provider, KnowledgeStore(os.getenv("STRONGHOLD_DB") or None),
                                  battle_engine=engine, public_search=False)
            try:
                with simulation_pool():
                    return await assistant._answer(options.question, Conversation())
            finally:
                await assistant.router.aclose()
    except httpx.HTTPStatusError as error:
        raise RuntimeError(f"ChatGPT 请求失败（HTTP {error.response.status_code}），请检查授权状态") from None
    except httpx.HTTPError:
        raise RuntimeError("ChatGPT 连接失败或中断") from None
