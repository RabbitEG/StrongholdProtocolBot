"""One visible shop card, actual hand occupancy and legal sell orders."""
import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.sale_plan import NAME, plan_sale
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def scenario(**changes):
    return dict(dict(owned=["角峰","耶拉","初雪","灵知","极光","野鬃","砾","褐果"], hand=["温蒂","铸铁","灰喉"],
                     offer="锏", budget=1, reserve=5, targets={"谢拉格":6,"卡西米尔":3}, elite=["温蒂"]), **changes)


class SalePlan(unittest.TestCase):
    def test_preserve_two_thresholds_protect_elite_and_drop_reserve(self):
        result = run_local_tool(NAME, scenario())
        plan = result["best"]
        self.assertEqual((plan["sell"], plan["cash"], plan["fewer_short"]), (["温蒂","铸铁"],5,2))
        self.assertEqual((result["current"],plan["counts"]), ({"谢拉格":5,"卡西米尔":2},{"谢拉格":6,"卡西米尔":3}))
        self.assertEqual(plan["hand"],["灰喉","褐果"])
        self.assertEqual([s["cash"] for s in plan["steps"]], [7,9,5,5])
        self.assertEqual(result["protect_elite"]["short"],4)
        self.assertEqual(result["protect_elite"]["short_to_buy"],0)
        self.assertEqual(result["without_reserve"]["sell"],["温蒂"])
        first, steps = build_components(NAME,result)
        self.assertEqual(first["rows"][1][-1],"差 4 块")
        self.assertEqual(steps["rows"][-1],["换上锏，撤下褐果","5","2 / 10"])

    def test_kept_can_be_benched_fixed_must_stay(self):
        result = plan_sale(**scenario(keep=["褐果","温蒂"],reserve=0))
        self.assertEqual(result["best"]["sell"],["铸铁","灰喉"])
        self.assertIn("褐果",result["best"]["hand"])
        locked = plan_sale(**scenario(fixed=["褐果"]))
        self.assertFalse(locked["best"]["feasible"])
        self.assertNotIn("steps",locked["best"])
        self.assertEqual(locked["eligible"],0)
        self.assertIn("8个",plan_sale(**scenario(fixed=scenario()["owned"]))["best"]["reason"])

    def test_full_hand_first_deploy_then_buy_or_release_slot(self):
        arg = dict(owned=["角峰"],hand=["温蒂","灰喉"],other_hand=8,offer="真理",budget=1)
        p = plan_sale(**arg)["best"]
        self.assertEqual(p["sell"],[])
        self.assertEqual([(s["name"],s["hand_used"]) for s in p["steps"]],[("灰喉",9),("真理",10),("真理",10)])
        self.assertEqual(p["steps"][-1]["out"],"灰喉")
        arg.update(hand=["温蒂"],other_hand=9)
        self.assertEqual(plan_sale(**arg)["best"]["sell"],["温蒂"])
        self.assertFalse(plan_sale(**arg, keep=["温蒂"])["best"]["feasible"])

    def test_summon_stack_limit_and_hand_only_sale(self):
        arg = dict(owned=["角峰"],hand=["地灵","灰喉"],other_hand=8,offer="白铁",budget=3)
        p = plan_sale(**arg)["best"]
        self.assertEqual(p["tokens"],1)
        self.assertEqual(p["sales"],0)
        self.assertEqual(len(p["board"]),3)
        self.assertEqual(p["steps"][-1]["hand_used"],10)
        r = plan_sale(**scenario(sellable=["褐果","灰喉"],reserve=0))
        self.assertFalse(r["best"]["feasible"])
        self.assertEqual(r["best"]["short"],1)

    def test_delayed_money_never_pays_for_this_card(self):
        for n in ("褐果","波登可"):
            arg = dict(owned=[],hand=[n],offer="锏",budget=2,elite=[n])
            self.assertEqual(plan_sale(**arg)["best"]["short_to_buy"],1)
            p = plan_sale(**dict(arg,budget=3))["best"]
            self.assertEqual((p["cash"], p["next_extra"]), (0,2))
        r = plan_sale(owned=[],hand=["伊桑","吉星"],offer="至简",budget=0)
        self.assertEqual(r["price"],1)
        self.assertEqual(len(r["excluded"]),2)
        self.assertFalse(r["best"]["feasible"])

    def test_visible_prices_and_harmony_are_conditional(self):
        arg = dict(owned=["角峰"],hand=["海沫","宴"],offer="魔王",budget=0,targets={"谢拉格":2})
        with self.assertRaisesRegex(ValueError,"面板"):
            plan_sale(**arg)
        r = plan_sale(**arg,sell_prices={"海沫":4,"宴":3})
        self.assertEqual((r["best"]["sell"],r["best"]["counts"]),(["海沫"],{"谢拉格":2}))
        self.assertFalse(plan_sale(**dict(arg,targets={"炎":1}),keep=["宴","海沫"],price=0)["best"]["feasible"])
        self.assertEqual(plan_sale(**dict(arg,price=2),keep=["海沫"],sell_prices={"宴":2})["best"]["cash"],0)

    def test_bad_roster_budget_and_invalid_conditions(self):
        for bad in (dict(owned=True),dict(hand=None),dict(hand=["角峰"]),dict(offer="角峰"),dict(offer="陌生人"),
                    dict(elite=["锏"]),dict(fixed=["温蒂"]),dict(keep=["锏"]),dict(sellable=["锏"]),
                    dict(other_hand=8),dict(max_sales=-1),dict(price=False),dict(sell_prices={"宴":2}),
                    dict(targets={"远见":2}),dict(targets={"谢拉格":False}),dict(reserve=True),
                    dict(hand=["宴"],elite=[],sell_prices={"宴":5})):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan_sale(**scenario(**bad))


class SaleChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_no_ban_needed_for_visible_offer(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["shop"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(NAME,**scenario()),
            reply("卖精锐温蒂和初始铸铁，共收8块。花4块买锏，换下褐果，正好留5块，六谢三卡。保温蒂还差4块。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 雪八 "+" ".join(scenario()["owned"]))
            await self.post("/ask -队 雪八 现在1块，手牌精锐温蒂、初始铸铁和灰喉。店里有锏，卖谁换上能凑六谢三卡并留5块？不卖精锐行吗？")
            self.assertIn("正好留5块",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first, last = provider.requests
        self.assertIn(NAME,{t["name"] for t in first["tools"]})
        result = json.loads(next(row["output"] for row in reversed(last["history"])
                                 if row.get("call_id")==NAME and "output" in row))
        self.assertEqual(result["protect_elite"]["short"],4)
        self.assertEqual(result["best"]["steps"][-1]["out"],"褐果")
