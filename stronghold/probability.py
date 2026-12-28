"""Exact finite-pool probabilities for an explicitly specified sampling rule."""

from math import comb


def display_probability(p, *, miss=None):
    """Keep endpoints and the side of a whole-percent threshold distinguishable."""
    if 0 < p < .0001:
        return "<0.01%"
    if .9999 < p < 1 or (p == 1 and miss and miss > 0):
        return ">99.99%"
    text = f"{p:.2%}"
    if text.endswith(".00%") and abs(100*p - round(100*p)) > 1e-10:
        for digits in (4, 6, 8, 10):
            text = f"{p:.{digits}%}"
            if float(text[:-1]) != round(100*p):
                break
    return text


DRAW_TOOL = {
    "type": "function",
    "name": "calculate_draw_probability",
    "description": "按等概率无放回抽样计算命中概率和期望。候选池大小、目标数、抽取数由已核实的规则或题设给出。",
    "strict": False,
    "parameters": {
        "type": "object",
        "properties": {
            "population": {"type": "integer", "minimum": 1, "maximum": 1000},
            "targets": {"type": "integer", "minimum": 0},
            "draws": {"type": "integer", "minimum": 0},
            "at_least": {"type": "integer", "minimum": 0, "description": "所需至少命中的目标数，默认 1。"},
        },
        "required": ["population", "targets", "draws"],
        "additionalProperties": False,
    },
}


def calculate_draw_probability(*, population: int, targets: int, draws: int, at_least: int = 1) -> dict:
    if not all(type(value) is int for value in (population, targets, draws, at_least)):
        raise ValueError("抽样池、目标数、抽取数和命中门槛应为整数")
    if not 1 <= population <= 1000 or not 0 <= targets <= population or not 0 <= draws <= population or at_least < 0:
        raise ValueError("抽样池须在 1 到 1000 之间，目标数和抽取数须在池的范围内")

    total = comb(population, draws)
    minimum_hits = max(at_least, draws - (population - targets))
    hit_outcomes = sum(
        comb(targets, hits) * comb(population - targets, draws - hits)
        for hits in range(minimum_hits, min(targets, draws) + 1)
    )
    return {
        "model": "等概率无放回抽样",
        "population": population,
        "targets": targets,
        "draws": draws,
        "at_least": at_least,
        "probability": hit_outcomes / total,
        "probability_pct": 100 * (hit_outcomes / total),
        "expected_hits": draws * targets / population,
    }
