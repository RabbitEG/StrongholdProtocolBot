"""The current row is observed and a subsequent row may contain both kinds."""
from collections import Counter
from fractions import Fraction
from itertools import product
from math import nextafter
import json
import unittest

from stronghold import methods
from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.ban_questions import shop_acquisition_request
from stronghold.operator_aliases import OperatorAliases
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.shop_budget import NAME, Window, _priority, plan_shop_budget


CHOICES = ["初雪", "凛御银灰", "哈洛德", "圣聆初雪", "极光", "雪猎"]


def solve(**changes):
    return plan_shop_budget(**{**dict(alternatives=CHOICES, preferred=["初雪"], ban_code="MATK",
                                     level=6, budget=10, offers=["哈洛德"]), **changes})


class ShopPriority(unittest.TestCase):
    def test_switch_before_the_chance_of_filling_the_slot_falls_below_goal(self):
        with match_scope("MATK"):
            answer = run_local_tool(NAME, dict(level=6, budget=10, alternatives=CHOICES,
                                               preferred=["初雪"], offers=["哈洛德"]))
        self.assertEqual(answer, solve())
        json.dumps(answer, allow_nan=False)
        p = answer["priority"]
        self.assertEqual((p["action"], p["backup_now"]), ("继续刷", ["哈洛德"]))
        rec = p["recommended"]
        self.assertEqual((rec["only_first"],rec["accept_from"]), (3,4))
        self.assertEqual(p["limit"],rec)
        self.assertEqual(p["one_more"]["only_first"],4)
        self.assertTrue(rec["meets_goal"])
        self.assertFalse(p["one_more"]["meets_goal"])
        self.assertAlmostEqual(rec["preferred"],.3782290690395887)
        self.assertAlmostEqual(rec["backup"],.4430351261822815)
        self.assertAlmostEqual(rec["bought"],1-(2112/2148)**15*(1988/2148)**15*(2020/2148)**5)
        self.assertAlmostEqual(p["one_more"]["bought"],.75812041)
        self.assertAlmostEqual(p["immediate"]["bought"],answer["current"]["buy_probability"])
        self.assertAlmostEqual(p["exclusive"]["preferred"],1-(2112/2148)**35)
        self.assertEqual(p["exclusive"]["backup"],0)
        table, old = build_components(NAME,answer)
        self.assertEqual(len(table["rows"]),4)
        self.assertIn("82.13%",str(table))
        self.assertIn("75.81%",str(table))
        self.assertIn("第 4 排起",table["note"])
        self.assertIn("92.79%",str(old))

    def test_fixed_prices_apply_to_favourites_offers_and_the_same_report(self):
        for fav, backup, copies, action in [(0,5,36,"达不到目标"),(4,0,28,"买替补")]:
            amount = {"初雪":fav, "哈洛德":backup}
            result = solve(budget=2,free_refreshes=1,alternatives=list(amount),purchase_prices=amount)
            self.assertEqual(result["priority"]["action"],action)
            current = result["priority"]["immediate"]["bought"]
            self.assertAlmostEqual(current,float(1-Fraction(2148-copies,2148)**15))
            self.assertAlmostEqual(current,result["current"]["buy_probability"])
            self.assertIn(f"初雪 {fav} 块、哈洛德 {backup} 块",build_components(NAME,result)[1]["note"])

    def test_known_row_costs_no_refresh_and_is_not_another_random_row(self):
        fixed = solve(budget=7)["priority"]
        self.assertEqual(fixed["action"],"买替补")
        self.assertIsNone(fixed["recommended"])
        self.assertIsNone(fixed["one_more"])
        self.assertAlmostEqual(fixed["immediate"]["bought"],1-(1988/2148)**15*(2020/2148)**5)
        self.assertEqual(solve(budget=7,offers=[])["priority"]["action"],"达不到目标")
        p = solve(budget=3,offers=["初雪","哈洛德"])["priority"]
        self.assertEqual(p["action"],"买首选")
        self.assertEqual(p["immediate"]["bought"],0)
        self.assertEqual(p["last_useful"],0)
        self.assertEqual(solve(budget=2,offers=["初雪"])["priority"]["action"],"达不到目标")
        self.assertEqual(solve(offers=["初雪"])["priority"]["recommended"], solve()["priority"]["recommended"])

    def test_last_purchase_window_never_throw_away_a_free_fallback(self):
        for preferred, end in [(["初雪"],7),(["凛御银灰","圣聆初雪"],6)]:
            p = solve(preferred=preferred,confidence=.1)["priority"]
            self.assertEqual((p["last_preferred"],p["last_useful"]), (end,7))
            self.assertEqual(p["limit"]["only_first"],7)
            self.assertIsNone(p["one_more"])
            self.assertEqual(p["recommended"]["accept_from"],end)
            self.assertAlmostEqual(p["recommended"]["preferred"],p["exclusive"]["preferred"])
            self.assertGreater(p["recommended"]["bought"],p["exclusive"]["bought"])

    def test_out_of_stock_or_blocked_favourite_does_not_delay_backup(self):
        for changes in (dict(taken={"初雪":36}), dict(preferred=["酒神"], alternatives=["酒神","哈洛德"]),
                        dict(preferred=["魔王"], alternatives=["魔王","哈洛德"],level=4)):
            p = solve(**changes,confidence=.01)["priority"]
            self.assertEqual(p["action"],"买替补")
            self.assertEqual(p["last_preferred"],0)
            self.assertEqual(p["recommended"]["only_first"],0)
            self.assertEqual(p["immediate"]["preferred"],0)
        r = solve(taken={n:100 for n in CHOICES},offers=[])
        self.assertEqual(r["priority"]["immediate"]["miss"],1)
        self.assertIsNone(r["priority"]["limit"])
        self.assertIn("到不了",str(build_components(NAME,r)))

    def test_no_fake_certainty_or_exhaustion_of_large_budgets(self):
        p = solve(confidence=1,budget=1000000,free_refreshes=10000)["priority"]
        self.assertFalse(p["immediate"]["certain"])
        self.assertFalse(p["exclusive"]["meets_goal"])
        self.assertIsNone(p["limit"])
        self.assertEqual(p["action"],"买替补")
        self.assertEqual(p["last_useful"],1009997)
        self.assertIn("miss",p["exclusive"]["possible"])
        table = build_components(NAME,solve(confidence=1,budget=1000000,free_refreshes=10000))[0]
        self.assertIn("<0.01%",str(table))
        self.assertIn(">99.99%",str(table))

    def test_preference_must_be_a_nonempty_proper_subset(self):
        for change in (dict(preferred=[]),dict(preferred=CHOICES),dict(preferred=["魔王"]),
                       dict(preferred=["初雪","初雪"]),dict(budget=None),dict(offers=["魔王"]),
                       dict(offers=["哈洛德","哈洛德"]),dict(offers=CHOICES),dict(offers=["哈洛德"],preferred=None),
                       dict(offers=["初雪"],taken={"初雪":36}),dict(offers="初雪"),dict(confidence=True)):
            with self.subTest(change=change),self.assertRaises(ValueError):
                solve(**change)

    def test_exact_threshold_and_free_refresh_before_paid_row(self):
        w = Window(4, Counter({1:2}), 1, 1, 1)
        details = {n:dict(price=1,copies=1) for n in ("X","Y")}
        def switch(goal):
            return _priority(w,2,details,["X"],[],goal)
        # X only first, then X or Y. Missing both has chance 3/4 * 1/2.
        self.assertEqual(switch(.625)["limit"]["only_first"],1)
        self.assertEqual(switch(nextafter(.625,1))["limit"]["only_first"],0)
        self.assertIsNone(switch(nextafter(.75,1))["limit"])
        certain = _priority(Window(2,Counter({1:2}),1,1,1),2,details,["X"],[],1)
        self.assertTrue(certain["recommended"]["certain"])
        self.assertEqual(certain["limit"]["only_first"],1)

    def test_exhaustive_slot_sequences_repeat_prices_and_mixed_rows(self):
        # Enumerate independent slots including the same name twice in one reveal.
        items = ["A","B","C","other"]
        costs = {"A":3,"B":2,"C":3}
        w = Window(4,Counter(costs.values()),2,1,1)
        details = {name:dict(price=price,copies=1) for name,price in costs.items()}
        for preferred in (["A"],["B"],["A","B"]):
            tally = [Counter() for _ in range(4)]
            for sequence in product(items,repeat=6):
                rows = [set(sequence[2*i:2*i+2]) for i in range(3)]
                for k,counts in enumerate(tally):
                    for i,row in enumerate(rows):
                        usable = [n for n in row if costs.get(n,99) <= 4-i]
                        if any(n in preferred for n in usable):
                            counts["preferred"]+=1
                            break
                        if i>=k and usable:
                            counts["backup"]+=1
                            break
                    else:
                        counts["miss"]+=1
            for threshold in (.25,.5,.75,.9,.95,.99,1):
                p = _priority(w,4,details,preferred,[],threshold)
                legal = [k for k,z in enumerate(tally) if 1-Fraction(z["miss"],4**6)>=Fraction(str(threshold))]
                self.assertEqual(p["limit"] and p["limit"]["only_first"], max(legal,default=None))
                for label in ("immediate","exclusive","recommended","limit","one_more"):
                    outcome = p[label]
                    if outcome is None:
                        continue
                    for bucket in ("preferred","backup","miss"):
                        self.assertAlmostEqual(outcome[bucket],tally[outcome["only_first"]][bucket]/4**6)

    def test_single_target_shortcut_does_not_hide_preference(self):
        aliases = OperatorAliases(CHOICES)
        for q in ("六本买到初雪的概率多少，首选初雪，哈洛德也行，何时收替补？",
                  "六本刷到初雪的概率，拿不到就凑合用哈洛德，几排开始收替补？",
                  "六本刷5次买到初雪的概率？首选初雪，备选极光。"):
            self.assertIsNone(shop_acquisition_request(q,aliases))
        self.assertEqual(shop_acquisition_request("六本刷5次买到初雪的概率？",aliases).operator,"初雪")

    def test_help_method_and_ordinary_budget_are_separate(self):
        simple = solve(preferred=None,offers=None)
        self.assertNotIn("priority",simple)
        self.assertEqual(len(build_components(NAME,simple)),1)
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("第几排开始收替补",help_text(scheme,topic="ask"))
        cards = methods.recommend("首选初雪，第几排开始收替补",dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ"),{NAME})
        self.assertEqual([c.tool for c in cards],[NAME])
        self.assertIn("preferred",cards[0].guide)

    _limited = ("MATK六本，手上7块，场上角峰、锏、耶拉、灵知、野鬃、魔王各占一份。"
                "首选初雪，哈洛德、凛御银灰、圣聆初雪、极光、雪猎也能接受。"
                "这排有哈洛德，想保六成买到其中一人，最多还能手刷两次。拿下还是继续刷？")

    @staticmethod
    def _shop(**kw):
        return solve(**dict(dict(taken=dict.fromkeys(("角峰","锏","耶拉","灵知","野鬃","魔王"),1),
                                budget=7,confidence=.6,max_refreshes=2),**kw))

    def test_cap_can_make_it_impossible_to_pass_by_adding_cash(self):
        for n,action,k in [(2,"买替补",None),(3,"继续刷",0),(4,"继续刷",1)]:
            p = self._shop(max_refreshes=n)
            cur,b,pre = p["current"],p["refresh_bounds"],p["priority"]
            self.assertEqual((pre["action"],pre["recommended"] and pre["recommended"]["only_first"]),(action,k))
            self.assertEqual((b["minimum_rows"],b["budget_at_minimum"],b["rows_on_budget"]),(3,6,3))
            self.assertEqual(p["threshold"] and p["threshold"]["budget"],6 if n>=3 else None)
            self.assertAlmostEqual(b["ceiling"],1-(1982/2142)**(5*n))
            self.assertAlmostEqual(cur["buy_probability"],1-(1982/2142)**(5*min(n,3))*(2014/2142)**(5*max(0,n-3)))
            self.assertEqual(cur["useful_rows"],n)
            self.assertEqual(cur["rows_if_spend_all"],n)
            self.assertEqual(cur["meets_goal"],n>=3)
        self.assertIsNone(self._shop(budget=1000000,free_refreshes=10000)["threshold"])

    def test_change_one_resource_or_the_other(self):
        rich = self._shop()["refresh_bounds"]
        poor = self._shop(budget=5,max_refreshes=3)["refresh_bounds"]
        self.assertAlmostEqual(rich["one_more_roll"],1-(1982/2142)**15)
        self.assertAlmostEqual(poor["one_more_roll"],1-(1982*2014/2142**2)**5)
        self.assertIsNone(poor["rows_on_budget"])
        for key in ("one_more_cash","one_more_free"):
            self.assertAlmostEqual(poor[key],1-((1982/2142)**2*2014/2142)**5)
            self.assertAlmostEqual(rich[key],1-(1982/2142)**10)
        self.assertAlmostEqual(self._shop(budget=8,reserve=1)["current"]["buy_probability"],rich["ceiling"])

    def test_cap_zero_preserves_the_known_row(self):
        for live,now in [(["哈洛德"],"买替补"),(["初雪"],"买首选"),([],"达不到目标")]:
            p = self._shop(max_refreshes=0,free_refreshes=10,offers=live)
            self.assertEqual(p["priority"]["action"],now)
            self.assertEqual(p["next_row_seen"],0)
            self.assertEqual(p["current"]["buy_probability"],0)
            self.assertEqual(p["current"]["see_if_spend_all"],0)
            self.assertIsNone(p["threshold"])
            self.assertIn("不能再手刷",str(build_components(NAME,p)))
        p = self._shop(free_refreshes=9)
        self.assertEqual(p["current"]["useful_rows"],2)
        self.assertEqual(build_components(NAME,p)[1]["rows"][0][3],"2")

    def test_limited_threshold_without_initial_wallet(self):
        for n in (2,3):
            p = self._shop(max_refreshes=n,budget=None,preferred=None,offers=None,reserve=1)
            self.assertNotIn("rows_on_budget",p["refresh_bounds"])
            table, = build_components(NAME,p)
            self.assertEqual(len(table["rows"]),n-1)
            if n==3:
                self.assertEqual(p["threshold"]["cash_required"],7)
                self.assertIn("至少要有7块",table["note"])
            else:
                self.assertIn("53.99%",str(table))
                self.assertIn("至少要有3次",table["note"])

    def test_exact_limit_when_affordability_changes_or_the_pool_is_certain(self):
        for vouchers in (0,3):
            w = Window(4,Counter({0:3,4:1}),1,1,vouchers,1)
            self.assertEqual(w.threshold(.75)["budget"],int(not vouchers))
            for goal in (nextafter(.75,1),1):
                self.assertEqual(w.threshold(goal)["budget"],4+int(not vouchers))
                self.assertEqual(w.threshold(goal)["paid_refreshes"],int(not vouchers))
        w = Window(4,Counter({1:4}),1,1,1,0)
        self.assertIsNone(w.threshold(1))
        self.assertEqual(w.refresh_bounds(5,1)["ceiling"],0)
        self.assertEqual(w.refresh_bounds(5,1)["rows_on_budget"],1)
        self.assertEqual(w.refresh_bounds(5,1)["one_more_roll"],1)
        mixed = Window(4,Counter({1:2}),1,1,2,2)
        self.assertEqual(mixed.minimum_rows(.75),2)
        self.assertEqual(mixed.minimum_rows(nextafter(.75,1)),3)
        self.assertIsNone(mixed.threshold(nextafter(.75,1)))
        self.assertIsNone(mixed.minimum_rows(1))

    def test_limit_validation_and_guarantee(self):
        for bad in (-1,True,False,1.0,1000001,"2"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self._shop(max_refreshes=bad)
        p = self._shop(max_refreshes=1000000,confidence=1,budget=1000000)
        self.assertIsNone(p["refresh_bounds"]["minimum_rows"])
        self.assertFalse(p["current"]["meets_goal"])
        self.assertIn(">99.99%",str(build_components(NAME,p)))
        empty = self._shop(taken=dict.fromkeys(CHOICES,100),offers=[])
        self.assertEqual(empty["refresh_bounds"]["ceiling"],0)
        self.assertIn("没有可刷到的目标",str(build_components(NAME,empty)))

    def test_limit_follows_cash_stock_and_voucher_updates(self):
        from stronghold import shop_funds as f
        for seq,cap,free,keep,action in [
                ([],2,0,0,"买替补"),(["那上限加一次呢？"],3,0,0,"继续刷"),
                (["手刷上限改成3次。","预留两块。"],3,0,2,"买替补"),
                (["改成3次免刷。","这轮不能再手刷了。"],0,3,0,"买替补"),
                (["手刷不限次数，其他不变。"],None,0,0,"继续刷"),
                (["这排出了初雪和哈洛德。"],2,0,0,"买首选")]:
            turns = [self._limited,*seq]
            ctx = f.read(turns[-1],turns[:-1])
            if seq:
                self.assertTrue(f.follows(turns[-1],turns[:-1]),turns[-1])
            args = json.loads(f.bind(json.dumps(dict(alternatives=CHOICES)),ctx))
            self.assertEqual((args.get("max_refreshes"),args.get("free_refreshes",0),args.get("reserve",0)),(cap,free,keep))
            p = run_local_tool(NAME,args)
            self.assertEqual(p["eligible_copies"],2142)
            self.assertEqual(p["priority"]["action"],action)
            self.assertTrue(f.matches(ctx,p))
            tables = build_components(NAME,f.report(ctx,p))
            self.assertEqual(len(tables),2)
            self.assertNotIn("对照 ·",str(tables))
            if action=="买替补":
                self.assertIn("现在拿哈洛德",tables[0]["title"])

    def test_cap_keeps_other_tool_probes_separate(self):
        from stronghold import shop_funds as f
        ctx = f.read("队友又拿走三份初雪，其他不变。",[self._limited])
        self.assertEqual(ctx["taken"]["初雪"],3)
        for change in [dict(max_refreshes=4),dict(offers=[]),dict(taken={}),dict(preferred=["哈洛德"])]:
            a = json.loads(f.bind(json.dumps(dict(alternatives=CHOICES,**change)),ctx))
            p = run_local_tool(NAME,a)
            self.assertFalse(f.matches(ctx,p))
            self.assertTrue(all(t["title"].startswith("对照 ·") for t in build_components(NAME,f.report(ctx,p))))
        raw = json.dumps(dict(alternatives=["初雪"]))
        self.assertEqual(f.bind(raw,ctx),raw)

    def test_cap_does_not_infer_spent_excluded_or_other_rounds(self):
        from stronghold import shop_funds as f
        for v in ("我已经刷了两次。","最多刷两次，不含免刷。","上限2次，只算付费。","上限是两次吗？",
                  "下轮还能刷一次。","换局了，最多刷三次。","手刷上限三次，已经用了一次。","手刷上限两次或三次。",
                  "队友只能再刷一次。","不能再刷了吗？","这排有初雪吗？"):
            self.assertFalse(f.read(v,[self._limited]),v)
        c = f.read("还有三次免刷，其他不变。",[self._limited])
        self.assertEqual((c["max_refreshes"],c["free_refreshes"]),(2,3))

    def test_single_name_cap_with_free_refresh_and_reserve(self):
        from stronghold import shop_funds as f
        orig = "GCSF，四本只找空弦。手上7块要留1块，空弦按4块买，另外有两次免费手刷。买到的概率？"
        for phrase,n in [("最多刷三次。",3),("不能再刷了。",0),("最多再刷1次。",1)]:
            c = f.read(phrase,[orig])
            p = run_local_tool(NAME,json.loads(f.bind(json.dumps(dict(alternatives=["空弦"])),c)))
            self.assertAlmostEqual(p["current"]["buy_probability"],1-(1624/1660)**(5*n))
            table, = build_components(NAME,f.report(c,p))
            self.assertNotIn("80.00%",str(table))
            if n==0:
                self.assertNotIn("买不起",str(table))


class LastPartner(unittest.TestCase):
    board = ("-局 第8轮六本，眼前只有魔王有用，不锁店，我有4块。本轮没法手刷，"
             "下轮总共给7块能手刷3次，普通不结转。没有别的占用。空两格，最迟9轮末六谢三卡有戏吗？"
             "\n本题已上阵干员为角峰、锏、耶拉、灵知、野鬃。")
    paid = "我已经买下了魔王，接下来呢？"
    live = "下轮开店只有哈洛德，首选初雪，其他能补的也行，想保六成。现在拿还是再刷？"

    def context(self,*turns,board=None):
        from stronghold import shop_funds as f
        with match_scope("MATK"):
            return f.read(turns[-1],[board or self.board,*turns[:-1]])

    def test_receipt_transfers_real_candidates_and_spending(self):
        from stronghold import shop_funds as f
        c = self.context(self.paid,self.live)
        self.assertEqual(set(c["alternatives"]),set(CHOICES))
        self.assertEqual(c["taken"],dict.fromkeys(["角峰","锏","耶拉","灵知","野鬃","魔王"],1))
        self.assertEqual((c["offers"],c["preferred"],c["max_refreshes"]),(["哈洛德"],["初雪"],3))
        for raw in ({"level":6},{"preferred":["初雪"]},{}):
            a = json.loads(f.bind(json.dumps(raw),c))
            plan = run_local_tool(NAME,a)
            self.assertTrue(f.matches(c,plan))
            self.assertEqual((plan["eligible_copies"],plan["target_copies"]),(2142,160))
            self.assertAlmostEqual(plan["current"]["buy_probability"],1-(1982/2142)**15)
            self.assertIn("已买魔王，第9轮自然开店",str(build_components(NAME,f.report(c,plan))))

    def test_real_row_flip_at_three_and_four(self):
        from stronghold import shop_funds as f
        for n,action,wait in [(0,"买替补",None),(2,"买替补",None),(3,"继续刷",0),(4,"继续刷",1)]:
            c = self.context(self.paid,self.live,f"手刷上限改成{n}次。")
            p = run_local_tool(NAME,json.loads(f.bind("{}",c)))["priority"]
            self.assertEqual((p["action"],(p["recommended"] or {}).get("only_first")),(action,wait))

    def test_derive_the_new_roster_and_new_date(self):
        b = self.board.replace("角峰","初雪").replace("第8轮","第14轮").replace("9轮末","15轮末")
        c = self.context("我已买下魔王，"+self.live.replace("下轮","第15轮").replace("初雪","角峰"),board=b)
        self.assertEqual(set(c["alternatives"]),set(CHOICES)-{"初雪"}|{"角峰"})
        self.assertEqual((c["receipt"]["turn"],c["preferred"]),(15,["角峰"]))

    def test_previous_blank_then_fresh_card(self):
        b = self.board.replace("普通不结转","下轮送一次免费手刷，普通不结转")
        blank = "下轮开店没来搭档，又手刷了1次也没出，还能买谁？"
        c = self.context(self.paid,blank,self.live.replace("下轮开店只有","又刷了一次出了"),board=b)
        self.assertEqual((c["free_refreshes"],c["budget"],c["max_refreshes"]),(0,6,1))
        self.assertEqual((c["receipt"]["paid"],c["receipt"]["free"]),(1,1))
        self.assertFalse(self.context(self.paid,blank,self.live,board=b))

    def test_repeated_refresh_and_preference(self):
        b = self.board.replace("普通不结转","下轮送一次免费手刷，普通不结转")
        c = self.context(self.paid,self.live,"又刷了一次没出。","首选改为极光。","再刷了1次出了极光和雪猎。",board=b)
        self.assertEqual((c["preferred"],c["offers"]),(["极光"],["极光","雪猎"]))
        self.assertEqual((c["budget"],c["max_refreshes"],c["free_refreshes"]),(6,1,0))
        self.assertNotIn("极光",c["taken"])
        self.assertFalse(self.context(self.paid,self.live,"又刷了四次出了初雪。",board=b))

    def test_total_change_reserve_and_carry(self):
        from stronghold import shop_funds as f
        c = self.context(self.paid,"下轮实际总共给5块。",self.live)
        self.assertEqual(c["budget"],5)
        b = self.board.replace("普通不结转","普通不结转，下轮要留2块")
        c = self.context(self.paid,self.live,board=b)
        self.assertEqual((c["budget"],c["reserve"]),(7,2))
        self.assertEqual(run_local_tool(NAME,json.loads(f.bind("{}",c)))["priority"]["action"],"买替补")
        b = self.board.replace("我有4块","我有9块").replace("普通不结转","利滚利")
        with match_scope("MATK"):
            c = f.read(self.live,[b.replace("利滚利","策略·坎诺特"),self.paid],board_history=[b,self.paid])
        self.assertEqual(c["budget"],13)

    def test_stock_changes_only_when_actually_occupied(self):
        gone = "队友已买走全部16份凛御银灰，其他照旧。"
        c = self.context(gone,self.paid,self.live,"队友又拿走三份初雪，其他不变。")
        self.assertEqual((c["taken"]["初雪"],c["taken"]["凛御银灰"]),(3,16))
        self.assertFalse(self.context(self.paid,gone,self.live.replace("哈洛德","凛御银灰")))
        self.assertFalse(self.context(self.paid,self.live,"魔王占用零份。"))

    def test_no_assumed_date_purchase_or_permission_to_substitute(self):
        for prev in ("","如果我已经买下了魔王。","队友买下了魔王。","我还没买魔王。","我买了锏。","我买下了魔王，剩3块。"):
            self.assertFalse(self.context(prev,self.live),prev)
        for change in ("第8轮开店只有哈洛德","第10轮首排来了哈洛德","下轮开店有魔王","下轮开店出了初雪和未知",
                       "下轮开店有初雪和初雪","下轮开店可能有哈洛德","又刷了1次出了哈洛德","换局，下轮开店有极光"):
            self.assertFalse(self.context(self.paid,self.live.replace("下轮开店只有哈洛德",change)),change)
        for s in ("想保六成","其他能补的也行","首选初雪"):
            self.assertFalse(self.context(self.paid,self.live.replace(s,"")))
        self.assertFalse(self.context(self.paid,self.live,board=self.board.replace("总共给","另给")))

    def test_keep_explicit_trials_separate(self):
        from stronghold import shop_funds as f
        c = self.context(self.paid,self.live)
        for item in ({"level":5},{"ban_code":"GCSF"},{"picks":[]},{"alternatives":[]},{"alternatives":["极光"]},
                     {"preferred":["极光"]},{"offers":[]},{"banned_covenants":[]}):
            self.assertEqual(json.loads(f.bind(json.dumps(item),c)),item)
        alt = run_local_tool(NAME,json.loads(f.bind('{"max_refreshes":0}',c)))
        marked = f.report(c,alt)
        self.assertTrue(marked["_condition_comparison"])
        self.assertNotIn("_shop_receipt",marked)
        self.assertFalse(f.note(c,[(NAME,alt)]))

    def test_split_opening_and_later_target(self):
        from stronghold import shop_funds as f
        with match_scope("MATK"):
            history = [self.board,self.paid,"下轮开店只有哈洛德。"]
            tail = "首选初雪，其他能补的也行，想保六成。现在拿还是再刷？"
            self.assertTrue(f.follows(tail,history))
            self.assertEqual(f.read(tail,history),self.context(self.paid,self.live))


class MinimumBackups(unittest.TestCase):
    taken = dict.fromkeys(["角峰","锏","耶拉","灵知","野鬃","魔王"],1)
    live = LastPartner.live
    query = "放过这排以后，除了初雪，最少还得接受哪几位替补才能保六成？"
    direct = ("MATK六本，手上7块，场上角峰、锏、耶拉、灵知、野鬃、魔王各占一份。"
              "首选初雪，哈洛德、凛御银灰、圣聆初雪、极光、雪猎也能接受。"
              "这排有哈洛德，想保六成买到其中一人，最多还能手刷四次。")

    def result(self,**changes):
        return solve(**{**dict(taken=self.taken,budget=7,max_refreshes=4,confidence=.6,
                               minimum_backups=True),**changes})

    def test_two_three_and_four(self):
        expected = {2:[],3:[("哈洛德","极光","雪猎")],4:[("哈洛德","极光"),("极光","雪猎")]}
        for cap,groups in expected.items():
            s = self.result(max_refreshes=cap)["shortlist"]
            self.assertEqual(s["minimum"],len(groups[0]) if groups else None)
            self.assertEqual([tuple(row["backups"]) for row in s["choices"]],groups)
            self.assertFalse(s["more"])
            for row in s["choices"]:
                good = 128 if cap==3 else 100
                self.assertAlmostEqual(row["probability"],1-((2142-good)/2142)**(cap*5))
                self.assertFalse(s["one_fewer"]["meets_goal"])

    def test_shortest_lists_are_not_necessarily_tied_in_probability(self):
        s = self.result(preferred=["圣聆初雪"])["shortlist"]
        self.assertEqual((s["minimum"],len(s["choices"])),(3,5))
        rates = [row["probability"] for row in s["choices"]]
        self.assertGreater(max(rates),min(rates))
        self.assertTrue(all(x>=.6 for x in rates))

    def test_declining_current_shop_even_when_favourite_is_visible(self):
        p = self.result(offers=["初雪"],max_refreshes=0)
        self.assertEqual(p["priority"]["action"],"买首选")
        self.assertIsNone(p["shortlist"]["minimum"])
        table = build_components(NAME,p)[0]
        self.assertIn("本排拿初雪就能补齐",table["note"])
        self.assertIn("跳过本排",table["title"])

    def test_pass_with_only_favourite_and_zero_target_stock(self):
        s = self.result(confidence=.2)["shortlist"]
        self.assertEqual((s["minimum"],s["choices"][0]["backups"],s["one_fewer"]),(0,[],None))
        stock = dict(zip(CHOICES,(36,16,28,16,36,28)))
        s = self.result(taken=stock,offers=[])["shortlist"]
        self.assertEqual((s["maximum"],s["minimum"],s["choices"]),(0.,None,[]))

    def test_reserve_free_and_reduced_copies(self):
        self.assertIsNone(self.result(reserve=2)["shortlist"]["minimum"])
        self.assertEqual(self.result(reserve=2,free_refreshes=1)["shortlist"]["minimum"],3)
        s = self.result(taken={**self.taken,"初雪":10})["shortlist"]
        self.assertEqual((s["minimum"],len(s["choices"])),(3,5))
        self.assertEqual(self.result(max_refreshes=None)["shortlist"]["minimum"],2)

    def test_smaller_stock_can_win_by_being_affordable_later(self):
        s = self.result(budget=4,confidence=.22,max_refreshes=3,
                        purchase_prices={"初雪":4,"哈洛德":5,"极光":4,"雪猎":4,"凛御银灰":1,"圣聆初雪":1})["shortlist"]
        self.assertIsNone(s["minimum"])
        s = self.result(budget=4,confidence=.1,max_refreshes=3,
                        purchase_prices={"初雪":4,"哈洛德":5,"极光":4,"雪猎":4,"凛御银灰":1,"圣聆初雪":1})["shortlist"]
        self.assertEqual(s["minimum"],1)
        self.assertEqual({tuple(x["backups"]) for x in s["choices"]},{("凛御银灰",),("圣聆初雪",)})

    def test_exact_goal_and_guaranteed_row(self):
        from stronghold.shop_budget import _shortlist
        w = Window(4,Counter({1:4}),1,1,1,1)
        d = {k:dict(copies=v,price=1) for k,v in zip("ABC",(1,1,2))}
        for goal,minimum,n in [(.25,0,1),(.5,1,2),(nextafter(.5,1),1,1),(.75,1,1),(1.,2,1)]:
            s = _shortlist(w,1,d,["A"],goal)
            self.assertEqual((s["minimum"],len(s["choices"])),(minimum,n))
        self.assertTrue(s["choices"][0]["certain"])

    def test_many_equal_sets_report_incompleteness_and_include_best(self):
        from stronghold.shop_budget import _shortlist
        w = Window(20,Counter({1:20}),1,1,1,1)
        d = {str(i):dict(copies=1,price=1) for i in range(18)}
        d["z"] = dict(copies=2,price=1)
        s = _shortlist(w,1,d,["0"],.25)
        self.assertTrue(s["more"])
        self.assertEqual(s["minimum"],3)
        self.assertTrue(all("z" in r["backups"] for r in s["choices"]))
        self.assertEqual(len(s["choices"]),len({tuple(r["backups"]) for r in s["choices"]}))

    def test_optional_schema_does_not_change_existing_results(self):
        from stronghold.shop_budget import TOOL
        self.assertIn("minimum_backups",TOOL["parameters"]["properties"])
        self.assertEqual(solve(),solve(minimum_backups=False))
        self.assertNotIn("shortlist",solve())
        for kwargs in (dict(minimum_backups=1),dict(minimum_backups="yes"),dict(minimum_backups=None),
                       dict(minimum_backups=True,preferred=None),dict(minimum_backups=True,budget=None)):
            with self.assertRaises(ValueError):
                solve(**kwargs)

    def test_uses_prior_purchase_and_unchanged_board(self):
        from stronghold import shop_funds as f
        b = LastPartner.board.replace("3次","4次")
        with match_scope("MATK"):
            seq = [b,LastPartner.paid,self.live]
            c = f.read(self.query,seq)
            self.assertTrue(f.follows(self.query,seq))
            a = json.loads(f.bind('{"level":6}',c))
            self.assertTrue(a["minimum_backups"])
            self.assertEqual(a["taken"],self.taken)
            p = run_local_tool(NAME,a)
            self.assertTrue(f.matches(c,p))
            self.assertEqual(p["shortlist"]["minimum"],2)
            self.assertIn("最少再接受2位",f.note(c,[(NAME,p)]))
            self.assertIn("已买魔王",str(build_components(NAME,f.report(c,p))))

    def test_named_list_standalone_and_changed_goal(self):
        from stronghold import shop_funds as f
        for text in (self.direct,self.direct.replace("，最多还能手刷四次","")):
            c = f.read(text+self.query)
            self.assertTrue(c["minimum_backups"])
            self.assertEqual(c["preferred"],["初雪"])
            self.assertEqual(c["offers"],["哈洛德"])
            c = f.read("那要保七成呢？",[text+self.query])
            self.assertEqual(c["confidence"],.7)
            self.assertTrue(c["minimum_backups"])

    def test_future_only_without_an_observed_row(self):
        from stronghold import shop_funds as f
        no_row = self.direct.replace("这排有哈洛德，","")
        c = f.read(no_row+"从下一排起最少要加谁？")
        self.assertTrue(c["minimum_backups"])
        self.assertEqual(c["offers"],[])
        self.assertNotIn("本排可直接买",f.guide(c))
        self.assertFalse(f.read(no_row+"现在该拿还是继续刷？"))

    def test_report_then_ask_for_the_minimum(self):
        from stronghold import shop_funds as f
        with match_scope("MATK"):
            history = [LastPartner.board,LastPartner.paid,"下轮开店只有哈洛德。"]
            c = f.read("首选初雪，跳过这排最少还得收谁才能保六成？",history)
            self.assertEqual((c["preferred"],c["offers"],c["confidence"]),(["初雪"],["哈洛德"],.6))
            self.assertTrue(c["minimum_backups"])

    def test_avoid_cross_scope_and_keep_explicit_trials(self):
        from stronghold import shop_funds as f
        c = f.read(self.direct+self.query)
        for v in ("换局，"+self.query,"不想要极光。"+self.query,self.query.replace("初雪","极光"),
                  "如果初雪缺货，最少要接受谁？","还是升本？","最少要收哪两个转职？"):
            self.assertFalse(f.read(v,[self.direct]).get("minimum_backups"),v)
        args = json.loads(f.bind('{"minimum_backups":false}',c))
        p = run_local_tool(NAME,args)
        self.assertNotIn("shortlist",p)
        self.assertTrue(f.report(c,p)["_condition_comparison"])
        self.assertFalse(f.note(c,[(NAME,p)]))
        self.assertFalse(f.read("现在拿还是再刷？",[self.direct+self.query]).get("minimum_backups"))
