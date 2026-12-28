"""Check unambiguous prose claims against actual static per-hit calculations."""

from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
import re

from .count_words import HAN_COUNT, count_value
from .packet_evidence import compares_limits, stated_limit, limit_label
from .round15_bosses import _HIT_DAMAGE_CAP


_NUMBER = r"(?<![\d.,～~至到\-/])(\d+(?:\.\d+)?)(?![\d.,])"
_CAP = r"(?:限伤|单段上限|伤害上限|30万|30w|300000)"
_NEG = re.compile(r"未|没有|尚未|并未|不会|不曾|不触发|不达到|不能触发|无法触发|还没|没触发|没达到|没限伤")
_HEDGE = re.compile(
    r"可能|也许|假如|如果|假设|推测|不确定|待验证|例如|比如|示例|并非|并不是|不代表|不意味着|无视限伤|不受限伤|不吃限伤|未满|不足|不到|低于|(?:没有|未|没|不)超过"
)


def _mentions(text, labels):
    """Longest non-overlapping names first, so 械外甲 doesn't also select 械."""
    matches = []
    occupied = set()
    for label in sorted(labels, key=len, reverse=True):
        if not label:
            continue
        for m in re.finditer(re.escape(label), text):
            pos = set(range(m.start(), m.end()))
            if occupied.isdisjoint(pos):
                matches.append((m.start(), label))
                occupied.update(pos)
    return {label for _, label in matches}


def _catalog(results):
    cases = defaultdict(list)
    for result in results if isinstance(results, (list, tuple)) else ():
        if not isinstance(result, dict) or result.get("error") or not isinstance(result.get("cases"), list):
            continue
        for row in result["cases"]:
            if not isinstance(row, dict) or not isinstance(row.get("label"), str) or not row["label"].strip():
                continue
            label = row["label"].strip()
            signature = json.dumps(
                {k: row.get(k) for k in ("calculation_inputs", "panel", "raw_attack", "rows")},
                sort_keys=True,
                ensure_ascii=False,
            )
            entry = {"data": row, "max_x": result.get("max_x"), "signature": signature,
                     "hit_limit": result.get("hit_limit", True)}
            if not any(
                old["signature"] == signature and old["max_x"] == entry["max_x"] for old in cases[label]
            ):
                cases[label].append(entry)
    return cases


def _select_targets(rows, text):
    names = {
        name
        for row in rows
        if isinstance(row, list) and len(row) >= 4 and isinstance(row[0], str)
        for name in row[0].split("/")
        if name
    }
    chosen = _mentions(text, names)
    if not chosen:
        return rows
    return [row for row in rows if isinstance(row, list) and row and chosen.intersection(row[0].split("/"))]


def _approximate(clause, match):
    # The 约 in 盟约 is part of the subject, not a qualifier on the number.
    return bool(re.search(r"(?:大约|大概|(?<![盟副主契])约)(?:为|是|在|有|第)?\s*$", clause[:match.start(1)])
                or re.match(r"\s*(?:左右|上下|附近)", clause[match.end():]))


def _layer_claim(clause):
    if not re.search(_CAP, clause, re.I) or _HEDGE.search(clause):
        return None
    if re.search(r"(?:不需要|无需|不到|不足|不必)\s*\d", clause):
        return None
    match = re.search(_NUMBER + r"\s*层", clause)
    neg = bool(_NEG.search(clause))
    if not match:
        # “未限伤” can describe a sampled point rather than the whole scan.
        # Without a numerical layer, only explicit whole-range claims qualify.
        return (
            ("unreached", None, False)
            if neg and re.search(r"整个(?:扫描)?(?:范围|区间)|全(?:部)?扫描(?:范围|区间)", clause)
            else None
        )
    if len(re.findall(r"\d+(?:\.\d+)?\s*层", clause)) > 1:
        return None
    # A numeric range or list is not a precise single condition.
    prefix, suffix = clause[: match.start(1)], clause[match.end() :]
    if re.search(r"\d\s*(?:[～~至到/\-,，]|和|与|、)$", prefix) or re.match(
        r"\s*(?:[～~至到/\-,，]|和|与|、)\s*\d", suffix
    ):
        return None
    value = float(match.group(1))
    if not value.is_integer():
        return None
    # “900层以下未限伤” describes x < 900, not x = 900.
    below = bool(re.match(r"\s*(?:以?下|之前|以内)", suffix))
    # Words like “从结果看” or “开始计算后” do not identify the first
    # crossing. Only tie a first-crossing marker to this very layer number.
    exact = bool(
        re.search(
            r"(?:首次|首个|首度|第一次|起始|最低|临界)(?:触发|达到|出现|被|发生|取消|限伤|的|层数|输入值|在|为|是|等于|从|于|约|第|\s){0,16}$",
            prefix,
        )
        or re.search(r"(?:从|自)(?:约|大约)?(?:第)?\s*$", prefix)
        or re.match(r"\s*(?:时)?(?:开始|首次|首个|首度|第一次|起(?:就|才|开始|触发|限伤|达到|被)?)", suffix)
    )
    approx = _approximate(clause, match)
    return ("not_at" if neg else "at", int(value), exact, below, approx)


def _amount_claim(clause, metric):
    if _HEDGE.search(clause):
        return None
    clause = re.sub(r"(?<![\d.,])[1-9]\d{0,2}(?:,\d{3})+(?![\d,])",
                    lambda m: m[0].replace(",", ""), clause)
    if metric == "panel":
        match = re.search(
            r"(?:面板攻击力|攻击力面板|最终攻击力|面板)(?:为|是|约|达到|等于|[:：=])?\s*"
            + _NUMBER
            + r"\s*(万|w)?(?!\s*[%％])",
            clause,
            re.I,
        )
        kind = "panel"
    else:
        if stated_limit(clause) is not None:
            clause = re.sub(r"(?<![多少减差计实总际])扣血", "实际扣血", clause)
        match = re.search(
            r"(?:取消前(?:判定)?伤害|限伤判定(?:值|伤害)?|判定伤害|实际(?:造成的)?伤害|实伤|实际扣血)"
            r"(?:为|是|达到|等于|[:：=])?(?:正好|刚好|恰好|大?约|大概)?(?:为|是)?\s*"
            + _NUMBER + r"\s*(万|w)?(?!\s*[%％])",
            clause,
            re.I,
        )
        kind = ("pre" if re.search(r"取消前|判定", match.group(0)) else "actual") if match else None
    if not match:
        return None
    if re.match(r"\s*(?:[×*÷+/＝=]|减去|乘以)", clause[match.end() :]):
        return None  # an operand of the calculation, not the reported amount
    try:
        amount = Decimal(match.group(1)) * (10000 if match.group(2) else 1)
    except InvalidOperation:
        return None
    return kind, float(amount), _approximate(clause, match)


def _current_statements(text):
    # Preserve conditions across commas. A hypothetical alternate target may
    # legitimately have the opposite hit-limit result in the same report.
    try:
        fields = json.loads(text)
    except (ValueError, RecursionError):
        fields = None

    def prose(value, depth=0):
        if depth > 8:
            return
        if isinstance(value, str):
            yield value
        if isinstance(value, (dict, list)):
            for part in value.values() if isinstance(value, dict) else value:
                yield from prose(part, depth + 1)

    if isinstance(fields, (dict, list)):
        text = "\n".join(prose(fields))
    return "\n".join(
        part
        for part in re.split(r"[。\n！？!?]|\\n", text)
        if not re.search(
            r"(?:若|假设|如果|假如|倘若|改为|换成|换作|另一个|另一种|反过来|作为对照|举例|上一题)", part
        )
    )


_POINT = r"\d{1,16}(?:\.\d+)?[万wW]?"
_SUM = re.compile(r"合计(?:实际扣血|扣血|实伤|伤害)?(依次|分别|都|均)?(?:为|是|=|：)?"
                  rf"({_POINT}(?:、{_POINT})*)(?:点|伤害|点伤害)?$")


def sampled_conflict(grid, text):
    """Check explicit HP claims only when both the layer and limit state are known."""
    if not grid.limits or not (amounts := grid.amounts()):
        return ""
    for sentence in re.split(r"[；;\n]", _current_statements(text)):
        if _HEDGE.search(sentence) or re.search(r"差值|判定|取消前|增量|限伤前", sentence):
            continue
        limit, layers = None, [] if grid.layers else [None]
        for clause in re.split(r"，|(?<!\d),|,(?!\d)", re.sub(r"[\s*]", "", sentence)):
            if "限伤" in clause:
                limit = stated_limit(clause)
            if "层" in clause:
                listed = re.findall(r"(?<![\d./,、~～至到约-])(\d{1,4}(?:、\d{1,4})*)层"
                                    r"(?!以?[上下内外]|之前|之后|左右|附近|起|至|到)", clause)
                layers = list(map(int, listed[0].split("、"))) if len(listed) == 1 else []
            if limit is None:
                continue
            name = "合计"
            clause = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", clause)
            if match := _SUM.search(clause):
                values = [float(token.rstrip("万wW")) * (10000 if token[-1] in "万wW" else 1)
                          for token in match[2].split("、")]
                if match[1] in ("都", "均") and len(values) == 1:
                    if count := re.search(rf"({HAN_COUNT}|\d{{1,3}})档", clause):
                        if count_value(count[1]) != len(grid.layers):
                            continue
                        layers = grid.layers
                    values *= len(layers)
                if len(values) != len(layers):
                    continue
            elif len(layers) == 1 and len(names := re.findall(rf"第({HAN_COUNT}|\d)段", clause)) == 1:
                name = f"第{count_value(names[0])}段"
                claim = _amount_claim(clause, "hit")
                if not claim or claim[0] != "actual" or claim[2] or "合计" in clause:
                    continue
                values = [claim[1]]
            else:
                continue
            for x, value in zip(layers, values):
                expected = amounts.get((name, x, limit))
                if expected is not None and abs(float(expected) - value) > max(0.011, value * 1e-5):
                    amount = f"{expected:,.3f}".rstrip("0").rstrip(".")
                    point = f"{x}层" if x is not None else ""
                    return f"{limit_label(limit)}时，{point}{name}扣血为{amount}，请核对逐段结算表。"
    return ""


def conflict(results, text, metric):
    """Flag direct claims that disagree with all matching measured cases.

    Narrow an explicit limit setting before checking label ambiguity.
    Unstated targets retain all target alternatives.
    """
    if not isinstance(text, str) or metric not in ("cap", "hit", "panel"):
        return ""
    catalog = _catalog(results)
    if not catalog:
        return ""
    text = _current_statements(text)
    last_label = None
    limit = None
    last_was_heading = False
    for clause in re.split(r"([。；;！？?!\n]|(?<!\d)[，,]|[，,](?!\d))", text.replace("**", "")):
        if clause in "，,。；;！？?!\n":
            if clause not in "，," and not last_was_heading:
                last_label = None
                limit = None
            continue
        clause = clause.strip()
        if not clause:
            continue
        if metric == "hit" and "限伤" in clause:
            if compares_limits(clause):
                limit = None
            elif (setting := stated_limit(clause)) is not None:
                limit = setting
        names = _mentions(clause, catalog)
        last_was_heading = len(names) == 1 and clause.strip(" :：#|-") in names
        if len(names) > 1:
            last_label = None
            continue
        if names:
            label = next(iter(names))
            last_label = label
        elif last_label:
            label = last_label
        elif len(catalog) == 1:
            label = next(iter(catalog))
        else:
            continue
        entries = catalog[label]
        if limit is not None:
            entries = [e for e in entries if e["hit_limit"] is limit]
        if len(entries) != 1:
            continue
        entry = entries[0]
        case = entry["data"]
        max_x = entry["max_x"]
        if metric == "cap":
            if not isinstance(max_x, int) or max_x < 1:
                continue
            rows = _select_targets(case.get("rows", []), clause)
            claim = _layer_claim(clause)
            if not rows or not claim:
                continue
            inconsistent = []
            for row in rows:
                if (
                    not isinstance(row, list)
                    or len(row) < 4
                    or row[1] is not None
                    and type(row[1]) is not int
                ):
                    inconsistent = []
                    break
                threshold = row[1]
                if claim[0] == "unreached":
                    inconsistent.append(threshold is not None)
                    continue
                _, x, exact, below, approx = claim
                if below and claim[0] == "not_at":
                    inconsistent.append(threshold is not None and threshold < x)
                elif claim[0] == "not_at":
                    inconsistent.append(threshold is not None and threshold <= x)
                elif threshold is None:
                    inconsistent.append(x <= max_x)
                elif exact:
                    allowance = max(1, round(x * 0.01)) if approx else 0
                    inconsistent.append(abs(threshold - x) > allowance)
                else:
                    inconsistent.append(x < threshold)
            if inconsistent and all(inconsistent):
                return f"{label}的限伤层数或未达限伤表述与已算结果不符，请区分目标状态并按计算结果修订。"
        else:
            claim = _amount_claim(clause, metric)
            if not claim:
                continue
            kind, reported, approx = claim
            if metric == "panel":
                if max_x and case.get("panel_end") != case.get("panel"):
                    continue
                expected = case.get("panel")
                values = [expected] if type(expected) in (int, float) else []
            else:
                # A varying scan is not a fixed hit, even if the text quotes one value.
                if max_x and case.get("varies") is not False:
                    continue
                rows = _select_targets(case.get("rows", []), clause)
                values = []
                for row in rows:
                    if not isinstance(row, list) or len(row) < 4:
                        continue
                    expected = (
                        (row[3] if row[1] is not None else row[2])
                        if kind == "pre"
                        else (0 if row[1] is not None else row[2])
                    )
                    if type(expected) in (int, float):
                        values.append(expected)
            tolerance = max(0.011, abs(reported) * (0.01 if approx else 0.00001))
            if metric == "hit" and entry["hit_limit"] and not approx and values:
                values = [v for v in values if (v >= _HIT_DAMAGE_CAP) == (reported >= _HIT_DAMAGE_CAP)]
                if not values:
                    return f"{label}的数值跨过了单段限伤线。达到 {_HIT_DAMAGE_CAP:,} 时整段取消，请核对判定伤害与实际扣血。"
            if values and all(abs(value - reported) > tolerance for value in values):
                return f"{label}的数值与已算结果不符，请区分限伤判定值和实际扣血并修订。"
    return ""
