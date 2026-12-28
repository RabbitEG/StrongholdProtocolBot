"""Check claims about simulation repetitions against actual battle records.

This does not decide whether a model itself has randomness. A fixed seed makes
one run reproducible, but does not establish the absence of random outcomes.
"""

from collections import defaultdict
import json
import re


_HYPOTHETICAL = re.compile(r"如果|假如|假设|若|假定|例如|比如|举例|理论上|假想|设想|理想条件|(?:^|，)如(?:采用|使用|运行|增加|补测|换成|改用)")
_UNPROVEN = re.compile(r"无法|不能|尚未|未能|不足以|不应|难以|不能够|尚不能|不代表|不意味着|不能证明|没有证据|尚无证据|未验证|待验证|不可断言|不一定|未知|无法确定|尚不清楚")
_CERTAIN = re.compile(
    r"(?:无|没有|不存在|不会有|没有任何|完全没有|零)(?:任何)?(?:随机性|随机波动|随机误差|随机影响|随机因素|样本波动)"
    r"|(?:完全|绝对|肯定|必然|一定)(?:不受|不受任何)(?:随机|概率)"
    r"|(?:确定|证明|证实|确认)(?:了|该结果|结果)?(?:完全)?(?:无|没有|不存在)(?:随机性|随机波动|随机误差)"
    r"|(?:跨|不同|所有|全部|各个?)(?:随机)?种子(?:均|都|下均|下都)?(?:稳定|始终|永远|必然|一定)(?:反超|领先|更高|获胜|更强|相同)"
    r"|(?:稳定|必然|一定)(?:反超|领先|获胜|胜出)[^。；;\n]{0,12}(?:随机|概率|种子)"
    r"|(?:置信区间|随机波动范围|随机误差范围|样本波动范围|标准误|标准差)(?:为|是|约|[:：=])\s*[±+\-]?\d"
)
_COUNT = re.compile(
    r"(?:每(?:组|种配置|种方案|个方案|个配置|档|种情况)|各(?:组|方案|配置|档)|每个实验)"
    r"[^。；;\n]{0,12}?(?:进行|运行|模拟|使用|重复|测了|测|采样)?\s*(\d+)\s*"
    r"(?:个(?:随机)?种子|次(?:独立)?(?:仿真|模拟|试验|试次)|场(?:独立)?(?:仿真|模拟|战斗))"
    r"|(?:使用|采用|选用|测试|实测|测了|运行|跑了|基于|共计|共|含)\s*(\d+)\s*"
    r"(?:个(?:不同|独立|随机)?种子|次独立(?:仿真|模拟|试验|试次)|场独立(?:仿真|模拟|战斗))"
    r"|(?:样本量|独立种子数|随机种子数|种子数量)(?:为|是|共|[:：=])\s*(\d+)"
)
_SEED_ID = re.compile(
    r"(?:种子|seed)\s*[:：=]?\s*(\d+)(?![\d./、~～-])\s*(?:单场|单次|一场|实测|下(?:的|，|,|。|$))", re.I
)


def _identity(result, plan, point, fight):
    """Keep different setups distinct even when a seed value is shared."""
    target = fight.get("target")
    fields = {
        "model": result.get("model"), "metric": result.get("metric"),
        "clock": result.get("clock"), "rules": result.get("rules"),
        "rules_revision": result.get("rules_revision"), "version": result.get("version"),
        "window_s": result.get("window_s"), "lock_layers": result.get("lock_layers"),
        "target": (result.get("targets") or {}).get(target, target),
        "roster": plan.get("roster"), "focus": plan.get("focus"),
        "layers": plan.get("layers"), "positions": (plan.get("placements") or {}).get(target),
        "effective_output_s": plan.get("effective_output_s"),
        "warmup_s": plan.get("warmup_s"), "output_windows_s": plan.get("output_windows_s"),
        "x": point.get("x"), "bonds": point.get("bonds"),
    }
    try:
        return json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None


def _sample_groups(results):
    groups = defaultdict(set)
    for result in results if isinstance(results, (list, tuple)) else ():
        if (not isinstance(result, dict) or result.get("error") or result.get("warnings")
                or not (result.get("complete") is True or result.get("_partial_verified") is True)):
            continue
        seeds = result.get("seeds")
        if not isinstance(seeds, list) or not seeds or any(type(seed) is not int for seed in seeds):
            continue
        for plan in result.get("plans", ()):
            if not isinstance(plan, dict):
                continue
            for point in plan.get("points", ()):
                if not isinstance(point, dict) or point.get("complete") is False:
                    continue
                for fight in point.get("fights", ()):
                    if not isinstance(fight, dict) or fight.get("warnings"):
                        continue
                    values = fight.get("seed_values")
                    if not isinstance(values, list) or len(values) != len(seeds):
                        continue
                    key = _identity(result, plan, point, fight)
                    if key is not None:
                        groups[key].update(seeds)
    return groups


def conflict(text, results):
    """Return a correction prompt only for direct unsupported sample claims.

    Samples are counted per identical setup, not by the number of battle rows
    or by pooling unrelated targets. Unknown/partial data produces no claim.
    """
    if not isinstance(text, str):
        return ""
    groups = _sample_groups(results)
    if not groups:
        return ""
    largest = max(map(len, groups.values()))
    sampled = set().union(*groups.values())
    total = len(sampled)
    for clause in re.split(r"[。；;！？!?\n]", text):
        if not clause or _HYPOTHETICAL.search(clause) or _UNPROVEN.search(clause):
            continue
        if largest < 2 and _CERTAIN.search(clause):
            return "目前每组最多只有一个独立种子，不能据此断言没有随机性、稳定反超或给出随机波动范围。请注明单次结果，必要时增加种子复测。"
        for match in _SEED_ID.finditer(clause):
            if int(match.group(1)) not in sampled:
                return f"种子 {match.group(1)} 未出现在已核实的实测记录中，请核对种子或补测。"
        for match in _COUNT.finditer(clause):
            count = int(next(x for x in match.groups() if x is not None))
            per_case = bool(re.match(r"每|各|样本量|独立种子数|随机种子数|种子数量", match.group()))
            observed = largest if per_case else total
            if count > observed:
                scope = "同条件实验最多" if per_case else "本次实验共"
                return f"已核实的{scope}有 {observed} 个独立种子，不能称实测了 {count} 个。请修正样本数，或补测后再报告。"
    return ""
