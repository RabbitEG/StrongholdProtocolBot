"""Check sequential stock changes against every ordered display of tiny shops."""
from collections import Counter
from fractions import Fraction
from itertools import permutations, product
import unittest

from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.joint_shops import Buyer, _order, plan_joint_shops
from stronghold.report_components import build_components
from stronghold.shop_budget import Window, plan_shop_budget


def brute(stock, names, prices, slots, funds, free):
    """Enumerate each slot, with every physical copy represented separately."""
    done = Counter()
    pending = Fraction(1)
    while stock and (free or funds):
        if free:
            free -= 1
        else:
            funds -= 1
        row_mass = pending / (len(stock)**slots)
        pending = 0
        for displayed in product(stock, repeat=slots):
            for n in names:
                if n in displayed and prices[n] <= funds:
                    done[n] += row_mass
                    break
            else:
                pending += row_mass
    return done


def small(stock, prices, names, funds, free, slots=2):
    detail = {n: dict(tier=1, price=prices[n], copies=stock.count(n)) for n in names}
    return Buyer(1, funds, Window(len(stock), Counter(prices[n] for n in stock if n in names), slots, 1, free), detail)


def customer(names, budget=10, level=6, **kwargs):
    return dict(alternatives=names.split(), budget=budget, level=level, **kwargs)


A = customer("初雪 哈洛德")
B = customer("初雪")


class JointShops(unittest.TestCase):
    def test_exhaustive_both_orders_ties_copies_and_prices(self):
        stock = list("XXYZW")
        prices = dict(X=2, Y=3, Z=4, W=2)
        for one, two in [("XYZ","XW"), ("XW","XYZ"), ("YZX","ZXW")]:
            first = small(stock, prices, one, 4, 1)
            second = small(stock, prices, two, 5, 0)
            expected = {}
            for key in permutations(one):
                p = brute(stock, key, prices, 2, 4, 1)
                joint = 0
                for name, mass in p.items():
                    remaining = stock.copy()
                    remaining.remove(name)
                    joint += mass * sum(brute(remaining, two, prices, 2, 5, 0).values())
                expected[key] = joint
            answer = _order(first, second)
            self.assertAlmostEqual(answer["both_given_priority"], float(expected[tuple(one)]))
            self.assertAlmostEqual(answer["both_buy"], float(max(expected.values())))
            self.assertAlmostEqual(answer["both_buy"], float(expected[tuple(answer["same_row_priority"])]))
            self.assertAlmostEqual(sum(answer[k] for k in ("first_only","second_only","both_buy","neither")), 1)
            self.assertAlmostEqual(answer["first_buys"], sum(first.purchases(one).values()))
            self.assertAlmostEqual(answer["second_buys"], answer["both_buy"]+answer["second_only"])

    def test_single_copy_overlap_and_two_available_copies(self):
        both = customer("魔王")
        for n in (9,10,11):
            r = plan_joint_shops(a=both, b=both, ban_code="MATK", taken={"魔王":n})
            self.assertEqual(r["prefer_first"], "tie")
            self.assertEqual(r["first"]["a"]["both_buy"], 0)
            self.assertEqual(r["first"]["a"]["first_buys"] > 0, n==9)
        r = plan_joint_shops(a=both, b=both, ban_code="MATK", taken={"魔王":8})
        p1,p2 = [plan_shop_budget(**both, ban_code="MATK", taken={"魔王":n})["current"]["buy_probability"] for n in (8,9)]
        self.assertAlmostEqual(r["first"]["a"]["both_buy"], p1*p2)

    def test_two_buyers_use_actual_post_purchase_stock(self):
        with match_scope("MATK"):
            r = run_local_tool("plan_joint_shops", dict(a=A,b=B))
            self.assertEqual(r["prefer_first"], "b")
            self.assertAlmostEqual(r["gap_pp"], .06614723552224588)
            row = r["first"]["a"]
            self.assertGreater(row["both_buy"], row["both_given_priority"])
            self.assertEqual(row["same_row_priority"], ["哈洛德","初雪"])
            for n in ("初雪","哈洛德"):
                fresh = plan_shop_budget(**B, taken={n:1})["current"]["buy_probability"]
                self.assertEqual(row["by_purchase"][n]["second_if_taken"], fresh)
            self.assertAlmostEqual(r["first"]["b"]["both_buy"], (1-(2112/2148)**35)*(1-(2084/2147)**35))
        table, = build_components("plan_joint_shops", r)
        self.assertEqual([x[-1] for x in table["rows"]], ["28.84%","28.91%"])
        self.assertEqual(table["rows"][1][2], "44.65%")

    def test_mixed_shop_levels_do_not_lose_ineligible_copies(self):
        a, b = customer("魔王"), customer("野鬃 角峰", 5, 1)
        r = plan_joint_shops(a=a,b=b,ban_code="MATK")
        self.assertEqual(r["first"]["a"]["by_purchase"]["魔王"]["second_if_taken"],r["b"]["alone"])
        self.assertGreater(r["first"]["b"]["by_purchase"]["角峰"]["second_if_taken"],r["a"]["alone"])
        flipped = plan_joint_shops(a=b,b=a,ban_code="MATK")
        self.assertEqual(flipped["first"]["a"],r["first"]["b"])

    def test_exhausted_banned_and_unaffordable_players(self):
        r = plan_joint_shops(a=customer("初雪 魔王 酒神", 3, free_refreshes=1), b=B, ban_code="MATK")
        self.assertEqual(r["first"]["a"]["same_row_priority"], ["初雪"])
        self.assertEqual(r["a"]["alternatives"]["酒神"]["reason"], "本局出池")
        r = plan_joint_shops(a=customer("魔王", 4),b=B,ban_code="MATK")
        self.assertEqual(r["first"]["a"]["both_buy"], 0)
        self.assertEqual(r["first"]["a"]["second_buys"],r["b"]["alone"])
        self.assertEqual(r["first"]["a"]["same_row_priority"], [])
        self.assertEqual(r["prefer_first"],"tie")

    def test_missing_conditions_and_invalid_cards_rejected(self):
        for bad in (None, {}, dict(A, picks=[]), dict(A, budget=None), dict(A, free_refreshes=-1),
                    dict(A, level=True), dict(A, alternatives=["初雪","初雪"]), dict(A, budget=-1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan_joint_shops(a=bad,b=B,ban_code="MATK")
        with self.assertRaises(ValueError):
            plan_joint_shops(a=A,b=B)
        with match_scope("GCSF"), self.assertRaises(ValueError):
            plan_joint_shops(a=A,b=B,ban_code="MATK")


class SharedRolls(unittest.TestCase):
    def setUp(self):
        self.a = dict(level=2, budget=6, free_refreshes=1, alternatives=["真理", "蓝毒", "灰喉"])
        self.b = dict(level=2, budget=7, free_refreshes=0, alternatives=["真理", "蓝毒", "砾"])
        self.params = dict(a=self.a, b=self.b, shared_refreshes=5, ban_code="GCSF")
        self.question = ("联合终极GCSF，两人都是二本。甲6块，有1次免刷，真理、蓝毒、灰喉任一。"
                         "乙7块，无免刷，真理、蓝毒、砾任一。两人合计只够刷五排，没出可以换人刷，"
                         "看到买得起的就买一张并停，怎样两人都买到的机会最高？")

    def calc(self, **values):
        return plan_joint_shops(**{**self.params, **values})

    def test_compares_all_four_rules(self):
        r = self.calc()
        s = r["shared"]
        self.assertAlmostEqual(r["first"]["a"]["both_buy"], .6675743352877311, places=14)
        self.assertAlmostEqual(r["first"]["b"]["both_buy"], .6675279401028303, places=14)
        self.assertEqual(s["order"], "aaab")
        self.assertAlmostEqual(s["both_buy"], .6675746026090398, places=14)
        self.assertAlmostEqual(s["share_gain_pp"], 15.927477751241051)
        self.assertAlmostEqual(s["first_vs_fixed_pp"]+s["switch_gain_pp"], s["share_gain_pp"])
        self.assertAlmostEqual(s["switch_gain_pp"], .000026732130857, places=12)

    def test_split_uses_all_rows_without_lending(self):
        f = self.calc()["shared"]["fixed"]
        self.assertEqual(f["best_a"], [3])
        self.assertAlmostEqual(f["both_buy"], .5082998250966292)
        self.assertEqual([(r["a"], r["b"]) for r in f["allocations"]], [(1,4), (2,3), (3,2), (4,1)])

    def test_priority_and_cash_are_for_the_right_player(self):
        steps = self.calc()["shared"]["steps"]
        self.assertEqual([r["cash"] for r in steps], [6,5,4,6])
        self.assertEqual([r["priority"][0] for r in steps], ["灰喉"]*3+["砾"])
        self.assertEqual([r["if_bought"]["真理"]["next_rows"] for r in steps], [4,3,2,1])
        self.assertGreater(steps[0]["if_bought"]["灰喉"]["probability"], steps[0]["if_bought"]["真理"]["probability"])

    def test_symmetric_allocations(self):
        r = self.calc(b=self.a)
        self.assertEqual(r["prefer_first"], "tie")
        self.assertEqual(r["shared"]["fixed"]["best_a"], [2,3])

    def test_switch_sides(self):
        r = self.calc(a=self.b, b=self.a)
        self.assertEqual(r["shared"]["order"], "bbba")
        self.assertEqual(r["shared"]["fixed"]["best_a"], [2])
        self.assertEqual(r["shared"]["both_buy"], self.calc()["shared"]["both_buy"])

    def test_misses_spend_vouchers_before_cash(self):
        s = self.calc(missed={"a":2,"b":1})["shared"]
        self.assertEqual(s["left"], 2)
        self.assertEqual(s["now"], {"a":dict(budget=5, free_refreshes=0), "b":dict(budget=6, free_refreshes=0)})
        rebuilt = self.calc(a=dict(self.a, budget=5, free_refreshes=0), b=dict(self.b, budget=6), shared_refreshes=2)
        self.assertEqual(s["steps"], rebuilt["shared"]["steps"])
        self.assertEqual(s["both_buy"], rebuilt["shared"]["both_buy"])

    def test_one_copy_can_only_go_to_one_buyer(self):
        p = dict(self.a, alternatives=["真理"])
        s = self.calc(a=p, b=p, remaining={"真理":1})["shared"]
        self.assertIn("只剩一份", s["reason"])
        self.assertEqual((s["order"], s["both_buy"], s["fixed"]["best_a"]), ("", 0., []))
        self.assertGreater(self.calc(a=p, b=p, remaining={"真理":2})["shared"]["both_buy"], 0)

    def test_zero_or_one_roll_left(self):
        for n in (0, 1):
            s = self.calc(shared_refreshes=n)["shared"]
            self.assertEqual(s["steps"], [])
            self.assertIn("不足两排", s["reason"])
            self.assertEqual(s["fixed"]["allocations"], [])

    def test_missing_funds_or_stock(self):
        self.assertIn("买不起", self.calc(a=dict(self.a,budget=0))["shared"]["reason"])
        self.assertIn("没有可刷", self.calc(remaining=dict.fromkeys(self.a["alternatives"],0))["shared"]["reason"])

    def test_no_legacy_mode_changes(self):
        r = self.calc(shared_refreshes=None)
        self.assertNotIn("shared", r)
        self.assertIn("first_buys",r["first"]["a"])
        self.assertGreater(r["first"]["a"]["both_buy"], self.calc()["first"]["a"]["both_buy"])

    def test_invalid_shared_constraints(self):
        for k in (-1, 121, True, 4.5, "2"):
            with self.subTest(limit=k), self.assertRaises(ValueError):
                self.calc(shared_refreshes=k)
        for m in ({"a":-1}, {"b":True}, {"x":1}, {"a":3,"b":3}, [], "2"):
            with self.subTest(misses=m), self.assertRaises(ValueError):
                self.calc(missed=m)
        with self.assertRaises(ValueError):
            self.calc(shared_refreshes=None, missed={"a":1})
        with self.assertRaises(ValueError):
            self.calc(a=dict(self.a, budget=0), missed={"a":2})

    def test_no_display_sale_or_promotion_assumptions(self):
        for kw in (dict(offers=[]), dict(spare={"name":"砾"}), dict(one_away=["真理"])):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.calc(b={**self.b, **kw})

    def test_updated_level_and_same_round_stock(self):
        r = self.calc(b=dict(self.b, level=4), remaining={"真理":1, "蓝毒":0})
        self.assertEqual(r["reported_remaining"], {"真理":1, "蓝毒":0})
        self.assertGreater(r["b"]["eligible_copies"],r["a"]["eligible_copies"])
        self.assertNotIn("蓝毒", r["shared"]["steps"][0]["priority"])

    def test_natural_and_personal_pronouns(self):
        from stronghold.joint_relay_context import read
        self.assertEqual(read(self.question), self.params)
        self.assertEqual(read(self.question.replace("甲","我").replace("乙","队友")), self.params)
        with match_scope("GCSF"):
            self.assertEqual(read(self.question.replace("GCSF","")), self.params)

    def test_total_and_remaining_are_distinct(self):
        from stronghold.joint_relay_context import read
        past = [self.question, "甲刚刷了两排没出。", "乙又刷了一排，也没出。"]
        p = read("两人合计改成四排。", past)
        self.assertEqual(p["shared_refreshes"], 4)
        self.assertEqual(p["missed"], {"a":2,"b":1})
        self.assertEqual(read("现在合计还剩四排。", past)["shared_refreshes"], 7)

    def test_miss_correction_and_addition(self):
        from stronghold.joint_relay_context import read
        past = [self.question, "甲已经刷了一排，都没出。"]
        self.assertEqual(read("甲累计刷了两排没出。",past)["missed"], {"a":2})
        self.assertEqual(read("甲又刷了两排没出。",past)["missed"], {"a":3})
        self.assertFalse(read("甲有三块。",past))

    def test_unsupported_continuations_do_not_keep_old_inputs(self):
        from stronghold.joint_relay_context import read
        for phrase in ("换局了", "算下轮", "甲买到了真理", "我卖了砾", "现在四本", "没有总限制了", "合计还有两块"):
            self.assertFalse(read(phrase, [self.question]))
            self.assertFalse(read("甲改成五块", [self.question,phrase]))
        with match_scope("MATK"):
            self.assertFalse(read("甲改成五块", [self.question]))

    def test_incompatible_calls_are_preserved(self):
        from stronghold.joint_relay_context import bind
        import json
        for alt in ({"shared_refreshes":6}, {"a":{"budget":3}}, {"a":{"offers":[]}}, {"ban_code":"MATK"},
                    {"b":{"alternatives":["蓝毒"]}}, {"taken":{"真理":2}}, {"missed":{"a":1}}):
            raw = json.dumps(alt)
            self.assertEqual(bind(raw, self.params), raw)
        self.assertEqual(json.loads(bind('{"a":{"budget":6}}', self.params)), self.params)

    def test_report_and_guidance_only_for_matching_conditions(self):
        from stronghold.joint_relay_context import matches, note
        r = run_local_tool("plan_joint_shops", self.params)
        self.assertTrue(matches(self.params,r))
        for args in ({"a":dict(self.a,budget=7)}, {"remaining":{"蓝毒":1}}, {"missed":{"a":1}}, {"shared_refreshes":4}):
            self.assertFalse(matches(self.params,self.calc(**args)))
        self.assertIn("甲刷3排",note([("plan_joint_shops",r)],self.params))
        tables = build_components("plan_joint_shops",r)
        self.assertIn("共用",tables[0]["title"])
        self.assertIn("甲3乙2",str(tables[0]["rows"]))
        self.assertEqual(len(tables[1]["rows"]),4)
        self.assertEqual(len(tables[2]["rows"]),4)

    def test_every_slot_of_tiny_shops(self):
        from collections import Counter
        from functools import lru_cache
        from stronghold.joint_relay import _solve
        stock = "XXYZ"
        prices = dict(X=2, Y=1, Z=1)

        for targets, budgets, free, slots in product(
                (("XY", "XZ"), ("X", "XZ"), ("Z", "Z")), ((3,4), (3,3)), ((0,0), (1,0)), ((1,2), (2,2))):
            @lru_cache(None)
            def visit(pool, missing, money, vouchers, room, quotas):
                if not missing:
                    return Fraction(1)
                if room < len(missing):
                    return Fraction(0)
                best = Fraction(0)
                for i in missing:
                    if not quotas[i] or not (vouchers[i] or money[i]):
                        continue
                    m, f, q = list(money), list(vouchers), list(quotas)
                    if f[i]:
                        f[i] -= 1
                    else:
                        m[i] -= 1
                    q[i] -= 1
                    def later(bank, need):
                        return visit(bank, need, tuple(m), tuple(f), room-1, tuple(q))
                    total = Fraction(0)
                    for row in product(pool, repeat=slots[i]):
                        seen = {n for n in row if n in targets[i] and prices[n] <= m[i]}
                        if seen:
                            total += max(later(pool.replace(n,"",1), tuple(k for k in missing if k != i)) for n in seen)
                        else:
                            total += later(pool, missing)
                    best = max(best, total / len(pool)**slots[i])
                return best

            def buyer(i):
                weights = Counter()
                for n in targets[i]:
                    weights[prices[n]] += stock.count(n)
                w = Window(len(stock), weights, slots[i], 1, free[i])
                return Buyer(1, budgets[i], w, {n:dict(tier=1, price=prices[n], copies=stock.count(n)) for n in targets[i]})
            for cap in (2,3,4):
                with self.subTest(targets=targets, budgets=budgets, free=free, slots=slots, cap=cap):
                    s = _solve((buyer(0), buyer(1)), cap)[0]
                    def expected(quota):
                        return float(visit(stock, (0,1), budgets, free, cap, quota))
                    self.assertAlmostEqual(s["both_buy"], expected((cap,cap)), places=13)
                    for row in s["fixed"]["allocations"]:
                        self.assertAlmostEqual(row["both_buy"], expected((row["a"],row["b"])), places=13)
