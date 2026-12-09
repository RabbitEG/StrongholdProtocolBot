"""Process explicit commands from one OneBot group in arrival order."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import re
from collections.abc import Awaitable, Callable, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from .group_commands import GroupCommand, help_card, parse_group_command, usage_for
from .progress import capture_progress
from .reply_citations import without_citations
from .report_browser import render_report_pages
from .report_data import capture_charts
from .report_html import report_html_pages
from .report_image import Chart, render_report
from .report_layout import Report, capture_report, compose_report, text_report
from .usage import measure_usage

if TYPE_CHECKING:
    from .assistant import Assistant
    from .runtime_config import RuntimeConfig

Answer = Callable[[str, str, str], Awaitable[str]]
EVENT_PATH = "/onebot/v11/events"
_MAX_EVENT_BYTES = 128 * 1024
_DEDUP_SECONDS = 600
_DEDUP_LIMIT = 4096
_NOTICE_TIMEOUT_SECONDS = 2
_LONG_STAGE_SECONDS = 30
_RENDER_NOTICE_SECONDS = 8
_LOG = logging.getLogger(__name__)


@dataclass
class _Job:
    message_id: int
    user_id: str
    admin: bool
    owner: bool
    command: GroupCommand
    received_at: float
    queue_notice: asyncio.Task[None] | None = None


def _qq_id(value: object) -> str:
    if type(value) in (int, str) and re.fullmatch(r"[1-9][0-9]{0,19}", str(value)):
        return str(value)
    return ""


def _plain_reply(text: str) -> str:
    text = re.sub(r"(?m)^#{1,6}[ \t]+", "", text)
    text = re.sub(r"(?m)^```[^\n]*\n?", "", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r"\1 \2", text)
    text = re.sub(r"\\(?:mathbf|text)\{([^{}]*)\}", r"\1", text)
    return re.sub(r"\\[()\[\]]", "", text).strip()


def _render_reply(report: Report, question: str, answer: str, charts: list[Chart], footer: str) -> list[bytes]:
    title, conclusion, sections = compose_report(report, question, answer, charts)
    try:
        return render_report_pages(report_html_pages(title, conclusion, sections, footer, metadata=report.metadata))
    except Exception as exc:
        _LOG.warning("Structured report rendering failed (%s); using static renderer", type(exc).__name__)
        return [render_report(text_report(report, answer), charts, footer)]


def _group_command(event: object, bot_qq: str, allowed_group: str) -> _Job | None:
    if not isinstance(event, dict):
        return None
    if (
        event.get("post_type") != "message"
        or event.get("message_type") != "group"
        or _qq_id(event.get("self_id")) != bot_qq
    ):
        return None

    group_id = _qq_id(event.get("group_id"))
    user_id = _qq_id(event.get("user_id"))
    message_id = event.get("message_id")
    if not group_id or group_id != allowed_group or not user_id or user_id == bot_qq:
        return None
    if type(message_id) not in (int, str) or not re.fullmatch(r"-?[0-9]{1,19}", str(message_id)):
        return None

    segments = event.get("message")
    if not isinstance(segments, list):
        return None
    mentioned = False
    text = []
    for segment in segments:
        if not isinstance(segment, dict) or not isinstance(segment.get("data"), dict):
            continue
        data = segment["data"]
        if segment.get("type") == "at" and _qq_id(data.get("qq")) == bot_qq:
            mentioned = True
        if segment.get("type") == "text" and isinstance(data.get("text"), str):
            text.append(data["text"])

    command = parse_group_command("".join(text)) if mentioned else None
    if command is None:
        return None
    sender = event.get("sender")
    role = sender.get("role") if isinstance(sender, dict) else None
    return _Job(int(message_id), user_id, role in ("owner", "admin"), role == "owner", command, monotonic())


def create_app(
    answer: Answer,
    *,
    bot_qq: str,
    onebot_api_url: str = "http://127.0.0.1:3000",
    onebot_api_token: str,
    onebot_post_secret: str,
    allowed_groups: Collection[str] = (),
    processing_notice: str | Callable[[], str] = "",
    memory: Assistant | Callable[[], Assistant] | None = None,
    configuration: RuntimeConfig | None = None,
    config_users: Collection[str] = (),
    show_citations: bool | Callable[[], bool] = False,
    max_pending: int = 16,
    answer_timeout: float | None = None,
    render_images: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Accept commands for the configured group and run one complete reply at a time."""
    account = _qq_id(bot_qq)
    if not account:
        raise ValueError("Bot account must be a numeric QQ ID")
    groups = tuple(map(_qq_id, allowed_groups))
    if len(groups) > 1 or "" in groups:
        raise ValueError("QQ_GROUP_IDS must contain at most one numeric QQ group ID")
    allowed_group = groups[0] if groups else ""
    config_operators = frozenset(map(_qq_id, config_users))
    if "" in config_operators:
        raise ValueError("QQ_CONFIG_USER_IDS 只能包含数字 QQ 号")
    if not onebot_api_token.strip() or not onebot_post_secret.strip():
        raise ValueError("Set both a OneBot API token and a webhook signing secret")
    if max_pending < 1 or (answer_timeout is not None and not answer_timeout > 0):
        raise ValueError("Choose positive workload limits and an answer timeout")

    url = urlsplit(onebot_api_url)
    if (
        url.scheme not in {"http", "https"}
        or url.hostname not in {"127.0.0.1", "::1", "localhost"}
        or url.username is not None
        or url.query
        or url.fragment
    ):
        raise ValueError("Use a loopback URL for the OneBot HTTP API")

    secret = onebot_post_secret.encode()
    pending: set[int] = set()
    recent: dict[int, float] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pending.clear()
        recent.clear()
        queue: asyncio.Queue[_Job] = asyncio.Queue(maxsize=max_pending)
        app.state.queue = queue
        async with httpx.AsyncClient(
            base_url=onebot_api_url,
            headers={"Authorization": f"Bearer {onebot_api_token}"},
            timeout=10,
            trust_env=False,
            transport=transport,
        ) as bridge:
            app.state.bridge = bridge
            worker = asyncio.create_task(process_queue(queue))
            try:
                yield
            finally:
                try:
                    async with asyncio.timeout(5):
                        await queue.join()
                except TimeoutError:
                    _LOG.info("Service shutdown interrupted %s queued or active replies", len(pending))
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                abandoned_notices = []
                while not queue.empty():
                    abandoned = queue.get_nowait()
                    if abandoned.queue_notice is not None:
                        abandoned.queue_notice.cancel()
                        abandoned_notices.append(abandoned.queue_notice)
                    queue.task_done()
                await asyncio.gather(*abandoned_notices, return_exceptions=True)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    async def send_group_message(segments: list[dict], *, timeout: float | None = None) -> bool | None:
        if not allowed_group:
            return False
        try:
            async with asyncio.timeout(timeout):
                response = await app.state.bridge.post(
                    "send_group_msg",
                    json={"group_id": int(allowed_group), "message": segments},
                )
            response.raise_for_status()
            result = response.json()
            if isinstance(result, dict) and type(result.get("retcode")) is int:
                if result["retcode"] == 0:
                    return True
                _LOG.warning("OneBot rejected a group reply")
                return False
            _LOG.warning("OneBot returned an unexpected reply status")
        except httpx.HTTPStatusError as exc:
            _LOG.warning("OneBot returned HTTP %s for a group reply", exc.response.status_code)
            if 400 <= exc.response.status_code < 500:
                return False
        except (TimeoutError, httpx.HTTPError, ValueError) as exc:
            _LOG.warning("Could not confirm group reply delivery (%s)", type(exc).__name__)
        return None

    async def send_group_text(text: str, *, timeout: float | None = None) -> None:
        await send_group_message([{"type": "text", "data": {"text": text}}], timeout=timeout)

    async def send_stage(job: _Job, text: str) -> None:
        delivered = await send_group_message([
            {"type": "reply", "data": {"id": str(job.message_id)}},
            {"type": "text", "data": {"text": text}},
        ], timeout=_NOTICE_TIMEOUT_SECONDS)
        if delivered is False:
            await send_group_text(text, timeout=_NOTICE_TIMEOUT_SECONDS)

    def current_notice() -> str:
        return (processing_notice() if callable(processing_notice) else processing_notice).strip()

    async def run_command(job: _Job, report: Report | None) -> str:
        command = job.command
        if command.name == "ask":
            return (await answer(command.argument, allowed_group, job.user_id)).strip()
        if command.name == "help":
            title, conclusion, sections = help_card()
            if report is not None:
                report.title, report.conclusion = title, conclusion
                report.components.update({f"help-{index}": part for index, part in enumerate(sections)})
                return conclusion
            commands = "\n".join(f"{syntax}  {use}" for syntax, use in sections[0]["rows"])
            return conclusion + "\n\n" + commands
        if command.name == "invalid":
            return usage_for(command.argument)
        if command.name == "status":
            return (f"正在处理 /status，后面还有 {app.state.queue.qsize()} 条请求。\n"
                    f"本群按顺序逐条处理。\n{current_notice().removeprefix('正在处理｜')}".strip())
        if command.name in ("config", "config_set"):
            if configuration is None:
                return "这个实例暂时未开启群内配置。"
            title = "当前配置"
            if command.name == "config_set":
                if not job.owner and job.user_id not in config_operators:
                    return "群主和部署者授权的账号可以更改配置。"
                option, value = command.argument.split(maxsplit=1)
                try:
                    options = await configuration.set(option, value)
                except ValueError as error:
                    return str(error)
                title = "配置已保存，下条请求起生效"
            else:
                options = configuration.status()
            settings = "\n".join(f"{key}  {value}" for key, value in options.items())
            examples = (
                "修改示例\n/config workers 32\n/config model gpt-6.2-sol\n/config reasoning high\n"
                "/config provider openai\n/config mode local\n/config jev shadow\n"
                "/config citations off\n"
                "服务档位 /config tier default，DeepSeek 思考 /config thinking on。"
            )
            return f"{title}\n\n{settings}\n\n{examples}"
        active_memory = memory() if callable(memory) else memory
        if active_memory is None:
            return "这个实例暂时未配置群记忆。"
        if command.name == "new":
            if not job.admin:
                return "请由群主或管理员开启新的共享讨论。"
            session = await active_memory.start_group_context(allowed_group, job.user_id)
            return f"已开启第 {session} 段共享讨论。用 /sessions 查编号，用 /resume 编号切回旧讨论。"
        if command.name == "resume":
            if not job.admin:
                return "请由群主或管理员切换共享讨论。用 /sessions 可以查看讨论。"
            number = int(command.argument)
            if not await active_memory.resume_group_context(allowed_group, number):
                return f"本群没有第 {number} 段讨论。用 /sessions 查看可切换的编号。"
            return f"本群已切到第 {number} 段讨论。接下来用 /ask 继续这一段。"
        if command.name == "sessions":
            before = int(command.argument) if command.argument else None
            current, sessions = await active_memory.list_group_contexts(allowed_group, before=before, limit=9)
            summary = f"当前讨论 #{current}。群主或管理员可用 /resume 编号切换。"
            if not sessions:
                return f"{summary}\n这个范围内没有更早的讨论。"
            rows = []
            for session in sessions[:8]:
                question = " ".join((session.first_question or "").split())
                preview = question[:70] + "…" if len(question) > 70 else question
                status = "（当前）" if session.number == current else ""
                rows.append([f"#{session.number}{status}", preview or "还没有问答"])
            more = f"用 /sessions {sessions[7].number} 查看更早的讨论。" if len(sessions) > 8 else ""
            if report is not None:
                report.title, report.conclusion = "群讨论记录", summary
                report.components["sessions"] = {
                    "kind": "table", "headers": ["讨论", "第一个问题"], "rows": rows, "note": more,
                }
                return summary + ("\n" + more if more else "")
            details = "\n".join(f"{number}  {question}" for number, question in rows)
            return "\n\n".join(filter(None, (summary, details, more)))
        if command.name == "memory_list":
            notes = await active_memory.memory_notes(allowed_group, command.argument[:240])
            if not notes:
                if command.argument:
                    return "没有找到匹配的本群知识。"
                return "本群还没有保存知识。用 @Bot /memory 知识、适用条件和来源 添加。"
            if re.fullmatch(r"#[0-9]{1,18}", command.argument):
                note = notes[0]
                parts = [f"#{note.id} {note.title} · 待核验", note.body]
                if note.organized and note.body != note.original_text:
                    parts.append("投稿原文\n" + note.original_text)
                if note.source_urls:
                    parts.append("投稿来源\n" + "\n".join(note.source_urls))
                return "\n\n".join(parts)
            rows = []
            for note in notes:
                rows.append(f"#{note.id} {note.title}\n{note.body[:180]}")
            return "本群近期知识（待核验）\n\n" + "\n\n".join(rows)
        if command.name == "memory_forget":
            outcome = await active_memory.forget_memory(allowed_group, job.user_id, int(command.argument), admin=job.admin)
            return {
                "deleted": f"已删除记忆 #{command.argument}。",
                "forbidden": "这条知识由其他成员提交，可请提交人、群主或管理员删除。",
                "missing": f"本群没有记忆 #{command.argument}。",
            }[outcome]
        if command.name == "memory_add":
            try:
                note = await active_memory.remember(command.argument, allowed_group, job.user_id)
            except ValueError as error:
                return str(error)
            label = "已保存群知识" if note.organized else "已保存投稿原文"
            return f"{label} #{note.id}《{note.title}》 · 待核验\n\n{note.body}"
        raise ValueError("Unknown group command")

    async def reply(job: _Job) -> None:
        started_at = monotonic()
        queue_seconds = started_at - job.received_at
        citations = job.command.name != "ask" or (show_citations() if callable(show_citations) else show_citations)
        interactive = job.command.name in ("ask", "memory_add")
        notice = current_notice()
        active_label = "正在整理群知识" if job.command.name == "memory_add" else "正在核对资料并分析"
        if interactive and notice:
            opening = notice if job.command.name == "ask" else "正在整理群知识｜" + notice.removeprefix("正在处理｜")
            await send_stage(job, opening)

        emitted: set[str] = set()

        async def progress(stage: str) -> None:
            nonlocal active_label
            if stage == "reasoning":
                active_label = "正在整理数值结果" if "calculating" in emitted else "正在分析问题"
            elif stage == "calculating":
                active_label = "正在运行数值计算"
                if stage not in emitted:
                    emitted.add(stage)
                    if interactive and notice:
                        await send_stage(job, active_label + "，结果出来后会继续整理。")

        async def report_wait() -> None:
            await asyncio.sleep(_LONG_STAGE_SECONDS)
            await send_stage(job, active_label + "，完成后会发出结果。")

        wait_notice = asyncio.create_task(report_wait()) if interactive and notice else None
        with measure_usage() as usage, capture_charts() as charts, capture_report(
            render_images, show_citations=citations,
        ) as report:
            try:
                with capture_progress(progress):
                    async with asyncio.timeout(answer_timeout):
                        output = await run_command(job, report)
                if not citations:
                    output = without_citations(output)
                if not output:
                    output = "这次没有得到可用的回答，请再问一次。"
            except TimeoutError:
                _LOG.warning("Group answer timed out (optional end-to-end deadline=%s)", answer_timeout)
                output = "这次计算超时了，请再问一次。"
            except Exception as exc:
                _LOG.warning("Group command failed (%s)", type(exc).__name__)
                output = "这次处理遇到问题，请稍后再试。"
            finally:
                if wait_notice is not None:
                    wait_notice.cancel()
                    await asyncio.gather(wait_notice, return_exceptions=True)

        footer = usage.footer(monotonic() - job.received_at)
        if queue_seconds >= 0.5:
            footer += f" · 排队 {queue_seconds:.1f} 秒"
        if report is not None:
            if interactive and notice and monotonic() - started_at >= _RENDER_NOTICE_SECONDS:
                await send_stage(job, "正在生成回复图片。")
            try:
                question = job.command.argument if job.command.name == "ask" else f"/{job.command.name.split('_')[0]}"
                pages = await asyncio.to_thread(_render_reply, report, question, output, charts, footer)
            except Exception as exc:
                _LOG.warning("Report image rendering failed (%s)", type(exc).__name__)
            else:
                segments = [
                    {"type": "image", "data": {"file": "base64://" + base64.b64encode(page).decode("ascii")}}
                    for page in pages
                ]
                delivered = await send_group_message(segments)
                if delivered is not False:
                    return
        await send_group_text(f"{_plain_reply(text_report(report, output))}\n\n{footer}")

    async def process_queue(queue: asyncio.Queue[_Job]) -> None:
        while True:
            job = await queue.get()
            try:
                if job.queue_notice is not None:
                    await job.queue_notice
                await reply(job)
            except Exception as exc:
                _LOG.warning("Queue worker skipped a failed reply (%s)", type(exc).__name__)
            finally:
                pending.discard(job.message_id)
                queue.task_done()

    @app.get("/healthz", status_code=204)
    async def health() -> Response:
        return Response(status_code=204)

    @app.post(EVENT_PATH, status_code=204)
    async def on_event(request: Request) -> Response:
        if _qq_id(request.headers.get("x-self-id")) != account:
            raise HTTPException(403, "Unexpected OneBot account")

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > _MAX_EVENT_BYTES:
                raise HTTPException(413, "OneBot event is too large")
            body.extend(chunk)
        expected = b"sha1=" + hmac.digest(secret, body, "sha1").hex().encode("ascii")
        signature = request.headers.get("x-signature", "").encode("latin-1")
        if not hmac.compare_digest(signature, expected):
            raise HTTPException(403, "Invalid OneBot event signature")

        try:
            event = json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(400, "Invalid OneBot event JSON") from exc

        job = _group_command(event, account, allowed_group)
        if job is None:
            return Response(status_code=204)

        key, now = job.message_id, job.received_at
        while recent and next(iter(recent.values())) <= now:
            del recent[next(iter(recent))]
        if key in recent or key in pending:
            return Response(status_code=204)
        if len(recent) >= _DEDUP_LIMIT:
            del recent[next(iter(recent))]
        recent[key] = now + _DEDUP_SECONDS
        if len(pending) >= max_pending:
            with measure_usage() as usage:
                footer = usage.footer(monotonic() - now)
            return JSONResponse({"reply": f"当前待算的问题较多，请稍后再问。\n\n{footer}", "auto_escape": True, "at_sender": False})

        if pending:
            text = f"已排队｜前面还有 {len(pending)} 条请求。轮到时我会提示。"
            job.queue_notice = asyncio.create_task(send_stage(job, text))
        pending.add(key)
        app.state.queue.put_nowait(job)
        return Response(status_code=204)

    return app
