"""Explicitly opt into a paid synthetic evaluation. Does not connect to QQ.

PYTHONPATH=. .venv/bin/python tests/run_model_acceptance.py --live --model luna scope team
For repeatability use the same questions, game DB, engine revision and service tier.
A generated answer still needs numerical and semantic review by a human.
"""
import argparse
import asyncio
import json
import os
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.group_memory import GroupMemory
from stronghold.local_execution import python_available
from stronghold.release import history
from stronghold.report_data import capture_charts
from stronghold.report_layout import capture_report, compose_report
from stronghold.settings import load_config, make_provider, make_topic_router
from stronghold.simulation_pool import simulation_pool
from stronghold.store import KnowledgeStore
from stronghold.usage import measure_usage

CASES = json.loads(Path(__file__).with_name("model_questions.json").read_text())
COMPLEX = json.loads(Path(__file__).with_name("luna_complex.json").read_text())
CASES.update(COMPLEX)
PREVIOUS = {"shop_next": "shop"}
MODELS = {"sol": "gpt-6.2-sol", "ds": "deepseek-flash", "luna": "gpt-6-luna"}


def independent_calls(trace, mode):
    """A router turn may use less reasoning, but never a different model."""
    calls = [e for e in trace if e["stage"] == "model_response"]
    routing = 1 + sum(e["stage"] == "route_schema_retry" for e in trace)
    if len(calls) <= routing or any(e.get("model") != MODELS[mode] for e in calls):
        return False
    if mode == "ds":
        return (all(e.get("provider") == "deepseek" for e in calls)
                and all(e.get("effort") == "high" for e in calls[routing:]))
    tiers = {"fast", "priority"} if mode == "luna" else {"default"}
    effort = "max" if mode == "luna" else "high"
    return (all(e.get("provider") == "openai" and e.get("served_tier") in tiers for e in calls)
            and all(e.get("served_reasoning_effort") == effort for e in calls[routing:]))


def scene_evidence(result):
    """Keep the actual units and denominators, not just a passing status flag."""
    scenes = []
    for plan in result.get("plans", []):
        for point in plan["points"]:
            for fight in point["fights"]:
                units = {}
                for slot, unit in fight["units"].items():
                    units[slot] = {k: unit.get(k) for k in (
                        "damage", "leader_damage", "team_share", "seed_values", "scope_hits",
                        "scope_eligible_hits", "first_deploy_s",
                    )}
                    units[slot]["first_start"] = unit.get("times_first_seed", {}).get("start", [])[:1]
                scenes.append(dict(plan=plan["label"], roster=plan["roster"], x=point["x"],
                                   target=fight["target"], bonds=point["bonds"], units=units,
                                   team=fight["team"], complete=point["complete"], warnings=fight["warnings"]))
    return dict(meta={k: result.get(k) for k in ("complete", "error", "engine_commit", "rules_revision",
                                                  "window_s", "clock", "seeds", "metric", "targets", "target_kind", "model")}, scenes=scenes)


async def run_case(mode, key, provider, settings, db, engine, folder, memory):
    import gzip
    started = monotonic()
    run = BattleEngine.run
    number = 0

    def observed(self, name, arguments, **kwargs):
        nonlocal number
        result = run(self, name, arguments, **kwargs)
        if name == BATTLE_NAME:
            with gzip.open(folder / f"{key}-{number}.json.gz", "wt", encoding="utf8") as f:
                data = (dict(args=arguments, measured=result) if key in COMPLEX
                        else dict(arguments=arguments, **scene_evidence(result)))
                json.dump(data, f, ensure_ascii=False)
            number += 1
        return result

    def checkpoint(usage):
        (folder / f"{key}.usage.json").write_text(json.dumps(asdict(usage), default=str))

    router = make_topic_router(values=settings, model_provider=provider)
    if router.skill_intent or router.mode.value != "model":
        raise RuntimeError("候选模型必须独立分流")
    bot = Assistant(provider, db, public_search=False, router=router, require_numeric_workflow=True,
                    group_memory=memory, battle_engine=engine, allow_python=True)
    with (patch.object(BattleEngine, "run", observed), measure_usage(checkpoint) as meter,
          capture_answer_receipt() as receipt, capture_charts() as charts,
          capture_report(True, show_citations=False) as report):
        answer = await bot.answer(CASES[key], "isolated", "synthetic")
        _, conclusion, sections = compose_report(report, CASES[key], answer, charts)
        summary = dict(case=key, question=CASES[key], mode=mode, version=history()[0].version,
                       elapsed=round(monotonic()-started, 2), usage=asdict(meter.totals()),
                       answer=answer, exchange=receipt.exchange_id, conclusion=conclusion, failure=receipt.failure, trace=receipt.trace,
                       independent=independent_calls(receipt.trace, mode),
                       sections=[{k: v for k, v in s.items() if k != "chart"} for s in sections])
    (folder / f"{key}.json").write_text(json.dumps(summary, ensure_ascii=False, default=str))
    print(key, "需人工检查" if not receipt.failure and summary["independent"] else "未通过",
          f"USD {meter.cost_usd:.5f} CNY {meter.deepseek_cost_cny:.5f}", flush=True)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, required=True)
    parser.add_argument("--live", action="store_true", help="允许使用已配置的付费 API")
    parser.add_argument("cases", nargs="+", choices=CASES)
    args = parser.parse_args()
    if len(set(args.cases)) != len(args.cases):
        parser.error("同轮不能重复题号")
    for i, key in enumerate(args.cases):
        if key in PREVIOUS and (i == 0 or args.cases[i-1] != PREVIOUS[key]):
            parser.error(f"{key} 必须紧接 {PREVIOUS[key]} 以复核上下文")
    if not args.live:
        for key in args.cases:
            print(key, CASES[key])
        return
    load_config()
    db, engine = KnowledgeStore(), BattleEngine.configured()
    if not engine or not python_available() or db.status().get("patch") != "1.0.1":
        parser.error("需要对应版本的本地数据库、战斗引擎和隔离 Python")
    mode = args.model
    settings = dict(os.environ, MODEL_PROVIDER="deepseek" if mode == "ds" else "openai", JEV_MODE="model",
                    JEV_SKILL_INTENT="false", JEV_ANALYSIS_FOCUS="false", OPENAI_MODEL=MODELS[mode],
                    OPENAI_REASONING_EFFORT="max" if mode == "luna" else "high",
                    OPENAI_SERVICE_TIER="fast" if mode == "luna" else "default",
                    DEEPSEEK_MODEL=MODELS["ds"], DEEPSEEK_THINKING="true", DEEPSEEK_REASONING_EFFORT="high")
    folder = Path("private/model-evaluation") / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ-") + mode)
    folder.mkdir(mode=0o700, parents=True)
    print(folder, flush=True)
    provider = make_provider(values=settings)
    async with provider.client:
        with tempfile.TemporaryDirectory() as tmp:
            for key in args.cases:
                case = PREVIOUS.get(key, key)
                memory = GroupMemory(Path(tmp) / f"{case}.db")
                await run_case(mode, key, provider, settings, db, engine, folder, memory)


if __name__ == "__main__":
    # Match deployment concurrency for simulations, keeping all QQ state isolated.
    load_config()
    with simulation_pool():
        asyncio.run(main())
