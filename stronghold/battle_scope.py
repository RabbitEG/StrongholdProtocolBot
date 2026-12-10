"""Check explicit covenant grids against measurements from the installed game version."""

import hashlib
import itertools
import json
import re
from dataclasses import dataclass, field
from math import prod
from pathlib import Path

from .battle_conditions import BattleConditions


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
    same_team: bool = False
    conditions: BattleConditions = field(default_factory=BattleConditions)
    failed: dict = field(default_factory=dict)
    grid_axes: dict = field(default_factory=dict)
    activations: dict = field(default_factory=dict)

    individuals: tuple = ()
    observed: dict = field(default_factory=dict)

    @property
    def individual_tests(self):
        return {(name, skill) for name in self.individuals for skill in self.required_skills.get(name, ()) or (None,)}

    @property
    def individual_comparison_complete(self):
        return len(self.individual_tests) >= 2 and bool(self.sampled) and not self.pending()

    def brief(self):
        return {
            "需实测": {label: {self.names[k]: v for k, v in cell.items()} for label, cell in self.cells.items()},
            "同场比较干员": self.subjects, "每个条件最少种子": self.min_seeds,
            **({"逐格核对的输出位": {name: self.required_skills.get(name) or "按实测技能" for name in self.individuals},
                "归因要求": "按 focus 与部署面板核对；单独比较可在同目标、同窗口内分批。"} if self.individuals else {}),
            **({"固定档位": {self.names[k]: v for k, v in self.activations.items()}} if self.activations else {}),
            **({"逐轴层数": {self.names[k]: v for k, v in self.grid_axes.items()}} if self.grid_axes else {}),
            **({"无转职出战人数上限": self.roster_limit,
                "代表激活人数": {self.names[k]: n for k, n in self.counts.items()},
                "可行阵容示例": self.witnesses, "这些条件下不可行": self.impossible} if self.counts else {}),
        }

    def observe(self, result):
        scan_id = (result.get("sweep") or {}).get("id")
        if (not result.get("complete") or len(result.get("seeds", ())) < self.min_seeds
                or self.scan_bond and self.scan_bond != scan_id):
            return
        targets = hashlib.sha256(json.dumps(result.get("targets"), sort_keys=True).encode()).digest()
        requirements = self.individual_tests
        contributed = False
        for plan in result["plans"]:
            roster = {unit["name"]: unit for unit in plan["roster"]}
            if any(name not in roster for name in self.subjects):
                continue
            credited = {roster[name]["uid"] for name in self.subjects}
            family = (targets, result.get("target_kind"), result.get("metric"), result.get("window_s"),
                      result.get("stage"), result.get("lock_layers"), plan.get("effective_output_s"),
                      plan.get("warmup_s"), tuple(map(tuple, plan.get("output_windows_s") or ())))
            eligible = []
            for point in plan["points"]:
                fights, bonds = point["fights"], point["bonds"]
                if (not fights or not point.get("complete", True) or not self.conditions.matches(plan, point)
                    or any(bonds.get(k, {}).get("count", 0) < n for k, n in self.activations.items())
                    or any(f["units"].get(slot, {}).get("first_deploy_s") is None for slot in credited for f in fights)):
                    eligible.append(set())
                    continue
                tests = set()
                for unit in plan["roster"]:
                    name, slot = unit["name"], unit["uid"]
                    if name not in self.individuals or slot not in plan["focus"]:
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
                if self.same_team and {name for name, _ in tests} != set(self.individuals):
                    tests.clear()
                eligible.append(tests if requirements else {None})

            def record(label, tests):
                nonlocal contributed
                if tests:
                    self.observed.setdefault(family, {}).setdefault(label, set()).update(tests)
                    contributed = True

            for point, tests in zip(plan["points"], eligible) if self.grid_axes else ():
                values = {k: point["bonds"].get(k, {}).get("layers", 0) for k in self.grid_axes}
                if all(value in self.grid_axes[k] for k, value in values.items()):
                    record("、".join(f"{self.names[k]}{n}层" for k, n in values.items()), tests)
            for label, cell in self.cells.items():
                groups = [tests for point, tests in zip(plan["points"], eligible)
                          if all(point["bonds"].get(k, {}).get("layers", 0) == v for k, v in cell.items())
                          and all(point["bonds"].get(k, {}).get("count", 0) >= n for k, n in self.counts.items()
                                  if cell.get(k, 0) > 0)]
                if groups and (scan_id in cell or len(groups) == len(eligible)):
                    record(label, set.intersection(*groups))
        # Select a comparable set. Measurements on different targets/windows cannot fill each other's holes.
        self.sampled = max(({label for label, tests in cells.items() if (requirements or {None}) <= tests}
                            for cells in self.observed.values()), key=len, default=set())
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
                if all(submitted.get(key, 0) == value for key, value in self.cells[label].items()):
                    self.failed[label] = reasons[plan["label"]]

    def pending(self):
        if self.grid_axes:
            count = prod(len(v) for v in self.grid_axes.values()) - len(self.sampled)
            return [f"尚有 {count} 个层数组合"] if count else []
        return [label for label in self.cells if label not in self.sampled]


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


def _damage_subjects(question, operators):
    if not re.search(r"伤害|占比|dps|输出|能打多少|打多少", question):
        return ()
    if re.search(r"(?:全队|整队|队伍|团队)(?:总|的总?|合计)?(?:伤害|输出|dps)", question) and "占比" not in question:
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
    return tuple(sorted(names))


def requested_battle_scope(question, engine_root, operators, skills=None):
    """Derive only explicitly listed axes. Let the model choose other experimental conditions."""
    q = question.lower().replace("／", "/")
    combination = re.search(r"互相组合|所有组合|全部组合|任意组合|两两组合", q)
    multi = r"\d{1,3}(?:\s*[/、,，]\s*\d{1,3})+"
    individuals = _damage_subjects(q, operators)
    shares = bool(re.search(r"占比|占全队", q) and len(individuals) > 1)
    if not engine_root or not (combination or shares or re.search(multi, q)):
        return BattleScope({})
    path = Path(engine_root) / "data/versions/act3autochess-v3_1_1"
    bonds = json.loads((path / "bonds.json").read_text())
    names = {k: b["name"] for k, b in bonds.items()}
    aliases = {name[0]: k for k, name in names.items()}
    aliases.update({name: k for k, name in names.items()})
    token = "(?:" + "|".join(map(re.escape, sorted(aliases, key=len, reverse=True))) + ")"
    scope = BattleScope(names, subjects=individuals if shares else (), individuals=individuals,
                        required_skills=skills or {}, same_team=shares)
    numeral = {"二": 2, "两": 2, "三": 3, "四": 4, "六": 6, "2": 2, "3": 3, "4": 4, "6": 6}
    explicit = {aliases[m[2]]: numeral[m[1]] for m in re.finditer(rf"(?<![\d层])([二两三四六2346])\s*({token})", q)}
    crossover = bool(individuals and re.search(r"反超|超过|追平|交点", q))
    if crossover and not re.search(r"单种子|只.{0,3}(?:一个|1个)种子", q):
        scope.min_seeds = 2
    if crossover and (match := re.search(rf"(?:多少|几)\s*(?:层)?\s*({token})", q)):
        scope.scan_bond = aliases[match[1]]
    axes = {}
    for pattern in (rf"(?P<bond>{token})\s*(?P<values>{multi})\s*层", rf"(?P<values>{multi})\s*层\s*(?P<bond>{token})"):
        for m in re.finditer(pattern, q):
            axes[aliases[m["bond"]]] = tuple(dict.fromkeys(map(int, re.findall(r"\d+", m["values"]))))
    if axes:
        scope.activations = {k: n for k, n in explicit.items() if k in axes or k == scope.scan_bond}
        size = prod(len(values) for values in axes.values())
        if size > 256:
            scope.grid_axes = axes
            return scope
        for levels in itertools.product(*axes.values()):
            cell = dict(zip(axes, levels))
            label = "、".join(f"{names[k]}{n}层" for k, n in cell.items())
            scope.cells[label] = cell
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
