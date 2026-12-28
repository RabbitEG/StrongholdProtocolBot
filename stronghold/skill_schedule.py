"""Measure skill activations from the deployed unit, independent of its damage."""
from dataclasses import dataclass
import json
from math import isclose, isfinite
from statistics import fmean
import re

from .battle_standings import MeasuredTables, _table
from .loadout_evidence import Loadouts
from .observation_grid import ObservationGrid


GUIDE = """
技能时序可用 run_battle_experiment 读取同场每个种子的真实开关记录。只看单人时不要填多人的 skill_axis。
问实战开几次、每次起止、总覆盖时先查技能、模组和天赋。有攻击回技、命中回技、随机触发或打断时，
自然回复的缺口只能作参考。对能复现的实际战斗优先直接运行引擎，程序会提供开技记录和截窗统计。
理想靶设 target.kind=fixed，time_s 填战斗秒，单个指定种子填 seed 并设 trials=1。
顶层 boss_round 控制回合，target.leader_threshold 控制靶子等级，两者独立。区分模组、天赋和额外回技的证据。
只报告玩家问的时序，直接引用实测。manual_ready_idle_s 为每场累计就绪等待的样本均值，不能说成某次开技的等待。
手工调整的回复速度、定时开关等引擎不能表达的假设可查资料后用 Python 建模。只问时间就不用列伤害。
"""
_COUNT = re.compile(r"(?:开(?:出|了|启)?|放|释放|启动|发动|开技|开技能)(?:了|出)?(?:多少|几)次|"
                    r"(?:开技|释放|启动|开启|开技能)次数|几次(?:开技|技能|启动|释放)")
_ORDINAL_CAST = re.compile(r"第[一二三四五六七八九十百两\d]+次(?:开技|开大|启动技能|释放技能|技能(?:开启|启动|释放))|"
                           r"(?:开出|开启|放出|释放|赶上)第[一二三四五六七八九十百两\d]+次(?:技能|大招|开技)")
_MULTI = re.compile(r"辅助|至少(?:有)?[一1](?:个|人|位)|并集|重叠|交叠|轮流|同时|队友|与谁|两人|多人|对轴|错开")
_CUSTOM = re.compile(r"纯自然|只(?:按|算|考虑|看)自然|假设|假定|名义|理论|手动指定|按住|先不开|晚开|延后|"
                     r"不计模组|无模组|去掉模组|不带模组|自定义|额外(?:获得|回复)|每秒(?:回复|恢复|回)?\d|"
                     r"技力(?:回复|恢复).{0,6}\d|初始技力.{0,4}\d|只用公式|不要仿真|不(?:跑|用|要)模拟")
_TIME = re.compile(r"每次|逐次|每轮|开关|开几次|技能轴|首开|首次开|覆盖|总时长|合计生效|开技|启动")
_CLIP = re.compile(r"固定靶|训练靶|固定木桩|木桩|实测|实际|种子|持续有敌|连续攻击")
_NUM = r"(\d+(?:\.\d+)?)"


def _fmt(n):
    return f"{n:.3f}".rstrip("0").rstrip(".")


def _nonnegative(v):
    return type(v) in (float, int) and isfinite(v) and v >= 0


def _intervals(sample, window, skill):
    starts, ends = sample["start"], sample["end"]
    if (not all(isinstance(times, list) and all(_nonnegative(t) and t <= window+.001 for t in times)
                and times == sorted(times) for times in (starts, ends))
            or len(ends) not in (len(starts), len(starts)-1)):
        raise ValueError("开关次数或时刻异常")
    periods = []
    for i, start in enumerate(starts):
        cut = i == len(ends)
        stop = window if cut else ends[i]
        # A missing end is a censored interval only for skills with duration.
        duration = skill.get("duration_s")
        if (stop < start or (i and start < periods[-1][1])
                or (cut and (not isinstance(duration,(float,int)) or duration == 0
                             or (duration > 0 and window-start > duration+.1)))):
            raise ValueError("无法确定技能结束时间")
        periods.append((start, stop, cut))
    return periods


@dataclass(frozen=True)
class Schedule:
    tables: MeasuredTables
    observations: list
    metrics: set
    speed: float

    def conflict(self, text):
        """Only check unequivocal claims about one deterministic trace."""
        if len(self.observations) != 1:
            return ""
        intervals, active = self.observations[0]
        for part in re.split(r"[。！？；;\n]|\\n", text.replace("**","")):
            if re.search(r"假设|若|如果|原本|理论|名义|不计|不考虑|不含|原来|仅按|只按|按自然|预计|本来|举例",part):
                continue
            for m in re.finditer(r"(?:共|合计|实际|一共)?(?:开技|开出|释放|启动|开启|发动|开)(?:了|出)?\s*"+_NUM+r"\s*次",part):
                if float(m[1]) != len(intervals):
                    return f"实测开启 {len(intervals)} 次，按开技记录核对次数。"
            for m in re.finditer(r"(?<!首轮)(?<!首个)(?:全窗|全程|实际|总)?覆盖率\s*(?:为|约为|约|是|[:：])?\s*"+_NUM+r"\s*[%％]",part):
                if re.search(r"至少|最低|最高|达到|要想|每轮|首轮|其中|半程|前\d+秒|后\d+秒", part):
                    continue
                measured = self.tables.tables[0]["rows"][0][-1]
                if abs(float(m[1])-float(measured.rstrip("%"))) > .505:
                    return f"实际覆盖率为 {measured}，分母取完整观察窗。"
            for m in re.finditer(r"(?:合计|累计|总共|总|一共)(?:实际)?(?:有效|生效|开启|开技|覆盖|持续)(?:时间|时长)?(?:为|了|约|是|共|约为|[:：])?\s*"
                                 +_NUM+r"\s*(战斗|现实|实际)?秒",part):
                v = active / self.speed if m[2] in ("现实","实际") else active
                if abs(float(m[1])-v) > max(.051,.5*10**(-len(m[1].partition('.')[2]))+.001):
                    return f"窗口内有效时长为 {_fmt(active)} 战斗秒。"
        return ""


class ScheduleRequest:
    def __init__(self, question, operators, skills, objectives, *, loadouts=None):
        self.question = re.sub(r"\s+","",question)
        self.operators = set(operators)
        choices = loadouts if loadouts is not None else Loadouts.parse(question, self.operators)
        self.elite = {actor.name: actor.elite for actor in choices.actors if actor.elite is not None}
        self.skills = {name: set(slots) for name,slots in (skills or {}).items() if name in operators}
        self.count = bool(_COUNT.search(self.question) or (
            "event_count" in objectives and (re.search(r"每次(?:开|启|释)|每轮(?:开|启)|开关时间",self.question)
                                             or _ORDINAL_CAST.search(self.question))
            and not re.search(r"命中|攻击次数|普攻几|触发次数|几发",self.question)))
        self.solo = bool(len(operators)==1 and "union" not in objectives and not _MULTI.search(self.question))
        self.enabled = bool(operators and ("skill_time" in objectives or self.count
                            or (self.solo and "overlap" in objectives)))
        self.required = bool(self.enabled and self.solo and _CLIP.search(self.question)
                             and (self.count or _TIME.search(self.question))
                             and not _CUSTOM.search(self.question))
        self.measured = None
        self.issue = ""
        self.grid = ObservationGrid()
        self.families = {}
        self.ranks = (("NORMAL","BOSS") if re.search(r"普通(?:等级|敌人)?(?:固定)?靶",self.question)
                      and re.search(r"(?:领袖|首领|boss)(?:等级|级)?(?:固定)?靶",self.question,re.I) else ())

    @property
    def multiple_targets(self):
        return bool(self.ranks or self.grid)

    def _cells(self):
        for rank in self.ranks or (None,):
            for t,d,r in self.grid.cells():
                yield rank,t,d,r

    def _label(self, cell):
        rank,t,d,r = cell
        return " · ".join(s for s in (
            {"BOSS":"领袖靶","NORMAL":"普通靶"}.get(rank, ""),
            f"{t:g}{'现实' if self.grid.real else '战斗'}秒" if t else "",
            f"防御{d}" if d is not None else "", f"法抗{r}" if r is not None else "") if s)

    def _merge(self, group):
        """Combine only the requested windows and targets for one controlled roster."""
        schedules = [group[k] for k in self._cells() if k in group]
        if not schedules:
            return None
        rows,details,observations = [],[],[]
        for key in self._cells():
            if key not in group:
                continue
            s = group[key]
            label = self._label(key)
            for dest,table in zip((rows,details),s.tables.tables,strict=True):
                dest.extend([[label+" · "+row[0], *row[1:]] for row in table["rows"]])
            observations.extend(s.observations)
        tables = []
        for i,data in enumerate((rows,details)):
            src = schedules[0].tables.tables[i]
            tables.append(dict(src,rows=data,headers=["条件 · "+src["headers"][0],*src["headers"][1:]],
                               note="覆盖率按各观察窗的战斗秒计算。" if not i else src["note"]))
        notes = dict.fromkeys(s.tables.tables[0]["note"] for s in schedules)
        measured = MeasuredTables(tables,set.union(*(s.tables.experiments for s in schedules))," ".join(notes))
        return Schedule(measured,observations,set.intersection(*(s.metrics for s in schedules)),schedules[0].speed)

    def reminder(self):
        if self.multiple_targets and self.families:
            best = max(self.families.values(),key=len)
            total = self.grid.size * (len(self.ranks) or 1)
            if len(best)<total:
                from itertools import islice
                missing = islice((self._label(cell) for cell in self._cells() if cell not in best),8)
                return f"同条件开关时序已测 {len(best)}/{total} 组，待补" + "、".join(missing)+"。保持阵容、回合和种子一致。"
        return (self.issue or "尚未核对实际开关时刻。请按题设运行 run_battle_experiment，核对模组、命中回技和截窗。"
                if self.required and not self.measured else "")

    def observe(self, result):
        if not self.enabled or not result.get("complete") or result.get("warnings"):
            return None
        try:
            if self.multiple_targets:
                schedule = self._observe_grid(result)
            else:
                schedule = self._read(result)
        except (KeyError, IndexError, AttributeError, TypeError, ValueError, ArithmeticError):
            self.issue = "缺少可核验的完整技能开关记录，检查实际部署、技能编号、种子和观察时长。"
            return None
        if schedule:
            self.measured = schedule
            self.issue = ""
        return schedule

    def _observe_grid(self,result):
        if len(result["targets"]) != 1 or result["target_kind"] != "fixed":
            return None
        target = next(iter(result["targets"].values()))
        stats = dict(target["stats"])
        d = stats.pop("def") if self.grid.defense else None
        r = stats.pop("res") if self.grid.resistance else None
        rank = target["rank"] if self.ranks else None
        rules = dict(result["rules"])
        if self.ranks:
            rules.pop("element_threshold",None)
        clock = result["clock"]
        plans = []
        for plan in result["plans"]:
            key = {k: plan.get(k) for k in ("focus","roster","layers","placements","output_windows_s","warmup_s")}
            key["bonds"]=[x.get("bonds") for x in plan["points"]]
            plans.append(key)
        family = json.dumps([result.get("engine_commit"),result.get("rules_revision"),result["model"],
                             result["seeds"],clock["speed"],clock["fps"],rules,plans,
                             dict(target,stats=stats,rank=None if self.ranks else target["rank"]),
                             None if self.grid.times else result["window_s"]],sort_keys=True,ensure_ascii=False)
        for cell in self._cells():
            if (cell[0],cell[2],cell[3]) != (rank,d,r):
                continue
            t = cell[1]
            window = t * (clock["speed"] if self.grid.real else 1) if t else result["window_s"]
            if window > result["window_s"]+.001:
                continue
            if item := self._read(result,window):
                self.families.setdefault(family,{})[cell] = item
        if self.families:
            return self._merge(max(self.families.values(),key=len))
        return None

    def _read(self, result, window=None):
        window = window or result["window_s"]
        seeds, clock = result["seeds"],result["clock"]
        if not seeds or not _nonnegative(window) or not window or result.get("sweep"):
            return None
        q = self.question
        normal = re.search(r"普通(?:回合|轮)|非(?:领袖|首领|boss)(?:回合|轮)",q,re.I)
        boss = re.search(r"(?<!非)(?:领袖|首领|boss)(?:回合|轮)",q,re.I)
        if bool(normal) != bool(boss) and clock.get("boss_round") != bool(boss):
            self.issue = "题设要求普通回合，设 boss_round=false。" if normal else "题设要求领袖回合，设 boss_round=true。"
            return None
        rows, details, seen, observations = [], [], set(), []
        for plan in result["plans"]:
            roster = [u for u in plan["roster"] if u["name"] in self.operators]
            if not roster or len(plan["points"]) != 1:
                return None
            if self.solo and re.search(r"单人|独自|无队友",q) and len(plan["roster"]) != 1:
                self.issue = "请用单人方案复核，移除其他队员。"
                return None
            for fight in plan["points"][0]["fights"]:
                if fight.get("warnings"):
                    return None
                for unit in roster:
                    slot, name = unit["uid"],unit["name"]
                    combat,panel = fight["units"][slot],fight["panels_first_seed"][slot]
                    if name in self.elite and panel.get("elite") is not self.elite[name]:
                        rank_label = "精锐" if self.elite[name] else "普通"
                        self.issue = f"请核对{name}实测面板，需要{rank_label}形态。"
                        return None
                    skill = panel["skill"]
                    number = skill["number"]
                    if (number != unit["skillIndex"]+1 or combat.get("first_deploy_s") is None
                            or self.skills.get(name) and number not in self.skills[name]
                            or skill.get("activation") == "PASSIVE"):
                        return None
                    if self.solo and re.search(r"无装备|不带装备|不穿装备|空装",q) and unit.get("items"):
                        self.issue = "实测携带了装备，需要空装复测。"
                        return None
                    seen.add((name, number))
                    times = combat.get("skill_times_by_seed")
                    if times is None and len(seeds)==1:
                        times = [combat["times_first_seed"]]
                    if not times or len(times)!=len(seeds) or any(
                            times[0][k] != combat["times_first_seed"][k] for k in ("start","end")):
                        return None
                    starts = [t["start"][0] for t in times if t["start"]]
                    if len(starts) != combat["starts_seen"] or (
                            starts and not isclose(fmean(starts),combat["first_start_s"],abs_tol=.0011)):
                        return None
                    casts = combat.get("skill_stats",{}).get("casts")
                    if casts is not None and not isclose(fmean(len(t["start"]) for t in times),casts,abs_tol=.0011):
                        return None
                    target = result["targets"][fight["target"]]
                    label = name+f" S{number}"
                    if len(result["plans"])>1 and re.sub(r"\s+","",plan["label"])!=name+f"S{number}":
                        label += " · " + plan["label"]
                    if len(result["targets"])>1:
                        label += " · " + (target.get("label") or fight["target"])
                    for seed,t in zip(seeds,times,strict=True):
                        periods = _intervals(t,result["window_s"],skill)
                        if window < result["window_s"]:
                            periods = [(a,min(b,window),cut or b>window) for a,b,cut in periods if a<window]
                        active = sum(b-a for a,b,_ in periods)
                        observations.append((periods,active))
                        events = [f"{_fmt(a)}–{_fmt(b)}"+("（截窗）" if cut else "") for a,b,cut in periods]
                        label_seed = f"{label} · {seed}" if len(seeds)>1 else label
                        rows.append([label_seed,str(len(periods)),_fmt(active),f"{active/window:.2%}"])
                        for i in range(0,max(1,len(periods)),6):
                            segment = "、".join(events[i:i+6]) or "未开技"
                            if i==0 and periods and t.get("opening_extra_sp"):
                                segment += f"。首开前额外到账 {_fmt(sum(t['opening_extra_sp'].values()))} 技力"
                            details.append([label_seed,segment])
        if (not rows or len(details)>256 or {n for n,_ in seen} != self.operators
                or any((n,s) not in seen for n in self.skills for s in self.skills[n])):
            return None
        metrics = {"skill_time"}
        if self.count:
            metrics.add("event_count")
        if self.solo:
            metrics.add("overlap")
        kind = "领袖轮" if clock["boss_round"] else "普通轮"
        seed_label = f"种子 {seeds[0]}" if len(seeds)==1 else f"{len(seeds)} 个种子，分别列出"
        if result.get("target_kind")=="fixed":
            kind += "，" + {"BOSS":"领袖靶","NORMAL":"普通靶"}.get(target.get("rank"),"固定靶")
        info = f'{kind}，{window:g} 战斗秒，约 {window/clock["speed"]:g} 现实秒，每战斗秒 {clock["fps"]} 帧，{clock["speed"]:g} 倍速。{seed_label}。'
        heading = "干员 / 种子" if len(seeds)>1 else "干员"
        tables = [_table("skill-uptime","技能覆盖", [heading,"开启次数","生效秒数","覆盖率"], rows, info),
                  _table("skill-events","每次开关时间", [heading,"开启至结束（战斗秒）"], details,
                         "截窗表示结束时仍在生效，只计观察窗以内的时间。")]
        if len(rows)==1:
            info = f"{rows[0][0]} 开启 {rows[0][1]} 次，累计生效 {rows[0][2]} 战斗秒，覆盖率 {rows[0][3]}。"+info
        return Schedule(MeasuredTables(tables,{result.get("battle_result_id")},info), observations, metrics, clock["speed"])
