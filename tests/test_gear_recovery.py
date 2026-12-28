"""Locked equipment and real bag visibility during a chain of promotions."""
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.gear_recovery import NAME, plan_gear_recovery as plan
from stronghold import methods
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response

A, B = "锏","角峰"
KNIFE, WATCH, LENS = "炎国短刀","可靠怀表","精准狙击镜"
TOKEN = "B2.AQBIEFAAEQAHEFIACMANXRQ"


def swap(**kw):
    rows = [dict(name=n,equipped=[item],want=[goal],hand=[],shown=True)
            for n,item,goal in [(A,KNIFE,WATCH),(B,WATCH,KNIFE)]]
    return dict(dict(wearers=rows,hand_full=True,mimics=1,occupied=4,budget=4),**kw)


class Recovery(unittest.TestCase):
    def test_actual_order_refills_the_hidden_watch(self):
        r = run_local_tool(NAME,swap())
        p = r["best"]
        self.assertEqual((p["cost"],p["used"],p["peak_stash"]),(2,1,1))
        self.assertEqual([(s["action"],s["name"]) for s in p["steps"]],
                         [("拟态给手牌",A),("买入",B),("穿上",B),("穿上",A)])
        self.assertEqual([s["stash"] for s in p["steps"]],[[],[WATCH],[],[]])
        self.assertEqual(p["final"],{A:[WATCH],B:[KNIFE]})
        self.assertEqual([(row["name"],row["cost"]) for row in r["first"]],[(A,2),(B,4)])
        table, = build_components(NAME,r)
        self.assertEqual(table["rows"][1][-1],WATCH)
        self.assertIn("自动补入",table["note"])

    def test_first_card_discount_and_which_item_to_spend(self):
        a = swap(budget=6,hand_full=False,occupied=3)
        r = plan(**a)
        self.assertEqual((r["best"]["cost"],r["save_mimic"]["cost"],r["save_mimic"]["used"]),(2,6,0))
        a["wearers"][0]["name"] = "真理"
        r = plan(**a)
        self.assertEqual([(s["name"],s["price"]) for s in r["best"]["steps"] if s["action"] == "买入"],[("真理",1)])
        self.assertEqual([(s["name"],s["price"]) for s in r["best"]["steps"] if s["action"].startswith("拟态")],[(B,0)])
        self.assertEqual(r["best"]["cost"],1)
        a["wearers"][1]["price"] = 0
        self.assertEqual(plan(**a)["best"]["cost"],0)
        a.pop("budget")
        self.assertIsNone(plan(**a)["budget"])

    def test_freeing_equipment_slots_is_not_freeing_hand_slots(self):
        r = plan(**swap(budget=6,mimics=0,occupied=5))
        self.assertIsNone(r["best"])
        self.assertIn("手牌满",r["reasons"][0])
        a, = r["alternatives"]
        self.assertEqual((a["hand_slots"],a["gear_slots"],a["plan"]["cost"]),(1,1,6))
        self.assertIn("先腾",build_components(NAME,r)[0]["title"])
        r = plan(**swap(hand_full=False,budget=6))
        self.assertIsNone(r["save_mimic"])
        self.assertEqual(r["alternatives"][0]["hand_slots"],0)
        self.assertEqual(r["alternatives"][0]["plan"]["used"],0)
        r = plan(**swap(budget=1))
        self.assertIsNone(r["best"])
        self.assertIn("差1块",r["reasons"][0])
        self.assertEqual(r["over_budget"]["cost"],2)

    def test_spare_equipment_comes_first_and_can_be_worn_immediately(self):
        a = swap()
        a["wearers"][0]["hand"] = [LENS]
        r = plan(**a)
        self.assertIsNone(r["best"])
        self.assertEqual(r["alternatives"][0]["gear_slots"],1)
        a["wearers"].append(dict(name="灵知",want=[LENS]))
        r = plan(**a)
        p = r["best"]
        self.assertEqual(p["steps"][0]["returned"],[LENS,KNIFE])
        self.assertEqual(p["steps"][1]["item"],LENS)
        self.assertEqual(p["steps"][1]["stash"],[])
        self.assertEqual(p["steps"][2]["action"],"买入")

    def test_no_silent_replacement_or_unequip(self):
        a = swap(occupied=0,budget=8)
        a["wearers"][0].update(hand=[LENS,"灵巧涡轮手套"])
        self.assertEqual(plan(**a)["best"]["steps"][0]["action"],"拟态给场上")
        a["wearers"][0].update(equipped=[KNIFE,"金炎国短刀"],want=[WATCH,"金炎国短刀"])
        self.assertEqual(plan(**a)["best"]["cost"],4)
        a["wearers"][0]["shown"] = False
        r = plan(**a)
        self.assertIsNone(r["best"])
        self.assertIn("销毁",r["reasons"][0])
        a = swap()
        a["wearers"][0] = dict(name=A,elite=True,equipped=[KNIFE],want=[WATCH])
        self.assertIn("没有可用",plan(**a)["reasons"][0])

    def test_three_way_and_exact_target(self):
        a = swap(mimics=2,occupied=3,budget=6)
        a["wearers"][1]["want"] = [LENS]
        a["wearers"].append(dict(name="灵知",equipped=[LENS],want=[KNIFE],hand=[],shown=True))
        r = plan(**a)
        self.assertEqual((r["best"]["cost"],r["save_mimic"]["cost"]),(2,5))
        self.assertEqual(r["best"]["final"],{A:[WATCH],B:[LENS],"灵知":[KNIFE]})
        a["wearers"][1]["want"] = ["金"+LENS]
        self.assertIn("金精准狙击镜",plan(**a)["reasons"][0])

    def test_single_two_copy_promotion_and_ready_inventory(self):
        rows = [dict(name="星极",equipped=[WATCH],shown=True,want=[]),dict(name="初雪",want=[WATCH])]
        r = plan(wearers=rows,mimics=1)
        self.assertEqual((r["best"]["cost"],r["best"]["used"]),(3,0))
        self.assertIsNone(plan(wearers=rows,hand_full=True)["best"])
        r = plan(wearers=[dict(name=A,equipped=[KNIFE],want=[KNIFE,WATCH])],reserve=[WATCH])
        self.assertEqual(r["best"]["steps"][0]["action"],"穿上")
        r = plan(wearers=[dict(name=A,equipped=[KNIFE])])
        self.assertEqual(r["best"]["steps"],[])
        self.assertIn("已经穿好",build_components(NAME,r)[0]["rows"][0][1])

    def test_two_copy_promotion_cannot_be_held_as_an_unmerged_pair(self):
        with self.assertRaisesRegex(ValueError,"星极两张"):
            run_local_tool("plan_pair_promotion",dict(operator="星极",shown=True))

    def test_cannot_discard_board_goods_or_borrow_missing_copies(self):
        rows = swap()["wearers"]
        for row in rows:
            del row["equipped"]
        r = plan(code=TOKEN,wearers=rows,budget=6)
        self.assertEqual(r["original"],{A:[KNIFE],B:[WATCH]})
        with self.assertRaisesRegex(ValueError,"原盘"):
            plan(code=TOKEN,wearers=[dict(name=A,equipped=[])])
        with self.assertRaisesRegex(ValueError,"副本"):
            plan(wearers=[dict(name=A,shown=True)])
        with self.assertRaisesRegex(ValueError,"会自动合成"):
            plan(wearers=swap()["wearers"],reserve=[KNIFE])

    def test_invalid_and_unaccounted_inputs(self):
        for kw in (dict(occupied=5),dict(mimics=True),dict(budget=0.01),dict(hand_full=1),dict(unknown=[]),
                   dict(reserve=[1]),dict(board_from="a"),dict(code="队名"),dict(occupied=-1)):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                plan(**swap(**kw))
        for u in (dict(name="耶拉",hand=[],shown=True),dict(name="星极",hand=[]),dict(name="甲"),
                  dict(name=A,hand=None),dict(name=A,hand=[],price=3),dict(name=B,elite=True,hand=[]),
                  dict(name=A,want=["拟态物质"]),dict(name=A,shown=1),dict(name=A,hand=[WATCH]*3)):
            with self.subTest(u=u),self.assertRaises(ValueError):
                plan(wearers=[u])
        with self.assertRaisesRegex(ValueError,"三名"):
            plan(wearers=[dict(name=n,hand=[],shown=True) for n in [A,B,"灵知","初雪"]])

    def test_guide_and_methods(self):
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("怎么对调装备最省", help_text(scheme,topic="ask"))
        for q in ("拟态先给谁能取回装备？","手牌满，怎么对调装备最省？"):
            cards=methods.recommend(q,dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ"),{NAME})
            self.assertEqual([m.tool for m in cards],[NAME])


class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_real_board_through_temporary_qq_queue(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        args = swap()
        for row in args["wearers"]:
            del row["equipped"]
        provider = TracingProvider([
            call(NAME,**args),
            reply("拟态给手牌里的锏，再花2块买角峰。晋升奖励先点稍后。先给角峰穿短刀，怀表回填后给锏。换过来先给角峰拟态要花4块。")])
        bot = Assistant(provider, KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post(f"/ask -队 {TOKEN} 锏和角峰各有一张空装手牌，都是对子，商店都有第三张。手牌满，装备区一份拟态和4格不能动。4块，怎么不卖人对调装备最省？")
            self.assertIn("花2块买角峰",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first,last = provider.requests
        self.assertIn(NAME,{t["name"] for t in first["tools"]})
        data=json.loads(next(row["output"] for row in last["history"] if row.get("call_id")==NAME and "output" in row))
        self.assertEqual(data["original"],{A:[KNIFE],B:[WATCH]})
        self.assertEqual(data["best"]["cost"],2)
        self.assertEqual(data["best"]["steps"][1]["stash"],[WATCH])
