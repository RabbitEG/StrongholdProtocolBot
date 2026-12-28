"""Explicit actor assumptions, measured components and plain-language comparisons."""

import json
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine, BATTLE_NAME
from stronghold.damage_breakdown import breakdown, resistance_explanation_gap
from stronghold.loadout_evidence import Loadouts
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_layout import capture_report, compose_report
from stronghold.report_data import capture_charts
from stronghold.routing import TopicRouter
from stronghold.settings import load_config
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route

QUESTION = (
    "精锐逻各斯 S3，潜能1，满练，空装，单人打领袖轮领袖固定靶，1200防50抗，种子42，"
    "打120战斗秒。不带模组、Y模组和Δ模组各打多少？分解个人总伤，列出比不带增加了百分之几。"
)


def example():
    plans = []
    for label, module, code in [("无模组", "none", None), ("Y模组", "y", "A-Y"), ("Δ模组", "d", "A-D")]:
        u = dict(
            uid="main",
            name="逻各斯",
            chessId="x",
            skillIndex=2,
            potential=1,
            cultivate=3,
            items=[],
            moduleId=module,
        )
        p = dict(name=u["name"], skill={"number": 3}, elite=True, potential=1, cultivation=3, module=module)
        if code:
            p["module_info"] = dict(id=module, type=code, default=module == "y")
        damage = dict(none=100, y=120, d=145)[module]
        types = dict(arts=100, elemental=45) if code == "A-D" else dict(arts=damage)
        f = dict(
            units={"main": dict(leader_damage=damage, leader_types=types)},
            focus={"leader_damage": damage},
            panels_first_seed={"main": p},
        )
        plans.append(dict(label=label, roster=[u], focus=["main"], points=[{"fights": [f]}]))
    return dict(
        plans=plans,
        targets={"a": {}},
        metric="leader_damage",
        rules_revision="test",
        complete=True,
        window_s=120,
        seeds=[1],
        _partial_verified=True,
        battle_result_id=1,
        target_kind="fixed",
    )


class LoadoutTests(unittest.TestCase):
    def test_rank_question_reopens_actor_but_gear_does_not(self):
        for q in ("逻各斯进阶与否", "进阶和普通逻各斯", "逻各斯进阶还是不进阶", "是否进阶逻各斯",
                  "各种配装再区分进阶与否"):
            self.assertFalse(Loadouts.parse(q, {"逻各斯"}, ["精锐逻各斯"]).actors, q)
        for q in ("逻各斯进阶狙击镜", "逻各斯进阶的谢拉格不融冰", "狙击镜进阶前后", "装备进阶与否"):
            b = Loadouts.parse(q, {"逻各斯"}, ["普通逻各斯"])
            self.assertIs(b.actors[0].elite, False, q)
        b = Loadouts.parse("逻各斯进阶与否，精锐斥罪保持不变", {"逻各斯", "斥罪"})
        self.assertEqual([(a.name, a.elite) for a in b.actors], [("斥罪", True)])

    def test_solo_subject_absent_even_if_party_is_allowed(self):
        requested = Loadouts.parse("普通能天使S3，潜能1", {"能天使"})
        self.assertIn("能天使", requested.check(example())[0])

    def test_multiple_modules_and_ignored_request(self):
        b = Loadouts.parse(QUESTION, {"逻各斯"})
        self.assertEqual(b.actors[0].modules, {"none", "Y", "D"})
        self.assertEqual(b.check(example()), ("", ""))
        for field, v in (("elite", False), ("potential", 6), ("cultivation", 0), ("module", "y")):
            r = example()
            panel = r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["main"]
            panel[field] = v
            if field == "module":
                panel.update(module_info=dict(id=v, type="A-Y"))
            self.assertTrue(b.check(r)[0], field)
        r = example()
        r["plans"].pop()
        self.assertIn("Δ模组", b.check(r)[1])
        r = example()
        r["plans"][0]["roster"][0]["items"] = ["other"]
        self.assertTrue(b.check(r)[1])

    def test_attribute_scope_followup_and_alternatives(self):
        b = Loadouts.parse("普通能天使S3，潜能1，满练，无模组。", {"能天使"})
        self.assertIs(b.actors[0].elite, False)
        b = Loadouts.parse("换成普通，改为满潜，无模组。", {"逻各斯"}, [QUESTION])
        self.assertIs(b.actors[0].elite, False)
        self.assertEqual(b.actors[0].modules, {"none"})
        self.assertEqual(b.actors[0].potential, 6)
        b = Loadouts.parse("普通贝洛内S1，精锐斥罪S1一潜。", {"贝洛内", "斥罪"})
        self.assertEqual(
            {a.name: (a.elite, a.potential) for a in b.actors}, {"贝洛内": (False, None), "斥罪": (True, 1)}
        )
        for phrase in (
            "比较普通和精锐逻各斯",
            "逻各斯打普通固定靶",
            "逻各斯是否带模组",
            "普通轮逻各斯S3打精锐敌人",
            "逻各斯1潜和满潜差多少",
        ):
            self.assertFalse(Loadouts.parse(phrase, {"逻各斯"}).actors, phrase)

    def test_resistance_explanation_must_match_measured_change(self):
        line = "法术分项减少23,884.01，降35.71%，主要因为法抗公式下（1-0.65）÷（1-0.40）≈0.5833。"
        self.assertIn("-41.67%", resistance_explanation_gap(line))
        self.assertFalse(resistance_explanation_gap(line.replace("35.71", "41.67")))
        self.assertFalse(resistance_explanation_gap(line.replace("因为", "若忽略减抗，因为")))
        self.assertFalse(resistance_explanation_gap(
            "法术下降35.71%，因为实际法抗按减抗后计算 (1-0.55)/(1-0.30)=0.6429。"))

    def test_damage_parts_have_same_unit_and_denominator(self):
        r = example()
        b = breakdown([r], QUESTION)
        self.assertEqual(b.measured.tables[0]["rows"][-1], ["Δ模组", "145.00", "1.21", "+45.00%"])
        self.assertEqual(b.measured.tables[1]["rows"][-1], ["Δ模组", "100.00", "45.00"])
        self.assertTrue(b.conflict("Δ模组元素伤害为28。"))
        self.assertIn("Δ模组比无模组总伤 +45.00，分项变化为法术 +0.00，元素 +45.00", b.measured.summary)
        self.assertFalse(b.conflict("Δ模组元素伤害为45。"))
        self.assertFalse(b.conflict("Δ模组元素伤害31%。"))
        r["plans"][2]["points"][0]["fights"][0]["units"]["main"]["leader_types"]["arts"] = 20
        self.assertIsNone(breakdown([r], QUESTION))


class LoadoutDelivery(unittest.IsolatedAsyncioTestCase):
    async def test_rejected_measurement_cannot_leak_and_no_crossing_claim_retried(self):
        load_config()
        engine = BattleEngine.configured()
        if engine is None:
            self.skipTest("需要本机引擎")

        def call(bad):
            plans = [
                dict(label=label, units=[dict(name="逻各斯", skill=3, potential=1, elite=True, module=m)])
                for label, m in zip(["无模组", "Y模组", "Δ模组"], ["Y" if bad else "none", "Y", "Δ"])
            ]
            args = dict(
                plans=plans,
                seed=42,
                trials=1,
                time_s=120,
                boss_round=True,
                target=dict(kind="fixed", defense=1200, resistance=50, hp=1000000000, leader_threshold=True),
            )
            return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(args), str(bad))], [])

        d = route("battle", compare=True, all_leaders=False, objectives=["battle_damage"])
        router = TopicRouter(mode="model", model_primary=TracingProvider([d]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider(
            [
                call(True),
                call(False),
                ModelTurn("三条曲线全程无交点。", [], []),
                ModelTurn("120秒时Δ模组最高，约13.97万，中途有反超。", [], []),
            ]
            + [ModelTurn("资料不足。", [], [])] * 3
        )
        bot = Assistant(
            provider,
            KnowledgeStore(),
            router=router,
            battle_engine=engine,
            public_search=False,
            require_numeric_workflow=True,
            allow_python=True,
        )
        with capture_answer_receipt() as receipt, capture_report(True) as report, capture_charts() as charts:
            reply = await bot.answer(QUESTION, "test", "test")
            _, _, sections = compose_report(report, QUESTION, reply, charts)
        runs = [e for e in receipt.trace if e.get("tool") == BATTLE_NAME]
        self.assertEqual([r["comparison_accepted"] for r in runs], [False, True], str(runs)[:800])
        self.assertTrue(any(e["stage"] == "damage_conflict" for e in receipt.trace), reply)
        self.assertTrue(any(e["stage"] == "verified_answer" for e in receipt.trace), reply)
        tables = {s["id"]: s for s in sections if s["kind"] == "table"}
        self.assertIn("83,480.46", str(tables["measured-amounts"]))
        self.assertIn("39,131.95", str(tables["measured-types"]))
        self.assertNotIn("全程无交点", reply)
