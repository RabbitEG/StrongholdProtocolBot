"""End-of-prep layer attribution, actual reserve swaps and the joint victory gate."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes as codes, hidden_swaps as swaps, coop_assault as assault
from stronghold.assistant import Assistant, CLI_TOOLS
from stronghold.battle_engine import BattleEngine
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_loadout import MATE
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response

BOARD = "B2.AQDBUEYAAAAFEFAAAAADGFIAAAAHEFQAAAAIEFYAAAAF6GAAAAAAYZAYLMOUAQAQ7RCQ"
LEAD = "B2.AQEBUFQUIFGAYDI4AAAF6FI4AAAC4DAUAAACAHIUAAAHOFAUAAAHWCY4AAAGUHA4AAAAHBA5UQWBQUCQEZJA"


def names(s):
    return [dict(name=n) for n in s.split()]


def opening():
    stage, units, layers = codes.read(BOARD)
    return dict(stage=stage, boards=dict(a=units), hands=dict(a=names("初雪 魔王 耶拉")),
                keep={"a":["塔露拉"]}, layers={"a": layers}, other_layers=780)


class Inputs(unittest.TestCase):
    def test_formation_questions_fit_help_in_all_schemes(self):
        from stronghold.group_commands import COMMAND_REGISTRY, COMMAND_SCHEMES
        from stronghold.group_help import help_card
        from stronghold.help_html import help_html_pages
        for scheme in COMMAND_SCHEMES.values():
            for topic in ("ask","all"):
                pages = help_html_pages(*help_card(scheme,topic=topic),topic=topic)
                whole = "".join(pages)
                self.assertIn("带阵容提问",whole)
                for form in COMMAND_REGISTRY["/ask"].forms:
                    self.assertEqual(whole.count(f"<code>{scheme.render(form)}</code>"),1,form)

    def test_limits_rosters_protection_and_unknown_fields_before_launch(self):
        self.assertIn(swaps.NAME, {x["name"] for x in CLI_TOOLS})
        args = opening()
        with patch("stronghold.normal_defense.simulate") as worker:
            for bad in [dict(boards={}),dict(boards={"b":names("凯瑟琳")}),dict(boards={"a":[], "c":[]}),
                        dict(stage=True),dict(other_layers=-1),dict(other_layers=True),dict(layers={"b":{}}),
                        dict(layers={"a":{"调和":33}}),dict(keep={"a":["初雪"]}),dict(keep={"a":["锏","锏"]}),
                        dict(candidates={"b":[]}),dict(candidates={"a":["锏"]}),dict(round_no=15),
                        dict(hands={"a":names("锏")}),dict(hands={"a":names("初雪 初雪")}),
                        dict(hands={"a":[dict(name="初雪",row=11)]}),dict(hands={"a":[dict(name="初雪",elite=2)]}),
                        dict(hands={"a":[dict(name="初雪",items=["博士投影"])]}),
                        dict(boards={k:names("锏") for k in "abcd"}),dict(hidden_swaps=True)]:
                with self.subTest(bad=bad),self.assertRaises(ValueError):
                    swaps.run(None, dict(args,**bad))
            worker.assert_not_called()

    def test_equipment_conflicts_across_hand_and_board(self):
        args = opening()
        args["boards"]["a"][0]["items"] = ["可靠怀表"]
        args["hands"]["a"][0]["items"] = ["可靠怀表"]
        with self.assertRaisesRegex(ValueError,"合成"):
            swaps._payload(args,None,None)
        with self.assertRaisesRegex(ValueError,"合成"):
            assault._payload(dict(round_no=14,boss="矩兽",plans=[dict(label="甲",a=args["boards"]["a"],
                               b=names("角峰"),hands=args["hands"])]),None,None)

    def test_party_count_and_lost_board_member_are_rejected(self):
        args = opening()
        with self.assertRaisesRegex(ValueError,"列全"):
            swaps.apply_question(dict(boards=args["boards"]),codes.ASSAULT_CONTEXT[2],None,None)
        q = codes.context(4,args["boards"]["a"],"本题",args["layers"]["a"])
        with self.assertRaisesRegex(ValueError,"原棋盘"):
            swaps.apply_question(dict(boards={"a":names("锏")}),q,None,None)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Ready(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_recovery_ready_effect_protection_and_the_strict_threshold(self):
        args = opening()
        before = deepcopy(args)
        r = swaps.run(self.engine,args)
        self.assertEqual(before,args)
        self.assertEqual((r["baseline"]["total"],r["maximum"],r["legal"],r["passing"]),(1100,1220,15,3))
        self.assertTrue(all(v["move"]["out"] != "塔露拉" for v in r["choices"]))
        self.assertEqual(r["recommended"],dict(side="a",out="烈夏",enter="魔王",cell="C3"))
        best = r["choices"][0]["changes"]["a"]
        self.assertEqual(best["recovered"],{"谢拉格":100})
        self.assertEqual(best["ready_gain"],{"乌萨斯":10,"谢拉格":10})
        almost = next(x for x in r["choices"] if x["move"]["out"]=="烈夏" and x["move"]["enter"]=="初雪")
        self.assertEqual((almost["total"],almost["enough"],almost["missing"]),(1200,False,1))
        self.assertEqual(len(swaps.case_keys(r)),16)
        self.assertEqual({x["move"]["enter"] for x in swaps.model_view(r)["choices"]},{"魔王","初雪","耶拉"})
        main, detail = build_components(swaps.NAME,r)
        self.assertIn("1201", main["note"])
        self.assertIn("烈夏", detail["title"])
        self.assertIn(["谢拉格","0","110","+110","+10"],detail["rows"])

    def test_hand_counts_without_moving_and_broken_bond_can_cost_more(self):
        opts = dict(boards={"a":names("拜松 烛煌 夕 蓝毒 空弦")},hands={"a":names("黍 夜莺 霜叶")},
                    layers={"a":{"炎":399,"远见":41,"奇迹":67}},candidates={"a":["夜莺"]})
        r = swaps.run(self.engine,opts)
        self.assertTrue(r["needs_other_total"])
        self.assertEqual(r["baseline"]["total"],440)
        self.assertEqual(r["minimum_missing"],761)
        self.assertIsNone(r["recommended"])
        self.assertEqual(r["legal"],5)
        sub = next(row for row in r["choices"] if row["move"]["out"]=="拜松")
        self.assertEqual(sub["delta"],-399)
        self.assertEqual(sub["changes"]["a"]["lost"],{"炎":399})
        self.assertEqual(sub["changes"]["a"]["active"]["远见"],41)
        self.assertIn("队友补",build_components(swaps.NAME,r)[0]["note"])

    def test_terrain_and_no_swap_when_already_enough(self):
        args = dict(stage=3,boards=dict(a=codes.parse(3,["空弦"],["B6"])),hands={"a":names("锏 黍 妮芙")},
                    layers={"a":{"远见":41}},other_layers=1160)
        r = swaps.run(self.engine,args)
        self.assertEqual(r["baseline"]["total"],1201)
        self.assertEqual({v["move"]["enter"] for v in r["blocked"]},{"锏","黍"})
        self.assertEqual(r["legal"],1)
        self.assertIsNone(r["recommended"])
        self.assertEqual(r["minimum_missing"],0)

    def test_four_full_boards_use_the_vacated_hand_slot_and_report_all_moves(self):
        team = names("塔露拉 烈夏 折桠 角峰 锏 维伊 逻各斯 妮芙")
        hand = names("初雪 魔王 耶拉 森蚺 锡人 赫拉格 砾 野鬃 远牙 黍")
        hand[0].update(elite=True,items=["金炎国短刀"])
        team[0].update(items=["金奥术法阵"])
        args = dict(boards=dict.fromkeys("abcd",team),hands=dict.fromkeys("abcd",hand),
                    layers=dict.fromkeys("abcd",{"乌萨斯":320,"谢拉格":100}))
        r = swaps.run(self.engine,args)
        self.assertEqual((r["attempted"],r["legal"],r["baseline"]["total"]),(320,320,1280))
        self.assertIsNone(r["recommended"])
        self.assertEqual(len(swaps.model_view(r)["choices"]),40)
        self.assertEqual({row["move"]["side"] for row in r["choices"]},set("abcd"))
        self.assertEqual(r["maximum"],1400)

    def test_boss_tile_that_is_closed_in_the_regular_round(self):
        # Map 05 A7 is available on both mirrored boss halves only.
        with self.assertRaises(ValueError):
            codes.parse(5, ["锏"], ["A7"])
        party = {k: [dict(name="锏", row=12, col=8)] for k in "ab"}
        r = swaps.run(self.engine,dict(stage=5,boards=party,hands={k:names("野鬃") for k in "ab"}))
        self.assertEqual((r["pairs"],r["legal"]),(["ab"],2))
        self.assertEqual([x["move"]["cell"] for x in r["choices"]],["A7","A7"])

    def test_two_boards_the_one_layer_boundary_and_real_assault_with_reserves(self):
        stage,a,la = codes.read(LEAD)
        _,b,lb = codes.read(MATE)
        hand = [dict(name=n,elite=True) for n in ["溯光星源","妮芙","锏"]]
        args = dict(stage=stage,boards=dict(a=a,b=b),hands=dict(a=hand),layers=dict(a=la,b=lb),
                    keep={"a":[u["name"] for u in a[:7]]})
        r = swaps.run(self.engine,args)
        self.assertEqual([row["total"] for row in r["choices"]],[1224,1224,1200])
        self.assertEqual(r["baseline"]["missing"],1)
        self.assertEqual(r["baseline"]["after"]["a"]["inactive"],{"炎":900,"迅捷":24})
        replacement = dict(a[-1],name=hand[0]["name"])
        replacement.pop("skill",None)
        reserve = [dict(name=a[-1]["name"],elite=True),*hand[1:]]
        plans = [dict(label="原队",a=a,b=b,hands={"a":hand}),
                 dict(label="换人",a=[*a[:-1],replacement],b=b,hands={"a":reserve})]
        g = assault.run(self.engine,dict(round_no=14,boss="矩兽",team_lp=8,stage=4,pairs=["ab"],
                                         plans=plans,layers=args["layers"]))
        before, after = g["encounters"][0]["plans"]
        self.assertEqual(([p["wins"] for p in (before,after)],before["unlocks"],after["unlocks"]),([1,1],0,1))
        self.assertEqual((before["eligible_layers"],after["eligible_layers"]),(1200,1224))
        self.assertEqual(after["active"]["a"],r["choices"][0]["changes"]["a"]["active"])
        self.assertIn("手牌",build_components(assault.NAME,g)[0]["note"])
        self.assertNotEqual(assault.case_keys(g),assault.case_keys(dict(g,encounters=[dict(g["encounters"][0],
                             plans=[dict(before,hands={}),after])])))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_player_brings_one_board_and_only_gives_the_others_total(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(swaps.NAME, boards=dict(a=names("塔露拉 烈夏 折桠 角峰 锏 维伊")),
                 hands=dict(a=names("初雪 魔王 耶拉")), keep=dict(a=["塔露拉"]), other_layers=780),
            reply("不换1100层。魔王换下C3烈夏，准备时共1220层。初雪换同一格是1200层，还差1层。还要击杀领袖并至少剩2血。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -队 {BOARD} 联合终极第14轮，队友确认能算780层。手里初雪、魔王、耶拉，"
                            "不换塔露拉，只换一个能凑到进隐藏的线吗？只看层数。")
            self.assertIn("1220层", self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        self.assertNotIn("B2.",self.store.get(1).question)
        result = json.loads(next(x["output"] for x in provider.requests[-1]["history"]
                                 if x.get("call_id")==swaps.NAME and "output" in x))
        self.assertEqual(result["layers"],opening()["layers"])
        self.assertEqual((result["legal"],result["maximum"],result["recommended"]["cell"]),(15,1220,"C3"))
        self.assertEqual(len(provider.requests),2)

    async def test_two_board_codes_supply_coordinates_and_items_to_the_right_seats(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        teams = {k:[dict(name=u["name"]) for u in codes.read(c)[1]] for k,c in zip("ab",[LEAD,MATE])}
        provider = TracingProvider([
            call(swaps.NAME,boards=teams,hands=dict(a=[dict(name="溯光星源",elite=True)]),
                 keep=dict(a=[u["name"] for u in teams["a"][:-1]])),
            reply("甲队D2换上溯光星源，两人从1200到1224层。未试打。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -合战 {LEAD},{MATE} 第14轮，甲手上精锐溯光星源，只准换下荒芜拉普兰德。"
                            "只查换前换后准备时的有效层数。")
            self.assertIn("1224层",self.last())
        result = json.loads(next(x["output"] for x in provider.requests[-1]["history"]
                                 if x.get("call_id")==swaps.NAME and "output" in x))
        self.assertEqual(result["boards"]["b"][0]["items"],["金炎国短刀","金灵巧涡轮手套"])
        self.assertEqual(result["maximum"],1224)
        self.assertEqual(result["choices"][0]["changes"]["a"]["recovered"],{"迅捷":24})
