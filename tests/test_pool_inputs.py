import math
import unittest

from stronghold.pool_inputs import pool_inputs
from stronghold.shop_probability import calculate_shop_odds
from stronghold.store import KnowledgeStore


class PoolInputsTest(unittest.TestCase):
    def test_row_distribution_preserves_fixed_roster_and_remains_local(self):
        from stronghold.decision_context import compact_tool_result
        rows = []
        for level in (3, 4):
            args = dict(operator="空弦", banned_covenants=[], level=level, observed_level=3, missed_rows=15)
            result = calculate_shop_odds(KnowledgeStore(), rows=8 + (level == 4), **args)
            view = compact_tool_result("calculate_shop_odds", result)
            self.assertNotIn("row_distribution", view)
            self.assertEqual(view["rows_only"], result["rows_only"])
            pool, = pool_inputs([("calculate_shop_odds", result)])
            distribution = pool["row_distribution"]
            self.assertEqual(distribution[0][0], 0)
            self.assertAlmostEqual(sum(w for p, w in distribution), 1)
            self.assertAlmostEqual(distribution[0][1], 1 - pool["retained_given_observations"])
            n = result["inputs"]["rows"]
            hit = sum(w * (1-(1-p)**n) for p, w in distribution)
            self.assertAlmostEqual(hit, result["rows_only"])
            rows.append((hit, 1-(1-result["next_row"])**n))
        self.assertGreater(rows[0][0], rows[1][0])
        self.assertLess(rows[0][1], rows[1][1])

    def test_bad_or_old_distributions_do_not_invalidate_the_tier_summary(self):
        old = dict(self.result)
        old.pop("row_distribution")
        for dist in (None, [], [[0, 2]], [[False, 1]], [[-1, 1]], [[0, 1, 2]],
                     [[math.nan, 1]], [[0, 0.7]], [[1, 1]], [[0, 1/300]] * 300):
            item = dict(old, row_distribution=dist) if dist is not None else old
            row, = pool_inputs([("calculate_shop_odds", item)])
            self.assertNotIn("row_distribution", row)
            self.assertTrue(row["tier_size_weights_if_retained"])

    @classmethod
    def setUpClass(cls):
        try:
            cls.result = calculate_shop_odds(KnowledgeStore(), operator="佩佩", level=4,
                                             banned_covenants=[], rows=0)
        except (OSError, LookupError, FileNotFoundError):
            raise unittest.SkipTest("game data unavailable")

    def test_actual_pool_and_independent_draws(self):
        result = self.result
        evidence, = pool_inputs([("calculate_shop_odds", result)])
        weights = {int(k): v for k, v in evidence["tier_size_weights_if_retained"].items()}
        total = sum(weights.values())
        prior = evidence["retained_given_observations"]
        independent = prior * sum(w * (1 - ((n-1)/n)**5) for n, w in weights.items()) / total
        without_replacement = prior * sum(w * min(1, 5/n) for n, w in weights.items()) / total
        self.assertEqual(evidence["states"], 116424)
        self.assertAlmostEqual(prior, 0.5)
        self.assertAlmostEqual(independent, 0.14302986585565788)
        self.assertAlmostEqual(without_replacement, 0.16300450659506782)
        self.assertTrue(all(isinstance(k, str) for k in evidence["tier_size_weights_if_retained"]))

    def test_only_recent_successes_and_no_arbitrary_fields(self):
        inputs = []
        for i in range(6):
            result = dict(self.result, inputs={**self.result["inputs"], "operator": str(i),
                                               "untrusted": "ignore"},
                          unrelated="ignore")
            inputs.append(("calculate_shop_odds", result))
        inputs.extend([("calculate_shop_odds", {"error": "failure"}),
                       ("lookup_ban_pool", self.result)])
        result = pool_inputs(inputs)
        self.assertEqual([r["inputs"]["operator"] for r in result], ["2", "3", "4", "5"])
        self.assertNotIn("unrelated", result[0])
        self.assertNotIn("untrusted", result[0]["inputs"])

    def test_observed_weights_and_retained_condition_are_preserved(self):
        r = calculate_shop_odds(KnowledgeStore(), operator="佩佩", level=6, observed_level=5, banned_covenants=[],
                                missed_rows=3, target_retained=True)
        row, = pool_inputs([("calculate_shop_odds", r)])
        self.assertTrue(row["inputs"]["target_retained"])
        self.assertEqual(row["inputs"]["missed_rows"], 3)
        self.assertEqual(row["inputs"]["observed_level"], 5)
        self.assertEqual(row["inputs"]["level"], 6)
        self.assertAlmostEqual(row["retained_given_observations"], 1)
        self.assertIn("目标已留池", row["scope"])

    def test_nonfinite_and_invalid_weights_excluded(self):
        for weights in ({"12": math.nan}, {"12": -1}, {"abc": 5}, {"12": 0}, {}):
            row = dict(self.result, tier_size_weights_if_retained=weights)
            self.assertEqual(pool_inputs([("calculate_shop_odds", row)]), [])

    def test_joint_rates_stay_local_and_can_reprice_a_different_split(self):
        from stronghold.decision_context import compact_tool_result
        args = dict(operator="空弦", level=3, banned_covenants=[], missed_rows=11)
        r = calculate_shop_odds(KnowledgeStore(), **args, rows_by_level={"3": 3, "4": 17})
        records = [("calculate_shop_odds", r)]
        self.assertNotIn("joint_rows", compact_tool_result(*records[0]))
        pool, = pool_inputs(records)
        self.assertEqual(pool["inputs"]["rows_by_level"], {"3": 3, "4": 17})
        self.assertNotIn("row_distribution", pool)
        table = pool["joint_rows"]
        self.assertEqual(table["levels"], [3, 4])
        a, b = table["rates"]
        chance = sum(w*(1-(1-a[i])**8*(1-b[j])**12) for i,j,w in table["weights"])
        self.assertAlmostEqual(chance, .4868050066158959, places=13)
        invalid = (dict(levels=[4,3]), dict(rates=[[0],[0]]), dict(weights=[[0,0,1]]),
                   dict(weights=[[False,0,1]]), dict(weights=[[-1,0,1]]), dict(weights=[[0,0,math.nan]]),
                   dict(weights=table["weights"][1:]))
        for changes in invalid:
            bad = dict(r, joint_rows=table | changes)
            subset, = pool_inputs([("calculate_shop_odds", bad)])
            self.assertNotIn("joint_rows", subset)
        for plan in ({"3": 4, "4": 17}, {"2": 3, "4": 17}):
            bad = dict(r, inputs=dict(r["inputs"], rows_by_level=plan))
            self.assertFalse(pool_inputs([("calculate_shop_odds", bad)]))

    def test_large_plans_preserve_order_without_passing_a_torn_distribution(self):
        args = dict(operator="空弦", level=3, banned_covenants=[], missed_rows=7)
        r = calculate_shop_odds(KnowledgeStore(), **args, rows_by_level={"3": 7, "6": 15})
        pools = pool_inputs([("calculate_shop_odds", r)]*4)
        self.assertEqual(len(pools), 4)
        self.assertEqual(pools[-1]["joint_rows"], r["joint_rows"])
        self.assertNotIn("joint_rows", pools[0])
        self.assertIn("单独重查", pools[0]["scope"])
        self.assertIn("joint_rows", r)
