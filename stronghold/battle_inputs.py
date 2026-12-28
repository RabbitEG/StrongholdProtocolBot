"""Check explicit fixed inputs on the measured battle, allowing additional experiments."""
from collections import defaultdict
from dataclasses import dataclass, field, replace
from math import isclose, isfinite
import re

from .covenants import ACTIVATION_COUNTS
from .battle_conditions import bond_switch
from .battle_windows import changed_window, requested_windows, window_turns
from .battle_scope import activation_matches, layer_ranges, resolve_layers
from .decision_flow import fixed_training_only
from .question_edits import battle_experiments, layer_delta, member_counts
from .battle_clock import BOSS_FPS, BOSS_SPEED, NORMAL_FPS, COUNTDOWN


def _unique(values):
    values = set(values)
    return values.pop() if len(values) == 1 else None


_ROUND_TERMS = r"(?:普通(?:战斗|作战)?(?:回合|轮)|非?(?:领袖|首领|boss)(?:回合|轮)|第(?:13|15)回合)"


def _round_request(text):
    if re.search(r"(?:普通|领袖|首领|boss)(?:轮|回合)?(?:或|和|与|还是|/|／|、)"
                 r"(?:普通|领袖|首领|boss)(?:轮|回合)",text,re.I):
        return None
    values = []
    replacements = []
    for match in re.finditer(_ROUND_TERMS,text,re.I):
        before = text[max(0,match.start()-4):match.start()]
        if re.search(r"不(?:用|是|算|考虑|要)|无需|排除|取消|忽略",before):
            continue
        label=match.group().lower()
        value=not (label.startswith(('普通','非')) or label=='第13回合')
        values.append(value)
        if re.search(r"(?:改为|改成|换成|换到|切换到|调整为|转为|变成|变为)$",before):
            replacements.append(value)
    return _unique(replacements) if replacements else _unique(values)


def _overtime_life(text):
    # Only the match resource used for overtime, never an enemy's HP value.
    if re.search(r"(?:不考虑|不计算|不用|忽略|取消|不含)(?:目标生命)?加时",text):
        return None
    patterns = (
        r"加时(?:所用|使用|的)?(?:目标)?生命(?:值|点数)?(?:之和|合计|总计)?(?:为|是|取|改为|改成|换成|设为|[:：=])?(\d{1,4})(?!\d)(?:点)?(?!点?(?:[/／、,，~～至到-]|或|和|与|及)\d)",
        r"加时(?:为|是|按|使用|改为|改成|换成|设为)?(\d{1,4})(?!\d)点?(?:目标)?生命(?:值)?(?!点?(?:[/／、,，~～至到-]|或|和|与|及)\d)",
        r"(?<![\d/／、~～至到-])(\d{1,4})点(?:目标)?生命(?:值)?(?:用于|进入|作为)?加时",
    )
    values = [int(m[1]) for pattern in patterns for m in re.finditer(pattern,text)]
    return _unique(values)


def _target_rank(text, fixed):
    """Read fixed-target rank changes independently from the battle round."""
    if not fixed:
        return None, False
    rank = r"(普通(?:敌人)?|领袖|首领|boss)"
    direct = []
    for match in re.finditer(r"(?<!非)(?<!不)" + rank + r"(?:级|等级)?(?:固定)?靶", text, re.I):
        before = text[max(0,match.start()-5):match.start()]
        if re.search(r"不(?:用|打|要|是|算|看|选)|无需|排除|忽略",before):
            continue
        direct.append(match[1])
    explicit = re.findall(
        r"(?:固定靶|靶子|目标)(?:的)?(?:敌人)?(?:等级|级别)?"
        r"(?:改为|改成|改回|改|换成|换回|调整为|设为|变成|变为|为|是)" + rank + r"(?:级|等级)?", text, re.I)
    explicit += re.findall(r"(?:改为|改成|改回|换成|换回|调整为|设为|变成|变为)" + rank
                           + r"(?:级|等级)(?!回合|轮)", text, re.I)
    compare = bool(re.search(r"靶|目标|等级|级别",text) and re.search(
        r"(?:普通|领袖|首领|boss)(?:级|等级)?(?:和|与|或|还是|/|／|、)"
        r"(?:普通|领袖|首领|boss)(?:级|等级)?",text,re.I))
    clear = bool(re.search(
        r"(?:取消|忽略|不限定|不限制|不指定|不考虑)(?:固定靶|靶子|目标)?(?:的)?(?:等级|级别)"
        r"|(?:固定靶|靶子|目标)(?:的)?(?:等级|级别)(?:不限|不限定|不限制|不指定|任意|取消)",text))
    choices=explicit or direct
    if compare or clear:
        return None, True
    return _unique("NORMAL" if r.startswith("普通") else "BOSS" for r in choices), bool(choices)


def target_stat_values(text, field):
    """Read target base stats, excluding skill penetration and stat changes."""
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"负(?=\d)", "-", text).replace("零", "0")
    # A modifier may mention several stats in the same clause. Exclude its
    # tail, preserving explicit base values before the modifier.
    text = re.sub(r"(?:无视|穿透|忽略|被?减防|被?减抗|削减|降低|减少|减去|扣除|破防)[^，,。；;！？?]*", "", text)
    # A range is not a single base value or an exhaustive two-point list.
    span = r"-?\d{1,6}(?:~|～|至|到|—|－|-)\d{1,6}"
    assign = r"(?:为|是|取|按|分别为|分别取|固定在|改为|改成|改|调整为|调整到|换成|设为|调到|=|:|：)?"
    text = re.sub(rf"(?:{field}){assign}{span}|{span}(?:{field})", "", text)
    value = r"-?\d{1,6}"
    sep = r"(?:[/／、，,]|和|与|及|或|或者)"
    seq = value + rf"(?:{sep}{value})*"
    suffix = r"(?![\d.%％万千秒层])"
    pattern = rf"(?<![\d.])(?:{field}){assign}({seq}){suffix}|(?<![\d.\-])({seq})(?:{field})(?!御?力?(?:提升|降低|减少|增加))"
    values = []
    for match in re.finditer(pattern, text):
        # The trailing stat in 800防30抗 is a separate attribute.
        before = text[max(0,match.start()-5):match.start()]
        if re.search(r"(?:加成|提高|提升|增加|不测|不算|无需)$", before):
            continue
        values.extend(int(x) for x in re.findall(value, match[1] or match[2]))
    if not values and re.search(r"(?:无|没有|零)(?:" + field + r")(?!装备|加成|降低|提升|穿透|减免)", text):
        values.append(0)
    return tuple(dict.fromkeys(values))


def separate_target_inputs(text):
    """Separate adjacent numbers with different units before reading lists or constants."""
    text = re.sub(r"(?<!\d)(0|零|无)(?:防御|防)(?:和|与|、)?(?:法抗|抗)(?!性提升|性降低|降低|提升)",
                  lambda m: ("0防；0抗" if m[1] in ("0", "零", "无") else m[0]), text)
    text = re.sub(r"(?:双零|双0)(?!件|装备)", "0防；0抗", text)
    stat = r"(?:防御力?|防|法术抗性?|法抗|抗性?)"
    # A comma in a defence value such as 1,200 is a thousands separator.
    text = re.sub(r"(?<![\d.])(\d{1,2}),(\d{3})(?!\d)(?=防)", r"\1\2", text)
    text = re.sub(r"(防(?:御力?)?(?:为|取|设为)?\d{1,2}),(\d{3})(?!\d)", r"\1\2", text)
    seq = r"-?\d{1,5}(?:(?:[/／、]|和|与|及)-?\d{1,5})*"
    # Both 防1200抗35 and 1200防35抗 are used in actual questions.
    text = re.sub(rf"({stat}{seq})(?={stat}-?\d)", r"\1；", text)
    text = re.sub(rf"(\d{stat})(?=-?\d)", r"\1；", text)
    # In 法抗20/50，60/90战斗秒 the comma separates axes, unlike /.
    return re.sub(rf"((?:{stat}|种子)(?:为|取|设为|改成|改为|[:：=])?{seq})[,，]"
                  rf"(?={seq}(?:(?:战斗|现实|倒计时|实际)?秒|{stat}))", r"\1；", text)


def _seed_request(text):
    found = re.search(r"种子(?:至少包含|至少包括|至少含|包含|包括|为|取|用|是|改为|改成|改|换成|调整为|设为|[:：])?(\d{1,10})"
                      r"((?:[到至、,，和与/~～-]\d{1,10}(?!\d|战斗|现实|秒|本|层|防|行|列|法抗))*)", text)
    if not found:
        return (), "exact"
    first, rest = int(found[1]), found[2]
    tail = text[found.end():]
    if not rest and re.match(r"个|次|场|组|及|等", tail):
        return (), "exact"
    if re.fullmatch(r"[到至~～-]\d+", rest):
        last = int(rest[1:])
        values = tuple(range(first, last+1)) if first <= last < first + 1024 else ()
    elif re.search(r"[到至~～-]", rest):
        values = ()
    else:
        values = (first, *map(int, re.findall(r"\d+", rest)))
    if len(values) != len(set(values)):
        return values, "invalid"
    prefix = text[max(0, found.start()-12):found.start()]
    match = found.group(0)
    if re.search(r"至少|包含|包括|涵盖", prefix + match[:match.find(str(first))]):
        return values, "subset"
    if (len(values) == 1 and (re.search(r"(?:从|以|起始|初始|首个?|第一(?:个)?)$", prefix)
                              or re.match(r"(?:起|开始|作为起点|为起点)", tail)
                              or re.search(r"(?:重复模拟|模拟|仿真|运行|进行|跑)(?:[2-9]|\d{2,})(?:次|场|轮)|"
                                           r"(?<!\d)(?:[2-9]|\d{2,})(?:次|场)(?:仿真|模拟)", text))):
        return values, "start"
    if re.search(r"(?:按|依|按照)?顺序|依次|先后", prefix):
        return values, "ordered"
    return values, "exact"


def _seeds(text):
    return _seed_request(text)[0]


def _seed_count(text):
    if re.search(r"(?:超过|多于|少于|低于|不到)\d+(?:个|组)(?:不同|独立)?(?:随机)?种子", text):
        return None, "exact"
    number = r"(\d+|[二两三四五六七八九十])"
    count = re.search(r"(至少|不少于|最少|使用|用|选|取|共|分别)?" + number +
                      r"(?:个|组)(?:不同|独立)?(?:随机)?种子", text)
    if not count:
        count = re.search(r"(至少|不少于|最少)?(?:重复模拟|模拟|仿真|运行|进行|跑)" + number + r"(?:次|场|轮)", text)
    if not count:
        return None, "exact"
    value = int(count[2]) if count[2].isdigit() else "零一二三四五六七八九十".index(count[2].replace("两", "二"))
    if value < 1:
        return None, "exact"
    return value, "minimum" if count[1] in ("至少", "不少于", "最少") else "exact"


def _layers(text):
    # Only unambiguous constants. Leave lists, grids and alternative loadouts
    # to the existing multi-condition checks and the planner.
    names = {**{n[0]: n for n in ACTIVATION_COUNTS if n[0] not in "不投协"}, **{n:n for n in ACTIVATION_COUNTS}}
    token = "(" + "|".join(sorted(names, key=len, reverse=True)) + ")"
    if re.search(r"\d+层" + token + r"(?:与|和|还是|或|跟|对比|vs)\d+层" + token, text, re.I):
        return {}
    counts = {"二":2, "两":2, "三":3, "五":5, "六":6, "2":2, "3":3, "5":5, "6":6}
    by_name = defaultdict(set)
    for m in re.finditer(r"(?<![\dSs])([二两三五六2356])?" + token +
                         r"(?:层数)?(?:为|按|取|固定|固定在|设为|叠到|改为|改成|调整为|调整到|换成|调到)?(\d{1,5})层", text):
        name = names[m[2]]
        if re.search(r"\d层$", text[:m.start()]) and not m[1]:
            # The name closes a preceding number-first term, e.g. 374层莱999层奥术.
            continue
        if (not re.search(r"不算|不用|不取|从|至少|最高|超过|不到|少于|多于|不叠|还是|或", text[max(0,m.start()-3):m.start()])
                and not re.match(r"(?:还是|或者|对比\d|[~～至到-]\d)", text[m.end():])):
            by_name[name].add((int(m[3]), counts.get(m[1])))
    for m in re.finditer(r"(?<![\d、/~～至到-])(\d{1,5})层" + token, text):
        if re.search(r"还是|或者|(?:只|没|不)吃|多叠|每|增加|额外|再叠|加|追|[+＋]", text[max(0,m.start()-4):m.start()]):
            continue
        if re.match(r"还是|或者|与不|和不|力|害",text[m.end():]):
            continue
        if len(m[2]) == 1 and m[2] not in "叙维谢炎乌阿莱":
            continue
        by_name[names[m[2]]].add((int(m[1]), None))
    for m in re.finditer(token + r"(?:层数)?(?:改为|改成|调整为|调整到|换成|设为|调到)(\d{1,5})"
                         r"(?![\d.人名位]|层?(?:[/／、,，~～至到–—-]|和|与|或|还是)\d)", text):
        # A later layer edit normally retains the existing activation count.
        name, level = names[m[1]], int(m[2])
        if not by_name[name]:
            by_name[name].add((level, None))
    ranged = {name for _, _, name, _ in layer_ranges(text, names)}
    return {k:next(iter(v)) for k,v in by_name.items() if len(v)==1 and k not in ranged}


@dataclass(frozen=True)
class BattleInputs:
    fixed: bool
    rank: str | None
    time: tuple | None
    defense: int | None
    resistance: int | None
    layers: dict
    seeds: tuple
    seed_mode: str = "exact"
    seed_count: int | None = None
    seed_count_mode: str = "exact"
    seed_contiguous: bool = False
    boss_round: bool | None = None
    remaining_lp: int | None = None
    disable_bonds: bool | None = None
    transfer_destinations: tuple = ()
    members: dict = field(default_factory=dict)

    def with_scope(self, scope):
        """A layer being varied belongs to the comparison, not to every individual plan."""
        if not self.layers or scope.equal_secondary or scope.roster_limit:
            return self
        axes = defaultdict(set)
        for key, levels in scope.grid_axes.items():
            axes[key].update(levels)
        for cell in scope.cells.values():
            for key, level in cell.items():
                axes[key].add(level)
        fixed = self.layers.copy()
        for key, levels in axes.items():
            name = scope.names.get(key)
            if name not in fixed:
                continue
            if len(levels) != 1 or scope.alternative_axes:
                fixed.pop(name)
            else:
                fixed[name] = (next(iter(levels)), scope.activations.get(key, fixed[name][1]))
        return replace(self, layers=fixed)

    def retained(self, fields):
        target = "target" in fields and self.fixed
        base = BattleInputs(target, self.rank if target else None, self.time if "window" in fields else None,
                            self.defense if target else None, self.resistance if target else None, {}, ())
        if "seeds" in fields:
            return replace(base, seeds=self.seeds, seed_mode=self.seed_mode, seed_count=self.seed_count,
                           seed_count_mode=self.seed_count_mode, seed_contiguous=self.seed_contiguous)
        return base

    @classmethod
    def parse(cls, question, *, multi_bond=False, previous_question=None, followup=False,
              previous_questions=()):
        """Merge only the actual user-question ancestry, oldest to newest."""
        if previous_question and previous_questions:
            raise ValueError("previous_question 和 previous_questions 只能使用一个")
        chain = tuple(previous_questions) if previous_questions else ((previous_question,) if previous_question else ())
        previous = None
        for experiment in battle_experiments(question, chain if followup else ()):
            kept = previous.retained(experiment.keep) if previous else None
            previous = cls._parse_turns(experiment.turns, kept, multi_bond)
        return previous

    @classmethod
    def _parse_turns(cls, turns, previous, multi_bond):
        members = {}
        for text in window_turns(resolve_layers(turns)):
            delta = layer_delta(text)
            if delta:
                if previous is None:
                    previous = cls._parse_question("")
                if not multi_bond and delta.name in previous.layers:
                    layers = previous.layers.copy()
                    value, count = layers.pop(delta.name)
                    level = delta.apply(value)
                    if level is not None:
                        layers[delta.name] = level, count
                    previous = replace(previous, layers=layers)
                continue
            previous = cls._parse_question(text, multi_bond=multi_bond, previous=previous)
            if previous.disable_bonds:
                members.clear()
            elif not multi_bond:
                members.update(member_counts(text))
        if members and previous.layers:
            fixed = previous.layers.copy()
            for name, request in members.items():
                if name in fixed:
                    fixed[name] = fixed[name][0], request.number if request else None
            return replace(previous, layers=fixed, members={n: c for n, c in members.items() if c})
        return previous

    @classmethod
    def _parse_question(cls, question, *, multi_bond=False, previous=None):
        q = re.sub(r"\s+", "", question)
        drop_dummy = re.search(r"(?:不(?:再)?(?:要|用|打|使用|考虑|测|算)|换掉|改掉).{0,3}(?:固定靶|训练靶|木桩)", q)
        fixed = fixed_training_only(q[drop_dummy.end():] if drop_dummy else q)
        rank, rank_mentioned = _target_rank(q, bool(fixed or previous and previous.fixed and not drop_dummy))
        if previous and previous.fixed and rank_mentioned and not drop_dummy:
            fixed = True
        if previous is not None:
            # A short follow-up may refer to the same fixed target without
            # repeating its name. Parse stats only when that context is valid.
            # "换成领袖固定靶" changes rank, not the target's defense or
            # resistance. Also distinguish 不改固定靶 from 不打固定靶.
            targets_leader = not fixed and bool(drop_dummy or re.search(
                r"(?:换成|改成|改为|改打|改测|打|测试)(?:第\d+回合(?:的)?)?"
                r"(?:(?:实际|真实|实战中?|六种)(?:的)?)?(?:领袖|首领|boss|隐秘核心|胄|铳|管|械|茧|鳍)",
                q, re.I))
            if targets_leader:
                previous = cls(False, None, previous.time, None, None, previous.layers, previous.seeds,
                               previous.seed_mode, previous.seed_count, previous.seed_count_mode, previous.seed_contiguous,
                               None, previous.remaining_lp, previous.disable_bonds)
                fixed = False
            if previous.fixed and not targets_leader:
                fixed = True
        if not fixed:
            rank, rank_mentioned = None, False
        seeds, seed_mode = _seed_request(q)
        seed_count, seed_count_mode = _seed_count(q)
        stats = separate_target_inputs(q)
        boss_round = _round_request(q)
        remaining_lp = _overtime_life(q)
        disable_bonds, bonds_mentioned = bond_switch(q)
        if boss_round is False and remaining_lp is not None:
            # The input is internally contradictory; do not select one side.
            boss_round = remaining_lp = None
        windows, real = requested_windows(stats)
        time = (windows[0], real) if len(windows) == 1 else None
        defenses = target_stat_values(stats, r"防(?:御力?)?") if fixed else ()
        resistances = target_stat_values(stats, r"法术抗性?|法抗|抗性?") if fixed else ()
        current = cls(fixed, rank, time, _unique(defenses), _unique(resistances),
                   {} if multi_bond else _layers(q), seeds, seed_mode, seed_count, seed_count_mode,
                   bool(seeds and seed_mode == "start" and "连续" in q), boss_round, remaining_lp, disable_bonds)
        if previous is None:
            return current
        def changed(field):
            field = "(?:" + field + ")"
            return bool(re.search(r"(?:不同|各种|所有|任意|扫描|变化|改变|不限定|不固定|不限制|不考虑|取消|忽略).{0,8}" + field
                                  + r"|" + field + r".{0,8}(?:不同|各种|变化|扫描|不限定|不固定|不限制|不考虑|取消|忽略)", q))
        numeric_range = r"\d{1,6}(?:[/、~～至到-]\d{1,6})+"
        variable_time = len(windows) > 1 or changed_window(q)
        def inherited_stat(value, values, field, prior):
            if value is not None:
                return value
            if len(values) > 1 or changed(field):
                return None
            if (re.search(r"(?:" + field + r")(?:为|取|按|改为|改成|设为)?" + numeric_range, q)
                    or re.search(numeric_range + r"(?:点)?(?:" + field + r")", q)):
                return None
            return prior
        time = current.time if current.time is not None else (None if variable_time or changed(r"时长|时间窗|时窗|战斗时间") else previous.time)
        defense = inherited_stat(current.defense, defenses, r"防御力?|防", previous.defense)
        resistance = inherited_stat(current.resistance, resistances, r"法术抗性?|法抗|抗性?", previous.resistance)
        if not current.fixed:
            defense = resistance = None
        layers = {} if disable_bonds else dict(previous.layers)
        bond_names = "|".join(map(re.escape, ACTIVATION_COUNTS))
        if not bonds_mentioned and previous.disable_bonds and (
                current.layers or re.search(rf"(?<![不没未])(?:开|改成|改为|换成|启用|恢复)(?:[二两三五六2356])?"
                                            rf"(?:{bond_names}|[叙阿维谢乌])(?:[，,。？！]|[0-9]|$)", q)):
            disable_bonds, bonds_mentioned = False, True
        layer_names = {**{n[0]: n for n in ACTIVATION_COUNTS if n[0] not in "不投协"},
                       **{n: n for n in ACTIVATION_COUNTS}}
        for _, _, name, _ in layer_ranges(q, layer_names):
            layers.pop(name, None)
        for name in tuple(layers):
            alias = re.escape(name)
            if name[0] in "叙维谢炎乌阿莱":
                alias = "(?:" + alias + "|" + re.escape(name[0]) + ")"
            levels = r"\d{1,5}(?:[/、,，~～至到-]\d{1,5})+层"
            if (changed(alias) or re.search(alias + r"(?:层数)?(?:为|取|按|改为|改成|设为)?" + levels, q)
                    or re.search(levels + alias, q)):
                layers.pop(name)
        for name, (level, count) in current.layers.items():
            layers[name] = (level, count if count is not None else previous.layers.get(name, (None,None))[1])
        seeds = current.seeds or (() if changed(r"种子") else previous.seeds)
        seed_mode = current.seed_mode if current.seeds else ("exact" if changed(r"种子") else previous.seed_mode)
        seed_count = current.seed_count if current.seed_count is not None else (None if changed(r"种子") else previous.seed_count)
        seed_count_mode = current.seed_count_mode if current.seed_count is not None else previous.seed_count_mode
        seed_contiguous = current.seed_contiguous if current.seeds else (False if changed(r"种子") else previous.seed_contiguous)
        round_mentioned = bool(re.search(_ROUND_TERMS,q,re.I) or changed(r"回合|领袖轮|普通轮"))
        boss_round = current.boss_round if round_mentioned else previous.boss_round
        life_mentioned = bool(re.search(r"加时",q)) and not bool(
            re.search(r"(?:不改|不变|保持|维持).{0,5}加时|加时.{0,5}(?:不变|不改|保持)",q))
        remaining_lp = current.remaining_lp if life_mentioned else previous.remaining_lp
        if current.remaining_lp is not None and not round_mentioned:
            # Overtime is defined only for a boss round and can itself switch
            # away from the preceding ordinary-round scenario.
            boss_round = True
        if current.remaining_lp is not None and current.time is None:
            time = None
        if boss_round is False:
            remaining_lp = None
        if (len(current.seeds) == 1 and current.seed_mode == "exact" and previous.seed_mode == "start"
                and seed_count is not None and seed_count > 1
                and not re.search(r"仅|只用|只要|单个?|单一", q)):
            seed_mode = "start"
        return cls(current.fixed, current.rank if rank_mentioned else previous.rank if current.fixed else None,
                   time, defense, resistance, layers, seeds, seed_mode, seed_count, seed_count_mode, seed_contiguous,
                   boss_round, remaining_lp, disable_bonds if bonds_mentioned else previous.disable_bonds)

    def brief(self):
        items = [{"NORMAL":"普通固定靶", "BOSS":"领袖固定靶"}.get(self.rank, "固定靶")] if self.fixed else []
        if self.time:
            items.append(f"{self.time[0]:g}" + ("现实秒" if self.time[1] else "战斗秒"))
        if self.boss_round is not None:
            items.append("领袖轮" if self.boss_round else "普通轮")
        if self.remaining_lp is not None:
            items.append(f"加时生命 {self.remaining_lp}")
        if self.disable_bonds is not None:
            items.append("禁用所有盟约效果" if self.disable_bonds else "启用盟约效果")
        for field, value in (("防御", self.defense), ("法抗", self.resistance)):
            if value is not None:
                items.append(f"{field}{value}")
        for name, (level, count) in self.layers.items():
            context = "激活时" if name in self.transfer_destinations else ""
            items.append(f"{count or ''}{name}{context}{level}层")
        if self.seeds:
            label = {"start": "起始种子", "subset": "至少包含种子", "ordered": "依序种子",
                     "invalid": "重复种子（需修正）"}.get(self.seed_mode, "种子")
            items.append(label + ("、".join(map(str,self.seeds)) if len(self.seeds)<=8 else
                                  f"{self.seeds[0]}至{self.seeds[-1]}"))
        if self.seed_count is not None:
            items.append(("至少" if self.seed_count_mode == "minimum" else "") + f"{self.seed_count}个种子")
        return "，".join(items)

    def measurement_note(self, results):
        """Report only scalar conditions absent from every completed run, never work instructions."""
        runs = [r for r in results if r.get("complete") and not r.get("error")]
        if not runs:
            return ""

        def difference(label, expected, actual, unit=""):
            if not actual or any(type(n) not in (float, int) or not isfinite(n)
                                 or isclose(n, expected, abs_tol=1e-5) for n in actual):
                return ""
            values = sorted(set(actual))
            measured = "、".join(f"{n:g}" for n in values[:4])
            if len(values) > 4:
                measured += " 等"
            return f"题目要求{label} {expected:g}{unit}，已完成的战斗实验用的是 {measured}{unit}。"

        notes = []
        if self.time:
            seconds, real = self.time
            actual = [(r.get("clock") or {}).get("real_s") if real else r.get("window_s") for r in runs]
            notes.append(difference("主时窗", seconds, actual, " 现实秒" if real else " 战斗秒"))
        if self.fixed and all(r.get("target_kind") == "fixed" and r.get("targets") for r in runs):
            for key, label, expected in (("def","固定靶防御",self.defense), ("res","固定靶法抗",self.resistance)):
                if expected is not None:
                    actual = [(target.get("stats") or {}).get(key) for r in runs for target in r["targets"].values()]
                    notes.append(difference(label, expected, actual))
        for name, (level, _) in self.layers.items():
            actual = []
            counts = []
            for run in runs:
                ids = {v: k for k, v in run.get("layer_names", {}).items()}
                for plan in run.get("plans", ()):
                    for point in plan.get("points", ()):
                        if point.get("complete") is False:
                            continue
                        row = point.get("bonds", {}).get(ids.get(name, name), {})
                        if name in self.transfer_destinations and (not row or row.get("active") is False):
                            continue
                        actual.append(row.get("layers"))
                        counts.append(row.get("count"))
            notes.append(difference(name, level, actual, " 层"))
            request = self.members.get(name)
            if request and counts and all(type(n) is int and not request.matches(n) for n in counts):
                tier = "" if request.exact else "档"
                observed = "、".join(str(n) for n in sorted(set(counts)))
                notes.append(f"题目要求{name} {request.number} 人{tier}，实测为 {observed} 人。")
        return "".join(notes)

    def gap(self, result, *, thresholds=None):
        if (result.get("rules") or {}).get("disable_bonds") and any(
                b.get("active") for p in result.get("plans", []) for point in p.get("points", [])
                for b in point.get("bonds", {}).values()):
            return "已要求禁用盟约，但返回了已激活盟约，请复核实测条件。"
        if self.disable_bonds is not None and (result.get("rules") or {}).get("disable_bonds", False) is not self.disable_bonds:
            return ("题设要求禁用所有盟约效果，请设 disable_bonds=true。" if self.disable_bonds
                    else "题设要求启用盟约效果，请设 disable_bonds=false。")
        expected_round = True if self.remaining_lp is not None else self.boss_round
        if expected_round is not None:
            clock = result.get("clock") or {}
            expected_fps = BOSS_FPS if expected_round else NORMAL_FPS
            expected_speed = BOSS_SPEED if expected_round else 2
            actual_round = clock.get("boss_round")
            # Older 15-round-profile receipts may lack the flag and FPS. The
            # engine only permits that profile in a boss round.
            if actual_round is None and result.get("target_kind") == "round15_profile":
                actual_round = True
            if actual_round is None and clock.get("fps") in (BOSS_FPS, NORMAL_FPS):
                actual_round = clock["fps"] == BOSS_FPS
            if (actual_round is not expected_round or
                    clock.get("fps") is not None and clock["fps"] != expected_fps or
                    clock.get("speed") is not None and clock["speed"] != expected_speed):
                return ("题设要求领袖轮（20帧、1.5倍），实测时钟不一致。" if expected_round
                        else "题设要求普通轮（30帧、2倍），实测时钟不一致。")
        if self.remaining_lp is not None:
            clock = result.get("clock") or {}
            expected = (COUNTDOWN + self.remaining_lp) * BOSS_SPEED
            expected_real = COUNTDOWN + self.remaining_lp
            actual = result.get("window_s")
            # A separately requested shorter window is a prefix of the full
            # overtime horizon. It may be measured directly using time_s.
            prefix = self.time is not None
            battle_time = self.time[0] * BOSS_SPEED if prefix and self.time[1] else self.time[0] if prefix else expected
            real_time = battle_time / BOSS_SPEED if prefix else expected_real
            if (battle_time > expected + 1e-5 or type(actual) not in (int,float)
                    or not isclose(actual,battle_time,abs_tol=1e-5)
                    or type(clock.get("battle_s")) not in (int,float)
                    or not isclose(clock["battle_s"],battle_time,abs_tol=1e-5)
                    or type(clock.get("real_s")) not in (int,float)
                    or not isclose(clock["real_s"],real_time,abs_tol=1e-5)
                    or clock.get("remaining_lp") is not None and clock["remaining_lp"] != self.remaining_lp):
                return f"加时生命 {self.remaining_lp} 应为 {expected:g} 战斗秒（{expected_real:g} 现实秒），实测时窗或生命值不符。"
        if self.time:
            n, real = self.time
            clock = result.get("clock") or {}
            actual = clock.get("real_s") if real else result.get("window_s")
            unit = "现实秒" if real else "战斗秒"
            if actual is None or not isclose(actual, n, abs_tol=1e-5):
                return f"主时窗要求 {n:g} {unit}，实测 {actual} {unit}。"
        if self.fixed and result.get("target_kind") != "fixed":
            return "题设指定固定靶，需用 target.kind=fixed。"
        if self.rank and any(t.get("rank") != self.rank for t in result.get("targets", {}).values()):
            value = "true" if self.rank == "BOSS" else "false"
            return f"靶子等级与题设不符，请设 target.leader_threshold={value}。"
        for key, name, value in (("def","防御",self.defense), ("res","法抗",self.resistance)):
            if value is not None:
                for target in result.get("targets", {}).values():
                    actual = target.get("stats", {}).get(key)
                    if actual != value:
                        return f"固定靶要求{name} {value}，实测 {actual}。"
        if self.seeds or self.seed_count is not None:
            actual = result.get("seeds", [])
            if (self.seed_mode == "invalid" or not isinstance(actual, (list, tuple))
                    or any(type(seed) is not int for seed in actual) or len(actual) != len(set(actual))):
                return "种子列表无效或重复，请核对题设和实验。"
            if not self.seeds:
                matches = True
            elif self.seed_mode == "start":
                matches = bool(actual) and actual[0] == self.seeds[0]
            elif self.seed_mode == "subset":
                matches = set(self.seeds).issubset(actual)
            elif self.seed_mode == "ordered":
                matches = tuple(actual) == self.seeds
            else:
                matches = set(actual) == set(self.seeds)
            if not matches:
                return "实测种子与题设指定的样本或顺序不符，请按题设重算。"
            if self.seed_contiguous and any(b != a + 1 for a, b in zip(actual, actual[1:])):
                return "题设要求连续种子，实测种子不连续。"
            if self.seed_count is not None and (
                len(actual) < self.seed_count if self.seed_count_mode == "minimum" else len(actual) != self.seed_count
            ):
                return "实测种子数量与题设不符。"
        if self.layers:
            ids = {name:key for key,name in result.get("layer_names", {}).items()}
            def matches(point):
                for name, (level, count) in self.layers.items():
                    key = ids.get(name, name)
                    row = point.get("bonds", {}).get(key, {})
                    # The no-transfer control and the other routes need not
                    # activate this destination. The paired comparison checks
                    # actual equipment, activation and coverage of all routes.
                    if (name in self.transfer_destinations and (not row or row.get("active") is False)
                            and not row.get("layers")):
                        continue
                    if row.get("layers",0) != level or (level and row.get("active") is False):
                        return False
                    if name in self.members:
                        if not self.members[name].matches(row.get("count")) or (
                                count >= 3 and row.get("active") is False):
                            return False
                    elif count and not activation_matches(row, count, (thresholds or {}).get(key, ())):
                        return False
                return True
            for plan in result["plans"]:
                if not any(matches(point) for point in plan["points"]):
                    return f"方案「{plan.get('label','')}」没有同时满足题设盟约层数与激活要求的实测点。"
        return ""
