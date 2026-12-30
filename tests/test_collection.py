import json
from unittest import IsolatedAsyncioTestCase, TestCase

import numpy as np

from stronghold.assistant import Assistant, run_local_tool
from stronghold.collection import Market, NAME, Trials, plan_collection, relevant, review, search_arguments
from stronghold.match_pool import match_pool
from stronghold.pool_state import promotion_copies
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_components import build_components
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider


def route(**kw):
    return dict(dict(ban_code="AAPN", targets=["塞雷娅", "铃兰", "华法琳"], economy="利滚利",
                     upgrades=[2, 4, 5, 6], fighters=[4, 0, 3], trials=1000), **kw)


class CollectionTest(TestCase):
    def test_strategy_comparison_preserves_each_call(self):
        for phrase in ("坎诺特、复奏这两个策略", "玩复奏、坎诺特", "二重奏和普通两种策略",
                       "策略·复奏与策略·小贾斯汀"):
            for strategy, economy in (("普通", "利滚利"), ("普通", "普通"), ("二重奏", "普通")):
                with self.subTest(phrase=phrase, strategy=strategy, economy=economy):
                    args = dict(upgrades=[2], strategy=strategy, economy=economy)
                    question = phrase + "，天胡分别最快几轮拿齐甲乙？"
                    self.assertEqual(json.loads(search_arguments(json.dumps(args), question, [])), args)

    def test_named_strategy_applies_to_open_and_fixed_routes(self):
        raw = json.dumps(dict(upgrades=[2, 4, 6, 8], strategy="普通"))
        for phrase in ("玩复奏策略", "玩策略·复奏", "选策略 复奏", "复奏（策略）", "策略·二重奏"):
            with self.subTest(phrase=phrase):
                first = json.loads(search_arguments(raw, phrase + "，逐轮怎么拿齐？", []))
                self.assertTrue(first["search"])
                self.assertEqual(first["strategy"], "复奏")
                fixed = json.loads(search_arguments(raw, phrase + "，固定升本路线", []))
                self.assertNotIn("search", fixed)
                self.assertEqual(fixed["strategy"], "复奏")
        for phrase in ("不使用策略·复奏", "比较策略·复奏和普通", "先拿到复奏、空弦"):
            self.assertEqual(json.loads(search_arguments(raw, phrase, []))["strategy"], "普通")

    def test_promotion_recipe_with_and_without_roster_text(self):
        self.assertEqual(promotion_copies("星极", []), 2)
        self.assertEqual(promotion_copies("卡达", []), 3)
        self.assertEqual(promotion_copies("示例干员", ["只需两名本干员即可合成精锐"]), 2)

    def test_bought_copies_stay_until_promotion(self):
        pool = match_pool(None, "AAPN", None, 6, None)
        rows = sorted((r for r in pool.rows if not pool.blocked(r)), key=lambda r: r["tier"])
        names = [""] + [r["name"] for r in rows]
        market = Market(pool, ["空弦"], duet=True)
        cards = np.array([names.index(name) for name in ("承曦格雷伊", "卡达")])
        ids = np.arange(len(cards))
        sim = Trials(market, len(ids), 5)
        for count, kind in enumerate(("fighter", "build", "pair"), 1):
            sim.row[:, 0] = cards
            sim.cash[:] = market.price[cards]
            sim.buy(ids, 2, 0, kind)
            self.assertTrue((sim.cash == 0).all())
            self.assertTrue((sim.held[ids, cards] == count).all())
            self.assertTrue((sim.promotions == int(count == 3)).all())
            self.assertTrue((sim.bonus == int(count == 3)).all())

    def test_credit_timing_and_cost(self):
        args = route(bounties=[dict(round_no=3, coin=2, outcomes=["队友", "自己"]),
                               dict(round_no=9, coin=3, outcomes=["未击倒"]),
                               dict(round_no=11, coin=2, outcomes=["自己"])])
        result = run_local_tool(NAME, args)
        json.dumps(result, allow_nan=False)
        base, chase, cash, both = result["cases"]
        self.assertEqual(both["credits"], {5: 2, 12: 2})
        self.assertEqual(chase["complete"][:4], both["complete"][:4])
        self.assertEqual(base["mean_pair_spend"], 0)
        self.assertGreater(chase["mean_pair_spend"], 0)
        self.assertGreater(both["free_target"], 0)
        self.assertGreaterEqual(both["promoted"], both["free_target"])
        self.assertLessEqual(both["mean_fighter_cost"][3], 3)
        self.assertGreater(both["mean_fighter_cost"][3], 1)
        self.assertEqual([s["upgrade"] for s in result["schedule"][:6]], [0,4,0,6,10,11])
        self.assertEqual(sorted(cash["complete"]), cash["complete"])
        table, = build_components(NAME, result)
        self.assertIn("第5轮+2", table["note"])
        self.assertIn("铃兰", table["note"])
        self.assertEqual(len(table["headers"]), 5)
        self.assertEqual(plan_collection(**args), result)

    def test_no_pre_spending_or_double_credit(self):
        with self.assertRaisesRegex(ValueError, "预支"):
            plan_collection(**route(upgrades=[2,3,5,6]))
        with self.assertRaisesRegex(ValueError, "一项"):
            plan_collection(**route(bounties=[dict(round_no=9, coin=2)]*2))
        plain = plan_collection(**route(pursue=False, bounties=[dict(round_no=3, coin=2)]))
        self.assertEqual(len(plain["cases"]), 1)
        self.assertFalse(plain["cases"][0]["credits"])
        self.assertFalse(plain["illustrative"])

    def test_pair_consumes_paid_copy_then_free_pick_at_current_level(self):
        pool = match_pool(None,"AAPN",None,6,None)
        rows = sorted((r for r in pool.rows if not pool.blocked(r)), key=lambda r:r["tier"])
        names = [""] + [r["name"] for r in rows]
        targets = [r["name"] for r in rows if r["tier"] == 5][:3]
        market = Market(pool, targets)
        for name, need in [("卡达",2), ("星极",1)]:
            card = names.index(name)
            t = Trials(market, 10000, 33)
            ids = np.arange(t.n)
            t.held[:, card] = need
            t.row[:, 0] = card
            t.cash[:] = market.price[card]
            t.buy(ids, 5, 0, "pair")
            self.assertFalse(t.promotions.any())
            t.buy(ids, 4, 1, "pair")
            self.assertFalse(t.promotions.any())
            t.buy(ids, 4, 0, "pair")
            self.assertTrue((t.cash == 0).all())
            self.assertTrue((t.held[:,card] == 3).all())
            self.assertTrue((t.promotions == 1).all())
            self.assertAlmostEqual(t.gifts.mean(), 1-13*12*11/(16*15*14), delta=.02)
            self.assertTrue((t.missing == 3 - t.gifts).all())
            self.assertTrue((t.held[:,market.tier == 5].sum(axis=1) == 1).all())

    def test_one_off_reward_does_not_certify_whole_route(self):
        answer = "第七轮集齐率不计悬赏及晋升奖励。四本三选一另算。"
        self.assertTrue(review(answer, False))
        self.assertFalse(review("第九轮再补战力，悬赏到账与晋升三选一已计入。", True))

    def test_shops_and_conditions(self):
        self.assertTrue(relevant("我想尽快拿到这几个干员，每个回合做什么"))
        self.assertFalse(relevant("四本找人平均刷几次"))
        self.assertFalse(relevant("五本升本1块，买齐一组先升还是先刷？"))
        result = plan_collection(**route())
        self.assertTrue(result["illustrative"])
        self.assertEqual(result["cases"][-1]["credits"], {4:2,5:2,10:3,12:2})
        self.assertEqual(result["schedule"][4]["opening"], 3)
        self.assertEqual(result["cases"][0]["complete"][:5], [0]*5)


class WorkflowTest(IsolatedAsyncioTestCase):
    async def test_plan_in_agent_tools(self):
        provider = TracingProvider([ModelTurn("",[ToolCall(NAME,json.dumps(route()),"recruit")],[])]
                                   + [ModelTurn("补战力，悬赏与晋升三选一分情况看。",[],[])]*4)
        bot = Assistant(provider,KnowledgeStore(),require_numeric_workflow=True,allow_python=True,public_search=False)
        await bot.answer("想尽快拿到铃兰、华法琳、塞雷娅，每个回合做什么？", "g", "a")
        first = provider.requests[0]
        names = [t["name"] for t in first["tools"]]
        self.assertIn(NAME,names)
        self.assertIn("lookup_round_rewards",names)
        self.assertEqual(len(names),len(set(names)))
        self.assertIn("补战力",first["instructions"])
        result = next(x for x in provider.requests[1]["history"] if x.get("call_id") == "recruit")
        self.assertIn("free_target",result["output"])
        self.assertIn("verified",result["output"])
        self.assertEqual(len(provider.requests),2)


class ShopStartingPointTest(IsolatedAsyncioTestCase):
    async def test_best_case_prompt_counts_the_entire_route(self):
        from unittest.mock import patch

        async def inline(func, /, *args, **kwargs):
            return func(*args, **kwargs)

        with patch("asyncio.to_thread", inline):
            prompt, names = await self.prepared("卫戍协议，运气够好时两种策略最快几轮买齐甲乙？")
            self.assertIn(NAME, names)
            for term in ("启动轮", "最后一张", "共用步骤", "休整期", "平均集齐轮次"):
                self.assertIn(term, prompt)
            for term in ("逐笔", "回池", "stock_left", "独立首步"):
                self.assertIn(term, prompt)
            self.assertNotIn("开放问题默认 search=true", prompt)
            normal, _ = await self.prepared("卫戍协议，从开局怎么逐轮买齐甲乙？")
            self.assertIn("开放问题默认 search=true", normal)
            self.assertNotIn("共用步骤", normal)
            self.assertNotIn("stock_left", normal)

    async def test_estimate_after_actual_shop_tool_ends_the_turn(self):
        from stronghold.answer_receipt import capture_answer_receipt
        from stronghold.report_layout import capture_report
        from stronghold.round_hunt import NAME as hunt

        question = "MATK，第9轮五本有3块，眼前有蓝毒，下轮给6块。到第10轮买齐蓝毒、角峰，先买还是先过？"
        args = dict(round_no=9, deadline=10, budget=3, level=5, ban_code="MATK",
                    routes=[["蓝毒", "角峰"]], offers=["蓝毒"], steps=[dict(round_no=10, income=6)],
                    caps=[0, 1], on_gain=False)
        conclusion = "按下轮到账六块、没有额外支出估算，可以先买蓝毒。"
        for status in ("partial", "answered", None):
            with self.subTest(status=status):
                report = dict(title="买齐条件", conclusion=conclusion, blocks=[])
                if status:
                    report["completion"] = status
                provider = TracingProvider([
                    ModelTurn("", [ToolCall(hunt, json.dumps(args), "shop")], []),
                    ModelTurn(json.dumps(report, ensure_ascii=False), [], []),
                ])
                bot = Assistant(provider, KnowledgeStore(), require_numeric_workflow=True,
                                allow_python=True, public_search=False)
                with capture_answer_receipt() as receipt, capture_report(True) as visible:
                    reply = await bot.answer(question, "test", "local")
                self.assertEqual(len(provider.requests), 2)
                tool_reply = next(row for row in provider.requests[1]["history"] if row.get("call_id") == "shop")
                self.assertIn("probability", tool_reply["output"])
                self.assertEqual(visible.conclusion, conclusion)
                self.assertIn(conclusion, reply)
                self.assertIsNone(receipt.failure)
                self.assertNotIn("partial_answer", {row["stage"] for row in receipt.trace})

    async def prepared(self, question):
        # Observe the public request before any model response or transport.
        class Prepared(BaseException):
            pass

        class Capture(TracingProvider):
            async def request(self, instructions, history, tools, **kwargs):
                self.requests.append((instructions, [t["name"] for t in tools]))
                raise Prepared

        provider = Capture([])
        bot = Assistant(provider, KnowledgeStore(), require_numeric_workflow=True,
                        allow_python=True, public_search=False)
        with self.assertRaises(Prepared):
            await bot.answer(question, "test", "local")
        (instructions, names), = provider.requests
        self.assertEqual(len(names), len(set(names)))
        return instructions, names

    async def test_in_progress_does_not_force_an_opening_simulation(self):
        for q in ("第7轮五本手里6块，下轮给5块。这排有铃兰，到第8轮买齐铃兰和华法琳，先锁还是先刷？",
                  "第七轮五本，手里6块，满池，怎么能尽快买齐铃兰和华法琳？",
                  "我现在六本，这排有妮芙，GCSF。到第12轮能凑齐妮芙和魔王吗？"):
            prompt, names = await self.prepared(q)
            self.assertIn("plan_round_hunt", names)
            self.assertNotIn(NAME, names)
            self.assertIn("按玩家当前商店", prompt)
            self.assertNotIn("从开局尽早拿齐干员", prompt)

    async def test_opening_only_or_both_starts(self):
        for q in ("从开局到第10轮怎么凑齐铃兰和华法琳？每轮升本和过渡战力怎么分？",
                  "从第1轮手里4块开始，怎么逐轮升本，尽快买齐铃兰和华法琳？"):
            prompt, names = await self.prepared(q)
            self.assertIn(NAME, names)
            self.assertIn("从开局尽早拿齐干员", prompt)
            self.assertNotIn("首选一次 plan_round_hunt", prompt)
            self.assertNotIn("分开回答两种起点", prompt)
        prompt, names = await self.prepared(
            "从开局逐轮怎么运营尽快买齐铃兰和华法琳？也算一下现在第7轮五本手里6块，下轮给5块，眼前有铃兰，先锁还是先刷？")
        self.assertIn("分开回答两种起点", prompt)
        self.assertIn(NAME, names)
        self.assertIn("plan_round_hunt", names)

    def test_switching_to_the_opening_drops_the_old_wallet(self):
        from stronghold import round_context
        prior = "第7轮五本手里6块，下轮给5块。这排有铃兰，怎么买齐两人？"
        for q, expected in (("改成从开局逐轮算。", (False, True)),
                            ("不要从开局算，禁锁如何？", (True, False)),
                            ("要是手里只有3块呢？", (True, False))):
            context = round_context.anchors(q, [prior])
            self.assertEqual(round_context.shop_starts(q, prior + q, context), expected)
