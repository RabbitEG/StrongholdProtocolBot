"""Evaluate a bounded set of inputs with an existing local calculator."""

import json
from collections.abc import Callable, Collection
from math import isfinite

from .calculator import DEFAULT_CLEMENTIA_TRIALS, MAX_CLEMENTIA_TRIALS


MAX_CASES = 8
MAX_INPUT_CHARS = 16_000
MAX_SIMULATION_TRIALS = 2 * MAX_CLEMENTIA_TRIALS
_SIMULATOR = "simulate_clementia_s3"

SCENARIO_SCAN_TOOL = {
    "type": "function",
    "name": "scan_scenarios",
    "description": (
        "执行已声明的本地计算器，比较一个基准和最多八个有明确输入的情景。"
        "用数字指标的结果路径读数，例如 ['comparison', 0, 'damage']。"
        "只有各情景沿同一数值参数变化时才指定 scan_parameter。"
        f"克莱门莎仿真每组默认 {DEFAULT_CLEMENTIA_TRIALS} 次，每次扫描合计最多 {MAX_SIMULATION_TRIALS} 次。"
    ),
    "strict": False,
    "parameters": {
        "type": "object",
        "properties": {
            "calculator": {"type": "string", "description": "已提供的本地计算工具名称。"},
            "baseline": {"type": "object", "description": "传给该计算工具的基准输入。"},
            "cases": {
                "type": "array", "minItems": 1, "maxItems": MAX_CASES,
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string"},
                        "overrides": {"type": "object", "description": "替换基准的顶层参数。"},
                    },
                    "required": ["label", "overrides"],
                    "additionalProperties": False,
                },
            },
            "metric_path": {
                "type": "array", "minItems": 1, "maxItems": 8,
                "items": {"anyOf": [{"type": "string"}, {"type": "integer", "minimum": 0}]},
            },
            "metric_unit": {"type": "string"},
            "scan_parameter": {"type": "string", "description": "可选，基准中已明确的单一数值参数名。"},
        },
        "required": ["calculator", "baseline", "cases", "metric_path"],
        "additionalProperties": False,
    },
}


def _finite(value: object) -> bool:
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def _text(value: object, max_length: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= max_length


def _metric(result: dict, path: list[str | int]) -> int | float:
    if not isinstance(result, dict):
        raise ValueError("该计算工具没有返回结果对象")
    if result.get("error"):
        raise ValueError(str(result["error"])[:200])
    value = result
    for segment in path:
        if isinstance(value, dict) and isinstance(segment, str) and segment in value:
            value = value[segment]
        elif isinstance(value, list) and type(segment) is int and segment < len(value):
            value = value[segment]
        else:
            raise ValueError("计算结果没有该指标路径")
    if not _finite(value):
        raise ValueError("该指标没有有限数值")
    return value


def _evaluate(run_tool: Callable[[str, dict], dict], calculator: str, inputs: dict, path: list) -> dict:
    try:
        result = run_tool(calculator, inputs)
        if (calculator == _SIMULATOR and path[0] == "battle_window" and isinstance(result, dict)
                and result.get("battle_window", {}).get("incomplete_trials")):
            raise ValueError("有试次在战斗窗口内被截断，只能得到伤害下限")
        return {"value": _metric(result, path)}
    except (ArithmeticError, IndexError, KeyError, TypeError, ValueError) as error:
        return {"error": str(error)[:200] or type(error).__name__}


def _sampled_axis(parameter: str, baseline: dict, cases: list[dict]) -> dict:
    baseline_x = baseline["inputs"].get(parameter)
    if not _finite(baseline_x) or any(
        case["overrides"].keys() != {parameter} or not _finite(case["overrides"][parameter])
        for case in cases
    ):
        return {"scan_note": "采样顺序和跨越区间只适用于基准和各情景明确且只改变同一数值参数的比较。"}

    samples = [{"x": baseline_x, "baseline": True, "absolute_change": 0}]
    for case in cases:
        sample = {"x": case["overrides"][parameter], "label": case["label"]}
        if "absolute_change" in case:
            sample["absolute_change"] = case["absolute_change"]
        samples.append(sample)
    if len({sample["x"] for sample in samples}) != len(samples):
        return {"scan_note": "扫描参数有重复取值。各情景仍可单独比较。"}

    samples.sort(key=lambda sample: sample["x"])
    brackets = []
    for left, right in zip(samples, samples[1:]):
        left_change = left.get("absolute_change")
        right_change = right.get("absolute_change")
        if left_change is not None and right_change is not None and (
            left_change < 0 < right_change or right_change < 0 < left_change
        ):
            brackets.append([left["x"], right["x"]])
    return {
        "sampled_axis": {
            "parameter": parameter,
            "samples": samples,
            "opposite_sign_brackets": brackets,
        },
    }


def run_scenario_scan(
    arguments: dict, *, run_tool: Callable[[str, dict], dict], allowed_tools: Collection[str],
) -> dict:
    """Compare sampled calculator outputs against the actual evaluated baseline."""
    fields = SCENARIO_SCAN_TOOL["parameters"]["properties"]
    if not isinstance(arguments, dict) or arguments.keys() - fields.keys():
        raise ValueError("情景比较参数必须是对象且不能包含未知字段")
    try:
        encoded = json.dumps(arguments, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        encoded.encode("utf-8")
    except (OverflowError, RecursionError, TypeError, ValueError):
        raise ValueError("情景比较只接受有限数值和 JSON 参数") from None
    if len(encoded) > MAX_INPUT_CHARS:
        raise ValueError(f"情景比较参数不能超过 {MAX_INPUT_CHARS} 字符")

    calculator = arguments.get("calculator")
    if not isinstance(calculator, str) or calculator == SCENARIO_SCAN_TOOL["name"] or calculator not in allowed_tools:
        raise ValueError("只能调用已允许的本地计算器")
    baseline = arguments.get("baseline")
    if not isinstance(baseline, dict) or not all(isinstance(key, str) for key in baseline):
        raise ValueError("基准必须是计算工具的参数对象")
    path = arguments.get("metric_path")
    if not isinstance(path, list) or not 1 <= len(path) <= 8 or not all(
        _text(key, 100) or type(key) is int and key >= 0 for key in path
    ):
        raise ValueError("指标路径需要 1–8 个字段名或非负整数索引")
    for name, limit in (("metric_unit", 24), ("scan_parameter", 80)):
        if name in arguments and not _text(arguments[name], limit):
            raise ValueError(f"{name} 必须是 1–{limit} 字符的非空文本")

    cases = arguments.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError(f"请提供 1–{MAX_CASES} 个比较情景")
    inputs = [baseline.copy()]
    labels = set()
    for case in cases:
        if not isinstance(case, dict) or case.keys() != {"label", "overrides"} or not _text(case["label"], 48):
            raise ValueError("每个情景必须提供名称和覆盖参数")
        label, overrides = case["label"], case["overrides"]
        if label in labels:
            raise ValueError("情景名称不能重复")
        if not isinstance(overrides, dict) or not overrides or not all(isinstance(key, str) for key in overrides):
            raise ValueError("每个情景需要至少一个顶层覆盖参数")
        labels.add(label)
        inputs.append({**baseline, **overrides})

    if calculator == _SIMULATOR:
        total_trials = 0
        for values in inputs:
            trials = values.setdefault("trials", DEFAULT_CLEMENTIA_TRIALS)
            if type(trials) is not int or not 1 <= trials <= MAX_CLEMENTIA_TRIALS:
                raise ValueError(f"每组仿真次数需要是 1 到 {MAX_CLEMENTIA_TRIALS:,} 的整数")
            total_trials += trials
        if total_trials > MAX_SIMULATION_TRIALS:
            raise ValueError(f"基准和所有情景的模拟次数合计不得超过 {MAX_SIMULATION_TRIALS:,}")

    reference = {"inputs": inputs[0], **_evaluate(run_tool, calculator, inputs[0], path)}
    result = {"calculator": calculator, "metric_path": path, "baseline": reference, "cases": []}
    if "metric_unit" in arguments:
        result["metric_unit"] = arguments["metric_unit"]
    if "error" in reference:
        result["error"] = f"基准无法计算：{reference['error']}"
        return result

    base_value = reference["value"]
    for case, values in zip(cases, inputs[1:], strict=True):
        row = {**case, **_evaluate(run_tool, calculator, values, path)}
        if "value" in row:
            change = row["value"] - base_value
            if _finite(change):
                relative = (change / base_value) * 100 if base_value else None
                row["absolute_change"] = change
                row["relative_change_percent"] = relative if _finite(relative) else None
            else:
                row["change_error"] = "差值超出有限数值范围"
        result["cases"].append(row)

    if not any("absolute_change" in row for row in result["cases"]):
        result["error"] = "没有情景可以与基准比较"
    if "scan_parameter" in arguments:
        parameter = arguments["scan_parameter"]
        if calculator == _SIMULATOR and parameter in {"seed", "trials"}:
            result["scan_note"] = "随机种子和试次数不用于推断战斗条件的跨越区间。"
        else:
            result.update(_sampled_axis(parameter, reference, result["cases"]))
    return result
