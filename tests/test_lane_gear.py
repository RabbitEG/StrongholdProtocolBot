"""Fixed-board gear decisions with real Match traces and a synthetic QQ ticket."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes as codes, lane_defense, lane_gear as gear, normal_defense as normal
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import FIRST, OTHER, TOKEN, text
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def args(**kw):
    return dict(dict(code=TOKEN, loose=["炎国短刀", "可靠怀表"], round_no=5, trials=3, max_leaks=9), **kw)


class Plan(unittest.TestCase):
    def test_deduplicate_equal_items_and_keep_order_on_one_holder(self):
        def kits(**kw):
            return gear._settings(args(**kw), None, None)[2]
        rows = kits()
        self.assertEqual(len(rows), 1 + 10 + 10 + 20)
        self.assertEqual(len(set(map(str, rows))), len(rows))
        self.assertEqual(kits(wearers=["锏"])[-1]["give"], [["锏","可靠怀表"], ["锏","炎国短刀"]])
        self.assertEqual(len(kits(loose=["金可靠怀表"] * 2)), 1 + 5 + 5 + 10)
        self.assertEqual(len(kits(loose=["变形同构体"] * 2)), 1 + 5 + 10)
        full = kits(code=FIRST, loose=["金炎国短刀"], wearers=["锏"])
        self.assertEqual(full, [dict(give=[], keep=["金炎国短刀"])])

    def test_catalog_and_bad_conditions_fail_before_engine(self):
        with patch.object(normal, "simulate") as simulate:
            for bad in (dict(loose=None), dict(loose=[]), dict(loose=["盾"] * 3), dict(loose=[None]),
                        dict(loose=["拟态物质"]), dict(loose=["信标"]), dict(code=FIRST),
                        dict(loose=["天马之枪","天马之盔"]), dict(loose=["炎国短刀"] * 2),
                        dict(wearers=[]), dict(wearers=[["角峰"]]), dict(wearers=["初雪"]),
                        dict(wearers=["锏"] * 2), dict(round_no=14), dict(code=None), dict(units=[]),
                        dict(stage=4), dict(layers={}), dict(board_from="a"), dict(max_leaks=True),
                        dict(max_leaks=-1), dict(trials=9), dict(replace=True), dict(code=TOKEN[:-1])):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    gear.run(None, args(**bad))
            simulate.assert_not_called()

    def test_complementary_gear_conflicts_with_old_loadout_even_on_another_operator(self):
        stage, units, _ = codes.read(TOKEN)
        units[0]["items"] = ["天马之盔"]
        with self.assertRaisesRegex(ValueError, "天马之耀"):
            gear._settings(args(code=codes.encode(stage, units), wearers=["锏"], loose=["天马之枪"]), None, None)
        units[0]["items"] = ["变形同构体"]
        payload, _, kits, _ = gear._settings(args(code=codes.encode(stage, units), wearers=["角峰"],
                                                   loose=["变形同构体","天马之枪"]), None, None)
        self.assertEqual(len(kits), 2)
        self.assertEqual(kits[-1]["give"], [["角峰","天马之枪"]])
        self.assertEqual(payload["units"], units)

    def test_ticket_cannot_replace_equipment_or_mix_two_boards(self):
        question = text(FIRST, "甲队") + "\n" + text(OTHER, "乙队")
        with self.assertRaises(ValueError):
            gear.apply_question({}, question, {}, None)
        request = dict(board_from="b")
        gear.apply_question(request, question, {}, None)
        self.assertEqual(request, {"code": OTHER})
        with self.assertRaises(ValueError):
            gear.apply_question(dict(code=TOKEN), text(FIRST), {}, None)
        with self.assertRaisesRegex(ValueError, "技能"):
            gear._settings(args(), None, {"锏": (1,)})
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme, topic="ask")
            self.assertIn("能留一件吗", guide)
            self.assertIn("只填空位", guide)

    def test_charge_all_cases_and_fail_on_missing_or_inconsistent_results(self):
        stage, units, _ = codes.read(TOKEN)
        base = dict(board=units, stage_id="act3autochess_m04", seconds=110, wave="A")
        layout = dict(base, moves=[None])
        with patch.object(normal, "simulate", return_value=dict(layout)), \
                patch.object(gear, "check_scale", side_effect=ValueError("余额")) as charge:
            with self.assertRaisesRegex(ValueError, "余额"):
                gear.run(None, args())
            charge.assert_called_once_with(123, 110)
        request = args(wearers=["锏"], loose=["可靠怀表"])
        kits = gear._settings(request, None, None)[2]
        for field, value in [("wave","B"), ("moves",kits[::-1]), ("cases",[]), ("runs",[]),
                             ("runs",[dict(seed=i,leaks=True) for i in range(1,4)])]:
            batch = dict(base, moves=kits, cases=[dict(move=k,runs=[]) for k in kits])
            if field == "runs":
                batch["cases"][0]["runs"] = value
            else:
                batch[field] = value
            with self.subTest(field=field), patch.object(normal, "simulate", side_effect=[dict(layout),batch]), \
                    self.assertRaisesRegex(ValueError,"波次|种子"):
                gear.run(None, request)

    def test_goal_needs_a_different_single_item_placement_than_the_lowest_total(self):
        stage, units, _ = codes.read(TOKEN)
        rows = [dict(give=[], keep=["炎国短刀"], leaks=[5,5]),
                dict(give=[["锏","炎国短刀"]], keep=[], leaks=[0,5]),
                dict(give=[["角峰","炎国短刀"]], keep=[], leaks=[3,3])]
        result = gear._rank(rows, 3, units, stage, {})
        self.assertEqual(result["best"]["leaks"], [0,5])
        self.assertEqual(result["minimum"]["leaks"], [3,3])
        self.assertIsNone(gear._rank(rows, 2, units, stage, {})["minimum"])
        self.assertEqual(gear._rank(rows, 5, units, stage, {})["minimum"]["give"], [])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Match(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_single_wearer_and_split_use_the_same_samples(self):
        r = run_local_tool(gear.NAME, args(), battle_engine=self.engine)
        self.assertEqual((r["count"], r["simulations"], len(gear.case_keys(r))), (41,123,41))
        self.assertEqual([g["count"] for g in r["groups"]], [1,5,5,10,20])
        self.assertEqual(r["original"]["leaks"], [10,8,10])
        self.assertEqual(r["minimum"]["give"], [["耶拉","可靠怀表"]])
        self.assertEqual(r["minimum"]["keep"], ["炎国短刀"])
        self.assertEqual(r["minimum"]["leaks"], [8,9,9])
        self.assertEqual(r["best"]["give"], [["锏","炎国短刀"], ["锏","可靠怀表"]])
        self.assertEqual(r["best"]["leaks"], [8,8,8])
        self.assertEqual(r["tied"], 2)
        table, = build_components(gear.NAME, r)
        self.assertEqual(table["rows"][2][-1], "达标最省")
        self.assertEqual(table["rows"][3][-1], "漏得最少")
        stage, units, layers = codes.read(r["minimum"]["code"])
        self.assertTrue(all("skill" in u for u in units))
        self.assertEqual(units[2]["items"], ["可靠怀表"])
        replay = lane_defense.run(self.engine, dict(stage=stage, units=units, layers=layers, round_no=5, trials=3))
        self.assertEqual(replay["original"]["leaks"], r["minimum"]["leaks"])

    def test_keep_existing_gear_layers_and_preference_for_unused_items(self):
        r = gear.run(self.engine, args(code=FIRST, loose=["金可靠怀表","迅捷作战粮"], wearers=["角峰","锏"]))
        self.assertEqual((r["count"], r["best"]["leaks"]), (5, [7,7,7]))
        _, units, stacks = codes.read(r["best"]["code"])
        self.assertEqual(units[0]["items"], ["金可靠怀表","迅捷作战粮"])
        self.assertEqual(units[1]["items"], ["金精准狙击镜","可靠怀表"])
        self.assertEqual(stacks, {"谢拉格":190})
        r = gear.run(self.engine, args(code=OTHER, loose=["金迅捷作战粮"], wearers=["赫拉格"], trials=1))
        self.assertEqual(r["count"], 1)
        self.assertIsNone(r["minimum"])
        self.assertIn("没有能穿", build_components(gear.NAME,r)[0]["note"])

    def test_without_code_and_reverse_order_after_one_slot(self):
        stage, units, layers = codes.read(OTHER)
        units[0]["items"] = ["金炎国短刀"]
        r = gear.run(self.engine, dict(units=units, layers=layers, stage=stage, round_no=4,
                                      loose=["金炎国短刀","变形同构体"], wearers=["烈夏","乌啾"]))
        self.assertEqual(r["count"], 9)
        self.assertTrue(all([who for who, _ in row["give"]].count("烈夏") <= 1 for row in r["rows"]))
        self.assertEqual(r["board"][0]["items"], ["金炎国短刀"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_ticket_supplies_real_board_and_sampled_result(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"], compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(gear.NAME, round_no=5, loose=["炎国短刀","可靠怀表"], wearers=["锏","耶拉"], max_leaks=9, trials=3),
            reply("每场最多漏9只，怀表给耶拉就够了，三场漏8、9、9，留下短刀。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        battle_engine=BattleEngine.configured(), allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post(f"/ask -队 {TOKEN} 第5轮，炎国短刀和可靠怀表只在锏和耶拉之间分，试3场，每场最多漏9只，能留一件吗？")
            self.assertIn("怀表给耶拉", self.last())
        self.assertEqual(self.store.get(1).stage, "complete")
        first, last = provider.requests
        self.assertIn(gear.NAME, {t["name"] for t in first["tools"]})
        data = json.loads(next(row["output"] for row in last["history"]
                               if row.get("call_id") == gear.NAME and "output" in row))
        self.assertEqual(data["count"], 11)
        self.assertEqual(data["minimum"]["give"], [["耶拉","可靠怀表"]])
        self.assertEqual(data["minimum"]["leaks"], [8,9,9])
        self.assertEqual(data["best"]["leaks"], [8,8,8])

