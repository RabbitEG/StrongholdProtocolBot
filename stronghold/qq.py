"""Authenticate OneBot events once. Each group has its own bounded research queue."""

from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable, Collection
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from dataclasses import dataclass, field, replace
from time import monotonic, time
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from .answer_receipt import capture_answer_receipt
from .ban_codes import decode as decode_bans, match_scope
from .ban_upload import BanUploads
from .cancellation import Cancellation, cancellation_scope
from .case_details import TABLE_ID as CASE_TABLE_ID
from .config_dialog import EXTRA_ACTIONS, ConfigDialog, config_values, model_path
from .config_profiles import PROFILES, config_prompt, export_settings, profile_key, resolve_settings
from .group_commands import COMMAND_SCHEMES, DEFAULT_COMMAND_SCHEME, CommandScheme, GroupCommand, parse_group_command, usage_for
from .group_help import help_card, help_text
from .help_html import help_html_pages
from .progress import capture_progress
from .progress_summary import ProgressSummary
from .reply_citations import without_citations
from .report_browser import ReportBrowserError, ReportPageTooTall, render_report_pages, render_report_pdf
from .report_files import images_to_pdf, upload_pdf
from .report_data import capture_charts, current_case_charts
from .report_html import report_html_pages
from .report_image import Chart, render_report
from .report_layout import Report, capture_report, compose_report, text_report
from .saved_teams import SavedTeams
from .runtime_config import ASK_OPENING_NOTICE, CONFIG_OPTIONS, DEFAULT_REPORT_IMAGE_LIMIT, ConfigError, RuntimeConfig
from .usage import UsageTotals, measure_usage
from .report_snapshot import dump_report, load_report
from .tasks import ReplacementUnavailable, TaskStore, Ticket, task_cost, commit_in_thread
from .task_context import task_context
from .task_delivery import Publication, split_text

if TYPE_CHECKING:
    from .assistant import Assistant
    from .group_memory import GroupMemory

Answer = Callable[[str, str, str], Awaitable[str]]
EVENT_PATH = "/onebot/v11/events"
_MAX_EVENT_BYTES = 128 * 1024
_DEDUP_SECONDS = 600
_DEDUP_LIMIT = 4096
_NOTICE_TIMEOUT_SECONDS = 2
_RECEIPT_TIMEOUT_SECONDS = 12
_RECEIPT_DELAYS = (3, 12, 45, 60)
_POKE_COOLDOWN_SECONDS = 5
_AUTO_POKE_SECONDS = 180
_MAX_MESSAGE_IMAGE_BYTES = 4 * 1024 * 1024
_IMAGE_BATCH_TIMEOUT_SECONDS = 45
_IMAGE_READBACK_TIMEOUT_SECONDS = 5
_CHINESE_DIGITS = "零一二三四五六七八九"
_MEMORY_NOTICE = "让我来看看log。"
_QUEUE_NOTICE_PREFIX = "动力层的基站故障了，人事部有简历非要我当面看，后勤部要升级终端，华法琳找我也有事……"
_QUEUE_FULL_NOTICE = _QUEUE_NOTICE_PREFIX + "博士，能不能麻烦你把办公室灯光调暗点，我补五分钟觉再帮你……呜……"
_LOG = logging.getLogger(__name__)
_RESTRICTED = "本群仅限部署者指定的账号修改配置或临时调整模型。请直接提问，去掉模型参数。"


def _sent_time(event, arrived):
    """OneBot time is Unix seconds. Some bridges expose a millisecond timestamp."""
    for key in ("time_ms", "timestamp_ms", "time", "message_time", "timestamp"):
        raw = event.get(key)
        if isinstance(raw, bool):
            continue
        try:
            stamp = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if key.endswith("_ms") or stamp >= 1e12:
            stamp /= 1000
        if 0 < stamp < 1e11:
            return stamp
    return arrived


@dataclass
class _Job:
    message_id: int
    user_id: str
    admin: bool
    owner: bool
    command: GroupCommand
    received_at: float
    reply_message_id: str | None = None
    queue_notice: asyncio.Task[str | None] | None = None
    pause_revision: tuple[int, int] = (0, 0)
    ticket: Ticket | None = None
    recovered: bool = False
    progress: ProgressSummary = field(default_factory=ProgressSummary)
    worker: asyncio.Task | None = None
    stop: Cancellation = field(default_factory=Cancellation)
    arrived: float = field(default_factory=time)
    sent_at: float = 0
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    started_at: float | None = None
    publishing: bool = False
    parked: bool = False
    reacquiring: bool = False
    ban_images: tuple[dict, ...] = ()
    ban_result_code: str = ""
    ban_selected: bool = False
    preview_layers: dict[str, int] = field(default_factory=dict)
    preview_confirmed: bool = False
    replacing: _Job | None = None

    @property
    def running(self):
        return self.started_at is not None

    @property
    def uses_model(self) -> bool:
        return self.command.name in {"ask", "memory_add"} and (not self.ticket or self.ticket.operation == "answer")

    def status(self, ahead: int) -> str:
        return self.progress.describe(monotonic(), self.received_at, ahead)

    def poke_status(self, ahead: int = 0) -> str:
        prefix = f"T{self.ticket.id} · " if self.ticket else ""
        return prefix + self.status(ahead)


class _GroupJobs:
    """Bound parallel research without holding up local commands. Never preempt a running answer for a late event."""

    def __init__(self, pending, workers=1):
        self.workers = workers
        self.pending = pending
        self.local_locks = {name: asyncio.Lock() for name in
                            ("config", "alias", "skill", "memory", "feedback", "context", "appendix")}
        self.live = set()
        self.idle = asyncio.Event()
        self.idle.set()

    def qsize(self):
        return sum(not job.running for job in self.pending.values())

    async def join(self):
        await self.idle.wait()

    def _advance(self):
        free = self.workers - sum(j.running and not j.parked for j in self.pending.values())
        for item in self.pending.values():
            if free <= 0:
                break
            if (not item.running or item.reacquiring) and not item.stop.stopped:
                item.started_at = item.started_at or time()
                item.parked = item.reacquiring = False
                item.ready.set()
                free -= 1

    def start(self, job, handler):
        # Publishing changes the ticket operation to send, but it still owns its slot.
        uses_model = job.uses_model

        async def run():
            if uses_model:
                await job.ready.wait()
                # A preceding settings write must finish before taking a client snapshot.
                async with self.local_locks["config"]:
                    pass
                await handler(job)
            else:
                family = job.command.name.split("_", 1)[0]
                if family in {"new", "resume", "sessions"}:
                    family = "context"
                if family in self.local_locks:
                    async with self.local_locks[family]:
                        await handler(job)
                else:
                    await handler(job)

        def finished(task):
            if job.queue_notice is not None and not job.queue_notice.done():
                job.queue_notice.cancel()
            if uses_model:
                self.pending.pop(job.message_id, None)
                self._advance()
            self.live.discard(task)
            if not self.live:
                self.idle.set()

        ahead = 0
        if uses_model:
            # Keep one ordering for execution, task status, pokes and admission notices.
            ordered = sorted([*self.pending.values(), job], key=lambda j: (not j.running, j.sent_at, j.arrived))
            self.pending.clear()
            self.pending.update((item.message_id, item) for item in ordered)
            ahead = list(self.pending).index(job.message_id)
            self._advance()
        self.idle.clear()
        job.worker = asyncio.create_task(run())
        self.live.add(job.worker)
        job.worker.add_done_callback(finished)
        return 0 if job.running else ahead


def _qq_id(value: object) -> str:
    if type(value) in (int, str) and re.fullmatch(r"[1-9][0-9]{0,19}", str(value)):
        return str(value)
    return ""


def _message_id(value: object) -> str | None:
    if type(value) in (int, str) and re.fullmatch(r"-?[0-9]{1,19}", str(value)):
        return str(int(value))
    return None


def _chinese_number(number: int) -> str:
    if number < 10:
        return _CHINESE_DIGITS[number]

    unit, name = next((unit, name) for unit, name in (
        (100_000_000, "亿"), (10_000, "万"), (1000, "千"), (100, "百"), (10, "十"),
    ) if number >= unit)
    leading, remainder = divmod(number, unit)
    prefix = "两" if leading == 2 and unit > 10 else _chinese_number(leading)
    if not remainder:
        return prefix + name
    zero = "零" if remainder < unit // 10 else ""
    return prefix + name + zero + _chinese_number(remainder)


def _plain_line(text: str) -> str:
    text = re.sub(r"(?m)^#{1,6}[ \t]+", "", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)", r"\1 \2", text)
    text = re.sub(r"\\(?:mathbf|text)\{([^{}]*)\}", r"\1", text)
    return re.sub(r"\\[()\[\]]", "", text)


def _compact_text(text: str, *, plain: bool = False) -> str:
    """Remove blank lines in QQ prose, preserving literal lines inside fenced examples."""
    lines = []
    fence = ""
    for line in text.splitlines():
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence = ""
                if plain:
                    continue
            lines.append(line)
        elif marker := re.match(r"(`{3,}|~{3,})", stripped):
            fence = marker[1]
            if not plain:
                lines.append(line)
        elif stripped:
            rendered = _plain_line(line) if plain else line
            if rendered.strip():
                lines.append(rendered)
    return "\n".join(lines)


def _plain_reply(body: str, footer: str) -> str:
    return "\n".join(filter(None, (_compact_text(body, plain=True), _compact_text(footer))))


@dataclass
class _ReplyImages:
    pages: list[bytes]
    pdf: bytes | None = None
    title: str = ""


def _image_segment(page: bytes) -> dict:
    return {"type": "image", "data": {"file": "base64://" + base64.b64encode(page).decode("ascii")}}


def _render_documents(pages: list[str], image_limit: int) -> _ReplyImages:
    # Check page count before producing any PNGs. The byte budget is for one QQ message.
    if len(pages) <= image_limit:
        try:
            images = render_report_pages(pages)
        except ReportPageTooTall:
            raise
        except ReportBrowserError as exc:
            _LOG.info("PNG unavailable, trying PDF (%s)", exc)
        else:
            if sum(map(len, images)) <= _MAX_MESSAGE_IMAGE_BYTES:
                return _ReplyImages(images)
    return _ReplyImages([], pdf=render_report_pdf(pages))


def _render_reply(report: Report, question: str, answer: str, charts: list[Chart], footer: str,
                  image_limit: int = DEFAULT_REPORT_IMAGE_LIMIT, *, edition="", details=False) -> _ReplyImages:
    if component := report.components.get("operator-sheet"):
        from .operator_card import pages as sheet_pages
        try:
            for compact in (False, True):
                try:
                    documents = sheet_pages(component["sheet"], report.conclusion, footer,
                                            citations=report.show_citations, compact=compact)
                    result = _render_documents(documents, image_limit)
                    result.title = report.title
                    return result
                except ReportPageTooTall:
                    if compact:
                        raise
        except (ValueError, TypeError, KeyError) as exc:
            _LOG.warning("Operator sheet fallback (%s)", type(exc).__name__)
    title, conclusion, sections = compose_report(report, question, answer, charts)
    # compose_report may use the raw question as a display fallback. Don't export it into QQ's file index.
    fallback = (question.strip() if report.show_citations else without_citations(question)).replace("\n", " ")[:64]
    file_title = title if report.title.strip() or title != fallback else ""
    if edition:
        from .appendix import report_sections
        sections = report_sections(sections, details)
        if details:
            title, conclusion = edition + " · 实验明细", title
            file_title = f"{file_title} · {title}" if file_title else title
    try:
        pages = report_html_pages(title, conclusion, sections, footer, metadata=report.metadata)
        try:
            result = _render_documents(pages, image_limit)
        except ReportPageTooTall as exc:
            _LOG.info("Report page exceeded the height limit, repaginating (%s)", exc)
            pages = report_html_pages(title, conclusion, sections, footer, metadata=report.metadata, compact=True)
            result = _render_documents(pages, image_limit)
    except Exception as exc:
        _LOG.warning("Structured report rendering failed (%s: %s); components=%d charts=%d",
                     type(exc).__name__, exc, len(report.components), len(charts))
        image = render_report(text_report(report, answer, details=details), charts, footer)
        if len(image) > _MAX_MESSAGE_IMAGE_BYTES:
            return _ReplyImages([], pdf=images_to_pdf([image]), title=file_title)
        return _ReplyImages([image], title=file_title)
    result.title = file_title
    return result


def _render_help(scheme: CommandScheme, topic: str, image_limit: int, restricted: bool = False) -> _ReplyImages:
    card = help_card(scheme, topic=topic, restricted=restricted)
    result = _render_documents(help_html_pages(*card, topic=topic), image_limit)
    result.title = card[0]
    return result


def _group_command(
    event: object, bot_qq: str, allowed_group: str, scheme: CommandScheme,
    dialogs: dict[str, ConfigDialog] | None = None, uploads: BanUploads | None = None,
) -> _Job | None:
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
    pictures = []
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
        if kind == "image":
            pictures.append(data)
        if kind == "at":
            if _qq_id(data.get("qq")) == bot_qq:
                mentioned = True
            elif data.get("qq") is not None:
                mentioned_other = True
        if kind == "text" and isinstance(data.get("text"), str):
            text.append(data["text"])

    content = "".join(text).strip()
    command = None
    if mentioned or not (scheme.requires_mention or mentioned_other):
        command = parse_group_command(content, scheme)
    if (not content and pictures and not mentioned_other and uploads and uploads.pending(user_id)):
        command = GroupCommand("ban_image")
    if command is None and dialogs and not mentioned_other:
        dialog = dialogs.get(user_id)
        if dialog and monotonic() >= dialog.expires:
            del dialogs[user_id]
            dialog = None
        if dialog and dialog.prompt_id and (not replies or replies == [dialog.prompt_id]):
            if (mentioned or replies or not scheme.requires_mention) and dialog.accepts(content.lower()):
                command = GroupCommand("config_reply", content if dialog.step == "import" and content.startswith(("{", "```")) else content.lower())
                replies = [dialog.prompt_id]
    if command is None:
        return None
    sender = event.get("sender")
    role = sender.get("role") if isinstance(sender, dict) else None
    reply_message_id = None
    if replies:
        # An empty ID distinguishes a broken quote from an unquoted request.
        reply_message_id = (replies[0] or "") if len(replies) == 1 else ""
    arrived = time()
    return _Job(
        int(message_id), user_id, role in ("owner", "admin"), role == "owner", command, monotonic(), reply_message_id,
        arrived=arrived, sent_at=_sent_time(event, arrived),
        ban_images=tuple(pictures) if command.name in {"ban", "ban_image"} else (),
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
    task_memory: GroupMemory | None = None,
    research: bool = False,
    configuration: RuntimeConfig | None = None,
    command_scheme: CommandScheme | Callable[[], CommandScheme] = COMMAND_SCHEMES[DEFAULT_COMMAND_SCHEME],
    config_users: Collection[str] = (),
    bot_admin_users: Collection[str] = (),
    config_user: str = "",
    peer_apps: Collection[FastAPI] = (),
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
    if config_user and not _qq_id(config_user):
        raise ValueError("独立群须指定唯一配置账号")
    peers = {}
    for peer in peer_apps:
        group = peer.state.group_id
        if (not group or not allowed_group or group == allowed_group or group in peers
                or peer.state.account != account or not peer.state.restricted or peer.state.has_peers):
            raise ValueError("独立群必须按同账号、不重复的群号单独配置")
        peers[group] = peer
    config_operators = frozenset(map(_qq_id, config_users))
    config_dialogs: dict[str, ConfigDialog] = {}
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
    tasks = TaskStore(task_memory, account, allowed_group) if task_memory and allowed_group else None
    uploads = BanUploads(task_memory or usage_store, account, allowed_group)
    teams = SavedTeams(task_memory or usage_store or service_store, account, allowed_group)
    team_lock = asyncio.Lock()
    # Only model requests appear in the progress list, in execution order.
    pending: dict[int, _Job] = {}
    poke_until: dict[str, float] = {}
    recent: dict[int, float] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.admission = asyncio.Lock()
        uploads.waiting.clear()
        uploads.selecting.clear()
        pending.clear()
        poke_until.clear()
        recent.clear()
        queue = _GroupJobs(pending, workers=3 if research and tasks else 1)
        app.state.queue = queue
        async with AsyncExitStack() as stack:
            stack.enter_context(tasks.worker_lock() if tasks else nullcontext())
            await stack.enter_async_context(client_lifetime(app, queue))
            for peer in peers.values():
                await stack.enter_async_context(peer.router.lifespan_context(peer))
            yield

    @asynccontextmanager
    async def client_lifetime(app, queue):
        async with httpx.AsyncClient(
            base_url=onebot_api_url,
            headers={"Authorization": f"Bearer {onebot_api_token}"},
            timeout=10,
            trust_env=False,
            transport=transport,
        ) as bridge:
            app.state.bridge = bridge
            app.state.receipt_queue = asyncio.Queue()
            checker = asyncio.create_task(check_receipts()) if tasks else None
            try:
                if tasks:
                    for ticket in await asyncio.to_thread(tasks.interrupted):
                        job = task_job(ticket, int(ticket.source), recovered=True)
                        queue.start(job, process_job)
                    for task_id in tasks.pending_receipts():
                        app.state.receipt_queue.put_nowait((task_id, None))
                yield
            finally:
                try:
                    async with asyncio.timeout(5):
                        await queue.join()
                except TimeoutError:
                    _LOG.info("Service shutdown interrupted %s queued or active replies", len(pending))
                for worker in queue.live:
                    worker.cancel()
                await asyncio.gather(*queue.live, return_exceptions=True)
                if checker:
                    checker.cancel()
                    await asyncio.gather(checker, return_exceptions=True)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.group_id = allowed_group
    app.state.account = account
    app.state.restricted = bool(config_user)
    app.state.has_peers = bool(peers)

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

    async def announce_release(release, destination):
        from .release import announce
        return await announce(service_store, release, account, destination, bot_admins, bridge_request)

    app.state.announce_release = announce_release

    async def group_action(
        action: str, payload: dict, *, timeout: float | None = None, exchange_id: int | None = None,
    ) -> tuple[bool | None, dict]:
        if not allowed_group:
            return False, {}
        delivered, data = await bridge_request(action, {**payload, "group_id": int(allowed_group)}, timeout=timeout)
        message_id = _message_id(data.get("message_id"))
        if delivered and message_id is not None:
            await bind_exchange(message_id, exchange_id)
        return delivered, data

    async def bind_exchange(message_id, exchange_id):
        if exchange_id is None:
            return
        try:
            active_memory = memory() if callable(memory) else memory
            if active_memory is not None:
                await active_memory.bind_answer_message(allowed_group, exchange_id, message_id)
        except Exception as exc:
            _LOG.warning("Could not associate delivered answer with OneBot message (%s)", type(exc).__name__)

    async def send_group_message(
        segments: list[dict], *, timeout: float | None = None, exchange_id: int | None = None,
    ) -> bool | None:
        delivered, _ = await group_action(
            "send_group_msg", {"message": segments}, timeout=timeout, exchange_id=exchange_id,
        )
        return delivered

    async def send_group_text(
        text: str, *, timeout: float | None = None, exchange_id: int | None = None, footer: str | None = None,
    ) -> None:
        text = _compact_text(text) if footer is None else _plain_reply(text, footer)
        await send_group_message(
            [{"type": "text", "data": {"text": text}}], timeout=timeout, exchange_id=exchange_id,
        )

    async def send_multi_image_message(pages: list[bytes], exchange_id: int | None, action) -> bool | None:
        delivered, data = await action(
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

    def image_limit() -> int:
        limit = getattr(configuration, "image_limit", DEFAULT_REPORT_IMAGE_LIMIT)
        return limit if type(limit) is int and 1 <= limit <= 6 else DEFAULT_REPORT_IMAGE_LIMIT

    async def send_rendered(images: _ReplyImages, exchange_id: int | None = None, *, action=group_action) -> bool | None:
        pdf = images.pdf
        if pdf is None:
            if len(images.pages) == 1:
                sent, _ = await action("send_group_msg", {"message": [_image_segment(images.pages[0])]},
                                       exchange_id=exchange_id, timeout=_IMAGE_BATCH_TIMEOUT_SECONDS)
                return sent
            sent = await send_multi_image_message(images.pages, exchange_id, action)
            if sent is not False:
                return sent
            pdf = await asyncio.to_thread(images_to_pdf, images.pages)
        sent, _ = await upload_pdf(action, pdf, exchange_id, title=images.title)
        return sent

    async def send_stage(job: _Job, text: str) -> str | None:
        # A late success supplies the ID needed to associate follow-up quotes.
        # An ambiguous timeout must not send the notice twice.
        text = _compact_text(text)
        wait = _RECEIPT_TIMEOUT_SECONDS if job.command.name == "ask" else _NOTICE_TIMEOUT_SECONDS
        delivered, data = await group_action("send_group_msg", {"message": [
            {"type": "reply", "data": {"id": str(job.message_id)}},
            {"type": "text", "data": {"text": text}},
        ]}, timeout=wait)
        if delivered is False:
            delivered, data = await group_action("send_group_msg", {"message": [
                {"type": "text", "data": {"text": text}}]}, timeout=wait)
        if delivered and job.ticket:
            await commit_in_thread(tasks.bind, job.ticket.id, _message_id(data.get("message_id")))
        return _message_id(data.get("message_id")) if delivered else None

    async def send_update(text: str, *, preview_job: _Job | None = None) -> str | None:
        # These cards use the lightweight local renderer, independent of final
        # HTML/PDF rendering. Only retry as text after a definite rejection.
        if render_images and (len(text) > 90 or text.count("\n") >= 3):
            title = "阶段初算" if preview_job and "初算" in text[:24] else "处理进度"
            try:
                image = await asyncio.to_thread(render_report, f"# {title}\n{text}", (), "")
            except Exception as exc:
                _LOG.warning("Progress card unavailable (%s)", type(exc).__name__)
            else:
                if len(image) <= _MAX_MESSAGE_IMAGE_BYTES:
                    delivered, data = await group_action("send_group_msg", {"message": [_image_segment(image)]},
                                                         timeout=_RECEIPT_TIMEOUT_SECONDS)
                    if delivered and preview_job and preview_job.ticket:
                        await commit_in_thread(tasks.bind, preview_job.ticket.id, _message_id(data.get("message_id")))
                    if delivered is not False:
                        return _message_id(data.get("message_id")) if delivered else None
        if preview_job:
            return await send_stage(preview_job, text)
        else:
            await send_group_text(text, timeout=_NOTICE_TIMEOUT_SECONDS)

    def current_notice() -> str:
        return (processing_notice() if callable(processing_notice) else processing_notice).strip()

    def current_command_scheme() -> CommandScheme:
        return command_scheme() if callable(command_scheme) else command_scheme

    def can_configure(job: _Job) -> bool:
        if config_user:
            return job.user_id == config_user
        return job.owner or job.user_id in bot_admins or job.user_id in config_operators

    def forbidden_override(job: _Job) -> bool:
        return bool(config_user and not can_configure(job) and job.command.name == "ask"
                    and (job.command.reasoning_effort or any(k != "citations" for k, _ in job.command.ask_options)))

    async def config_menu(job: _Job) -> None:
        if configuration is None:
            await send_group_text("这个实例暂时未开启群内配置。")
            return
        scheme = current_command_scheme()
        command = job.command
        user = job.user_id
        dialog = config_dialogs.get(user)
        if command.name == "config_reply" and (not dialog or job.reply_message_id != dialog.prompt_id):
            return
        status = configuration.status()
        choice = command.argument
        action = choice if command.name == "config_choice" else None
        if command.name in {"config_choice", "config_reply"} and dialog and dialog.step == "menu":
            action = dialog.selection(choice) or action
        if action in {"prompt", "export"}:
            config_dialogs.pop(user, None)
            try:
                await send_group_text(config_prompt() if action == "prompt" else export_settings(status))
            except ConfigError as error:
                await send_group_text(str(error))
            return
        if not can_configure(job):
            config_dialogs.pop(user, None)
            if command.name == "config":
                await send_group_text(ConfigDialog(status).render(scheme, editable=False, restricted=bool(config_user)))
            else:
                await send_group_text(_RESTRICTED if config_user else "群主、Bot 管理员和部署者授权的账号可以更改配置。")
            return
        notice = ""
        if command.name == "config":
            dialog = ConfigDialog(status)
        elif (command.name == "config_choice" and profile_key(choice) in PROFILES
              and choice not in ("openai", "deepseek")):
            dialog = ConfigDialog(status, ["preset"])
            await dialog.advance(choice, configuration)
        elif command.name in {"config_import", "config_apply", "config_preset"}:
            dialog = ConfigDialog(status, ["preset" if command.name == "config_preset" else "import"])
            try:
                if command.name != "config_preset" and not choice.startswith(("{", "```")):
                    raise ConfigError("请粘贴一个 JSON 对象。")
                await dialog.advance(choice, configuration)
                if command.name == "config_apply":
                    result = await dialog.advance("保存", configuration)
                    config_dialogs.pop(user, None)
                    await send_group_text(result + f"\n用 {current_command_scheme().render('/config')} 查看配置。")
                    return
            except ConfigError as error:
                notice = str(error) + "\n\n"
        elif command.name == "config_choice" and choice in EXTRA_ACTIONS:
            dialog = ConfigDialog(status, [choice])
        elif command.name == "config_choice" and "/" in choice:
            path = model_path(choice)
            if path is None:
                notice = "没找到这个模型组合，请按编号选择。\n"
            dialog = ConfigDialog(status, path or ["model"])
        elif command.name == "config_choice" and choice in CONFIG_OPTIONS:
            spec = CONFIG_OPTIONS[choice]
            if spec.only_provider and spec.only_provider != status.get("provider"):
                await send_group_text(f"{spec.title} 仅用于 {spec.only_provider}。用 {scheme.render('/config model')} 切换模型。")
                return
            dialog = ConfigDialog(status, [choice])
        elif dialog is None or monotonic() >= dialog.expires or config_values(dialog.original) != config_values(status):
            notice = "请从当前配置重新选择。\n"
            dialog = ConfigDialog(status)
        else:
            try:
                result = await dialog.advance(choice, configuration)
            except ValueError as error:
                notice = str(error).replace("/config", scheme.render("/config")) + "\n\n"
            else:
                if result:
                    config_dialogs.pop(user, None)
                    await send_group_text(result + f"\n用 {current_command_scheme().render('/config')} 查看配置。")
                    return
        dialog.prompt_id = None
        config_dialogs[user] = dialog
        dialog.prompt_id = await send_stage(job, notice + dialog.render(scheme))

    async def run_command(job: _Job, report: Report | None, active_config) -> str:
        command = job.command
        scheme = current_command_scheme()
        bot_admin = job.user_id in bot_admins
        can_manage = job.admin or bot_admin
        if command.name == "ask":
            context = {"context_mode": command.context_mode} if command.context_mode != "auto" else {}
            if active_config is not None and (
                getattr(answer, "__self__", None) is configuration or command.ask_options
                or command.reasoning_effort is not None or job.reply_message_id is not None or context
            ):
                return (await active_config.answer(
                    command.argument, allowed_group, job.user_id, reasoning_effort=command.reasoning_effort,
                    **context,
                    **({"reply_message_id": job.reply_message_id} if job.reply_message_id is not None else {}),
                )).strip()
            if job.reply_message_id is not None or context:
                active_memory = memory() if callable(memory) else memory
                if active_memory is not None:
                    return (await active_memory.answer(
                        command.argument, allowed_group, job.user_id, reply_message_id=job.reply_message_id, **context,
                    )).strip()
            return (await answer(command.argument, allowed_group, job.user_id, **context)).strip()
        if command.name == "invalid":
            return usage_for(command.argument, scheme)
        if command.name == "status":
            if discussions:
                jobs = discussions.visible(job.user_id)
                return "\n\n".join(live_summary(j,i) for i,j in enumerate(jobs)) or "当前讨论没有待处理的提问。"
            routing_status = configuration.status().get("jev_status") if configuration is not None else None
            active = current_job()
            label = active.poke_status() if active else "当前空闲"
            return (f"{label}，后面还有 {app.state.queue.qsize()} 条请求。\n"
                    f"{routing_status or current_notice().removeprefix('正在处理｜')}".strip())
        if command.name == "config_set":
            if configuration is None:
                return "这个实例暂时未开启群内配置。"
            if not can_configure(job):
                return _RESTRICTED if config_user else "群主、Bot 管理员和部署者授权的账号可以更改配置。"
            option, value = command.argument.split(maxsplit=1)
            try:
                options = await configuration.set(option, value)
            except ValueError as error:
                return str(error).replace("/config", scheme.render("/config"))
            config_dialogs.pop(job.user_id, None)
            scheme = current_command_scheme()
            title = "配置已保存，下条请求起生效"
            settings = "\n".join(f"{key}  {value}" for key, value in options.items())
            return f"{title}\n\n{settings}\n\n用 {scheme.render('/help -config')} 查看配置向导。"
        active_memory = memory() if callable(memory) else memory
        if command.name == "memory_add" and isinstance(active_config, RuntimeConfig) and callable(memory):
            active_memory = active_config.assistant
        if active_memory is None:
            return "这个实例暂时未配置群记忆。"
        if command.name.startswith(("alias_", "skill_")) and command.name not in {"alias_list", "skill_list"}:
            if config_user and not can_configure(job):
                return "本群仅限部署者指定的账号维护别名和全局默认技能。"
            if not config_user and not can_manage:
                return "群主、QQ 群管理员或 Bot 管理员可以维护别名和全局默认技能。"
        if command.name.startswith("alias_"):
            try:
                return await active_memory.operator_aliases(
                    allowed_group, command.name, command.argument, author_id=job.user_id, prefix=scheme.prefix,
                )
            except ValueError as error:
                return str(error)
        if command.name in {"skill_list", "skill_set", "skill_delete"}:
            try:
                return await active_memory.skill_preferences(allowed_group, command.name, command.argument)
            except ValueError as error:
                return str(error)
        if command.name == "feedback":
            if command.exchange_id is None and job.reply_message_id == "":
                return f"无法识别引用的消息。请使用 {scheme.render('/feedback -id 答复编号 评价内容')}。"
            try:
                feedback_id = command.exchange_id
                if discussions and not feedback_id and not job.reply_message_id:
                    context = tasks.discussion(job.user_id)
                    if context < 0:
                        recent_items = await asyncio.to_thread(tasks.memory.recent_exchanges, allowed_group,
                                                               context, limit=1, author_id=job.user_id)
                        if not recent_items:
                            return "个人讨论中还没有可反馈的答复。"
                        feedback_id = recent_items[-1].id
                item = await active_memory.submit_feedback(
                    allowed_group, job.user_id, command.argument,
                    exchange_id=feedback_id,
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
                document = await asyncio.to_thread(_render_help, scheme, topic, image_limit(), bool(config_user))
                delivered = await send_rendered(document)
                if delivered is None:
                    await send_group_text("未能确认帮助是否送达，未自动重发。")
                    return
                if delivered:
                    return
            except Exception as exc:
                _LOG.warning("Help rendering failed (%s)", type(exc).__name__)
        await send_group_text(help_text(scheme, topic=topic, restricted=bool(config_user)))

    async def group_cost_footer(usage: UsageTotals) -> str:
        if usage_store is None:
            return ""
        try:
            total = await asyncio.to_thread(usage_store.record_group_usage, allowed_group, usage)
        except sqlite3.Error as exc:
            _LOG.warning("Group model usage could not be saved or read (%s)", type(exc).__name__)
            return "\n本群累计费用暂不可用"
        return "\n" + total.group_footer()

    def task_job(ticket, source, *, recovered=False):
        return _Job(source, ticket.author, False, False,
                    GroupCommand("ask", ticket.question, reasoning_effort=ticket.effort,
                                 ask_options=tuple(ticket.overrides.items()), context_mode=ticket.context_mode,
                                 ban_code=ticket.ban_code), monotonic(),
                    ticket.quoted, pause_revision=ticket.pause_revision, ticket=ticket, recovered=recovered,
                    sent_at=ticket.sent_at or ticket.created, arrived=ticket.arrived or ticket.created)

    def task_settings(ticket, active_config):
        status = active_config.status() if active_config is not None else {}
        saved = {k: status[k] for k in ("provider","model","reasoning","mode","tier","thinking","jev") if k in status}
        if ticket.effort:
            saved["reasoning"] = ticket.effort
        if ticket.overrides:
            saved.update({k: status[k] for k in ("citations", "jev_skill_intent") if k in status})
        return saved

    from .discussions import Discussions
    discussions = Discussions(tasks, pending, current_command_scheme, send_group_text) if research and tasks else None

    def live_summary(item, ahead=0):
        if not discussions or not item.ticket:
            return item.poke_status(ahead)
        t = tasks.get(item.ticket.id)
        model = " ".join(str(t.settings.get(k) or "") for k in ("model", "reasoning")).strip()
        label = ("已确认，等待空位" if item.reacquiring else "等待原提问者确认" if item.parked
                 else item.status(0 if item.running else ahead))
        return f"{t.question[:100]} · {model or '等待模型'}\n" + t.describe(live=label)

    def current_job():
        return next((j for j in pending.values() if j.running and not j.worker.done()), None)

    def manages_tasks(job):
        return can_configure(job) if config_user else job.admin or job.owner or job.user_id in bot_admins

    async def cancel_job(command, target):
        admin = manages_tasks(command)
        number = command.command.argument
        if number or command.reply_message_id is not None:
            if number == "quote" and command.reply_message_id is None:
                await send_group_text("请引用任务消息或填写任务号。")
                return
            ticket = tasks.resolve("" if number == "quote" else number, command.reply_message_id,
                                   command.user_id, admin, follow_corrections=False) if tasks else None
            target = next((j for j in pending.values() if j.ticket and ticket and j.ticket.id == ticket.id), None)
        if not target or target.worker.done() or (target.user_id != command.user_id and not admin):
            await send_group_text("没有可取消的任务。只能取消自己的请求或由管理员指定本群任务。")
            return
        if (not number and command.reply_message_id is None and target.started_at is not None
                and int(command.sent_at) < int(target.started_at)):
            # OneBot timestamps have second precision. A delayed command may belong to
            # a previous job whose reply was still being delivered at send time.
            await send_group_text("这条取消指令发出时，当前任务还没开始。请核对任务号后再取消。")
            return
        if target.stop.stopped:
            await send_group_text("这条请求正在取消。")
            return
        ticket = target.ticket
        if target.publishing or (ticket and not tasks.cancel(ticket.id)):
            await send_group_text("这条任务已结束或正在发送答复，无法取消。")
            return
        target.stop.cancel()
        target.worker.cancel()
        await asyncio.gather(target.worker, return_exceptions=True)
        label = f"T{ticket.id}" if ticket else "当前请求"
        text = f"{label} 已取消。"
        if ticket:
            text += "需要继续时用 " + current_command_scheme().render(f"/resume -task T{ticket.id}") + "。"
        await send_group_text(text)

    async def appendix(job):
        ticket, quoted_version = tasks.resolve_reference(job.command.argument, job.reply_message_id, job.user_id)
        if not ticket:
            await send_group_text("请引用可访问的答复，或指定本群任务号。")
            return
        version = job.command.exchange_id or quoted_version or tasks.report_edition(ticket, job.reply_message_id)
        saved = tasks.report(replace(ticket, generation=version))
        if not saved or not (saved["complete"] or saved["snapshot"].get("verified_tables")
                             or saved["snapshot"].get("partial_details")):
            await send_group_text("该版暂时没有可调阅的已核验明细。")
            return
        snap = saved["snapshot"]
        report, charts = load_report(snap["report"])
        from .appendix import report_sections
        if not report or not report_sections(compose_report(report,ticket.question,snap["answer"],charts)[2], True):
            await send_group_text(f"T{ticket.id} 第 {version} 版没有单独保存的数据表或图表。")
            return
        edition = f"T{ticket.id} · 第 {version} 版"
        if not saved["complete"]:
            edition += (" · 部分试算，原题未完成" if CASE_TABLE_ID in report.components
                        else " · 部分已测，原题未完成")
        requested = job.command.appendix_page
        table = report.components.get(CASE_TABLE_ID)
        # load_report returns a private copy. The saved edition and subsequent
        # requests must always start with the original page and chart set.
        more = table.pop("more_pages", []) if table else []
        total = 1 + len(more)
        if requested > total:
            await send_group_text(f"{edition} 明细共 {total} 份，没有第 {requested} 份。")
            return
        if requested > 1:
            table = more[requested - 2]
            report = replace(report, components={CASE_TABLE_ID: table}, layout=[])
            charts = []
        if total > 1:
            edition += f" · 试算第 {requested}/{total} 份"
            if requested < total:
                command = current_command_scheme().render(f"/appendix -task T{ticket.id} -v {version} -p {requested+1}")
                table["note"] += f"\n下一份用 {command}"
        source = edition + " · 读取存档，未重新计算"
        delivered = False
        message = None

        async def send_part(*args, **kwargs):
            nonlocal message
            status, data = await group_action(*args, **kwargs)
            message = _message_id(data.get("message_id")) if status is True else None
            return status, data

        async def remember_part():
            if message and message != "0":
                try:
                    await commit_in_thread(tasks.bind_appendix, ticket.id, version, message)
                except Exception as exc:
                    # The content already arrived. Never retry a delivery for
                    # a local bookkeeping problem.
                    _LOG.warning("Appendix reference unavailable T%d (%s)", ticket.id, type(exc).__name__)

        try:
            if not snap.get("plain_details"):
                try:
                    images = await asyncio.to_thread(_render_reply, report, ticket.question, snap["answer"], charts,
                                                     source, image_limit(), edition=edition, details=True)
                except Exception as exc:
                    _LOG.warning("Appendix rendering failed T%d (%s)", ticket.id, type(exc).__name__)
                else:
                    delivered = await send_rendered(images, action=send_part)
                    if delivered is True:
                        await remember_part()
            # Only a pre-send failure or an explicit rejection permits a
            # different delivery format. A timeout may already have delivered.
            if snap.get("plain_details") or (delivered is False and table):
                if not snap.get("plain_details"):
                    source += " · 图片或文件未发出，以下仅列试算表"
                    report = replace(report, components={CASE_TABLE_ID: table}, layout=[])
                plain, = report.components.values()
                columns = " / ".join(plain["headers"])
                pages = split_text(text_report(report, "", details=True).strip(), limit=2850 - len(columns))
                delivered = False
                for number, page in enumerate(pages, 1):
                    header = source + (f" · {number}/{len(pages)}" if len(pages) > 1 else "")
                    if number > 1:
                        header += "\n" + columns
                    delivered, _ = await send_part("send_group_msg", {"message": [
                        {"type": "text", "data": {"text": header + "\n" + page}}]}, timeout=_RECEIPT_TIMEOUT_SECONDS)
                    if delivered is not True:
                        break
                    await remember_part()
        except Exception as exc:
            _LOG.warning("Appendix delivery failed T%d (%s)",ticket.id,type(exc).__name__)
            delivered = False
        if delivered is not True:
            await send_group_text(edition+" 明细未确认送达，存档已保留。")

    async def task_command(job):
        if not tasks:
            await send_group_text("这个实例没有启用任务存档。")
            return None
        manage_tasks = manages_tasks(job) or (discussions and job.command.name == "task_status")
        ticket = tasks.resolve(job.command.argument, job.reply_message_id, job.user_id, manage_tasks)
        if not ticket:
            await send_group_text("找不到可操作的本群任务。请引用自己的提问或答复，也可以填写任务号。")
            return None
        previous = tasks.superseded_tasks(ticket.id)
        correction = ("T" + "、T".join(map(str,previous)) + f" 已更正，当前答复为 T{ticket.id}。") if previous else ""
        if job.command.name == 'task_status' or ticket.active:
            live = next((item.status(i) for i, item in enumerate(pending.values())
                         if item.ticket and item.ticket.id == ticket.id), None) if ticket.active else None
            intro = f"{ticket.question[:100]} · {ticket.settings.get('model','')}\n" if discussions else ""
            message = intro + ticket.describe(live=live)
            if discussions and ticket.active:
                for idx,item in enumerate(pending.values()):
                    if item.ticket and item.ticket.id == ticket.id:
                        message = live_summary(item,idx)
                        break
            await send_update((correction + "\n" if correction else "") + message)
            return None
        report = tasks.report(ticket)
        if job.command.name == 'task_resend':
            if not report:
                await send_group_text(f"T{ticket.id} 还没有已保存的答复，无法重发。")
                return None
            # A failed batch resumes by slot. Explicitly requesting an already
            # delivered report is the only way to send a new copy.
            operation = 'copy' if ticket.stage in ('complete','accepted','partial','uncertain') else 'send'
        elif ticket.stage in ('complete','accepted'):
            await send_group_text(ticket.describe() + "，无需续算。")
            return None
        elif report and (report['complete'] or ticket.stage in ('rejected','uncertain') or ticket.operation == 'send'):
            operation = 'send'
        else:
            operation = 'answer'
        if operation == 'answer' and len(pending) >= max_pending:
            await send_group_text(_QUEUE_FULL_NOTICE)
            return None
        if any(j.ticket and j.ticket.id == ticket.id and j.stop.stopped for j in pending.values()):
            await send_group_text("这条请求正在取消，请稍后再续算。")
            return None
        ticket = tasks.schedule(ticket.id, job.message_id, operation, job.pause_revision,
                                sent_at=job.sent_at, arrived=job.arrived)
        if ticket and correction and job.command.name == 'task_resend':
            await send_group_text(correction)
        return task_job(ticket, job.message_id) if ticket else None

    async def check_receipts():
        # New deliveries get their own retry clock even during a startup backlog.
        checks = asyncio.Semaphore(2)

        async def verify(task_id, delivery):
            for delay in _RECEIPT_DELAYS:
                await asyncio.sleep(delay)
                try:
                    async with checks:
                        if await accepting_revision() is None:
                            return
                        ticket = tasks.get(task_id)
                        if not ticket or ticket.stage not in ('accepted', 'uncertain', 'partial'):
                            return
                        if delivery and (ticket.generation, ticket.updated) != delivery:
                            return
                        # Only read receipts here. Never replay a submission on timeout.
                        if await Publication(tasks, ticket, None, None, bridge_request, None).verify_receipt():
                            return
                except Exception as exc:
                    _LOG.warning("T%s receipt check unavailable (%s)", task_id, type(exc).__name__)

            # A busy bridge may deliver the image and the warning together, long after
            # the HTTP client timed out. Warn only if this same delivery is still unresolved.
            if delivery and await accepting_revision() is not None:
                live = tasks.get(task_id)
                if live and live.stage == "uncertain" and (live.generation, live.updated) == delivery:
                    cmd = current_command_scheme().render(f"/resume -task T{task_id}")
                    await send_group_text(f"T{task_id} · QQ 仍未确认送达，已保留答复。若群里没看到，用 {cmd} 核对。")

        async def watch(item):
            try:
                await verify(*item)
            except Exception as exc:
                _LOG.warning("T%s receipt monitor stopped (%s)", item[0], type(exc).__name__)

        async with asyncio.TaskGroup() as workers:
            while True:
                workers.create_task(watch(await app.state.receipt_queue.get()))

    async def publish_task(ticket):
        saved = tasks.report(ticket)
        if saved is None:
            await commit_in_thread(tasks.update, ticket.id, stage='interrupted', note="找不到已保存的报告，请继续原任务。")
            return
        pub = Publication(tasks, ticket, saved['exchange_id'], group_action, bridge_request, bind_exchange)
        snapshot, manifest = saved['snapshot'], saved['manifest']
        report, charts = None, []
        if not manifest:
            try:
                report, charts = load_report(snapshot['report'])
                if report is not None and not snapshot.get("plain_details") and (saved['complete'] or snapshot.get("verified_tables")):
                    images = await asyncio.to_thread(_render_reply, report, ticket.question, snapshot['answer'],
                                                     charts, snapshot['footer'], image_limit(),
                                                     **({"edition": f"T{ticket.id}"} if snapshot.get("separate") else {}))
                    if images.pdf is not None:
                        manifest = await asyncio.to_thread(pub.pdf, images.pdf)
                    else:
                        manifest = await asyncio.to_thread(pub.images, images.pages)
                        manifest["single"] = True
                    manifest["pdf_title"] = images.title
            except Exception as exc:
                _LOG.warning("T%s rendering failed (%s) %s", ticket.id, type(exc).__name__, str(exc)[:160])
            if not manifest:
                body = (text_report(report, snapshot['answer'])
                        if saved['complete'] or snapshot.get("verified_tables") else snapshot['answer'])
                manifest = {'text': split_text(_plain_reply(body, snapshot['footer']))}
            await commit_in_thread(tasks.manifest, ticket, manifest)
        if discussions:
            current = next((j for j in pending.values() if j.ticket and j.ticket.id == ticket.id),None)
            if current:
                if current.stop.stopped:
                    return
                current.publishing = True
            if not tasks.expose(ticket,saved['exchange_id']):
                return
        delivered, label = await pub.send(manifest)
        if delivered is False and manifest.get("single"):
            # Only an explicit rejection (or a confirmed recall) permits switching formats.
            manifest = await asyncio.to_thread(pub.pdf_from_images, manifest)
            await commit_in_thread(tasks.manifest, ticket, manifest)
            delivered, label = await pub.send(manifest)
        elif delivered is False and manifest.get('pages') and pub.first_page_rejected(len(manifest['pages'])):
            # The first page failed even when sent alone. No earlier pages need to be recalled.
            report, _ = load_report(snapshot['report'])
            body = text_report(report, snapshot['answer'])
            manifest = {'text': split_text(_plain_reply(body, snapshot['footer']))}
            await commit_in_thread(tasks.manifest, ticket, manifest)
            delivered, label = await pub.send(manifest)
        if delivered is not True:
            note = label + ("送达情况不明，未自动重发。" if delivered is None else "发送失败，已保存进度。")
            if "pdf" in manifest and delivered is False:
                note += "请检查群文件上传权限和剩余空间。"
            await commit_in_thread(tasks.update, ticket.id, stage='uncertain' if delivered is None else 'rejected', note=note)
            if delivered is False:
                cmd = current_command_scheme().render(f"/resume -task T{ticket.id}")
                await send_group_text(f"T{ticket.id} · {note}用 {cmd} 核对并继续发送。")
        elif not saved['complete']:
            await commit_in_thread(tasks.update, ticket.id, stage='partial', operation='answer', note=snapshot.get('failure','')[:180])
        else:
            await commit_in_thread(tasks.update, ticket.id, stage='accepted' if pub.accepted_only else 'complete', note='')
        if pub.accepted_only or delivered is None:
            live = tasks.get(ticket.id)
            app.state.receipt_queue.put_nowait((ticket.id, (ticket.generation, live.updated)))

    async def reply(job: _Job) -> None:
        # Also recheck restored tasks: the authorized account may have changed.
        if forbidden_override(job) and (not job.ticket or job.ticket.operation == "answer"):
            if job.ticket:
                tasks.update(job.ticket.id, stage="paused", note=_RESTRICTED)
            if not job.recovered:
                await send_group_text(_RESTRICTED)
            return
        if job.command.name in {"config", "config_choice", "config_reply", "config_preset", "config_import", "config_apply"}:
            await config_menu(job)
            return
        if job.command.is_help:
            await send_help(job.command)
            return
        if job.uses_model and (job.command.ask_options or isinstance(configuration, RuntimeConfig)):
            try:
                if configuration is None:
                    raise ConfigError("这个实例未启用单次设置。")
                options = dict(job.command.ask_options)
                if options and job.command.reasoning_effort:
                    options["reasoning"] = job.command.reasoning_effort
                choices = resolve_settings(options, configuration.status()["provider"], ask=True) if options else {}
                async with configuration.for_request(choices) as scoped:
                    await process_reply(job, scoped)
            except ConfigError as error:
                if job.ticket:
                    tasks.update(job.ticket.id, stage="interrupted", note=str(error))
                await send_group_text(str(error))
            return
        await process_reply(job, configuration)

    async def automatic_pokes(job: _Job) -> None:
        # Independent of progress callbacks: a single model call can be silent for minutes.
        while True:
            await asyncio.sleep(_AUTO_POKE_SECONDS)
            try:
                if await accepting_revision() is not None:
                    await send_update(live_summary(job))
            except Exception as exc:
                _LOG.warning("Could not send automatic task progress (%s)", type(exc).__name__)

    @asynccontextmanager
    async def report_while_running(job: _Job):
        from .research import progress_choices
        if job.command.name != "ask" or not progress_choices(job.command.argument).automatic:
            yield
            return
        timer = asyncio.create_task(automatic_pokes(job))
        try:
            yield
        finally:
            timer.cancel()
            await asyncio.gather(timer, return_exceptions=True)

    async def process_reply(job: _Job, active_config) -> None:
        ticket = job.ticket
        if ticket:
            settings = task_settings(ticket, active_config)
            if job.recovered and ticket.operation == 'answer' and ticket.settings and ticket.settings != settings:
                await commit_in_thread(tasks.update, ticket.id, stage='paused', note='运行配置已改变，请确认后手动续算。')
                return
            ticket = await commit_in_thread(tasks.begin, ticket.id, settings)
            if not ticket:
                return
            job.ticket = ticket
            if ticket.operation != 'answer':
                job.progress.update("publishing", monotonic())
                if ticket.operation == 'copy':
                    old = tasks.report(ticket)
                    ticket = await commit_in_thread(tasks.publish, ticket.id, old['exchange_id'], old['complete'], old['snapshot'])
                    previous = old["manifest"]
                    if previous and ("pdf" in previous or "pages" in previous) and "pdf_title" not in previous:
                        original = (old["snapshot"].get("report") or {}).get("report") or {}
                        previous["pdf_title"] = original.get("title") or ""
                    if previous and previous.get("pages"):
                        # Explicit resend starts a new generation. Adapt old page batches to the
                        # current limit, leaving any in-flight generation and its receipts alone.
                        pub = Publication(tasks, ticket, old["exchange_id"], group_action, bridge_request, bind_exchange)
                        previous = await asyncio.to_thread(pub.for_resend, previous, image_limit(), _MAX_MESSAGE_IMAGE_BYTES)
                    if previous:
                        await commit_in_thread(tasks.manifest, ticket, previous)
                await publish_task(ticket)
                return
        started_at = monotonic()
        summary = job.progress
        summary.update("starting", started_at)
        queue_seconds = started_at - job.received_at
        citations = job.command.name != "ask" or (show_citations() if callable(show_citations) else show_citations)
        if job.command.ask_options or (job.command.name == "ask" and callable(show_citations) and isinstance(active_config, RuntimeConfig)):
            citations = active_config.show_citations
        interactive = job.command.name in ("ask", "memory_add")
        feedback = job.command.is_feedback
        plain_command = feedback or (discussions and job.command.name == "status") or job.command.name.startswith(("alias_", "skill_")) or (
            job.command.name == "invalid" and job.command.argument in {"/alias", "/skill", "/yes", "/no"}
        )
        notice = (active_config.opening_notice() if isinstance(active_config, RuntimeConfig)
                  and getattr(processing_notice, "__self__", None) is configuration else current_notice())
        if job.command.reasoning_effort is not None or job.command.ask_options:
            if active_config is None:
                if ticket:
                    await commit_in_thread(tasks.update, ticket.id, stage="interrupted", note="单次推理强度设置未启用。")
                await send_group_text("这个实例暂时未启用单次推理强度设置。")
                return
            try:
                notice = active_config.opening_notice(reasoning_effort=job.command.reasoning_effort)
            except ValueError as error:
                if ticket:
                    await commit_in_thread(tasks.update, ticket.id, stage="interrupted", note="所选推理强度不可用。")
                await send_group_text(str(error))
                return
        # The queue receipt already acknowledged this request and included its task ID.
        opening_task = job.queue_notice if discussions else None
        preview_task = None
        if interactive and notice and job.queue_notice is None and not (ticket and discussions):
            opening = notice
            if job.command.name == "memory_add":
                if notice.startswith(ASK_OPENING_NOTICE):
                    opening = _MEMORY_NOTICE + notice.removeprefix(ASK_OPENING_NOTICE)
                else:
                    opening = _MEMORY_NOTICE + "｜" + notice.removeprefix("正在处理｜")
            if ticket:
                opening += f" · T{ticket.id}" + ("（续算）" if ticket.attempt > 1 else "")
            if ticket:
                # Admission is durable. The model can work while QQ acknowledges the notice.
                opening_task = asyncio.create_task(send_stage(job, opening))
            else:
                await send_stage(job, opening)

        async def progress(stage: str) -> None:
            label = summary.update(stage, monotonic())
            if run and label:
                # Live status is served from summary. Persist the latest label with the next checkpoint.
                run.note = label

        meter = (lambda totals: tasks.meter(ticket, totals)) if ticket else None
        with task_context(tasks, ticket) as run, measure_usage(on_change=meter, group=True) as usage, capture_charts() as charts, capture_report(
            render_images and not plain_command, show_citations=citations,
        ) as report, capture_answer_receipt() as receipt:
            if run and discussions:
                from .research import Research

                async def consent(text):
                    decision = asyncio.get_running_loop().create_future()
                    code = await discussions.propose(job, "expand", text, decision)
                    if not code:
                        return False
                    job.parked = True
                    app.state.queue._advance()
                    try:
                        return await asyncio.wait_for(decision, 300)
                    except TimeoutError:
                        return False
                    finally:
                        discussions.proposals.pop(code,None)
                        if not job.stop.stopped and not asyncio.current_task().cancelling():
                            job.ready.clear()
                            job.reacquiring = True
                            app.state.queue._advance()
                            await job.ready.wait()

                run.defer_exchange = True
                async def deliver_preview(text):
                    try:
                        if opening_task:
                            await asyncio.shield(opening_task)
                        if not job.stop.stopped:
                            mid = await send_update(text, preview_job=job)
                            job.preview_confirmed = mid not in (None, "0") and not job.stop.stopped
                    except Exception as exc:
                        _LOG.warning("Preview delivery failed (%s)", type(exc).__name__)

                async def preview(text):
                    nonlocal preview_task
                    # Research.announce emits at most one preview. Enqueue it,
                    # then immediately return control to the analysis loop.
                    job.preview_layers = dict(run.research.preview_layers)
                    preview_task = asyncio.create_task(deliver_preview(text))

                run.research = Research(run, preview, consent)
            exchange_id = None
            cancelled = False
            try:
                with capture_progress(progress):
                    async with report_while_running(job), asyncio.timeout(answer_timeout):
                        output = await run_command(job, report, active_config)
                if not citations:
                    output = without_citations(output)
                if not output:
                    output = "奇怪了，怎么什么回复都没有？要不你再重新问一下？"
                    receipt.failure = output
                elif job.command.name == "ask":
                    exchange_id = receipt.exchange_id
            except asyncio.CancelledError:
                if job.stop.stopped:
                    if ticket:
                        from .task_quality import finish_attempt
                        receipt.failure = "已取消"
                        await run.checkpoint(usage)
                        await commit_in_thread(finish_attempt, tasks, ticket, receipt, app.version)
                    raise
                if ticket:
                    await commit_in_thread(tasks.update, ticket.id, stage='interrupted', note='处理已取消，保留已完成的计算。')
                    raise
                cancelled = True
                output = receipt.failure or "Lancet-2突然宕机了，博士你提交的任务没了……"
                receipt.failure = output
            except TimeoutError:
                _LOG.warning("Group answer timed out (optional end-to-end deadline=%s)", answer_timeout)
                output = "本次处理超过时限，未能完成。" if ticket else "怎么超时了？！再试试……"
                receipt.failure = output
            except Exception as exc:
                _LOG.warning("Group command failed (%s)", type(exc).__name__)
                output = "处理时发生异常，本次未完成。" if ticket else "别急有点bug我要de一下。"
                receipt.failure = output

            finally:
                if preview_task:
                    # No stale preview after completion, cancellation or replacement.
                    preview_task.cancel()
                    await asyncio.gather(preview_task, return_exceptions=True)
                if opening_task:
                    result, = await asyncio.gather(opening_task, return_exceptions=True)
                    if isinstance(result, BaseException):
                        _LOG.warning("Opening receipt unavailable (%s)", type(result).__name__)
            case_charts = current_case_charts() if receipt.failure else []

        if job.stop.stopped:
            return
        job.publishing = not discussions
        summary.finished = receipt.failure is None
        summary.update("publishing", monotonic())
        if plain_command and not cancelled:
            if job.command.name == "status":
                await send_update(output)
            else:
                await send_group_text(output)
            return
        footer = usage.footer(monotonic() - job.received_at, exchange_id=exchange_id, queue_seconds=queue_seconds)
        if job.command.ban_code:
            footer += f" · Ban {decode_bans(job.command.ban_code).label()}"
        if connection_notes := summary.footer():
            footer += "\n" + connection_notes
        if ticket:
            # The group ledger was already updated in the same transactions as the per-attempt snapshots.
            try:
                total = await run.checkpoint(usage)
                from .task_quality import finish_attempt
                await commit_in_thread(finish_attempt, tasks, ticket, receipt, app.version)
                updated = tasks.get(ticket.id)
                footer += f"\nT{ticket.id} · 任务累计估算 {task_cost(updated.usage)}" if ticket.attempt > 1 else f" · T{ticket.id}"
                footer += "\n" + total.group_footer()
            except sqlite3.Error:
                _LOG.exception("Unable to finalize task usage")
                footer += f"\nT{ticket.id} · 本群累计费用暂不可用"
        else:
            footer += await group_cost_footer(usage.totals())
        if usage_store is not None and job.command.name == "ask" and (receipt.trace or exchange_id is not None):
            try:
                await asyncio.to_thread(
                    usage_store.record_answer_trace,
                    allowed_group, job.message_id, exchange_id, receipt.failure is None, receipt.trace,
                )
            except sqlite3.Error as exc:
                _LOG.warning("Could not save the group answer trace (%s)", type(exc).__name__)
        if ticket:
            if receipt.failure is not None:
                resume = current_command_scheme().render(f"/resume -task T{ticket.id}")
                output += f"\n\n可用 {resume} 继续，续算可能产生新的模型费用。"
            if run.storage_problem:
                footer += "\n部分计算未能存档，续算时可能需要重算。"
            verified_tables = partial_details = False
            # Keep the same sanitized table for a text-only reply, without
            # changing its original delivery format on publish or resend.
            plain_table = run.research.plain_table if report is None and run.research else None
            plain_details = bool(plain_table)
            if plain_details:
                report = Report(components={plain_table["id"]: plain_table}, show_citations=citations)
                charts = []
            if receipt.failure and report:
                # Keep only completed measurements and explicitly labelled case estimates.
                tables = {k:c for k,c in report.components.items()
                          if k.startswith("equip-") and c.get("experiment") and c.get("rows")}
                verified_tables = bool(tables)
                if discussions:
                    # Executed estimates stay distinct from measured observations.
                    # A failed synthesis still gets a plain-text response.
                    tables.update({k:c for k,c in report.components.items()
                                   if (k.startswith(("rates-","weights-","battle-shares-")) or k == CASE_TABLE_ID)
                                   and c.get("rows")})
                if tables:
                    partial_details = True
                    if CASE_TABLE_ID in tables:
                        title = "按条件试算 · 原题未完成"
                    else:
                        title = "已核验的装备排名 · 其余问题待完成" if verified_tables else "已保存的分组测量 · 原题未完成"
                    report = Report(components=tables, title=title, metadata=report.metadata,
                                    show_citations=report.show_citations)
                    charts = case_charts if CASE_TABLE_ID in tables else []
            try:
                data = dump_report(report, charts)
            except (TypeError, ValueError):
                _LOG.exception("Could not serialize structured report for T%s", ticket.id)
                output = text_report(report, output) if not receipt.failure or verified_tables else output
                data = dump_report(None, [])
            separate = False
            if discussions and report is not None and (not receipt.failure or partial_details):
                from .appendix import report_sections
                separate = bool(report_sections(compose_report(report,ticket.question,output,charts)[2],True))
                if separate:
                    footer += f"\n实验明细 · " + current_command_scheme().render(f"/appendix -task T{ticket.id} -v {ticket.generation+1}")
                    if more := report.components.get(CASE_TABLE_ID, {}).get("more_pages"):
                        footer += f"\n试算共 {len(more)+1} 份，在指令后加 -p {len(more)+1} 可看最后一份"
            ticket = await commit_in_thread(tasks.publish, ticket.id, exchange_id, receipt.failure is None, {
                "separate": separate, "partial_details":partial_details, "plain_details": plain_details,
                "answer":output, "footer":footer, "report":data, "failure":receipt.failure or "",
                "verified_tables":verified_tables})
            job.ticket = ticket
            await publish_task(ticket)
            return
        if report is not None and receipt.failure is None:
            try:
                scheme = current_command_scheme()
                question = job.command.argument if job.command.name == "ask" else scheme.prefix + job.command.name.split("_")[0]
                images = await asyncio.to_thread(_render_reply, report, question, output, charts, footer, image_limit())
                delivered = await send_rendered(images, exchange_id)
            except Exception as exc:
                _LOG.warning("Report rendering failed for exchange %s (%s: %s)", exchange_id, type(exc).__name__, exc)
            else:
                if delivered is True:
                    return
                if delivered is None:
                    await send_group_text(f"未能确认报告是否送达，未自动重发。\n\n{footer}", exchange_id=exchange_id)
                    return
        body = output if receipt.failure is not None else text_report(report, output)
        await send_group_text(
            body, footer=footer, exchange_id=exchange_id,
            timeout=_NOTICE_TIMEOUT_SECONDS if cancelled else None,
        )
        if cancelled:
            raise asyncio.CancelledError

    async def process_job(job: _Job) -> None:
        try:
            if job.command.name in {"ban", "ban_image"}:
                render = current_command_scheme().render
                result = await uploads.command(job, render, bridge_request)
                if job.ban_result_code and result:
                    lines = result.splitlines()
                    if job.ban_selected:
                        lines.insert(-1, "已选为你在本群的本局。队友可引用这条发 " + render("/ban use") + " 选局。")
                    else:
                        lines.insert(-1 if lines[-1].startswith("例：") else len(lines),
                                     "引用这条发 " + render("/ban use") + " 可选为本局")
                    delivered, data = await group_action("send_group_msg", {
                        "message": [{"type": "text", "data": {"text": _compact_text("\n".join(lines))}}],
                    })
                    if delivered:
                        try:
                            await asyncio.to_thread(uploads.report_code, _message_id(data.get("message_id")), job.ban_result_code)
                        except sqlite3.Error:
                            _LOG.warning("Could not index a Ban result for replies")
                elif result:
                    await send_group_text(result)
                return
            if job.command.name == "task_appendix" and tasks:
                async with app.state.queue.local_locks["appendix"]:
                    await appendix(job)
                return
            if job.queue_notice is not None and not discussions:
                await job.queue_notice
            if job.uses_model and service_store is not None:
                state = await asyncio.to_thread(service_store.bot_service_state, allowed_group)
                if not state.accepting or job.pause_revision != state.pause_revision:
                    if job.ticket:
                        tasks.update(job.ticket.id, stage='paused', note='服务曾暂停，未自动继续。')
                    return
            with cancellation_scope(job.stop), match_scope(job.command.ban_code):
                await reply(job)
        except Exception as exc:
            _LOG.exception("Could not finish a reply (%s)", type(exc).__name__)
            if job.ticket and not job.stop.stopped:
                try:
                    task_id = job.ticket.id
                    tasks.update(task_id, stage="interrupted", note="处理异常，已保留可恢复的进度。")
                    resume = current_command_scheme().render(f"/resume -task T{task_id}")
                    await send_group_text(f"T{task_id} 处理异常，可用 {resume} 从已保存的进度继续。")
                except Exception:
                    _LOG.warning("Task interruption status could not be persisted")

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

    async def accepting_revision() -> tuple[int, int] | None:
        if service_store is None:
            return (0, 0)
        try:
            state = await asyncio.to_thread(service_store.bot_service_state, allowed_group)
        except sqlite3.Error as exc:
            _LOG.warning("Could not read bot service switches (%s)", type(exc).__name__)
            return None
        return state.pause_revision if state.accepting else None

    async def handle_poke(event: dict) -> None:
        # OneBot poke notices have no message_id. Neither admit a job nor consume a model turn.
        sender = _qq_id(event.get("user_id"))
        if (event.get("notice_type") != "notify" or event.get("sub_type") != "poke"
                or not allowed_group or _qq_id(event.get("group_id")) != allowed_group
                or _qq_id(event.get("self_id")) != account or _qq_id(event.get("target_id")) != account
                or not sender or sender == account):
            return
        if await accepting_revision() is None:
            return
        now = monotonic()
        while poke_until and next(iter(poke_until.values())) <= now:
            del poke_until[next(iter(poke_until))]
        if sender in poke_until:
            return
        poke_until[sender] = now + _POKE_COOLDOWN_SECONDS
        # Only expose timing and counters. Never forward question text, tool input or model output.
        jobs = [(i, item) for i, item in enumerate(pending.values()) if item.command.name == "ask"]
        if discussions:
            jobs = list(enumerate(discussions.visible(sender)))
        own = next((row for row in jobs if row[1].user_id == sender), None)
        active = next((row for row in jobs if row[1].progress.phase), None)
        selected = own or active
        if selected:
            ahead, item = selected
            text = live_summary(item, ahead)
            if discussions and len(jobs) > 1:
                text += "\n也可指定任务查询 " + current_command_scheme().render("/status -task T号") + " · " + "、".join(f"T{j.ticket.id}" for _,j in jobs)
        else:
            text = "当前没有正在处理的提问。" if jobs else "现在空闲，没有待处理的提问。"
        await send_update(text)

    @app.get("/healthz", status_code=204)
    async def health() -> Response:
        return Response(status_code=204, headers={"X-Bot-Version": app.version})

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

        if isinstance(event, dict) and (peer := peers.get(_qq_id(event.get("group_id")))):
            return await peer.state.dispatch(event)
        return await dispatch(event)

    async def dispatch(event: object) -> Response:
        if isinstance(event, dict) and event.get("post_type") == "notice":
            await handle_poke(event)
            return Response(status_code=204)

        job = _group_command(event, account, allowed_group, current_command_scheme(), config_dialogs, uploads)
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
        if job.command.name == "task_cancel":
            # Pin the target before any await. A late cancellation must not reach the next request.
            if discussions:
                await discussions.handle(job, manages_tasks(job))
            else:
                await cancel_job(job, current_job())
            return Response(status_code=204)
        revision = await accepting_revision()
        if revision is None:
            return Response(status_code=204)
        job.pause_revision = revision
        if job.command.name == "ban":
            response = await uploads.selection(job, current_command_scheme().render)
            if response is not None:
                await send_group_text(response)
                return Response(status_code=204)
        if job.command.ban_code:
            try:
                # Tasks, proposals, model context and resumptions always use the stable short code.
                code = job.command.ban_code
                if code == "本局":
                    code = await uploads.selected(job.user_id, current_command_scheme().render)
                job.command = replace(job.command, ban_code=decode_bans(code).code)
            except sqlite3.Error:
                await send_group_text("暂时无法读取本局。请直接在问题里加 -ban 和短码。")
                return Response(status_code=204)
            except ValueError as exc:
                await send_group_text(str(exc) + " 查看最近记录用 " + current_command_scheme().render("/ban list"))
                return Response(status_code=204)
        if forbidden_override(job):
            await send_group_text(_RESTRICTED, timeout=_NOTICE_TIMEOUT_SECONDS)
            return Response(status_code=204)
        if job.command.name == "team" or job.command.team:
            try:
                async with team_lock:
                    if job.command.name == "team":
                        render = current_command_scheme().render
                        fields = job.command.argument.split(maxsplit=1)
                        if fields and fields[0].lower() == "check":
                            code = await uploads.selected(job.user_id, render)
                            message = await asyncio.to_thread(teams.check, job.user_id, job.command.argument, code, render)
                        else:
                            message = await commit_in_thread(teams.command, job.user_id, job.command.argument, render)
                    else:
                        text = await asyncio.to_thread(teams.expand, job.user_id, job.command.argument,
                                                       job.command.team, job.command.swap, job.command.second_team)
                        job.command = replace(job.command, argument=text, team="", swap="", second_team="")
                        message = None
            except ValueError as exc:
                message = str(exc)
            except sqlite3.Error:
                message = "暂时无法读写队伍，请直接在问题里列出干员。"
            if message is not None:
                await send_group_text(message)
                return Response(status_code=204)
        if discussions and job.command.name in {"personal","research_accept","research_decline","ask"}:
            job = await discussions.handle(job)
            if not job:
                return Response(status_code=204)
        if job.command.name == "task_status":
            await task_command(job)
            return Response(status_code=204)
        if not job.uses_model and job.command.name not in {"task_resume", "task_resend"}:
            app.state.queue.start(job, process_job)
            return Response(status_code=204)
        async with app.state.admission:
            # A disconnected webhook must not leave a committed ticket outside the queue.
            admission = asyncio.create_task(enqueue(job, key, now))
            try:
                return await asyncio.shield(admission)
            except asyncio.CancelledError:
                await asyncio.gather(admission, return_exceptions=True)
                raise

    async def enqueue(job, key, now):
        target = job.replacing
        if job.uses_model and target is None and len(pending) >= max_pending:
            reply = _QUEUE_FULL_NOTICE
            if not job.command.is_help:
                with measure_usage() as usage:
                    footer = usage.footer(monotonic() - now)
                footer += await group_cost_footer(usage.totals())
                reply += "\n" + footer
            return JSONResponse({"reply": _compact_text(reply), "auto_escape": True, "at_sender": False})

        try:
            if job.command.name in ("task_resume", "task_resend"):
                job = await task_command(job)
                if job is None:
                    return Response(status_code=204)
            elif tasks and job.command.name == "ask":
                async with app.state.queue.local_locks["context"]:
                    if target is None:
                        job.ticket = await commit_in_thread(tasks.admit, job)
                    else:
                        # As with /cancel, do not yield between checking for delivery and
                        # stopping the worker. The new ticket takes the old one's slot.
                        if (pending.get(target.message_id) is not target or target.stop.stopped
                                or target.publishing or target.worker.done()):
                            raise ReplacementUnavailable
                        job.ticket = tasks.admit(job, replacing=target.ticket)
                        if job.ticket:
                            target.stop.cancel()
                            target.worker.cancel()
                            job.replacing = None
                if not job.ticket:
                    return Response(status_code=204)
        except ReplacementUnavailable:
            await send_group_text("原任务或讨论已变化，未替换。请查看任务状态。")
            return Response(status_code=204)
        except sqlite3.Error:
            recent.pop(key, None)
            _LOG.warning("Task admission failed")
            raise HTTPException(503, "Task storage unavailable") from None
        count = app.state.queue.start(job, process_job)
        if target is not None:
            text = (f"T{target.ticket.id} 已停止。新条件已受理 · T{job.ticket.id}\n"
                    "已存结果和用量保留，已发往上游的请求可能仍计费。")
            job.queue_notice = asyncio.create_task(send_stage(job, text))
        elif count:
            number = "两" if count == 2 else _chinese_number(count)
            if number.startswith("一十"):
                number = number[1:]
            text = _QUEUE_NOTICE_PREFIX + f"等我把手头这{number}件事干完就来帮你。"
            if job.ticket:
                text += f" · T{job.ticket.id}"
            job.queue_notice = asyncio.create_task(send_stage(job, text))
        elif discussions and job.ticket and job.command.name == "ask" and job.uses_model:
            # The ticket has committed, but the worker may still be waiting for
            # the configuration lock. A queued task already has its own receipt.
            text = f"收到，开始处理…… · T{job.ticket.id}"
            job.queue_notice = asyncio.create_task(send_stage(job, text))
        return Response(status_code=204)

    app.state.dispatch = dispatch
    return app
