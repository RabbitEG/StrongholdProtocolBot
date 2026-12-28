"""Check unmodified single-operator first-readiness inputs against local skill rows.

This checks only a narrow, explicit baseline. It does not validate an arbitrary
SP calculation, imply the character has no other talent, or infer a roster.
"""
import re
import sqlite3
from .loadout_evidence import Loadouts


_FIRST = re.compile(r"首开|首轮开技|首次(?:开技|开启技能|启动|释放技能)|第一次(?:开技|开启技能|启动|释放技能)")
_MODIFIED = re.compile(
    r"队友|辅助|友方|其他干员|别的干员|阵容|全队|全员|盟约|叙拉古|绝技|调和|"
    r"装备|道具|模组|天赋|潜能|满潜|潜[1-6一二三四五六]|[1-6一二三四五六]潜|加速|回技|回复速度|"
    r"初始技力|初始sp|技力上限|技力消耗|所需技力|当前技力|剩余技力|"
    r"还差|还剩|已经|已过|经过|额外|加成|减少|降低|增加|提升|"
    r"对比|比较|分别|变化|假设|如果|若|(?:第[二三四234]|第二次|后续|下一次)|"
    r"充能|蓄力|技能等级|技能[一二三123]级|专精|精二|技能[一二三123]与", re.I)
_SKILL_OVERRIDE = re.compile(r"(?:初始技力|技力消耗|技力上限|所需技力|技能消耗|充能|蓄力)")


def check_readiness(question, operators, skill_sets, store, arguments, *, loadouts=None):
    """Return a correction for an unmodified, explicitly identified first skill.

    ``operators`` is the set of names identified in the question; ``skill_sets``
    maps canonical names to one-based skill choices. Empty string means that a
    definite mismatch could not be established, not that the call is verified.
    """
    if not isinstance(question, str) or not isinstance(arguments, dict):
        return ""
    q = re.sub(r"\s+", "", question)
    if not _FIRST.search(q) or _MODIFIED.search(q) or re.search(r"还是|或者|或是|不要|不用|不算", q):
        return ""
    try:
        names = set(operators)
    except TypeError:
        return ""
    if len(names) != 1 or not isinstance(skill_sets, dict):
        return ""
    name = next(iter(names))
    if not isinstance(name, str) or name not in q:
        return ""
    choices = skill_sets.get(name)
    if not isinstance(choices, (list, tuple, set)) or len(choices) != 1:
        return ""
    number = next(iter(choices))
    if type(number) is not int or number not in (1, 2, 3):
        return ""
    # Do not treat a default or remote classification as an explicit choice.
    num = {1: "一", 2: "二", 3: "三"}[number]
    skill = rf"(?:s{number}(?!\d)|[{num}{number}]技能|技能[{num}{number}])"
    if not re.search(skill, q, re.I):
        return ""
    criteria = loadouts if loadouts is not None else Loadouts.parse(question, names)
    elite = next((actor.elite for actor in criteria.actors if actor.name == name), None)
    if elite is None:
        return ""
    rank = "rank_7" if elite else "rank_4"
    if not callable(getattr(store, "skill_profiles", None)):
        return ""
    try:
        profiles = store.skill_profiles(name, number)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError):
        return ""
    if not isinstance(profiles, list) or not profiles:
        return ""
    rows = []
    for profile in profiles:
        if not isinstance(profile, dict) or profile.get("operator") != name or profile.get("skill_number") != number:
            return ""
        row = profile.get(rank)
        trigger = profile.get("trigger")
        if not isinstance(row, dict) or not isinstance(trigger, dict):
            return ""
        if _SKILL_OVERRIDE.search(str(row.get("description", ""))):
            return ""
        cost, initial = row.get("sp_cost"), row.get("initial_sp")
        if not (isinstance(cost, (int, float)) and not isinstance(cost, bool) and
                isinstance(initial, (int, float)) and not isinstance(initial, bool) and
                cost >= 0 and initial >= 0 and float(cost).is_integer() and float(initial).is_integer()):
            return ""
        recovery = {"自动回复": "natural", "攻击回复": "on_attack", "受击回复": "on_received_attack"}.get(trigger.get("sp_recovery"))
        if not recovery:
            return ""
        rows.append((int(cost), int(initial), recovery))
    if len(set(rows)) != 1:
        return ""
    cost, initial, recovery = rows[0]
    # Only ordinary default calculator settings are eligible for a correction.
    if any(arguments.get(k, v) != v for k, v in (
            ("natural_ticks_per_second", 1), ("paused_seconds", 0), ("sp_per_event", 1))):
        return ""
    if "seconds_until_first_tick" in arguments:
        return ""
    wrong = []
    for key, expected, label in (("required_sp", cost, "所需技力"), ("current_sp", initial, "初始技力"),
                                 ("recovery_type", recovery, "回复类型")):
        if key in arguments and arguments[key] != expected:
            wrong.append(f"{label}应为{expected}")
    if not wrong:
        return ""
    return (f"题设为{name} S{number} {'精锐' if elite else '普通'}首开；本地技能资料的基础值："
            + "，".join(wrong) + "。请核对技能资料和额外回技或技力条件后重算；若引入额外条件，请明确说明。")
