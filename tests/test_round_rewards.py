"""Coverage of current co-op timing, recorded offers and actual spending limits."""
import json
from itertools import product
from unittest import TestCase

from stronghold.appendix import report_sections
from stronghold.assistant import run_local_tool
from stronghold.report_components import build_components
from stronghold.report_layout import Report, compose_report
from stronghold.round_budget import plan_round_budget
from stronghold.round_hunt import plan_round_hunt
from stronghold.round_rewards import NAME, lookup_round_rewards as lookup, relevant


def pick(r, name, *payees):
    return dict(round_no=r, enemy=name, outcomes=list(payees))


class Ledger(TestCase):
    def test_income_and_hidden(self):
        res = run_local_tool(NAME, {})
        json.dumps(res, allow_nan=False)
        rows = res["timeline"]
        self.assertEqual([r["round_no"] for r in rows], list(range(1, 16)))
        self.assertEqual([r["base"] for r in rows], [4, 5, 6, 7, 8, 9, 10] + [11]*8)
        self.assertEqual([r["cumulative_base"] for r in rows[-2:]], [126, 137])
        self.assertIn("隐秘核心", rows[-1]["note"])
        self.assertEqual([e["round_no"] for e in res["events"]], [3, 9, 11])
        table, = build_components(NAME, res)
        self.assertEqual(len(report_sections([table], False)[0]["rows"]), 15)
        self.assertEqual(len(report_sections([dict(table, id="other")], False)[0]["rows"]), 4)
        for n in range(1, 16):
            self.assertEqual(lookup(rounds=[n])["timeline"], [rows[n-1]])

    def test_third_round_counts_are_not_slot_quotas(self):
        r = lookup(rounds=[3])
        ev, = r["events"]
        self.assertEqual(ev["coin_order"], [1, 2, 3])
        self.assertEqual({tuple(x["counts"]): x["times"] for x in ev["screens"]},
                         {(3,2,1):9, (3,3,0):1, (2,3,1):2, (2,2,2):2, (3,1,2):1})
        tiers = ev["tiers"]
        self.assertEqual([(v["card_types"], v["observed_types"], v["slots"]) for v in tiers.values()],
                         [(19,17,41), (17,15,32), (11,7,17)])
        self.assertIn("自制投石机", tiers["3"]["seen"])
        self.assertIn("术师快艇", tiers["3"]["additional"])
        self.assertEqual([len(c["rows"]) for c in build_components(NAME, r)], [5,3])
        self.assertNotIn("probability", ev)
        tiers["3"]["seen"].clear()
        self.assertEqual(len(lookup(rounds=[3])["events"][0]["tiers"]["3"]["seen"]), 7)

    def test_all_three_pools_match_named_settlements(self):
        for ev in lookup(rounds=[3, 9, 11])["events"]:
            r = ev["round_no"]
            self.assertEqual(sum(v["slots"] for v in ev["tiers"].values()), ev["observed"]["bounty"]*6)
            for slot, price in enumerate(ev["coin_order"]):
                self.assertEqual(sum(s["counts"][slot]*s["times"] for s in ev["screens"]),
                                 ev["tiers"][str(price)]["slots"])
            for price, group in ev["tiers"].items():
                for kind in ("seen", "additional"):
                    for name in group[kind]:
                        records = lookup(rounds=[r], details=False, bounties=[pick(r, name)])["settlements"]
                        self.assertEqual([x["credit"] for x in records], [4, 5] if r == 3 else [r+1])
                        for row in records:
                            self.assertEqual((row["value"], row["seen"], row["possible"], row["mine"]),
                                             (int(price), kind == "seen", int(price), 0))

    def test_boss_and_shop(self):
        ninth, eleventh = lookup(rounds=[9, 11])["events"]
        self.assertEqual(ninth["observed"], {"bounty": 15})
        self.assertEqual(ninth["tiers"]["0"]["seen"], ["源石虫"])
        self.assertIn("扎罗，“狼之主”", ninth["tiers"]["5"]["seen"])
        self.assertEqual(eleventh["observed"], {"shop":4, "tactic":2, "bounty":9})
        self.assertIn("共5局", eleventh["other"])
        self.assertIn("人事部文档", eleventh["repeated"])
        self.assertEqual(eleventh["shop_screens"]["人事部文档"], 2)
        self.assertEqual(eleventh["shop_slots"]["人事部文档"], 3)
        self.assertEqual(sum(eleventh["shop_slots"].values()), 24)
        self.assertIn("变形同构体", eleventh["shop_seen_by_tier"]["6"])
        self.assertIn("2件随机1阶", eleventh["tactics_seen"]["列装"])
        self.assertIn("购买", eleventh["tactics_seen"]["整备"])
        self.assertEqual(len(eleventh["tactics_seen"]), 11)

    def test_lees_strategy_and_nonuniversal_items(self):
        one = lookup(rounds=[1, 2, 3, 4], deferred=True)
        self.assertEqual([r["base"] for r in one["timeline"]], [0, 0, 15, 7])
        self.assertEqual(one["timeline"][2]["cumulative_base"], 15)
        self.assertIn("二阶", one["specific_strategies"]["老鲤"]["gain"])
        self.assertEqual(one["specific_strategies"]["奥达"]["rounds"], [3, 6, 9, 12, 14])
        self.assertNotIn("奥达", lookup(rounds=[11])["specific_strategies"])
        self.assertEqual(lookup(rounds=[15])["specific_strategies"]["“变形者集群”"]["rounds"], [5,10,15])
        r = plan_round_budget(round_no=1, deadline=3, budget=0, deferred=True)
        self.assertEqual([t["opening"] for t in r["plan"]], [0, 0, 15])
        with self.assertRaises(ValueError):
            plan_round_budget(round_no=1, deadline=3, budget=0, deferred=True, economy="利滚利")

    def test_cumulative_with_known_and_unresolved_claims(self):
        r = lookup(bounties=[pick(3, "烹泉", "队友", "自己"), pick(9, "泥岩"), pick(11, "聆风猎手", "自己")])
        last = r["timeline"][-1]
        self.assertEqual((last["cumulative_min"], last["cumulative_max"]), (142, 146))
        tables = report_sections(build_components(NAME, r), False)
        self.assertEqual(tables[1]["rows"][-1], ["15", "11", "11", "142至146"])
        self.assertEqual(len(tables[1]["rows"]), 15)

    def test_actual_payee_and_bounded_unknown(self):
        for payees in product(["自己", "队友", "未击倒", "未知"], repeat=2):
            r = lookup(rounds=[3], bounties=[pick(3, "自制投石机", *payees)])
            self.assertEqual(r["timeline"][0]["maximum"], 6)
            for base, t, who in zip([7,8], r["timeline"][1:], payees):
                self.assertEqual(t["minimum"], base + 3*(who=="自己"))
                self.assertEqual(t["maximum"], base + 3*(who in ("未知", "自己")))
                self.assertEqual(t["teammate_bonus"], 3*(who=="队友"))
            self.assertEqual(len(build_components(NAME, r)[0]["rows"]), 2)

    def test_explicit_values_no_early_spending_or_cumulative_double_count(self):
        claims = [pick(3, "水遁忍者", "自己", "自己"), pick(9, "泥岩", "自己"),
                  dict(round_no=11, coin=3, outcomes=["未知"])]
        p = plan_round_budget(round_no=4, deadline=12, budget=9, bounties=claims,
                              steps=[dict(round_no=4, spend=8), dict(round_no=5, spend=10)])
        self.assertEqual(p["extra_rolls"], 1)
        self.assertEqual([r["opening"] for r in p["plan"]], [9,10,9,10,11,11,15,11,11])
        claims[0]["outcomes"][1] = "队友"
        p = plan_round_budget(round_no=4, deadline=5, budget=9, bounties=claims,
                              steps=[dict(round_no=5, spend=10)])
        self.assertEqual(p["failure"]["gap"], 2)
        p = plan_round_budget(round_no=9, deadline=10, budget=2, bounties=claims,
                              steps=[dict(round_no=10, income=1, extra=2)])
        self.assertEqual(p["plan"][-1]["opening"], 7)

    def test_hunt_jump_at_budget_boundary(self):
        args = dict(round_no=9, deadline=10, budget=0, row_chance=.25, buy_price=4,
                    caps=0, steps=[dict(round_no=10, spend=11)])
        for who in ("未知", "队友", "未击倒", "自己"):
            p = plan_round_hunt(**args, bounties=[pick(9, "泥岩", who)])
            self.assertAlmostEqual(p["probability"], .25 if who=="自己" else 0, places=14)

    def test_invalid_selections_and_types(self):
        for args in (dict(rounds=[True]), dict(rounds=[0]), dict(rounds=[]), dict(rounds=[16]),
                     dict(details=1), dict(deferred=1), dict(bounties=[pick(3, "自制投石机")]*2),
                     dict(bounties=[dict(round_no=3, coin=0)]), dict(bounties=[dict(round_no=9, coin=True)]),
                     dict(bounties=[pick(11, "泥岩")]), dict(bounties=[pick(3, "水遁忍者", "击倒")]),
                     dict(bounties=[pick(9, "泥岩", "自己", "自己")]), dict(bounties=[dict(round_no=3)]),
                     dict(bounties=[dict(round_no=9, enemy="泥岩", coin=5)]),
                     dict(bounties=[dict(round_no=6, coin=1)])):
            with self.subTest(args=args), self.assertRaises(ValueError):
                lookup(**args)

    def test_price_checks_stay_out_of_another_choices_summary(self):
        report = Report(conclusion="选W", layout=[("", "自己击倒才有12块")])
        for enemy in ("源石虫", "W"):
            ans = lookup(rounds=[9, 10], bounties=[pick(9, enemy, "自己")])
            report.components.update({x["id"]: x for x in build_components(NAME, ans)})
        def main():
            return [x for x in report_sections(compose_report(report, "", "", [])[2], False)
                    if x["kind"]=="table"]
        self.assertEqual(main(), [])
        selected = next(k for k,t in report.components.items() if t["title"].startswith("W"))
        report.layout.append((selected, ""))
        self.assertEqual([x["id"] for x in main()], [selected])
        self.assertIn("源石虫", str(report_sections(compose_report(report, "", "", [])[2], True)))

    def test_relevant(self):
        for phrase in ("这一轮给装备吗", "11轮有补给吗", "赏金", "第三回合打哪只奖励怪", "每轮多少资金"):
            self.assertTrue(relevant(phrase))
        for phrase in ("六本出三个四阶的概率", "15轮领袖血量", "灵知伤害"):
            self.assertFalse(relevant(phrase))
