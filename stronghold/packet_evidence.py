"""Attach explicitly requested packets and layer samples to their own evidence."""

from dataclasses import dataclass, field
from decimal import Decimal
from itertools import product
from math import isclose
import re
import unicodedata

from .battle_standings import MeasuredTables
from .case_conditions import condition_key
from .case_details import TABLE_ID
from .round15_bosses import _BOSSES, _HIT_DAMAGE_CAP

_DIGITS = str.maketrans("零一二两三四五六七八九", "01223456789")
_LAYER_LIST = re.compile(r"(?<![\d.])\d{1,4}(?:层?(?:、|,|/|和|与|及)\d{1,4})+层")
_ORDINAL = re.compile(r"第([1-9])段")
_TIMES = re.compile(r"普通段|(\d+(?:\.\d+)?)倍段")
_TYPES = {"physical": "物理", "arts": "法术", "elemental": "元素", "true": "真实"}
_NAMES = {"物伤": "物理", "法伤": "法术", "真伤": "真实", "炮击": "轰炸", "普通攻击": "普攻"}
_SOURCES = ("普攻", "轰炸", "溅射", "追击", "反击", "追加攻击", "爆炸", "终结段")
_LIMIT = r"(?:(?:单段|领袖的?|30[万w]|300000))*限伤"
_LIMIT_QUESTION = re.compile(
    rf"(?:有没有?|有无)(?:启用|开启?|打开|计入|关[闭掉]?|取消)?(?={_LIMIT})"
    r"|开[不没]开启?|关[不没]关闭?|算不算"
)
_ON = r"(?<![不未没别])(?<!不要)(?<!没有)(?:启用|开启|打开|计入|开了?|有(?=限伤))"
_OFF = (r"(?:关闭|关掉|关了|(?<![开相有事])关|(?:不|没有?|未|别|不要)(?:启用|开启?|计入?)"
        r"|不(?=限伤)|无|没有?|不设|不算|不考虑|不受|忽略|去掉|取消)")
_JOIN = r"(?:和|与|及|或|跟|以及|、|/|,|对比|vs)"
_SWITCHES = rf"(?:{_ON}{_JOIN}{_OFF}|{_OFF}{_JOIN}{_ON})"
_LIMIT_COMPARISON = re.compile(
    rf"(?:{_ON}{_LIMIT}时?{_JOIN}{_OFF}{_LIMIT}|{_OFF}{_LIMIT}时?{_JOIN}{_ON}{_LIMIT}"
    rf"|{_SWITCHES}{_LIMIT}|{_LIMIT}(?:各自)?{_SWITCHES}"
    rf"|(?:{_LIMIT}开关|开关{_LIMIT})(?=[,、]?(?:两[种组边]|各自|[都各](?:算|测|列|给)|前后)))")


def _limit_text(text):
    # A 分别 covering the two settings must never turn into a 别开 instruction.
    text = _normalized(text).lower().replace("分别", "各自")
    # The negative half of an A-not-A question is not a request to disable the limit.
    text = _LIMIT_QUESTION.sub("是否", text)
    return re.sub(rf"(?:不|不要|别)关(?:闭|掉)?(?={_LIMIT})", "开启", text)


def compares_limits(question):
    """Only an explicit pair of settings, never a skill switch or a single fixed target."""
    text = _limit_text(question)
    return any(not re.search(r"(?:不要|不看|不用|无需|不算|不比较|忽略|(?<![分特级])别算)(?:对比|比较)?$", text[:m.start()])
               for m in _LIMIT_COMPARISON.finditer(text))


def repeats_fixed_limit(question):
    """A single, explicit switch with no new target, layer or attack."""
    text = _limit_text(question)
    return stated_limit(text) is not None and bool(re.fullmatch(
        rf"(?:这次|原样|同一段|沿用原题|保持原样)?[,]?(?:请|只|只算|仅算)?(?:{_ON}|{_OFF}){_LIMIT}"
        r"(?:再算|重算|再测|算|的)?(?:一次|一遍|一下)?(?:实伤|实际扣血|实扣)?[。!]*", text))


def replay_question(question, prior):
    # Preserve the named hit and points, but retire a previous two-way request.
    if repeats_fixed_limit(question) and compares_limits(prior):
        prior = _LIMIT_COMPARISON.sub("", _limit_text(prior))
    return prior + "。" + question


def repeats_limit_pair(question, prior):
    """A continuation that only changes the cap settings, not a new attack."""
    if not compares_limits(question):
        return False
    # Leave unfamiliar material (an actor, a new layer value, a different
    # target or an old-report question) to normal reference resolution.
    rest = _LIMIT_COMPARISON.sub("", _limit_text(question))
    if ref := re.search(r"同一段(物理|法术|真实|元素)?", rest):
        if ref[1] and ref[1] not in _normalized(prior):
            return False
        rest = rest[:ref.start()] + rest[ref.end():]
    return not re.sub(
        r"沿用|保持|照旧|不变|同样|相同|同一个?|刚才|原来|上一[题问]|原题|这(?:[招段次]|(?=[一二两三四五六七八九十\d]+档))|"
        r"原样|(?:别的|其他|其余)(?:都)?一样|[各每]段|"
        r"[一二两三四五六七八九十\d]+档|档位|各档|每档|逐档|领袖|目标|条件|参数|面板|"
        r"判定(?:前|值)?|实际|实扣|实伤|扣血|伤害|(?:同一|一)?张表|表格?|同时|并列|分栏|对照|对比|比较|只改(?=,|$)|给我|"
        r"两[种组次边](?:情况)?|各自|分别|一次|一遍|一下|列出|结果|[，,。；;、!?？！]|"
        r"[请再也那就按的把给都各算测看做和与及列放里呢吧下]",
        "", rest)


def limit_label(enabled):
    return "开启限伤" if enabled else "关闭限伤"


def stated_limit(clause):
    """Only a named, unambiguous limit state in the current claim."""
    text = _limit_text(clause)
    if "限伤" not in text or compares_limits(text):
        return None
    on = re.search(rf"{_ON}{_LIMIT}|{_LIMIT}{_ON}(?!关)", text)
    off = re.search(rf"{_OFF}{_LIMIT}|{_LIMIT}(?:关(?!系|键)|不开|未开|没开)", text)
    return bool(on) if bool(on) != bool(off) else None


def _normalized(s):
    q = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s)))
    for alias, name in _NAMES.items():
        q = q.replace(alias, name)
    return q


def _segments(text):
    # The ordinal is an identity, not necessarily the multiplier.
    digits = text.translate(_DIGITS)
    ordered = tuple(dict.fromkeys(_ORDINAL.findall(digits)))
    if len(ordered) > 1:
        return tuple("第" + n + "段" for n in ordered)
    scales = tuple(dict.fromkeys(m[0] for m in _TIMES.finditer(digits)))
    if len(scales) > 1:
        return scales
    segments = []
    # A single described release may have separate physical and elemental
    # parts. Do not infer an unnamed part or label gauge fill as HP loss.
    named = [s for s in _SOURCES if s in text]
    for s in named:
        if re.search(r"(?:不算|不看|忽略|不计|不求|排除)$", text.split(s)[0]):
            continue
        tail = text.split(s, 1)[1]
        tail = re.split(r"[。;!?]|目标|忽略|" + "|".join(_SOURCES), tail)[0]
        types = [v for v in _TYPES.values() if v in tail.replace("元素损伤", "")]
        if len(types) > 1:
            segments.extend([s + t for t in types])
        elif len(named) > 1:
            segments.append(s)
    return tuple(segments)


def _forms(text):
    if re.search(
        r"(?:普通|初始)(?:和|与|、|/|对比|还是|,)(?:精锐|进阶)|"
        r"(?:精锐|进阶)(?:和|与|、|/|对比|还是|,)(?:普通|初始)",
        text,
    ):
        if not re.search(r"(?:普通|精锐|进阶)(?:装备|狙击镜|重锤|道具)", text):
            return ("普通", "精锐")
    return ()


def _layers(text):
    groups = []
    for m in _LAYER_LIST.finditer(text):
        if re.search(r"不(?:用|算|考虑|看)|不要|忽略|排除", text[max(0, m.start() - 4) : m.start()]):
            continue
        values = tuple(dict.fromkeys(map(int, re.findall(r"\d+", m[0]))))
        if len(values) > 1:
            groups.append(values)
    return groups[0] if len(groups) == 1 else ()


def _matches(segment, label, kind, scale):
    if not segment:
        return True
    if segment.startswith("第"):
        return _ORDINAL.findall(label.translate(_DIGITS)) == [segment[1]]
    if segment in ("普通段",) or segment.endswith("倍段"):
        factor = "1" if segment == "普通段" else segment[:-2]
        return (
            Decimal(str(scale)) == Decimal(factor)
            if scale is not None
            else segment in label.translate(_DIGITS)
        )
    source = next(s for s in _SOURCES if segment.startswith(s))
    return (
        source in label
        and len([s for s in _SOURCES if s in label]) == 1
        and (source == segment or _TYPES.get(kind) == segment[len(source) :])
    )


def _hp_loss(row):
    """A checked Python hit must describe HP, never a percentage or a count."""
    unit = _normalized(row["unit"]).lower()
    if not re.fullmatch(r"(?:万|w)?(?:点|点?伤害|实伤|扣血|生命值|hp|damage|dmg)?", unit):
        return None
    return Decimal(str(row["value"])) * (10000 if unit.startswith(("万", "w")) else 1)


def _consistent(off, on):
    if off is None or on is None:
        return False
    if off >= _HIT_DAMAGE_CAP:
        return on == 0
    return on < _HIT_DAMAGE_CAP and isclose(off, on, rel_tol=1e-10, abs_tol=1e-8)


def _static_key(inputs, sampled):
    # The end of a scan doesn't change the value at a shared sample.
    return condition_key({k: v for k, v in inputs.items()
                          if k != "hit_limit" and not (sampled and k == "max_x")})


def _one_boss(text):
    """Only a named recipient of the hit can narrow a default six-boss scan."""
    if re.search(r"不打|别打|不算|排除|除去|忽略|以外|之外|(?:各|每|所有|全部|[六6]个?)领袖|其[他余]目标", text):
        return ""
    names = [boss.alias for boss in _BOSSES if boss.alias in text]
    if len(names) != 1:
        return ""
    name = names[0]
    if re.search(r"(?:打|命中|攻击|目标(?:是|为)?|对|领袖|假想敌:)[「“]?" + name
                 + r"(?=$|[」”,。?!、]|的|时|受到|每|一段|单段|真伤|物理|法术|元素|残血|外甲|协护|盾|\d+层)", text):
        return name
    return ""


def _boss_rows(result, boss):
    """Project every relevant state. Keep custom targets and original trials intact."""
    def selected(names):
        return "/".join(n for n in names.split("/") if n.startswith(boss))

    cases = []
    for case in result.get("cases", ()):
        if case.get("calculation_inputs", {}).get("custom_target"):
            cases.append(case)
            continue
        rows = [[target, *values] for label, *values in case.get("rows", ())
                if (target := selected(label))]
        if rows:
            case = dict(case, rows=rows)
            if "samples_by_target" in case:
                case["samples_by_target"] = [
                    dict(group, target=target) for group in case["samples_by_target"]
                    if (target := selected(group["target"]))]
        cases.append(case)
    return dict(result, cases=cases)


@dataclass
class PacketGrid:
    layers: tuple = ()
    segments: tuple = ()
    forms: tuple = ()
    total: bool = False
    seen: set = field(default_factory=set)
    samples: dict = field(default_factory=dict)
    limits: tuple = ()
    inputs: dict = field(default_factory=dict)
    python_hits: dict = field(default_factory=dict)
    boss: str = ""
    show_raw: bool = False

    @classmethod
    def requested(cls, question, *, metric="hit"):
        text = _normalized(question)
        segments = _segments(text)
        return cls(
            _layers(text),
            segments,
            _forms(text),
            bool(segments and segments[0].startswith("第") and re.search("合计|加起来|相加", text)),
            limits=(False, True) if metric == "hit" and compares_limits(text) else (),
            boss=_one_boss(text),
            show_raw=bool(re.search(r"判定(?:伤害|值)|取消前伤害|限伤前伤害", text)),
        )

    def __bool__(self):
        return bool(self.layers or self.segments or self.forms or self.limits)

    def expected(self):
        return set(product(self.forms or ("",), self.segments or ("",), self.layers or (None,), self.limits or (None,)))

    def paired_hits(self, group):
        off = self.python_hits.get((*group, False), {})
        on = self.python_hits.get((*group, True), {})
        return [(off[key], on[key]) for key in off if key in on]

    def paired_inputs(self, group):
        return self.inputs.get((group, False), {}).keys() & self.inputs.get((group, True), {}).keys()

    def python_pairs(self):
        """Only compare the same inputs. Never select between conflicting results."""
        if not self.python_hits:
            return {}
        pairs = {}
        for form, x, name in product(self.forms or ("",), self.layers or (None,), self.segments or ("",)):
            group = form, name, x
            values = set(self.paired_hits(group))
            if len(values) == 1 and _consistent(*next(iter(values))):
                pairs[group] = next(iter(values))
        return pairs

    def missing(self):
        if not self:
            return ""
        pending = self.expected() - self.seen
        if pending:
            return "、".join(
                (limit_label(limit) if limit is not None else "") + form + segment + (f"{x}层" if x is not None else "")
                for form, segment, x, limit in sorted(pending)[:16]
            )
        if self.limits:
            for group in sorted({key[:-1] for key in self.seen}):
                if self.paired_inputs(group):
                    continue
                pairs = self.paired_hits(group)
                if not pairs:
                    return "限伤开关两组缺少相同输入的对照"
                if not any(_consistent(*pair) for pair in pairs):
                    form, segment, x = group
                    subject = form + segment + (f"{x}层" if x is not None else "")
                    return (subject + "限伤开关两组的单段实伤不符。请用伤害点数，"
                            f"同一段未达 {_HIT_DAMAGE_CAP:,} 时数值不变，达到时整段取消")
        return ""

    def reminder(self):
        if not (pending := self.missing()):
            return ""
        details = (
            " 逐档实伤传 points=" + str(list(self.layers)) + "，求首次取消还要同时传 max_x。"
            if self.layers
            else ""
        )
        if self.limits:
            details += (" 用相同面板、倍率和目标，分别传 hit_limit=false 和 true，可同轮调用两次。"
                        "用 Python 时每行 conditions 写布尔值 hit_limit，value 填该段实际扣血，unit 填伤害。")
        return (
            "还缺逐项结果："
            + pending
            + "。每条 case 的 label 明确写对应档位和段名（如第1段），各倍率用 scale。"
            + details
            + " Python 补算时每行 conditions 用 label、kind、scale、layers 标明对应条件。"
        )

    def observe(self, row, *, python=False, hit_limit=None, batch=None):
        if not self:
            return
        inputs = row["conditions"] if python else row.get("calculation_inputs", {})
        signature = None
        if self.limits:
            if python:
                hit_limit = inputs.get("hit_limit")
            if type(hit_limit) is not bool:
                return
            signature = (condition_key({k: v for k, v in inputs.items() if k not in ("label", "hit_limit")})
                         if python else _static_key(inputs, self.layers))
        label = _normalized(inputs.get("label", row.get("label", "")))
        kind = inputs.get("kind")
        scale = inputs.get("scale") if python else inputs.get("parameters", {}).get("scale")
        if python and (not isinstance(scale, (int, float)) or not 0 <= scale <= 1e9):
            scale = None
        if python:
            values = {x for x in [inputs.get("layers", inputs.get("层数"))] if type(x) is int}
        else:
            values = {p[0] for p in row.get("samples_x_panel_raw", ())}
            if kind != "panel":
                values = {
                    p[0] for group in row.get("samples_by_target", ()) for p in group["x_before_cap_actual"]
                }
        normal = bool(re.search("普通(?!段|攻击)|初始|未精锐|未进阶", label))
        elite = bool(re.search(r"(?<![非未不])(?:精锐|进阶)", label))
        for cell in self.expected():
            form, segment, x, limit = cell
            if limit is not None and limit != hit_limit:
                continue
            if form and (normal == elite or (form == "普通") != normal):
                continue
            if not _matches(segment, label, kind, scale) or x is not None and x not in values:
                continue
            self.seen.add(cell)
            if self.limits:
                if python:
                    values = self.python_hits.setdefault(cell, {})
                    value = _hp_loss(row)
                    if batch is not None:
                        # A new calculation can repair a previous one. Two
                        # disagreeing rows in the same result have no order.
                        key = (id(self), cell, signature)
                        if key in batch and values[signature] != value:
                            value = None
                        batch.add(key)
                    values[signature] = value
                else:
                    keys = self.inputs.setdefault((cell[:-1], limit), {})
                    keys.setdefault(signature, set()).add(row["label"])
            if self.total and not python:
                if x is None and not inputs.get("max_x") and len(row.get("rows", ())) == 1:
                    target, first, before, _ = row["rows"][0]
                    if target == "指定目标":
                        self.samples.setdefault(cell, set()).add((signature, 0 if first == 0 else before))
                groups = row.get("samples_by_target", [])
                if len(groups) == 1 and groups[0]["target"] == "指定目标":
                    for sample, _, actual in groups[0]["x_before_cap_actual"]:
                        if sample == x:
                            self.samples.setdefault(cell, set()).add((signature, actual))

    def amounts(self):
        """Keep raw HP for prose checks and totals until the last formatting step."""
        if not self.total or not (self.layers or self.limits) or self.forms or self.missing():
            return {}
        samples = {}
        for cell, values in self.samples.items():
            matched = self.paired_inputs(cell[:-1]) if self.limits else None
            samples[cell] = {Decimal(str(v)) for key, v in values if matched is None or key in matched}
        for group, pair in self.python_pairs().items():
            for limit, amount in zip(self.limits, pair):
                samples.setdefault((*group, limit), set()).add(amount)
        if any(len(samples.get(cell, ())) != 1 for cell in self.expected()):
            return {}
        amounts = {(name, x, limit): next(iter(values)) for (_, name, x, limit), values in samples.items()}
        for limit in self.limits or (None,):
            for x in self.layers or (None,):
                amounts["合计", x, limit] = sum(amounts[name, x, limit] for name in self.segments)
        return amounts

    def totals(self):
        if not (amounts := self.amounts()):
            return []
        return [
            ([limit_label(limit)] if limit is not None else [])
            + ([str(x)] if x is not None else []) + [_number(amounts["合计", x, limit])]
            for limit in self.limits or (None,) for x in self.layers or (None,)
        ]

    def total_headers(self):
        return (["限伤条件"] if self.limits else []) + (["层数"] if self.layers else []) + ["合计扣血"]


def paired_scans(results, grids):
    """Project a completed comparison without changing saved attempts or diagnostics."""
    if grids and grids[0].boss and all(g.boss == grids[0].boss for g in grids):
        results = [_boss_rows(r, grids[0].boss) for r in results]
    if not grids or any(not grid.limits or grid.missing() for grid in grids):
        return results
    allowed = {}
    for grid in grids:
        for (group, limit), keys in grid.inputs.items():
            for key in grid.paired_inputs(group):
                for label in keys[key]:
                    allowed.setdefault((label, limit, key), set()).add(group[-1])
    matched = []
    for result in results:
        cases = []
        for row in result.get("cases", ()):
            key = _static_key(row.get("calculation_inputs", {}), grids[0].layers)
            points = allowed.get((row["label"], result.get("hit_limit", True), key))
            if not points:
                continue
            if None not in points:
                groups = [dict(g, x_before_cap_actual=[p for p in g["x_before_cap_actual"] if p[0] in points])
                          for g in row.get("samples_by_target", ())]
                row = dict(row, samples_by_target=groups)
            cases.append(row)
        if cases:
            matched.append(dict(result, cases=cases, limit_pair=True))
    return matched


def _number(value):
    if value is None:
        return "—"
    shown = f"{value:,.3f}".rstrip("0").rstrip(".")
    if value != _HIT_DAMAGE_CAP and shown == f"{_HIT_DAMAGE_CAP:,}":
        return ("<" if value < _HIT_DAMAGE_CAP else ">") + shown
    return shown


def packet_details(measures):
    """Use the same bounded, versioned pages as other text-only calculations."""
    pages = [dict(t, id=TABLE_ID, appendix=True) for t in measures.tables
             if t["id"].startswith("measured-packet-") and t.get("rows")]
    if not pages:
        return None
    first, *rest = pages
    if rest:
        first["more_pages"] = rest
    return first


def _packet_label(label, enabled):
    """Drop only a trailing switch annotation agreeing with the tool's flag."""
    switch = r"(?:开启?限伤|限伤开启?|有限伤)" if enabled else r"(?:关闭?限伤|限伤关闭?|无限伤|不限伤)"
    match = re.fullmatch(r"(.+?)(?:\s*[(（]\s*|\s*[·｜|]\s*|\s+)" + switch + r"\s*[)）]?", label)
    return match[1].strip() if match and match[1].strip() else label


def measured_tables(results, grid, metric):
    """Use raw measurements; order follows the original submissions."""
    tables = []
    samples = []
    comparisons = {}
    fixed = []
    limits = []
    enabled = {r.get("hit_limit", True) for r in results}
    note = (
        "每段单独判定。达到 300,000 时整段取消，实际扣血为 0。"
        if enabled == {True}
        else "未开启单段限伤。"
        if enabled == {False}
        else "按各行对应的限伤条件分别结算。"
    )
    for result in results:
        for case in result.get("cases", []):
            label = case["label"]
            inputs = case.get("calculation_inputs")
            key = _static_key(inputs, True) if grid.limits and grid.layers and inputs else None
            if len(enabled) > 1:
                label += "（限伤）" if result.get("hit_limit", True) else "（不限伤）"
            if metric == "hit" and not result.get("max_x"):
                for target, x, before, at in case.get("rows", []):
                    fixed.append(
                        [
                            label + " · " + target,
                            _number(case["panel"]),
                            _number(at if x == 0 else before),
                            _number(0 if x == 0 else before),
                        ]
                    )
            for g in case.get("samples_by_target", []):
                for x, raw, hp in g["x_before_cap_actual"]:
                    samples.append([label + " · " + g["target"], str(x), _number(raw), _number(hp)])
                    if grid.limits and grid.layers:
                        base = _packet_label(case["label"], result.get("hit_limit", True))
                        identity = (base, g["target"], x, key, raw)
                        comparisons.setdefault(identity, {})[result.get("hit_limit", True)] = hp
            if metric == "cap" and case.get("varies") and result.get("hit_limit", True):
                for target, x, before, at in case["rows"]:
                    limits.append(
                        [
                            label + " · " + target,
                            str(x) if x is not None else f"至{result['max_x']}未达",
                            _number(before),
                            _number(at),
                        ]
                    )

    def table(key, title, headers, rows, note):
        unique = [list(row) for row in dict.fromkeys(map(tuple, rows))]
        for start in range(0, len(unique), 18):
            tables.append(
                dict(
                    id=f"measured-packet-{key}-{start}",
                    kind="table",
                    title=title,
                    headers=headers,
                    rows=unique[start : start + 18],
                    note=note,
                )
            )

    if comparisons and not grid.missing() and all(
            key[3] and len(values) == 2 for key, values in comparisons.items()):
        columns = ["判定伤害", "关闭实扣", "开启实扣"] if grid.show_raw else ["关闭限伤", "开启限伤"]
        rows = [[label + " · " + target, str(x), *([_number(raw)] if grid.show_raw else []),
                 _number(values[False]), _number(values[True])]
                for (label, target, x, _, raw), values in comparisons.items()]
        table("sample", "逐档单段实伤", ["伤害段与目标", "层数", *columns], rows,
              "关闭限伤时的扣血量就是判定伤害。开启后，单段达到 300,000 就会整段取消。")
    elif samples:
        table("sample", "逐档单段伤害", ["伤害段与目标", "层数" if grid.layers else "输入值", "判定伤害", "实际扣血"], samples, note)
    pairs = grid.python_pairs()
    if pairs:
        columns = ["伤害段"] + (["层数"] if grid.layers else []) + ["关闭限伤", "开启限伤"]
        rows = [
            [form + segment or "单段"] + ([str(x)] if x is not None else []) + [_number(off), _number(on)]
            for (form, segment, x), (off, on) in pairs.items()
        ]
        table("pair", "按本题公式计算的单段实伤", columns, rows,
              "两列均为实际扣血。开启限伤后，单段达到 300,000 就会整段取消。")
    if fixed and (grid.forms or grid.segments or grid.limits):
        table(
            "hit",
            "各段独立结算",
            ["伤害段与目标", "面板攻击", "判定伤害", "实际扣血"],
            fixed,
            "每行只计一次命中。" + note,
        )
    if samples or pairs or fixed:
        table("sum", "各段合计", grid.total_headers(), grid.totals(),
              "各段先分别判定是否取消，再加总实际扣血。")
    if limits and (samples or len(limits) > 1):
        table(
            "limit",
            "首次达到限伤的输入值",
            ["伤害段与目标", "首次取消", "前一档或末档", "取消前伤害"],
            limits,
            "未达时显示扫描末档伤害。在输入值 0 即取消时没有前一档。",
        )
    return MeasuredTables(tables, set(), "单段独立结算。") if tables else None
