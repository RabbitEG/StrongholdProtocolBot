"""Group-scoped control plane. A research proposal never owns the worker it targets."""
from __future__ import annotations

import asyncio
import re
import secrets
from dataclasses import dataclass, replace
from time import monotonic

from .routing import answer_references, is_fresh_question
from .battle_scope import layer_turns, player_layer_axes
from .question_edits import layer_replacement, literal_replacement, question_turns, revised_question


_NUMBER = re.compile(r"(?<![a-z0-9])T([1-9]\d{0,17})(?![a-z0-9])", re.I)
_KEEP = re.compile(r"(?:请)?(?:别停|不要停|不用停|别取消|不要取消|继续算)(?:[，, ]*(?:继续算|继续|别停))?[啦吧啊了。！!]*$")
_STOP = re.compile(
    r"(?:麻烦|请|帮我|先|赶紧|直接|立刻|马上|把|停止计算|这道题|前面|上面|刚才|那个|这个|的|任务|研究|问题|\s)*"
    r"(?:停止计算|停下|停掉|停止|停|别算|不算|不用算|不要算|取消|中止|终止|别继续算)"
    r"(?:前面|刚才|这道题|这个|那个|的|计算|任务|研究|问题|一下|啦|了|吧|啊|先|[，,\s。！!])*$")
_EDIT = re.compile(r"(?:改成|改为|换成|改看|改用|换到|更正为|重新按|纠正为|说错了.{1,8}是|不算了[，, ]+按|把[^，,。！？!?]{1,28}改到).+")
_APPEND = re.compile(r"^(?:那|再算|再加|追加|沿用|顺便|也算|接着|继续|补一|同时|如果|要是|假如|不如)|呢[？?]?$")
_DECLINED_EDIT = re.compile(
    r"(?:不要|不用|无需|不必|(?<![分特别级])别(?!的)|不想|没(?:有)?(?:让你|说(?:过)?要?)|不(?:是|打算)要?)"
    r"[^，,。！？!?；;]{0,36}(?:改|换|调|更正|纠正|重新按)")
_BOTH = re.compile(
    r"前后|改[之以]前|改前|(?:都|各|也|分别)(?:算|测|跑|对照)|再算一档|两(?:种|档|个|组)(?:都|并排|一起)|"
    r"原(?:题|先|来|方案).{0,8}(?:也要|也算|保留|继续算)|保留原(?:题|方案|结果|来那档)|"
    r"(?:别|不要|不用)(?:停|取消|中止)|另(?:开|起|算)一题")


def intent(question):
    """Only unambiguous commands may discard work. Conditional comparisons are questions."""
    text = _NUMBER.sub("", question).strip(" ，,：:")
    if _KEEP.fullmatch(text):
        return "continue"
    if _STOP.fullmatch(text):
        return "stop"
    if not _EDIT.search(text):
        return "ask"
    compact = re.sub(r"\s+", "", text)
    if _APPEND.search(compact) or _BOTH.search(compact) or re.search(
            r"不(?:要|用)?改|(?<![分特别级])别改|可以|能不能|怎样|如何|会不会|怎么|对比|相比|是否|多少|会更|有啥|"
            r"能否|提升|收益|假设|如果|假如|要是|^若|什么|区别|吗|[?？]", compact):
        return "ask"
    if _DECLINED_EDIT.search(compact):
        # A standalone veto needs no new request. Leave additional questions
        # to the normal answer path without interrupting the active work.
        return "ask" if re.search(r"[，,。；;].+|差别", text) else "continue"
    return "edit"


def _instruction(text):
    return _NUMBER.sub("", text).strip(" ，,：:")


def _edit_candidates(jobs, text, *, explicit):
    """Narrow visible tasks by the old value. Do not interrupt work on a guess."""
    edit = _instruction(text)
    literal = literal_replacement(edit)
    if literal:
        matches = []
        for job in jobs:
            hits = literal.hits(question_turns(job.command.argument))
            if job.preview_layers and literal.unit in ("", "层"):
                axes = player_layer_axes(layer_turns(job.command.argument))
                if any(value == int(literal.old) and value not in axes.get(name, ())
                       for name, value in job.preview_layers.items()):
                    return [], f"初算里有 {literal.label}。请写明要改的条件名，原任务继续。"
            if hits:
                matches.append((job, len(hits)))
        if not matches:
            return [], f"在进行中的题目里没找到 {literal.label}。请带上条件名或引用原答复，原任务继续。"
        if len(matches) == 1 and matches[0][1] > 1:
            return [], (f"T{matches[0][0].ticket.id} 里有多处 {literal.label}，要改哪一项？"
                        "请带上条件名再说一次，原题继续算。")
        return [job for job, _ in matches], ""

    change = layer_replacement(edit)
    if not change:
        return jobs, ""
    candidates = []
    for job in jobs:
        if job.ticket.operation != "answer":
            continue
        levels = player_layer_axes(layer_turns(job.command.argument)).get(change.name, ())
        if not levels and change.name in job.preview_layers:
            if job.preview_confirmed:
                levels = (job.preview_layers[change.name],)
            elif not explicit and job.preview_layers[change.name] == change.old:
                return [], (f"还没确认初算是否送达。要改哪道题的{change.name} {change.old} 层？"
                            "请引用原题或带上任务号。原任务继续。")
        candidates.append((job, levels))
    if not explicit:
        return [job for job, levels in candidates if change.old in levels], ""
    if len(candidates) == 1:
        target, levels = candidates[0]
        if levels and change.old not in levels:
            actual = "、".join(map(str, levels[:6]))
            return [], (f"T{target.ticket.id} 的{change.name}是 {actual} 层，"
                        f"没有要改的 {change.old} 层。原任务继续。")
    return jobs, ""


@dataclass
class Proposal:
    target: object
    action: str
    instruction: str
    expires: float
    approval: asyncio.Future | None = None
    ban_code: str = ""


class Discussions:
    def __init__(self, store, pending, scheme, send):
        self.store = store
        self.pending = pending
        self.scheme = scheme
        self.send = send
        self.proposals = {}

    def visible(self, user):
        context = self.store.discussion(user)
        return [j for j in self.pending.values() if j.ticket and not j.stop.stopped
                and j.ticket.context_number == context and (context >= 0 or j.user_id == user)]

    def clean(self):
        for code, p in list(self.proposals.items()):
            if p.expires <= monotonic() or p.target.worker.done() or p.target.stop.stopped:
                self.proposals.pop(code)
                if p.approval and not p.approval.done():
                    p.approval.set_result(False)

    async def propose(self, target, action, instruction, approval=None, *, ban_code=""):
        self.clean()
        if len(self.proposals) >= 64:
            await self.send("等待确认的请求太多，本次保持原方案。")
            return None
        code = secrets.token_hex(4)
        self.proposals[code] = Proposal(target, action, instruction, monotonic()+300, approval, ban_code)
        if ban_code:
            instruction += f"\n本局 Ban 代号 {ban_code}"
        render = self.scheme().render
        title = {"stop":"停止", "edit":"替换条件", "expand":"扩大研究"}[action]
        await self.send(f"T{target.ticket.id}「{target.command.argument[:140]}」申请{title}。\n{instruction}\n"
                        f"请原提问者在 5 分钟内回复 {render('/confirm -id '+code)} 或 {render('/decline -id '+code)}。")
        return code

    async def handle(self, job, admin=False):
        cmd = job.command
        ban_code = cmd.ban_code
        self.clean()
        if cmd.name == 'personal':
            number = self.store.discussion(job.user_id, {"-on": True,"-off": False}.get(cmd.argument))
            await self.send("已进入个人讨论。上下文和控制权仅限本人，消息仍在群内可见。"
                            if number < 0 else "当前使用群共享讨论。个人讨论会保留，下次开启可续接。")
            return None
        if cmd.name in ('research_accept', 'research_decline'):
            p = self.proposals.get(cmd.argument)
            if not p or p.target.user_id != job.user_id:
                await self.send("确认码已失效或你不是这道题的发起者。")
                return None
            target, action, text = p.target, p.action, p.instruction
            ban_code = p.ban_code
            del self.proposals[cmd.argument]
            accepted = cmd.name == "research_accept"
            if p.approval is not None:
                if not p.approval.done():
                    p.approval.set_result(accepted)
                await self.send("已同意扩大研究。" if accepted else "不扩大研究，整理已有结果。")
                return None
            if not accepted:
                await self.send(f"已拒绝变更，T{target.ticket.id} 继续。")
                return None
            if target not in self.visible(job.user_id):
                await self.send("原讨论已切换或任务已结束，未修改。")
                return None
        else:
            text = cmd.argument
            # An exchange number points at a recorded answer. Let the answer
            # selector validate it before touching any running task.
            if cmd.name == 'ask' and (is_fresh_question(text, cmd.context_mode) or answer_references(text)):
                return job
            action = "stop" if cmd.name == "task_cancel" else intent(text)
            if action == "ask":
                return job
            if action == "continue":
                await self.send("会继续原研究。" if self.visible(job.user_id) else "当前没有进行中的研究。")
                return None
            if cmd.name == "task_cancel" and text == "quote" and not job.reply_message_id:
                await self.send("请引用任务消息或填写任务号。")
                return None
            numbers = set(_NUMBER.findall(text))
            if action == "edit" and cmd.context_mode == "follow" and not (numbers or job.reply_message_id):
                # Bare /follow targets the author's last answer as of admission.
                return job
            jobs = self.visible(job.user_id)
            if numbers:
                jobs = [j for j in jobs if str(j.ticket.id) in numbers]
            if job.reply_message_id:
                quoted = self.store.resolve("", job.reply_message_id, job.user_id, True, follow_corrections=False)
                jobs = [j for j in jobs if quoted and j.ticket.id == quoted.id]
            if action == "edit" and jobs:
                jobs, reason = _edit_candidates(jobs, text, explicit=bool(numbers or job.reply_message_id))
                if reason:
                    await self.send(reason)
                    return None
            if not numbers and not job.reply_message_id and len(jobs) > 1:
                own = [j for j in jobs if j.user_id == job.user_id]
                if len(own) == 1 and re.search(r"我(?:自己)?的", text):
                    jobs = own
            if not jobs and action == "edit":
                # A correction to a finished answer is an ordinary follow-up.
                return job
            if len(jobs) != 1 or len(numbers) > 1:
                options = "、".join(f"T{j.ticket.id} {j.command.argument[:28]}" for j in jobs[:8])
                await self.send("请指定要变更的任务号或引用原题。" + options if options else "没有找到可停止的任务。")
                return None
            target = jobs[0]
            if int(job.sent_at) < int(target.sent_at):
                await self.send("这条指令早于目标任务，未执行。")
                return None
            if target.user_id != job.user_id and not (admin and cmd.name == "task_cancel"):
                await self.propose(target, action, text or "停止当前研究", ban_code=ban_code)
                return None

        if action == "edit":
            # Keep the initiator's model choices. Admission commits both sides of the edit.
            prompt = revised_question(target.command.argument, _instruction(text))
            revised = replace(target.command, argument=prompt, ban_code=ban_code or target.command.ban_code)
            return replace(job, command=revised, reply_message_id=target.reply_message_id, replacing=target)
        if target.publishing or not self.store.cancel(target.ticket.id, before_delivery=True):
            await self.send("任务已结束或进入发送阶段，无法撤回。")
            return None
        target.stop.cancel()
        target.worker.cancel()
        label = f"T{target.ticket.id} 已停止。已存结果和用量保留，已发往上游的请求可能仍计费。"
        await self.send(label + "如需续算，使用 " + self.scheme().render(f"/resume -task T{target.ticket.id}"))
        return None
