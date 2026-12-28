"""Bot releases are independent of the game patch and the upstream engine revision."""
import asyncio
import logging
import os
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile
from zoneinfo import ZoneInfo

LOG = logging.getLogger(__name__)
CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
_HEADER = "# 卫戍协议 Bot 更新记录"
_VERSION = r"(?:0|[1-9][0-9]{0,5})"
_ENTRY = re.compile(rf"## v({_VERSION}\.{_VERSION}\.{_VERSION}) · (\d{{4}}-\d{{2}}-\d{{2}})\n\n([^\n]+)")
_STATES = {"uncertain": "发送结果待核实", "accepted": "QQ 已受理", "confirmed": "已回读确认",
           "rejected": "QQ 拒绝发送", "pending": "待发送", "rollback": "旧版本，跳过通知",
           "mismatch": "通知绑定不一致，已阻止发送", "conflict": "已发布的版本记录被修改",
           "legacy": "旧版已有通知记录，不补发私信"}


def _number(version):
    return tuple(map(int, version.split(".")))


@dataclass(frozen=True)
class Release:
    version: str
    day: str
    summary: str

    def __post_init__(self):
        date.fromisoformat(self.day)
        if (not 1 <= len(self.summary) <= 120 or self.summary != self.summary.strip()
                or not self.summary.isprintable() or re.search(r"\[CQ:|https?://|@|\d{7,}|sk-|api[_ ]?key", self.summary, re.I)):
            raise ValueError("更新说明请用 1～120 字单行纯文本，勿写账号、密钥、链接或 @")

    @property
    def message(self):
        return f"卫戍协议 Bot v{self.version}\n{self.summary}"

    def entry(self):
        return f"## v{self.version} · {self.day}\n\n{self.summary}"


def history(path=CHANGELOG):
    header, *entries = path.read_text(encoding="utf8").rstrip("\n").split("\n\n## ")
    if header != _HEADER or not entries:
        raise ValueError("缺少 Bot 版本记录")
    result = []
    for text in entries:
        match = _ENTRY.fullmatch("## " + text)
        if not match:
            raise ValueError("更新记录格式错误，请用 release 命令升版")
        release = Release(*match.groups())
        if result and _number(release.version) >= _number(result[-1].version):
            raise ValueError("更新记录需要按版本号严格降序排列")
        result.append(release)
    return result


def snapshot(release, root=CHANGELOG.parent, *, create=False):
    """Pin a private copy of the deployed program. No databases, credentials or runtime files."""
    folder = root / "private" / "releases" / ("v" + release.version)
    archive = folder / "source.zip"
    if not create and not archive.exists():
        return "尚未保存上线源码"
    patterns = ("stronghold/*.py", "stronghold/report_theme.css", "stronghold/data/*.json", "tools/*.py", "tools/*.mjs",
                ".agents/skills/**/*.md", ".agents/skills/**/*.json", "CHANGELOG.md", "requirements.txt")
    files = {p.relative_to(root).as_posix(): p.read_bytes() for pattern in patterns for p in root.glob(pattern)
             if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root)}
    if create and not archive.exists():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=folder) as temp:
            with ZipFile(temp, "w", ZIP_DEFLATED) as output:
                for name, data in files.items():
                    output.writestr(name, data)
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, archive)
            except FileExistsError:
                pass
    with ZipFile(archive) as saved:
        if set(saved.namelist()) != files.keys() or any(saved.read(k) != v for k, v in files.items()):
            return "当前源码已有改动，请在下一次上线前升版"
    return "源码与已存版本一致"


def bump(level, summary, path=CHANGELOG):
    import fcntl
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    staged = None
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        previous = history(path)
        major, minor, patch = _number(previous[0].version)
        number = {"major": (major + 1, 0, 0), "minor": (major, minor + 1, 0),
                  "patch": (major, minor, patch + 1)}[level]
        day = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
        new = Release(".".join(map(str, number)), day, summary)
        if summary == previous[0].summary:
            raise ValueError("与上一版说明相同，请检查是否重复升版")
        with NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent, delete=False) as stream:
            staged = Path(stream.name)
            stream.write(_HEADER + "\n\n" + "\n\n".join(r.entry() for r in [new, *previous]) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        history(staged)
        staged.chmod(path.stat().st_mode & 0o777)
        os.replace(staged, path)
        os.fsync(directory)
        return new
    finally:
        if staged:
            staged.unlink(missing_ok=True)
        os.close(directory)


def _state(db, release, account, recipient):
    state = "pending"
    # Legacy group receipts are immutable. Never replay a previous group release into a private chat.
    for row in db.execute("SELECT version,account,entry FROM bot_releases"):
        if account != row["account"]:
            return "mismatch"
        if _number(row["version"]) > _number(release.version):
            return "rollback"
        if row["version"] == release.version:
            state = "legacy" if row["entry"] == release.entry() else "conflict"
    for row in db.execute("SELECT * FROM bot_private_releases"):
        if (account, recipient) != (row["account"], row["user_id"]):
            return "mismatch"
        if _number(row["version"]) > _number(release.version):
            return "rollback"
        if row["version"] == release.version:
            state = row["state"] if row["entry"] == release.entry() else "conflict"
    return state


def status(memory, release, account, recipient):
    with closing(memory._connect()) as db:
        return _STATES[_state(db, release, account, recipient)]


def _claim(memory, release, account, recipient):
    # Claim before sending. A crash or timeout cannot safely be retried as a new post.
    with closing(memory._connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if _state(db, release, account, recipient) not in ("pending", "rejected"):
            return False
        db.execute("""INSERT INTO bot_private_releases(version,account,user_id,entry,state)
                      VALUES (?,?,?,?,'uncertain') ON CONFLICT(version) DO UPDATE
                      SET state='uncertain', updated=CURRENT_TIMESTAMP""",
                   (release.version, account, recipient, release.entry()))
        return True


async def _private_receipt(request, mid, account, recipient, text):
    def matches(msg):
        return (isinstance(msg, dict) and msg.get("message_type") == "private"
                and str(msg.get("message_id")) == mid
                and str((msg.get("sender") or {}).get("user_id")) == account
                and msg.get("raw_message") == text)

    read, message = await request("get_msg", {"message_id": int(mid)}, timeout=5)
    if read and matches(message):
        target = message.get("target_id") or message.get("peer_id")
        if target:
            return str(target) == recipient
        if str(message.get("user_id")) == recipient:
            return True
    # Some bridges only expose the sender on outgoing private messages.
    ok, history = await request("get_friend_msg_history", {"user_id": int(recipient), "count": 5}, timeout=5)
    return bool(ok and any(matches(item) for item in (history.get("messages") or ())))


async def announce(memory, release, account, recipient, bot_admins, request):
    """Only the explicitly pinned administrator may receive a version notice."""
    if (not re.fullmatch(r"[1-9][0-9]{4,19}", recipient)
            or recipient == account or recipient not in bot_admins):
        return "未启用或私信收件人不是指定的 Bot 管理员"
    with closing(memory._connect()) as db:
        state = _state(db, release, account, recipient)
    if state not in ("pending", "rejected"):
        return _STATES[state]
    if not memory.bot_service_state("").bot_enabled:
        return "通知已暂停"
    ok, identity = await request("get_login_info", {}, timeout=5)
    if not ok or str(identity.get("user_id")) != account:
        return "无法确认登录账号"
    ok, info = await request("get_stranger_info", {"user_id": int(recipient)}, timeout=5)
    if not ok or str(info.get("user_id")) != recipient:
        return "无法确认私信收件人"
    if not memory.bot_service_state("").bot_enabled:
        return "通知已暂停"
    if not _claim(memory, release, account, recipient):
        return status(memory, release, account, recipient)
    ok, sent = await request("send_private_msg", {
        "user_id": int(recipient), "message": [{"type": "text", "data": {"text": release.message}}],
    }, timeout=10)
    mid = str(sent.get("message_id", ""))
    state = "rejected" if ok is False else "uncertain"
    if ok and re.fullmatch(r"-?[1-9][0-9]*", mid):
        state = "accepted"
        if await _private_receipt(request, mid, account, recipient, release.message):
            state = "confirmed"
    with closing(memory._connect()) as db, db:
        db.execute("""UPDATE bot_private_releases SET state=?,message_id=?,updated=CURRENT_TIMESTAMP
                      WHERE version=? AND state='uncertain'""", (state, mid, release.version))
    return _STATES[state]


async def after_start(server, app, release, destination):
    """Wait for the HTTP listener, so failed starts never announce a release."""
    if not destination:
        return
    try:
        while not server.started:
            await asyncio.sleep(0.1)
        while not server.should_exit:
            result = await app.state.announce_release(release, destination)
            LOG.info("Bot v%s · %s", release.version, result)
            if result not in {"无法确认登录账号", "无法确认私信收件人", "通知已暂停"}:
                return
            # Only read-only preflight checks are retried automatically.
            await asyncio.sleep(60)
    except Exception as exc:
        LOG.warning("Bot v%s 更新通知异常 (%s)，请核对 release 状态", release.version, type(exc).__name__)
