"""Compare optimized two-prep paths with one-button play on physical toy pools."""
from fractions import Fraction
from functools import lru_cache
from itertools import product
import json
import unittest

from stronghold.assistant import Assistant
from stronghold.ban_codes import match_scope
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.shop_freeze import NAME, Market, _solve, plan_shop_freeze
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def manual(m, need, budget, shown, empty, reserve, rush):
    """Every purchase removes a single card. No binomial formula or grouped buys."""
    def order(pair):
        return pair[::-1] if rush else pair

    @lru_cache(None)
    def roll(today, coins, need, left, count, locked):
        tickets = [1]*left + [0]*(m.total-m.copies)
        outcomes = [press(today,coins,need,left,locked+sum(row),0)
                    for row in product(tickets or [0],repeat=count)]
        return tuple(sum(x)/len(x) for x in zip(*outcomes))

    @lru_cache(None)
    def press(today, coins, need, left, visible, blanks):
        if not need:
            return Fraction(1),Fraction(int(today))
        usable = coins-(reserve if today else 0)
        scores = [(Fraction(0),Fraction(0))]
        if usable >= m.price and visible:
            scores.append(press(today,coins-m.price,need-1,max(0,left-1),visible-1,blanks+1))
        if usable >= m.fee:
            scores.append(roll(today,coins-m.fee,need,left,m.slots,0))
        if today:
            nxt = m.income
            if m.carry:
                nxt += coins
                if coins>=5:
                    nxt += 1
            scores.append(roll(False,nxt,need,left,m.slots,0))
            scores.append(roll(False,nxt,need,left,blanks,visible))
        return max(scores,key=order)
    return press(True,budget,need,m.copies,shown,empty)


def scenario(**options):
    return dict(dict(operator="初雪",level=6,round_no=8,economy="利滚利",budget=5,shown=1,
                     empty_slots=3,need=2,taken={"初雪":1}),**options)


class FreezeCalculation(unittest.TestCase):
    def test_independent_draw_sequences_and_sequential_purchases(self):
        for carry, (total,copies), (funds,need,visible,empty,reserve), rush in product(
                (False,True), ((4,2),(3,1),(2,2),(1,0)),
                ((5,2,1,1,0),(4,3,2,0,0),(2,2,0,1,0),(6,1,1,0,5),(5,3,1,0,2)), (False,True)):
            market=Market(2,total,copies,2,1,4,carry)
            args=market,need,funds,visible,empty,reserve
            with self.subTest(args=args,rush=rush):
                end,now=manual(*args,rush)
                result=_solve(*args,rush=rush)
                self.assertAlmostEqual(result["best"]["by_next"],float(end),places=14)
                self.assertAlmostEqual(result["best"]["this_round"],float(now),places=14)
                for row in result["options"]:
                    self.assertGreaterEqual(row["left"],reserve)
                    self.assertGreaterEqual(row["by_next"],row["this_round"])

    def test_same_board_interest_changes_first_action(self):
        with match_scope("MATK"):
            saving=plan_shop_freeze(**scenario())
            ordinary=plan_shop_freeze(**scenario(economy="普通"))
            full=plan_shop_freeze(**scenario(empty_slots=0))
        self.assertEqual((saving["best"]["locked"],saving["best"]["next_fresh"],saving["best"]["next_budget"]),(1,3,17))
        self.assertEqual(saving["best"],saving["save_five"])
        self.assertAlmostEqual(saving["best"]["by_next"],.6045273982747112)
        self.assertEqual(ordinary["best"]["buy"],1)
        self.assertEqual(ordinary["best"]["action"],"再刷")
        self.assertEqual(ordinary["if_no_more_hits"],dict(paid_refreshes=2,stop_at=0,action="不锁过轮",next_budget=11))
        self.assertEqual(ordinary["if_next_row_has_one"]["action"],"锁店")
        self.assertNotIn("save_five",ordinary)
        self.assertEqual(full["best"]["action"],"不锁过轮")
        self.assertEqual(full["best"]["by_next"],full["save_five"]["by_next"])
        table=build_components(NAME,saving)[0]
        self.assertEqual(table["rows"][0],["锁店","5","0.00%","60.45%"])

    def test_out_of_stock_can_still_buy_all_displayed_copies(self):
        for visible in (0,1,2):
            opts=scenario(taken={"初雪":36},shown=visible,empty_slots=0,budget=0)
            r=plan_shop_freeze(ban_code="MATK",**opts)
            self.assertEqual(r["copies"],0)
            self.assertEqual(r["possible"],visible==2)
            self.assertEqual(r["best"]["by_next"],int(visible==2))
            if visible==2:
                self.assertEqual(r["best"]["action"],"锁店")
                self.assertEqual(r["best"]["next_fresh"],0)
        r=plan_shop_freeze(ban_code="MATK",**scenario(budget=8,need=1,reserve=5))
        self.assertEqual(r["best"]["this_round"],1)
        self.assertEqual(r["best"]["left"],5)

    def test_urgent_deadline_can_cost_eventual_success(self):
        r=plan_shop_freeze(ban_code="MATK",**scenario(shown=0,budget=8,empty_slots=0))
        self.assertEqual(r["best"]["action"],"不锁过轮")
        self.assertGreater(r["rush"]["this_round"],r["best"]["this_round"])
        self.assertLess(r["rush"]["by_next"],r["best"]["by_next"])
        saved=plan_shop_freeze(ban_code="MATK",**scenario(shown=0,budget=8,empty_slots=0,reserve=7))
        self.assertEqual(saved["unrestricted"],r["best"])
        self.assertEqual(saved["rush"]["this_round"],0)

    def test_invalid_or_conflicting_inputs_never_switch_pool(self):
        for bad in (dict(round_no=15),dict(level=1),dict(shown=3),dict(need=True),dict(budget=-1),
                    dict(reserve=6),dict(need=4),dict(taken={"初雪":-1}),dict(empty_slots=1.5),
                    dict(economy="每五块一块"),dict(operator=""),dict(shown=False)):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                plan_shop_freeze(ban_code="MATK",**scenario(**bad))
        with self.assertRaises(ValueError):
            plan_shop_freeze(**scenario())
        with match_scope("MATK"),self.assertRaises(ValueError):
            plan_shop_freeze(ban_code="DMGR",**scenario())


class FreezeChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_signed_group_request_chooses_saved_match_and_recomputes_followup(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["shop","pool"],compare=True),response(paths=["shop"],followup=True,compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([call(NAME,**scenario()),
            reply("建议锁店，留五块。按社区引擎估算，下轮结束前买齐约60.45%，买一张直接过轮约58.45%。"),
            call(NAME,**scenario(economy="普通")),
            reply("先买一张再刷，刷到第二张就锁住。按社区引擎估算，下轮结束前买齐约58.45%。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ban use MATK")
            await self.post("/ask -局 第八轮六本，坎诺特利滚利，剩5块。初雪我有一张，还缺两张追精锐。店里亮一张，"
                            "已空三格。现在买还是锁店，下轮结束前买齐概率多少？")
            self.assertIn("60.45%",self.last())
            await self.post("/follow -局 换成普通经济呢？")
            self.assertIn("58.45%",self.last())
        for i,expected in enumerate(("锁店","再刷")):
            task=self.store.get(i+1)
            self.assertEqual((task.stage,task.ban_code),("complete","MATK"))
            first,final=provider.requests[2*i:2*i+2]
            self.assertIn(NAME,{tool["name"] for tool in first["tools"]})
            data=json.loads(next(row["output"] for row in reversed(final["history"])
                                 if row.get("call_id")==NAME and "output" in row))
            self.assertEqual(data["best"]["action"],expected)
            self.assertEqual(data["ban_code"],"MATK")
