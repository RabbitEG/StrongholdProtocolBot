"""Process explicit commands from one OneBot group in arrival order."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from .answer_receipt import capture_answer_receipt
from .group_commands import COMMAND_SCHEMES, DEFAULT_COMMAND_SCHEME, CommandScheme, GroupCommand, parse_group_command, usage_for
from .group_help import help_card, help_text
from .help_html import help_html_pages
from .progress import capture_progress
from .reply_citations import without_citations
from .report_browser import ReportPageTooTall, render_report_pages
from .report_data import capture_charts
from .report_html import build_report_html, report_html_pages
from .report_image import Chart, render_report
from .report_layout import Report, capture_report, compose_report, text_report
from .usage import UsageTotals, measure_usage

if TYPE_CHECKING:
    from .assistant import Assistant
    from .group_memory import GroupMemory
    from .runtime_config import RuntimeConfig

Answer = Callable[[str, str, str], Awaitable[str]]
EVENT_PATH = "/onebot/v11/events"
_MAX_EVENT_BYTES = 128 * 1024
_DEDUP_SECONDS = 600
_DEDUP_LIMIT = 4096
_NOTICE_TIMEOUT_SECONDS = 2
_LONG_STAGE_SECONDS = 30
_RENDER_NOTICE_SECONDS = 8
_IMAGE_BATCH_SIZE = 2
_IMAGE_BATCH_TIMEOUT_SECONDS = 45
_IMAGE_READBACK_TIMEOUT_SECONDS = 5
_FORWARD_AFTER_PAGES = 6
_FORWARD_TIMEOUT_SECONDS = 120
_CALCULATING_NOTICE = "计算中……"
_ANALYZING_NOTICE = "分析中……"
_LOG = logging.getLogger(__name__)


@dataclass
class _Job:
    message_id: int
    user_id: str
    admin: bool
    owner: bool
    command: GroupCommand
    received_at: float
    reply_message_id: str | None = None
    queue_notice: asyncio.Task[None] | None = None
    pause_revision: tuple[int, int] = (0, 0)


def _qq_id(value: object) -> str:
    if type(value) in (int, str) and re.fullmatch(r"[1-9][0-9]{0,19}", str(value)):
        return str(value)
    return ""


def _message_id(value: object) -> str | None:
    if type(value) in (int, str) and re.fullmatch(r"-?[0-9]{1,19}", str(value)):
        return str(int(value))
    return None


def _plain_reply(text: str) -> str:
    text = re.sub(r"(?m)^#{1,6}[ \t]+", "", text)
    text = re.sub(r"(?m)^```[^\n]*\n?", "", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r"\1 \2", text)
    text = re.sub(r"\\(?:mathbf|text)\{([^{}]*)\}", r"\1", text)
    return re.sub(r"\\[()\[\]]", "", text).strip()


@dataclass
class _ReplyImages:
    pages: list[bytes]
    overview_html: str | None = None


def _image_segment(page: bytes) -> dict:
    return {"type": "image", "data": {"file": "base64://" + base64.b64encode(page).decode("ascii")}}


def _render_reply(report: Report, question: str, answer: str, charts: list[Chart], footer: str) -> _ReplyImages:
    title, conclusion, sections = compose_report(report, question, answer, charts)
    try:
        pages = report_html_pages(title, conclusion, sections, footer, metadata=report.metadata)
        try:
            images = render_report_pages(pages)
        except ReportPageTooTall as exc:
            _LOG.info("Report page exceeded the screenshot height, repaginating (%s)", exc)
            pages = report_html_pages(title, conclusion, sections, footer, metadata=report.metadata, compact=True)
            images = render_report_pages(pages)
        overview = None
        if len(pages) > _FORWARD_AFTER_PAGES and conclusion:
            long_report_title = title[:34].rstrip("，。？！ ") + "…" if not report.title and len(title) > 34 else title
            short = conclusion[:480].rstrip()
            overview = build_report_html(long_report_title, short + ("……" if len(conclusion) > 480 else ""),
                                         [], "", metadata=report.metadata)
        return _ReplyImages(images, overview_html=overview)
    except Exception as exc:
        _LOG.warning("Structured report rendering failed (%s: %s); components=%d charts=%d",
                     type(exc).__name__, exc, len(report.components), len(charts))
        return _ReplyImages([render_report(text_report(report, answer), charts, footer)])


def _render_help(scheme: CommandScheme, topic: str) -> list[bytes]:
    return render_report_pages(help_html_pages(*help_card(scheme, topic=topic), topic=topic))


def _group_command(event: object, bot_qq: str, allowed_group: str, scheme: CommandScheme) -> _Job | None:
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
    message_id = _message_id(event.get("message_id"))
    if not group_id or group_id != allowed_group or not user_id or user_id == bot_qq:
        return None
    if message_id is None:
        return None

    segments = event.get("message")
    if not isinstance(segments, list):
        return None
    mentioned = False
    mentioned_other = False
    text = []
    replies = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        data = segment.get("data")
        kind = segment.get("type")
        if kind == "reply":
            replies.append(_message_id(data.get("id")) if isinstance(data, dict) else None)
        if not isinstance(data, dict):
            continue
        if kind == "at":
            if _qq_id(data.get("qq")) == bot_qq:
                mentioned = True
            elif data.get("qq") is not None:
                mentioned_other = True
        if kind == "text" and isinstance(data.get("text"), str):
            text.append(data["text"])

    if not mentioned and (scheme.requires_mention or mentioned_other):
        return None
    command = parse_group_command("".join(text), scheme)
    if command is None:
        return None
    sender = event.get("sender")
    role = sender.get("role") if isinstance(sender, dict) else None
    reply_message_id = None
    if replies:
        # An empty ID distinguishes a broken quote from an unquoted request.
        reply_message_id = (replies[0] or "") if len(replies) == 1 else ""
    return _Job(
        int(message_id), user_id, role in ("owner", "admin"), role == "owner", command, monotonic(), reply_message_id,
    )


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
    usage_store: GroupMemory | None = None,
    service_store: GroupMemory | None = None,
    configuration: RuntimeConfig | None = None,
    command_scheme: CommandScheme | Callable[[], CommandScheme] = COMMAND_SCHEMES[DEFAULT_COMMAND_SCHEME],
    config_users: Collection[str] = (),
    bot_admin_users: Collection[str] = (),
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
    bot_admins = frozenset(map(_qq_id, bot_admin_users))
    if "" in bot_admins:
        raise ValueError("QQ_BOT_ADMIN_IDS 只能包含数字 QQ 号")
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

    async def bridge_request(action: str, payload: dict, *, timeout: float | None = None) -> tuple[bool | None, dict]:
        try:
            async with asyncio.timeout(timeout):
                response = await app.state.bridge.post(
                    action,
                    json=payload,
                    **({"timeout": timeout} if timeout is not None else {}),
                )
            response.raise_for_status()
            result = response.json()
            if isinstance(result, dict) and type(result.get("retcode")) is int:
                if result["retcode"] == 0:
                    data = result.get("data")
                    return True, data if isinstance(data, dict) else {}
                _LOG.warning("OneBot rejected %s (retcode %s)", action, result["retcode"])
                return False, {}
            _LOG.warning("OneBot returned an unexpected status for %s", action)
        except httpx.HTTPStatusError as exc:
            _LOG.warning("OneBot returned HTTP %s for %s", exc.response.status_code, action)
            if 400 <= exc.response.status_code < 500:
                return False, {}
        except (TimeoutError, httpx.HTTPError, ValueError) as exc:
            _LOG.warning("OneBot %s was not confirmed (%s)", action, type(exc).__name__)
        return None, {}

    async def group_action(
        action: str, payload: dict, *, timeout: float | None = None, exchange_id: int | None = None,
    ) -> tuple[bool | None, dict]:
        if not allowed_group:
            return False, {}
        delivered, data = await bridge_request(action, {**payload, "group_id": int(allowed_group)}, timeout=timeout)
        message_id = _message_id(data.get("message_id"))
        if delivered and exchange_id is not None and message_id is not None:
            try:
                active_memory = memory() if callable(memory) else memory
                if active_memory is not None:
                    await active_memory.bind_answer_message(allowed_group, exchange_id, message_id)
            except Exception as exc:
                _LOG.warning("Could not associate delivered answer with OneBot message (%s)", type(exc).__name__)
        return delivered, data

    async def send_group_message(
        segments: list[dict], *, timeout: float | None = None, exchange_id: int | None = None,
    ) -> bool | None:
        delivered, _ = await group_action(
            "send_group_msg", {"message": segments}, timeout=timeout, exchange_id=exchange_id,
        )
        return delivered

    async def send_group_text(text: str, *, timeout: float | None = None, exchange_id: int | None = None) -> None:
        await send_group_message(
            [{"type": "text", "data": {"text": text}}], timeout=timeout, exchange_id=exchange_id,
        )

    async def send_multi_image_message(pages: list[bytes], exchange_id: int | None) -> bool | None:
        delivered, data = await group_action(
            "send_group_msg", {"message": [_image_segment(page) for page in pages]}, exchange_id=exchange_id,
            timeout=_IMAGE_BATCH_TIMEOUT_SECONDS,
        )
        if delivered is not True:
            if delivered is False:
                _LOG.info("QQ rejected a %s-page message for exchange %s", len(pages), exchange_id)
            return delivered

        message_id = _message_id(data.get("message_id"))
        if message_id in (None, "0"):
            _LOG.info("QQ accepted %s pages for exchange %s without a message ID for readback", len(pages), exchange_id)
            return True
        read, archived = await bridge_request("get_msg", {"message_id": int(message_id)},
                                              timeout=_IMAGE_READBACK_TIMEOUT_SECONDS)
        sender, segments = archived.get("sender"), archived.get("message")
        if (read is not True or _message_id(archived.get("message_id")) != message_id
                or _qq_id(archived.get("group_id")) != allowed_group or not isinstance(sender, dict)
                or _qq_id(sender.get("user_id")) != account or not isinstance(segments, list)):
            _LOG.info("QQ accepted %s pages for exchange %s; readback unavailable", len(pages), exchange_id)
            return True

        received = sum(isinstance(segment, dict) and segment.get("type") == "image" for segment in segments)
        if received == len(pages):
            return True
        _LOG.warning("QQ stored %s of %s images for exchange %s", received, len(pages), exchange_id)
        recalled, _ = await bridge_request("delete_msg", {"message_id": int(message_id)}, timeout=_NOTICE_TIMEOUT_SECONDS)
        return False if recalled is True else None

    async def send_group_images(
        pages: list[bytes], *, exchange_id: int | None = None, unconfirmed: list[str] | None = None,
    ) -> bool | None:
        if _IMAGE_BATCH_SIZE < len(pages) <= _FORWARD_AFTER_PAGES:
            delivered = await send_multi_image_message(pages, exchange_id)
            if delivered is True:
                return True
            if delivered is None:
                _LOG.warning("QQ image delivery was not confirmed for exchange %s, pages 1–%s of %s",
                             exchange_id, len(pages), len(pages))
                if unconfirmed is not None:
                    unconfirmed.append(f"第 1–{len(pages)} 页")
                return None
            _LOG.info("Sending exchange %s in smaller batches after the %s-page attempt", exchange_id, len(pages))
        all_rejected = True
        for start in range(0, len(pages), _IMAGE_BATCH_SIZE):
            stop = min(start + _IMAGE_BATCH_SIZE, len(pages))
            segments = [_image_segment(page) for page in pages[start:stop]]
            delivered = await send_group_message(segments, exchange_id=exchange_id, timeout=_IMAGE_BATCH_TIMEOUT_SECONDS)
            all_rejected &= delivered is False
            if delivered is not True:
                _LOG.warning("QQ image delivery was not confirmed for exchange %s, pages %s–%s of %s",
                             exchange_id, start + 1, stop, len(pages))
                if unconfirmed is None:
                    return delivered
                unconfirmed.append(f"第 {start + 1}–{stop} 页" if stop > start + 1 else f"第 {stop} 页")
        return (False if all_rejected else None) if unconfirmed else True

    async def forward_report_pages(images: _ReplyImages, *, exchange_id: int | None) -> bool:
        if images.overview_html is None:
            return False
        nodes = []
        for page in images.pages:
            delivered, data = await bridge_request(
                "send_private_msg", {"user_id": int(account), "message": [_image_segment(page)]},
                timeout=_IMAGE_BATCH_TIMEOUT_SECONDS,
            )
            message_id = _message_id(data.get("message_id"))
            if delivered is not True or message_id in (None, "0") or any(n["data"]["id"] == message_id for n in nodes):
                return False
            nodes.append({"type": "node", "data": {"id": message_id}})

        try:
            [overview] = await asyncio.to_thread(render_report_pages, [images.overview_html])
        except Exception as exc:
            _LOG.warning("Report overview rendering failed (%s)", type(exc).__name__)
            return False
        overview_sent, overview_data = await group_action(
            "send_group_msg", {"message": [_image_segment(overview)]},
            timeout=_IMAGE_BATCH_TIMEOUT_SECONDS, exchange_id=exchange_id,
        )
        if overview_sent is False:
            return False
        delivered, data = await group_action("send_group_forward_msg", {
            "messages": nodes, "source": "卫戍协议详细报告", "summary": f"共 {len(nodes)} 页",
        }, timeout=_FORWARD_TIMEOUT_SECONDS, exchange_id=exchange_id)
        incomplete = False
        if delivered and (forward_id := data.get("forward_id")):
            read, archived = await bridge_request("get_forward_msg", {"message_id": str(forward_id)}, timeout=30)
            if read is True:
                messages = archived.get("messages")
                count = 0
                if isinstance(messages, list):
                    for item in messages:
                        content = item.get("content") if isinstance(item, dict) else None
                        count += isinstance(content, list) and any(
                            isinstance(segment, dict) and segment.get("type") == "image" for segment in content
                        )
                if count != len(nodes):
                    _LOG.warning("Merged report for exchange %s returned %s of %s image pages",
                                 exchange_id, count, len(nodes))
                    incomplete = True
        if delivered is True and not incomplete:
            return True
        # Remove only the messages we just sent, then send the original pages in order.
        for sent in (data, overview_data):
            if (message_id := _message_id(sent.get("message_id"))) not in (None, "0"):
                await bridge_request("delete_msg", {"message_id": message_id}, timeout=_NOTICE_TIMEOUT_SECONDS)
        return False

    async def send_stage(job: _Job, text: str) -> None:
        delivered = await send_group_message([
            {"type": "reply", "data": {"id": str(job.message_id)}},
            {"type": "text", "data": {"text": text}},
        ], timeout=_NOTICE_TIMEOUT_SECONDS)
        if delivered is False:
            await send_group_text(text, timeout=_NOTICE_TIMEOUT_SECONDS)

    def current_notice() -> str:
        return (processing_notice() if callable(processing_notice) else processing_notice).strip()

    def current_command_scheme() -> CommandScheme:
        return command_scheme() if callable(command_scheme) else command_scheme

    async def run_command(job: _Job, report: Report | None) -> str:
        command = job.command
        scheme = current_command_scheme()
        bot_admin = job.user_id in bot_admins
        can_manage = job.admin or bot_admin
        if command.name == "ask":
            if configuration is not None and (command.reasoning_effort is not None or job.reply_message_id is not None):
                return (await configuration.answer(
                    command.argument, allowed_group, job.user_id, reasoning_effort=command.reasoning_effort,
                    **({"reply_message_id": job.reply_message_id} if job.reply_message_id is not None else {}),
                )).strip()
            if job.reply_message_id is not None:
                active_memory = memory() if callable(memory) else memory
                if active_memory is not None:
                    return (await active_memory.answer(
                        command.argument, allowed_group, job.user_id, reply_message_id=job.reply_message_id,
                    )).strip()
            return (await answer(command.argument, allowed_group, job.user_id)).strip()
        if command.name == "invalid":
            return usage_for(command.argument, scheme)
        if command.name == "status":
            routing_status = configuration.status().get("jev_status") if configuration is not None else None
            return (f"正在处理 {scheme.prefix}status，后面还有 {app.state.queue.qsize()} 条请求。\n"
                    f"本群按顺序逐条处理。\n{routing_status or current_notice().removeprefix('正在处理｜')}".strip())
        if command.name in ("config", "config_set"):
            if configuration is None:
                return "这个实例暂时未开启群内配置。"
            title = "当前配置"
            if command.name == "config_set":
                if not (job.owner or bot_admin or job.user_id in config_operators):
                    return "群主和部署者授权的账号可以更改配置。"
                option, value = command.argument.split(maxsplit=1)
                try:
                    options = await configuration.set(option, value)
                except ValueError as error:
                    return str(error).replace("/config", scheme.render("/config"))
                scheme = current_command_scheme()
                title = "配置已保存，下条请求起生效"
            else:
                options = configuration.status()
            settings = "\n".join(f"{key}  {value}" for key, value in options.items())
            return f"{title}\n\n{settings}\n\n用 {scheme.render('/help')} 查看完整参数和指令示例。"
        active_memory = memory() if callable(memory) else memory
        if active_memory is None:
            return "这个实例暂时未配置群记忆。"
        if command.name.startswith("alias_"):
            if command.name != "alias_list" and not can_manage:
                return "群主、QQ 群管理员或 Bot 管理员可以维护别名。"
            try:
                return await active_memory.operator_aliases(
                    allowed_group, command.name, command.argument, author_id=job.user_id, prefix=scheme.prefix,
                )
            except ValueError as error:
                return str(error)
        if command.name in {"skill_list", "skill_set", "skill_delete"}:
            if command.name != "skill_list" and not can_manage:
                return "群主、QQ 群管理员或 Bot 管理员可以维护本群默认技能。"
            try:
                return await active_memory.skill_preferences(allowed_group, command.name, command.argument)
            except ValueError as error:
                return str(error)
        if command.name == "feedback":
            if command.exchange_id is None and job.reply_message_id == "":
                return f"无法识别引用的消息。请使用 {scheme.render('/feedback -id 答复编号 评价内容')}。"
            try:
                item = await active_memory.submit_feedback(
                    allowed_group, job.user_id, command.argument,
                    exchange_id=command.exchange_id,
                    reply_message_id=job.reply_message_id if command.exchange_id is None else None,
                )
            except ValueError as error:
                return str(error)
            status = {"pending": "待人工核验", "resolved": "已人工处理", "dismissed": "已标记为不采纳"}[item.status]
            return f"已记录反馈 #{item.id}，对应答复 #{item.exchange_id}，{status}。"
        if command.name == "new":
            if not can_manage:
                return "请由群主或管理员开启新的共享讨论。"
            session = await active_memory.start_group_context(allowed_group, job.user_id)
            return f"已开启第 {session} 段共享讨论。用 {scheme.render('/sessions')} 查编号，用 {scheme.render('/resume -id 编号')} 切回旧讨论。"
        if command.name == "resume":
            if not can_manage:
                return f"请由群主或管理员切换共享讨论。用 {scheme.render('/sessions')} 查看讨论。"
            number = int(command.argument)
            if not await active_memory.resume_group_context(allowed_group, number):
                return f"本群没有第 {number} 段讨论。用 {scheme.render('/sessions')} 查看可切换的编号。"
            return f"本群已切到第 {number} 段讨论。接下来用 {scheme.render('/ask 问题')} 继续这一段。"
        if command.name == "sessions":
            before = int(command.argument) if command.argument else None
            current, sessions = await active_memory.list_group_contexts(allowed_group, before=before, limit=9)
            summary = f"当前讨论 #{current}。群主或管理员可用 {scheme.render('/resume -id 编号')} 切换。"
            if not sessions:
                return f"{summary}\n这个范围内没有更早的讨论。"
            rows = []
            for session in sessions[:8]:
                question = " ".join((session.first_question or "").split())
                preview = question[:70] + "…" if len(question) > 70 else question
                status = "（当前）" if session.number == current else ""
                rows.append([f"#{session.number}{status}", preview or "还没有问答"])
            more = f"用 {scheme.render(f'/sessions -before {sessions[7].number}')} 查看更早的讨论。" if len(sessions) > 8 else ""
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
                return f"本群还没有保存知识。用 {scheme.render('/memory 知识、适用条件和来源')} 添加。"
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
            outcome = await active_memory.forget_memory(allowed_group, job.user_id, int(command.argument), admin=can_manage)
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

    async def send_help(command: GroupCommand) -> None:
        scheme = current_command_scheme()
        if command.name == "invalid":
            await send_group_text(usage_for("/help", scheme))
            return
        topic = command.argument
        if render_images:
            try:
                pages = await asyncio.to_thread(_render_help, scheme, topic)
            except Exception as exc:
                _LOG.warning("Help image rendering failed (%s)", type(exc).__name__)
            else:
                if await send_group_images(pages) is not False:
                    return
        await send_group_text(help_text(scheme, topic=topic))

    async def group_cost_footer(usage: UsageTotals) -> str:
        if usage_store is None:
            return ""
        try:
            total = await asyncio.to_thread(usage_store.record_group_usage, allowed_group, usage)
        except sqlite3.Error as exc:
            _LOG.warning("Group model usage could not be saved or read (%s)", type(exc).__name__)
            return "\n本群累计费用暂不可用"
        return "\n" + total.group_footer()

    async def reply(job: _Job) -> None:
        if job.command.is_help:
            await send_help(job.command)
            return
        started_at = monotonic()
        queue_seconds = started_at - job.received_at
        citations = job.command.name != "ask" or (show_citations() if callable(show_citations) else show_citations)
        interactive = job.command.name in ("ask", "memory_add")
        feedback = job.command.is_feedback
        plain_command = feedback or job.command.name.startswith(("alias_", "skill_")) or (
            job.command.name == "invalid" and job.command.argument in {"/alias", "/skill", "/yes", "/no"}
        )
        notice = current_notice()
        if job.command.reasoning_effort is not None:
            if configuration is None:
                await send_group_text("这个实例暂时未启用单次推理强度设置。")
                return
            try:
                notice = configuration.opening_notice(reasoning_effort=job.command.reasoning_effort)
            except ValueError as error:
                await send_group_text(str(error))
                return
        active_label = "正在整理群知识，完成后会发出结果。" if job.command.name == "memory_add" else _ANALYZING_NOTICE
        if interactive and notice:
            opening = notice
            if job.command.name == "memory_add":
                opening = ("正在整理群知识……" + notice.removeprefix("开始处理……") if notice.startswith("开始处理……")
                           else "正在整理群知识｜" + notice.removeprefix("正在处理｜"))
            await send_stage(job, opening)

        calculation_notified = False
        proxy_note = ""

        async def progress(stage: str) -> None:
            nonlocal active_label, calculation_notified, proxy_note
            if stage == "proxy_switch":
                proxy_note = "主线路重试 5 次仍未连通，已尝试备用代理。"
                if job.command.name == "ask":
                    await send_group_text("连接 OpenAI 重试 5 次后仍失败，正在尝试备用代理……",
                                          timeout=_NOTICE_TIMEOUT_SECONDS)
            elif stage == "proxy_restored":
                proxy_note = "主线路重试 5 次仍未连通，已通过备用代理继续处理。"
            elif stage == "proxy_failed":
                proxy_note = "主线路重试 5 次仍未连通，备用代理也连接失败。"
            elif stage == "proxy_timeout":
                proxy_note = "主线路重试 5 次仍未连通，使用备用代理等待接口响应时超时。"
            elif stage == "proxy_responded":
                proxy_note = "主线路重试 5 次仍未连通，已通过备用代理收到接口响应。"
            if stage == "reasoning":
                active_label = _ANALYZING_NOTICE
            elif stage == "calculating":
                active_label = _CALCULATING_NOTICE
                if not calculation_notified and interactive and notice:
                    calculation_notified = True
                    await send_group_text(active_label, timeout=_NOTICE_TIMEOUT_SECONDS)

        async def report_wait() -> None:
            await asyncio.sleep(_LONG_STAGE_SECONDS)
            if job.command.name == "memory_add":
                await send_stage(job, active_label)
            elif active_label != _CALCULATING_NOTICE:
                await send_group_text(active_label, timeout=_NOTICE_TIMEOUT_SECONDS)

        wait_notice = asyncio.create_task(report_wait()) if interactive and notice else None
        with measure_usage() as usage, capture_charts() as charts, capture_report(
            render_images and not plain_command, show_citations=citations,
        ) as report, capture_answer_receipt() as receipt:
            exchange_id = None
            cancelled = False
            try:
                with capture_progress(progress):
                    async with asyncio.timeout(answer_timeout):
                        output = await run_command(job, report)
                if not citations:
                    output = without_citations(output)
                if not output:
                    output = "这次没有得到可用的回答，请再问一次。"
                    receipt.failure = output
                elif job.command.name == "ask":
                    exchange_id = receipt.exchange_id
            except asyncio.CancelledError:
                cancelled = True
                output = receipt.failure or "Bot 停止处理，本次请求已取消。"
                receipt.failure = output
            except TimeoutError:
                _LOG.warning("Group answer timed out (optional end-to-end deadline=%s)", answer_timeout)
                output = "这次计算超时了，请再问一次。"
                receipt.failure = output
            except Exception as exc:
                _LOG.warning("Group command failed (%s)", type(exc).__name__)
                output = "这次处理遇到问题，请稍后再试。"
                receipt.failure = output
            finally:
                if wait_notice is not None:
                    wait_notice.cancel()
                    await asyncio.gather(wait_notice, return_exceptions=True)

        if plain_command and not cancelled:
            await send_group_text(output)
            return
        footer = usage.footer(monotonic() - job.received_at, exchange_id=exchange_id, queue_seconds=queue_seconds)
        if proxy_note:
            footer += "\n" + proxy_note
        footer += await group_cost_footer(usage.totals())
        if usage_store is not None and job.command.name == "ask" and (receipt.trace or exchange_id is not None):
            try:
                await asyncio.to_thread(
                    usage_store.record_answer_trace,
                    allowed_group, job.message_id, exchange_id, receipt.failure is None, receipt.trace,
                )
            except sqlite3.Error as exc:
                _LOG.warning("Could not save the group answer trace (%s)", type(exc).__name__)
        if report is not None and receipt.failure is None:
            if interactive and notice and monotonic() - started_at >= _RENDER_NOTICE_SECONDS:
                await send_group_text("正在生成回复……", timeout=_NOTICE_TIMEOUT_SECONDS)
            try:
                scheme = current_command_scheme()
                question = job.command.argument if job.command.name == "ask" else scheme.prefix + job.command.name.split("_")[0]
                images = await asyncio.to_thread(_render_reply, report, question, output, charts, footer)
            except Exception as exc:
                _LOG.warning("Report image rendering failed for exchange %s (%s: %s)", exchange_id, type(exc).__name__, exc)
            else:
                pages = images.pages
                _LOG.info("Rendered %s report pages for exchange %s", len(pages), exchange_id)
                if await forward_report_pages(images, exchange_id=exchange_id):
                    return
                unconfirmed = []
                delivered = await send_group_images(pages, exchange_id=exchange_id, unconfirmed=unconfirmed)
                if delivered is True:
                    return
                if delivered is None:
                    await send_group_text(
                        f"共 {len(pages)} 页。{'、'.join(unconfirmed)}未确认送达。\n\n{footer}",
                        exchange_id=exchange_id,
                    )
                    return
        body = output if receipt.failure is not None else text_report(report, output)
        await send_group_text(
            f"{_plain_reply(body)}\n\n{footer}", exchange_id=exchange_id,
            timeout=_NOTICE_TIMEOUT_SECONDS if cancelled else None,
        )
        if cancelled:
            raise asyncio.CancelledError

    async def process_queue(queue: asyncio.Queue[_Job]) -> None:
        while True:
            job = await queue.get()
            try:
                if job.queue_notice is not None:
                    await job.queue_notice
                if service_store is not None:
                    state = await asyncio.to_thread(service_store.bot_service_state, allowed_group)
                    if not state.accepting or job.pause_revision != state.pause_revision:
                        continue
                await reply(job)
            except Exception as exc:
                _LOG.warning("Queue worker skipped a failed reply (%s)", type(exc).__name__)
            finally:
                if job.queue_notice is not None and not job.queue_notice.done():
                    job.queue_notice.cancel()
                pending.discard(job.message_id)
                queue.task_done()

    async def control_service(job: _Job) -> None:
        if job.user_id not in bot_admins:
            return
        action = job.command.argument
        if action == "invalid":
            await send_group_text(usage_for("/bot", current_command_scheme()), timeout=_NOTICE_TIMEOUT_SECONDS)
            return
        if service_store is None:
            await send_group_text("此实例暂未配置服务开关。", timeout=_NOTICE_TIMEOUT_SECONDS)
            return
        try:
            if action:
                scope, value = action.split()
                await asyncio.to_thread(service_store.set_bot_service, allowed_group if scope == "group" else None,
                                        value == "on")
            state = await asyncio.to_thread(service_store.bot_service_state, allowed_group)
        except sqlite3.Error as exc:
            _LOG.warning("Could not access bot service switches (%s)", type(exc).__name__)
            await send_group_text("服务开关数据库暂时不可用，请查看服务器日志。", timeout=_NOTICE_TIMEOUT_SECONDS)
            return
        description = state.describe()
        if action.endswith(" off"):
            description += "\n已开始的请求会完成，排队请求将跳过。"
        await send_group_text(description, timeout=_NOTICE_TIMEOUT_SECONDS)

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

        job = _group_command(event, account, allowed_group, current_command_scheme())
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
        if job.command.name == "bot_control":
            await control_service(job)
            return Response(status_code=204)
        if service_store is not None:
            try:
                state = await asyncio.to_thread(service_store.bot_service_state, allowed_group)
            except sqlite3.Error as exc:
                _LOG.warning("Could not read bot service switches (%s)", type(exc).__name__)
                return Response(status_code=204)
            if not state.accepting:
                return Response(status_code=204)
            job.pause_revision = state.pause_revision
        if len(pending) >= max_pending:
            if job.command.is_help:
                return JSONResponse({"reply": "队列暂满，请稍后再查看帮助。", "auto_escape": True, "at_sender": False})
            with measure_usage() as usage:
                footer = usage.footer(monotonic() - now)
            footer += await group_cost_footer(usage.totals())
            return JSONResponse({"reply": f"当前待算的问题较多，请稍后再问。\n\n{footer}", "auto_escape": True, "at_sender": False})

        if pending and not (job.command.is_feedback or job.command.is_help):
            text = f"已排队｜前面还有 {len(pending)} 条请求。轮到时我会提示。"
            job.queue_notice = asyncio.create_task(send_stage(job, text))
        pending.add(key)
        app.state.queue.put_nowait(job)
        return Response(status_code=204)

    return app
