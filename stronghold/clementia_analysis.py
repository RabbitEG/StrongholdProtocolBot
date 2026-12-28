"""Prepare comparisons for the common 40 agility versus elite choice."""

from .battle_clock import DEFAULT_WINDOW
from .calculator import DEFAULT_CLEMENTIA_TRIALS, clementia_agility_examples, clementia_tradeoff_inputs
from .round15_bosses import compare_round15_clementia_bosses
from .swallow_scan import calculate_swallow_sensitivity


_WINDOW_SECONDS = DEFAULT_WINDOW
_SWALLOW_SAMPLES = [4500, 4700, 4716, 4900]
PREPARED_ROUND15 = "prepared_round15_tradeoff"


def prepare_round15_tradeoff(layers: tuple[int, ...], *, trials: int = DEFAULT_CLEMENTIA_TRIALS) -> dict:
    plans = {side: {key: value for key, value in plan.items() if key != "erosion_threshold"}
             for side, plan in clementia_tradeoff_inputs().items()}
    scenarios = [(layers_, coverage) for layers_ in layers for coverage in (None, 20)]
    if not scenarios:
        scenarios = [(300, None), (700, None), (300, 39), (300, 20)]
    seed = 42
    return {
        "options": {"A": "普通克莱门莎，40 层灵巧覆盖", "B": "精锐克莱门莎，保持现有覆盖"},
        "skill_start_s": {side: inputs["start_time_s"] for side, inputs in plans.items()},
        "battle_duration_s": _WINDOW_SECONDS,
        "trials": trials,
        "seed": seed,
        "assumptions": [
            "终极模拟第 15 回合六种隐秘核心，逐领袖展示。",
            "示例攻击面板普通840、精锐954，已含满养成加成，潜能1，两边吞噬加攻4700。",
            "零秒部署，无额外回技、装备和队友联动。模拟固定领袖状态，按碎铳之簧全程在场处理铳的减伤。",
        ],
        "cases": [
            {
                "aegir_layers": layers_, "elite_agility_layers": coverage,
                "comparison": compare_round15_clementia_bosses(
                    plan_a=dict(plans["A"], aegir_layers=layers_),
                    plan_b=dict(plans["B"], aegir_layers=layers_,
                                **({"agility_layers": coverage} if coverage is not None else {})),
                    battle_duration_s=_WINDOW_SECONDS, trials=trials, seed=seed,
                    battle_checkpoints_s=[0, 17, 31, 45, 60, 90, 105, 120, 180, 210, _WINDOW_SECONDS],
                ),
            }
            for layers_, coverage in scenarios
        ],
    }


def prepare_clementia_tradeoff(layers: tuple[int, ...], *, trials: int = DEFAULT_CLEMENTIA_TRIALS) -> tuple[dict, list[dict]]:
    examples = clementia_agility_examples(layers, trials=trials, battle_duration_s=_WINDOW_SECONDS)
    plan_a, plan_b = (dict(examples["scenario_inputs"][side]) for side in ("A", "B"))
    for plan in (plan_a, plan_b):
        plan.pop("swallowed_attack", None)
    scans = []
    for case in examples["cases"]:
        if case["elite_agility_layers"] != 20:
            continue
        aegir = case["aegir_layers"]
        scan = calculate_swallow_sensitivity(
            plan_a=dict(plan_a, aegir_layers=aegir),
            plan_b=dict(plan_b, aegir_layers=aegir, agility_layers=20),
            swallowed_attack_values=_SWALLOW_SAMPLES, trials=trials, seed=examples["seed"],
        )
        scans.append({
            "aegir_layers": aegir,
            "elite_agility_layers": 20,
            "trials_per_plan_per_sample": trials,
            "battle_duration_s": scan["battle_duration_s"],
            "scope": scan["scope"],
            "noncrit_single_hit_thresholds": scan["noncrit_single_hit_thresholds"],
            "battle_dps_crossover_intervals": scan["battle_dps_crossover_intervals"],
            "samples": [
                {key: row[key] for key in ("swallowed_attack", "dps_delta_a_minus_b", "battle_dps_delta_a_minus_b",
                                          "battle_window_damage_delta_a_minus_b", "battle_dps_difference_se_upper_bound")}
                for row in scan["samples"]
            ],
        })
    return examples, scans
