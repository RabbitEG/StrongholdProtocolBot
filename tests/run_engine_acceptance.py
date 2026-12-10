"""Reproduce open-ended comparisons through the same tools offered to the model.

Run from the project root with `python -m tests.run_engine_acceptance`.
The examples below are experiment inputs. Bot routing does not import them.
"""

import asyncio
import json
from pathlib import Path
from time import monotonic

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BATTLE_NAME, CATALOG_NAME, BattleEngine, battle_evidence_complete
from stronghold.local_execution import calculate_python
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_data import capture_charts
from stronghold.report_layout import capture_report, compose_report
from stronghold.routing import AnalysisProfile, RouteResult, Topic
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore


STAGE = "act3autochess_m03"
R15 = {"kind": "round15_profile"}
MAP_R15 = {"kind": "round15", "stage": STAGE}
MORPH = "变形同构体"
SCOPE = ("精准狙击镜", "chess_item_3_02_e_b")


def unit(name, row, col, skill, direction="RIGHT", **options):
    return {"name": name, "row": row, "col": col, "skill": skill, "dir": direction, **options}


def lineup_plan(label, units, focus, layers=None, require_bonds=None):
    return {"label": label, "units": units, "focus": focus,
            "layers": layers or {}, "require_bonds": require_bonds or {}}


def with_items(units, loadouts):
    return [{**entry, "items": list(loadouts[entry["name"]])} if entry["name"] in loadouts else entry
            for entry in units]


def training_units(units):
    return [{key: value for key, value in unit.items() if key not in {"row", "col", "dir"}} for unit in units]


SIRACUSA = [
    unit("荒芜拉普兰德", 5, 6, 3),
    unit("贝洛内", 2, 9, 3, "UP"),
    unit("斥罪", 2, 8, 3, "UP"),
    unit("忍冬", 3, 7, 3),
    unit("伺夜", 4, 6, 3),
    unit("铃兰", 4, 7, 3),
]


def arcane(number, model="L1"):
    units = [*SIRACUSA, unit("卡达", 5, 7, 2)]
    if number == 3:
        units.append(unit("逻各斯", 4, 8, 3))
    target = MAP_R15 if model == "L3" else R15
    if model != "L3":
        units = training_units(units)
    bellone, lappland = "贝洛内", "荒芜拉普兰德"
    choices = [(bellone, bellone, None), (lappland, lappland, None)]
    if model == "L2":
        choices = [(bellone, bellone, 30),
                   *((f"{lappland} {ratio:g} 倍", lappland, 30 * ratio) for ratio in (1, 1.5, 2))]
    plans = [lineup_plan(label, units, [name], {"叙拉古": 400}, {"叙拉古": 6, "奥术": number})
             for label, name, _ in choices]
    for plan, (_, _, exposure) in zip(plans, choices, strict=True):
        if exposure is not None:
            plan["effective_output_s"] = exposure
    return {
        "model": model, "target": target, "time_s": 60, "trials": 1 if model == "L2" else 2, "seed": 42,
        "plans": plans, "sweep": {"bond": "奥术", "values": [0, 250, 500]},
    }


def conversion():
    units = training_units([*SIRACUSA, unit("哈洛德", 3, 8, 2), unit("卡达", 5, 7, 2)])
    focus = ["荒芜拉普兰德", "贝洛内", "斥罪"]
    return {
        "model": "L1", "target": R15, "time_s": 90, "trials": 2, "seed": 42,
        "plans": [
            lineup_plan("不转", units, focus, {"叙拉古": 400}, {"叙拉古": 6}),
            lineup_plan("转谢", with_items(units, {
                "荒芜拉普兰德": (MORPH, "谢拉格不融冰"), "贝洛内": (MORPH, "chess_item_4_10_e_b"),
            }), focus, {"叙拉古": 400, "谢拉格": 100}, {"叙拉古": 6, "谢拉格": 3}),
            lineup_plan("转维", with_items(units, {
                "荒芜拉普兰德": (MORPH, "维式重锤"), "贝洛内": (MORPH, "chess_item_1_01_e_b"),
            }), focus, {"叙拉古": 400, "维多利亚": 100}, {"叙拉古": 6, "维多利亚": 3}),
        ],
        "compare": [["转谢", "不转"], ["转维", "不转"], ["转谢", "转维"]],
    }


def scopes():
    units = training_units([*SIRACUSA, unit("蕾缪安", 5, 8, 3)])
    focus = ["荒芜拉普兰德", "蕾缪安"]
    return {
        "model": "L1", "target": R15, "time_s": 90, "trials": 2, "seed": 42,
        "plans": [lineup_plan(label, with_items(units, loadout), focus, {"叙拉古": 400}, {"叙拉古": 6})
                  for label, loadout in (
            ("两件给拉普兰德", {focus[0]: SCOPE}),
            ("两件给蕾缪安", {focus[1]: SCOPE}),
            ("精锐镜给拉普兰德", {focus[0]: [SCOPE[1]], focus[1]: [SCOPE[0]]}),
            ("精锐镜给蕾缪安", {focus[0]: [SCOPE[0]], focus[1]: [SCOPE[1]]}),
        )],
        "compare": [["两件给拉普兰德", "精锐镜给拉普兰德"], ["两件给蕾缪安", "精锐镜给蕾缪安"]],
    }


def clementia():
    units = [
        unit("克莱门莎", 3, 7, 3),
        unit("深巡", 2, 8, 2, "UP"),
        unit("乌尔比安", 3, 8, 3, "UP"),
        unit("归溟幽灵鲨", 4, 8, 3, "LEFT"),
        unit("斯卡蒂", 4, 7, 2, "UP"),
        unit("浊心斯卡蒂", 5, 7, 3),
        unit("霜叶", 2, 6, 2),
        unit("卡达", 4, 6, 2),
    ]
    focus = ["克莱门莎"]
    units = [dict(entry, row=entry["row"] + 7) for entry in units]
    return {
        "model": "L1", "target": R15, "time_s": 120, "trials": 2, "seed": 42, "sample_every_s": 5,
        "plans": [
            lineup_plan("普通＋40灵", [dict(units[0], elite=False), *units[1:]], focus,
                        {"阿戈尔": 400, "灵巧": 40}, {"阿戈尔": 6, "灵巧": 2}),
            lineup_plan("精锐＋无覆盖", units, focus, {"阿戈尔": 400, "灵巧": 20}, {"阿戈尔": 6, "灵巧": 2}),
            lineup_plan("精锐＋20灵", [*units[:6], dict(units[6], row=10), *units[7:]], focus,
                        {"阿戈尔": 400, "灵巧": 20}, {"阿戈尔": 6, "灵巧": 2}),
        ],
    }


def held_out():
    units = [unit("逻各斯", 10, 5, 1), unit("圣聆初雪", 11, 5, 3), unit("卡达", 9, 5, 2)]
    return {
        "model": "L1", "target": {"kind": "fixed", "row": 10, "col": 7, "defense": 1000, "resistance": 45},
        "time_s": 100, "trials": 12, "seed": 207,
        "plans": [lineup_plan(f"逻各斯 S{skill}", [dict(units[0], skill=skill), *units[1:]], ["逻各斯"],
                              {"奥术": 200}, {"奥术": 3}) for skill in (1, 3)],
    }


EXPERIMENTS = {
    "arcane_2": lambda: arcane(2),
    "arcane_3": lambda: arcane(3),
    "arcane_l2": lambda: arcane(2, "L2"),
    "arcane_l3": lambda: arcane(2, "L3"),
    "conversion": conversion,
    "scopes": scopes,
    "clementia": clementia,
    "held_out": held_out,
}
ARCANE_QUESTION = "荒芜拉普兰德叠奥术的收益有多高？六叙400层时多少奥术能够使其伤害超过贝洛内？"
QUESTIONS = (
    (ARCANE_QUESTION, ("arcane_2", "arcane_3", "arcane_l2")),
    (ARCANE_QUESTION + " 拉普兰德的有效输出时间分别取贝洛内的1倍、1.5倍、2倍。", ("arcane_l2",)),
    (ARCANE_QUESTION + " 请用实际战场地图 #03、具体站位和敌人路径，模拟完整战斗。", ("arcane_l3",)),
    ("叙拉古转谢还是转维？比较典型终局主C的实际输出收益。", ("conversion",)),
    ("多件精准狙击镜集中给一个主C还是分散配发更好？", ("scopes",)),
    ("克莱门莎优先追精锐还是40层灵巧？", ("clementia",)),
    ("三奥术200层时，逻各斯 S1 跟 S3，打固定靶100秒累计伤害比较。", ("held_out",)),
)


async def check_assistant_flow(store, measured):
    """Replay freshly measured evidence through the full tool and report flow."""
    class TestRouter:
        async def route(self, *args, **kwargs):
            return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

    for question, cases in QUESTIONS:
        if not all(case in measured for case in cases):
            continue
        inputs = [measured[case][0] for case in cases]

        class RecordedEngine:
            def run(self, name, arguments):
                assert name == BATTLE_NAME
                return measured[cases[inputs.index(arguments)]][1]

        class ReplayModel:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            started = False

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(self, instructions, history, tools, **kwargs):
                if not self.started:
                    self.started = True
                    assert BATTLE_NAME in {tool["name"] for tool in tools}
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(request), case)
                                          for request, case in zip(inputs, cases, strict=True)], [])
                measured_views = [json.loads(row["output"]) for row in history if "call_id" in row]
                assert len(measured_views) == len(cases)
                assert all(view["model"] == inputs[index]["model"] for index, view in enumerate(measured_views))
                totals = [next(iter(view["plans"][0]["points"][0]["fights"].values()))["focus"]
                          for view in measured_views]
                return ModelTurn("实算伤害为 " + "、".join(f"{value:g}" for value in totals) + " 点。", [], [])

        assistant = Assistant(ReplayModel(), store, router=TestRouter(), battle_engine=RecordedEngine(),
                              require_numeric_workflow=True)
        with capture_answer_receipt() as receipt, capture_charts() as charts, capture_report(True) as report:
            answer = await assistant.answer(question, "local", "validation")
            _, _, sections = compose_report(report, question, answer, charts)
            if receipt.failure or not any(
                event["stage"] == "verified_answer" for event in receipt.trace
            ):
                raise RuntimeError(f"{cases} 未通过问答和图表验收")
            if inputs[0]["target"]["kind"] == "fixed":
                assert charts
            else:
                tables = [section for section in sections if section["kind"] == "table"]
                expected = 6 if inputs[0]["model"] == "L3" else 15
                assert any(len(table["rows"]) == expected and not table.get("appendix") for table in tables)
        print(f"{cases} 问题入口、实算结果与正文呈现通过", flush=True)


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--output", type=Path, default=Path("data/engine-validation"))
    options = parser.parse_args()
    load_config()
    engine = BattleEngine.configured()
    if not engine:
        parser.error("请在 .env 配置 STRONGHOLD_ENGINE_ROOT")
    cases = options.cases or list(EXPERIMENTS)
    if any(case not in EXPERIMENTS for case in cases):
        parser.error("可选用例为 " + "，".join(EXPERIMENTS))
    store = KnowledgeStore()
    options.output.mkdir(parents=True, exist_ok=True)
    catalog = run_local_tool(CATALOG_NAME, {"round15": True, "stage": STAGE}, store=store, battle_engine=engine)
    if catalog.get("error") or len(catalog["round15"]) != 6:
        raise RuntimeError(catalog)
    print("资料和六领袖查询通过", flush=True)
    measured = {}
    for case in cases:
        request = EXPERIMENTS[case]()
        start = monotonic()
        result = run_local_tool(BATTLE_NAME, request, store=store, battle_engine=engine)
        seconds = round(monotonic() - start, 3)
        path = options.output / f"{case}.json"
        path.write_text(json.dumps({"input": request, "result": result, "wall_s": seconds}, ensure_ascii=False), encoding="utf-8")
        if result.get("error"):
            raise RuntimeError(f"{case} {result['error']}")
        complete = battle_evidence_complete(
            result, compare=True, sweep=request.get("sweep") is not None, require_six=request["target"] in (R15, MAP_R15),
            model=request["model"],
        )
        if not complete:
            raise RuntimeError(f"{case} 未形成有效对照，见 {path}")
        measured[case] = request, result
        print(f"{case} {result['simulations']} 场 {seconds:.2f}s，有效对照 {complete}，{result['warnings']}", flush=True)
        for plan in result["plans"]:
            print(plan["label"], [{key: values["value"] for key, values in point["target_values"].items()}
                                 for point in plan["points"]], flush=True)
        print("交点区间", [(p["left"], p["right"], {key: row["brackets"] for key, row in p["targets"].items()})
                            for p in result["comparisons"]], flush=True)
    asyncio.run(check_assistant_flow(store, measured))
    py = calculate_python({"code": "from math import comb\nresult = {'at_least_one': 1 - comb(9, 3) / comb(12, 3)}"})
    if abs(py["result"]["at_least_one"] - (1 - 84 / 220)) > 1e-12:
        raise RuntimeError(py)
    print("隔离 Python 求精确概率通过", flush=True)


if __name__ == "__main__":
    main()
