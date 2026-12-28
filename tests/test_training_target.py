"""Regression tests at the prompt, tool submission and answer checks."""
import unittest
from itertools import product
from unittest.mock import patch

from stronghold import static_hits
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_inputs import BattleInputs
from stronghold.observation_grid import ObservationGrid
from stronghold.providers import ModelTurn
from stronghold.training_target import TrainingTarget
from tests.test_assistant import TracingProvider
from tests.test_battle_findings import RecordedEngine
from tests.test_requested_battle import Router, Store, experiment, request


def policy(question, previous=()):
    inputs = BattleInputs.parse(question, previous_questions=previous, followup=bool(previous))
    grid = ObservationGrid.parse(question, inputs, previous)
    return TrainingTarget.for_question(question, inputs, grid, previous)


class TrainingTargetTests(unittest.TestCase):
    def test_only_selected_practice_targets_use_defaults(self):
        for q in ("打第15回合领袖", "六个boss分别多少", "计算攻击面板", "打固定靶还是打真实领袖"):
            self.assertFalse(policy(q).values, q)
        blank = policy("普通固定靶")
        self.assertEqual(blank.values, dict(defense=800, resistance=30))
        submitted = {"target":dict(kind="fixed", defense=0, resistance=0, hp=500)}
        self.assertTrue(blank.bind(submitted))
        self.assertEqual(submitted["target"], dict(kind="fixed", defense=800, resistance=30, hp=500))
        self.assertFalse(blank.bind(submitted))
        self.assertFalse(blank.bind({"target":dict(kind="round15_profile")}))
        self.assertTrue(blank.gap(dict(target_kind="fixed", targets={"fixed":{"stats":{"def":0, "res":0}}})))

    def test_ranges_explicit_overrides_and_modifiers(self):
        self.assertEqual(policy("普通固定靶，0防0抗").values, dict(defense=0,resistance=0))
        for axis in ("防御0或800", "防御0至800", "扫不同的防御", "高防"):
            self.assertEqual(policy("固定靶"+axis).values, {"resistance":30}, axis)
        self.assertEqual(policy("固定靶无视300防御和20法抗").values, dict(defense=800,resistance=30))
        self.assertEqual(policy("法抗改成0", ("固定靶防御600法抗40",)).values, dict(defense=600,resistance=0))
        self.assertEqual(policy("法抗改成0", ("固定靶防御600或1000",)).values, dict(resistance=0))
        self.assertFalse(policy("改打第15回合领袖", ("固定靶0防0抗",)).values)

    def test_negative_base_resistance_and_effective_res_floor(self):
        case = dict(kind='arts', label='法术', attack=1000, ignore_flat=20)
        target = policy("固定靶法抗负20")
        args = dict(cases=[case],hit_limit=False)
        self.assertTrue(target.bind(args,scan=True))
        self.assertEqual(args["resistance"],-20)
        self.assertEqual(static_hits.calculate(**args)["cases"][0]["rows"][0][2],1000)
        with self.assertRaises(ValueError):
            static_hits.calculate(cases=[case], resistance=-101)
        with self.assertRaises(ValueError):
            static_hits.calculate(cases=[case], defense=-1)
        packet = dict(damage_type='arts', attack=1000)
        self.assertTrue(target.bind(packet,packet=True))
        self.assertEqual(packet['mitigation_stat'],0)
        self.assertFalse(target.bind(dict(damage_type='true'),packet=True))

    def test_base_stats_claims(self):
        blank = policy("固定靶")
        self.assertTrue(blank.conflict("固定靶，0防0抗。"))
        self.assertTrue(blank.conflict("普通固定靶，法抗60。"))
        for q in ("普通固定靶，防御800，法抗30。","固定靶无视20法抗。","假如固定靶防御300。"):
            self.assertFalse(blank.conflict(q), q)
        self.assertTrue(static_hits.packet_review({}, "无视法抗属于攻击者的穿透，因此不与减抗叠加计算。"))
        self.assertFalse(static_hits.packet_review({}, "减抗和穿透可以同时生效。"))


class TrainingDelivery(unittest.IsolatedAsyncioTestCase):
    async def answer(self, q, args, *claims):
        turns = [ModelTurn("", [experiment(a,str(i)) for i,a in enumerate(args)], [])]
        turns += [ModelTurn(c, [], []) for c in (*claims, *["已按各组同样的条件计算。"]*4)]
        engine = RecordedEngine()
        bot = Assistant(TracingProvider(turns),Store(),router=Router(),battle_engine=engine,
                        public_search=False,require_numeric_workflow=True)
        with patch("stronghold.assistant.project_experiment",return_value={}), \
             patch("stronghold.assistant.compact_tool_result",return_value={}), \
             capture_answer_receipt() as receipt:
            text = await bot.answer(q, "group", "user")
        return text,receipt.trace,engine.requests

    async def test_drift_repaired_before_execution_without_posthoc_rewrite(self):
        q = "逻各斯 S1 和 S3 打固定靶 100 战斗秒，累计伤害各多少，差距多少？"
        text,trace,args = await self.answer(q, [request(defense=0,resist=0)], "仅种子42单场，不能推断随机波动。")
        self.assertEqual(len(args),1)
        self.assertEqual(args[0]["target"],dict(kind='fixed',defense=800,resistance=30))
        self.assertNotIn("damage_conflict",[e["stage"] for e in trace])
        self.assertIn("verified_answer",[e["stage"] for e in trace])
        self.assertNotIn("单场无随机波动",text)

    async def test_one_actor_four_targets_no_second_plan_needed(self):
        q = "逻各斯S1，固定靶防御0或800、法抗0或50，打100战斗秒，各种组合累计伤害和平均DPS多少？"
        args = [request(defense=d,resist=r) for d,r in product([0,800],[0,50])]
        for a in args:
            a["plans"] = a["plans"][:1]
        text,trace,_ = await self.answer(q,args)
        self.assertIn("verified_answer",[e["stage"] for e in trace],text)
        self.assertIn("固定靶｜累计伤害与窗口 DPS",text)
        text,trace,_ = await self.answer(q,args[:-1])
        self.assertNotIn("verified_answer",[e["stage"] for e in trace])
        self.assertNotIn("partial_answer",[e["stage"] for e in trace])
        text,trace,_ = await self.answer(q.replace("逻各斯S1","逻各斯两种配装"),args)
        self.assertNotIn("verified_answer",[e["stage"] for e in trace])
        self.assertIn("可比较的不同方案",str(trace))
