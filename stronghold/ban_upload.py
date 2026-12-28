"""Short-lived, per-player screenshot prompts for an authenticated OneBot group."""
import asyncio
import base64
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from time import monotonic, time

import httpx

from .ban_codes import NAME_VERSION, decode, random_bans
from .ban_readings import resolve_command
from .ban_scan import BanImageError, MAX_BYTES, TOO_LARGE, recognize

_CDN = {"gchat.qpic.cn", "multimedia.nt.qq.com.cn", "multimedia.nt.qq.com", "multimedia.qfile.qq.com"}
_DOWNLOAD_ERROR = "没能从 QQ 取到这张图，请重新发送原图。"
MAX_BATCH = 30


async def _cdn(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = httpx.URL(url)
        if (parsed.scheme not in {"https", "http"} or parsed.host not in _CDN or parsed.port is not None
                or parsed.userinfo):
            return None
        # Separate, unauthenticated transport. Do not follow redirects or log QQ's signed URL.
        async with asyncio.timeout(5), httpx.AsyncHTTPTransport(trust_env=False) as client:
            request = httpx.Request("GET", parsed.copy_with(scheme="https"))
            response = await client.handle_async_request(request)
            try:
                if response.status_code != 200:
                    return None
                raw = bytearray()
                async for part in response.aiter_raw():
                    if len(raw) + len(part) > MAX_BYTES:
                        raise BanImageError(TOO_LARGE)
                    raw.extend(part)
                return bytes(raw)
            finally:
                await response.aclose()
    except (TimeoutError, httpx.HTTPError, httpx.InvalidURL):
        return None


def _inline(value):
    if isinstance(value, str) and value.startswith("base64://") and len(value) <= 4*MAX_BYTES//3 + 12:
        try:
            return base64.b64decode(value[9:], validate=True)
        except ValueError:
            return None
    return None


def _bridge_file(path):
    # Only a path returned by the authenticated loopback bridge, never event text.
    p = Path(path)
    if p.is_absolute() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and p.is_file():
        with p.open("rb") as stream:
            return stream.read(MAX_BYTES+1)


async def _fetch(segment, bridge):
    size = str(segment.get("file_size", ""))
    if size.isdecimal() and (len(size) > 10 or int(size) > MAX_BYTES):
        raise BanImageError(TOO_LARGE)
    file = segment.get("file") or segment.get("file_id")
    if raw := _inline(file):
        return raw
    if raw := await _cdn(segment.get("url")):
        return raw
    if isinstance(file, str) and 0 < len(file) <= 512 and "/" not in file and "\\" not in file:
        ok, data = await bridge("get_image", {"file": file}, timeout=7)
        if ok:
            if raw := _inline(data.get("file")) or _inline("base64://" + str(data.get("base64", ""))):
                return raw
            if isinstance(data.get("file"), str):
                if raw := await asyncio.to_thread(_bridge_file, data["file"]):
                    return raw
            if raw := await _cdn(data.get("url")):
                return raw
    raise BanImageError(_DOWNLOAD_ERROR)


@dataclass
class Prompt:
    expires: float
    sent_at: float
    revision: tuple
    busy: bool = False

    def retry(self, reason):
        self.expires = monotonic() + 120
        return f"作战简报读取失败\n{reason}\n2 分钟内直接重发即可，无需重新发起指令。"


class BanUploads:
    def __init__(self, memory, account, group):
        self.memory, self.account, self.group = memory, account, group
        self.waiting = {}
        self.selecting = {}
        self.recent = []
        self.slots = asyncio.Semaphore(2)
        self.players = {}
        self.reports = {}
        self.selection_lock = asyncio.Lock()

    def _player(self, user, code=None):
        """A selection is always explicit. Never fall back to the group's history."""
        if self.memory is None:
            if code:
                self.players[user] = code
            elif code == "":
                self.players.pop(user, None)
            return self.players.get(user)
        key = (self.account, self.group, user)
        with closing(self.memory._connect()) as db, db:
            if code:
                db.execute("INSERT OR REPLACE INTO player_matches (account,group_id,author,code) VALUES (?,?,?,?)",
                           (*key, code))
            elif code == "":
                db.execute("DELETE FROM player_matches WHERE account=? AND group_id=? AND author=?", key)
            row = db.execute("SELECT code FROM player_matches WHERE account=? AND group_id=? AND author=?", key).fetchone()
            return row[0] if row else None

    def report_code(self, message_id, code=None):
        """Index only single-match replies with a bridge receipt, never quoted text."""
        if not message_id or message_id == "0":
            return None
        if self.memory is None:
            if code:
                self.reports[message_id] = code
                if len(self.reports) > 100:
                    del self.reports[next(iter(self.reports))]
            return self.reports.get(message_id)
        scope = (self.account, self.group)
        with closing(self.memory._connect()) as db, db:
            if code:
                db.execute("INSERT OR REPLACE INTO match_reports (account,group_id,message_id,code) VALUES (?,?,?,?)",
                           (*scope, message_id, code))
                db.execute("""DELETE FROM match_reports WHERE rowid IN (
                              SELECT rowid FROM match_reports WHERE account=? AND group_id=?
                              ORDER BY rowid DESC LIMIT -1 OFFSET 100)""", scope)
                return code
            row = db.execute("SELECT code FROM match_reports WHERE account=? AND group_id=? AND message_id=?",
                             (*scope, message_id)).fetchone()
            return row[0] if row else None

    async def selected(self, user, render):
        async with self.selection_lock:
            code = await asyncio.to_thread(self._player, user)
        if not code:
            raise ValueError("你在本群还没选局。发 " + render("/ban use MATK") + "，或引用单局结果发 " + render("/ban use") + "。")
        return code

    async def selection(self, job, render):
        fields = job.command.argument.strip().split(maxsplit=1)
        if job.ban_images:
            if (fields and fields[0].lower() != "use") or len(fields) > 1 or job.reply_message_id is not None:
                return "请将一张截图与 " + render("/ban use") + " 一起发，别同时引用消息或填写代号。"
            if len(job.ban_images) != 1:
                return "一次只能识别一张图。请把指令和一张「确认本局信息」截图一起重发。"
            async with self.selection_lock:
                self.waiting.pop(job.user_id, None)
                if fields:
                    self.selecting[job.user_id] = job.message_id
            return None
        if not fields or fields[0].lower() not in {"use", "current", "clear"}:
            return None
        action = fields[0].lower()
        try:
            if action == "current":
                if len(fields) != 1:
                    return render("/ban current") + " 不需要代号。"
                match = decode(await self.selected(job.user_id, render))
                return "你在本群的本局　" + match.label() + "\n" + match.description()
            async with self.selection_lock:
                if action == "clear":
                    if len(fields) != 1:
                        return render("/ban clear") + " 不需要代号。"
                    await asyncio.to_thread(self._player, job.user_id, "")
                    self.selecting.pop(job.user_id, None)
                    return "已清除你在本群选择的局。已提交的题目不变。"
                code = fields[1] if len(fields) == 2 else await asyncio.to_thread(self.report_code, job.reply_message_id)
                if not code:
                    return "请引用本群最近的单局 Ban 结果，或直接发 " + render("/ban use MATK") + "。"
                match = decode(code)
                await asyncio.to_thread(self._player, job.user_id, match.code)
                self.selecting.pop(job.user_id, None)
            return (f"已选为你在本群的本局　{match.label()}\n" + match.description() +
                    "\n加 -局 才带入。例如 " + render("/ask -局 四本还剩谁？") + "\n清除用 " + render("/ban clear"))
        except ValueError as exc:
            return str(exc)
        except sqlite3.Error:
            return "暂时无法读写本局。可直接在问题里加 -ban 和短码。"

    def _history(self, code=None):
        if self.memory is None:
            if code:
                self.recent = [code, *(x for x in self.recent if x != code)][:5]
            return self.recent
        with closing(self.memory._connect()) as db, db:
            if code:
                db.execute("""INSERT OR REPLACE INTO match_bans
                              (account,group_id,code,seen,mapping_version) VALUES (?,?,?,?,?)""",
                           (self.account, self.group, code, time(), NAME_VERSION))
            return [r[0] for r in db.execute("""SELECT code FROM match_bans WHERE account=? AND group_id=?
                                               ORDER BY seen DESC LIMIT 5""", (self.account, self.group))]

    def pending(self, user):
        prompt = self.waiting.get(user)
        if prompt and monotonic() >= prompt.expires and not prompt.busy:
            del self.waiting[user]
            return None
        return prompt

    async def _scan(self, image, bridge):
        async with self.slots, asyncio.timeout(20):
            return await asyncio.to_thread(recognize, await _fetch(image, bridge))

    async def _inline_report(self, job, render, bridge):
        user = job.user_id
        choose = job.command.argument.strip().lower() == "use"
        # Recognition can finish after a newer screenshot, clear, or manual
        # selection. Only the last outstanding selection may commit a code.
        def superseded():
            return choose and self.selecting.get(user) != job.message_id
        try:
            if superseded():
                return
            try:
                match = await self._scan(job.ban_images[0], bridge)
            except (TimeoutError, OSError, ValueError) as error:
                if superseded():
                    return
                reason = str(error) if isinstance(error, BanImageError) else _DOWNLOAD_ERROR
                cmd = render("/ban use" if choose else "/ban")
                return f"未更改本局。{reason}\n请把 {cmd} 和一张清晰截图一起重发。"
            if not choose:
                job.ban_result_code = match.code
                return await self._record(match, render)
            async with self.selection_lock:
                if superseded():
                    return
                job.ban_result_code = match.code
                try:
                    await asyncio.to_thread(self._player, user, match.code)
                except sqlite3.Error:
                    return self._report(match, render, warning="识别成功，保存本局失败。请稍后用代号选局。")
                job.ban_selected = True
                self.selecting.pop(user, None)
            return await self._record(match, render, selected=True)
        finally:
            if choose and not superseded():
                self.selecting.pop(user, None)

    async def command(self, job, render, bridge):
        user = job.user_id
        argument = job.command.argument.strip()
        if job.command.name == "ban" and getattr(job, "ban_images", ()):
            return await self._inline_report(job, render, bridge)
        if job.command.name == "ban_image":
            prompt = self.pending(user)
            if (not prompt or prompt.busy or prompt.revision != job.pause_revision
                    or int(job.sent_at) < int(prompt.sent_at)):
                return
            if len(job.ban_images) != 1:
                return prompt.retry("一次只能识别一张图，请单独发送「确认本局信息」截图。")
            prompt.busy = True
            try:
                match = await self._scan(job.ban_images[0], bridge)
            except (TimeoutError, OSError, ValueError) as error:
                if self.waiting.get(user) is prompt:
                    return prompt.retry(str(error) if isinstance(error, BanImageError) else _DOWNLOAD_ERROR)
                return
            finally:
                prompt.busy = False
            if self.waiting.get(user) is not prompt:
                return
            del self.waiting[user]
            job.ban_result_code = match.code
            return await self._record(match, render)
        fields = argument.lower().split(maxsplit=1)
        if fields and fields[0] in {"random", "随机", "抽卡"}:
            if len(fields) == 1 and fields[0] != "抽卡":
                match = random_bans()
                job.ban_result_code = match.code
                return await self._record(match, render, drawn=True)
            value = fields[1] if len(fields) == 2 else "10"
            count = int(value) if len(value) <= 2 and value.isascii() and value.isdecimal() else 0
            if not 1 <= count <= MAX_BATCH:
                return f"一次可抽 1 到 {MAX_BATCH} 组。例：{render('/ban 抽卡 10')}"
            lines = [f"卫戍协议 · {count} 抽"]
            for _ in range(count):
                match = random_bans()
                first, second = match.parts
                line = f"#{match.number:06d} {match.han} · {match.code}　{match.origins()}".rstrip()
                if first.example or second.example:
                    line += f"　出池示例：{first.out_of_pool} / {second.out_of_pool}"
                lines.append(line)
            return "\n".join(lines)
        if not argument:
            for key in list(self.waiting):
                self.pending(key)
            self.waiting[user] = Prompt(monotonic()+120, job.sent_at, job.pause_revision)
            return ("正在等待作战简报……\n"
                    "请在 2 分钟内发一张「确认本局信息」截图，无需再次 @ 我。\n"
                    "保留左侧三排盟约图标即可，右侧地图可以裁掉。\n"
                    f"本地识别 · {render('/ban cancel')} 取消")
        if argument.lower() in {"cancel", "取消"}:
            async with self.selection_lock:
                if self.selecting.pop(user, None) is not None:
                    return "已取消这次识图选局。"
            return "已取消等图。" if self.waiting.pop(user, None) else "当前没有等你发图。"
        if argument.lower() in {"list", "列表"}:
            try:
                codes = await asyncio.to_thread(self._history)
            except sqlite3.Error:
                return "暂时无法读取本群最近记录，已有代号仍然有效。"
            if not codes:
                return f"本群还没有 Ban 位记录。发 {render('/ban')} 识图，或发 {render('/ban random')} 随机抽一局。"
            return "本群最近的 Ban 位\n" + "\n".join(
                f"{m.label()}\n{''.join(x[0] for x in m.core)} / {''.join(x[0] for x in m.addon)}"
                for m in map(decode, codes)) + "\n查看完整名单用 " + render("/ban " + codes[0])
        try:
            match, note = resolve_command(argument)
            job.ban_result_code = match.code
            return self._report(match, warning=note)
        except ValueError as exc:
            return str(exc) + " 查看最近记录用 " + render("/ban list")

    async def _record(self, match, render, *, drawn=False, selected=False):
        warning = ""
        try:
            await asyncio.to_thread(self._history, match.code)
        except sqlite3.Error:
            warning = "最近记录保存失败，代号仍然有效。"
        return self._report(match, render, drawn=drawn, warning=warning, selected=selected)

    @staticmethod
    def _report(match, render=None, *, drawn=False, warning="", selected=False):
        heading = "作战记录"
        if render is not None:
            title = "随机 Ban 位" if drawn else "作战简报"
            heading = f"卫戍协议 · {title}\n本局代号"
        heading += f"「{match.han}」· {match.code} · #{match.number:06d}"
        if origins := match.origins():
            heading += "\n" + origins
        parts = [heading, "▸ 核心禁用\n" + "、".join(match.core), "▸ 附加禁用\n" + "、".join(match.addon)]
        if any(part.example for part in match.parts):
            first, second = match.parts
            parts.append(f"出池示例　大盟约·{first.out_of_pool} / 小盟约·{second.out_of_pool}")
        if warning:
            parts.append(warning)
        if render is not None:
            example = render("/ask -局 四本还剩谁？" if selected else f"/ask -ban {match.han} 你的问题").removeprefix("@Bot ")
            parts.append(f"例：{example}")
        return "\n".join(parts)
