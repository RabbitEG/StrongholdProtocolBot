"""Check explicit lists of damage observation times and fixed-target stats."""
from dataclasses import dataclass, field, replace
from itertools import islice, product
import json
from math import isfinite, isclose, prod
import re

from .battle_standings import MeasuredTables, _table, team_total_requested
from .battle_inputs import BattleInputs, separate_target_inputs, target_stat_values
from .battle_windows import changed_window, requested_windows, window_turns
from .lead_changes import LeadChanges, aligned_samples, lead_changes
from .question_edits import battle_experiments


def _stats(q, name):
    values = target_stat_values(q, name)
    return values if len(values) > 1 else ()


def _label(cell, real):
    time, defense, resistance = cell
    return " · ".join(s for s in (
        f"{time:g}{'现实' if real else '战斗'}秒" if time is not None else "",
        f"防御{defense}" if defense is not None else "",
        f"法抗{resistance}" if resistance is not None else "") if s)


def _value(result, point, fight, seconds, team):
    """Use only measured endpoints or exact samples; never interpolate a hit."""
    metric = result["metric"]
    if isclose(seconds,result["window_s"],abs_tol=1e-6):
        return fight["team" if team else "focus"][metric]
    if seconds > result["window_s"]:
        return None
    timeline = fight.get("timeline") or ()
    times = result.get("times",())
    if len(timeline)!=len(times):
        return None
    field = "team_"+metric if team else metric
    previous_t, previous_value = -1, 0
    sample = None
    for i, t in enumerate(times):
        row = timeline[i]
        value = row.get(field)
        if (type(t) not in (int,float) or not isfinite(t) or t <= previous_t or row.get("t") != t
                or type(value) not in (int,float) or not isfinite(value)
                or value < 0 or value + .001 < previous_value
                or value > fight["team" if team else "focus"][metric]+.001):
            return None
        if metric in row and "team_"+metric in row and row[metric] > row["team_"+metric]+.001:
            return None
        previous_t, previous_value = t, value
        if not isclose(t,seconds,abs_tol=1e-6):
            continue
        if not team:
            series = point["target_values"][fight["target"]].get("timeline") or ()
            if len(series)!=len(times) or series[i]!=value:
                return None
        sample = value
    return sample


@dataclass
class ObservationGrid:
    times: tuple = ()
    defense: tuple = ()
    resistance: tuple = ()
    real: bool = False
    team: bool = False
    paired: bool = False
    both: bool = False
    families: dict = field(default_factory=dict)

    @classmethod
    def parse(cls, question, inputs, previous_questions=()):
        """Carry forward only numeric lists with no newer value for the same axis."""
        parsed = cls()
        previous = None
        experiments = battle_experiments(question, previous_questions)
        for i, experiment in enumerate(experiments):
            if previous is not None:
                keep = experiment.keep
                previous = previous.retained(keep)
                parsed = cls(times=parsed.times if "window" in keep else (),
                             real=parsed.real and "window" in keep,
                             defense=parsed.defense if previous.fixed else (),
                             resistance=parsed.resistance if previous.fixed else (),
                             paired=parsed.paired and previous.fixed)
            final = inputs if i == len(experiments) - 1 else None
            previous, parsed = cls._parse_turns(window_turns(experiment.turns), previous, parsed, final)
        return parsed

    @classmethod
    def _parse_turns(cls, turns, previous, parsed, final):
        for index, text in enumerate(turns):
            latest = final if final is not None and index == len(turns) - 1 else BattleInputs._parse_question(text, previous=previous)
            item = cls._current(text,latest)
            if previous is not None:
                if not item.team and not re.search(r"个人|单人|自己|自身|主[Cc]|全队|整队|队伍|团队|占比",text):
                    item.team, item.both = parsed.team, parsed.both
                if not item.times and latest.time is None and not changed_window(text) and not re.search(
                        r"不限时|不再分|只算一档|换回默认|(?:取消|忽略|不看).{0,5}(?:窗口|时长|时窗)", text):
                    item.times, item.real = parsed.times, parsed.real
                if previous.fixed and latest.fixed:
                    if not item.defense and latest.defense is None and not re.search(r"忽略防|取消防|不看防",text):
                        item.defense = parsed.defense
                    if not item.resistance and latest.resistance is None and not re.search(r"忽略法抗|取消法抗|不看法抗",text):
                        item.resistance = parsed.resistance
                    if (item.defense,item.resistance)==(parsed.defense,parsed.resistance):
                        item.paired = parsed.paired
            previous,parsed = item.constants(latest),item
        return previous, parsed

    @classmethod
    def _current(cls, question, inputs):
        q = separate_target_inputs(re.sub(r"\s+","",question))
        times, real = requested_windows(q)
        if len(times) < 2:
            times, real = (), False
        defense = _stats(q,r"(?:防御力|防御|防)") if inputs.fixed else ()
        resistance = _stats(q,r"(?:法术抗性|法抗|抗性|抗)") if inputs.fixed else ()
        paired = bool(defense and len(defense)==len(resistance)
                      and re.search(r"一一对应|分别对应|依次对应|按顺序配对|分别配对",q))
        person = r"(?:个人|单人|自身|本人|主[Cc])"
        group = r"(?:全队|整队|队伍|团队)"
        shared = re.search(group+r"(?:和|及|与|、)"+person+r"(?:的)?(?:累计|总)?(?:伤害|输出|DPS)",q,re.I)
        team = bool(shared or team_total_requested(q))
        both = team and bool(shared or re.search(
            r"(?<!不看)(?<!不算)"+person+r"(?:的)?(?:(?:和|及|与|、)"+group+r"|(?:累计|总)?(?:伤害|输出|DPS))",q,re.I))
        return cls(times,defense,resistance,real,team,paired,both)

    @property
    def scopes(self):
        return (False,True) if self.both else (self.team,)

    def __bool__(self):
        return bool(self.times or self.defense or self.resistance)

    def constants(self, inputs):
        return replace(inputs,time=None if self.times else inputs.time,
                       defense=None if self.defense else inputs.defense,
                       resistance=None if self.resistance else inputs.resistance)

    @property
    def size(self):
        return prod((len(self.times) or 1,len(self.defense) or 1,1 if self.paired else len(self.resistance) or 1))

    def cells(self):
        for t in self.times or (None,):
            stats = zip(self.defense,self.resistance) if self.paired else product(self.defense or (None,),self.resistance or (None,))
            for defense,resistance in stats:
                yield t,defense,resistance

    def gap(self):
        if not self:
            return ""
        rows = max(self.families.values(),key=len,default={})
        if len(rows)==self.size:
            return ""
        pending = list(islice((_label(cell,self.real) for cell in self.cells() if cell not in rows),10))
        return (f"同条件伤害对照已测 {len(rows)}/{self.size} 组。待补：" + "，".join(pending)
                + ("等" if self.size-len(rows)>10 else "") + "。保持其他条件、阵容、技能和种子一致。")

    def brief(self):
        if not self:
            return ""
        hint = ("同一目标可只跑最长窗口，设 sample_every_s 让每个时间点有精确采样。"
                "现实秒要按本场倍速换成战斗秒再取样。" if self.times else "")
        return self.gap()+hint+("每种防抗组合分别调用一次，同轮可提交多次。一次调用的所有 plans 共用顶层 target，"
                                "改 label 不能改变防抗。" if self.defense or self.resistance else "")

    def single_build(self, text):
        """A comparison along observation axes need not vary the player's build."""
        if not self or self.size < 2:
            return False
        # Preserve additional player-side contrasts, including variants not
        # represented by the structured skill, gear and covenant selectors.
        return not re.search(
            r"(?:几|几套|两|[二三四多各]|[2-9])(?:个|套|种|组|份)?(?:方案|配装|装备|阵容|配置|技能|打法|组合技)"
            r"|不同(?:的)?(?:方案|配装|装备|阵容|干员|配置|技能|练度|模组|打法)"
            r"|配装|转职|精锐前后|进阶前后|普通.{0,4}精锐|精锐.{0,4}普通(?!固定靶|靶|敌人|回合)"
            r"|开关|开不开|有无|带不带|带与不带|开与不开|开和不开|开启和关闭|空装.{0,5}(?:和|对比|满装)"
            r"|[AB甲乙]方案|方案[AB甲乙]|[和与或、/](?:不带|带上|装备|不装|装上)"
            r"|[Ss][123][和与或、/](?:[Ss])?[123](?![0-9])|(?:普攻|技能).{0,3}(?:还是|对比)(?:普攻|技能)",
            re.sub(r"\s+", "", text))

    def observe(self, result):
        if not self or not result.get("_partial_verified") or not result.get("complete") or result.get("warnings"):
            return
        try:
            self._measure(result)
        except (KeyError,ValueError,IndexError,AttributeError,TypeError):
            # A malformed optional timeline cannot certify a missing window.
            return

    def _measure(self,result):
        targets = result["targets"]
        defense = resistance = None
        if self.defense or self.resistance:
            if result["target_kind"]!="fixed" or len(targets)!=1:
                return
            k, target = next(iter(targets.items()))
            stats = dict(target["stats"])
            if self.defense:
                defense = stats.pop("def")
                if defense not in self.defense:
                    return
            if self.resistance:
                resistance = stats.pop("res")
                if resistance not in self.resistance:
                    return
            if self.paired and self.defense.index(defense)!=self.resistance.index(resistance):
                return
            targets = {k: dict(target,stats=stats)}
        family, plans = self._family(result, targets)
        if not plans or not targets:
            return
        speed = (result.get("clock") or {}).get("speed") if self.real else 1
        window = result["window_s"]
        for t in self.times or (None,):
            seconds = t*speed if t is not None else window
            points = [point for _,p in plans for point in p["points"]]
            if not points or any(not point.get("complete") or
                                 {f["target"] for f in point["fights"]}!=set(targets) for point in points):
                return
            values = [_value(result,point,fight,seconds,team) for team in self.scopes
                      for point in points for fight in point["fights"]]
            if any(type(v) not in (int,float) or not isfinite(v) or v<0 for v in values):
                continue
            self.families.setdefault(family,{})[t,defense,resistance] = (
                result, [p for _,p in plans], seconds, values)

    def _family(self, result, targets):
        clock = result.get("clock") or {}
        window = result["window_s"]
        control = [result.get(k) for k in ("engine_commit","rules_revision","mode","round","model","metric","seeds","rules",
                                           "stage","lock_layers","sweep","aggregation","target_kind")]
        control.extend([targets,clock.get("speed"),clock.get("fps"),None if self.times else window])
        plans = []
        for p in result["plans"]:
            duration = p.get("effective_output_s", window)
            identity = {k:p.get(k) for k in ("roster","placements","focus","layers","warmup_s","output_windows_s")}
            identity["exposure"] = duration if duration!=window else None
            identity["points"] = [(v.get("x"),v.get("bonds")) for v in p["points"]]
            plans.append((json.dumps(identity,sort_keys=True,ensure_ascii=False),p))
        plans.sort(key=lambda row:row[0])
        control.append([key for key,_ in plans])
        return json.dumps(control,sort_keys=True,ensure_ascii=False), plans

    def timed_pair(self, results):
        """Check split runs against the same builds and exact readings used by the table."""
        if (not self.times or self.defense or self.resistance or self.team or self.both or self.real
                or len(self.families) != 1 or self.gap() or len(results) < 2):
            return None
        group = next(iter(self.families.values()))
        items = []
        for result in results:
            if result.get("target_kind") != "fixed":
                return None
            family, plans = self._family(result, result["targets"])
            if family not in self.families or len(plans) != 2 or plans[0][0] == plans[1][0]:
                return None
            ordered = dict(result, plans=[p for _, p in plans])
            item = lead_changes([ordered], include_stable=True)
            if not item:
                return None
            for (_, plan), series in zip(plans, item.series):
                point = plan["points"][0]
                focus = point["fights"][0].get("focus") or {}
                if focus.get(item.metric) != series[-1] or point.get("value") != series[-1]:
                    return None
            items.append(item)
        if len({item.times[-1] for item in items}) < 2:
            return None
        pair = aligned_samples(items)
        if pair:
            samples = dict(zip(pair.times, zip(*pair.series)))
            if all(samples.get(seconds) == tuple(values) for _, _, seconds, values in group.values()):
                return pair
        return None

    def _time_note(self, group, headers, evidence):
        """Read the two requested values in table order, without inferring a crossing."""
        if (len(self.times) != 2 or len(group) != 2 or len(self.families) != 1
                or self.team or self.both or self.real or not isinstance(evidence, LeadChanges)
                or len(evidence.labels) != 2 or len(headers) != 4 or len(set(headers)) != 4
                or any(len(h) > 32 for h in headers[1:3])):
            return ""
        notes = []
        for cell in self.cells():
            _, plans, seconds, values = group[cell]
            if len(plans) != 2 or len(values) != 2 or seconds not in evidence.times:
                return ""
            index = evidence.times.index(seconds)
            recorded = {k: row[index] for k, row in zip(evidence.labels, evidence.series)}
            if {p["label"].strip(): v for p, v in zip(plans, values)} != recorded:
                return ""
            a, b = values
            if a == b:
                detail = "两者持平"
            elif abs(a - b) < .005:
                return ""
            else:
                winner = headers[1] if a > b else headers[2]
                detail = f"「{winner}」多 {abs(a - b):,.2f} 点"
            notes.append(f"{seconds:g} 战斗秒时{detail}。")
        return "".join(notes)

    def tables(self, evidence=None):
        """Show exactly the checked totals for a compact single-target grid."""
        if not self or self.size>60 or self.gap():
            return None
        group = next(group for group in self.families.values() if len(group)==self.size)
        sample,plans,_,_ = next(iter(group.values()))
        if (sample.get("target_kind")!="fixed" or len(sample["targets"])!=1
                or not 1<=len(plans)<=4 or any(len(p["points"])!=1 for p in plans)):
            return None
        headers = ["条件"]
        for p in plans:
            focus = set(p["focus"])
            names = [f'{u["name"]} S{u["skillIndex"]+1}' for u in p["roster"]
                     if u["uid"] in focus and isinstance(u.get("skillIndex"),int)]
            headers.append("全队 "+p["label"] if self.team and not self.both else "、".join(names) or p["label"])
        if len(set(headers))!=len(headers):
            headers = ["条件"]+[p["label"] for p in plans]
        if len(plans)==2:
            headers.append("后者减前者 / 相对变化")
        rows, ids = [], set()
        for cell in self.cells():
            result, _, seconds, values = group[cell]
            if len(values)!=len(plans)*len(self.scopes):
                return None
            ids.add(result.get("battle_result_id"))
            for i, team in enumerate(self.scopes):
                label = _label(cell,self.real)
                if self.both:
                    label += " · 全队" if team else " · 个人"
                numbers = values[i*len(plans):(i+1)*len(plans)]
                row = [label]+[f"{value:,.2f} / {value/seconds:,.2f}" for value in numbers]
                if len(numbers)==2:
                    a,b = numbers
                    relative = f"{(b/a-1)*100:+.2f}%" if a else "基准为零"
                    row.append(f"{b-a:+,.2f} / {relative}")
                rows.append(row)
        stats = next(iter(sample["targets"].values())).get("stats",{})
        controls = [f'{len(sample["seeds"])} 个相同种子']
        if not self.defense:
            controls.append(f'防御 {stats.get("def","未知")}')
        if not self.resistance:
            controls.append(f'法抗 {stats.get("res","未知")}')
        if not self.times:
            controls.append(f'{sample["window_s"]:g} 战斗秒')
        if self.real:
            controls.append(f'{sample["clock"]["speed"]:g} 倍速')
        note = self._time_note(group, headers, evidence)
        note += "各方案列为累计伤害 / 窗口 DPS，按战斗秒计算。" + "，".join(controls) + "。"
        table = _table("observations","固定靶｜累计伤害与窗口 DPS",headers,rows,note)
        return MeasuredTables([table],ids,"各档均按相同出战配置与精确采样时刻核对。")
