"""Damage shares for named members of one lineup and one target state."""

from dataclasses import dataclass
from math import fsum, isfinite
import re

from .count_words import count_value


SHARE_QUERY = re.compile(
    r"占比|占(?:了|到)?(?:同场|同一场|本场)?的?(?:全队|整队|队伍|团队)|各占|分别占|"
    r"(?:全队|整队|队伍|团队).{0,8}比例|(?:伤害|输出)份额")
_TEAM = r"(?:全队|整队|队伍|团队)"
_GROUP = re.compile(
    r"(?:(?P<n>[两二三四五六七八2-8])(?:个?人|位|名干员)|(?P<short>[俩仨]))"
    r"(?:之间|内部|中各占|的?(?:累计)?(?:伤害|输出)?(?:合计|合起来|之和|总和|相加)|"
    r"的?(?:总伤害?|总输出|伤害|输出).{0,5}(?:分母|归一化)|.{0,5}合起来算100%)")
_COMBINED = re.compile(r"(?:合计|一共|合起来|加起来|总共|合并|合)的?(?:伤害|输出)?占(?:了|到)?" + _TEAM)
_EXCLUDED = re.compile(r"(?:不要|不用|无需|不必|不需要|不看|不算|别用|别按|不是)[^，,。；;？！!?]*")
_PER_FIGHT = re.compile(
    r"(?:逐|每|各)(?:场|局|个?种子).{0,20}(?:占比|比例|占|份额).{0,12}(?:平均|均值)|"
    r"(?:平均|均值).{0,8}(?:逐|每|各)(?:场|局|个?种子).{0,10}(?:占比|比例|份额)|"
    r"先算.{0,6}(?:占比|比例|份额).{0,6}(?:平均|均值)")


@dataclass(frozen=True)
class ShareBasis:
    selected: bool = False
    per_fight: bool = False

    def label(self, size):
        return f"所列 {size} 人" if self.selected else "全队"

    def description(self, size, metric):
        scope = self.label(size)
        if self.per_fight:
            return f"每场按{scope}{metric}算占比，再对各场取平均"
        return f"按同场{scope}{metric}合计计算占比"

    def zero_count(self, fight, metric, slots, n):
        """A positive mean can still hide trials with undefined proportions."""
        rows = ([fight.get("units", {}).get(s, {}) for s in slots] if self.selected
                else [fight.get("team", {})])
        if not rows or not n:
            return 0
        if not self.per_fight:
            return int(all(u.get(metric) == 0 for u in rows))
        samples = ([u.get("seed_values") for u in rows] if self.selected else [fight.get("team_seed_values")])
        if any(not isinstance(row, list) or len(row) != n or not all(map(_amount, row)) for row in samples):
            return 0
        return sum(not any(group) for group in zip(*samples))

    def measure(self, fight, metric, slots, n):
        """Return the displayed mean denominator and a fraction for each named slot."""
        units = [fight.get("units", {}).get(s, {}) for s in slots]
        values = [u.get(metric) for u in units]
        team = fight.get("team", {}).get(metric)
        if (not n or not slots or len(set(slots)) != len(slots)
                or not all(_amount(v) for v in [team, *values])
                or fsum(values) > team + .00051 * (len(slots) + 1)):
            return None
        total = fsum(values) if self.selected else team
        if not total:
            return None
        if not self.per_fight:
            return Shares(self, total, tuple(v / total for v in values))
        samples = [u.get("seed_values") for u in units]
        totals = fight.get("team_seed_values")
        for row, mean in zip([totals, *samples], [team, *values]):
            if (not isinstance(row, list) or len(row) != n or not all(map(_amount, row))
                    or abs(fsum(row) / n - mean) > .0011):
                return None
        sums = [fsum(group) for group in zip(*samples)]
        if any(v > t + .00051 * (len(slots) + 1) for v, t in zip(sums, totals)):
            return None
        denominators = sums if self.selected else totals
        if not all(denominators):
            return None
        return Shares(self, total, tuple(fsum(v / t for v, t in zip(row, denominators)) / n
                                         for row in samples))


def _amount(value):
    return type(value) in (float, int) and isfinite(value) and value >= 0


def combined_requested(text):
    return bool(_COMBINED.search(_EXCLUDED.sub("", re.sub(r"\s+", "", text))))


@dataclass(frozen=True)
class Shares:
    basis: ShareBasis
    total: float
    ratios: tuple[float, ...]


def named_slots(plan, names):
    """Preserve the plan's order, and reject missing or duplicate named contributors."""
    if not names:
        return plan.get("focus", [])
    selected = [u for u in plan["roster"] if u["name"] in names]
    if len(selected) != len(names) or {u["name"] for u in selected} != set(names):
        return []
    return [u["uid"] for u in selected]


def undefined_share(results, names, bases):
    """Identify an actual zero denominator without imputing missing measurements."""
    valid = [r for r in results if r.get("_partial_verified") and r.get("complete") and not r.get("warnings")]
    if len(valid) != 1 or not names or not bases:
        return ""
    r = valid[0]
    for plan in r["plans"]:
        slots = named_slots(plan, names)
        if not slots:
            continue
        for point in plan["points"]:
            for f in point["fights"]:
                if (not point.get("complete") or f.get("warnings")
                        or any(f["units"].get(s, {}).get("first_deploy_s") is None for s in slots)):
                    continue
                for basis in bases:
                    n = len(r["seeds"])
                    zeros = basis.zero_count(f, r["metric"], slots, n)
                    if not zeros:
                        continue
                    meta = r["targets"][f["target"]]
                    state = meta.get("label") or meta.get("name") or f["target"]
                    axis = (f" · {r['sweep']['name']} {point['x']:g} 层" if r.get("sweep") else "")
                    count = f"{n} 场中有 {zeros} 场" if basis.per_fight else ""
                    method = "全部场次的逐场占比均值" if basis.per_fight else "这一组的伤害占比"
                    return (f"{plan['label']} · {state}{axis}，{count}{basis.label(len(slots))}伤害为零，"
                            f"{method}没有定义。")
    return ""


def requested_bases(question, size, previous=()):
    """Only normalize a named subset when the requested head count matches."""
    per_fight = selected = None
    for turn in (question, *reversed(previous)):
        q = re.sub(r"\s+", "", turn).replace("％", "%")
        removed = _EXCLUDED.findall(q)
        q = _EXCLUDED.sub("", q)
        if (any(SHARE_QUERY.search(clause) or _GROUP.search(clause) or re.search(_TEAM, clause)
                for clause in removed) and not (SHARE_QUERY.search(q) or _GROUP.search(q) or re.search(_TEAM, q))):
            if selected is None:
                return ()
            break
        if per_fight is None:
            if _PER_FIGHT.search(q):
                per_fight = True
            elif re.search(r"先(?:算|求|取)?.{0,5}(?:平均|均值|加总|总伤).{0,8}(?:占比|比例|再除)", q):
                per_fight = False
        if selected is None:
            if re.search(r"占(?:各自|自己|自身|本人)|(?:各自|自己|自身|本人)(?:的)?总伤.{0,4}分母", q):
                return ()
            group = _GROUP.search(q)
            team = re.search(r"(?:占|按|用|换回|改回|恢复|改成|改为)" + _TEAM + "|" + _TEAM +
                             r".{0,6}(?:占比|分母|比例|份额)", q)
            if _COMBINED.search(q):
                selected = (False,)
            elif group:
                count = count_value(group["n"]) if group["n"] else {"俩": 2, "仨": 3}[group["short"]]
                if count != size:
                    return ()
                if team and re.search(r"另外|同时|也列|再列|都要|分别给", q):
                    selected = (False, True)
                else:
                    selected = (False,) if team and team.start() > group.end() else (True,)
            elif team:
                selected = (False,)
            elif re.search(r"(?:其他|其余)(?:队友|人)(?:都)?不算", turn):
                selected = (True,)
            elif "分母" in q:
                return ()
        if selected is not None and per_fight is not None:
            break
    return tuple(ShareBasis(group, bool(per_fight)) for group in (selected or (False,)))
