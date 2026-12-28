"""Manual summons through the pinned Match and a temporary QQ queue."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import lane_summons as sut, lane_defense, methods, normal_defense as normal
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import text
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


SUPPORT = "B1.AQHBMCECBUMHEFIQRIGBAZI5CATRIGGP5A"
FULL = "B1.BEHA2ECSAQIIUHQQB4LBA7YVCBIAYEDSAMIDIHIQKJSQ"
GEAR = "B2.AQDA4FQIAAAIEDI4JQJXEFIQAAAIUDAQAAAGKHIQAAACOFAYAAAAZPQVXY"
SNIPER = "B1.ASHRMEECBUMGKFIQT66A"
SHIELD = "B1.ARERMCECBUMGKFIQQGEQ"
WOLF = "B1.AQEBMGECBUMGKFIQAIEA"


def ask(**kw):
    return dict(dict(code=SUPPORT, owner="凯瑟琳", round_no=5), **kw)


class Choices(unittest.TestCase):
    def test_malformed_boards_and_actions_do_not_enter_match(self):
        with patch.object(normal,"simulate") as sim:
            for kw in (dict(stage=4),dict(units=[]),dict(layers={}),dict(owner="鸿雪"),dict(owner=None),
                       dict(round_no=14),dict(max_leaks=True),dict(max_deploy=4),dict(max_deploy=0),
                       dict(spots=[]),dict(spots=["E1"]),dict(spots=["A0"]),dict(spots=["a1","A1上"]),
                       dict(spots=["B3下","b3↓"]),dict(spots=[{}]),dict(spots=["B3 下"]),
                       dict(plans=None),dict(plans=[[]]),dict(plans=[["A2"]]),dict(plans=[["B3上","B3下"]]),
                       dict(plans=[["B3右"],["B3→"]]),dict(plans=[["B3右"]],spots=["B3"]),
                       dict(plans=[["B3右"]],max_deploy=1),dict(trials=13),dict(foo="abc")):
                with self.subTest(kw=kw), self.assertRaises(ValueError):
                    sut.run(None,ask(**kw))
            sim.assert_not_called()

    def test_question_keeps_equipment_and_layers_and_help(self):
        a = dict(round_no=5,owner="凯瑟琳",spots=["d2→","b3"])
        choices = sut.apply_question(a,text(GEAR),{},None)
        payload, selection, _ = sut._settings(a,None,choices)
        self.assertEqual(selection["spots"],["D2右","B3上","B3右","B3下","B3左"])
        self.assertEqual(payload["layers"],{"谢拉格":190})
        self.assertEqual(payload["units"][1]["items"],["金精准狙击镜","可靠怀表"])
        self.assertEqual(payload["units"][0]["skill"],1)
        for scheme in COMMAND_SCHEMES.values():
            guide = help_text(scheme, topic="ask")
            self.assertIn("鸿雪的打字机摆哪格",guide)
            self.assertIn("指定摆法",guide)
        for q in ("第5轮鸿雪的打字机摆哪格、朝哪？不手摆呢？","狼群战术点怎么选？","凯瑟琳支援装置朝谁？"):
            cards = methods.recommend(q,dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ"),{sut.NAME})
            self.assertEqual([m.tool for m in cards],[sut.NAME])

    def test_limited_hand_range_overbooking_and_shared_square(self):
        cells = [dict(row=r,col=c) for r in range(9,13) for c in range(2,10)]
        layout = dict(board=[],info=dict(id="token",limit=2,name="平台",cells=cells))
        with self.assertRaisesRegex(ValueError,"360"):
            sut._placements(layout,dict(max_deploy=2),1)
        with self.assertRaisesRegex(ValueError,"只发2"):
            sut._placements(layout,dict(plans=[["B3上","C3上","D3上"]]),1)
        with self.assertRaisesRegex(ValueError,"不能放在D9"):
            sut._placements(layout,dict(plans=[["D9上"]]),1)
        _, plans, _, _ = sut._placements(layout,dict(spots=["B3上","B3右","C4下"],max_deploy=2),2)
        self.assertEqual(plans,[[],["B3上"],["B3右"],["C4下"],["B3上","C4下"],["B3右","C4下"]])
        layout["info"]["cells"] = []
        self.assertEqual(sut._placements(layout,dict(max_deploy=1),1)[1],[[]])

    def test_rank_distinguishes_fewest_best_and_ties(self):
        plans = [[],["B3下"],["B3上"],["B3下","C4上"]]
        values = [([0,4],[1,2]),([2,3],[2,3]),([2,3],[3,3]),([1,2],[4,3])]
        out = sut._rank(plans,values,3,{})
        self.assertEqual(out["minimum"]["spots"],plans[1])
        self.assertEqual(out["by_count"][1]["tied"],2)
        self.assertEqual(out["best"]["spots"],plans[-1])
        self.assertIsNone(sut._rank(plans,values,1,{})["minimum"])
        self.assertEqual(sut._rank(plans,[values[0]]*4,4,{})["best"]["spots"],[])

    def test_reserve_all_and_reject_mismatched_batches(self):
        layout = dict(board=[dict(name="凯瑟琳",skill=1,row=11,col=4)],stage="四",stage_id="act3autochess_m04",
                      wave="one",seconds=80,info=dict(name="装置",skill=1,id="t",cells=[dict(row=10,col=4)],limit=1))
        with patch.object(normal,"simulate",return_value=layout) as sim, patch.object(
                sut,"check_scale",side_effect=ValueError("限额")) as guard, self.assertRaisesRegex(ValueError,"限额"):
            sut.run(None,ask(trials=2))
        guard.assert_called_once_with(10,80)
        self.assertEqual(sim.call_count,1)
        for cases in ([],[dict(spots=[],runs=[]) for _ in range(5)]):
            with patch.object(normal,"simulate",side_effect=[layout,dict(cases=cases)]), self.assertRaisesRegex(ValueError,"摆法"):
                sut.run(None,ask())
        def missing(engine,payload):
            if payload.get("layout_only"):
                return layout
            return dict(cases=[dict(spots=p,runs=[dict(seed=2,leaks=0,exits=1)]) for p in payload["placements"]])
        with patch.object(normal,"simulate",missing), self.assertRaisesRegex(ValueError,"样本"):
            sut.run(None,ask())


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Match(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_two_devices_matter_and_do_not_occupy_operator_slots(self):
        r = run_local_tool(sut.NAME,ask(trials=3),battle_engine=self.engine)
        self.assertEqual((r["count"],r["simulations"],len(sut.case_keys(r)),r["stock"]),(21,63,21,2))
        self.assertEqual(r["original"]["leaks"],[2,2,2])
        self.assertEqual(r["by_count"][1]["best"]["leaks"],[2,0,0])
        self.assertEqual(r["minimum"]["spots"],["B3右","C6左"])
        self.assertEqual(r["best"]["facing"],["霜叶","凯瑟琳"])
        self.assertEqual(r["best"]["leaks"],[0,0,0])
        table, = build_components(sut.NAME,r)
        self.assertIn("B3右（霜叶）",table["rows"][-1][0])
        full = sut.run(self.engine,ask(code=FULL,round_no=6,trials=2,max_leaks=4))
        self.assertEqual((len(full["board"]),full["minimum"]["spots"],full["best"]["leaks"]),(8,["B6左"],[4,4]))

    def test_direction_and_comparison_with_same_operator_on_old_board(self):
        r = sut.run(self.engine,ask(code=SNIPER,owner="鸿雪",trials=2,plans=[["B6下"],["B6上"],["C6右"]],max_leaks=6))
        self.assertEqual([v[1] for v in r["cases"]],[[9,9],[6,6],[7,7],[6,6]])
        self.assertEqual((r["tied"],r["passed"]),(2,2))
        table, = build_components(sut.NAME,r)
        self.assertEqual([row[0] for row in table["rows"]],["不手摆","B6下","B6上","C6右"])
        self.assertEqual([row[-1] for row in table["rows"]],["未达标","并列最稳","未达标","并列最稳"])
        unchanged = sut.run(self.engine,ask(code=WOLF,owner="伺夜",trials=2,max_leaks=5))
        self.assertEqual(unchanged["best"],unchanged["original"])
        self.assertEqual((unchanged["count"],unchanged["stock"]),(25,1))
        self.assertNotIn("B2",unchanged["cells"])
        original = lane_defense.run(self.engine,dict(stage=4,round_no=5,units=[
            {k:v for k,v in u.items() if k not in ("module","auto")} for u in unchanged["board"]],trials=2))
        self.assertEqual(original["original"]["leaks"],unchanged["original"]["leaks"])

    def test_skill_rebuilds_the_real_hand(self):
        for skill,name in [(1,"白铁™多功能平台"),(3,"铁钳号·原型机")]:
            r = sut.run(self.engine,dict(owner="白铁",round_no=4,stage=4,units=[dict(name="白铁",skill=skill)],
                                         spots=["B2上"],max_deploy=1))
            self.assertEqual((r["summon"],r["skill"],r["stock"]),(name,skill,2))
        for skill in (1,3):
            with self.assertRaisesRegex(ValueError,"没有唯一可手摆"):
                sut.run(self.engine,dict(owner="淬羽赫默",round_no=4,units=[dict(name="淬羽赫默",skill=skill)]))
        r = sut.run(self.engine,dict(owner="淬羽赫默",stage=4,round_no=4,units=[dict(name="淬羽赫默",skill=2)],spots=["B2下"]))
        self.assertEqual(r["summon"],"夜灯")

    def test_rejects_real_occupied_tile_and_wolf_outside_owner_range(self):
        for owner,code,spot in [("凯瑟琳",SUPPORT,"B5右"),("伺夜",WOLF,"B2右"),("涤火杰西卡",SHIELD,"C2右")]:
            with self.subTest(owner=owner), self.assertRaisesRegex(ValueError,"合法空格"):
                sut.run(self.engine,ask(owner=owner,code=code,plans=[[spot]]))

    def test_three_hand_copies_and_two_batches(self):
        r = sut.run(self.engine,ask(owner="夜莺",code="B1.AQPRMGECBUMGKFIQ4BOQ",round_no=7,
                                     spots=["B4右","B3右","B6右"],max_deploy=3,max_leaks=7))
        self.assertEqual((r["stock"],r["count"],r["minimum"]["spots"]),(3,8,["B4右","B6右"]))
        r = sut.run(self.engine,ask(owner="鸿雪",code=SNIPER,trials=2,max_leaks=6))
        self.assertEqual((r["count"],r["simulations"],r["best"]["spots"],r["tied"]),(53,106,["B6下"],10))
        self.assertEqual(r["best"]["leaks"],[6,6])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_question_carries_board_and_summoner(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(sut.NAME,round_no=5,owner="涤火杰西卡",trials=2,max_leaks=5),
            reply("这盘不手摆机动盾，两场各漏5只。只有C6能放，四个方向都试过，两场都漏7只。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        battle_engine=BattleEngine.configured(), allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -队 {SHIELD} 第5轮涤火杰西卡的机动盾放哪能少漏？试两场，最多漏5只。")
            self.assertIn("不手摆机动盾",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first,last = provider.requests
        self.assertIn(sut.NAME,{t["name"] for t in first["tools"]})
        data = json.loads(next(row["output"] for row in last["history"] if row.get("call_id")==sut.NAME and "output" in row))
        self.assertEqual((data["count"],data["cells"],data["best"]["spots"]),(5,["C6"],[]))
        self.assertEqual(data["by_count"][1]["best"]["leaks"],[7,7])
