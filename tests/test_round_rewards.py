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

    def test_selection_samples_and_ownership_are_in_scope(self):
        from stronghold.round_rewards import reward_guide
        self.assertIn("details=true",reward_guide("第九轮六格的面额怎么分？"))
        self.assertIn("caps=0",reward_guide("第3轮自己收和队友收，禁止手刷时买到几成？"))
        self.assertFalse(reward_guide("六选二选什么装备"))
        claims = [pick(9,"泥岩","自己")]
        self.assertEqual([v["id"] for v in build_components(NAME,lookup(bounties=claims))],
                         [v["id"] for v in build_components(NAME,lookup(bounties=claims,details=True))])

    def test_distinguish_draft_followups_and_printed_counts(self):
        from stronghold.round_rewards import draft_followup, tier_review, equipment_evidence
        previous = ["15局里机密商店盟约之币出现几局？"]
        self.assertTrue(draft_followup("那驮兽储蓄罐呢？",previous))
        self.assertFalse(draft_followup("那驮兽储蓄罐的效果呢？",previous))
        checks = [(NAME,lookup(rounds=[3]))]
        self.assertIn("17种",tier_review(checks,"实见1块档19种"))
        self.assertFalse(tier_review(checks,"卡面19种，实见17种。"))
        class Similar:
            def search(self, name, limit=4):
                return [dict(kind="equipment",subject="近似名",text="不相关"),
                        dict(kind="equipment",subject=name,text="原名")]
        result = equipment_evidence("机密商店人事部记录有几件",Similar())["第11轮机变实见"]
        self.assertEqual(result["所问物品"]["人事部记录"]["同名装备资料"],"原名")
        self.assertIn("汲取者之心",result["各阶实见名称"]["6"])

    def test_bounty_distribution_and_complete_lists(self):
        from stronghold.round_rewards import draft_followup, tier_review, named_bounties, with_bounty_names
        subject = "第3轮六选每档悬赏分别是谁？"
        self.assertTrue(draft_followup("那术师快艇在样本出现过吗？",[subject]))
        self.assertIn("未实见",named_bounties("术师快艇")[0]["录像"])
        data = lookup(rounds=[3])
        totals = [(NAME,data)]
        self.assertIn("其余合计6",tier_review(totals,"15局里9局都是这种，其余4局不同"))
        self.assertFalse(tier_review(totals,"15局里9局都是这种，其余6局不同"))
        out = with_bounty_names(subject,totals*2,{"blocks":[]},"{}")
        self.assertEqual(len(json.loads(out)["blocks"]),6)
        for tier in data["events"][0]["tiers"].values():
            for n in tier["seen"]+tier["additional"]:
                self.assertIn(n,out)
        self.assertEqual(with_bounty_names(subject,totals,json.loads(out),out),out)
        self.assertEqual(with_bounty_names("只列未出现的悬赏",totals,{"blocks":[]},"{}"),"{}")

    def test_zero_tier_and_zero_reward(self):
        from stronghold.round_rewards import payout_note, tier_review
        data = lookup(rounds=[3])
        self.assertEqual(data["events"][0]["tiers"]["3"]["screens_missing"],1)
        self.assertEqual(data["events"][0]["tiers"]["1"]["per_screen_range"],[2,3])
        self.assertIn("零张",tier_review([(NAME,data)],"肯定漏看了，每屏都有全部档位。"))
        p = lookup(bounties=[pick(3,"水遁忍者","自己","未击倒")])
        self.assertIn("第5轮本人悬赏为零，仍到账基础8块",payout_note([(NAME,p)]))

    def test_draft_hint_is_only_game_evidence(self):
        from stronghold.round_rewards import draft_hint
        old = "第3轮六选出现过的怪物都有哪些？"
        self.assertIn("术师快艇",draft_hint("那术师快艇实见样本中有过吗？",old))
        self.assertIn("隐形弩手",draft_hint("隐形弩手按卡面两次全杀共多少？",old))
        self.assertFalse(draft_hint("术师快艇哪里乘坐？",old))
        self.assertFalse(draft_hint("那术师快艇实见样本中有过吗？","日常出行"))
        self.assertFalse(draft_hint("今天天气怎么样",old))

    def test_six_slot_evidence_is_not_a_regular_shop(self):
        from stronghold.round_rewards import draft_sample_hint, draft_review
        q = "第三轮那几局六格，三块最多几张？"
        self.assertIn("机变", draft_sample_hint(q))
        self.assertTrue(relevant(q))
        self.assertTrue(draft_review(q, [("search_reference", {})], "普通店"))
        results = [(NAME, lookup(rounds=[3]))]
        self.assertFalse(draft_review(q, results, "三块档最多两张。"))
        self.assertTrue(draft_review(q, results, "三块档17? 另有additional"))
        self.assertIn("两场", draft_review(q, results, "只让其中一场多一只。"))
        self.assertFalse(draft_review(q, [(NAME, lookup(rounds=[9]))], "仅一场"))
        for question in ("普通店六格每局能有几张干员", "我六格有5块，刷哪张", "6格样本里干员有几张？"):
            self.assertFalse(draft_sample_hint(question))

    def test_secret_shop_slots_and_screens(self):
        from stronghold.round_rewards import equipment_evidence
        e = equipment_evidence("第11轮的机密商店，人事部记录、人事部文档各见过几局？")["第11轮机变实见"]
        self.assertEqual((e["总局数"],e["机密商店局数"],e["商店展示总格数"]),(15,4,24))
        self.assertEqual(e["所问物品"]["人事部记录"],dict(阶="5",实见局数=1,展示件数=1))
        self.assertEqual(e["所问物品"]["人事部文档"],dict(阶="6",实见局数=2,展示件数=3))
        self.assertEqual(e["各阶出现局数"],dict(zip("13456",[1,3,3,4,4])))
        self.assertEqual(e["各阶展示件数"],dict(zip("13456",[2,4,4,7,7])))
        self.assertEqual(equipment_evidence("第6轮买两个道具"),{})
        self.assertIn("阶数等于",equipment_evidence("我是奥达，领装备")["奥达"]["gain"])
        table, = build_components(NAME,lookup(rounds=[11]))
        self.assertEqual(table["rows"][-1],["6","4","7"])
        self.assertIn("24格",str(table))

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
