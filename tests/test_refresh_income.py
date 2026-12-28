"""Income, queued free rolls and exact next-refresh probabilities."""
from collections import defaultdict
from itertools import product
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.refresh_income import NAME, _outcomes, plan_refresh_income
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def case(label="铃兰", **changes):
    return dict(dict(label=label,rolls=5,aosta=1,prior=4),**changes)


def calculate(**changes):
    return plan_refresh_income(start=10,end=15,plans=[case(**changes)])["plans"][0]


class RefreshIncome(unittest.TestCase):
    def test_cash_is_not_total_and_partial_ban_is_no_assumption(self):
        data = run_local_tool(NAME,dict(start=10,end=15,plans=[
            case(),case("不触发",aosta=0),case("百层奇迹",miracle=100)]))
        plain, empty, mira = data["plans"]
        self.assertEqual([row["cash"] for row in plain["rows"]],[11]*6)
        self.assertEqual(plain["mean"]["equivalent"],14)
        self.assertEqual(plain["mean"]["after_refresh"], 9)
        self.assertEqual(plain["total"]["after_refresh"], 54)
        self.assertEqual(empty["mean"]["equivalent"],11)
        self.assertAlmostEqual(mira["rows"][0]["saved"],3.86)
        self.assertAlmostEqual(mira["rows"][1]["saved"],4.1051)
        self.assertAlmostEqual(mira["mean"]["equivalent"],15.06425)
        self.assertEqual(build_components(NAME,data)[0]["rows"][-1],["百层奇迹","11","5","4.06","15.06"])

    def test_interval_savings_exclude_unused_free_rolls(self):
        data = plan_refresh_income(start=7, end=9, plans=[case(rolls=[1,2,1])])
        p, = data["plans"]
        self.assertEqual(p["total"]["saved"], 4)
        self.assertEqual(p["remaining"], 5)
        self.assertEqual(p["total"]["equivalent"], p["total"]["cash"] + 4)
        summary = build_components(NAME, data)[-1]
        self.assertEqual(summary["rows"][0][1:], ["1.33", "4", "5", "0"])
        self.assertIn("合计省", summary["headers"])
        self.assertEqual(build_components(NAME, data)[1]["rows"][-1], ["合计","9","0","4","5"])

    def test_gain_cap_is_per_trigger_and_first_paid_roll_is_not_reimbursed(self):
        data = plan_refresh_income(start=5,end=5,plans=[
            case(rolls=1,prior=23),case("首刷",rolls=1,aosta=0,miracle=999)])
        source = data["mechanisms"]["奥斯塔的至多三次"]
        self.assertEqual(source["现在这一次新发的免费次数"], [1,1,2,2,3,3,3])
        grant, first = data["plans"]
        self.assertEqual(grant["remaining"], 2)
        self.assertEqual(first["remaining"], 1)
        self.assertEqual(first["total"]["paid"], 1)
        self.assertEqual(first["total"]["saved"], 0)

    def test_progression_and_extra_activations_are_sequential(self):
        rows = calculate(rolls=[0,1,2,3,4,5],prior=1,investor=[0,100,100,100,100,100])["rows"]
        self.assertEqual([x["aosta_grants"] for x in rows[:2]], [[1,2],[2,3,3]])
        self.assertEqual([x["carried"] for x in rows[:3]], [3,10,17])
        self.assertEqual([x["saved"] for x in rows[:3]],[0,1,2])
        self.assertEqual(calculate(aosta=2,investor=100)["rows"][0]["grant"],18)

    def test_reserve_stops_refresh_and_angelina_tracks_actual_rolls(self):
        r = calculate(rolls=6,reserve=11,miracle=0,angelina="精锐")
        a,b = r["rows"][:2]
        self.assertEqual(a["paid"],0)
        self.assertAlmostEqual(a["reach"],.18**3)
        self.assertAlmostEqual(b["miracle"],6+2*.18)
        self.assertGreater(b["chance"],a["chance"])
        r = calculate(rolls=1,miracle=100)
        self.assertEqual(r["remaining"],12)
        self.assertEqual(r["mean"]["saved"],1)

    def test_uncapped_geometric_tail_and_certain_free_rolls(self):
        r = calculate(rolls="刷完",miracle=100)
        self.assertAlmostEqual(r["mean"]["rolls"],14+12*.43/.57)
        self.assertEqual(r["remaining"],0)
        with self.assertRaisesRegex(ValueError,"100%"):
            calculate(rolls="刷完",miracle=328)
        r = calculate(rolls=50,miracle=328,aosta=0)
        self.assertEqual([x["paid"] for x in r["rows"]], [1,0,0,0,0,0])
        self.assertEqual(r["remaining"],1)
        self.assertEqual(calculate(rolls="刷完",reserve=11,aosta=0,miracle=999)["mean"]["rolls"],0)

    def test_enumerate_every_manual_refresh_coin_toss(self):
        for money,bank,limit,p in product(range(3),range(4),range(6),(.18,.43,1.)):
            expected, got = defaultdict(float), defaultdict(float)
            # Draw a bit each time, then ignore bits when blocked or a free
            # charge remains. Keep distinct paths until the entire run ends.
            for bits in product((0,1), repeat=limit):
                cash,tokens,done = money,bank,0
                for bit in bits:
                    if tokens: tokens -= 1
                    elif cash: cash -= 1
                    else: break
                    done += 1
                    if not tokens: tokens = bit
                expected[done,money-cash,tokens] += p**sum(bits)*(1-p)**(limit-sum(bits))
            for prob,done,spent,left in _outcomes(money,bank,p,limit):
                got[done,spent,left] += prob
            for point in got.keys() | expected.keys():
                self.assertAlmostEqual(expected[point],got[point])

    def test_unknown_conditions_and_limits(self):
        for bad in ({"aosta":1},{"aosta":3,"prior":4},{"miracle":True},{"rolls":[1,2]},
                    {"angelina":"精锐"},{"investor":1000},{"reserve":12},{"rolls":61},
                    {"initial_free":-1},{"label":""},{"other":1}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                plan_refresh_income(start=10,end=15,plans=[dict(dict(label="基本",rolls=0),**bad)])
        with self.assertRaises(ValueError):
            plan_refresh_income(start=15,end=16,plans=[case()])
        with self.assertRaises(ValueError):
            plan_refresh_income(start=10,end=15,plans=[case(),case()])


class RefreshChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_conditional_economy_through_chat(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(NAME,start=10,end=15,plans=[case(),case("百层奇迹",miracle=100)]),
            reply("只知道这四个禁用还不能断定奇迹能开。每轮发11块。假设铃兰每轮触发一张满档奥斯塔，没开投资人，每轮手刷5次。"
                  "不开奇迹能省3块，奇迹固定100层平均省4.06块。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ask Ban炎谢奥远，叙拉古铃兰对着一张奥斯塔，后六轮每回合期望经济多少？"
                            "每轮刷5次，奥斯塔已满档，不开投资人，比较没开奇迹和始终100层。")
            self.assertIn("4.06块",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first, last = provider.requests
        self.assertIn(NAME,{t["name"] for t in first["tools"]})
        result = json.loads(next(row["output"] for row in reversed(last["history"])
                                 if row.get("call_id")==NAME and "output" in row))
        self.assertAlmostEqual(result["plans"][1]["mean"]["saved"],4.06425)
