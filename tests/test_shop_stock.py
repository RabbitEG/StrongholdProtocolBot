import json
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import TopicRouter
from stronghold.shop_probability import SHOP_NAME, calculate_shop_odds, shop_gap, stock_data, stock_question
from tests.test_assistant import SampleStore, TracingProvider


class StockTest(unittest.TestCase):
    def test_stock_counts_do_not_establish_the_number_of_players(self):
        stock = stock_data("1.0.1")
        self.assertIn("共享人数", stock["scope"])
        for question, answer in (
            ("六本卡池里每张牌有几张", "每种留池的六阶常驻干员开局有 10 张，两人共享，不是每人 10 张。"),
            ("五阶每种多少张？", "每种16张，由 4 名玩家共用一个池子。"),
            ("三本干员初始库存", "社区模型每种36张，３人共池。"),
            ("四阶每种几张？", "每种32张，共享人数为两人。"),
            ("二阶每种几张？", "每种28张是两个人共享的。"),
        ):
            with self.subTest(answer=answer):
                self.assertIn("共享人数", shop_gap(question, answer, stock, [], set()))

    def test_stock_counts_and_hypothetical_buyers(self):
        stock = stock_data("1.0.1")
        question = "五阶每种多少张？"
        for detail in ("共享库存，具体人数未核实。", "假设两人共用库存，各买一张就剩14张。",
                       "同局有四人也无法证明是四人共享。", "不能确定是否四人共享。",
                       "按题设，两人各拿一张。", "按题设的三人共池计算。",
                       "两人先后买走3张。", "两人共享生命值。"):
            with self.subTest(detail=detail):
                self.assertFalse(shop_gap(question, "社区模型每种16张。" + detail, stock, [], set()))
        self.assertIn("16张", shop_gap(question, "社区模型每种10张。", stock, [], set()))

    def test_stock_assumption_does_not_request_every_initial_count(self):
        for q in ("库存固定，三本和四本再看10排，哪边见到空弦的概率大？",
                  "按满库存算，五本找佩佩十排的概率", "保持库存不变，升六本再看3排",
                  "假设初始库存不变，四本空弦看十排至少一张", "固定库存，三本看5排空弦呢"):
            self.assertFalse(stock_question(q), q)
        for q in ("满库存时六阶每种多少张？", "四本库存固定，能列出各阶初始库存吗？",
                  "五本佩佩的库存是几张？", "佩佩已拿走2张，五本还要多少排？",
                  "三本看十排，库存中空弦被拿走2张"):
            self.assertTrue(stock_question(q), q)

    def test_taken_copies_need_the_future_shop_at_the_observed_history(self):
        args = dict(operator="空弦", banned_covenants=[], level=4, rows=10, taken_copies=2, missed_rows=15)
        wrong = calculate_shop_odds(SampleStore(), **args)
        actual = calculate_shop_odds(SampleStore(), observed_level=3, **args)
        def check(q, result):
            return shop_gap(q, "已扣2张。", result["stock"], [(SHOP_NAME, result)], {"空弦"})
        for verb in ("看", "刷"):
            q = f"空弦被拿走2张，三本先看15排没出空弦，升到四本再{verb}10排，概率？"
            self.assertTrue(check(q, wrong))
            self.assertFalse(check(q, actual))
            self.assertTrue(check(f"空弦被拿走2张，三本和四本各{verb}10排，概率？", actual))

    def test_flat_traits_and_remaining_stock_by_ban_state(self):
        store = SampleStore()
        store.roster = lambda: [dict(names=["逻各斯"], initial_trait="<获得时>【奥术】层数+10，【远见】层数+5",
                                     elite_trait="<获得时>【奥术】层数+20，【远见】层数+10")]
        result = calculate_shop_odds(store, operator="逻各斯", level=6, banned_covenants=[], tier_draws=100)
        sale = result["sale"]
        pair = sale["layers"]["奥术"]
        self.assertAlmostEqual(pair["sell_single"], 70.74807565754)
        self.assertAlmostEqual(pair["sell_elite"], 82.25747949263)
        self.assertAlmostEqual(sale["layers"]["远见"]["sell_elite"], pair["sell_elite"]/2)
        self.assertEqual(pair["first_lead"], 9)
        question = "六本每种多少张，100奇迹保底刷100次精锐后卖和单卖哪个期望高？"
        def gap(answer):
            return shop_gap(question, answer, result["stock"], [(SHOP_NAME, result)], {"逻各斯"})
        self.assertTrue(gap("每种10张，刷100次精锐卖领先。"))
        self.assertTrue(gap("每种10张，单卖与精锐后卖奥术70.75和82.26，远见35.37和50.00。"))
        self.assertFalse(gap("每种10张，单卖与精锐后卖奥术70.75和82.26，远见35.37和41.13。"))

    def test_dynamic_sale(self):
        result = calculate_shop_odds(SampleStore(), operator="逻各斯", level=6, banned_covenants=[],
                                     tier_draws=100, tier_size=14)
        self.assertEqual(result["stock"]["copies_per_operator"]["6"], 10)
        self.assertEqual(result["target_copies"], 10)
        sale = result["sale"]
        self.assertEqual(sale["first_lead"], 9)
        self.assertAlmostEqual(sale["sell_single"], 100/14)
        self.assertAlmostEqual(sale["sell_elite"], 8.30747224012)
        self.assertAlmostEqual(sale["lead_pct"], 16.30461136)
        self.assertIn("社区", result["stock"]["source"])

    def test_roster_distribution_and_bounds(self):
        args = dict(operator="华法琳", banned_covenants=["精准", "不屈", "远见", "突袭", "坚守"], level=4)
        result = calculate_shop_odds(SampleStore(), **args, tier_draws=1)
        self.assertEqual(result["target_copies"], 32)
        self.assertAlmostEqual(result["sale"]["sell_single"], (1/15+1/16)/2)
        self.assertEqual(result["sale"]["sell_single"], result["sale"]["sell_elite"])
        self.assertIsNone(result["sale"]["first_lead"])
        for bad in (dict(tier_size=3), dict(tier_draws=-1), dict(tier_draws=True), dict(tier_draws=3, tier_size=0)):
            with self.assertRaises(ValueError):
                calculate_shop_odds(SampleStore(), **args, **bad)


class ShopReplyTest(unittest.IsolatedAsyncioTestCase):
    async def run_reply(self, turns, question):
        route = TracingProvider([ModelTurn(json.dumps({
            "topic":"stronghold", "profile":"mechanics", "work":"shop", "followup":False, "reference_id":None,
            "damage_model":"L1","compare":True, "compare_targets":False, "sweep":False, "equal_damage":False,
            "all_leaders":False, "aggregate_leaders":False, "review_conditions":False,
        }), [], [])])
        provider = TracingProvider(turns)
        assistant = Assistant(provider, SampleStore(), public_search=False, require_numeric_workflow=True,
                              router=TopicRouter(mode="model", model_primary=route))
        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "member")
        return receipt, reply, provider

    async def test_completed_stock_reply_can_correct_an_unsupported_player_count(self):
        draft = json.dumps(dict(title="常驻库存", completion="answered", blocks=[],
                                conclusion="每种10张，两人共享。"), ensure_ascii=False)
        corrected = "按社区模型，六阶每种共享初始库存为10张。"
        receipt, reply, provider = await self.run_reply([
            ModelTurn(draft, [], []), ModelTurn(corrected, [], []),
        ], "六本卡池里每张牌有几张")
        self.assertEqual(len(provider.requests), 2)
        self.assertTrue(any(e["stage"] == "evidence_advisory" and "共享人数" in str(e["issues"])
                            for e in receipt.trace))
        self.assertEqual(reply, corrected)

    async def test_repeated_player_claim_is_flagged_without_changing_stock(self):
        draft = ModelTurn("每种16张，四人共享。", [], [])
        receipt, reply, provider = await self.run_reply([draft, draft], "五阶每种几张？")
        self.assertEqual(len(provider.requests), 2)
        self.assertNotIn("verified_answer", [e["stage"] for e in receipt.trace])
        self.assertIn("共享人数", reply.splitlines()[0])
        self.assertIn("16张", reply)

    async def test_shop_search_deduplicates_equivalent_queries(self):
        receipt, reply, provider = await self.run_reply([
            ModelTurn("", [ToolCall("search_reference", json.dumps({"query": q}), str(i))
                           for i, q in enumerate(["奇迹 S1", " 奇迹  Ｓ１ "])], []),
            ModelTurn("终极模拟社区模型中，六本每种10张。", [], []),
        ], "六本卡每种有多少张？")
        self.assertEqual(sum(e.get("tool")=="search_reference" for e in receipt.trace), 1)
        self.assertIn("already_returned", provider.requests[1]["history"][-1]["output"])
        self.assertIsNone(receipt.failure)

    async def test_stock_cannot_pass_with_only_ordinary_probability(self):
        args = dict(operator="逻各斯", level=6, banned_covenants=[])
        bad = ModelTurn("库存未核实，假设每种6张，每次卖掉和精锐后卖相比。", [], [])
        receipt, reply, _ = await self.run_reply([
            ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(args), "shop")], []), bad,
            ModelTurn("部分完成，只有普通概率，缺少出售对照。", [], []),
         ], "六本每种多少张，满奇迹保底格，拿一张就卖和精锐后卖哪个期望高？")
        self.assertNotIn("verified_answer", [x["stage"] for x in receipt.trace])
        self.assertIn("partial_answer", [x["stage"] for x in receipt.trace])
        self.assertIn("10张", reply)
        self.assertNotIn("每种6张", reply)

    async def test_stock_repair_and_reuse(self):
        args = dict(operator="逻各斯", level=6, banned_covenants=[])
        receipt, reply, provider = await self.run_reply([
            ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(args), "shop")], []),
            ModelTurn("只看留池率。", [], []),
            ModelTurn("", [ToolCall(SHOP_NAME, json.dumps(dict(args, tier_draws=100, tier_size=14)), "sale")], []),
            ModelTurn("社区模型每种10张，14种时刷100次，单卖71.43层，精锐卖83.07层，多16.30%。", [], []),
        ], "六本卡每种有多少张，比如逻各斯，按14种六本，满奇迹六本D，只考虑100奇迹的那一个六本，每次精锐后卖掉和拿一个就卖掉，D同样次数哪个叠层期望高？")
        self.assertEqual(len(provider.requests), 4)
        self.assertIn("tier_draws", provider.requests[2]["instructions"])
        self.assertIn("verified_answer", [x["stage"] for x in receipt.trace])
        self.assertIn("16.30%", reply)
