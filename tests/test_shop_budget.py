from collections import Counter
from itertools import product
from math import nextafter
import unittest

from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope, decode
from stronghold.lineup_search import plan_lineup
from stronghold.report_components import build_components
from stronghold.shop_budget import Window, plan_shop_budget
from stronghold.shop_probability import calculate_shop_odds
from stronghold.store import KnowledgeStore


TEAM = ["角峰", "锏", "耶拉", "灵知", "野鬃", "魔王"]
ALTERNATIVES = ["凛御银灰", "初雪", "哈洛德", "圣聆初雪", "极光", "雪猎"]


def solve(**kwargs):
    return plan_shop_budget(**dict(dict(alternatives=ALTERNATIVES, level=6, ban_code="MATK", budget=10), **kwargs))


class ShopBudget(unittest.TestCase):
    def test_actual_board_and_affordable_price_windows(self):
        taken = dict.fromkeys(TEAM, 1)
        with match_scope("MATK"):
            choices = plan_lineup(owned=TEAM, slots=1, targets={"谢拉格": 6, "卡西米尔": 3})["last_card_choices"]
            answer = run_local_tool("plan_shop_budget", dict(level=6, budget=10, alternatives=choices, taken=taken))
        self.assertCountEqual(choices, ALTERNATIVES)
        self.assertEqual((answer["eligible_copies"], answer["target_copies"]), (2142, 160))
        current = answer["current"]
        expected = 1-(1982/2142)**30 * (2014/2142)**5
        self.assertAlmostEqual(current["buy_probability"], expected)
        self.assertAlmostEqual(current["see_if_spend_all"], 1-(1982/2142)**50)
        self.assertEqual([(p["first"], p["last"], p["highest_price"]) for p in current["phases"]], [(1,6,4), (7,7,3)])
        self.assertEqual(answer["threshold"]["budget"], 8)
        self.assertLess(answer["threshold"]["previous_probability"], .8)
        self.assertGreater(answer["threshold"]["probability"], .8)
        rival = solve(taken=dict(taken, 初雪=2))
        self.assertEqual((rival["eligible_copies"], rival["target_copies"]), (2140, 158))
        self.assertAlmostEqual(rival["current"]["buy_probability"], 1-(1982/2140)**30 * (2014/2140)**5)
        table, = build_components("plan_shop_budget", answer)
        self.assertEqual([row[0] for row in table["rows"]], ["7","8","10"])
        self.assertIn("92.84%", str(table))
        self.assertIn("第 7 排起只买得起", table["note"])

    def test_quoted_price_follows_budget_threshold_and_report(self):
        params = dict(level=4, alternatives=["初雪"], free_refreshes=2, budget=8)
        original = solve(**params)
        quoted = solve(**params, purchase_prices={"初雪": 5})
        self.assertEqual(quoted["alternatives"]["初雪"]["base_price"], 3)
        self.assertEqual(quoted["threshold"]["budget"], original["threshold"]["budget"] + 2)
        self.assertEqual(quoted["current"]["useful_rows"], 5)
        self.assertAlmostEqual(quoted["current"]["buy_probability"], 1 - (1-original["next_row_seen"])**5)
        self.assertEqual(quoted["next_row_seen"], original["next_row_seen"])
        table, = build_components("plan_shop_budget", quoted)
        self.assertIn("初雪 5 块", table["note"])
        for bad in ({"初雪": -1}, {"初雪": True}, {"初雪": 61}, {"角峰": 3}, [3]):
            with self.assertRaises(ValueError):
                solve(**params, purchase_prices=bad)

    def test_zero_price_threshold_at_zero_cash_or_after_paid_refreshes(self):
        params = dict(alternatives=["初雪"], purchase_prices={"初雪": 0}, budget=0)
        paid = solve(**params)
        self.assertGreater(paid["threshold"]["budget"], 0)
        self.assertEqual(paid["current"]["buy_probability"], 0)
        free = solve(**params, free_refreshes=paid["threshold"]["budget"])
        self.assertEqual(free["threshold"]["budget"], 0)
        self.assertTrue(free["current"]["meets_goal"])
        table, = build_components("plan_shop_budget", free)
        self.assertEqual([row[0] for row in table["rows"]], ["0"])

    def test_three_prices_and_repeated_slots_by_exhaustive_draws(self):
        # Three targets plus one unrelated piece. Exhaust every ordered two-slot
        # row including duplicate names, stop at the first affordable purchase.
        window = Window(4, Counter({2: 1, 3: 1, 4: 1}), 2, 1, 1)
        for funds in range(1, 6):
            rows = max(0, 1+funds-2)
            outcomes = list(product([2, 3, 4, 100], repeat=2*rows))
            hits = sum(any(min(seq[2*i:2*i+2]) <= funds-i for i in range(rows)) for seq in outcomes)
            self.assertAlmostEqual(window.chance(funds), hits / len(outcomes))
        self.assertTrue(window.reaches(2, .4375))
        self.assertFalse(window.reaches(2, nextafter(.4375, 1)))
        self.assertEqual(window.threshold(.4375)["budget"], 2)
        self.assertEqual(window.threshold(nextafter(.4375, 1))["budget"], 3)

    def test_one_target_agrees_with_existing_shop_draw(self):
        actual = solve(alternatives=["初雪"], taken={"初雪": 2})
        legacy = calculate_shop_odds(KnowledgeStore(), operator="初雪", level=6, rows=7, taken_copies=2,
                                     banned_covenants=list(decode("MATK").names))
        self.assertAlmostEqual(actual["next_row_seen"], legacy["next_row"])
        self.assertAlmostEqual(actual["current"]["buy_probability"], legacy["rows_only"])

    def test_no_funds_or_free_rolls_and_equal_budget_rows(self):
        base = dict(alternatives=["初雪", "哈洛德"])
        r = solve(**base)
        self.assertEqual(r["threshold"]["budget"], 14)
        self.assertFalse(r["current"]["meets_goal"])
        self.assertEqual(solve(**base, budget=3)["current"]["buy_probability"], 0)
        free = solve(**base, budget=3, free_refreshes=11)
        self.assertAlmostEqual(free["current"]["buy_probability"], r["threshold"]["probability"])
        self.assertEqual((free["threshold"]["budget"], free["threshold"]["paid_refreshes"]), (3,0))
        self.assertEqual(len(build_components("plan_shop_budget", free)[0]["rows"]), 2)
        no_money = solve(**base, budget=0, free_refreshes=4)
        self.assertGreater(no_money["current"]["see_if_spend_all"], 0)
        self.assertEqual(no_money["current"]["buy_probability"], 0)
        self.assertNotIn("current", solve(budget=None))

    def test_unavailable_depleted_and_personal_stock(self):
        r = solve(level=4, alternatives=["酒神", "魔王", "初雪"], taken={"初雪": 37})
        self.assertIsNone(r["threshold"])
        self.assertEqual(r["current"]["buy_probability"], 0)
        self.assertEqual([r["alternatives"][name]["reason"] for name in ("酒神","魔王","初雪")],
                         ["本局出池","6阶，超过4本","库存已空"])
        base = solve(level=5)
        personal = solve(level=5, alternatives=["重岳"], picks=[dict(name="重岳")], taken={"重岳": 2})
        self.assertEqual(personal["target_copies"], 14)
        self.assertEqual(personal["eligible_copies"], base["eligible_copies"] + 14)
        self.assertEqual(solve(level=4, picks=[dict(name="重岳")])["eligible_copies"], solve(level=4)["eligible_copies"])

    def test_mixed_levels_and_exact_certainty(self):
        self.assertIsNone(solve(confidence=1, budget=10000)["threshold"])
        self.assertFalse(solve(confidence=1, budget=10000)["current"]["meets_goal"])
        only_targets = Window(3, Counter({2: 1, 4: 2}), 2, 1, 0)
        self.assertEqual(only_targets.threshold(1)["budget"], 5)
        self.assertTrue(only_targets.spend(5, 1)["meets_goal"])
        self.assertIsNone(Window(0, Counter(), 3, 1, 0).threshold(.9))
        self.assertEqual(Window(0, Counter(), 3, 1, 0).chance(10), 0)

    _cash = ("GCSF，四本只找空弦，其他人没动过库存。手上7块要留下1块，"
             "空弦按4块买，眼前没有，另外能免费手刷两次。普通手刷1块。买到的概率和分母是多少？")
    _changed = "改一下，别人先买走9份空弦，其他库存没动。钱、免费次数和报价都不变，按剩下的重算。"

    def test_fixed_reserve_buy_and_threshold(self):
        from stronghold.shop_budget import TOOL
        self.assertIn("reserve",TOOL["parameters"]["properties"])
        for taken in (0,9):
            args = dict(ban_code="GCSF",level=4,alternatives=["空弦"],purchase_prices={"空弦":4},
                        free_refreshes=2,taken={"空弦":taken})
            net = solve(**args,budget=6)
            result = solve(**args,budget=7,reserve=1)
            self.assertEqual(result["current"],net["current"])
            self.assertEqual(result["wallet"],dict(cash=7,reserve=1,available=6))
            self.assertEqual(result["threshold"]["cash_required"],net["threshold"]["budget"]+1)
            self.assertAlmostEqual(result["current"]["buy_probability"],1-(1624/(1660-taken))**20)
            self.assertEqual(result["current"]["useful_rows"],4)
            self.assertGreater(result["current"]["see_if_spend_all"],result["current"]["buy_probability"])
        for n in (-1, True, 7.0, 8):
            with self.assertRaises(ValueError):
                solve(budget=7,reserve=n)
        zero = solve(budget=3,reserve=3,free_refreshes=1,purchase_prices=dict.fromkeys(ALTERNATIVES,0))
        self.assertEqual(zero["current"]["useful_rows"],1)
        priority = solve(budget=7,reserve=2,preferred=["初雪"],free_refreshes=1)
        self.assertEqual(priority["priority"],solve(budget=5,preferred=["初雪"],free_refreshes=1)["priority"])

    def test_fixed_reserve_shop_input_keeps_coupons_out_of_rows(self):
        from stronghold.shop_probability import shop_followup_context
        for q,previous in ((self._cash,[]),(self._changed,[self._cash])):
            conditions = shop_followup_context(q,previous,{"空弦"})
            self.assertIsNone(conditions["rows"])
        self.assertEqual(conditions["taken_copies"],9)
        self.assertEqual(shop_followup_context("四本空弦看六排，手上有两次免费刷新。",[],{"空弦"})["rows"],{6})

    def test_fixed_reserve_missing_fields_and_counterfactuals(self):
        import json
        from stronghold import shop_funds as funds
        self.assertTrue(funds.follows(self._changed,[self._cash]))
        c = funds.read(self._changed,[self._cash])
        wanted = dict(level=4,ban_code="GCSF",alternatives=["空弦"],budget=7,reserve=1,free_refreshes=2,
                      purchase_prices={"空弦":4},taken={"空弦":9})
        raw = json.dumps(dict(level=4,alternatives=["空弦"]))
        self.assertEqual(json.loads(funds.bind(raw,c)),wanted)
        for kw in ({},{"budget":6,"reserve":0}):
            result = plan_shop_budget(**{**wanted,**kw})
            self.assertFalse(funds.inspect(c,[("plan_shop_budget",result)]))
        self.assertNotIn("reserve",json.loads(funds.bind(json.dumps(dict(level=4,alternatives=["空弦"],budget=6)),c)))
        for kw in (dict(taken={}),dict(budget=7,reserve=0),dict(purchase_prices={}),dict(free_refreshes=1),
                   dict(level=5),dict(taken={"空弦":10}),dict(budget=6,reserve=1)):
            args = {**wanted,**kw}
            self.assertEqual(json.loads(funds.bind(json.dumps(args),c)),args)
            different = plan_shop_budget(**args)
            self.assertTrue(funds.inspect(c,[("plan_shop_budget",different)]))
            self.assertTrue(funds.report(c,different)["_condition_comparison"])
        for q in ("新的一局，别人先买走9份空弦。","换成初雪呢？","那升五本再刷呢？","下轮能锁住吗？",
                  "改算她的攻击力。","分两次买齐两张。","别人买走9份还是10份空弦？"):
            self.assertFalse(funds.read(q,[self._cash]),q)

    def test_fixed_reserve_revise_cash_and_named_stock(self):
        from stronghold import shop_funds as funds
        import json
        changes = ["队友拿走两张蓝毒，其他不变。","手上改为八块，留两块。","报价改成三块。","现在只剩一次免费刷新。"]
        c = funds.read(changes[-1],[self._cash,*changes[:-1]])
        args = json.loads(funds.bind(json.dumps(dict(level=4,alternatives=["空弦"])),c))
        self.assertEqual((args["budget"],args["reserve"],args["free_refreshes"]),(8,2,1))
        self.assertEqual((args["taken"],args["purchase_prices"]),({"蓝毒":2},{"空弦":3}))
        result = plan_shop_budget(**args)
        self.assertEqual((result["eligible_copies"],result["target_copies"]),(1658,36))
        self.assertEqual(result["current"]["useful_rows"],4)
        c = funds.read("不用留钱了，也没有免费刷新。",[self._cash,self._changed])
        args = json.loads(funds.bind(json.dumps(dict(level=4,alternatives=["空弦"])),c))
        self.assertEqual((args.get("reserve",0),args.get("free_refreshes",0),args["taken"]),(0,0,{"空弦":9}))

    def test_fixed_reserve_visible_budget_and_advice(self):
        from stronghold import shop_funds as funds
        from stronghold.report_layout import capture_report,compose_report,record_components,text_report
        for changes in ([],[self._changed]):
            q = [self._cash,*changes]
            c = funds.read(q[-1],q[:-1])
            args = dict(ban_code="GCSF",level=4,alternatives=["空弦"],purchase_prices={"空弦":4},
                        free_refreshes=2,budget=6)
            if changes:
                args["taken"]={"空弦":9}
            correct = plan_shop_budget(**args)
            wrong = plan_shop_budget(**dict(args,budget=7))
            reports = [("plan_shop_budget",correct),("plan_shop_budget",wrong)]
            self.assertFalse(funds.inspect(c,reports))
            self.assertIn("可花6块",funds.note(c,reports))
            self.assertIn("买到",funds.review(c,reports,"买到空弦的概率是42.20%。"))
            self.assertFalse(funds.review(c,reports,"这局按当前可用的钱算。"))
            with capture_report(True) as rep:
                record_components("plan_shop_budget",funds.report(c,correct))
                text = text_report(rep,"")
                self.assertEqual(len(compose_report(rep,"","",[])[2]),1)
            for word in ("35.50%" if not changes else "28.09%","留1块","20格","27/1651" if changes else "36/1660","免费2排","付费2排"):
                self.assertIn(word,text)
            self.assertNotIn("80.00%",text)

    def test_fixed_reserve_revised_clauses_replace_only_changed_values(self):
        from stronghold import shop_funds as funds
        import json
        before=[self._cash,self._changed]
        for text,patch in [
            ("不留了，再算一次。",{"reserve":0}),
            ("现在只有五块，其他不变。",{"budget":5}),
            ("免刷没了，其他不变。",{"free_refreshes":0}),
            ("如果有3次免费，其他不变。",{"free_refreshes":3}),
            ("其他不变，空弦现在6块钱一张。",{"price":6}),
            ("库存改成还剩9份空弦，其他一样。",{"taken":{"空弦":27}}),
            ("队友又拿走三张空弦，重新算。",{"taken":{"空弦":12}}),
            ("库存恢复满池，其他不变。",{"taken":{}}),
        ]:
            c=funds.read(text,before)
            self.assertEqual(c,{**funds.read(self._changed,before[:1]),**patch},text)
        for q in ("普通手刷改成2块，重算。","改一下，手里钱全花掉只刷不买。","剩下的库存还有90份，不变。",
                  "别人买走3张别的牌，其他不变。","换成MATK重算。","改一下，改为算两张升精。"):
            self.assertFalse(funds.read(q,before),q)
        c = funds.read("至少七成把握要多少钱，其他条件不变？",before)
        args = json.loads(funds.bind(json.dumps(dict(level=4,alternatives=["空弦"])),c))
        self.assertEqual(args["confidence"],.7)
        self.assertFalse(funds.matches(c,plan_shop_budget(**{**args,"confidence":.8})))
        result = plan_shop_budget(**args)
        self.assertTrue(funds.matches(c,result))
        table, = build_components("plan_shop_budget",funds.report(c,result))
        self.assertIn("70.00%",table["title"])
        self.assertIn("手上至少要有",table["note"])

    def test_fixed_reserve_code_and_wallet_scope(self):
        from stronghold import shop_funds as funds
        q = self._cash.removeprefix("GCSF，")
        self.assertFalse(funds.read(q))
        with match_scope("GCSF"):
            self.assertEqual(funds.read(q)["ban_code"],"GCSF")
        with match_scope("MATK"):
            self.assertFalse(funds.read(self._cash))
        for text in ("这局只能刷三次。","他其实在眼前，这排就有。","只要看到，不用买。","另问，初雪怎么刷？"):
            self.assertFalse(funds.read(text,[self._cash]),text)
        for q in ("四本手上7块，手动刷新三次，不含免费排。","四本有7块，手动刷新三次，算上免费排。"):
            from stronghold.shop_history import planned_rows
            self.assertEqual(planned_rows(q),{3} if "不含" in q else {4})

    def test_fixed_reserve_do_not_charge_the_purchase_twice(self):
        from stronghold import shop_funds as funds
        for part,alternative in [
            ("要留下1块","留4块买空弦"),("要留下1块","先留4块当买价"),
            ("要留下1块","还要付3块再留1块"),("要留下1块","需要留一到两块"),
            ("眼前没有","当前排就有空弦"),("眼前没有","现在有1张空弦在店里"),
            ("按4块买","按3块或4块买"),("手刷两次","手刷一次或两次"),
            ("只找空弦","找空弦或蓝毒"),("眼前没有","刚刚已经看到了她"),
        ]:
            self.assertFalse(funds.read(self._cash.replace(part,alternative)),alternative)
        for q in ("还有两次免费刷新，但要多付2块。","其他条件不变，已经刷到空弦了。","别沿用上一局，重算。"):
            self.assertFalse(funds.read(q,[self._cash]),q)
        self.assertTrue(funds.read(self._cash))
        self.assertTrue(funds.read(self._cash.replace("要留下1块","要留1块吃利息")))

    def test_invalid_inputs_and_conflicting_match(self):
        for case in (dict(budget=True), dict(level=0), dict(alternatives=[]), dict(alternatives=["初雪","初雪"]),
                     dict(taken={"初雪":-1}), dict(taken={"酒神":1}), dict(taken={"初雪":True}),
                     dict(confidence=0), dict(confidence=float("nan")), dict(free_refreshes=-1), dict(ban_code=None)):
            with self.subTest(case=case), self.assertRaises(ValueError):
                solve(**case)
        with match_scope("GCSF"), self.assertRaisesRegex(ValueError, "冲突"):
            solve()
