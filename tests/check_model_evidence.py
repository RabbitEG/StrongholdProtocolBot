"""Offline comparison of raw model experiments with independently specified fixtures.

Pass a model-evaluation directory and the desired case keys. No API or QQ.
An exact numerical match still needs review of the user-facing conclusions.
"""

import argparse
import gzip
from itertools import combinations
import json
from pathlib import Path

from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.settings import load_config
from tests.run_engine_acceptance import arcane, scopes
from tests.run_model_acceptance import independent_calls


def references(key):
    if key == "held_shares":
        run = arcane(2)
        plan = run["plans"][0]
        plan.update(focus=["荒芜拉普兰德", "贝洛内"], layers={"叙拉古": 350})
        run.update(
            plans=[plan],
            seed=51,
            time_s=80,
            target=dict(kind="round15_profile", state_ids=["boss_10:base", "boss_10:evade"]),
        )
        run["sweep"]["values"] = [0, 180, 360]
        yield run
    elif key == "tiers":
        for level in (300, 400, 500):
            run = arcane(3)
            plan = run["plans"][0]
            plan.update(focus=["荒芜拉普兰德", "贝洛内", "斥罪"], layers={"叙拉古": level})
            run["plans"] = [plan]
            run["sweep"]["values"] = [0, 125, 250, 375, 500]
            yield run
    elif key == "mirrors":
        run = scopes()
        for plan in run["plans"]:
            # Preserve the order in the question for shared proc counters.
            units = plan["units"]
            units.insert(1, units.pop())
        yield run
    elif key == "gear":
        items = [
            "进阶精准狙击镜",
            "进阶灵巧涡轮手套",
            "进阶可靠怀表",
            "进阶维式重锤",
            "进阶阿戈尔重刃",
            "进阶迅捷作战粮",
        ]
        plans = [
            dict(
                label="、".join(pair),
                focus=["克莱门莎"],
                units=[dict(name="克莱门莎", skill=3, items=list(pair))],
            )
            for pair in combinations(items, 2)
        ]
        yield dict(model="L1", plans=plans, target=dict(kind="round15_profile"), time_s=60, trials=2, seed=42)
    elif key in {"waves", "held_window_grid"}:
        grid = key == "held_window_grid"
        for model in ["L1"] if grid else ["L1", "L2"]:
            plans = [
                dict(
                    label=f"S{i}",
                    focus=["逻各斯"],
                    require_bonds={"奥术": 3},
                    layers={} if grid else {"奥术": 200},
                    units=[
                        dict(name=name, skill=n) for name, n in [("逻各斯", i), ("圣聆初雪", 3), ("卡达", 2)]
                    ],
                )
                for i in (1, 3)
            ]
            states = ["boss_16:base", "boss_16:shield"] if grid else ["boss_8:base"]
            run = dict(
                model=model,
                plans=plans,
                target=dict(kind="round15_profile", state_ids=states),
                time_s=75 if grid else 60,
                trials=3 if grid else 2,
                seed=71 if grid else 42,
            )
            if grid:
                run["sweep"] = dict(bond="奥术", values=[80, 260, 440])
            yield run


def reference_results(engine, key):
    for run in references(key):
        run.update(metric="leader_damage", lock_layers=True)
        for plan in run["plans"]:
            for unit in plan["units"]:
                unit.update(potential=6, cultivate=3)
        result = engine.run(BATTLE_NAME, run)
        if not result.get("complete"):
            raise ValueError(result.get("error") or result.get("warnings"))
        yield result


def cells(results):
    data = {}
    for run in results:
        if not run.get("complete"):
            continue
        context = (
            run["rules_revision"],
            run["engine_commit"],
            run["model"],
            run["window_s"],
            run["clock"]["fps"],
            tuple(run["seeds"]),
            run["lock_layers"],
        )
        for plan in run["plans"]:
            roster = sorted(plan["roster"], key=lambda u: u["name"])
            team = tuple(
                (
                    u["name"],
                    u["skillIndex"],
                    u["chessId"],
                    u["potential"],
                    u["cultivate"],
                    u.get("row"),
                    u.get("col"),
                    u.get("dir"),
                    tuple(sorted(u["items"])),
                )
                for u in roster
            )
            for point in plan["points"]:
                bonds = tuple(sorted((k, b["count"], b["layers"]) for k, b in point["bonds"].items()))
                for fight in point["fights"]:
                    key = (context, team, bonds, fight["target"])
                    if fight["warnings"] or not point["complete"]:
                        raise ValueError("Incomplete measurement")
                    values = [fight["team"]["leader_damage"]]
                    for u in roster:
                        unit = fight["units"][u["uid"]]
                        values.extend(
                            unit.get(k)
                            for k in ("leader_damage", "damage", "scope_hits", "scope_eligible_hits")
                        )
                    if data.setdefault(key, values) != values:
                        raise ValueError("Inconsistent measurements for the same cell")
    return data


def check(actual, expected):
    a, b = cells(actual), cells(expected)
    missing, extra = b.keys() - a.keys(), a.keys() - b.keys()
    changed = sum(a[k] != b[k] for k in a.keys() & b.keys())
    if not b or missing or extra or changed:
        raise ValueError(f"missing={len(missing)}, extra={len(extra)}, changed={changed}, expected={len(b)}")
    return len(b)


def check_equipment_tables(sections, reference, top=3):
    """Check rendered ranks against the independent, unmerged equipment enumeration."""
    tables = [t for t in sections if t.get("kind") == "table" and "组合" in t.get("headers", ())]
    winners = {}
    seen = set()
    for target, profile in reference["targets"].items():
        matching = [t for t in tables if profile["label"] in t["title"]]
        if len(matching) != 1:
            raise ValueError(f"{target} 缺表或重复")
        table = matching[0]
        seen.add(table["id"])
        indexes = [table["headers"].index(k) for k in ("组合", "累计伤害", "DPS")]
        expected = sorted(
            (
                (p["points"][0]["target_values"][target]["value"], sorted(p["label"].split("、")))
                for p in reference["plans"]
            ),
            reverse=True,
        )
        actual = []
        for cells_ in table["rows"]:
            name, total, dps = (cells_[i] for i in indexes)
            actual.append((total, dps, sorted(name.split("＋"))))
        correct = [
            (f"{value:,.2f}", f"{value / reference['window_s']:,.2f}", items)
            for value, items in expected[:top]
        ]
        if actual != correct:
            raise ValueError(f"{target} 名次、伤害或 DPS 与对照不一致")
        name = "＋".join(expected[0][1])
        winners[name] = winners.get(name, 0) + 1
    if len(seen) != len(tables):
        raise ValueError("存在未归属的装备表")
    return winners


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "cases", nargs="+", choices=["tiers", "mirrors", "gear", "waves", "held_window_grid", "held_shares"]
    )
    args = parser.parse_args()
    load_config()
    engine = BattleEngine.configured()
    for key in args.cases:
        result = json.loads((args.directory / f"{key}.json").read_text())
        if result["failure"] or not independent_calls(result["trace"], result["mode"]):
            raise ValueError(f"{key} 未独立完成")
        actual = []
        for path in args.directory.glob(f"{key}-*.json.gz"):
            with gzip.open(path) as f:
                actual.append(json.load(f)["measured"])
        expected = list(reference_results(engine, key))
        if key == "gear":
            print(check_equipment_tables(result["sections"], expected[0]))
        print(key, check(actual, expected), "格与基准相符，需复核文字和图表")


if __name__ == "__main__":
    main()
