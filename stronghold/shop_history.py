"""Shop observations and plans for a fixed roster and unchanged stock."""

import re

from .count_words import HAN_COUNT, count_value
from .operator_aliases import normalize


def checked_rows(value, field):
    """Keep the existing 150-row bound and a single canonical JSON representation."""
    if (not isinstance(value, dict) or not value or not value.keys() <= set("123456")
            or any(type(n) is not int or n <= 0 for n in value.values()) or sum(value.values()) > 150):
        raise ValueError(f"{field} 请按 1 到 6 本分别填正整数排数，合计最多 150 排。")
    return dict(sorted(value.items()))


def checked_misses(value):
    return checked_rows(value, "missed_by_level")


def describe_misses(history):
    return "、".join(f"{level} 本 {rows} 排" for level, rows in history.items())


LEVEL = re.compile(r"(?<!\d)([一二三四五六1-6])\s*本")
UPGRADE = re.compile(r"(?<!晋)升(?:级)?(?:上|到|至)?\s*([一二三四五六1-6])\s*本")
ROW_COUNT = rf"(\d{{1,3}}|{HAN_COUNT})"
_REWARD = r"(?:晋升奖励|升精奖励|晋升三选一)"
_OFFER_UNIT = r"(?:次|回(?!\s*合))"
COUNTED_REWARD = re.compile(
    rf"(?:碰|{_REWARD})\s*(?:了|过)?\s*{ROW_COUNT}\s*{_OFFER_UNIT}|"
    rf"(?<![\d一二两三四五六七八九十]){ROW_COUNT}\s*{_OFFER_UNIT}\s*{_REWARD}")
_CHANCE = re.compile(r"概率|几率|机率|命中率|出货率|几成|多(?:罕见|难得|倒霉|背|黑)|"
                     r"(?:常见|正常|稀有|罕见|脸黑|算背)(?:吗|么|不|嘛)|有多大可能")


def promotion_window(question):
    """One fixed set of promotion offers, distinct from a prior observation or a shop plan."""
    text = normalize(question)
    levels = LEVEL.findall(text)
    rewards = list(COUNTED_REWARD.finditer(text))
    if (len(levels) != 1 or len(rewards) != 1 or not _CHANCE.search(text)
            or re.search(rf"刷新|(?:刷|搜|d)\s*(?:了|过)?\s*{ROW_COUNT}|{ROW_COUNT}\s*排|复奏|二重奏|连锁|"
                         r"(?:留池|出池|被禁|被ban)的?(?:概率|几率)|伤害|攻击|碰撞|对战|胜率|获胜|赢|自定义|假想池|独立模拟", text)):
        return None
    reward = rewards[0]
    if (re.search(r"(?:不|别|没|不是|不算|不计|不考虑|不用|不要)\s*$", text[:reward.start()])
            or re.search(r"接下来|之后再|下[一1]?(?:次|碰|回)|再(?:碰|看|抽|刷|来)|后续", text[reward.end():])):
        return None
    count = count_value(reward[1] or reward[2])
    return (count_value(levels[0]), count) if 1 <= count <= 150 else None


RESTART = re.compile(
    r"(?<!不)(?<!别)(?<!没)(?<!没有)(?<!不是)(?<!并非)(?<!不要)(?<!不用)"
    r"(?:重新开始|重开(?:一局)?|新(?:开|的)?一局|下一局|换一?局|不沿用|不继承)")


def current_game(text):
    """Split at the last explicit boundary, including within the same message."""
    matches = list(RESTART.finditer(text))
    last = matches[-1] if matches else None
    return (last, text[last.end():]) if last else (None, text)


def _upgrade_on_miss(before_count, after_count):
    """A future stop-on-hit rule leaves the opportunity to hit in the first block."""
    if not re.search(r"(?:先|再|继续|接着|计划|准备|打算|后续)(?:在?[一二三四五六1-6]本)?\s*(?:看|刷|刷新|搜)\s*$",
                     before_count):
        return False
    upgrade = UPGRADE.search(after_count)
    if not upgrade or upgrade.start() > 30:
        return False
    condition = after_count[:upgrade.start()]
    return bool(re.fullmatch(r"[\s,]*(?:(?:如果|要是|假如|若|万一|还是|仍然|还|都|仍)\s*)*"
                             r"[未没](?:中|出|见到?|刷到|看到)[\w·]{0,10}?[,\s]*(?:就|则|才)(?:再)?\s*",
                             condition))


def observed_miss(text, operator):
    """Locate a stated observation that specific ordinary rows missed target."""
    target = re.escape(normalize(operator)) if operator else None
    miss = r"(?:[没未](?:中|出|刷到|看到|抽到)|[未没]见到?(?=\s*(?:[,。!?;]|$)))"
    if target:
        miss += rf"|(?:没有|没看见|[未没]见到?)\s*(?:刷到|看到|抽到|出)?\s*{target}"
    else:
        # An unresolved nickname can still follow a clear count of misses.
        # Keep the count separate from any identification of the operator.
        miss += r"|(?:没看见|[未没]见到?)(?=\s*[\w·]{1,10}\s*(?:[,。!?;]|$))"
    pattern = (rf"(?:前|这|总共|一共|累计|连续(?:看|刷(?:新)?)?|先(?:看|刷(?:新)?|搜|抽)|已看过?|看过|已(?:经)?刷(?:了|过)?|"
               rf"刷(?:了|过|出)?|已经看(?:了|过)?|看了?|合计|(?<=[一二三四五六1-6]本))\s*{ROW_COUNT}\s*(?:排|次|下)"
               rf"[^排。!?;]{{0,20}}?(?:{miss})")
    match = re.search(pattern, text)
    if not match:
        return None
    suffix = text[match.end(1):].lstrip()
    if suffix.startswith("排") and _upgrade_on_miss(text[:match.start(1)], suffix[1:]):
        return None
    # “十一排没见到她的概率” asks about the miss itself. It does not
    # establish that those rows have already been observed.
    subject = target or r"[\w·]{1,10}?"
    if re.match(rf"\s*(?:{subject})?\s*的?(?:概率|几率|可能性)", text[match.end():]):
        return None
    prefix = text[:match.start(1)].rstrip()
    incremental = bool(re.search(r"(?:又|接着|继续|额外|多|再)(?:看|刷新|刷|搜|抽)(?:了|过)?$", prefix)
                       or (re.search(r"(?:这|本|刚(?:看|刷新|刷)了?)$", prefix)
                           and re.search(r"也|还是|依然|仍", match[0]))
                       or (UPGRADE.search(prefix) and not re.search(r"改成|更正|一共|总共|累计", prefix)))
    return count_value(match[1]), match.end(), incremental


_FUTURE_ROWS = re.compile(r"(?:然后|之后|后面|后续|接着|接下来|再|继续|又|各|后|本|下)\s*"
                          rf"(?:看|刷新|刷|搜|抽)?\s*{ROW_COUNT}\s*(?:排|次|下)")
_BUDGET_CHANGE = re.compile(
    rf"([多少](?:刷新|刷|看|搜|d)|增加|减少|加|减)\s*{ROW_COUNT}\s*(排|次|下)(刷新)?")


_PLAN_COUNT = re.compile(rf"(?<!\d){ROW_COUNT}\s*排")
_CHOICE = re.compile(r"还是|或者|或是|[或与]|对比|相比|[vV][sS]|二选一")
_TOTAL_ROWS = re.compile(r"(?:一共|总共|合计|共计|总预算|总计|重分|重新分配|分配)(?:接下来|后面|后续)?(?:的|这|这次的)?\s*$")


def planned_segments(text, previous):
    """Bind explicit future row counts to levels before interpreting an upgrade or a choice."""
    counts, totals = [], set()
    for m in _PLAN_COUNT.finditer(text):
        if _TOTAL_ROWS.search(text[:m.start()]):
            totals.add(count_value(m[1]))
        else:
            counts.append(m)
    if not 2 <= len(counts) <= 6:
        return None
    plan, choices = {}, set()
    start = 0
    for idx, match in enumerate(counts):
        clause = text[start:match.start()]
        levels = LEVEL.findall(clause)
        if (len(levels) > 1 or re.search(r"曾经|已经|刷过|不升|别升|每本|每次|各看|各刷", clause)
                or not re.search(r"(?:本|看|刷|刷新|搜|抽|后)\s*$", clause)):
            return None
        if re.search(r"[未没](?:中|出|见|刷到|看到)", clause) and not (
                idx and _upgrade_on_miss(text[:counts[idx-1].start()], clause)):
            return None
        if levels:
            level = count_value(levels[0])
        elif not plan and len(previous or ()) == 1:
            level, = previous
        else:
            return None
        if plan:
            choice = bool(_CHOICE.search(clause))
            if not choice and not UPGRADE.search(clause):
                return None
            if not choice and level <= max(map(int, plan)):
                return None
            choices.add(choice)
        n = count_value(match[1])
        if not n or str(level) in plan:
            return None
        plan[str(level)] = n
        start = match.end()
    if len(choices) != 1 or re.match(r"\s*(?:没|未|也没|都没)", text[start:]):
        return None
    if totals and (True in choices or totals != {sum(plan.values())}):
        return None
    return ("row_options" if True in choices else "rows_by_level"), plan


def revised_segments(text, plan):
    """Change only a named segment. An explicit single-level replacement clears the plan."""
    if not plan or re.search(r"全部|全在|都在|只在|只刷|改为只|不升|换成全|不再|没出|未中|没见", text):
        return None
    levels = LEVEL.findall(text)
    if len(levels) != 1 or (key := str(count_value(levels[0]))) not in plan:
        return None
    changes = list(_BUDGET_CHANGE.finditer(text))
    counts = list(_PLAN_COUNT.finditer(text))
    if len(counts) != 1:
        return None
    if len(changes) == 1:
        local = dict(row_scenarios=None, rows={plan[key]})
        if not adjust_row_budget(local, text):
            return None
        n, = local["rows"]
    elif re.search(r"改成|改为|换成|调整为|改到", text):
        n = count_value(counts[0][1])
    else:
        return None
    return {k: value for k, value in (plan | {key: n}).items() if value}


def planned_rows(text, *, continuing=False):
    """Count ordinary rows once. Only a refresh count can have an extra free row."""
    # A coupon count in a wallet is not a fixed number of future draws.
    if (re.search(r"(?:手[头上里]|预算|余额|还剩|有|可花|能花|保留|留下?).{0,8}[块金元]",text)
            and not re.search(r"算上免费|包含免费|不含免费|不算免费",text)):
        text = re.sub(rf"免费(?:手动?|手)?(?:刷新|刷){ROW_COUNT}(?:次|下|排)|"
                      rf"{ROW_COUNT}(?:次|排)免费(?:手动?|手)?(?:刷新|刷)", "", text)
    match = None
    if continuing:
        match = re.search(rf"(?:改成|改为|换成|只看|只刷|最多(?:能)?(?:看|刷))\s*{ROW_COUNT}\s*(?:排|次|下)", text)
        match = match or _FUTURE_ROWS.search(text)
    if match:
        count = count_value(match[1])
        if match[0].endswith("排"):
            return {count}
    else:
        rows = re.findall(rf"(?:看|观看|刷新|刷出|刷|看过|合计)\s*{ROW_COUNT}\s*排", text)
        if len(rows) == 1:
            return {count_value(rows[0])}
        draws = re.findall(rf"(?:手动)?(?:刷新|刷|搜|d)\s*{ROW_COUNT}\s*(?:次|下)", text)
        draws += re.findall(rf"{ROW_COUNT}\s*(?:次|下)\s*(?:手动)?刷新", text)
        if len(draws) != 1 or re.search(r"(?:刷过|已刷|已经刷|之前刷|先刷)", text):
            return None
        count = count_value(draws[0])
    if re.search(r"不(?:算|含|计|加).{0,4}免费|只(?:算|看|计).{0,6}(?:刷新|次)", text):
        return {count}
    if re.search(r"(?:加上|算上|包含|包括|计入).{0,4}免费", text):
        return {count + 1}
    return {count} if match else {count, count + 1}


def adjust_row_budget(state, text):
    """An explicit budget delta changes only the future window, never the observations."""
    scenarios, rows = state["row_scenarios"], state["rows"]
    if not (scenarios or rows):
        return False
    matches = list(_BUDGET_CHANGE.finditer(text))
    if len(matches) != 1:
        return False
    match, = matches
    action, amount, unit, refresh = match.groups()
    clause = re.split(r"[,。!?;]", text[:match.start()])[-1]
    if re.search(r"(?:不|别|没有|不用|不要|(?<!能)不能|不想|无需)(?:再|额外)?\s*$", clause):
        return True  # Do not reinterpret a negated increment as a new total.
    if (re.search(r"已经|刚|每|相比|比起|[最至]\s*$", clause)
            or re.match(r"\s*(?:奖励|晋升|保底)", text[match.end():])
            or (action[0] in "加减增" and unit != "排" and not refresh
                and not re.search(r"预算|刷新|刷数|排数", clause))):
        return False
    delta = count_value(amount) * (-1 if action[0] in "少减" else 1)
    if scenarios:
        state["row_scenarios"] = {(max(0, future + delta), past) for future, past in scenarios}
    else:
        state["rows"] = {max(0, n + delta) for n in rows}
    return True
