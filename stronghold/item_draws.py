"""Sequence I acquisition items. Condition on the observed holder and inventory,
then integrate the actual draw within each possible pre-match Ban state.
"""
from collections import Counter
from functools import lru_cache
from math import fsum
import re


PHONE = "简易通讯机"
PAGER = "寻呼模块"
RECORD = "人事部记录"
TICKET = "紧急调度券"
BEACON = "信标"
MIMIC = "拟态物质"
ITEMS = (PHONE, PAGER, RECORD, TICKET, BEACON, MIMIC)
_PATTERN = re.compile("|".join(ITEMS) + r"|人事录|电话|通讯机|寻呼|调度券|(?:刷新|刷出?).{0,8}(?:一页|整页|一排).{0,8}(?:同类|同盟约|第一盟约)")


def relevant(question):
    return bool(_PATTERN.search(question))


SCHEMA = {
    "type": "object", "additionalProperties": False,
    "description": "使用一件装备命中指定干员的概率。已持有佩戴者。电话即简易通讯机，优先刷新整页为人事部记录。",
    "required": ["item", "target"],
    "properties": {
        "item": {"enum": list(ITEMS), "type": "string"}, "target": {"type": "string"},
        "carrier": {"type": "string", "description": "佩戴者，紧急调度券可省略"},
        "level": {"type": "integer", "minimum": 1, "maximum": 6, "description": "第一盟约装备必填调度中心等级"},
        "miracle_100": {"type": "boolean", "description": "人事部记录刷新时，奇迹百层的最右格替换是否已生效"},
        "advanced": {"type": "boolean", "description": "仅简易通讯机或紧急调度券可进阶"},
        "taken": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0},
                  "description": "使用前各干员已占共享库存总张数，含佩戴者这张"},
        "row": {"type": "array", "items": {"type": "string"}, "maxItems": 5,
                "description": "紧急调度券必填，当前未售干员逐格列出，保留重复，不填空位和装备"},
        "owned": {"type": "integer", "minimum": 1, "description": "拟态物质必填，自己拥有该初始干员的份数，含佩戴者"},
    },
}

GUIDE = """
信标问队友谁收原干员、换谁能让指定人收，用 plan_beacon_gift。自己装备获牌请用 lookup_ban_pool 的 query.item_draw，逐方案算，别代入普通商店排数。例：
{"query":{"known_active":["奇迹"],"item_draw":{"item":"简易通讯机","carrier":"星极","target":"云迹","level":2,"advanced":true}}}
电话=简易通讯机，金电话为进阶。金电话可否重名未有实测。给主估算，若口径影响明显可补充假设两张必须不同名的对照。奇迹未禁和奇迹百层效果生效要区分。人事部记录在奇迹百层后设 miracle_100=true，最右格替换为同本干员。整页优先同类=人事部记录。寻呼模块至多三名选一。三者都看第一盟约，但仅电话排除本人，无候选才回本人。紧急调度券传 row 当前可见未售干员，重复逐格列。信标和拟态物质按同阶，拟态传 owned 初始数量。
item_draw 是已持有指定佩戴者时的单次命中率 hit，given、known_active、known_banned 按原问。taken 是使用前已占总张数，缺省佩戴者占一张。区分目标也留池时 hit_if_retained、保证命中的 Ban 占比 guaranteed。未指定佩戴者的寻呼保底仍用 events.pager。注意 model 和 notes 中的来源、假设与限制。抽到和可选不同。不得把保底率、留池率或普通刷新当作实际命中率。
"""


@lru_cache(maxsize=16384)
def distinct_hit(target, others, draws):
    """Successive weighted sampling, excluding a whole name after selection.

    The tuple stores (remaining copies, number of other names at that weight).
    Grouping equal weights avoids enumerating every possible shop ordering.
    """
    if not target or draws <= 0:
        return 0.0
    if sum(count for _, count in others) < draws:
        return 1.0
    total = target + sum(weight * count for weight, count in others)
    if draws == 1:
        return target / total
    terms = [target / total]
    for i, (weight, count) in enumerate(others):
        rest = others[:i] + (((weight, count - 1),) if count > 1 else ()) + others[i+1:]
        terms.append(weight * count / total * distinct_hit(target, rest, draws - 1))
    return fsum(terms)


def _draw_tickets(names, stock, target, n):
    # One or two grants from visible positions. A failed grant is skipped.
    slots = [i for i in names if stock[i]]
    if not slots or not n:
        return 0.0, 0.0
    p = slots.count(target) / len(slots)
    if n == 1:
        return p, 0.0
    hit, twice = p, 0.0
    for pos, i in enumerate(slots):
        rest = [j for k, j in enumerate(slots) if k != pos and (i != j or stock[i] > 1)]
        second = rest.count(target) / len(rest) if rest else 0
        if i == target:
            twice += second / len(slots)
        else:
            hit += second / len(slots)
    return hit, twice


def _integer(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} 请填 {low} 至 {high} 的整数")
    return value


def _phone(total, target_copies, wearer, draws):
    """Remaining physical copies are sampled without replacement, not names."""
    if wearer:
        # Fallback occurs only after all other eligible copies are exhausted.
        copies = min(target_copies, max(0, draws - total))
        return float(copies > 0), float(copies == 2)
    if not target_copies:
        return 0.0, 0.0
    if draws == 1 or total == 1:
        return target_copies / total, 0.0
    misses = total - target_copies
    pairs = total * (total - 1)
    return 1 - misses * (misses - 1) / pairs, target_copies * (target_copies - 1) / pairs


def _mask(indices):
    return sum(1 << i for i in indices)


def _weights(indices, stock):
    result = {}
    for i in indices:
        result[stock[i]] = result.get(stock[i], 0) | (1 << i)
    return result


def _size(bits, weights):
    return sum(w * (bits & group).bit_count() for w, group in weights.items())


def calculate(spec, compiler, states, data, mode):
    if mode != "mode_multi_abyss" or data["asset_version"] != "act3autochess@V3_1_1":
        raise ValueError("装备获牌库存与栏位仅核对过规程序列Ⅰ联合终极模拟")
    if not isinstance(spec, dict) or spec.keys() - SCHEMA["properties"].keys():
        raise ValueError("请核对 item_draw 字段，Ban 条件放在外层 query")
    item = spec.get("item")
    if item in ("电话", "通讯机"):
        item = PHONE
    if item not in ITEMS:
        raise ValueError("支持的装备为" + "、".join(ITEMS))
    advanced = spec.get("advanced", False)
    if type(advanced) is not bool or advanced and item not in (PHONE, TICKET):
        raise ValueError("只有简易通讯机和紧急调度券可传 advanced=true")
    if "row" in spec and item != TICKET or "owned" in spec and item != MIMIC:
        raise ValueError("row 仅供紧急调度券，owned 仅供拟态物质")
    miracle = spec.get("miracle_100", False)
    if type(miracle) is not bool or "miracle_100" in spec and item != RECORD:
        raise ValueError("miracle_100 仅供人事部记录，传 true 或 false")
    rows = compiler.operators
    config = data["ultimate_shop"]

    def index(name):
        if not isinstance(name, str):
            raise ValueError("请给出目标和佩戴者的干员名，紧急调度券可省略佩戴者")
        return compiler._resolve_names(name).bit_length() - 1

    target = index(spec.get("target"))
    carrier = None if item == TICKET and "carrier" not in spec else index(spec.get("carrier"))
    if any(r["acquisition"] != "常驻" for r in rows):
        raise ValueError("自编干员的装备抽取和库存规则未核实，请另列假设计算")
    level = spec.get("level")
    if item in (PAGER, RECORD, PHONE) or "level" in spec:
        level = _integer(level, 1, 6, "level")
    cap = [config["pool_copies"][str(r["tier"])] for r in rows]
    taken = spec.get("taken", {})
    if not isinstance(taken, dict) or len(taken) > len(rows):
        raise ValueError("taken 使用干员名到已占总张数的映射")
    used = {}
    for name, value in taken.items():
        i = index(name)
        if i in used:
            raise ValueError("同一干员的库存只填一次")
        used[i] = _integer(value, 0, cap[i], name)
    owned = _integer(spec.get("owned"), 1, cap[carrier], "owned") if item == MIMIC else 1
    if carrier is not None and used.setdefault(carrier, owned) < owned:
        raise ValueError("已占总张数须包含佩戴者和题设持有量")
    stock = [c - used.get(i, 0) for i, c in enumerate(cap)]
    observed = {i for i, count in used.items() if count}
    notes = []
    first = None
    n = 1 + int(advanced)
    slots = None
    if item == TICKET:
        names = spec.get("row")
        if not isinstance(names, list) or not names or len(names) > config["slots"][str(level or 6)]:
            raise ValueError("紧急调度券须提供本页未售干员 row，按格列出，不超过本数栏位")
        slots = [index(name) for name in names]
        observed.update(slots)
        notes.append("当前未售干员格等概率抽取，已取得的格移除，库存空的格跳过。")
        primary, fallback = set(slots), set()
    elif item in (BEACON, MIMIC):
        tier = rows[carrier]["tier"]
        primary = {i for i, r in enumerate(rows) if r["tier"] == tier}
        fallback = set()
        if item == BEACON:
            stock[carrier] += 1
            n = 2
            # The simulator walks down tiers only after all distinct choices run out.
            if rows[target]["tier"] < tier:
                fallback = {i for i, r in enumerate(rows) if rows[target]["tier"] <= r["tier"] < tier}
            notes.append("按销毁一张后回池，同阶抽两个不同名字。同阶不足按模拟器逐阶向下补，未计队友赠送。")
        else:
            notes.append("初始干员至少两名时直接复制。否则按社区模拟器在同阶留池干员中按名字等概率抽取，忽略剩余库存。")
    else:
        first = rows[carrier]["covenants"][0]
        within = {i for i, r in enumerate(rows) if r["tier"] <= level}
        primary = {i for i in within if first in rows[i]["covenants"]}
        fallback = set()
        if item == PHONE:
            primary.discard(carrier)
            notes.append("PRTS 备注排除佩戴者同名，无其他合格候选才给本人。社区引擎此处不同。进阶按依次领取、扣库存、可同名估算。")
        elif item == PAGER:
            n = 3
            notes.append("至多三个不同名字，含佩戴者，可选一名。")
        else:
            n = config["slots"][str(level)]
            fallback = within - primary
            notes.append("干员格先按第一盟约抽不同名字，不足再从普通干员中补齐。装备格另刷，不占干员格，冻结格也刷新。")

    if item == RECORD:
        notes.append("奇迹已达100层，最右干员格替换成同本干员，假设按剩余库存独立抽取。" if miracle else
                     "未计奇迹首次达到100层后的最右格替换。")
    # The rightmost slot is overwritten after the special refresh. Its original
    # choice cannot change the earlier slots, and visible cards do not reserve stock.
    prefix = n - int(miracle)
    excluded = compiler.rules.mask(["奇迹"]) if miracle else 0
    required = _mask(observed)
    available = {i for i, count in enumerate(stock) if count or item == MIMIC}
    primary &= available
    fallback &= available
    direct_mask, extra_mask = _mask(primary), _mask(fallback)
    top_mask = _mask(i for i in available if rows[i]["tier"] == level) if miracle else 0
    top_weights = _weights((i for i in available if top_mask & (1 << i)), stock)
    target_bit = 1 << target
    groups = Counter()
    selected = retained = 0
    for state in states:
        if state.present & required != required or state.disabled & excluded:
            continue
        selected += 1
        if state.present & target_bit:
            retained += state.weight
        main = state.present & direct_mask
        top = 0
        if miracle:
            top = _size(state.present, top_weights)
        # Only materialise the large unrestricted row if it can affect this target.
        extra = state.present & extra_mask if target in fallback and main.bit_count() < (prefix if top else n) else 0
        groups[main, extra, top, bool(state.present & target_bit)] += state.weight
    denominator = sum(groups.values())
    if not denominator:
        raise ValueError("已知条件不可能同时满足，检查佩戴者、已占库存、商店名单与禁用条件。条件概率未定义。")

    weights = _weights(primary | fallback, stock)

    def offer(pool, draws):
        if not pool & target_bit or draws <= 0:
            return 0.0
        other = pool ^ target_bit
        histogram = tuple((w, count) for w, bits in sorted(weights.items()) if (count := (bits & other).bit_count()))
        return distinct_hit(stock[target], histogram, draws)

    def outcome(main, extra, count):
        if item == TICKET:
            return _draw_tickets(slots, stock, target, n)
        if item == MIMIC:
            if owned >= 2:
                return float(target == carrier), 0.0
            return (1 / main.bit_count() if main & target_bit else 0.0), 0.0
        if item == PHONE:
            copies = stock[target] if target == carrier or main & target_bit else 0
            return _phone(_size(main, weights), copies, target == carrier, n)
        if target in fallback:
            left = count - main.bit_count()
            if item == BEACON:
                for tier in range(rows[carrier]["tier"]-1, rows[target]["tier"], -1):
                    left -= (extra & tier_masks[tier]).bit_count()
                extra &= tier_masks[rows[target]["tier"]]
            return offer(extra, left), 0.0
        return offer(main, count), 0.0

    tier_masks = {t: _mask(i for i in fallback if rows[i]["tier"] == t) for t in range(1,7)} if item == BEACON else {}
    hits, pairs, certain, sizes = [], [], 0, Counter()
    alternate = []
    possible = 0
    common = direct_mask
    for (main, extra, top, present), mass in groups.items():
        p, both = outcome(main, extra, prefix if top else n)
        if top and present and top_mask & target_bit:
            last = stock[target] / top
            both = p * last
            p += (1 - p) * last
        if item == PHONE and advanced:
            # PRTS does not settle whether the second grant may repeat the first.
            alt = (float(main.bit_count() < 2 and stock[target] > 0) if target == carrier
                   else offer(main, 2))
            alternate.append(alt * mass)
        hits.append(p * mass)
        pairs.append(both * mass)
        if p >= 1 - 1e-14:
            certain += mass
        possible |= main
        common &= main
        sizes[main.bit_count()] += mass
    hit = min(1.0, fsum(hits) / denominator)
    twice = fsum(pairs) / denominator

    def names(bits):
        return [r["name"] for i, r in enumerate(rows) if bits & (1 << i)]

    result = dict(item=item, target=rows[target]["name"], carrier=rows[carrier]["name"] if carrier is not None else None,
                level=level, first_bond=first, advanced=advanced, draws=n, states=selected,
                taken={rows[i]["name"]:c for i,c in used.items()}, miracle_100=miracle,
                hit=hit, percentage=f"{hit:.4%}", guaranteed=certain/denominator,
                hit_if_retained=fsum(hits)/retained if retained else None, retained=retained/denominator,
                twice=twice, expected=hit+twice, certain_candidates=names(common),
                possible_only=names(possible & ~common), primary_size={k:v/denominator for k,v in sorted(sizes.items())},
                model="按已知持有及可见事实筛选禁用组合，未另指定的库存按满额。"
                      + ("按社区模型剩余张数加权。" if item not in (MIMIC,TICKET) else "")
                      + "未作官服实测。",
                notes=notes)
    if alternate:
        result["若进阶电话两名必须不同名"] = {"hit": fsum(alternate) / denominator,
                                        "假设": "逐名抽取，其他候选不足时回落到佩戴者。仅作敏感性对照。"}
    return result
