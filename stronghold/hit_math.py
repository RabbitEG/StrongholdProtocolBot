"""The scanner and the displayed working use the same Decimal arithmetic."""
from decimal import Decimal as D, ROUND_CEILING

from .covenants import evaluate_covenant
from .round15_bosses import _HIT_DAMAGE_CAP as CAP


def number(x):
    x = D(str(x))
    s = format(x, ",f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def step(steps, label, expression, result, *, highlight=False):
    if steps is None:
        return
    exact = number(result)
    # Never round a near miss to the cancellation threshold.
    rounded = abs(result) >= 1 and abs(result - CAP) >= D("0.01") and len(exact.split(".")[-1]) > 8 and "." in exact
    rhs = f"{result:,.2f}" if rounded else exact
    steps.append([label, expression + (" ≈ " if rounded else " = ") + rhs, highlight])


PARTS = dict(type="array", minItems=1, maxItems=8, items=dict(
    type="object", additionalProperties=False, required=["name", "pct"], properties={
        "name": dict(type="string", maxLength=16), "pct": dict(type="number", minimum=-100, maximum=1e6)}))
SUPPORT = dict(type="object", additionalProperties=False, required=["name", "attack", "rate_pct"], properties={
    "name": dict(type="string", maxLength=24), "attack": dict(type="number", minimum=0, maximum=1e9),
    "bonus_parts": PARTS, "rate_pct": dict(type="number", minimum=0, maximum=1000),
    "kazimierz_layers": dict(type="integer", minimum=0, maximum=1000000),
    "deployments": dict(type="integer", minimum=0, maximum=1000000)},
    description="全批共用的一名鼓舞来源。attack为其加成前攻击，bonus_parts不含卡西米尔。来源享受卡西米尔时同时填层数和已生效部署次数。")


def bonuses(parts):
    if not isinstance(parts, list) or not 1 <= len(parts) <= 8:
        raise ValueError("bonus_parts 需要 1 至 8 项加攻来源")
    total = D(0)
    for p in parts:
        if (not isinstance(p, dict) or set(p) != {"name", "pct"} or not isinstance(p["name"], str)
                or not 1 <= len(p["name"].strip()) <= 16 or type(p["pct"]) not in (int, float)
                or not -100 <= p["pct"] <= 1e6):
            raise ValueError("每项加攻需要 name 和 pct 百分数")
        total += D(str(p["pct"]))
    if total < -100:
        raise ValueError("加攻合计不能低于 -100%")
    return total


def support_spec(data):
    if (not isinstance(data, dict) or data.keys() - SUPPORT["properties"].keys()
            or not isinstance(data.get("name"), str) or not 1 <= len(data["name"].strip()) <= 24
            or type(data.get("attack")) not in (int, float) or not 0 <= data["attack"] <= 1e9
            or type(data.get("rate_pct")) not in (int, float) or not 0 <= data["rate_pct"] <= 1000):
        raise ValueError("请核实鼓舞来源、攻击力与鼓舞百分数")
    if "bonus_parts" in data:
        bonuses(data["bonus_parts"])
    if not data.keys() & {"deployments", "kazimierz_layers"}:
        return dict(data)
    if any(type(data.get(k)) is not int or not 0 <= data[k] <= 1000000 for k in ("deployments","kazimierz_layers")):
        raise ValueError("请同时提供卡西米尔层数与有效部署次数")
    rule = evaluate_covenant(covenant="卡西米尔", layers=data["kazimierz_layers"], member_count=3)["base"]
    return dict(data, per=rule["attack_increase_per_deployment_percent"], cap_pct=rule["attack_increase_cap_percent"])


def inspire(spec, count=None, steps=None):
    terms = spec.get("bonus_parts", [])
    total = bonuses(terms) if terms else D(0)
    if "per" in spec:
        n = spec["deployments"] if count is None else count
        added = min(n * spec["per"], spec["cap_pct"])
        total += D(str(added))
        if steps is not None:
            steps.append([f'卡西米尔 {spec["kazimierz_layers"]} 层 · {n} 次有效部署',
                          f'min({n} × {spec["per"]}%, {spec["cap_pct"]}%) = {added}%', False])
    base, rate = D(str(spec["attack"])), D(str(spec["rate_pct"]))
    attack = base * (1 + total/100)
    if steps is not None:
        if terms:
            terms_text = " ＋ ".join(number(i["pct"]) + "%" for i in terms)
            if "per" in spec:
                terms_text += f" ＋ {added}%"
            steps.append(["、".join(i["name"] for i in terms) + ("、卡西米尔" if "per" in spec else ""),
                          f"{terms_text} = {number(total)}%", False])
        step(steps, spec["name"] + " · 当前攻击力", f"{number(base)} × (1 ＋ {number(total)}%)", attack)
        step(steps, "获得的攻击鼓舞", f"{number(attack)} × {number(rate)}%", attack*rate/100, highlight=True)
    return attack * rate/100


def panel(p, x):
    base = p["attack"] + p.get("attack_step", 0) * x
    bonus = p.get("bonus_pct", D(0)) + p.get("bonus_step_pct", 0)*x
    return base * (1 + bonus/100) + p.get("final_flat", 0)


def mitigation(p, stat):
    target = max(D(0), D(str(stat)) - p.get("target_flat_reduction", 0))
    target *= 1 - p.get("target_pct_reduction", D(0))/100
    effective = max(D(0), target - p.get("ignore_flat", 0))
    effective *= 1 - p.get("ignore_pct", D(0))/100
    return target, effective


def damage(p, x, kind, effective, kjerag, ratio):
    raw = panel(p, x) * p.get("scale", 1) + p.get("pre_mitigation_flat", 0)
    if kind == "physical":
        raw = max(raw / 20, raw - effective)
    elif kind in ("arts", "elemental"):
        raw = max(raw / 20, raw * (1 - effective / 100))
    return raw * kjerag * p.get("amp", 1) * (p.get("factor", 1) + p.get("factor_step", 0)*x) * D(ratio)


def deployments(spec, cases, defense, resistance, elemental_resistance, limit):
    """One declared attack under fixed conditions. Never sum ungrouped alternatives."""
    if "per" not in spec or (defense is None and resistance is None and elemental_resistance is None):
        return []
    end = int((D(str(spec["cap_pct"])) / D(str(spec["per"]))).to_integral_value(rounding=ROUND_CEILING))
    if end > 40:
        return []
    groups = {}
    for i, case in enumerate(cases):
        if case.get("strike"):
            groups.setdefault(case["strike"], []).append(i)
    output = []
    for group, indexes in groups.items():
        if len(indexes) > 8:
            raise ValueError("同次命中最多列 8 个独立伤害段")
        segments = []
        for i in indexes:
            src = cases[i]["calculation_inputs"]
            kind = src["kind"]
            if kind == "panel":
                raise ValueError("面板不能计入同次命中")
            p = {k:D(v) for k,v in src["parameters"].items()}
            stat = {"physical":defense, "arts":resistance, "elemental":elemental_resistance or 0, "true":0}[kind]
            effective = mitigation(p, stat)[1]
            segments.append((p, kind, effective, D(src["kjerag_multiplier"])))
        identities = {(cases[i].get("转职配装"), cases[i].get("cold"), cases[i].get("kjerag_layers"))
                      for i in indexes}
        if len(identities) != 1 or len({panel(p,0) for p,*_ in segments}) != 1:
            raise ValueError("同次命中的鼓舞对照需要同一攻击面板，其他方案请另填 strike")
        samples = []
        for n in range(end+1):
            bonus = inspire(spec, n)
            values = [damage(dict(p, final_flat=bonus), 0, kind, effective, kj, 1)
                      for p,kind,effective,kj in segments]
            actual = [D(0) if limit and v >= CAP else v for v in values]
            samples.append([n, float(bonus), [float(v) for v in actual], float(sum(actual))])
        output.append(dict(label=group, indexes=indexes, samples=samples))
    return output
