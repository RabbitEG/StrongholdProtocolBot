"""Bind the player's requested damage metric to verified measurements."""

from dataclasses import dataclass
from math import fsum, isfinite
import json
import re

from .battle_clock import clock_label
from .battle_shares import ShareBasis, Shares
from .count_words import count_value
from .report_layout import parse_report_fields


@dataclass(frozen=True)
class Row:
    name: str
    skill: str
    damage: float

    @property
    def title(self):
        return f"{self.name} {self.skill}"


def _number(n):
    return f"{n:,.3f}".rstrip("0").rstrip(".")


def _matches(digits, unit, expected):
    # Use the precision actually displayed, including 万/亿 and integer rounding.
    scale = {"万": 1e4, "亿": 1e8}.get(unit, 1)
    step = scale * 10 ** -len(digits.partition(".")[2])
    return abs(float(digits) * scale - expected) <= step * .5 + .001


def _clean(text):
    text = re.sub(r"(?<=\d)\s+(?=\d)", ":", text.replace("*", ""))
    return re.sub(r"(?<=\d)[,，](?=\d{3}(?:\D|$))", "", re.sub(r"\s", "", text)).replace("％", "%")


_AMOUNT = r"(\d{1,12}(?:\.\d{1,6})?)(万|亿)?(?![\d.万亿%层秒次发倍帧攻]|点攻|战斗秒|现实秒)"
_TOTAL = r"(?:的|合计|全程|整场|全窗|平均|期望|对单|对领袖|累计|总|输出|伤害|伤|打了|打出|造成|约|为|是|达|[:：=])*"
_TREND = re.compile(r"(更高|更低|领先|落后|提升|提高|降低|少|多|高|低|持平|打平)"
                    r"(?:了|约|大约|近)?(?:(\d{1,12}(?:\.\d{1,6})?)(%|万|亿)?)?"
                    r"(?=$|点|伤害|左右|[（(])")
_OTHER = re.compile(r"首轮|每秒|DPS|单次|每发|一发|单发|期间|全队|队伍|物伤|法伤|真伤|理论|假如|若|假设|开技前|开技后|前\d+秒|"
                    r"不是|并非|不对|错误|不成立|不正确|不可能|不等于", re.I)


def _amount(value):
    return type(value) in (int, float) and isfinite(value) and value >= 0


def _weighted(point, weights, targets):
    values = point.get("target_values", {})
    if (set(weights) != set(targets) or set(values) != set(targets)
            or not all(_amount(v) for v in weights.values()) or abs(fsum(weights.values()) - 1) > 1e-8
            or not all(_amount(v.get("value")) for v in values.values())):
        return None
    mean = fsum(weights[k] * v["value"] for k, v in values.items())
    result = point.get("value")
    return result if _amount(result) and abs(result - mean) <= .00051 else None


def _team_rows(plan, target, metric, names):
    if len(plan.get("points", ())) != 1:
        return None
    fights = plan["points"][0].get("fights", ())
    if len(fights) != 1 or fights[0].get("warnings") or fights[0].get("target") != target:
        return None
    fight = fights[0]
    total = fight.get("team", {}).get(metric)
    if not _amount(total) or not total:
        return None
    rows, slots = [], []
    for name in names:
        units = [u for u in plan.get("roster", ()) if u.get("name") == name]
        if len(units) != 1 or type(units[0].get("skillIndex")) is not int:
            return None
        unit = units[0]
        value = fight.get("units", {}).get(unit["uid"], {}).get(metric)
        if not _amount(value) or value > total + .0011:
            return None
        rows.append(Row(name, f"S{unit['skillIndex'] + 1}", value))
        slots.append(unit["uid"])
    if len(rows) < 2 or fsum(r.damage for r in rows) > total + .00051 * (len(rows) + 1):
        return None
    return tuple(rows), total, fight, slots


@dataclass(frozen=True)
class Comparison:
    rows: tuple[Row, ...]
    seconds: float
    metric: str
    conditions: tuple[str, ...]
    aggregation: str = ""
    team: float | None = None
    target_names: tuple[str, ...] = ()
    portions: tuple[Shares, ...] = ()
    combined: bool = False

    @classmethod
    def from_results(cls, results, model, *, aggregate=False, team_names=(), bases=(ShareBasis(),), combined=False):
        # Only aggregate when the player requested it and the engine supplied weights.
        valid = [r for r in results if r.get("_partial_verified") and r.get("complete")]
        if len(valid) != 1:
            return None
        r = valid[0]
        if (r.get("model") != model or r.get("warnings") or r.get("sweep") or r.get("matrix")
                or r.get("skills_missing_for_comparison") or r.get("missing_focus")
                or not r.get("targets") or r.get("metric") not in ("leader_damage", "damage")
                or not r.get("window_s") or not r.get("seeds")):
            return None
        multiple = len(r["targets"]) > 1
        aggregation = r.get("aggregation") or {}
        method = aggregation.get("method", "") if multiple and aggregate else ""
        if multiple and (not method or team_names):
            return None
        if team_names:
            if len(r.get("plans", ())) != 1:
                return None
        elif len(r.get("plans", ())) != 2 or not r.get("comparisons"):
            return None
        target_id, target = next(iter(r["targets"].items()))
        rows, team, portions = [], None, ()
        if team_names:
            measured = _team_rows(r["plans"][0], target_id, r["metric"], team_names)
            if not measured:
                return None
            rows, team, fight, slots = measured
            portions = tuple(b.measure(fight, r["metric"], slots, len(r["seeds"])) for b in bases)
            if not portions or not all(portions):
                return None
        for plan in (() if team_names else r["plans"]):
            if len(plan.get("points", [])) != 1 or len(plan.get("focus", ())) != 1:
                return None
            units = [u for u in plan.get("roster", ()) if u.get("uid") in plan["focus"]]
            if len(units) != 1 or not units[0].get("name") or type(units[0].get("skillIndex")) is not int:
                return None
            point = plan["points"][0]
            value = (_weighted(point, aggregation.get("weights", {}), r["targets"]) if multiple
                     else point.get("target_values", {}).get(target_id, {}).get("value"))
            if not _amount(value):
                return None
            rows.append(Row(units[0]["name"], f"S{units[0]['skillIndex'] + 1}", value))
        if rows[0].title == rows[1].title:
            return None
        stats = {} if multiple else target.get("stats", {})
        desc = clock_label(r)
        if multiple:
            desc = f"{method}，{desc}"
        elif r.get("target_kind") != "fixed":
            desc = f"{target.get('name', target_id)}，{desc}"
        setup = [f"{n} {stats[k]}" for k, n in (("def", "防御"), ("res", "法抗")) if k in stats]
        if r.get("target_kind") == "fixed" and "hit_limit" in r.get("rules", {}):
            setup.append("启用限伤" if r["rules"]["hit_limit"] else "未启用限伤")
        setup.append(f"{model}，{len(r['seeds'])} 个种子取均值")
        layers = [p.get("layers", {}) for p in r["plans"]]
        if all(layer == layers[0] for layer in layers):
            setup.extend(f"{r['layer_names'][k]} {v} 层" for k, v in layers[0].items()
                         if k in r.get("layer_names", {}))
        metric = "对领袖累计伤害" if r["metric"] == "leader_damage" and r.get("target_kind") != "fixed" else "累计伤害"
        names = tuple({t["name"].split("：")[-1] for t in r["targets"].values() if t.get("name")})
        return cls(tuple(rows), r["window_s"], metric, (desc + "。", "，".join(setup) + "。"), method, team,
                   names, portions, combined)

    @property
    def measured_shares(self):
        return self.portions or (Shares(ShareBasis(), self.team, tuple(r.damage / self.team for r in self.rows)),)

    @property
    def summary(self):
        if self.team:
            ranked = sorted(range(len(self.rows)), key=lambda i: -self.rows[i].damage)
            details = "，".join(f"{self.rows[i].title} {_number(self.rows[i].damage)}" for i in ranked)
            sections = []
            for share in self.measured_shares:
                label = share.basis.label(len(ranked))
                method = "，先逐场算占比再取平均" if share.basis.per_fight else ""
                shares = "，".join(f"{self.rows[i].title} 占 {share.ratios[i]:.2%}" for i in ranked)
                subtotal = ""
                if self.combined and not share.basis.selected:
                    subtotal = (f"所列 {len(ranked)} 人合计 {_number(fsum(row.damage for row in self.rows))} 点，"
                                f"占全队 {fsum(share.ratios):.2%}。")
                sections.append(f"{label}{self.metric} {_number(share.total)}{method}。{subtotal}{shares}。")
            return f"{self.seconds:g} 战斗秒内，{''.join(sections)}{details}。"
        hi, lo = sorted(self.rows, key=lambda x: -x.damage)
        intro = (f"{self.seconds:g} 战斗秒内，{hi.title} {self.metric} {_number(hi.damage)}，"
                 f"{lo.title} 为 {_number(lo.damage)}。")
        if self.aggregation:
            other = lo.skill if hi.name == lo.name else lo.title
            if hi.damage == lo.damage:
                lead = f"{hi.title} 与 {other} 持平"
            elif not lo.damage:
                lead = f"{hi.title} 领先，{other} 伤害为零"
            else:
                lead = f"{hi.title} 比 {other} 高 {hi.damage / lo.damage - 1:.2%}"
            return (f"{self.aggregation}。{lead}。"
                    + intro + f"两者相差 {_number(hi.damage - lo.damage)}。")
        if hi.damage == lo.damage:
            return intro + "两者持平。"
        gain = hi.damage - lo.damage
        pct = f"高 {gain / lo.damage:.2%}" if lo.damage else "基准为零，无法计算百分比"
        return intro + f"{hi.title} 多 {_number(gain)}，{pct}。"

    def _subject(self, index):
        row = self.rows[index]
        if len(self.rows) == 2 and row.name == self.rows[1 - index].name:
            return rf"(?<![A-Za-z]){row.skill}(?!\d)"
        return re.escape(row.name) + rf"(?:{row.skill}(?!\d))?"

    def _share_conflict(self, part):
        if re.search(r"首轮|期间|假设|假如|如果|若|占比差|物伤|法伤|真伤|小兵|"
                     r"不是|并非|不对|错误|不成立|不正确|不可能|不等于", part):
            return ""
        if self.combined:
            grouped = re.fullmatch(r"(.*?)(?:合计|一共|合起来|加起来|总共|合)占(?:了|到)?(?:全队|整队|团队|队伍)"
                                   r"(?:总?伤害|总?输出)?(?:的)?(?:约|为|是)*(\d+(?:\.\d+)?)%", part)
            if grouped:
                count = re.fullmatch(r"(?:这|所列)?([两二三四五六七八2-8])(?:个?人|位)", grouped[1])
                all_named = all(row.name in grouped[1] for row in self.rows)
                if all_named or count and count_value(count[1]) == len(self.rows):
                    for share in self.measured_shares:
                        if not share.basis.selected and not _matches(grouped[2], "", 100 * fsum(share.ratios)):
                            return "所列干员合计占比与同场全队伤害不符"
        subgroup = re.search(r"占(?:这)?([两二三四五六七八2-8])(?:个?人|位)(?:的)?"
                             r"(?:合计伤害|合计|伤害合计|总伤害?|伤害之和)(?:的)?", part)
        if subgroup and count_value(subgroup[1]) == len(self.rows):
            part = part[:subgroup.start()] + "占" + part[subgroup.end():]
        elif re.search(r"两人|二人|两者|二者|前两|小计|队内合计|合占|合计占", part):
            return ""
        total = re.fullmatch(r"(?:全队|队伍)(?:对领袖)?(?:累计伤害|伤害|总伤害?|输出)" + _TOTAL + _AMOUNT, part)
        if total and not _matches(*total.groups(), self.team):
            return "全队伤害与同场合计不符"
        shares = self.measured_shares
        if subgroup or re.search("全队|整队|队伍|团队", part):
            selected = bool(subgroup)
            shares = tuple(s for s in shares if s.basis.selected == selected)
            if not shares and not any(s.basis.per_fight for s in self.measured_shares):
                total = fsum(r.damage for r in self.rows) if selected else self.team
                if total:
                    shares = (Shares(ShareBasis(selected), total, tuple(r.damage / total for r in self.rows)),)
        if not shares:
            return ""
        if "分别" in part:
            listed = re.fullmatch(
                r"(.+?)(?:分别占|占比分别为)(?:全队|整队|团队|队伍)?(?:总?伤害|总?输出)?(?:的)?(?:约为|约|为)?"
                r"([\d.%与和、/]+%)", part)
            if listed:
                # Match whole names before interpreting 和/与 as separators.
                subjects = "|".join(self._subject(i) for i in sorted(
                    range(len(self.rows)), key=lambda i: -len(self.rows[i].name)))
                if not re.fullmatch(rf"(?:{subjects})(?:[与和、/](?:{subjects}))+", listed[1], re.I):
                    return ""
                order = [next(i for i in range(len(self.rows)) if re.fullmatch(self._subject(i), name, re.I))
                         for name in re.findall(subjects, listed[1], re.I)]
                amounts = re.split("[与和、/]", listed[2])
                if (len(order) == len(amounts) == len(set(order))
                        and all(re.fullmatch(r"\d+(?:\.\d+)?%?", v) for v in amounts)
                        and not any(all(_matches(v.rstrip("%"), "", 100 * s.ratios[i])
                                        for i, v in zip(order, amounts)) for s in shares)):
                    return "逐人占比与同场实测不符"
        for i, row in enumerate(self.rows):
            claim = re.search(self._subject(i) + _TOTAL + r"(?:\d+(?:\.\d+)?(?:万|亿)?(?:点)?(?:伤害)?)?" +
                              r"(?:占(?:全队|整队|团队|队伍)?(?:总?伤害|总?输出)?(?:的)?(?:比例|比)?|(?:全队|整队|团队|队伍)?(?:总?伤害|总?输出)?占比|贡献率)"
                              r"(?:约|为|是|达|[:：=])*(\d+(?:\.\d+)?)%", part, re.I)
            if claim and not any(_matches(claim[1], "", 100 * s.ratios[i]) for s in shares):
                return "个人占比与同场实测不符"
        return ""

    def missing_shares(self, text):
        """Consider only visible prose, never unrelated report metadata."""
        if not self.team:
            return False
        fields = parse_report_fields(text)
        if isinstance(fields.get("blocks"), list) and isinstance(fields.get("conclusion"), str):
            prose = [fields["conclusion"], fields.get("condition_review")]
            prose.extend(b.get("note") for b in fields["blocks"] if isinstance(b, dict))
            text = "\n".join(p for p in prose if isinstance(p, str))
        portions = self.measured_shares
        if self.combined and re.search(r"(?:合计|一共|合起来|加起来|总共|合)占.{0,10}\d\s*[%％]", text):
            return False
        return (len(re.findall(r"\d\s*[%％]", text)) < len(self.rows) * len(portions)
                or any(s.basis.selected for s in portions) and not re.search(r"所列|人合计|人之间|分母|人总伤|归一化", text)
                or any(s.basis.per_fight for s in portions) and not re.search(r"每场|逐场|各场|每局|逐局|种子", text)
                or any(row.name not in text for row in self.rows))

    def _window_conflict(self, text):
        """Check an explicit full-window claim only when its actor is unique."""
        if self.aggregation or len(self.target_names) > 1:
            return ""
        for raw in re.split(r"[。！？；;\n]", text):
            part = _clean(raw)
            if re.search(r"假设|假如|如果|理论|举例|示例|推测|可能|不同|另一个|另一种|其他|首轮|技能期|普攻期|阶段|某档|高血|低血|状态|小兵|杂兵|"
                         r"不是|并非|不对|错误|不成立|不正确|不可能|不等于|"
                         r"(?:面对|对阵|打|对)(?:领袖|boss|首领|固定靶|木桩|胄|铳|管|械|茧|鳍)", part, re.I):
                continue
            actors = [i for i in range(len(self.rows)) if re.search(self._subject(i), part, re.I)]
            if len(actors) != 1:
                continue
            i = actors[0]
            subject, row = self._subject(i), self.rows[i]
            explicit_skill = re.search(re.escape(row.name) + r"(?:的)?(S[123])(?!\d)", part, re.I)
            if explicit_skill and explicit_skill[1].upper() != row.skill.upper():
                continue
            # Explicit time is necessary to connect a separated subject to a
            # total; ignore a claim about a different observation window.
            total = re.search(subject + r"(?:在|于)?(\d+(?:\.\d+)?)(?:战斗)?秒(?:内|中)(?:的)?"
                              r"(?:累计|全程|整场|总)(?:伤害|输出)" + _TOTAL + _AMOUNT, part, re.I)
            if total and abs(float(total[1]) - self.seconds) <= 1e-9 and not _matches(total[2], total[3], row.damage):
                return "该完整战斗窗口的累计伤害与实测不符"
            # DPS is commonly used for a skill or sub-window. Only check an
            # explicit whole-window average, and do not infer an actor across sentences.
            if re.search(r"技能|伤害分项|物伤|法伤|真伤|物理|法术|真实|全队|团队|队伍|占比", part):
                continue
            dps = re.search(r"(?:整窗|全窗|整场|全程|战斗窗口)(?:平均)?(?:的)?(?:DPS|秒伤|每秒伤害)"
                            r"(?:约为|约|为|是|达|[:：=])*(\d+(?:\.\d+)?)(万|亿)?(?![\d.%])", part, re.I)
            if dps and self.seconds > 0 and not _matches(dps[1], dps[2], row.damage / self.seconds):
                return "完整战斗窗口 DPS 与累计伤害和时长不符"
        return ""

    def _conflict(self, text):
        """Only attribute a number in a direct assertion about the compared metric."""
        if issue := self._window_conflict(text):
            return issue
        clean = _clean(text)
        if self.team:
            # Keep a trailing share with its named numerator in "甲打了300，占全队30%"。
            clean = re.sub(r"[，,](?=占(?:比|全队))", "", clean)
        if self.aggregation:
            # Individual boss numbers belong to a different comparison.
            clean = "。".join(s for s in re.split(r"[。！？；;\n]", clean)
                             if not any(name and name in s for name in self.target_names))
        for part in re.split(r"[。！？；;，,]", clean):
            if self.team and (issue := self._share_conflict(part)):
                return issue
            if _OTHER.search(part):
                continue
            if len(self.rows) != 2:
                for i, row in enumerate(self.rows):
                    value = re.search(self._subject(i) + _TOTAL + _AMOUNT, part, re.I)
                    if value and not _matches(*value.groups(), row.damage):
                        return "个人累计伤害与实测不符"
                continue
            # Associate comparisons with the left hand subject. The second
            # name in "A 比 B 高" cannot independently claim that B wins.
            for i, row in enumerate(self.rows):
                other = self.rows[1-i]
                subject, rhs = self._subject(i), self._subject(1-i)
                listed = re.search(subject + r"(?:和|与|、|/)" + rhs + _TOTAL + "分别" + _TOTAL +
                                   _AMOUNT + r"(?:和|与|、|/)" + _AMOUNT, part, re.I)
                if listed and (not _matches(listed[1], listed[2] or listed[4], row.damage)
                               or not _matches(listed[3], listed[4], other.damage)):
                    return "两项累计伤害与对应的实测不符"
                lhs = subject + _TOTAL
                pair = re.search(lhs + r"(?:相对|相比|对比|比)" + rhs + _TOTAL, part, re.I)
                phrased = re.search(lhs + r"(高出|高于|低于|落后于|领先于)" + rhs, part, re.I)
                if pair:
                    claim = part[pair.end():]
                elif phrased:
                    claim = ("低" if phrased[1] in ("低于","落后于") else "高") + part[phrased.end():].lstrip(":")
                elif re.search(rhs + _TOTAL + r"(?:相对|相比|对比|比|高出|高于|低于|落后于|领先于)" + subject, part, re.I):
                    continue
                elif match := re.search(lhs, part, re.I):
                    claim = part[match.end():]
                else:
                    continue
                value = re.match(_AMOUNT, claim)
                if value and not _matches(*value.groups(), row.damage):
                    return "累计伤害与实测不符"
                direction = _TREND.match(claim)
                if not direction:
                    continue
                word, number, unit = direction.groups()
                sign = 0 if word in ("持平","打平") else -1 if word in ("更低", "落后", "降低", "少", "低") else 1
                diff = row.damage - other.damage
                if (sign and sign * diff <= 0) or (not sign and diff):
                    return "伤害高低写反或与实测不符"
                if unit == "%" and (not other.damage or not _matches(number, "", abs(diff) / other.damage * 100)):
                    return "相对差值与实测不符"
                if number and unit != "%" and not _matches(number, unit, abs(diff)):
                    return "伤害差值与实测不符"
            if pct := re.fullmatch(r"(?:提升|高出|领先|提高)(?:了|约)?(\d+(?:\.\d+)?)%", part):
                lo, hi = sorted(x.damage for x in self.rows)
                if not lo or not _matches(pct[1], "", (hi / lo - 1) * 100):
                    return "提升百分比与实测不符"
        return ""

    def review(self, text):
        fields = parse_report_fields(text)
        lead = fields.get("conclusion")
        if not isinstance(lead, str) or not isinstance(fields.get("blocks"), list):
            fields, lead = {}, text
        parts = [lead, fields.get("title"), fields.get("condition_review")]
        parts.extend(b.get("note") for b in fields.get("blocks", ()) if isinstance(b, dict))
        if isinstance(fields.get("conditions"), list):
            parts.extend(fields["conditions"])
        for part in parts:
            if isinstance(part, str) and (reason := self._conflict(part)):
                return reason, text
        # Put omitted measurements in the lead. Preserve the model's explanation
        # and references, and don't spend an extra model turn on missing labels.
        clean = _clean(lead)
        if self.summary in lead:
            return "", text
        if not self.team and not self.aggregation and all(re.search(self._subject(i) + _TOTAL + _AMOUNT, clean, re.I) for i in range(2)) and (
                "%" in clean or min(r.damage for r in self.rows) == 0 or self.rows[0].damage == self.rows[1].damage):
            return "", text
        if fields:
            fields["conclusion"] = self.summary + "\n" + lead
            return "", json.dumps(fields, ensure_ascii=False)
        return "", self.summary + "\n\n" + text
