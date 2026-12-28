"""Read explicit, same-round shared refresh constraints from player questions."""

import json
import re

from .ban_codes import current_bans, decode
from .count_words import HAN_COUNT, count_value
from .joint_relay import route
from .probability import display_probability
from .round_gift import _names


_N = rf"(\d{{1,6}}|{HAN_COUNT})"
_TOTAL = re.compile(r"(?:两个人|两人|我们|咱俩)?(?:总共|一共|合计|共用|加起来|合起来)"
                    r"(只来得及|最多|只能|只够|还能|能|改成|改为|还剩|只剩|还有|上限为?)?"
                    r"(?:手动刷新|手刷|刷新|刷)?" + _N + r"(?:排|次)(?:刷新机会|手刷|刷新)?")
_MISS = re.compile(r"([甲乙])(?:已经|已|刚才?|先|总共|一共|累计|合计)?(又|再)?(?:手刷|刷新|刷)了?" +
                   _N + r"(?:排|次)[，,]?(?:全都|都|全|也)?(?:没出|没中|没刷到|落空|空了|没来)(?:目标)?")
_REMAIN = re.compile(r"([^，,。；;、？！?！]{1,16}?)(?:只剩|还剩|剩下?)"+_N+r"(?:份|张)")
_LEVEL = re.compile(r"(?:两个人|两人|我们|咱俩|双方)(?:都在|都是|都|同为|同是|均为)?"+_N+"本")
_MONEY = re.compile(r"([甲乙])(?:是|有|手里有?|预算为?|手上有?)?"+_N+"[块元金]")
_FREE = re.compile(r"(?:有|含|还有)?"+_N+r"次(?:免刷|免费刷新|免费手刷)")
_STOP = re.compile(r"下轮|下回合|隔轮|升本|升精|追精|卖[牌掉出了]|已买|买到了|买了|已经刷|刷了|队友拿走|拿走|保留本排|锁店|已经有|已亮|亮了|这排有|已占|占用|"
                   r"各自最多|每人最多|只算付费|免刷不|不含免刷|不用就|转账|转钱|送钱|折扣|保底|不共用|不能换人")
_SIDE = {"甲": "a", "乙": "b"}


def _clean(text):
    text = re.sub(r"\s+", "", text).replace("队友", "乙")
    return re.sub("我(?!们)", "甲", text).strip("，。！？?!,.")


def _board(text):
    if _STOP.search(text) or "刷" not in text:
        return {}
    totals = _TOTAL.findall(text)
    if len(totals) != 1 or totals[0][0] in ("还剩", "只剩", "还有"):
        return {}
    codes = re.findall(r"(?<![a-zA-Z])[a-zA-Z]{4}(?![a-zA-Z])", text)
    active = current_bans()
    if len(codes) > 1 or not (codes or active):
        return {}
    try:
        code = decode(codes[0]).code if codes else active.code
    except ValueError:
        return {}
    if active and active.code != code:
        return {}
    c = dict(shared_refreshes=count_value(totals[0][1]), ban_code=code)
    same = _LEVEL.findall(text)
    wallets = list(_MONEY.finditer(text))
    if len(wallets) != 2 or len({m[1] for m in wallets}) != 2:
        return {}
    names = _names()
    for index, m in enumerate(wallets):
        part = text[m.end():wallets[index+1].start() if not index else None]
        part = re.split("[；;。？！?!]", part)[0].strip("，,、")
        own = re.findall(m[1]+r"(?:是|在)?"+_N+"本", text)
        if len(own)+len(same) != 1:
            return {}
        free = _FREE.findall(part)
        if len(free) > 1:
            return {}
        part = _FREE.sub("", part)
        part = re.sub(r"^(?:没有|没|无)免刷", "", part).strip("，,、")
        part = re.sub(r"^(?:能买|要买|想买|可买|找|要|追|买|目标是?)", "", part)
        part = re.split("[，,]", part)[0]
        picks = re.split("或者|或|、|/|和", re.sub(r"(?:任一(?:人|张)?|都行|任选一张)$", "", part))
        if not set(picks) <= names or len(set(picks)) != len(picks):
            return {}
        c[_SIDE[m[1]]] = dict(level=count_value((same or own)[0]), budget=count_value(m[2]),
                              free_refreshes=count_value(free[0]) if free else 0, alternatives=picks)
    for name, amount in _REMAIN.findall(text):
        if name not in names or name in c.get("remaining", {}):
            return {}
        c.setdefault("remaining", {})[name] = count_value(amount)
    return c


def _update(c, text):
    text = re.sub(r"^(?:那|现在|如果|改一下|这次|本轮|这轮){1,3}", "", text).removesuffix("呢")
    if m := _TOTAL.fullmatch(text):
        spent = sum(c.get("missed", {}).values()) if m[1] in ("还剩", "只剩", "还有") else 0
        c["shared_refreshes"] = spent + count_value(m[2])
    elif m := _MISS.fullmatch(text):
        missed = c.setdefault("missed", {})
        key = _SIDE[m[1]]
        missed[key] = count_value(m[3]) + (missed.get(key, 0) if m[2] else 0)
    elif m := _REMAIN.fullmatch(text):
        if m[1] not in _names():
            return False
        c.setdefault("remaining", {})[m[1]] = count_value(m[2])
    elif m := re.fullmatch(r"([甲乙])(?:预算|开刷前)?(?:改为|有|改成|是)?"+_N+r"([块元金]|次免刷|次免费刷新)", text):
        if c.get("missed") and "开刷前" not in text:
            return False
        field = "budget" if len(m[3]) == 1 else "free_refreshes"
        c[_SIDE[m[1]]][field] = count_value(m[2])
    else:
        return False
    return True


def read(question, previous=()):
    if not question or not any(("合计" in t or "总共" in t or "一共" in t or "共用" in t
                                or "加起来" in t or "合起来" in t) and "刷" in t for t in (*previous, question)):
        return {}
    changes = []
    for raw in reversed((*previous, question)):
        text = _clean(raw)
        if c := _board(text):
            for item in reversed(changes):
                if not _update(c, item):
                    return {}
            return c
        if len(text) > 60:
            break
        changes.append(text)
    return {}


def bind(raw, c):
    """Only fill omissions in compatible calls. Keep independent trials intact."""
    if not c:
        return raw
    try:
        args = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    if not isinstance(args, dict) or args.keys() - c.keys():
        return raw
    for key, value in args.items():
        if key in ("a", "b"):
            if not isinstance(value, dict) or any(k not in c[key] or type(v) is not type(c[key][k]) or v != c[key][k]
                                                  for k, v in value.items()):
                return raw
        elif (type(value) is not type(c[key]) or value != c[key] or
              isinstance(value, dict) and any(type(v) is not int for v in value.values())):
            return raw
    return json.dumps(c, ensure_ascii=False)


def matches(c, result):
    if not c or not isinstance(result, dict) or "shared" not in result:
        return False
    s = result["shared"]
    return (c["ban_code"] == result.get("ban_code") and c["shared_refreshes"] == s.get("limit")
            and c.get("missed", {}) == s.get("missed") and c.get("remaining", {}) == result.get("reported_remaining", {})
            and not result.get("taken", {}).keys()-c.get("remaining", {}).keys()
            and all(set(c[k]["alternatives"]) == set(result[k]["alternatives"])
                    and all(c[k][field] == result[k][field] for field in ("budget", "level", "free_refreshes"))
                    for k in "ab"))


def guide(c):
    return ("\n两人共用刷新次数，用 plan_joint_shops 核对以下条件，未报免刷按零。"
            "shared_refreshes 含双方已刷空的排数，missed 按人填累计值，钱和免刷都填最初的数。"
            "只从下一排起算，免刷也占一次，普通池看到买得起的备选就买一张并停。"
            + json.dumps(c, ensure_ascii=False))


def note(results, c):
    r = next((r for name, r in reversed(results) if name == "plan_joint_shops" and matches(c, r)), None)
    if not r:
        return guide(c)
    s = r["shared"]
    start = f"两人共用刷新次数，还剩{s['left']}排。"
    if s["reason"]:
        return start + s["reason"] + "这轮无法让两人都买到。"
    return (start + "一直落空才按顺序往下刷，" + route(s["order"]) + "。双方都买到约"
            + display_probability(s["both_buy"]) + "。看 steps 各排优先买谁，买到后直接让另一个人刷。"
            "if_bought 分人选给出队友还能有效刷几排和成功率。fixed.best_a 是不互借时甲的最优排数，余下给乙。"
            "first_vs_fixed_pp 是共用余次但不主动换人的最佳先手与定额之差，switch_gain_pp 是空排可换人另多的部分，"
            "share_gain_pp 是两者合计。单位都是百分点，差别小时说明近似相同。")
