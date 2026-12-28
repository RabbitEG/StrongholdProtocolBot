"""Fixed covenant layers at a battle opening, for each possible switch round."""

from __future__ import annotations

import math
import re
from fractions import Fraction

from . import skill_stacks
from .covenants import ACTIVATION_COUNTS, FIXED_LAYER_CAP, NO_STACK, evaluate_covenant

NAME = "plan_layer_deadline"
_BONDS = [name for name in ACTIVATION_COUNTS if name not in NO_STACK]
_ROUND = {"type": "integer", "minimum": 1, "maximum": 15}
_COUNT = {"type": "integer", "minimum": 0, "maximum": 10000}
_SERIES = {"anyOf": [_COUNT, {"type": "array", "items": _COUNT, "minItems": 1, "maxItems": 15}]}
_DEPTH = {"type": "integer", "minimum": 0, "maximum": FIXED_LAYER_CAP}
_TIER = {"type": "string", "enum": ["未满百", "已满百"]}
_INVESTOR = {"anyOf": [_DEPTH, _TIER, {"type": "array", "items": {"anyOf": [_DEPTH, _TIER, {"type": "null"}]},
                                       "minItems": 1, "maxItems": 15}]}
_EVENTS = ("进入休整", "获得", "休整结束", "开技", "战后")
_ROLES = ("上阵", "常驻", "换下")
_SOURCE = {
    "type": "object", "additionalProperties": False, "required": ["event", "role"],
    "properties": {
        "event": {"type": "string", "enum": list(_EVENTS)},
        "role": {"type": "string", "enum": list(_ROLES), "description": "待比较的一组用上阵，原阵容持续生效用常驻，被替代用换下。"},
        "amount": {**_SERIES, "description": "仅限题给的当期固定新增，不能和干员混填。数组按当前轮起，战后至截止前轮。"},
        "target": {"type": "string", "description": "实际提供特质的干员全名。铃兰填被触发者，塞雷娅填被复制者。"},
        "elite": {"type": "boolean"},
        "copy_by": {"type": "string", "enum": ["铃兰", "塞雷娅"], "description": "只算触发或复制的那一份。已入账的获得不重算。"},
        "count": {**_SERIES, "description": "各轮开技次数，未知则省略求最低次数。其他按特质填带装人数、刷新次数、花费或符合人数。"},
        "prior_triggers": {**_COUNT, "description": "递增获得特质本局此前实际触发总数，含重复。每条同名来源填同一数。"},
        "supports": skill_stacks.SUPPORT_SCHEMA,
        "conversion": {"type": "string"}, "coach": {"type": "boolean", "description": "有正直教官，每轮动态计算。"},
    },
}
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "按轮反推最晚哪轮上场能赶上指定开战层数。算现在上、晚一轮、换人、不换、逐轮封顶、最低开技总数及跨战分配。"
                   "假定盟约一直激活，已进入本轮休整，截止轮含休整末不含战斗。只看固定层。"
                   "仅问层数不设目标。反推门槛三选一，goal 指层数，gear 指奥术比单次附伤系数，opponent_layers 指谢拉格和带装维多利亚三人档比增伤。",
    "parameters": {"type": "object", "additionalProperties": False,
                   "required": ["round_no", "deadline", "covenant", "layers", "sources"],
                   "properties": {
                       "round_no": _ROUND, "deadline": _ROUND, "covenant": {"type": "string", "enum": _BONDS},
                       "investor": {**_INVESTOR, "description": "触发前投资人层数。只知档位填未满百或已满百。0 表示已开零层，省略或数组中 null 未开。逐轮从当前到截止。追投资人自身时自动计算，不填。"},
                       "investor_buy": {**_INVESTOR, "description": "同轮进休整与买入时投资人档不同，单独给买入时的层数。"},
                       "cast_budget": {**_COUNT, "description": "仅一人开技次数未知时，跨战合计最多能开几次。不是每场次数。"},
                       "cast_limits": {**_SERIES, "description": "那个人逐战能开的次数上限，可填0。数组从当前轮到截止前一轮，含未上场的轮次。"},
                       "layers": _DEPTH, "goal": _COUNT, "strict": {"type": "boolean", "description": "严格大于。"},
                       "gear": {"type": "string", "description": "装备正式名称，另给 advanced。"},
                       "advanced": {"type": "boolean"}, "increment_only": {"type": "boolean", "description": "只用新增层补拆装损失。"},
                       "opponent_layers": _COUNT, "opponent_gain": {**_SERIES, "description": "另一盟约每轮战后固定新增。"},
                       "cold_share": {"type": "number", "minimum": 0, "maximum": 1, "description": "寒冷或冻结的增伤前伤害占比。"},
                       "sources": {"type": "array", "items": _SOURCE, "minItems": 1, "maxItems": 16},
                   }},
}


def relevant(text):
    if not re.search(r"层|追平|追上|反超|赶上|附伤|增伤倍率", text):
        return False
    rounds = re.findall(r"(?:[0-9一二三四五六七八九十]+|哪|下)(?:轮|回合)", text)
    return len(set(rounds)) >= 2 or bool(re.search(
        r"跨轮|每轮|逐战|[两三四五六七八九十几多\d](?:战|场).{0,10}(?:合计|总共|一共).{0,8}开.{0,6}次|最[迟晚].{0,8}(?:上|来|换|轮|摆)|晚一轮|逐轮|开战前|休整.{0,30}开战|每[战场].{0,12}至少", text))


def _integer(n, maximum=10000):
    if type(n) is not int or not 0 <= n <= maximum:
        raise ValueError(f"请给 0 到 {maximum} 之间的整数。")
    return n


def _series(v, length):
    if not isinstance(v, list):
        return [_integer(v)] * length
    if len(v) != length:
        raise ValueError(f"逐轮数量从当前轮起给 {length} 项，包含未上阵的轮次。进入休整的首项已入账，本工具会略过。")
    return [_integer(n) for n in v]


def _percent(bond, layers, share):
    base = evaluate_covenant(covenant=bond, layers=layers, member_count=3)["base"]
    if bond == "奥术":
        return Fraction(str(base["additional_arts_damage_attack_percent"]))
    if bond == "维多利亚":
        return Fraction(str(base["damage_multiplier_with_equipment_percent"]))
    normal = Fraction(str(base["damage_multiplier_percent"]))
    cold = Fraction(str(base["damage_multiplier_against_cold_or_frozen_percent"]))
    return normal + (cold - normal) * share


def _benchmark(store, bond, layers, fights, goal, strict, gear, advanced, increment_only,
               opponent_layers, opponent_gain, cold_share):
    if (all(x is None for x in (goal, gear, opponent_layers, advanced, opponent_gain, cold_share))
            and strict is False and increment_only is False):
        return {"kind": "逐轮预估", "required": None}
    if sum(x is not None for x in (goal, gear, opponent_layers)) != 1 or type(strict) is not bool:
        raise ValueError("请只指定目标层数、单次附伤装备、对方起始层数中的一个，并说明是否严格超过。")
    if gear is None and (advanced is not None or increment_only is not False):
        raise ValueError("装备品质与只比新增仅用于单次附伤比较。")
    if opponent_layers is None and (opponent_gain is not None or cold_share is not None):
        raise ValueError("另一盟约的增长或寒冷权重需要配套给对方的当前层数。")
    if goal is not None:
        return {"kind": "固定层", "goal": _integer(goal), "strict": strict, "required": goal + int(strict)}
    if gear is not None:
        if bond != "奥术" or type(advanced) is not bool or type(increment_only) is not bool or not isinstance(gear, str):
            raise ValueError("单次附伤比较需要奥术、装备正式名、是否进阶和是否只比新增。")
        item = next((i for i in store.search(gear, limit=8)
                     if i.get("kind") == "equipment" and i.get("subject") == gear), None)
        quality = "进阶" if advanced else "基础"
        hit = re.search(rf"【{quality}】携带者每次造成伤害时，额外造成(\d+)次相当于自身攻击力(\d+)%的法术伤害(?= / |$)",
                        item["text"] if item else "")
        if not hit:
            raise ValueError("未找到可按相同攻击力和单次触发比较的无条件法术附伤词条。")
        share = Fraction()
        value = int(hit[1]) * int(hit[2])
        reference = value + (_percent(bond, layers, share) if increment_only else 0)
        info = dict(kind="单次附伤系数", gear=gear, quality=quality, hits=int(hit[1]), each_pct=int(hit[2]),
                    increment_only=increment_only, revision=item["revision"])
    else:
        if (bond not in ("维多利亚", "谢拉格") or type(cold_share) not in (float, int)
                or not 0 <= cold_share <= 1 or opponent_gain is None):
            raise ValueError("两边三人档且带装，需指定谢拉格寒冷或冻结的伤害权重 0–1、另一方现值和战后增长，固定不变请填 0。")
        share = Fraction(str(cold_share))
        other = "维多利亚" if bond == "谢拉格" else "谢拉格"
        levels = [_integer(opponent_layers, FIXED_LAYER_CAP)]
        for gain in _series(opponent_gain, fights):
            levels.append(min(FIXED_LAYER_CAP, levels[-1] + gain))
        reference = _percent(other, levels[-1], share)
        info = dict(kind="三人档带装增伤倍率", opponent=other, opponent_final=levels[-1], cold_share=cold_share)
    base = _percent(bond, 0, share)
    rate = _percent(bond, 1, share) - base

    def needed(value):
        if not rate:
            return 0 if (base > value if strict else base >= value) else None
        point = (value - base) / rate
        return max(0, math.floor(point) + 1 if strict else math.ceil(point))

    if opponent_layers is not None:
        info["opposing_openings"] = []
        for n in levels:
            value = _percent(other, n, share)
            info["opposing_openings"].append(dict(layers=n, percent=float(value), required=needed(value)))
    return dict(**info, threshold_pct=float(reference), strict=strict, required=needed(reference),
                base_pct=float(base), per_layer_pct=float(rate))


def _rest(row, spec, bond, length):
    event, copy = spec["event"], spec.get("copy_by")
    text = skill_stacks._trait(row, spec.get("elite")).splitlines()[0].split("；")[0]
    tag = {"进入休整": "<进入休整期时>", "获得": "<获得时>", "休整结束": "<休整期结束时>"}.get(event)
    if copy == "铃兰" and event == "进入休整":
        tag = "<获得时>"
    elif "copy_by" in spec and not (copy == "塞雷娅" and event == "休整结束"):
        raise ValueError("铃兰在进入休整时再触发身前干员的获得效果，塞雷娅复制身前的休整结束特质。")
    if not tag or not text.startswith(tag):
        raise ValueError("该干员的生效阶段不符。开技请用开技，其他战后新增需给题设增量。")
    body = text.removeprefix(tag).strip()
    count, divisor, cap = None, 1, None
    if "自身及" in body or "自身以及" in body:
        match = re.fullmatch(r"使自身(?:以)?及身[前后]一格干员已激活的盟约层数\+(\d+)", body)
        if "count" not in spec:
            raise ValueError("需给自身与相邻一格中具有该盟约的实际人数。")
        count = _series(spec["count"], length)
        if any(n > 2 for n in count):
            raise ValueError("自身与相邻一格按实际符合该盟约的干员数量算，最多两名。")
    elif body.startswith(("自身所属盟约", "使自身已激活的盟约")):
        match = re.fullmatch(r"(?:自身所属|使自身已激活的)盟约层数\+(\d+)(?:（无需激活盟约）)?", body)
        if bond not in row["covenants"] or copy == "塞雷娅":
            raise ValueError("自身盟约需另核实际归属，不能沿用复制前的身份。")
    else:
        parts = re.fullmatch(
            r"(场上每有一名携带装备的干员，|同一行每有1名干员，|本回合每进行过1次刷新，|"
            r"本回合每获得过一名干员，|本回合每消耗(\d+)资金，|整备区每有一名干员，)?"
            r"(?:使已激活的)?((?:【[^】]+】)+层数\+\d+(?:（每回合至多叠加\d+层）)?"
            r"(?:，(?:【[^】]+】)+层数\+\d+(?:（每回合至多叠加\d+层）)?)*)", body)
        if not parts:
            raise ValueError("该特质存在其他条件，请先核实当轮能入账的固定量。")
        if parts[1]:
            if "count" not in spec:
                raise ValueError("需逐轮给出" + parts[1].rstrip("，") + "对应的数量。")
            count = _series(spec["count"], length)
            if parts[1].startswith(("场上", "整备区", "同一行")):
                limit = 10 if parts[1].startswith("整备区") else 8
                if any(n > limit for n in count):
                    raise ValueError(f"该范围最多按 {limit} 名干员计算，请按实际符合的人数给出。")
            divisor = int(parts[2] or 1)
        clause = next((v for v in parts[3].split("，") if f"【{bond}】" in v), "")
        match = re.search(r"层数\+(\d+)(?:（每回合至多叠加(\d+)层）)?", clause)
        if match and match[2]:
            cap = int(match[2])
    if not match or ("count" in spec and count is None):
        raise ValueError("特质不适用该盟约或无需倍乘，请核对人数和事件。")
    rate = int(match[1])
    raw = [(n // divisor) * rate for n in (count or [1] * length)]
    return [min(v, cap) if cap is not None else v for v in raw], text


def _investor_schedule(layers, rounds):
    if not isinstance(layers, list):
        layers = [layers] * rounds
    if len(layers) != rounds:
        raise ValueError(f"投资人层数要从当前轮起到截止轮共 {rounds} 项，未激活的轮次用 null。")
    return [n if n is None or n in _TIER["enum"] else _integer(n, FIXED_LAYER_CAP) for n in layers]


def _on_gain(row, spec, bond):
    """Fixed or increasing acquisition payout before investor repeats."""
    text = skill_stacks._trait(row, spec.get("elite")).splitlines()[0].split("；")[0]
    growing = re.fullmatch(r"<获得时>【([^】]+)】层数\+(\d+)（每次触发后升级，至多叠加(\d+)层）", text)
    if growing:
        if growing[1] != bond or "count" in spec:
            raise ValueError("递增获得效果按该盟约的触发历史计算，不能再乘人数。")
        if "prior_triggers" not in spec:
            raise ValueError("请补充本局截至当前已经实际触发的总次数 prior_triggers，含重复触发，不能直接用买入张数。")
        # Verified for SERVER_ADD_BOND_UPGRADE_LAYER, act3autochess-v3_1_1.
        # The shared counter advances on each repeat. Its unit step is 1.
        return dict(base_gain=int(growing[2]), gain_cap=int(growing[3]), trait=text,
                    counter=row["names"][0], prior_triggers=_integer(spec["prior_triggers"]))
    if "prior_triggers" in spec:
        raise ValueError("仅每次触发后升级的获得特质需要此前触发数。")
    values, trait = _rest(row, spec, bond, 1)
    return dict(base_gain=values[0], trait=trait)


def _gain_once(src, level, rules, counters):
    # The dispatcher samples the multiplier once before the first payout.
    # A threshold crossed within this event changes only the next event.
    repeats = 1
    if level is not None:
        high = rules["threshold"]
        upper = level == "已满百" if isinstance(level, str) else level >= high["minimum_layers"]
        repeats = (high if upper else rules["base"])["acquisition_trait_triggers"]
    if "counter" in src:
        key = src["counter"]
        start = counters[key]
        gains = [min(src["gain_cap"], src["base_gain"] + start + n) for n in range(repeats)]
        counters[key] += repeats
    else:
        gains = [src["base_gain"]] * repeats
    return dict(event=src["event"], name=src["name"], investor=level, gains=gains)


def _minimum_for(required, upper, final_at):
    """Find the first sufficient constant rate, including thresholds crossed en route."""
    lo, hi = 0, upper
    while lo < hi:
        mid = (lo + hi) // 2
        if final_at(mid) >= required:
            hi = mid
        else:
            lo = mid + 1
    return lo


def _cast_options(steps, initial, counters, advance):
    """Best final layer count by total casts, preserving acquisition history.

    At equal spend and identical progressive counters a higher total can
    only help. Re-evaluate the next prep at that total before adding battle
    gains. In particular, a cast that crosses 100 may change later repeats.
    """
    states = {(0, tuple(counters.items())): (initial, ())}
    for i, gains in enumerate(steps):
        after = {}
        for (spent, history), (total, schedule) in states.items():
            counts = dict(history)
            fixed = advance(i, total, counts)
            next_history = tuple(counts.items())
            for count, gain in enumerate(gains):
                key = spent + count, next_history
                proposal = min(FIXED_LAYER_CAP, fixed + gain), schedule + (count,)
                if key not in after or proposal > after[key]:
                    after[key] = proposal
                if proposal[0] == FIXED_LAYER_CAP:
                    break
        states = after
    best = {}
    for (used, _), plan in states.items():
        if used not in best or plan > best[used]:
            best[used] = plan
    return best


def _prepare(rows, spec, bond, start, deadline, warnings):
    if (not isinstance(spec, dict) or set(spec) - _SOURCE["properties"].keys()
            or spec.get("event") not in _EVENTS or spec.get("role") not in _ROLES):
        raise ValueError("每项来源请注明生效事件与角色。")
    event, role = spec["event"], spec["role"]
    if event == "获得" and role != "上阵":
        raise ValueError("只计未来新获得一次，已持有请勿重复计入。")
    length = deadline - start + int(event not in ("开技", "战后"))
    info = {"event": event, "role": role}
    if "amount" in spec:
        if set(spec) != {"amount", "role", "event"} or event == "开技":
            raise ValueError("题给固定量仅填角色、事件和 amount，开技需给实际干员。")
        return dict(info, name="题给固定量", gains=_series(spec["amount"], length)), []
    name = spec.get("target")
    if "conversion" in spec and not isinstance(spec["conversion"], str):
        raise ValueError("转职请给盟约名称。")
    if not isinstance(name, str) or name not in rows or type(spec.get("elite")) is not bool:
        raise ValueError("请给特质提供者正式名称和是否精锐。")
    label = ("精锐" if spec["elite"] else "普通") + name
    acquire = event == "获得" or (event == "进入休整" and spec.get("copy_by") == "铃兰")
    if "prior_triggers" in spec and not acquire:
        raise ValueError("此前触发次数只能用于获得或再次触发获得。")
    if event != "开技":
        if {"supports", "coach", "conversion"} & spec.keys():
            raise ValueError("当前仅开技来源支持转职、辅助与教官计算。")
        if acquire:
            if event == "获得" and "copy_by" in spec:
                raise ValueError("直接获得和铃兰进休整再次触发请分开列。")
            origin = ("铃兰触发" if event == "进入休整" else "获得") + label
            return dict(info, name=origin, **_on_gain(rows[name], spec, bond)), []
        values, trait = _rest(rows[name], spec, bond, length)
        if by := spec.get("copy_by"):
            label = by + "复制" + label
        return dict(info, name=label, gains=values, trait=trait), []
    if "copy_by" in spec or type(spec.get("coach", False)) is not bool:
        raise ValueError("开技不可填复制者，教官请填是否生效。")
    if "supports" in spec and not isinstance(spec["supports"], list):
        raise ValueError("开技辅助请按名单填写。")
    known = _series(spec["count"], length) if "count" in spec else None
    cases = [skill_stacks._case(rows, target=name, elite=spec["elite"], covenant=bond,
                                supports=spec.get("supports", []), coach=r if spec.get("coach") else 0,
                                conversion=spec.get("conversion", "")) for r in range(start, max(start + 1, deadline))]
    first = cases[0]
    warnings.update(w for c in cases for w in c["warnings"])
    if not first["sources"]:
        raise ValueError("当前条件没有给该盟约增加固定层的开技特质。")
    details = [{k: src[k] for k in ("name", "per_cast", "usable", "casts")} for src in first["sources"]]
    gains = [skill_stacks.cast_gain(c["sources"], c["amiya_per_gain"], known[i])
             if known is not None else c["max_stacks"] for i, c in enumerate(cases[:length])]
    return dict(info, name=label, gains=gains, counts=known, supports=first["supports"],
                first_fight=details, front_sources=first["front_sources"], amiya_per_gain=first["amiya_per_gain"],
                casts_to_cap=[c["casts_to_cap"] for c in cases[:length]]), cases[:length] if known is None else []


def _applies(source, turn, arrival):
    if source["event"] == "获得":
        return turn == arrival
    if source["role"] == "常驻":
        return True
    # The outgoing unit still gets the opening prep trigger on the switch round.
    active = arrival is not None and turn - int(source["event"] == "进入休整") >= arrival
    return active if source["role"] == "上阵" else not active


def plan(store, *, round_no, deadline, covenant, layers, sources, goal=None, strict=False, gear=None,
         advanced=None, increment_only=False, opponent_layers=None, opponent_gain=None, cold_share=None,
         investor=None, investor_buy=None, cast_budget=None, cast_limits=None):
    if store.status().get("patch") != "1.0.1":
        raise ValueError("只核对过规程序列Ⅰ 1.0.1。")
    if not 1 <= _integer(round_no, 15) <= _integer(deadline, 15) or covenant not in _BONDS:
        raise ValueError("请给可叠层盟约和当前到截止的轮次（1–15）。")
    if not isinstance(sources, list) or not 1 <= len(sources) <= 16:
        raise ValueError("请逐项列出 1–16 个已核实的来源。")
    layers = _integer(layers, FIXED_LAYER_CAP)
    target = _benchmark(store, covenant, layers, deadline - round_no, goal, strict, gear, advanced,
                        increment_only, opponent_layers, opponent_gain, cold_share)
    required = target["required"]
    forecast = target["kind"] == "逐轮预估"
    rows = {r["names"][0]: r for r in store.roster()}
    warnings = set()
    prepared = [_prepare(rows, s, covenant, round_no, deadline, warnings) for s in sources]
    unknown = [cases for _, cases in prepared if cases]
    if len(unknown) > 1:
        raise ValueError("多名开技者请先固定其他人的次数，一次只反推一人的次数。")
    limited = cast_budget is not None or cast_limits is not None
    if limited and not unknown:
        raise ValueError("合计次数和逐战上限只适用于一名开技次数未知的干员，需有可结算的战斗。请勿同时填写该人的 count。")
    if cast_budget is not None:
        _integer(cast_budget)
    limits = _series(cast_limits, deadline - round_no) if cast_limits is not None else None
    if deadline == 15:
        warnings.add("以确实进入隐藏战为条件。第14轮战斗可结算，不计联防额外场次。")
    if any(s["event"] == "开技" for s in sources):
        warnings.add("按社区开技叠层口径逐场重置，未验证实际能开几次。面向辅助须让开技者位于其身前一格。")
    if unknown:
        warnings.add("按给定开技限制优化分配，不能保证实际回转。" if limited else "次数未知，按每场开满的上界计算。")
        warnings.add("合计最低次数允许各战不同，均匀次数要求出战各场相同。")
    turns = range(round_no, deadline + 1)
    track_new_fights = any(s["event"] in ("战后", "开技") and s["role"] == "上阵" for s in sources)

    initial_counts = {}
    acquisitions = [s for s, _ in prepared if "base_gain" in s]
    track_investor = covenant == "投资人"
    start_tiers = _investor_schedule(investor, len(turns))
    buy_tiers = _investor_schedule(investor_buy, len(turns)) if investor_buy is not None else start_tiers
    if investor is not None or investor_buy is not None:
        if track_investor:
            raise ValueError("追投资人本身时按每次事件前的固定层自动确定档位，无需另填投资人层数。")
        if not acquisitions or (investor_buy is not None and not any(s["event"] == "获得" for s in acquisitions)):
            raise ValueError("投资人只重复获得特质和铃兰触发的获得特质。题给固定量按净额计，买入档需有直接获得。")
    if acquisitions and not track_investor and investor is None and any(
            s["event"] == "进入休整" or investor_buy is None for s in acquisitions):
        warnings.add("未给投资人档位的获得特质按一次算。已激活时需给事件发生前的投资人层数。")
    if acquisitions and track_investor:
        warnings.add("投资人已激活。每次获得事件开始前取档，同一阶段按所列来源顺序，跨档从下个事件起生效。")
    for s in acquisitions:
        if "counter" in s:
            key = s["counter"]
            if initial_counts.setdefault(key, s["prior_triggers"]) != s["prior_triggers"]:
                raise ValueError("同名递增获得效果共用历史，不能填写不同的此前触发次数。")
            warnings.add("按社区模型，同名递增特质共享进度，每次重复均推进，单次收益有上限。")
    rules = evaluate_covenant(covenant="投资人", layers=0, member_count=3) if acquisitions else None
    prepared.sort(key=lambda pair: _EVENTS.index(pair[0]["event"]))

    def advance(arrival, i, total, counters, casts, per_fight):
        turn = turns[i]
        gain = dict.fromkeys(_EVENTS, 0)
        triggers = []
        for source, cases in prepared:
            event = source["event"]
            if ((i == 0 and event == "进入休整") or (turn == deadline and event in ("开技", "战后"))
                    or not _applies(source, turn, arrival)):
                continue
            if per_fight is not None and event in ("开技", "战后") and source["role"] == "上阵":
                continue
            if "base_gain" in source:
                level = (start_tiers if event == "进入休整" else buy_tiers)[i]
                if track_investor:
                    level = min(FIXED_LAYER_CAP, total + sum(gain.values()))
                trigger = _gain_once(source, level, rules, counters)
                triggers.append(trigger)
                add = sum(trigger["gains"])
            elif cases and casts is not None:
                add = skill_stacks.cast_gain(cases[i]["sources"], cases[i]["amiya_per_gain"], casts)
            else:
                add = source["gains"][i]
            gain[event] += add
        if per_fight is not None and arrival <= turn < deadline:
            gain["战后"] += per_fight
        opening = min(FIXED_LAYER_CAP, total + gain["进入休整"] + gain["获得"] + gain["休整结束"])
        closing = min(FIXED_LAYER_CAP, opening + gain["开技"] + gain["战后"])
        row = dict(round_no=turn, enter=gain["进入休整"], acquire=gain["获得"], prep=gain["休整结束"],
                   opening=opening, battle=gain["开技"] + gain["战后"] if turn < deadline else None,
                   closing=closing if turn < deadline else None, lost=total + sum(gain.values()) - closing)
        if triggers:
            row["triggers"] = triggers
        need = required
        if "opposing_openings" in target:
            opp = target["opposing_openings"][i]
            need = opp["required"]
            row.update(opponent_layers=opp["layers"], required=need)
        row["reached"] = None if forecast else (need is not None and opening >= need)
        return row, closing

    def ledger(arrival, *, casts=None, per_fight=None):
        history, total = [], layers
        counters = initial_counts.copy()
        for i, turn in enumerate(turns):
            count = casts if not isinstance(casts, tuple) else (casts[i] if turn < deadline else 0)
            row, total = advance(arrival, i, total, counters, count, per_fight)
            history.append(row)
        return history

    def simulate(arrival):
        allocation = {}
        chosen = None
        if unknown:
            source, cases = next((s, c) for s, c in prepared if c)
            active = [i for i, turn in enumerate(turns[:-1]) if _applies(source, turn, arrival)]
            curves = []
            for i, case in enumerate(cases):
                limit = case["casts_to_cap"] if i in active else 0
                if limits is not None:
                    limit = min(limit, limits[i])
                curves.append([skill_stacks.cast_gain(case["sources"], case["amiya_per_gain"], n)
                               for n in range(limit + 1)])

            def fixed_step(i, total, counters):
                return advance(arrival, i, total, counters, 0, None)[1]

            # The final preparation has no fight. Never allocate a cast there.
            choices = _cast_options([*curves, [0]], layers, initial_counts, fixed_step)
            available = [used for used in choices if cast_budget is None or used <= cast_budget]
            best = max(available, key=lambda n: (choices[n][0], -n))
            chosen = choices[best][1][:-1]
            allocation.update(casts_used=best, cast_allocation=list(chosen))
            if required is not None:
                minimum = min((n for n, (level, _) in choices.items() if level >= required), default=None)
                if minimum is not None:
                    level, schedule = choices[minimum]
                    allocation.update(min_casts_total=minimum, fewest_schedule=list(schedule[:-1]),
                                      at_min_total=level, one_total_fewer=max(
                                          (v[0] for n, v in choices.items() if n < minimum), default=None))
            if cast_budget is None and limits is None:
                # Keep the established full-cast timeline when no limit is supplied.
                chosen = None
        history = ledger(arrival, casts=chosen)
        total = history[-1]["opening"]
        summary = dict(arrival=arrival, final=total, reached=history[-1]["reached"],
                       gap=max(0, required - total) if required is not None else None,
                       first_opening=next((r["round_no"] for r in history if r["reached"]), None))
        if "opposing_openings" in target:
            last_miss = max((r["round_no"] for r in history if not r["reached"]), default=round_no - 1)
            summary["held_from"] = last_miss + 1 if last_miss < deadline else None
        if "base_pct" in target:
            summary["percent"] = float(_percent(covenant, total, Fraction(str(cold_share or 0))))
        if not limited and track_new_fights and arrival is not None and arrival < deadline and required is not None and required <= FIXED_LAYER_CAP:
            # Changing a battle's gains can change the tier at a later prep.
            summary["required_per_fight"] = _minimum_for(
                required, FIXED_LAYER_CAP, lambda rate: ledger(arrival, per_fight=rate)[-1]["opening"])
        if unknown:
            summary.update(allocation)
            if active and summary["reached"]:
                upper = max(cases[i]["casts_to_cap"] for i in active)
                if limits is not None:
                    upper = min(upper, min(limits[i] for i in active))
                if cast_budget is not None:
                    upper = min(upper, cast_budget // len(active))

                def final_at(n):
                    return ledger(arrival, casts=n)[-1]["opening"]

                if final_at(upper) >= required:
                    minimum = _minimum_for(required, upper, final_at)
                    summary.update(min_casts_each=minimum, at_minimum=final_at(minimum),
                                   one_fewer=final_at(minimum - 1) if minimum else None)
        return summary, history

    trials = [simulate(t) for t in (*turns, None)]
    options = [row for row, _ in trials]
    current, unchanged = options[0], options[-1]
    possible = [v["arrival"] for v in options[:-1] if v["reached"]]
    latest = max(possible, default=None)
    selected = {round_no, None, latest}
    if latest is not None:
        selected.add(latest + 1)
    if round_no < deadline:
        selected.add(round_no + 1)
    paths = [dict(arrival=row["arrival"], rounds=history) for row, history in trials if row["arrival"] in selected]
    return dict(round_no=round_no, deadline=deadline, covenant=covenant, layers=layers, cap=FIXED_LAYER_CAP,
                target=target, now=current, unchanged=unchanged, no_switch_needed=unchanged["reached"],
                forecast_only=forecast, latest_switch=latest, possible=None if forecast else possible, options=options, paths=paths,
                cast_budget=cast_budget, cast_limits=limits, cast_limited=limited,
                sources=[s for s, _ in prepared], upper_bound=bool(unknown), warnings=sorted(warnings),
                scope="从本轮进入休整结算后开始，盟约保持激活，按已满足的站位和题给事件算固定层。截止开战含休整末，不算当场战斗。"
                      + ("单次附伤仅比较同攻击力、同一次非附加伤害触发，不代表总伤害。" if gear is not None else "")
                      + ("倍率按增伤前伤害加权，不代表总伤害。" if cold_share is not None else ""))
