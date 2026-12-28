"""Signed synthetic QQ messages, real pool and solver, scripted model, no external sends."""
import json
import unittest

from stronghold.assistant import Assistant
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_qq import MEMBER
from tests.test_route_paths import response


class LineupQQ(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_quote_choose_ask_and_replace(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["pool", "calculation"]), response(paths=["pool"], followup=True),
        ]))
        self.addAsyncCleanup(router.aclose)
        conditions = dict(owned=["角峰", "锏", "耶拉", "灵知", "野鬃"], slots=2, targets={"谢拉格": 6, "卡西米尔": 3})
        model = TracingProvider([
            call("plan_lineup", **conditions), reply("补初雪和魔王，花 7。调和给两个核心各加一，正好六谢三卡。"),
            call("plan_lineup", **conditions, exclude=["初雪"]), reply("初雪换哈洛德，和魔王一起补仍是 7。"),
        ])
        bot = Assistant(model, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ban MATK", user=MEMBER+1)
            await self.post("/ban use", quote=101)
            self.assertIn("MATK", self.last())
            await self.post("/ask -局 已有角峰、锏、耶拉、灵知、野鬃，还空两格，六谢三卡补谁？")
            self.assertIn("初雪和魔王", self.last())
            self.assertIn("MATK", self.last())
            await self.post("/follow -局 初雪拿不到，另两张怎么选？")
            self.assertIn("哈洛德", self.last())
        for n, recruit in [(1, "初雪"), (2, "哈洛德")]:
            task = self.store.get(n)
            self.assertEqual((task.stage, task.ban_code), ("complete", "MATK"))
            first, final = model.requests[2*n-2:2*n]
            self.assertIn("plan_lineup", {t["name"] for t in first["tools"]})
            output = next(t["output"] for t in reversed(final["history"]) if t.get("call_id") == "plan_lineup" and "output" in t)
            result = json.loads(output)
            self.assertNotIn("error", result)
            self.assertEqual(result["ban_code"], "MATK")
            self.assertEqual(result["plans"][0], dict(buy=[recruit, "魔王"], cost=7, counts=conditions["targets"]))

    async def test_last_slot_then_shared_stock_budget(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["shop", "pool"]), response(paths=["shop"], followup=True),
        ]))
        self.addAsyncCleanup(router.aclose)
        owned = ["角峰", "锏", "耶拉", "灵知", "野鬃", "魔王"]
        candidates = ["凛御银灰", "初雪", "哈洛德", "圣聆初雪", "极光", "雪猎"]
        held = dict.fromkeys(owned, 1)
        model = TracingProvider([
            call("plan_lineup", owned=owned, slots=1, targets={"谢拉格": 6, "卡西米尔": 3}),
            call("plan_shop_budget", alternatives=candidates, level=6, budget=10, taken=held),
            reply("六名替补任一张就行。社区引擎估算，十块有 92.84% 能买到，八块就过八成。"),
            call("plan_shop_budget", alternatives=candidates, level=6, budget=10, taken=dict(held, 初雪=2)),
            reply("加上队友两张初雪，十块能买到的概率降到 92.61%。仍只需八块过八成。"),
        ])
        bot = Assistant(model, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ban use MATK")
            await self.post("/ask -局 六本，角峰、锏、耶拉、灵知、野鬃、魔王各买一张。六谢三卡最后一格补谁？"
                            "任一张都行，十块算上刷新和买牌够八成吗？")
            self.assertIn("92.84%", self.last())
            await self.post("/follow -局 队友拿了两张初雪，现在买到任意一张的概率呢？")
            self.assertIn("92.61%", self.last())
        self.assertEqual(len(model.requests), 5)
        for number, idx in [(1, 2), (2, 4)]:
            task = self.store.get(number)
            self.assertEqual((task.stage, task.ban_code), ("complete", "MATK"))
            self.assertIn("plan_shop_budget", {t["name"] for t in model.requests[idx-1]["tools"]})
            history = model.requests[idx]["history"]
            value = json.loads(next(t["output"] for t in reversed(history)
                                    if t.get("call_id") == "plan_shop_budget" and "output" in t))
            self.assertEqual(value["eligible_copies"], 2142 if number == 1 else 2140)
            self.assertEqual(value["threshold"]["budget"], 8)
            self.assertEqual(f'{value["current"]["buy_probability"]:.2%}', "92.84%" if number == 1 else "92.61%")
        history = model.requests[1]["history"]
        step = json.loads(next(t["output"] for t in history if t.get("call_id") == "plan_lineup" and "output" in t))
        self.assertCountEqual(step["last_card_choices"], candidates)

    async def test_two_wearer_pickup_order(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["calculation"], compare=True),
        ]))
        self.addAsyncCleanup(router.aclose)
        model = TracingProvider([
            call("plan_equipment_picks", wearers=[dict(name="角峰", equipped=["天马之盔"]),
                                                  dict(name="锏", want=["天马之耀"])],
                 offers=["天马之枪", "天马之盔"]),
            reply("先拿盔，再拿枪，最后给锏穿天马之耀。按社区引擎，优先消耗闲置的盔。反过来先拿枪，角峰就要补穿。"),
        ])
        bot = Assistant(model, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 角峰已戴天马之盔。能再拿一枪一盔，哪种顺序能让锏穿上天马之耀，角峰还不用补穿？")
            self.assertIn("先拿盔，再拿枪", self.last())
        self.assertEqual(self.store.get(1).stage, "complete")
        self.assertIn("plan_equipment_picks", {t["name"] for t in model.requests[0]["tools"]})
        output = json.loads(next(t["output"] for t in model.requests[1]["history"]
                                 if t.get("call_id") == "plan_equipment_picks" and "output" in t))
        self.assertEqual(output["plan"]["indices"], [2, 1])
        self.assertEqual(output["plan"]["equip_after"], {"锏":["天马之耀"]})

    async def test_saved_roster_with_explicit_match_then_joint_shop(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["pool"]), response(paths=["shop", "pool"]),
        ]))
        self.addAsyncCleanup(router.aclose)
        model = TracingProvider([
            call("plan_lineup", owned=["角峰", "锏", "耶拉", "初雪", "野鬃"], slots=2,
                 targets={"谢拉格": 6, "卡西米尔": 3}),
            reply("补哈洛德和魔王，花 7。初雪已在场。"),
            call("plan_joint_shops", a=dict(level=6, budget=10, alternatives=["初雪","哈洛德"]),
                 b=dict(level=6, budget=10, alternatives=["初雪"])),
            reply("按社区模型、满库存轮流刷，队友先刷，两人都买到约 28.91%。我先约 28.84%，同排先拿哈洛德。"),
        ])
        bot = Assistant(model, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/team save 雪队 角峰 锏 耶拉 灵知 野鬃")
            await self.post("/ban use MATK")
            self.assertFalse(model.requests)
            await self.post("/ask -队 雪队 -换 灵知=初雪 -局 六谢三卡空两格补谁？")
            self.assertIn("补哈洛德和魔王", self.last())
            await self.post("/team show 雪队")
            self.assertIn("灵知", self.last())
            await self.post("/ask -new -局 六本各十块，其他按满库。我初雪哈洛德都行，队友只要初雪。谁先刷两人都买到的概率高？")
            self.assertIn("28.91%", self.last())
        self.assertIn("角峰、锏、耶拉、初雪、野鬃", self.store.get(1).question)
        self.assertNotIn("本题已上阵", self.store.get(2).question)
        self.assertTrue(all(self.store.get(n).stage=="complete" for n in (1,2)))
        self.assertEqual(len(model.requests),4)
        for index, tool in [(0,"plan_lineup"),(2,"plan_joint_shops")]:
            self.assertIn(tool, {t["name"] for t in model.requests[index]["tools"]})
            data = json.loads(next(t["output"] for t in model.requests[index+1]["history"]
                                   if t.get("call_id") == tool and "output" in t))
            self.assertEqual(data["ban_code"], "MATK")
            if index:
                self.assertEqual(data["prefer_first"],"b")
                self.assertEqual(f'{data["first"]["b"]["both_buy"]:.2%}',"28.91%")
            else:
                self.assertEqual(data["plans"][0]["buy"], ["哈洛德","魔王"])
                self.assertIn("角峰、锏、耶拉、初雪、野鬃", str(model.requests[index]["history"]))
