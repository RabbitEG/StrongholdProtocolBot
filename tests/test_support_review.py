"""Pinned-engine regressions for support coverage and Aegir revival evidence."""

import gzip
import json
import os
from pathlib import Path
import tempfile
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.decision_context import battle_detail, compact_tool_result
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import TopicRouter
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要显式配置上游仿真引擎")
class SupportCoverageTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        cls.store = KnowledgeStore()

    async def test_support_decision_reviews_ammo_window_before_completion(self):
        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            turn = 0
            windows = {}

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(self, instructions, history, tools, **kwargs):
                self.turn += 1
                names = {t["name"] for t in tools}
                if self.turn == 1:
                    assert BATTLE_NAME in names
                    args = {"target": {"kind": "round15_profile"}, "time_s": 45, "trials": 1, "plans": [
                        {"label": support, "units": [{"name": support, "skill": skill},
                         {"name": "克莱门莎", "skill": 3}], "focus": ["克莱门莎"]}
                        for support, skill in [("浊心斯卡蒂", 3), ("魔王", 2)]]}
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(args), "baseline")], [])
                if self.turn == 2:
                    return ModelTurn("只给出基准下的推荐。", [], [])
                if self.turn == 3:
                    assert "compare_skill_timing" in names and "L1 已完成" in instructions
                    return ModelTurn("", [ToolCall("compare_skill_timing", json.dumps({"ammo_duration_s": w}), str(w))
                                          for w in (25, 40)], [])
                for msg in history:
                    if msg.get("call_id") in {"25", "40"}:
                        rows = json.loads(msg["output"])["support"]
                        self.windows[int(msg["call_id"])] = tuple(rows[k]["coverage_seconds_by_round"][0]
                                                                  for k in ("浊心斯卡蒂 S3", "魔王 S2"))
                return ModelTurn("25 秒时两位辅助分别覆盖 19 秒、17 秒，40 秒时为 20 秒、32 秒。", [], [])

        model = Provider()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            memory = GroupMemory(path / "group.sqlite3")
            memory.save_skill_preference("test", "浊心斯卡蒂", (3,))
            app = Assistant(model, self.store, public_search=False, router=TopicRouter(mode="local"),
                            battle_engine=self.engine, group_memory=memory, require_numeric_workflow=True)
            with capture_answer_receipt() as receipt:
                reply = await app.answer("精二红蒂和精二魔王谁更适合阿戈尔，精二魔王带2", "test", "tester")
            [artifact] = list((path / "battle-runs").glob("*.json.gz"))
            with gzip.open(artifact, "rt") as handle:
                run = json.load(handle)
        self.assertEqual(model.windows, {25: (19, 17), 40: (20, 32)})
        self.assertIn("25 秒", reply)
        self.assertTrue(run["result"]["complete"])
        self.assertTrue(next(r for r in receipt.trace if r["stage"] == "verified_answer")["l2_measured"])

    async def test_reciprocal_devour_observes_bomb_hits_and_revivals(self):
        class Probe:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            async def request(self, instructions, history, tools, **kwargs):
                return ModelTurn("部分完成。尚需观测被吞噬者的复活和炮击。", [], [])
        app = Assistant(Probe(), self.store, public_search=False, router=TopicRouter(mode="local"),
                        battle_engine=self.engine, require_numeric_workflow=True)
        with capture_answer_receipt() as receipt:
            await app.answer("阿戈尔boss战，鱼头是红蒂吃克莱门莎，比起克莱门莎吃红蒂好在哪", "test", "tester")
        self.assertTrue(next(e for e in receipt.trace if e["stage"] == "plan")["review_conditions"])
        self.assertTrue(any(e["stage"] == "partial_answer" for e in receipt.trace))

        def unit(name, skill, r, c):
            return dict(name=name, skill=skill, row=r, col=c, dir="RIGHT")
        def roster(reverse):
            return [unit("浊心斯卡蒂", 3, 10, 5 + reverse), unit("克莱门莎", 3, 10, 6 - reverse),
                    unit("归溟幽灵鲨", 2, 11, 6), unit("斯卡蒂", 3, 9, 3),
                    unit("乌尔比安", 3, 9, 4), unit("水月", 1, 11, 4)]
        args = {"model": "L1", "metric": "damage", "time_s": 110, "trials": 2,
                "target": {"kind": "fixed", "hp": 100_000_000, "defense": 0, "row": 10, "col": 7,
                           "leader_threshold": False},
                "plans": [{"label": str(k), "units": roster(k), "focus": ["克莱门莎"], "layers": {"阿戈尔": 1}}
                          for k in (0, 1)]}
        result = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(result["complete"], result.get("warnings"))
        units = [battle_detail(result, str(i), "fixed")["units"] for i in (0, 1)]
        self.assertEqual(units[0]["克莱门莎"]["egir_revives_s_by_seed"], [[0], [0]])
        self.assertEqual(units[1]["浊心斯卡蒂"]["egir_revives_s_by_seed"], [[0], [0]])
        self.assertEqual(units[0]["克莱门莎"]["deployments_first_seed"][:2], [0, 0])
        for team in units:
            combat = team["克莱门莎"]
            launches = combat["bombardments_first_seed"]
            inspired = [b for b in launches if b["inspiration"] > 0]
            count = combat["bombardment_counts_by_seed"][0]
            self.assertTrue(inspired)
            self.assertTrue(all(b["source"] == "浊心斯卡蒂" for b in inspired))
            self.assertEqual(sum(len(b["leader_hits_s"]) for b in launches), count["leader_hit_pulses"])
            self.assertEqual(count["inspired_leader_hit_pulses"], sum(len(b["leader_hits_s"]) for b in inspired))
            self.assertTrue(all(len(b["leader_hits_s"]) <= 3 for b in launches))

        for reverse, plan in enumerate(args["plans"]):
            coordinates = [(3, 6 + reverse), (3, 7 - reverse), (4, 6), (2, 4), (2, 5), (5, 6)]
            for op, (r, c) in zip(plan["units"], coordinates, strict=True):
                op.update(row=r, col=c)
            plan["layers"] = {"阿戈尔": 300}
        args.update(model="L3", metric="leader_damage",
                    target={"kind": "round15", "boss_ids": ["boss_9"], "stage": "act3autochess_m03"})
        mapped = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(mapped["complete"], mapped.get("warnings"))
        detail = battle_detail(mapped, "0", "boss_9")["units"]["克莱门莎"]
        counts = detail["bombardment_counts_by_seed"][0]
        self.assertGreater(counts["inspired_locks"], 0)
        self.assertEqual(counts["inspired_leader_hit_pulses"], 0)
        self.assertTrue(any(b["hits_s"] for b in detail["bombardments_first_seed"]))
        self.assertIn("杂兵", compact_tool_result(BATTLE_NAME, mapped)["bombardment_model"])

    async def test_fixed_target_review_requires_new_conditions_and_rejects_unspecified_maps(self):
        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            turn = 0

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(provider, instructions, history, tools, **kwargs):
                provider.turn += 1
                on_map = provider.turn in (1, 4)
                if provider.turn in (2, 5):
                    self.assertIn("主要输出模型为 L1", json.loads(history[-1]["output"])["error"])
                if provider.turn == 3:
                    self.assertTrue(json.loads(history[-1]["output"])["complete"])
                if provider.turn == 4:
                    self.assertIn("condition_review_pending", json.loads(history[-1]["output"]))
                if provider.turn == 6:
                    measured = json.loads(history[-1]["output"])
                    self.assertEqual(measured["target_kind"], "round15_profile")
                    self.assertEqual(measured["model"], "L2")
                    self.assertTrue(measured["complete"])
                    return ModelTurn("40 秒输出窗的两种吞噬方向都已复算。", [], [])
                plans = []
                for i in (0, 1):
                    r, c = (3, 6) if on_map else (10, 5)
                    units = [{"name": "浊心斯卡蒂", "skill": 3, "row": r, "col": c + i, "dir": "RIGHT"},
                             {"name": "克莱门莎", "skill": 3, "row": r, "col": c + 1 - i, "dir": "RIGHT"},
                             {"name": "归溟幽灵鲨", "skill": 2, "row": r + 1, "col": c + 1, "dir": "RIGHT"}]
                    plans.append({"label": f"第{provider.turn}轮方案{i}", "units": units,
                                  "focus": ["克莱门莎"], "layers": {"阿戈尔": 300}})
                    if provider.turn == 5:
                        plans[-1]["effective_output_s"] = 40
                args = {"model": "L3" if on_map else ("L2" if provider.turn in (3, 5) else "L1"),
                        "time_s": 60, "trials": 1, "seed": 1 if provider.turn == 3 else 42, "plans": plans,
                        "target": {"kind": "round15", "stage": "act3autochess_m03", "boss_ids": ["boss_9"]}
                        if on_map else {"kind": "round15_profile"}}
                return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(args), str(provider.turn))], [])

        app = Assistant(Provider(), self.store, router=TopicRouter(mode="local"), battle_engine=self.engine,
                        public_search=False, require_numeric_workflow=True)
        with capture_answer_receipt() as receipt:
            reply = await app.answer("阿戈尔boss战，鱼头是红蒂吃克莱门莎，比起克莱门莎吃红蒂好在哪", "test", "tester")
        self.assertIn("40 秒输出窗", reply)
        verified = next(e for e in receipt.trace if e["stage"] == "verified_answer")
        self.assertEqual(verified["review_models"], ["L2"])
        self.assertTrue(verified["l2_measured"])
        self.assertTrue(verified["condition_review_measured"])
