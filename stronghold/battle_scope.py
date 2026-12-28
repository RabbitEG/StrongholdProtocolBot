"""Check explicit covenant grids against measurements from the installed game version."""

import hashlib
import itertools
import json
import re
from dataclasses import dataclass, field
from math import isfinite, prod
from pathlib import Path

from .battle_conditions import BattleConditions, bond_switch
from .battle_shares import SHARE_QUERY as _TEAM_SHARE
from .layer_comparison import LayerComparison, comparison, reversed_comparison
from .covenants import ACTIVATION_COUNTS
from .question_edits import battle_experiments, layer_delta, layer_replacement, normalized_layer_turns


def layer_ranges(text, aliases):
    """Recognize explicit layer ranges, never a threshold on damage itself."""
    token = '(?:' + '|'.join(map(re.escape, sorted(aliases, key=len, reverse=True))) + ')'
    n = r'\d{1,5}'
    relation = r'(?:至少|不少于|最少|超过|大于|高于|多于|低于|少于|不到|至多|不超过|最多)'
    tail = r'(?:及以上|及以下|或以上|或以下|以上|以下|以内|以外)'
    patterns = (
        rf'(?P<bond>{token})(?:的)?(?:层数)?(?:为|改为|改成|调整为|取|是)?(?:{relation}\s*{n}层|{n}层\s*{tail}|{n}层?\s*(?:到|至|~|～|-)\s*{n}层)',
        rf'(?P<bond>{token})(?:的)?层数(?:为|改为|改成|调整为|取|是)?{relation}\s*{n}(?!\d)',
        rf'{n}层\s*{tail}(?:的)?(?P<bond>{token})',
        rf'{n}层?\s*(?:到|至|~|～|-)\s*{n}层(?:的)?(?P<bond>{token})',
    )
    found = []
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            found.append((match.start(), match.end(), aliases[match['bond']], match.group()))
    return sorted(found)


def activation_matches(row, requested, thresholds):
    """An extra member is fine until it changes the active tier."""
    count = row.get("count", 0)
    return row.get("active") is not False and count >= requested and not any(
        requested < step <= count for step in thresholds)


@dataclass
class BattleScope:
    names: dict
    cells: dict = field(default_factory=dict)
    subjects: tuple = ()
    counts: dict = field(default_factory=dict)
    witnesses: dict = field(default_factory=dict)
    impossible: list = field(default_factory=list)
    min_seeds: int = 1
    required_skills: dict = field(default_factory=dict)
    sampled: set = field(default_factory=set)
    roster_limit: int = 0
    scan_bond: str = ""
    layer_pair: LayerComparison | None = None
    same_team: bool = False
    skill_grid: bool = False
    conditions: BattleConditions = field(default_factory=BattleConditions)
    failed: dict = field(default_factory=dict)
    grid_axes: dict = field(default_factory=dict)
    activations: dict = field(default_factory=dict)
    thresholds: dict = field(default_factory=dict)
    alternative_axes: bool = False
    unresolved: list = field(default_factory=list)
    range_axes: dict = field(default_factory=dict)
    range_endpoints: dict = field(default_factory=dict)
    range_observed: dict = field(default_factory=dict)
    equal_secondary: bool = False
    ranking_rosters: dict = field(default_factory=dict)
    ranking_observed: dict = field(default_factory=dict)
    ranking_secondary_size: int = 0

    individuals: tuple = ()
    observed: dict = field(default_factory=dict)

    @property
    def range_unresolved(self):
        if not self.range_axes:
            return []
        # Require comparable observations at three distinct in-range points
        # per open axis, with every requested discrete cell present.
        required = set(self.cells) or {""}
        for groups in self.range_observed.values():
            if self.grid_axes:
                required = {label for label, _ in groups}
                if len(required) != prod(len(values) for values in self.grid_axes.values()):
                    continue
            by_cell = {label: set() for label in required}
            for (label, values), tests in groups.items():
                if label in by_cell and len(tests) == (self.required_test_count or 1):
                    by_cell[label].add(values)
            common = set.intersection(*(by_cell[label] for label in required)) if required else set()
            axes = [set(row[i] for row in common) for i in range(len(self.range_axes))]
            keys = list(self.range_axes)
            if all(len(values) >= (min(3, self.range_axes[key][1] - self.range_axes[key][0] + 1)
                                   if None not in self.range_axes[key] else 3)
                   and set(self.range_endpoints.get(key, ())) <= values
                   for key, values in zip(keys, axes)) and len(common) == prod(map(len, axes)):
                return []
        return ["层数范围缺少可比的代表点或指定端点；结果只覆盖实际测试范围"]

    @property
    def individual_tests(self):
        return {(name, skill) for name in self.individuals for skill in self.required_skills.get(name, ()) or (None,)}

    @property
    def required_test_count(self):
        # Each observed tuple below is checked against its axes. Count unique
        # tuples rather than allocating an exponential set of all possibilities.
        if self.same_team and self.skill_grid:
            return prod(len(set(self.required_skills.get(name, ()))) or 1 for name in self.individuals)
        return len(self.individual_tests)

    @property
    def individual_comparison_complete(self):
        return self.required_test_count >= 2 and bool(self.sampled) and not self.pending()

    def measured_together(self, result):
        """Report simultaneous personal observations independently of the number of plans."""
        if len(self.individuals) < 2 or not result.get("plans") or not result.get("targets"):
            return False
        for plan in result["plans"]:
            slots = {u["name"]: u["uid"] for u in plan["roster"] if u["uid"] in plan["focus"]}
            if not plan.get("points") or not set(self.individuals).issubset(slots):
                return False
            for point in plan["points"]:
                if not point.get("complete") or {f["target"] for f in point.get("fights", ())} != set(result["targets"]):
                    return False
                for fight in point["fights"]:
                    for actor in self.individuals:
                        unit = fight.get("units",{}).get(slots[actor],{})
                        value = unit.get(result["metric"])
                        if fight.get("warnings") or unit.get("first_deploy_s") is None or type(value) not in (int,float) or not isfinite(value):
                            return False
        return True

    def discrete_levels_only(self, question):
        """Explicit level cells already check coverage for a finite comparison."""
        if self.scan_bond or not (self.grid_axes or len(self.cells) > 1 and all(self.cells.values())):
            return False
        return bool(re.search(r"(?:只|仅)(?:需|要)?(?:比|看|算|测|比较)(?:这|上述|给定)?[二两三四五六七八九十几\d]+档|"
                              r"(?:不用|不必|无需|不需要)(?:找|求|算)?(?:连续|精确)?(?:交点|临界点|反超点)|"
                              r"逐档|每档|各档|首次[^，。；]{0,14}档位|哪一?档", question)
                    and not re.search(r"(?:多少|几)层|最少|最低|从哪(?!一?档)|刚好|阈值|曲线|函数关系|"
                                      r"交点|临界点|反超点|逐层|每一?层|连续扫描|精确(?:追平|反超)|"
                                      r"(?:从|到|在)第?几|(?:追平|反超|打平)(?:的)?层数",
                                      re.sub(r"(?:不用|不必|无需|不需要)(?:找|求|算)?(?:连续|精确)?(?:交点|临界点|反超点)", "", question)))

    def brief(self):
        return {
            "需实测": {label: {self.names[k]: v for k, v in cell.items()} for label, cell in self.cells.items()},
            "同场比较干员": self.subjects, "每个条件最少种子": self.min_seeds,
            **({"逐格核对的输出位": {name: self.required_skills.get(name) or "按实测技能" for name in self.individuals},
                "归因要求": ("同队逐人核对实测技能、伤害及同场分母，focus 可仅列主力。" if self.same_team
                      else "按 focus 与部署面板核对；单独比较可在同目标、同窗口内分批。")} if self.individuals else {}),
            **({"固定档位": {self.names[k]: v for k, v in self.activations.items()}} if self.activations else {}),
            **({"逐轴层数": {self.names[k]: v for k, v in self.grid_axes.items()}} if self.grid_axes else {}),
            **({"层数范围": {self.names[k]: v for k, v in self.range_axes.items()},
                "范围验收": "有限区间需测两端及中间代表点；开放区间至少三个不同点，窄区间按实际可取层数；其他条件一致，仅报告实测范围"} if self.range_axes else {}),
            **({"无法自动验收": self.unresolved} if self.unresolved else {}),
            **({"无转职出战人数上限": self.roster_limit,
                "代表激活人数": {self.names[k]: n for k, n in self.counts.items()},
                "可行阵容示例": self.witnesses, "这些条件下不可行": self.impossible} if self.roster_limit else {}),
        }

    def observe(self, result):
        scan_id = (result.get("sweep") or {}).get("id")
        if (not result.get("complete") or len(set(result.get("seeds", ()))) < self.min_seeds
                or self.scan_bond and self.scan_bond != scan_id):
            return
        targets = hashlib.sha256(json.dumps(result.get("targets"), sort_keys=True).encode()).digest()
        requirements = self.required_test_count
        contributed = False

        def activated_as_requested(bonds, k, n):
            return activation_matches(bonds.get(k, {}), n, self.thresholds.get(k, ()))

        cell_axes = set()
        if self.alternative_axes:
            cell_axes = set().union(*(set(cell) for cell in self.cells.values()))
        if len(self.cells) > 1 and not self.witnesses and not self.equal_secondary:
            keys = [set(cell) for cell in self.cells.values()]
            if keys and keys[0] and all(k == keys[0] for k in keys):
                cell_axes = keys[0]
        comparison_axes = (set(self.grid_axes) or cell_axes) | set(self.range_axes)
        for plan in result["plans"]:
            roster = {unit["name"]: unit for unit in plan["roster"]}
            if any(name not in roster for name in self.subjects):
                continue
            supports = set(self.subjects) - set(self.individuals)
            if any(self.required_skills.get(name)
                   and roster[name].get("skillIndex") not in {n - 1 for n in self.required_skills[name]}
                   for name in supports):
                continue
            credited = {roster[name]["uid"] for name in self.subjects}
            family = (targets, tuple(sorted(result.get("seeds", ()))), result.get("engine_commit"),
                      result.get("rules_revision"), result.get("model"), result.get("clock", {}).get("fps"),
                      json.dumps(result.get("rules"), sort_keys=True), result.get("target_kind"), result.get("metric"), result.get("window_s"),
                      result.get("stage"), result.get("lock_layers"), plan.get("effective_output_s"),
                      plan.get("warmup_s"), tuple(map(tuple, plan.get("output_windows_s") or ())))
            if self.same_team:
                # A shared denominator is only comparable across cells of
                # the same team, including supports, gear and placement.
                # Requested skill axes are compared separately below.
                lineup = []
                for unit in plan["roster"]:
                    ignored = {"uid"}
                    if len(self.required_skills.get(unit["name"], ())) > 1:
                        ignored.add("skillIndex")
                    lineup.append(json.dumps({k:v for k,v in unit.items() if k not in ignored},
                                             ensure_ascii=False, sort_keys=True))
                family += (tuple(sorted(lineup)),)
            if self.equal_secondary:
                # Cross-main rankings must use the same secondary covenant
                # setting. Main layers vary by design and are tracked by cell.
                main_names = {self.names[k] for k in self.counts}
                family += (tuple(sorted((key, value) for key, value in plan.get("layers", {}).items()
                                        if key not in self.counts and key not in main_names and value > 0)),)
            eligible = []
            for point in plan["points"]:
                fights, bonds = point["fights"], point["bonds"]
                if (not fights or not point.get("complete", True) or not self.conditions.matches(plan, point)
                    or not self.alternative_axes and any(
                        not activated_as_requested(bonds, k, n) for k, n in self.activations.items())
                    or any(f["units"].get(slot, {}).get("first_deploy_s") is None for slot in credited for f in fights)
                    or any(
                        (f.get("panels_first_seed", {}).get(roster[name]["uid"], {}).get("skill") or {}).get("number")
                        not in self.required_skills[name]
                        for name in supports if self.required_skills.get(name) for f in fights
                    )):
                    eligible.append(set())
                    continue
                tests = set()
                for unit in plan["roster"]:
                    name, slot = unit["name"], unit["uid"]
                    if name not in self.individuals or (not self.same_team and slot not in plan["focus"]):
                        continue
                    skill = unit.get("skillIndex")
                    if type(skill) is not int:
                        continue
                    number = skill + 1
                    wanted = self.required_skills.get(name, ())
                    if wanted and number not in wanted:
                        continue
                    if all(f["units"].get(slot, {}).get("first_deploy_s") is not None
                           and isinstance(f["units"][slot].get(result["metric"]), (int, float))
                           and (f.get("panels_first_seed", {}).get(slot, {}).get("skill") or {}).get("number") == number
                           for f in fights):
                        tests.add((name, number if wanted else None))
                if self.same_team:
                    # Every contributor is measured in the same fight even
                    # when the displayed subtotal focuses on only one slot.
                    if {name for name, _ in tests} != set(self.individuals) or not all(
                        ((f.get("team") or {}).get(result["metric"]) or 0) > 0 for f in fights
                    ):
                        tests.clear()
                    if tests and self.skill_grid:
                        tests = {tuple(sorted(tests))} if len(tests) == len(self.individuals) else set()
                eligible.append(tests if requirements else {None})

            def record(label, tests, point=None):
                nonlocal contributed
                if tests:
                    group = family
                    if point is not None and comparison_axes:
                        extras = tuple(sorted(
                            (key, value.get("count", 0), value.get("layers", 0))
                            for key, value in point["bonds"].items()
                            if key not in comparison_axes and value.get("active") is not False
                            and (value.get("count", 0) or value.get("layers", 0))
                        ))
                        group += (extras,)
                    self.observed.setdefault(group, {}).setdefault(label, set()).update(tests)
                    contributed = True

            if self.range_axes:
                for point, tests in zip(plan["points"], eligible):
                    if not tests:
                        continue
                    values = tuple(point["bonds"].get(k, {}).get("layers") for k in self.range_axes)
                    if not all(type(v) is int and (lo is None or v >= lo) and (hi is None or v <= hi)
                               for v, (lo, hi) in zip(values, self.range_axes.values())):
                        continue
                    group = family + (tuple(sorted(
                        (key, value.get("count", 0), value.get("layers", 0))
                        for key, value in point["bonds"].items()
                        if key not in comparison_axes and value.get("active") is not False
                        and (value.get("count", 0) or value.get("layers", 0)))),)
                    if self.grid_axes:
                        grid_values = {k: point["bonds"].get(k, {}).get("layers") for k in self.grid_axes}
                        candidates = [("、".join(f"{self.names[k]}{n}层" for k, n in grid_values.items()), grid_values)] if all(
                            value in self.grid_axes[k] for k, value in grid_values.items()) else []
                    else:
                        candidates = self.cells.items() if self.cells else [("", {})]
                    for label, cell in candidates:
                        if all(point["bonds"].get(k, {}).get("layers", 0) == v for k, v in cell.items()):
                            self.range_observed.setdefault(group, {}).setdefault((label, values), set()).update(tests)
                            contributed = True

            for point, tests in zip(plan["points"], eligible) if self.grid_axes else ():
                values = {k: point["bonds"].get(k, {}).get("layers", 0) for k in self.grid_axes}
                if all(value in self.grid_axes[k] for k, value in values.items()):
                    record("、".join(f"{self.names[k]}{n}层" for k, n in values.items()), tests, point)
            for label, cell in self.cells.items():
                matches = [(point, tests) for point, tests in zip(plan["points"], eligible)
                          if all(point["bonds"].get(k, {}).get("layers", 0) == v for k, v in cell.items())
                          and all(activated_as_requested(point["bonds"], k, n) for k, n in self.activations.items()
                                  if self.alternative_axes and k in cell)
                          and all(point["bonds"].get(k, {}).get("count", 0) >= n for k, n in self.counts.items()
                                  if cell.get(k, 0) > 0)]
                groups = [tests for _, tests in matches]
                if groups and (scan_id in cell or scan_id is None and comparison_axes or len(groups) == len(eligible)):
                    if comparison_axes:
                        for point, tests in matches:
                            record(label, tests, point)
                    else:
                        record(label, set.intersection(*groups))
                    if self.equal_secondary and all(groups):
                        focused_names = {unit["name"] for unit in plan["roster"] if unit["uid"] in plan["focus"]}
                        self.ranking_observed.setdefault(family, {}).setdefault(label, set()).update(focused_names)
        # Select a comparable set. Measurements on different targets/windows cannot fill each other's holes.
        self.sampled = max(({label for label, tests in cells.items() if len(tests) == (requirements or 1)}
                            for cells in self.observed.values()), key=len, default=set())
        if self.ranking_rosters and any(
            (not self.ranking_secondary_size or len(family[-1]) == self.ranking_secondary_size)
            and all(names and names <= cells.get(label, set()) for label, names in self.ranking_rosters.items())
            for family, cells in self.ranking_observed.items()
        ):
            self.unresolved.clear()
        for label in self.sampled:
            self.failed.pop(label, None)
        return contributed

    def rejected(self, arguments, result):
        """Attribute an identified failed input to its cell without ruling out other rosters."""
        if not self.cells:
            return
        reasons = {row["plan"]: row["reason"] for row in result.get("rejected_plans", ())}
        keys = {name: key for key, name in self.names.items()}
        for plan in arguments.get("plans", ()) if isinstance(arguments, dict) else ():
            if not isinstance(plan, dict) or plan.get("label") not in reasons:
                continue
            layers = plan.get("layers")
            if not isinstance(layers, dict):
                continue
            submitted = {keys.get(key, key): value for key, value in layers.items()}
            for label in self.pending():
                if label not in self.cells:
                    continue
                if all(submitted.get(key, 0) == value for key, value in self.cells[label].items()):
                    self.failed[label] = reasons[plan["label"]]

    def pending(self):
        if self.grid_axes:
            count = prod(len(v) for v in self.grid_axes.values()) - len(self.sampled)
            return ([f"尚有 {count} 个层数组合"] if count else []) + self.unresolved + self.range_unresolved
        return [label for label in self.cells if label not in self.sampled] + self.unresolved + self.range_unresolved

def _party_witnesses(operators, forced, bond_ids, counts, cap):
    """Keep the shortest no-conversion roster for each attainable vector of bond counts."""
    target = tuple(counts[k] for k in bond_ids)
    start = tuple(min(n, sum(k in operators[name] for name in forced)) for k, n in zip(bond_ids, target))
    states = {start: tuple(forced)} if len(forced) <= cap else {}
    for name, member in operators.items():
        if name in forced or not member.intersection(bond_ids):
            continue
        gains = tuple(k in member for k in bond_ids)
        for state, team in list(states.items()):
            if len(team) >= cap:
                continue
            after = tuple(min(n, v + gain) for n, v, gain in zip(target, state, gains))
            if after not in states or len(states[after]) > len(team) + 1:
                states[after] = (*team, name)
    return sorted(states.items(), key=lambda pair: len(pair[1]))


def _effective_rosters(roster, forced, bond_ids, counts, cap, bonds, harmony):
    """Match computeBonds on distinct, itemless board members, including 调和's core count bonus."""
    emitters = [name for name, member in roster.items() if harmony in member]
    ordinary = {name: member for name, member in roster.items() if name not in emitters}
    states = [] if set(forced).intersection(emitters) else _party_witnesses(ordinary, forced, bond_ids, counts, cap)
    # The pinned roster has a one-member 调和 threshold. Each represented core then gains exactly one member.
    for emitter in emitters:
        required = tuple(dict.fromkeys((*forced, emitter)))
        needed = {k: max(1, counts[k] - int(bonds[k]["isCore"])) for k in bond_ids}
        for raw, party in _party_witnesses(roster, required, bond_ids, needed, cap):
            effective = tuple(min(counts[k], n + 1) if n and bonds[k]["isCore"] else n
                              for k, n in zip(bond_ids, raw))
            states.append((effective, party))
    return states


def ordered_references(question, operators):
    """Resolve explicit lineup order without changing the full roster or team denominator."""
    listing = re.search(r"(?:阵容|名单|出场|队员|队伍)(?:按顺序|依次|顺序)(?:是|为|如下)?[：:\s]*([^。；;!?？]+)", question)
    if not listing or re.search(r"排行|排名|名次|最高|最低|从高到低|按(?:伤害|输出|dps)排", question, re.I):
        return ()
    ref = re.search(r"前\s*([两二三四五六七八2-8])\s*(?:个人|人|位|名干员)", question[listing.end():])
    if not ref or not operators:
        return ()
    count = int(ref[1]) if ref[1].isdigit() else "零一二三四五六七八".index(ref[1].replace("两", "二"))
    tokens = "|".join(map(re.escape, sorted(operators, key=len, reverse=True)))
    members = re.findall(tokens, listing[1])
    if len(members) < count or any(name in question[listing.end():] for name in members[count:]):
        return ()
    return tuple(members[:count])


def compared_lineup_subjects(question, operators):
    """Identify explicit subjects after a named same-team lineup, only when unambiguous."""
    if len(operators) < 3:
        return ()
    names = sorted(operators, key=len, reverse=True)
    full = {name.lower(): name for name in names}
    tokens = "|".join(map(re.escape, sorted(full, key=len, reverse=True)))
    actor = r"(?:" + tokens + r")(?:\s*s[123](?:[/、]s?[123])*)?"
    lineup = re.search(rf"(?P<team>{actor}(?:\s*(?:、|,|，|和|与|及)\s*{actor}){{2,}})\s*同队", question.lower())
    if not lineup:
        return ()
    members = set(re.findall(tokens, lineup["team"]))
    references = dict(full)
    # One-character shorthand is accepted only if it maps to one known
    # operator across the entire supplied candidate set.
    for char in set("".join(full)):
        candidates = {original for lower, original in full.items() if char in lower}
        if len(candidates) == 1 and char not in "和与及的都每各人名位为是比":
            references.setdefault(char, next(iter(candidates)))
    token = "(?:" + "|".join(map(re.escape, sorted(references, key=len, reverse=True))) + ")"
    tail = question.lower()[lineup.end():]
    comparison = re.search(
        rf"(?P<left>{token})(?:同时|分别)?(?:超过|反超|高于|领先于?|追平)"
        rf"(?P<right>{token}(?:(?:和|与|及|、){token})*)",
        tail,
    )
    if not comparison:
        return ()
    found = [references[value] for value in re.findall(token, comparison["left"] + comparison["right"])]
    if len(found) < 2 or not all(name.lower() in members for name in found):
        return ()
    if (any(name not in found and name.lower() in tail for name in names)
            or re.search(r"(?:全队|队伍|阵容|干员).{0,8}(?:每人|所有人|逐人)|"
                         r"(?:每人|所有人|全员|全部干员).{0,8}(?:伤害|占比|输出)", tail)):
        return ()
    return tuple(dict.fromkeys(found))


def _damage_subjects(question, operators):
    shares = _TEAM_SHARE.search(question)
    if not shares and not re.search(r"伤害|dps|输出|能打多少|打多少|反超|追平|超过同队|追上同队", question):
        return ()
    if not shares and re.search(r"(?:全队|整队|队伍|团队)(?:总|的总?|合计)?(?:伤害|输出|dps)", question):
        return ()
    names = []
    for name in operators:
        if name.lower() not in question:
            continue
        token = re.escape(name.lower()) + r"(?:\s*s\d(?:[/、]s?\d)*)?"
        if (re.search(r"(?:不用|不带|排除|不上|不考虑|移除|换下|辅助位|不计)\s*" + token, question)
                or re.search(r"(?:有|在|带上|带着)\s*" + token + r"(?:在场|时|的加持下)", question)
                or re.search(token + r"\s*(?:的?(?:辅助|拐|增益|鼓舞)(?:下|时|后|给)?|作为辅助)", question)):
            continue
        names.append(name)
    # In “A 和 B 谁更能拐 C”, C is the output recipient and A/B are alternative supports.
    buff = re.search(r"(?:谁|哪个|哪位)(?:更能|更适合|来)?(?:拐|辅助)\s*([^，。；？?]+)", question)
    if buff:
        return tuple(name for name in names if name.lower() in buff[1])
    # Exclude an unambiguous teammate list only when an output subject remains.
    # Keep anyone also named outside the list, including requested teammates.
    if len(names) > 1 and not shares:
        unit = r"(?:" + "|".join(re.escape(n.lower()) for n in sorted(names, key=len, reverse=True)) + r")(?:\s*s[123])?"
        without_team = re.sub(rf"(?:其余|其他)?队友(?:为|是|用|带)?[：:\s]*{unit}"
                              rf"(?:\s*(?:、|和|与|及|/|，|,)\s*{unit})*(?=\s*[,，。；;？?]|$)", "", question)
        subjects = [name for name in names if name.lower() in without_team]
        if subjects:
            names = subjects
    return tuple(sorted(names))


def _followup_axes(turns, aliases, token):
    """Apply explicit axis edits in conversational order, keeping other axes."""
    number = r"\d{1,4}"
    separator = r"(?:[/、,，]|和|与|及|还是|或者|或)"
    values = number + r"(?:层?" + separator + number + r")+"
    many = (
        rf"(?P<bond>{token})\s*(?:层数)?(?:分别|依次|各)?(?P<action>再测|补测|追加|新增|再算|再看|取|为|试|测|设为|测试|按|改为|改成|换成)?\s*[:：]?\s*(?P<values>{values})\s*层",
        rf"(?<![\d/、,，])(?P<values>{values})\s*层\s*(?P<bond>{token})",
    )
    single = (
        rf"(?P<bond>{token})\s*(?:层数)?(?P<action>再测|补测|追加|新增|再算|再看|为|按|取|固定在|固定|设为|叠到|改为|改成|调整为|调整到|换成|调到|只算|只测)?\s*(?P<value>{number})\s*层",
        rf"(?<![\d/、,，])(?P<value>{number})\s*层\s*(?P<bond>{token})",
    )
    axes, spans, ranges = {}, {}, {}
    offset=0
    for turn in turns:
        text=turn.lower().replace('／','/')
        delta = layer_delta(text)
        if delta:
            key = aliases.get(delta.name)
            levels = axes.get(key, ())
            if delta.amount != 0 and key is not None:
                level = delta.apply(levels[0] if len(levels) == 1 else None)
                if level is None:
                    axes.pop(key, None)
                    spans.pop(key, None)
                    ranges.pop(key, None)
                else:
                    axes[key] = (level,)
            offset += len(text) + 1
            continue
        matches=[]
        if offset:
            cancel = (
                rf"(?:取消|忽略|不限制|不限定|不指定|不再限制)(?:原先|之前|原来)?(?P<bond>{token})(?:的)?层数",
                rf"(?P<bond>{token})(?:的)?层数?(?:改为|改成|设为)?(?:不限|不限制|不限定|不指定|任意|取消|忽略)",
            )
            for pattern in cancel:
                for m in re.finditer(pattern,text):
                    key=aliases[m['bond']]
                    axes.pop(key,None);spans.pop(key,None);ranges.pop(key,None)
        range_matches = layer_ranges(text, aliases)
        for pattern in many:
            for m in re.finditer(pattern,text):
                if any(start <= m.start() < end for start, end, _, _ in range_matches):
                    continue
                matches.append((m.start(),m.end(),aliases[m['bond']],
                                tuple(dict.fromkeys(map(int,re.findall(number,m['values'])))),
                                m.groupdict().get('action')))
        multi_spans=[(start,end) for start,end,_,_,_ in matches]
        for pattern in single:
            for m in re.finditer(pattern,text):
                if any(start <= m.start() < end for start, end, _, _ in range_matches):
                    continue
                if any(start<=m.start()<end for start,end in multi_spans):
                    continue
                before=text[max(0,m.start()-8):m.start()]
                after=text[m.end():m.end()+8]
                if re.search(r'不(?:再)?(?:算|测|看|考虑|取|用)|无需|跳过|排除|不要',before):
                    key=aliases[m['bond']]
                    if offset and key in axes:
                        axes[key]=tuple(n for n in axes[key] if n!=int(m['value']))
                        if not axes[key]:
                            axes.pop(key);spans.pop(key,None)
                    continue
                if re.search(r'至少|超过|不到|少于|多于|从|每|增加|额外再叠',before) or re.match(
                    r'以上|以下|以后|之后|以内|还是|或者|与不|和不|[~～至到-]\d',after):
                    if offset and re.match(r'以上|以下|以后|之后|以内|还是|或者|[~～至到-]\d',after):
                        key=aliases[m['bond']]
                        axes.pop(key,None);spans.pop(key,None)
                    continue
                matches.append((m.start(),m.end(),aliases[m['bond']],(int(m['value']),),
                                m.groupdict().get('action')))
        candidate_axes = set(axes) | set(ranges)
        if offset and len(candidate_axes)==1:
            for m in re.finditer(rf'(?P<action>只算|只测|只看|仅算|仅测|再测|再算|再看|补测|追加|新增)\s*(?P<value>{number})层(?!{token})',text):
                if not any(start<=m.start()<end for start,end in multi_spans):
                    matches.append((m.start(),m.end(),next(iter(candidate_axes)),(int(m['value']),),m['action']))
        events = [(start,end,key,levels,action,False) for start,end,key,levels,action in matches]
        events += [(start,end,key,label,None,True) for start,end,key,label in range_matches]
        for start,end,key,levels,action,is_range in sorted(events,key=lambda row:(row[0],row[1])):
            if is_range:
                axes.pop(key,None); spans.pop(key,None); ranges[key]=levels
                continue
            before=text[max(0,start-10):start]
            append=bool(action in ('再测','补测','追加','新增','再算','再看') or
                        re.search(r'(?:另外|额外|再|也|还|增加|加上|补测|新增|追加|补上|一并)(?:算|看|测|试|比较|测试)?$',before))
            if append and key in axes:
                axes[key]=tuple(dict.fromkeys((*axes[key],*levels)))
            elif append and key in ranges:
                # An extra sample does not replace the requested range.
                continue
            else:
                axes[key]=levels
                ranges.pop(key,None)
            spans[key]=(offset+start,offset+end)
        offset+=len(text)+1
    return axes,spans,ranges


_PLAYER_BONDS = {**{n[0]: n for n in ACTIVATION_COUNTS if n[0] in "叙维谢炎乌阿莱"},
                 **{n: n for n in ACTIVATION_COUNTS}}
_PLAYER_TOKEN = "(?:" + "|".join(sorted(_PLAYER_BONDS, key=len, reverse=True)) + ")"


def player_layer_axes(turns):
    """Only the points written by players. No model defaults, draft answers or engine state."""
    return _followup_axes(turns, _PLAYER_BONDS, _PLAYER_TOKEN)[0]


def layer_turns(question, previous=(), *, secondary=()):
    current = battle_experiments(question, previous)[-1]
    return resolve_layers(current.turns, secondary=secondary)


def resolve_layers(turns, *, secondary=()):
    resolved = []
    for text in normalized_layer_turns(turns, secondary=secondary):
        change = layer_replacement(text) if resolved else None
        if change:
            # A retained point may be a separate group member's running task.
            # Preserve this task's own list without adding the other task to it.
            old = player_layer_axes(resolved).get(change.name, ())
            updated = (tuple(change.new if n == change.old else n for n in old)
                       if change.old in old else (change.new,))
            text = change.name + "改成" + "/".join(map(str, dict.fromkeys(updated))) + "层"
        resolved.append(text)
    return resolved


def requested_battle_scope(question, engine_root, operators, skills=None, *, previous=()):
    """Derive only explicitly listed axes. Let the model choose other experimental conditions."""
    *previous, question = layer_turns(question, previous)
    previous = tuple(previous)
    # An explicit no-bonds control clears old layer scans, but keep the
    # separate gear, skill and fixed-target requirements in their own scopes.
    for index in range(len(previous), -1, -1):
        turn = question if index == len(previous) else previous[index]
        if bond_switch(re.sub(r"\s+", "", turn))[0]:
            previous = previous[index:]
            break
    turns=(*previous,question) if previous else (question,)
    q = ' '.join(turns).lower().replace("／", "/")
    combination = re.search(r"互相组合|所有组合|全部组合|任意组合|两两组合", q)
    all_core = re.search(r"(?:所有|全部|每(?:个|种)|各(?:个|种)?)\s*(?:大|主)盟约", q)
    multi = r"\d{1,3}(?:\s*[/、,，]\s*\d{1,3})+"
    individuals = _damage_subjects(q, operators)
    joint = re.search(r"同队(?:输出|伤害)?(?:对比|比较)|(?:超过|追上|追平|反超)同队", q)
    same_field = (re.search(r"同队|同一(?:个)?(?:队伍|阵容)|同阵容", q)
                  and re.search(r"(?:同场|同一场).{0,8}(?:个人|各自|逐人|分别|伤害|输出)|"
                                r"(?:个人|各自|逐人|分别).{0,8}(?:同场|同一场)", q))
    shares = bool((_TEAM_SHARE.search(q) or joint or same_field) and len(individuals) > 1)
    pair = comparison(question, operators) or reversed_comparison(question, operators, previous)
    if not engine_root:
        return BattleScope({}, layer_pair=pair)
    path = Path(engine_root) / "data/versions/act3autochess-v3_1_1"
    needs_grid = combination or shares or all_core or re.search(multi, q) or (
        previous and "层" in q and re.search(r"(?:再测|追加|补测|再算|新增|再看|另外|也测|再试).{0,12}\d+\s*层", q)
    )
    symbolic = re.search(r"函数|变量|拟合|曲面|关系式|[xyz]\s*[,，、和与]\s*[xyz]", q)
    if not needs_grid and (("层" not in q and not symbolic and not pair) or not (path / "bonds.json").is_file()):
        return BattleScope({}, individuals=individuals, layer_pair=pair)
    bonds = json.loads((path / "bonds.json").read_text())
    thresholds = {k: b.get("thresholds", []) for k, b in bonds.items()}
    names = {k: b["name"] for k, b in bonds.items()}
    aliases = {name[0]: k for k, name in names.items()}
    aliases.update({name: k for k, name in names.items()})
    token = "(?:" + "|".join(map(re.escape, sorted(aliases, key=len, reverse=True))) + ")"
    if pair:
        # A newly specified two-sided experiment supersedes historical layer axes.
        single = re.search(r"单种子|只.{0,3}(?:一个|1个)种子", q)
        return BattleScope(names, thresholds=thresholds, individuals=tuple(pair.fixed), layer_pair=pair,
                           scan_bond=aliases.get(pair.axis, ""), min_seeds=1 if single else 2)
    followed_axes = _followup_axes(turns, aliases, token) if previous else None
    ranges = followed_axes[2] if followed_axes else {key: label for _, _, key, label in layer_ranges(question.lower(), aliases)}
    if not needs_grid and not ranges:
        return BattleScope(names, thresholds=thresholds, individuals=individuals)
    if previous and all_core and re.search(
        rf"(?:只|仅)(?:看|算|测|比较)\s*(?:[二两三四六2346])?{token}"
        r"(?:层数)?(?:为|按|取|固定|固定在|设为|改为|改成|换成)?\s*\d{1,4}层",
        question.lower().replace("／","/"),
    ):
        # A deliberate switch from all major covenants to one named fixed
        # covenant must not retain the old all-major comparison.
        all_core = None
    scope = BattleScope(names, thresholds=thresholds,
                        subjects=individuals if shares else (), individuals=individuals,
                        required_skills=skills or {}, same_team=shares)
    if shares and (ordered := ordered_references(question, operators)):
        # Keep every requested teammate as a deployment constraint. Only
        # the referenced slots need individual damage rows in the report.
        individuals = scope.individuals = ordered
    elif shares and (compared := compared_lineup_subjects(question, operators)):
        individuals = scope.individuals = compared
    explicit_skills = re.search(
        r"(?:技能(?:的)?(?:所有|全部|各种|任意|两两)组合|(?:所有|全部|各种|任意|两两|每种)技能组合)", q)
    generic_combinations = (sum(len((skills or {}).get(name, ())) > 1 for name in individuals) >= 2
                            and re.search(r"(?<!装备)(?<!配装)(?<!盟约)(?<!阵容)(?:所有|全部|任意|两两)组合", q))
    scope.skill_grid = bool(shares and len(individuals) > 1 and (explicit_skills or generic_combinations))
    if scope.skill_grid:
        scope.required_skills = dict(scope.required_skills)
        missing = [name for name in individuals if not scope.required_skills.get(name)]
        roster_path = path / "chess.json"
        if missing and roster_path.is_file():
            rows = json.loads(roster_path.read_text()).values()
            for row in rows:
                name = row.get("name")
                if name not in missing or row.get("isHidden") or row.get("isDiy"):
                    continue
                slots = tuple(sorted({skill["index"] + 1 for skill in row.get("skills", ())
                                      if type(skill.get("index")) is int and 0 <= skill["index"] < 3}))
                if slots:
                    scope.required_skills[name] = tuple(sorted(set(scope.required_skills.get(name, ())) | set(slots)))
        missing = [name for name in individuals if not scope.required_skills.get(name)]
        if missing:
            scope.unresolved.append("无法核实全部技能组合范围：" + "、".join(missing))
    # An all-main-covenant question must not become complete after testing only
    # the one main covenant selected by the model. Use the installed version's
    # actual covenant list and preserve its activation thresholds.
    if all_core:
        suffix = q[all_core.end():]
        match = re.match(r"\s*(?:各(?:叠|为|是)?|分别(?:叠|为|是)?|叠|为|是)?\s*"
                         r"(\d{1,4}(?:\s*[/、,，]\s*\d{1,4})*)\s*层?", suffix)
        if match:
            levels = tuple(dict.fromkeys(map(int, re.findall(r"\d+", match[1]))))
            for key, bond in bonds.items():
                if bond.get("isCore") and bond.get("thresholds"):
                    for level in levels:
                        scope.cells[f"{names[key]}{level}层"] = {key: level}
                    scope.counts[key] = min(bond["thresholds"])
            scope.equal_secondary = True
            if re.search(r"排榜|排名|排行|主\s*c", q):
                scope.unresolved.append("各大盟约的主输出候选及小盟约组合的完整排行范围需进一步核验")
                if re.search(r"(?:小|副)盟约.{0,12}(?:任选|任意|选取|选择|选).{0,4}[两二2]", q):
                    scope.ranking_secondary_size = 2
                roster_path = path / "chess.json"
                if roster_path.is_file():
                    rows = json.loads(roster_path.read_text()).values()
                    roster = {row["name"]: set(row["bonds"]) for row in rows
                              if row.get("isGolden") and row.get("visible")
                              and not row.get("isDiy") and not row.get("isHidden")}
                    for label, cell in scope.cells.items():
                        core = next(iter(cell))
                        scope.ranking_rosters[label] = {
                            name for name, membership in roster.items() if core in membership
                            and not re.search(r"(?:排除|不考虑|不用|不带|不上)\s*" + re.escape(name.lower()), q)
                        }
            return scope
    numeral = {"二": 2, "两": 2, "三": 3, "四": 4, "六": 6, "2": 2, "3": 3, "4": 4, "6": 6}
    explicit = {aliases[m[2]]: numeral[m[1]] for m in re.finditer(rf"(?<![\d层])([二两三四六2346])\s*({token})", q)}
    crossover = bool(individuals and re.search(r"反超|超过|追平|交点", q))
    if crossover and not re.search(r"单种子|只.{0,3}(?:一个|1个)种子", q):
        scope.min_seeds = 2
    if crossover and (match := re.search(rf"(?:多少|几)\s*(?:层)?\s*({token})", q)):
        scope.scan_bond = aliases[match[1]]
    axes = {}
    axis_spans = {}
    for pattern in (rf"(?P<bond>{token})\s*(?:层数)?(?:分别|依次|各)?(?:取|为|试|测|设为|测试|按)?\s*[:：]?\s*(?P<values>{multi})\s*层", rf"(?P<values>{multi})\s*层\s*(?P<bond>{token})"):
        for m in re.finditer(pattern, q):
            axis = aliases[m["bond"]]
            axes[axis] = tuple(dict.fromkeys(map(int, re.findall(r"\d+", m["values"]))))
            axis_spans[axis] = m.span()
    if previous:
        axes,axis_spans,_ = followed_axes
        # A later explicit fixed level supersedes a previously requested
        # crossing search. Preserve the earlier search for unrelated edits.
        if (scope.scan_bond and scope.scan_bond in axes and len(axes[scope.scan_bond]) == 1
                and re.search(r"只(?:算|测|看)|仅(?:算|测|看)|固定|改为|改成|换成",question)
                and not re.search(r"反超|超过|追平|交点|多少层",question)):
            scope.scan_bond = ""
    for key, label in ranges.items():
        nums = [int(n) for n in re.findall(r'\d+', label)]
        if len(nums) == 2:
            low, high = sorted(nums)
            # Preserve the step from the range's original turn when an
            # unrelated follow-up changes only another battle condition.
            range_turn = next((turn for turn in reversed(turns) if label in turn.lower()), question)
            step_turn = question if re.search(r'(?:每隔|每|步长(?:为|是)?)\d+层|逐层|每一?层', question) else range_turn
            step_match = re.search(r'(?:每隔|每|步长(?:为|是)?)(\d+)层', step_turn)
            step = int(step_match[1]) if step_match else (1 if re.search(r'逐层|每一?层', step_turn) else 0)
            if step > 0:
                levels = tuple(range(low, high + 1, step))
                if levels[-1] != high:
                    levels += (high,)
                axes[key] = levels
                axis_spans[key] = (q.rfind(label), q.rfind(label) + len(label))
            else:
                scope.range_axes[key] = (low, high)
                scope.range_endpoints[key] = (low, high)
        elif len(nums) == 1:
            n = nums[0]
            if re.search(r'低于|少于|不到', label):
                bounds = (0, n - 1)
            elif re.search(r'至多|不超过|最多|以下|以内', label):
                bounds = (0, n)
            elif re.search(r'超过|大于|高于|多于', label):
                bounds = (n + 1, None)
            else:
                bounds = (n, None)
            scope.range_axes[key] = bounds
    if axes:
        scope.activations = {k: n for k, n in explicit.items() if k in axes or k in scope.range_axes or k == scope.scan_bond}
        spans = sorted(axis_spans.values())
        between_axes = " ".join(q[left[1]:right[0]] for left, right in zip(spans, spans[1:]))
        scope.alternative_axes = len(axes) > 1 and bool(
            re.search(r"还是|或者|或是|二选一", between_axes)
            and not re.search(r"两两组合|交叉|分别组合|所有组合|全部组合|每种组合", q))
        size = prod(len(values) for values in axes.values())
        if size > 256 and not scope.alternative_axes:
            scope.grid_axes = axes
            return scope
        alternatives = ({k: n} for k, levels in axes.items() for n in levels)
        crossed = (dict(zip(axes, levels)) for levels in itertools.product(*axes.values()))
        for cell in alternatives if scope.alternative_axes else crossed:
            label = "、".join(f"{names[k]}{n}层" for k, n in cell.items())
            scope.cells[label] = cell
    if not axes and scope.range_axes:
        scope.activations = {k: n for k, n in explicit.items() if k in scope.range_axes}
    if shares and not scope.cells:
        scope.cells["同阵容队伍占比"] = {}
    free_gear = re.sub(r"(?:无|不(?:带|用|允许|考虑)|禁用|禁止)(?:任何)?(?:转职|同构体)", "", q)
    if not combination or axes or re.search(r"转职|同构体|自选外援|自定义名册", free_gear):
        return scope
    layers = {}
    for m in re.finditer(rf"(?<!\d)(\d{{1,3}})\s*(?:层|\+)?\s*({token})", q):
        if int(m[1]) > 8 or "层" in m[0]:
            layers[aliases[m[2]]] = int(m[1])
    for m in re.finditer(rf"({token})\s*(\d{{1,3}})\s*层", q):
        layers[aliases[m[1]]] = int(m[2])
    fixed = {k: v for k, v in layers.items() if bonds[k]["isCore"] and k in explicit}
    variable = [k for k in layers if k not in fixed]
    if not 2 <= len(variable) <= 7 or any(
        bonds[k].get("countMode") != "BOARD" or bonds[k].get("thresholdTemplate") != "count_threshold_upward"
        for k in layers
    ):
        return scope
    rows = json.loads((path / "chess.json").read_text()).values()
    roster = {row["name"]: set(row["bonds"]) for row in rows
              if row.get("isGolden") and row.get("visible") and not row.get("isDiy") and not row.get("isHidden")}
    cap = json.loads((path / "config.json").read_text())["economy"]["deployCap"]
    if seats := re.search(r"(?:最多(?:上阵|上)?|不超过|限(?:制|定)?|上阵|只上)\s*([1-8一二三四五六七八两])\s*[人名位]", q):
        n = seats[1].replace("两", "二")
        cap = min(cap, int(n) if n.isdecimal() else "一二三四五六七八".index(n) + 1)
    harmony = next((k for k, b in bonds.items() if b["name"] == "调和"), None)
    omitted = r"(?:不用|不带|不上|无需|禁用|排除|不考虑|不使用|无)\s*"
    no_harmony = re.search(omitted + "调和", q)
    roster = {name: member for name, member in roster.items() if not re.search(omitted + re.escape(name.lower()), q)
              and not (no_harmony and harmony in member)}
    scope.roster_limit = cap
    scope.counts = {k: explicit.get(k, (min if bonds[k]["isCore"] else max)(bonds[k]["thresholds"])) for k in layers}
    forced = tuple(sorted(set(operators) & roster.keys()))
    scope.subjects = forced
    states = _effective_rosters(roster, forced, tuple(layers), scope.counts, cap, bonds, harmony)
    maximum = 2 if "两两组合" in q else len(variable)
    for size in range(maximum + 1):
        for subset in itertools.combinations(variable, size):
            active = set(fixed).union(subset)
            label = "＋".join(names[k] for k in subset) or "基准"
            witness = next((party for state, party in states
                            if all(n >= scope.counts[k] for k, n in zip(layers, state) if k in active)), None)
            if witness is None:
                scope.impossible.append(label)
            else:
                scope.cells[label] = {k: v if k in active else 0 for k, v in layers.items()}
                scope.witnesses[label] = witness
    return scope


def sweep_view(result, axis):
    """View one axis of a rectangular plan matrix as a sweep, retaining original fight objects."""
    if not axis or result.get("sweep") or not result.get("complete") or not result.get("plans"):
        return result
    # Use observed layers, never labels or the unexecuted matrix specification.
    groups = {}
    for plan in result["plans"]:
        if len(plan.get("points",())) != 1:
            return result
        point = plan["points"][0]
        observed = point.get("bonds",{}).get(axis,{})
        x = observed.get("layers")
        if not observed.get("active") or type(x) is not int or not point.get("complete"):
            return result
        fixed = {k:v for k,v in plan.items() if k not in ("label","points","layers")}
        fixed["layers"] = {k:v for k,v in plan.get("layers",{}).items() if k!=axis}
        key = json.dumps(fixed,sort_keys=True,ensure_ascii=False)
        template, samples = groups.setdefault(key, (fixed,{}))
        if x in samples:
            return result
        samples[x] = dict(point,x=x)
    if not groups:
        return result
    values = sorted(next(iter(groups.values()))[1])
    if len(values)<2 or any(sorted(points)!=values for _,points in groups.values()):
        return result
    names = result.get("layer_names",{})
    plans = []
    for idx,(fixed,samples) in enumerate(groups.values(),1):
        title = "、".join(f"{names.get(k,k)}{v}层" for k,v in fixed["layers"].items())
        plans.append(dict(fixed,label=f"方案{idx} {title}",points=[samples[x] for x in values]))
    return dict(result,plans=plans,comparisons=[],sweep=dict(id=axis,name=names.get(axis,axis),points=values))


def variable_bonds(question, names):
    """Resolve explicit symbolic layer declarations using the current version's bond names."""
    if not names or not re.search(r"函数|变量|曲面|拟合|关系式|随.{1,20}变化|[xyz]\s*[,，、和与]\s*[xyz]", question, re.I):
        return ()
    aliases = {name: key for key, name in names.items()}
    for key, name in names.items():
        if sum(n.startswith(name[0]) for n in names.values()) == 1:
            aliases.setdefault(name[0], key)
    token = "|".join(map(re.escape, sorted(aliases, key=len, reverse=True)))
    symbol = r"(?<![a-z0-9])[a-z](?![a-z0-9])"
    bond = rf"(?P<name>{token})(?:的)?(?:盟约)?(?:层数)?"
    expression = rf"{bond}(?:是|为|记作|记为|取|设为|=|＝)?{symbol}"
    reverse = rf"{symbol}(?:=|＝|代表|表示|为|是){bond}"
    q = re.sub(r"\s+", "", question.lower())
    matches = [m for pattern in (expression, reverse) for m in re.finditer(pattern,q)]
    return tuple(dict.fromkeys(aliases[m["name"]] for m in sorted(matches,key=lambda m:m.start())))


def observed_scan(result, required=()):
    """Select a plotting axis from actual crossed measurements, preserving the original archive.

    Group by every input other than the scanned levels. Check each group is a
    rectangle via cardinality, without materializing a potentially huge product.
    """
    native = result.get("sweep") or {}
    if not result.get("complete") or not result.get("plans"):
        return result, ""
    if native and not required and not (result.get("matrix") or {}).get("layers"):
        return result, ""
    if native and (not native.get("id") or len(set(native.get("points",()))) < 2):
        return result, "扫描轴缺少可核实的盟约或不同测点。"
    names = result.get("layer_names",{})
    keys = {name:k for k,name in names.items()}
    matrix = result.get("matrix") or {}
    if matrix and not matrix.get("layers") and not native:
        return result, ""
    declared = {keys.get(k,k):set(v) for k,v in matrix.get("layers",{}).items()}
    if native:
        declared[native["id"]] = set(native["points"])
    plans = result["plans"]
    varying = {}
    for plan in plans:
        for pt in plan.get("points",()):
            for k in names:
                v = pt.get("bonds",{}).get(k,{})
                if v.get("active") and type(v.get("layers")) is int:
                    varying.setdefault(k,set()).add(v["layers"])
    axes = {k for k,vals in varying.items() if len(vals)>1}
    absent = [names.get(k,k) for k in required if k not in axes]
    if absent:
        return result,"尚未实测以下变量的不同取值：" + "、".join(absent) + "。"
    if not axes:
        return result,""
    if any(varying.get(k)!=levels for k,levels in declared.items() if len(levels)>1):
        return result,"声明的层数和实际激活层数不一致。"
    ordered = sorted(axes)
    groups = {}
    expected = prod(len(varying[k]) for k in axes)
    targets = set(result.get("targets",{}))
    for plan in plans:
        fixed = {k:v for k,v in plan.items() if k not in ("label","points","layers")}
        fixed["layers"] = {k:v for k,v in plan.get("layers",{}).items() if k not in axes}
        for pt in plan["points"]:
            bonds = pt.get("bonds",{})
            fights = pt.get("fights",())
            if (not pt.get("complete") or not targets or len(fights)!=len(targets)
                    or {f.get("target") for f in fights} != targets):
                return result,"层数组合缺少已完成的目标实测。"
            for key in axes | declared.keys():
                row = bonds.get(key,{})
                level = row.get("layers")
                if (not row.get("active") or type(level) is not int
                        or key in declared and level not in declared[key]
                        or key in plan.get("layers",{}) and key != native.get("id") and plan["layers"][key]!=level
                        or key == native.get("id") and pt.get("x")!=level):
                    return result,"有层数未激活或与实际测点不一致。"
            signature = {k:({a:b for a,b in row.items() if a!="layers"} if k in axes else row)
                         for k,row in bonds.items()}
            group = json.dumps([fixed,signature],sort_keys=True,ensure_ascii=False)
            cell = tuple(bonds[k]["layers"] for k in ordered)
            seen = groups.setdefault(group,set())
            if cell in seen:
                return result,"重复的层数组合不能充当新的测点。"
            seen.add(cell)
    if any(len(cells)!=expected for cells in groups.values()):
        return result,"同一阵容和技能下未覆盖交叉取值。可补缺项，或用 Python 对已测范围独立建模并说明适用条件。"
    if native:
        return result,""
    axis = next(iter(required),max(ordered,key=lambda k:len(varying[k])))
    return sweep_view(result,axis),""
