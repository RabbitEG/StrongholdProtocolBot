"""Open-ended collection questions must explore the early decisions too."""
import json
from unittest import TestCase
from stronghold.collection import NAME, plan_collection
from stronghold.report_components import build_components

def experiment(**kwargs):
    return plan_collection(**dict(dict(ban_code="AAPN", targets=["塞雷娅","铃兰","空弦"],
                economy="普通", upgrades=[2,4,6,8], fighters=[4,0,3],
                trials=1000, seed=39, bounties=[], search=True), **kwargs))

class SearchTests(TestCase):
    def test_early_alternatives_are_measured_not_prompted(self):
        result = experiment()
        group, = result["search"]["groups"]
        rows = group["verified"]
        self.assertGreater(group["screened"], 3)
        self.assertNotEqual(group["screen_seed"], group["validation_seed"])
        self.assertTrue(any(r["upgrades"] == [2,4,6,8] for r in rows))
        late = next(r for r in rows if r["upgrades"] == [3,4,6,8] and r["farm"])
        self.assertGreater(late["low_rolls"], 0)
        self.assertGreater(late["held_third"], 0)
        self.assertGreater(late["ready"], 0)
        rule = group["on_offer"]
        self.assertEqual(rule["round"], 2)
        self.assertEqual(sum(r["n"] for r in rule["branches"]), 1000)
        self.assertEqual(len(rule["branches"]), 2)
        self.assertTrue(all(0 < r["n"] < 1000 for r in rule["branches"]))
        for row in rows:
            self.assertEqual(row["complete"], sorted(row["complete"]))
            self.assertAlmostEqual(row["mean_turn"],15-sum(row["complete"]),places=4)
        self.assertIn("升本",str(build_components(NAME,result)[1]))
        self.assertEqual(result["search"],experiment()["search"])
        json.dumps(result, allow_nan=False)

    def test_received_money_may_fund_upgrade_only_after_credit(self):
        income = [dict(round_no=3,coin=2,outcomes=["自己","自己"])]
        result = experiment(upgrades=[2,4,5,7],bounties=income)
        self.assertTrue(result["conditional_only"])
        self.assertTrue(all(c["credits"] for c in result["cases"]))
        self.assertEqual(result["schedule"][4]["upgrade"],10)
        plain, paid = result["search"]["groups"]
        self.assertNotIn([2,4,5,7],[r["upgrades"] for r in plain["verified"]])
        self.assertIn([2,4,5,7],[r["upgrades"] for r in paid["verified"]])
        with self.assertRaisesRegex(ValueError,"预支"):
            experiment(upgrades=[2,4,5,7], bounties=[dict(round_no=3,coin=2,outcomes=["自己","队友"])])

    def test_unrelated_goal_and_fixed_route(self):
        fixed = experiment(search=False)
        self.assertNotIn("search",fixed)
        result = experiment(targets=["灰喉","卡达"],upgrades=[2],deadline=5,fighters=[4],goal="by_deadline")
        self.assertEqual(result["search"]["goal"],"by_deadline")
        self.assertFalse(any(r['farm'] for r in result["search"]["groups"][0]["verified"]))

    def test_only_once_in_a_batch_and_followup(self):
        from stronghold.collection import search_arguments, relevant
        raw = json.dumps(dict(upgrades=[3,5,7]))
        self.assertTrue(relevant("第三轮再升会不会更容易找对子"))
        self.assertTrue(json.loads(search_arguments(raw,"逐轮凑齐",[]))["search"])
        self.assertEqual(raw,search_arguments(raw,"固定升本路线",[]))
        self.assertEqual(raw,search_arguments(raw,"逐轮凑齐",[(NAME,{"search":{"groups":[]}})]))

    def test_best_case_is_not_an_implicit_mean_turn_search(self):
        from stronghold.collection import relevant, search_arguments
        for question in ("运气特别好，最快几轮买齐甲乙？", "理论最早哪回合凑齐两人？",
                         "天胡开局，最少几轮拿齐甲乙？"):
            with self.subTest(question=question):
                self.assertTrue(relevant(question))
                args = dict(upgrades=[2, 4])
                self.assertEqual(json.loads(search_arguments(json.dumps(args), question, [])), args)
                explicit = dict(args, search=True)
                self.assertEqual(json.loads(search_arguments(json.dumps(explicit), question, [])), explicit)
        for question in ("平均最快几轮集齐？", "开局怎么运营尽快买齐？", "天胡开局后逐轮集齐率多少？",
                         "运气不好，怎样运营最快凑齐？", "理论上平均最快几轮集齐？"):
            with self.subTest(question=question):
                self.assertTrue(json.loads(search_arguments('{"upgrades":[2]}', question, []))["search"])

    def test_schedule_enumeration_agrees_with_cash_ledger(self):
        from itertools import combinations
        from stronghold.collection_search import _routes
        from stronghold.collection import _schedule
        from stronghold.pool_state import snapshot
        prices = snapshot()["ultimate_shop"]["upgrade_prices"]
        for economy in ("普通","利滚利"):
            budgets = [4,0,3,0,0,0,0,0]
            income = {4:2,5:2}
            count,selected = _routes((2,4,6,8),budgets,economy,income,prices)
            feasible = []
            for dates in combinations(range(1,9),4):
                try:
                    list(_schedule(dates,budgets,economy,8,income))
                except ValueError:
                    continue
                feasible.append(dates)
            self.assertEqual(count,len(feasible))
            self.assertTrue(set(selected)<=set(feasible))
            self.assertEqual(len(selected),len(set(selected)))
