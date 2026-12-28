"""Buy one new operator on this row, with a reserved budget and real positions."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes as codes, lane_defense, lane_purchase as shop, normal_defense as normal
from stronghold.assistant import Assistant, run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import FIRST, OTHER, LEAD, TOKEN, change, text
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def ask(**kw):
    return dict(dict(code=TOKEN, round_no=5, offers=["初雪","哈洛德","真理","魔王"], budget=6,
                     reserve=3, trials=3, max_leaks=6), **kw)


class Conditions(unittest.TestCase):
    def test_check_existing_slots_and_row_before_simulation(self):
        with patch.object(normal, "simulate") as simulate:
            for bad in (dict(code=LEAD), dict(offers=["锏"]), dict(offers=[]), dict(offers=["截云"]*2),
                        dict(offers="砾"), dict(offers=[None]), dict(level=2), dict(level=True), dict(level=1),
                        dict(budget=-1), dict(reserve=2.5), dict(round_no=14), dict(cells=["A0"]),
                        dict(cells=["a3","A3"]), dict(cells=None), dict(directions=["UP","UP"]),
                        dict(directions=[]), dict(directions=["up"]), dict(units=[]), dict(max_leaks=True),
                        dict(replace=True), dict(level=1,offers=["角峰","野鬃","烈夏","折桠"])):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    shop.run(None, ask(**bad))
            simulate.assert_not_called()

    def test_match_scope_checks_the_row_and_preserves_the_original_board(self):
        with match_scope("MATK"):
            with self.assertRaisesRegex(ValueError,"真理.*出池"):
                shop._settings(ask(),None,None)
            a = ask(offers=["初雪","魔王","哈洛德"])
            del a["code"]
            shop.apply_question(a, text(FIRST), {}, None)
            payload, *_, code = shop._settings(a,None,None)
            self.assertEqual((code,payload["layers"]),("MATK",{"谢拉格":190}))
            self.assertEqual(payload["units"][1]["items"],["金精准狙击镜","可靠怀表"])
        self.assertIsNone(shop._settings(ask(),None,None)[-1])
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme,topic="ask")
            self.assertIn("买谁放哪能少漏", guide)
            self.assertIn("新人默认朝右", guide)

    def test_total_price_and_strict_limit_have_different_winners(self):
        rows = [dict(name=n, price=p, cash=6-p, leaks=v, cell="B3" if n else None, dir="RIGHT" if n else None)
                for n,p,v in [(None,0,[10,8]),("甲",1,[8,8]),("乙",3,[2,7]),("丙",4,[6,6])]]
        for reserve, target, best, minimum, cheapest in [(3,6,"乙","无","丙"), (3,8,"乙","甲","甲"),
                (3,10,"乙",None,None), (7,6,"无","无","丙"), (1,2,"乙","无","无")]:
            result = shop._rank(rows, [dict(name=n) for n in "甲乙丙"], reserve, target)
            names = [result[k]["name"] if result[k] else "无" for k in ("best","minimum","cheapest")]
            self.assertEqual(names, [best,minimum,cheapest])

    def test_no_silent_truncation_and_unchanged_prices(self):
        stage, units, _ = codes.read(TOKEN)
        tiles = [f"{12-i},{j+2}" for i,line in enumerate(codes.TILES[stage]) for j,c in enumerate(line) if c != "-"]
        layout = dict(board=units, moves=[None], prices=[3,3,1,4], stage_id="act3autochess_m04", seconds=110, tiles=tiles)
        with patch.object(normal,"simulate",side_effect=lambda *x:dict(layout)) as worker:
            for kw in (dict(cells=["C5"]),dict(cells=["A1"]),dict(trials=9),dict(directions=["LEFT","RIGHT","UP"])):
                with self.assertRaisesRegex(ValueError,"不可用|360"):
                    shop.run(None, ask(**kw))
            self.assertEqual(worker.call_count, 4)
            with patch.object(shop,"check_scale",side_effect=ValueError("余额")) as guard, self.assertRaisesRegex(ValueError,"余额"):
                shop.run(None,ask())
            guard.assert_called_once_with(135,110)
        with patch.object(normal,"simulate",side_effect=[dict(layout),dict(layout,prices=[3,3,2,4])]), \
                self.assertRaisesRegex(ValueError,"价格"):
            shop.run(None,ask())

    def test_seed_mismatch_and_no_spurious_purchase(self):
        case = dict(move=None,runs=[dict(seed=1,leaks=0,purchase=None)])
        with self.assertRaisesRegex(ValueError,"种子"):
            shop._observe({},4,{},[1,2],case)
        case["runs"][0]["purchase"] = {}
        with self.assertRaisesRegex(ValueError,"原盘"):
            shop._observe(dict(board=[]),4,dict(layers={},budget=0),[1],case)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Match(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_whole_row_alternate_budget_and_replay(self):
        r = run_local_tool(shop.NAME, ask(), battle_engine=self.engine)
        self.assertEqual((r["count"],r["simulations"],len(shop.case_keys(r))),(45,135,45))
        self.assertEqual(r["prices"], [3,3,1,4])
        self.assertEqual(r["original"]["leaks"], [10,8,10])
        self.assertEqual((r["best"]["name"],r["best"]["cell"],r["best"]["leaks"]), ("哈洛德","B3",[3,7,5]))
        self.assertIsNone(r["minimum"])
        self.assertEqual((r["cheapest"]["name"],r["cheapest"]["cell"],r["cheapest"]["cash"]),("魔王","C6",2))
        self.assertEqual(r["cheapest"]["leaks"], [6,5,6])
        self.assertEqual([o["passed"] for o in r["offers"]], [0,0,0,1])
        stage, units, layers = codes.read(r["best"]["code"])
        self.assertEqual(layers, {"维多利亚":4,"谢拉格":4})
        self.assertEqual(units[-1]["name"], "哈洛德")
        replay = lane_defense.run(self.engine,dict(stage=stage,units=units,layers=layers,round_no=5,trials=3))
        self.assertEqual(replay["original"]["leaks"], r["best"]["leaks"])
        table, = build_components(shop.NAME,r)
        self.assertIn("少留1块",table["rows"][-1][-1])
        self.assertIn("谢拉格 0→4 层",table["note"])

    def test_unaffordable_nobody_has_a_tile_and_too_little_to_reserve(self):
        r = shop.run(self.engine, ask(code=OTHER, round_no=4, cells=["A2"], offers=["山","截云"], budget=1, trials=1))
        self.assertTrue(all(o["blocked"] == "买不起" for o in r["offers"]))
        self.assertEqual(r["count"],1)
        self.assertIsNone(r["best"])
        r = shop.run(self.engine,ask(code=OTHER, round_no=4, cells=["A2","D2"],offers=["山","砾","截云"],
                                    seed=21,wave_seed=4,max_leaks=7))
        self.assertEqual([o["count"] for o in r["offers"]],[1,1,2])
        self.assertEqual(r["best"]["leaks"], [2,2,2])
        self.assertEqual(r["minimum"]["cell"], "D2")

    def test_claimed_and_new_layer_rewards_and_permanent_discounts(self):
        for prior, gifts in [(190,[]),(198,["谢拉格不融冰"])]:
            code = change(FIRST, f"谢拉格={prior}")
            r = shop.run(self.engine,ask(code=code, offers=["哈洛德"],cells=["B3"], trials=1))
            row = r["offers"][0]["best"]
            self.assertEqual((row["layers"]["谢拉格"],row["gifts"]),(prior+4,gifts))
        r = shop.run(self.engine,ask(code=change(FIRST,"远见=150"),offers=["渡桥","凯瑟琳","初雪"],cells=["B3"],trials=1))
        self.assertEqual(r["prices"],[1,1,3])

    def test_purchase_equipment_can_merge_away_a_worn_copy(self):
        code = change(FIRST,"锏.1=精准狙击镜")
        r = shop.run(self.engine,ask(code=code,offers=["承曦格雷伊"],cells=["B3"],trials=1))
        row = r["offers"][0]["best"]
        self.assertEqual(row["removed"],[["锏","精准狙击镜"]])
        self.assertEqual(row["gifts"],["金精准狙击镜"])
        self.assertEqual(codes.read(row["code"])[1][1]["items"], ["可靠怀表"])
        self.assertEqual(codes.read(code)[1][1]["items"], ["精准狙击镜","可靠怀表"])
        self.assertIn("被合掉",build_components(shop.NAME,r)[0]["note"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_context_carries_the_board_and_ordinary_store_bans(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(shop.NAME,round_no=5,budget=6,reserve=3,offers=["哈洛德","魔王","初雪"],
                 cells=["B3","C6"],directions=["RIGHT","UP"],trials=3,max_leaks=6),
            reply("留3块守不住每场6只。魔王放C6朝右能守住，三场漏6、5、6，买完剩2块。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        battle_engine=BattleEngine.configured(), allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -ban MATK -队 {TOKEN} 第5轮6块留3块，哈洛德、魔王、初雪买谁上B3或C6？朝右或朝上，三场每场最多漏6只。")
            self.assertIn("魔王放C6",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first,last = provider.requests
        self.assertIn(shop.NAME,{t["name"] for t in first["tools"]})
        data = json.loads(next(row["output"] for row in last["history"] if row.get("call_id")==shop.NAME and "output" in row))
        self.assertEqual((data["count"],data["ban_code"]),(13,"MATK"))
        self.assertIsNone(data["minimum"])
        self.assertEqual(data["cheapest"]["leaks"],[6,5,6])

