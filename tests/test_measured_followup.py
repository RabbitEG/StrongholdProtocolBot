"""A follow-up may include a measured control but have just one requested loadout."""

from copy import deepcopy
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.decision_flow import edited_single_target
from stronghold.group_memory import GroupMemory
from stronghold.loadout_evidence import (
    Loadouts,
    omit_extra_positions,
    requests_default_position,
    select_single_loadout,
)
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_data import capture_charts
from stronghold.report_layout import capture_report, compose_report
from stronghold.routing import TopicRouter
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route
from tests.test_loadout_evidence import example


class PrimaryMeasurement(unittest.TestCase):
    def test_no_extra_positions_preserves_other_experiment_axes(self):
        self.assertTrue(requests_default_position(("固定单靶，不补测", "法抗改成65")))
        for phrase in ("比较距离", "站位固定", "3格外", "再补测远近"):
            self.assertFalse(requests_default_position(("不补测", phrase)))
        base = {"units": [{"name": "甲", "skill": 1}], "label": "自动"}
        manual = {"units": [{"name": "甲", "skill": 1, "col": 5}], "label": "手动"}
        for other in [
            base,
            dict(manual, layers={"炎": 100}),
            {"units": [{"name": "甲", "skill": 2, "col": 4}]},
        ]:
            self.assertFalse(omit_extra_positions({"plans": [base, other], "target": {"kind": "fixed"}}))
        submitted = {"plans": [manual, base], "target": {"kind": "fixed"}}
        self.assertEqual(omit_extra_positions(submitted), 1)
        self.assertEqual(submitted["plans"], [base])

    def test_only_one_unambiguous_result_is_projected(self):
        result = example()

        def project(q, x=result):
            return select_single_loadout(x, Loadouts.parse(q, {"逻各斯"}), "逻各斯", (3,), "", q, (), None)

        self.assertIs(project("逻各斯Y模组和Δ模组"), result)
        self.assertIs(project("逻各斯X模组"), result)
        self.assertIs(project("逻各斯S3"), result)
        out = project("逻各斯Y模组")
        self.assertEqual(out["plans"], [result["plans"][1]])
        self.assertEqual(out["comparisons"], [])
        self.assertEqual(out["batch_selection"]["excluded"], ["无模组", "Δ模组"])
        self.assertEqual(len(result["plans"]), 3)
        for override in (
            {"warnings": ["缺失"]},
            {"sweep": {"points": [0, 50]}},
            {"matrix": {"equipment": True}},
        ):
            x = dict(result, **override)
            self.assertIs(project("逻各斯Y模组", x), x)
        mixed = deepcopy(result)
        mixed["plans"][1]["roster"][0]["skillIndex"] = 1
        self.assertIs(project("逻各斯Y模组", mixed), mixed)

    def test_actual_multiple_targets_still_required(self):
        old = ("固定靶，只算逻各斯S3，800防，40法抗", "把技能换成S1")
        self.assertTrue(edited_single_target(old, "防御改成1200"))
        for edit in (
            "比较防御800和1200",
            "换成两种目标",
            "把普通靶和领袖靶分别算一次",
            "改成1200防，跟原来比差多少",
        ):
            self.assertFalse(edited_single_target(old, edit))


class MeasuredFollowup(unittest.IsolatedAsyncioTestCase):
    async def test_supplementary_old_module_and_overeager_target_comparison(self):
        load_config()
        engine = BattleEngine.configured()
        if not engine:
            self.skipTest("需要本机引擎")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.sqlite"

            def plan(module, skill, equipment):
                unit = dict(
                    name="逻各斯",
                    skill=skill,
                    elite=True,
                    potential=1,
                    cultivate=3,
                    module=module,
                    items=["精准狙击镜" if equipment == "name" else "chess_item_3_02_e_b"]
                    if equipment
                    else [],
                )
                return dict(label=f"逻各斯S{skill}{module}模组", units=[unit])

            def args(resistance, defense, *plans):
                return dict(
                    plans=plans,
                    time_s=60,
                    seed=42,
                    trials=1,
                    boss_round=False,
                    target=dict(kind="fixed", defense=defense, resistance=resistance, leader_threshold=True),
                )

            extra = plan("Δ", 3, "name")
            extra["label"] = "不必要的手动站位"
            extra["units"][0].update(row=10, col=4, dir="RIGHT")
            cases = [
                (
                    "单人精锐逻各斯S3潜能1，满练，Δ模组，带金色精准狙击镜。普通轮打领袖固定靶，1000防40法抗，种子42，60战斗秒。求个人总伤、伤害构成和整窗DPS，不补测。",
                    [args(40, 1000, plan("Δ", 3, True))],
                    "89,209.25",
                ),
                (
                    "法抗改成65",
                    [args(65, 1000, plan("Δ", 3, False)), args(65, 1000, plan("Δ", 3, "name"), extra)],
                    "62,372.66",
                ),
                (
                    "其他不变，模组改成Y，技能换成S1。",
                    [args(65, 1000, plan("Y", 1, True), plan("Δ", 3, True))],
                    "30,544.26",
                ),
                (
                    "其余不变，卸下精准狙击镜，防御改成1300。",
                    [args(65, 1300, plan("Y", 1, False))],
                    "30,544.26",
                ),
            ]
            for index, (question, experiments, amount) in enumerate(cases):
                memory = GroupMemory(path)
                decision = route(
                    "battle", compare_targets=index == 3, all_leaders=False, objectives=["battle_damage"]
                )
                router = TopicRouter(mode="model", model_primary=TracingProvider([decision]))
                self.addAsyncCleanup(router.aclose)
                answer = ModelTurn(f"本次总伤为{amount}，分项见表。", [], [])
                model = TracingProvider(
                    [
                        ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(ex), str(i))], [])
                        for i, ex in enumerate(experiments)
                    ]
                    + [answer] * 4
                )
                bot = Assistant(
                    model,
                    KnowledgeStore(),
                    group_memory=memory,
                    battle_engine=engine,
                    router=router,
                    public_search=False,
                    allow_python=True,
                    require_numeric_workflow=True,
                )
                with (
                    capture_answer_receipt() as receipt,
                    capture_report(True) as report,
                    capture_charts() as charts,
                ):
                    reply = await bot.answer(question, "local", "user")
                    _, _, sections = compose_report(report, question, reply, charts)
                self.assertFalse(receipt.failure, (question, str(receipt.failure)[:350]))
                self.assertTrue(any(e["stage"] == "verified_answer" for e in receipt.trace))
                self.assertEqual(
                    memory.parent_questions("local", 1, receipt.exchange_id),
                    tuple(c[0] for c in cases[: index + 1]),
                )
                tools = [e for e in receipt.trace if e.get("tool") == BATTLE_NAME]
                self.assertEqual(
                    [e["comparison_accepted"] for e in tools], [False, True] if index == 1 else [True]
                )
                table = next(s for s in sections if s.get("id") == "measured-amounts")
                self.assertEqual([row[1] for row in table["rows"]], [amount])
                if index == 1:
                    with gzip.open(path.parent / "battle-runs" / tools[-1]["archive"]) as file:
                        record = json.load(file)
                    args_sent = json.loads(record["arguments"])
                    self.assertEqual(len(args_sent["plans"]), 1)
                    self.assertEqual(args_sent["plans"][0]["units"][0]["items"], ["chess_item_3_02_e_b"])
                    self.assertEqual(
                        record["result"]["plans"][0]["roster"][0]["items"], ["chess_item_3_02_e_b"]
                    )
                if index == 2:
                    self.assertNotIn("Δ模组", str(table))
                    with gzip.open(path.parent / "battle-runs" / tools[-1]["archive"]) as file:
                        raw = json.load(file)["result"]
                    self.assertEqual(len(raw["plans"]), 2)
                    self.assertEqual(raw["batch_selection"]["selected"], "逻各斯S1Y模组")
