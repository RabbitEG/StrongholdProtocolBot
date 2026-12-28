import json
import unittest
from collections import Counter
from fractions import Fraction

from stronghold.assistant import Assistant, run_local_tool
from stronghold.hammer_rewards import NAME as HAMMERS, KINDS, plan_hammer_rewards as payout
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.smith_upgrades import NAME as SMITH, plan_smith_upgrades as smith
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


SPEED = "加速维式重锤"
SCOPE = "精准狙击镜"
WATCH = "可靠怀表"


class HammerRewards(unittest.TestCase):
    def test_activation_arrears_cannot_be_claimed_twice(self):
        args = dict(layers=76, paid=0, worn=["加速锤"], reserve=["坚固维式重锤"])
        waiting = payout(**args, active=False, mousse="精锐")
        self.assertEqual((waiting["owed"], waiting["immediate"], waiting["final"]), (3, 0, 76))
        r = run_local_tool(HAMMERS, args)
        self.assertEqual((r["catch_up"], r["immediate"], r["delayed"]), (3, 3, 0))
        self.assertEqual(r["probabilities"]["lost_now"], .488)
        self.assertEqual(r["probabilities"]["new_gold"], .952)
        self.assertEqual(r["probabilities"]["all_five"], .048)
        self.assertEqual(payout(**dict(args, paid=3))["immediate"], 0)
        self.assertTrue(payout(layers=76)["paid_assumed"])

    def test_mousse_and_hold_until_next_prep(self):
        args = dict(layers=24, worn=["加速重锤"])
        late = payout(**args, mousse="普通")
        now = payout(**args, gain=3)
        self.assertEqual((late["ready"], late["final"], late["delayed"]), (24, 27, 1))
        self.assertEqual((now["immediate"], now["delayed"]), (1, 0))
        for r, risk in [(late, 0), (now, .2)]:
            self.assertEqual(r["probabilities"]["lost_now"], risk)
            self.assertEqual(r["probabilities"]["lost_by_next"], .2)
            self.assertEqual(r["rows"][2]["new_gold"], .2)
        self.assertEqual(build_components(HAMMERS, late)[0]["rows"][2],
                         ["加速", "20.00%", "20.00%", "0.00%", "20.00%"])
        self.assertEqual(payout(layers=19, mousse="精锐")["delayed"], 1)
        self.assertFalse(payout(layers=19, mousse="普通")["delayed"])

    def test_two_deferred_copies_can_merge_without_stripping(self):
        a = payout(layers=0, end_gain=50, worn=[SPEED])
        b = payout(layers=0, gain=50, worn=[SPEED])
        self.assertEqual((a["rows"][2]["new_gold"], a["rows"][2]["lost_by_next"]), (.36, .32))
        self.assertEqual((b["rows"][2]["new_gold"], b["rows"][2]["lost_by_next"]), (.36, .36))
        self.assertEqual(a["gold_counts"], b["gold_counts"])
        self.assertEqual(a["expected_gold"], .52)

    def test_electric_stock_reweights_after_last_copy(self):
        r = payout(layers=50, paid=0, reserve=["金电流锤"], other_electric=4,
                   worn=["终极维式重锤", "维式重锤", "金战栗锤"])
        self.assertEqual(r["electric_left"], 1)
        self.assertEqual(r["rows"][-1]["drawn"], .36)
        self.assertEqual(r["rows"][-1]["new_gold"], 0)
        self.assertEqual(r["rows"][0]["drawn"], .37)
        self.assertEqual(r["probabilities"]["lost_by_next"], 0)
        self.assertEqual(r["owned_kinds"], 2)
        r = payout(layers=25, paid=0, worn=["电流锤"], other_electric=6)
        self.assertEqual([row["drawn"] for row in r["rows"]], [.25] * 4 + [0])

    def test_full_paths_with_inventory_and_both_boundaries(self):
        for external in (0, 4, 5, 6):
            r = payout(layers=25, paid=0, gain=25, end_gain=50, worn=[KINDS[0], KINDS[-1]],
                       reserve=[SPEED], other_electric=external)
            counts = Counter()

            def visit(path, left, p):
                if len(path) < 4:
                    size = 5 if left else 4
                    for i in range(size):
                        visit(path + [i], left - (i == 4), p / size)
                    return
                held = Counter([0, 2, 4] + path)
                for i, row in enumerate(r["rows"]):
                    if i in path:
                        counts[i, "drawn"] += p
                    if held[i] >= 2:
                        counts[i, "new_gold"] += p
                    if i in (0, 4):
                        if i in path[:2]:
                            counts[i, "lost_now"] += p
                        if i in path[:2] or path[2:].count(i) == 1:
                            counts[i, "lost_by_next"] += p
                counts["gold", sum(n // 2 for n in held.values())] += p
                counts["kind", len(held)] += p

            visit([], 6 - external, Fraction(1))
            for i, row in enumerate(r["rows"]):
                for k in ("drawn", "new_gold", "lost_now", "lost_by_next"):
                    self.assertEqual(row[k], float(counts[i, k]))
            for k in ("gold", "kind"):
                self.assertEqual(sum(p for (key, _), p in counts.items() if key == k), 1)
                self.assertEqual({v["count"]: v["probability"] for v in r[k + "_counts"]},
                                 {n: float(p) for (key, n), p in counts.items() if key == k})

    def test_cap_and_rejections(self):
        r = payout(layers=973, gain=1, end_gain=80, mousse="普通")
        self.assertEqual((r["final"], r["immediate"], r["delayed"], r["next_at"]), (999, 0, 1, None))
        r = payout(layers=0, gain=500, end_gain=499, worn=list(KINDS))
        self.assertEqual(r["probabilities"]["new_gold"], 1)
        self.assertAlmostEqual(sum(x["probability"] for x in r["gold_counts"]), 1)
        for bad in (dict(paid=2), dict(paid=False), dict(gain=-1), dict(active=1), dict(mousse="一"),
                    dict(other_electric=2.5), dict(worn=[SCOPE]), dict(worn=[SPEED], reserve=["加速锤"])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                payout(layers=30, **bad)


class SmithSchedule(unittest.TestCase):
    def test_borrow_one_slot_and_prioritize_scope(self):
        r = run_local_tool(SMITH, dict(equipped=["转职球"], reserve=["狙击镜", WATCH, "天马之盔"], round_no=13))
        self.assertEqual((r["fixed"], r["skipped"]), (["变形同构体"], ["天马之盔"]))
        self.assertEqual([(s["round_no"], s["equip"], s["upgraded"]) for s in r["plan"]],
                         [(14, [SCOPE], ["金" + SCOPE]), (15, [WATCH], ["金" + WATCH])])
        self.assertEqual(r["plan"][0]["fight"], ["变形同构体", SCOPE])
        self.assertEqual(r["smith_count"], 2)
        self.assertFalse(r["remaining"])
        self.assertIn("白铁升装", build_components(SMITH, r)[0]["headers"])

    def test_hand_final_and_fixed_gear(self):
        r = smith(equipped=[SCOPE], on_board=False, reserve=[WATCH])
        self.assertEqual(r["plan"][0]["still_worn"], [SCOPE])
        self.assertEqual(r["smith_count"], 0)
        self.assertEqual(smith(equipped=[SCOPE], round_no=15)["plan"], [])
        r = smith(equipped=["金狙击镜", "天马之耀"], reserve=[WATCH], preps=2)
        self.assertEqual(r["remaining"], [WATCH])
        self.assertEqual(r["plan"][0]["still_worn"], ["金" + SCOPE, "天马之耀"])

    def test_merge_before_upgrade_and_hold_a_slot_free(self):
        a = smith(equipped=[SPEED], pending=[SPEED])
        self.assertEqual((a["merge_count"], a["smith_count"]), (1, 0))
        self.assertEqual(a["plan"][0]["fight"], [SPEED])
        b = smith(equipped=[SPEED], pending=[SPEED] * 2)
        self.assertEqual((b["merge_count"], b["smith_count"]), (1, 1))
        self.assertEqual(b["plan"][0]["merged"], b["plan"][0]["upgraded"])
        c = smith(reserve=[SPEED, SCOPE, WATCH], pending=[SPEED])
        self.assertEqual(c["plan"][0]["equip"], [SCOPE, WATCH])
        self.assertEqual((c["merge_count"], c["smith_count"]), (1, 2))
        d = smith(pending=[SCOPE], preps=2)
        self.assertEqual([s["equip"] for s in d["plan"]], [[], [SCOPE]])

    def test_temporary_storage_and_blocked_future(self):
        r = smith(equipped=[SPEED, WATCH], occupied=5)
        self.assertEqual(r["plan"][0]["overflow"], 2)
        self.assertIn("暂存2件", build_components(SMITH, r)[0]["rows"][0])
        r = smith(equipped=["变形同构体"], occupied=5, pending=[SCOPE, SPEED], preps=4)
        self.assertEqual(r["extra_space_needed"], 1)
        self.assertEqual(len(r["plan"]), 1)

    def test_invalid_equipment_and_rounds(self):
        for bad in (dict(), dict(equipped=["信标"]), dict(equipped=[WATCH, WATCH]), dict(reserve=["天马之枪","天马之盔"]),
                    dict(equipped=[WATCH], round_no=15, preps=1), dict(pending=["金狙击镜"]), dict(pending=["天马之耀"]),
                    dict(occupied=True, reserve=[WATCH]), dict(occupied=5, reserve=[WATCH]), dict(on_board=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                smith(**bad)


class PrepChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_draw_followed_by_smith_with_a_known_duplicate(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([
            response(paths=["draw", "calculation"]), response(paths=["calculation"], followup=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(HAMMERS, layers=24, mousse="普通", worn=[SPEED]),
            reply("这场还能戴。普通慕斯点准备加3层到27层，按社区引擎估算，下轮有20%概率合走加速锤，记得重穿。"),
            call(SMITH, equipped=[SPEED], pending=[SPEED], occupied=5),
            reply("只拿回一把金加速锤。先自动合成，白铁没有第二件可升。装备区已满，下轮点准备前要处理1件暂存。")])
        bot = Assistant(provider, KnowledgeStore(), group_memory=self.db, router=router, public_search=False,
                        allow_python=True, require_numeric_workflow=True)
        async with self.service(bot.answer, research=True, memory=bot):
            await self.post("/ask 三维已激活24层，普通慕斯在场，戴着加速锤，点准备有多大概率合走？")
            self.assertIn("20%", self.last())
            await self.post("/follow 白铁戴着那把加速锤，在场，装备区五格全满。如果点准备真送了同款，下轮能拿几把金锤？")
            self.assertIn("一把金加速锤", self.last())
        for i, name in enumerate((HAMMERS, SMITH)):
            self.assertEqual(self.store.get(i + 1).stage, "complete")
            first, last = provider.requests[2*i:2*i+2]
            self.assertIn(name, {tool["name"] for tool in first["tools"]})
            data = json.loads(next(row["output"] for row in reversed(last["history"])
                                   if row.get("call_id") == name and "output" in row))
            if not i:
                self.assertEqual(data["probabilities"]["lost_by_next"], .2)
            else:
                self.assertEqual((data["smith_count"], data["plan"][0]["overflow"]), (0, 1))
