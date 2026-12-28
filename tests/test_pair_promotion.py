"""Two owned initial copies, one on board and one in hand."""
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.pair_promotion import NAME, fixed_pair, plan_pair_promotion as plan
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response

WATCH, SCOPE = "可靠怀表", "金精准狙击镜"
MIMIC, PROJ, GOLD = "拟态物质", "博士投影", "金博士投影"


def options(r):
    return {a["action"]: a for a in r["options"]}


class PairPromotion(unittest.TestCase):
    def test_full_bench_does_not_prevent_mimic_on_spare(self):
        r = run_local_tool(NAME, dict(operator="锏", board=["金狙击镜", WATCH], shown=True, budget=4,
                                      devices=[MIMIC, PROJ], hand_full=True, level=6))
        a = options(r)
        self.assertEqual(r["safe_board_now"], ["拟态物质给手牌"])
        self.assertEqual(r["safe_reward_now"], r["safe_board_now"])
        self.assertIn("腾一格", a["买第三张"]["reason"])
        self.assertIn("销毁", a["拟态物质给场上"]["reason"])
        x = a["拟态物质给手牌"]
        self.assertEqual((x["cost"], x["elite_now"], x["normals_left"], x["reward_tier"]), (0, "场上", 0, 6))
        self.assertEqual(x["returned"], [SCOPE, WATCH])
        self.assertEqual(x["re_equip"], x["returned"])
        self.assertIn("退回金精准狙击镜", build_components(NAME, r)[0]["rows"][2][-1])

    def test_buy_versus_pending_and_missing_money(self):
        r = plan(operator="初雪", board=[WATCH], hand=[PROJ], shown=True, level=3)
        a = options(r)
        self.assertTrue(r["price_conditional"])
        self.assertFalse(r["safe_board_now"])
        self.assertEqual(a["买第三张"]["cost"], 3)
        self.assertEqual(a["买第三张"]["reward_tier"], 4)
        self.assertEqual(a["买第三张"]["returned"], [WATCH, PROJ])
        self.assertEqual(a["买第三张"]["re_equip"], [WATCH])
        self.assertEqual(a["等已挂投影"]["elite_next"], "手牌")
        self.assertFalse(a["等已挂投影"]["promotion"])
        empty = plan(operator="初雪", budget=1, shown=True, hand_full=True)
        self.assertIn("还差2块", options(empty)["买第三张"]["reason"])
        self.assertEqual(plan(operator="锏", price=1, budget=1, shown=True)["safe_board_now"], ["买第三张"])

    def test_keep_equipment_on_direct_upgrade(self):
        r = plan(operator="角峰", board=[WATCH], hand=[SCOPE], devices=[PROJ, GOLD])
        self.assertEqual(r["safe_board_now"], ["金博士投影给场上"])
        self.assertFalse(r["safe_reward_now"])
        for a in r["options"]:
            self.assertEqual(a["normals_left"], 1)
            self.assertFalse(a["returned"])
            self.assertFalse(a["promotion"])
            side = a["action"].split("给")[1]
            self.assertEqual(a["elite_now"] if a["used"] == GOLD else a["elite_next"], side)
            self.assertIn(WATCH, a["still_worn"]["场上"])
            self.assertIn(SCOPE, a["still_worn"]["手牌"])

    def test_explicit_loss_by_holder_and_duplicate(self):
        r = plan(operator="黍", board=[SCOPE, WATCH], hand=[SCOPE, "天马之盔"],
                 devices=[MIMIC, GOLD], replace_board=SCOPE, replace_hand=SCOPE)
        self.assertFalse(r["safe_board_now"])
        a = options(r)
        self.assertEqual(a["拟态物质给场上"]["re_equip"], [WATCH])
        self.assertEqual(a["拟态物质给手牌"]["re_equip"], [SCOPE, WATCH])
        self.assertEqual(a["金博士投影给场上"]["still_worn"]["场上"], [WATCH])
        for row in a.values():
            self.assertEqual(row["destroyed"], SCOPE)

    def test_no_next_round_and_promotion_instead(self):
        r = plan(operator="锏", round_no=15, board=[PROJ, SCOPE], shown=True, budget=4, devices=[MIMIC])
        self.assertFalse(options(r)["等已挂投影"]["allowed"])
        self.assertEqual(r["safe_board_now"], ["买第三张", "拟态物质给手牌"])
        self.assertEqual(options(r)["买第三张"]["re_equip"], [SCOPE])
        self.assertTrue(all(not a["allowed"] for a in plan(operator="黍", round_no=15, devices=[PROJ])["options"]))

    def test_mimic_draw_keeps_its_pool_route(self):
        self.assertTrue(fixed_pair("场上有一张，手里一张，用拟态物质还是投影"))
        for question in ("只有一张初雪，拟态物质会给谁？", "拟态物质给我第三张的概率？",
                         "给对子用拟态物质，商店还要刷几次才出第二件？", "手里两张，拟态物质库存还有多少？"):
            self.assertFalse(fixed_pair(question))

    def test_invalid_states(self):
        for bad in (dict(shown=False), dict(operator="未知"), dict(level=4), dict(hand_full=1), dict(budget=-1),
                    dict(devices=[GOLD, GOLD]), dict(devices=["简易通讯机"]), dict(board=[MIMIC]), dict(round_no=16),
                    dict(hand=[PROJ], devices=[PROJ]), dict(hand=[PROJ], devices=[GOLD]), dict(board=[WATCH], hand=[WATCH]),
                    dict(board=["天马之枪"], hand=["天马之盔"]), dict(hand=[SCOPE], replace_hand=SCOPE),
                    dict(board=[SCOPE, WATCH], replace_board="精准狙击镜"), dict(price=0, shown=False, devices=[PROJ])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan(**dict(dict(operator="锏", shown=True), **bad))


class PairChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_shown_mimic_and_waiting(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["shop"], compare=True), response(paths=["calculation"], followup=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(NAME, operator="锏", board=["金狙击镜", WATCH], devices=[MIMIC, PROJ], shown=True,
                 budget=4, hand_full=True),
            reply("把拟态物质给手牌里的锏。马上三合一，场上精锐，能领晋升奖励。金镜和怀表退回，记得重穿。手牌满了买不了第三张，普通投影要等下轮。"),
            call(NAME, operator="锏", board=[SCOPE, WATCH], hand=[PROJ], shown=True, budget=4),
            reply("现在花4块买第三张。投影还没触发，会和金镜、怀表一起退回。等下轮则只有手牌里的锏升精锐。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 场上的锏戴金狙击镜和可靠怀表，手里还有一张空装初始锏。手牌满了有4块，商店来了第三张，买还是用拟态物质、博士投影？怎么保装备拿晋升奖励？")
            self.assertIn("马上三合一", self.last())
            await self.post("/follow 那假如手牌空出一格，手里那张已挂博士投影，现在买第三张会怎样？")
            self.assertIn("一起退回", self.last())
        for i in range(2):
            self.assertEqual(self.store.get(i+1).stage, "complete")
            first, last = provider.requests[2*i:2*i+2]
            self.assertIn(NAME, {tool["name"] for tool in first["tools"]})
            data = json.loads(next(row["output"] for row in reversed(last["history"])
                                   if row.get("call_id") == NAME and "output" in row))
            self.assertEqual(data["safe_reward_now"], [["拟态物质给手牌"], ["买第三张"]][i])
