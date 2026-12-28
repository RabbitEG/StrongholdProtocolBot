"""Separate support uptime, realized HP loss and delayed attack snapshots."""
from math import fsum, isfinite
import re

_LOCK = re.compile(r"锁(?:定|格|了|几|多少)|炮击|轰炸|轰击|炸弹")
_DAMAGE = re.compile(r"扣血|伤害|输出|打掉|打出|实伤|掉血")
_EVENT = re.compile(r"几(?:次|发|炮|轮|下|段)|多少(?:次|发|炮|轮|下|段)|发数|次数|锁定数|炮数|各[有打]几")
_OTHER_EVENT = re.compile(r"(?:开[启技]?|开技能|触发|普攻|爆条|回技|复活|闪避|侵蚀|爆发|攻击|暴击|转火)(?:了|过)?(?:几|多少|的?次数)")
_OTHER_TIME = re.compile(r"首开|第几秒|什么时候|开关时|起止|何时|冷却|回转|初动|几秒开|持续多久|多久开|时间点")
_FIELDS = ("active_s", "damage", "leader_damage", "active_damage", "active_leader_damage",
           "locks", "pulses", "hit_pulses", "leader_hit_pulses", "bomb_damage", "leader_bomb_damage")


def requested(text):
    """Ask for actual observations only when the question relates inspiration to combat."""
    return bool("鼓舞" in text and re.search(
        r"锁定|锁了|锁格|锁几|炮击|轰炸|覆盖|重叠|实际吃|带[着有]?鼓舞|鼓舞(?:期间|生效时|时打|来源|时的)|吃到谁|各吃", text)
        and (_DAMAGE.search(text) or _EVENT.search(text) or re.search(r"几秒|多少秒|多久|覆盖率|谁的鼓舞", text)))


def in_range(text):
    """Only enforce an explicit nearby support setup, never a range comparison."""
    return bool(re.search(r"聚在一起|聚拢|紧挨|相邻|站在一起|在[^，,。？?]{0,14}范围(?:内|中|里|[，,。？?]|$)", text)
                and not re.search(r"未覆盖|远离|不在|走出|范围外|离开|换位|进出|不相邻|未相邻|不同站位|吞噬|被吞|吃死", text))


def _nonnegative(v):
    return type(v) in (int, float) and isfinite(v) and v >= 0


def gap(fight, slots, seeds, text):
    axis = fight["skill_axis"]
    evidence = axis.get("inspiration")
    need = requested(text)
    if evidence is None and not need:
        return ""  # Archived time-only traces predate damage attribution.
    if not isinstance(evidence, dict) or not isinstance(evidence.get("by_source"), list):
        return "缺少攻击鼓舞生效记录，需同场实测主力和辅助。"
    unit = fight.get("units", {}).get(slots[0], {})
    if need and _LOCK.search(text) and not evidence.get("bomb"):
        return "缺少炮击锁定时的鼓舞快照，请核对主力、技能和 skill_axis 顺序。"
    rows = evidence["by_source"]
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or not all(_nonnegative(row.get(k)) for k in _FIELDS)
                or type(row.get("inspired")) is not bool
                or (row.get("source") is not None and not isinstance(row["source"], str))):
            return "鼓舞来源或扣血记录无效。"
        key = (row.get("source"), row["inspired"])
        if key in seen or (not key[1] and key[0] is not None):
            return "鼓舞来源重复或与生效状态矛盾。"
        if need and key[1] and not key[0]:
            return "有实际鼓舞无法确认来源，不能归给指定辅助。"
        seen.add(key)
        if not (row["active_leader_damage"] <= row["active_damage"] <= row["damage"]
                and row["active_leader_damage"] <= row["leader_damage"] <= row["damage"]
                and row["leader_bomb_damage"] <= row["bomb_damage"]
                and row["leader_hit_pulses"] <= row["hit_pulses"] <= row["pulses"]):
            return "主目标、全敌或炮击分项超出来源实测范围。"
    # Each source mean, the aggregate and each displayed round are rounded to .001.
    def total(field):
        return fsum(x[field] for x in rows)
    eps = .00051 * (len(rows) + 1)
    for field in ("damage", "leader_damage"):
        if (not _nonnegative(unit.get(field)) or abs(total(field) - unit[field]) > eps
                or total(field.replace("damage", "bomb_damage")) > unit[field] + eps):
            return "鼓舞分组扣血与主力的实际总扣血不一致。"
    time = axis["all"]
    support_s = fsum(x["active_s"] for x in rows if x["source"] in slots[1:])
    if (not _nonnegative(time.get("inspired_s")) or
            abs(support_s - time["inspired_s"]) > eps
            or not _nonnegative(time.get("active_s"))
            or abs(total("active_s") - time["active_s"]) > eps
            or time["active_s"] and abs(time["active_s"] * time["inspired_pct"] / 100 - support_s) >
            eps + .00051 + time["active_s"] * .000005):
        return "各来源鼓舞时间与主力实测技能时长不一致。"
    if evidence.get("bomb"):
        counts = unit.get("bombardment_counts_by_seed", [])
        if not seeds or len(counts) != len(seeds):
            return "炮击快照与实测种子不齐。"
        for key in ("locks", "leader_hit_pulses", "inspired_locks", "inspired_leader_hit_pulses"):
            field = key.removeprefix("inspired_")
            mean = fsum(x[field] for x in rows if not key.startswith("inspired_") or x["inspired"])
            if (not all(type(c) is dict and type(c.get(key)) is int and c[key] >= 0 for c in counts)
                    or abs(fsum(c[key] for c in counts) / len(seeds) - mean) > eps):
                return "锁定或实际扣血炮数与逐种子记录不一致。"
    return ""


def derived(text, results):
    """Only credit the requested quantity, never use lock counts as generic events."""
    if not requested(text):
        return set()
    axes = [fight.get("skill_axis") for result in results
            if result.get("_partial_verified") and result.get("rules", {}).get("skill_axis")
            for plan in result["plans"] for point in plan["points"] for fight in point["fights"]]
    if not axes or not all(a and a.get("inspiration") for a in axes):
        return set()
    metrics = set()
    if not _OTHER_TIME.search(text) and re.search(r"覆盖|重叠|吃.{0,8}秒|几秒|多少秒|多久", text):
        metrics.add("skill_time")
    if (_LOCK.search(text) and _EVENT.search(text) and not _OTHER_EVENT.search(text)
            and all(a["inspiration"].get("bomb") for a in axes)):
        metrics.add("event_count")
    return metrics


def measurements(fight, slots, metric):
    """Rows share a denominator and include uninspired attacks and other sources."""
    data = fight["skill_axis"].get("inspiration")
    if not data:
        return None
    unit = fight["units"][slots[0]]
    whole = unit[metric]
    hp = "leader_bomb_damage" if metric == "leader_damage" else "bomb_damage"
    hits = "leader_hit_pulses" if metric == "leader_damage" else "hit_pulses"
    return {
        "total": whole, "bomb": data["bomb"], "inspired_s": fight["skill_axis"]["all"]["inspired_s"],
        "sources": [
            [s["source"] or ("来源未知" if s["inspired"] else "无鼓舞"), s["active_s"], s[metric],
             round(s[metric] * 100 / whole, 3) if whole else None, s["active_" + metric]]
            + ([s["locks"], s["pulses"], s[hits], s[hp]] if data["bomb"] else [])
            for s in data["by_source"]
        ],
    }


NOTE = ("来源行依次为[槽位,主力技能内生效秒,全窗扣血,占主力全窗扣血%,开技时扣血]。"
        "有炮击再附[锁定发数,落弹轮数,正扣血轮数,炮击扣血]。"
        "前五列按发生扣血时主力身上的鼓舞分组，炮击四列独立按锁定时快照分组。"
        "同一轮多段仅算一轮，扣血含各段。只统计观测窗内相应事件，场均，不能将扣血当作鼓舞净增伤。")
