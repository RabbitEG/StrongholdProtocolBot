from fractions import Fraction
from functools import lru_cache
from itertools import product
import json
import unittest

from stronghold.assistant import Assistant
from stronghold.ban_codes import match_scope
from stronghold.report_components import build_components
from stronghold.reward_chain import NAME, _solver, plan_reward_chain
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def tickets(stock, tiers, pairs, targets, level, flexible):
    """Reveal one physical ticket at a time, then try all picks on the whole row."""
    @lru_cache(None)
    def play(remaining, lv, can_raise, shown):
        for tier in range(min(lv+1, 3), 0, -1):
            bag = [k for k, n in remaining if tiers[k] == tier and k not in shown for _ in range(n)]
            if bag:
                break
        if bag and len(shown) < 3:
            return sum(play(remaining, lv, can_raise, shown | {card}) for card in bag) / len(bag)
        if shown & targets:
            return Fraction(1)
        best = Fraction(0)
        for card in shown & pairs.keys():
            # Tag a consumed pair as an ordinary name, still drawable.
            reduced = tuple((k if k != card else k.upper(), n if k != card else max(0,n-3+pairs[k]))
                            for k,n in remaining)
            best = max(best, play(reduced, lv, can_raise, frozenset()))
            if can_raise:
                best = max(best, play(reduced, lv+1, False, frozenset()))
        return best
    tiers = {**tiers, **{k.upper():v for k,v in tiers.items()}}
    return play(tuple(stock.items()), level, flexible, frozenset())


def scenario(**options):
    return dict(dict(level=4,buy="余",pairs=["佩佩","黍","棘刺"],budget=10,upgrade_price=6,targets=["锏"]),**options)


class RewardCalculation(unittest.TestCase):
    def test_physical_tickets_and_all_continuations(self):
        rules = dict(tierOffset=1, maxTier=3, count=3)
        names = "abcdefg"
        needs = dict(a=2,b=1,c=2)
        for n, levels, want, up in product(((0,2,1,3,1,2,1),(2,0,1,0,1,1,1),(3,1,2,1,2,1,0)),
                                          ("2222233","3322211","1122333"), ("f","dg","b"), (True,False)):
            stock,tiers = dict(zip(names,n)),dict(zip(names,map(int,levels)))
            targets = frozenset(want)
            expected = tickets(stock,tiers,needs,targets,1,up)
            roll, _ = _solver(stock, tiers, needs, targets, rules)
            self.assertEqual(roll(frozenset(needs),1,up).hit,expected,(stock,levels,want,up))

    def test_buy_upgrade_or_wait(self):
        with match_scope("MATK"):
            r = plan_reward_chain(**scenario())
            both = plan_reward_chain(**scenario(targets=["老鲤","锏"]))
            low = plan_reward_chain(**scenario(budget=8))
            no_price = plan_reward_chain(**scenario(upgrade_price=None))
        self.assertEqual(r["taken"],dict.fromkeys(["余","棘刺","佩佩","黍"],2))
        self.assertEqual([o["reward_tier"] for o in r["options"]],[6,5,5])
        self.assertAlmostEqual(r["best"]["probability"],3/14)
        self.assertEqual(r["best"]["pay_now"],9)
        self.assertEqual(r["options"][2]["probability"],0)
        self.assertTrue(all(k["upgrade_first"] for k in r["options"][1]["priority"]))
        self.assertEqual(both["best"]["action"],"先买，看奖励再升")
        self.assertEqual((both["best"]["pay_now"],both["best"]["max_cost"]),(3,9))
        self.assertAlmostEqual(both["best"]["probability"],.2674379217097191)
        self.assertGreater(both["best"]["probability"],both["options"][1]["probability"])
        self.assertEqual(build_components(NAME,r)[0]["rows"][0],["余","先升本再买","9","6 阶","21.43%"])
        self.assertFalse(low["possible"])
        self.assertIn("9块",low["limit"])
        self.assertIn("未给升本现价",no_price["limit"])

    def test_no_need_to_know_level_price_and_follow_the_delayed_policy(self):
        r=plan_reward_chain(ban_code="MATK",**scenario(upgrade_price=None,compare_upgrade=True))
        self.assertIsNone(r["available_for_upgrade"])
        self.assertIsNone(r["best"]["pay_now"])
        self.assertEqual(r["max_affordable_upgrade"],7)
        self.assertIn("7块",r["limit"])
        self.assertIn("升本费",build_components(NAME,r)[0]["rows"][0][2])
        both=plan_reward_chain(ban_code="MATK",**scenario(targets=["老鲤","锏"]))
        steps=both["upgrade_steps"]
        self.assertEqual(len(steps),4)
        for step in steps:
            self.assertEqual(set(step["already_merged"])|{c["name"] for c in step["choices"]},set(both["pairs"]))
            for choice in step["choices"]:
                self.assertEqual(choice["upgrade_first"],len(step["already_merged"])==2)
        for plan in both["options"]:
            self.assertAlmostEqual(plan["probability"],plan["first_reward"]+sum(
                p["pick_probability"]*p["probability"] for p in plan["priority"]))

    def test_keep_heavier_pair_live_or_take_target_now(self):
        opts = dict(level=4,ban_code="MATK",offer=["黍","佩佩","棘刺"],pairs=["佩佩","黍"],targets=["迷迭香"])
        r = plan_reward_chain(**opts,others={"黍":11})
        self.assertEqual(r,plan_reward_chain(**opts,taken={"黍":13}))
        self.assertEqual([o["choice"] for o in r["options"]],["黍","佩佩","棘刺"])
        self.assertAlmostEqual(r["best"]["probability"],.21430,places=5)
        self.assertEqual(r["best"]["priority"][0]["name"],"佩佩")
        self.assertEqual(set(plan_reward_chain(**opts)["tied"]),{"黍","佩佩"})
        self.assertEqual(plan_reward_chain(**opts,others={"佩佩":11})["best"]["choice"],"佩佩")
        opts.update(targets=["棘刺","锏"],budget=6,upgrade_price=6)
        shown=plan_reward_chain(**opts,taken={"棘刺":16})
        self.assertEqual((shown["best"]["choice"],shown["best"]["probability"]),("棘刺",1))
        self.assertEqual(shown["best"]["pay_now"],0)
        self.assertEqual(shown["targets"]["棘刺"]["copies"],0)
        self.assertEqual(next(o["probability"] for o in shown["options"] if o["action"]=="先升本再拿"),3/14)

    def test_special_merge_debt_level_cap_and_bans(self):
        r=plan_reward_chain(level=2,ban_code="MATK",buy="星极",targets=["初雪"],budget=3)
        self.assertEqual(r["taken"],{"星极":1})
        self.assertTrue(r["possible"])
        r=plan_reward_chain(level=6,ban_code="GCSF",buy="锏",targets=["魔王","黍"],taken={"锏":10})
        self.assertEqual(r["best"]["reward_tier"],6)
        self.assertAlmostEqual(r["best"]["probability"],3/16)
        gone=plan_reward_chain(level=6,ban_code="AAAA",buy="锏",targets=["烛煌"])
        self.assertFalse(gone["possible"])
        self.assertEqual(gone["targets"]["烛煌"]["reason"],"本局出池")

    def test_invalid_and_ambiguous_inputs(self):
        for bad in (dict(hand_full=True),dict(buy="锏"),dict(buy="老鲤"),dict(level=True),dict(upgrade_price=13),
                    dict(level=6),dict(budget=2),dict(others={"黍":-1}),dict(taken={"佩佩":1}),
                    dict(others={},taken={}),dict(buy=None),dict(buy=None,offer=["余","余","棘刺"]),
                    dict(buy=None,offer=["余","佩佩","锏"]),dict(offer=["余","佩佩","棘刺"]),
                    dict(buy=None,offer=["黍"]),dict(pairs=["锏","余","黍","佩佩","夜莺","棘刺","老鲤"]),
                    dict(buy="水月"),dict(targets=["余"]),dict(targets=[])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan_reward_chain(ban_code="MATK",**scenario(**bad))
        with self.assertRaises(ValueError):
            plan_reward_chain(**scenario())
        with match_scope("MATK"),self.assertRaises(ValueError):
            plan_reward_chain(ban_code="AAAA",**scenario())


class RewardChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_signed_ask_and_visible_row_followup(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["shop","pool"],compare=True),response(paths=["shop"],followup=True,compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([call(NAME,**scenario()),
            reply("先花6块升五本再买余，一共9块。按社区引擎估算，六阶奖励出锏约21.43%。"),
            call(NAME,level=4,pairs=["黍","佩佩"],offer=["黍","佩佩","棘刺"],targets=["迷迭香"],others={"黍":11}),
            reply("先拿黍，保留佩佩对子。按社区引擎估算，连着拿到迷迭香约21.43%，先拿佩佩约19.33%。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ban use MATK")
            await self.post("/ask -局 四本剩十块，升本六块，余来了第三张，另有佩佩、黍、棘刺三对。找锏要先升本吗？")
            self.assertIn("21.43%",self.last())
            await self.post("/follow -局 换个局面，四本晋升三选一是黍、佩佩、棘刺，我只有黍和佩佩两对，队友另拿11份黍。"
                            "不升本，想连着找迷迭香，先选谁概率高？")
            self.assertIn("19.33%",self.last())
        for i,expected in enumerate(("余","黍")):
            task=self.store.get(i+1)
            self.assertEqual((task.stage,task.ban_code),("complete","MATK"))
            first,final=provider.requests[2*i:2*i+2]
            self.assertIn(NAME,{tool["name"] for tool in first["tools"]})
            data=json.loads(next(row["output"] for row in reversed(final["history"])
                                 if row.get("call_id")==NAME and "output" in row))
            self.assertEqual(data["best"]["choice"],expected)
            self.assertEqual(data["ban_code"],"MATK")
