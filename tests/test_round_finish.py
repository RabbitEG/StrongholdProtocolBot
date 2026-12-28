"""Cross-round ordinary shop decisions checked against explicit ordered slots."""
from collections import Counter
from fractions import Fraction
from functools import cache
from itertools import combinations, product
import json
from unittest import TestCase

from stronghold.assistant import run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.report_components import build_components
from stronghold.round_budget import Plan
from stronghold.round_finish import _policy
from stronghold.round_hunt import NAME, plan_round_hunt as hunt
from stronghold.shop_finish import plan_shop_finish


def exhaustive(stock, prices, goals, initial, cash, income, rolls, coupons, freeze, limit, source, family):
    """Two rounds, two slots. Enumerate all ordered draws and purchase subsets."""
    goals = [frozenset(route) for route in goals]

    @cache
    def reveal(left, owned, money, cap, free, shop, pending, last):
        if not left:
            return act(left, owned, money, cap, free, shop, False, last)
        outcomes = Counter()
        for row in product(left, repeat=2-len(shop)):
            kept = tuple(shop)+row
            pool = [c for c in left if c in family]
            if pending and row and pool and not family.intersection(kept):
                for repl in pool:
                    outcomes[tuple(sorted((*kept[:-1], repl)))] += Fraction(1, len(pool))
            else:
                outcomes[tuple(sorted(kept))] += 1
        return sum(prob * act(left, owned, money, cap, free, row, False, last)
                   for row, prob in outcomes.items()) / Fraction(sum(outcomes.values()))

    @cache
    def act(left, owned, money, cap, free, row, pending, last):
        choices = [Fraction()]
        for size in range(min(len(row), limit-len(owned))+1):
            for group in combinations((set(row) & prices.keys())-owned, size):
                funds = money - sum(prices[n] for n in group)
                if funds < 0:
                    continue
                have = owned.union(group)
                if any(goal <= have for goal in goals):
                    return Fraction(1)
                rest = list(left)
                visible = list(row)
                for n in group:
                    visible.remove(n)
                    if n in rest:
                        rest.remove(n)
                due = pending or source in group
                if cap and (free or funds):
                    choices.append(reveal(tuple(rest), have, funds-int(not free), cap-1,
                                          max(0, free-1), (), due, last))
                if not last:
                    for kept in ((), tuple(visible)) if freeze else ((),):
                        choices.append(reveal(tuple(rest), have, income, rolls, free, kept, due, True))
        return max(choices)
    return act(tuple(stock), frozenset(), cash, rolls, coupons, tuple(initial), False, False)


def pair(**change):
    return dict(dict(round_no=6, deadline=7, level=4, budget=4, initial_free=1, ban_code="MATK",
                     caps=2, routes=[["初雪","灵知"]],
                     steps=[dict(round_no=6, reserve=1), dict(round_no=7, income=5, reserve=1)]), **change)


class AcrossRounds(TestCase):
    def test_total_purchase_limit_survives_and_selects_the_right_report(self):
        from stronghold import round_context as ctx
        question = ("GCSF第10轮六本手里6块，下轮给6块，满池，两轮各能手刷3次。"
                    "我最多就能买两张。可以买齐任意一组，先刷还是先买？")
        setup = dict(ban_code="GCSF",level=6,round_no=10,deadline=11,budget=6,
                     steps=[dict(round_no=11,income=6)],offers=["魔王"],
                     routes=[["魔王","妮芙"],["真理","折桠"]])
        def compute(c):
            args=json.loads(ctx.with_constraints(json.dumps(setup),c))
            return hunt(**args)
        c = ctx.anchors(question)
        self.assertEqual(c["purchase_limit"],2)
        two = compute(c)
        self.assertEqual(two["best_first"],"手刷")
        self.assertIn("if_third_allowed",two)
        self.assertNotIn("可买三张",str(build_components(NAME,ctx.report_plan(c,two))))
        self.assertNotIn("限买三张",ctx.finish_note([(NAME,two)],c))
        self.assertIn("if_third_allowed",two)
        for change in ("允许多买一张改走另一套了，重新比较。","能多买一人转路了，其他不变。"):
            updated = ctx.anchors(change,[question])
            self.assertEqual(updated["purchase_limit"],3)
            three = compute(updated)
            self.assertEqual(three["best_first"],"买魔王")
            self.assertTrue(ctx.inspect(updated,[(NAME,two)]))
            self.assertTrue(ctx.report_plan(updated,two)["_condition_comparison"])
            self.assertIn("最多买3张",str(build_components(NAME,ctx.report_plan(updated,three))))
            self.assertIn("17.47%",ctx.finish_note([(NAME,three),(NAME,two)],updated))
            trial = json.loads(ctx.with_constraints(json.dumps(dict(setup,purchase_limit=2)),updated))
            self.assertEqual(trial["purchase_limit"],2)
        for change in ("取消购买上限。","对比两张和三张，首步变不变？"):
            both = ctx.anchors(change,[question])
            self.assertNotIn("purchase_limit",both)
            self.assertIn("可买三张",str(build_components(NAME,ctx.report_plan(both,two))))

    def test_a_turn_budget_or_a_question_does_not_set_the_global_purchase_cap(self):
        from stronghold import round_context as ctx
        q = "第7轮五本手里3块，满池，下轮给5块，想买齐一组。"
        for suffix in ("这轮最多买两张。","每排只能买一张。","同名只能买一张。","手上这点钱只能买一人。",
                       "允许多买一张吗？","全程最多买两张？","能不能多买一人改走另一组？",
                       "如果最多买两张，结果会变吗？","每轮最多买一人，下轮多买一人。"):
            self.assertNotIn("purchase_limit",ctx.anchors(q+suffix),suffix)
        for suffix in ("全程最多买两张，对比先买和先刷。","最多买两人。","我全程只能买两人。"):
            self.assertEqual(ctx.anchors(q+suffix)["purchase_limit"],2,suffix)
        self.assertEqual(ctx.anchors("本轮不刷，其余不变。",[q+"全程最多买三人。"])["purchase_limit"],3)
        self.assertNotIn("purchase_limit",ctx.anchors("允许多买一张改走另一组。",[q]))

    def _opening_question(self, requirement="下一轮开店就得四本。"):
        from stronghold import round_context as ctx
        q = ("联合终极 MATK，三本只有角峰在店，买价按题设1块。现在第5轮2块，普通不结转，下轮发3块。"
             "升四本要1块，" + requirement + "两轮都不能手刷，满池，没有额外效果。最迟第6轮把角峰和蓝毒买齐有几成？")
        args = dict(round_no=5, deadline=6, level=3, budget=2, ban_code="MATK", offers=["角峰"],
                    routes=[["角峰","蓝毒"]], steps=[dict(round_no=6,income=3)])
        return q, ctx.anchors(q), args

    def test_require_opening_level_and_stated_upgrade_and_purchase_prices(self):
        from stronghold import round_context as ctx
        q,c,args = self._opening_question()
        bound = json.loads(ctx.with_constraints(json.dumps(args),c))
        self.assertEqual(bound.get("purchase_prices"),{"角峰":1})
        self.assertEqual(bound.get("upgrade_price"),1)
        self.assertEqual(bound.get("caps"),0)
        actual = hunt(**bound)
        self.assertAlmostEqual(actual["probability"],1-(1707/1735)**5)
        self.assertEqual(actual["level_requirements"],{"6":dict(opening_level=4)})
        self.assertEqual(actual["upgrade_price"],1)
        self.assertFalse(ctx.inspect(c,[(NAME,actual)]))
        self.assertIn("第6轮开店",ctx.guide(c))
        self.assertIn("第6轮开店",ctx.finish_note([(NAME,actual)],c))
        self.assertIn("第6轮开店",build_components(NAME,actual)[0]["note"])
        self.assertIn("题设买价角峰1块",build_components(NAME,actual)[0]["note"])

    def test_relaxed_upgrade_deadline_cannot_replace_required_opening(self):
        from stronghold import round_context as ctx
        _,c,args = self._opening_question()
        args.update(caps=0,purchase_prices={"角峰":1})
        correct = hunt(**args,target=4,by_opening=True,upgrade_price=1)
        for alter in ({},dict(max_level=4,upgrade_price=1),dict(target=4,upgrade_price=1),
                      dict(target=4,by_opening=True,upgrade_price=2),
                      dict(target=4,by_opening=True,upgrade_price=1,level=2),
                      dict(target=4,by_opening=True,upgrade_price=1,purchase_prices={})):
            wrong = hunt(**dict(args,**alter))
            self.assertTrue(ctx.inspect(c,[(NAME,wrong)]),alter)
            self.assertFalse(ctx.finish_note([(NAME,wrong)],c))
            self.assertFalse(ctx.inspect(c,[(NAME,correct),(NAME,wrong)]))
            self.assertIn("7.81%",ctx.finish_note([(NAME,correct),(NAME,wrong)],c))
            tables = build_components(NAME,ctx.report_plan(c,wrong))
            self.assertTrue(tables)
            for t in tables:
                self.assertTrue(t["title"].startswith("对照 · "))
                self.assertIn("题设", t["note"])
            self.assertNotIn("_condition_comparison",wrong)
        explicit = dict(args,target=4,by_opening=False,upgrade_price=2)
        self.assertEqual(json.loads(ctx.with_constraints(json.dumps(explicit),c)),explicit)

    def test_same_boundary_can_be_given_as_previous_end_or_next_opening(self):
        from stronghold import round_context as ctx
        _,c,args = self._opening_question()
        args.update(caps=0,purchase_prices={"角峰":1},upgrade_price=1)
        for step in (dict(round_no=5,end_level=4),dict(round_no=6,opening_level=4)):
            steps = [dict(round_no=6,income=3)]
            if step["round_no"] == 5:
                steps.insert(0, step)
            else:
                steps[0].update(step)
            p = hunt(**dict(args,steps=steps))
            self.assertFalse(ctx.inspect(c,[(NAME,p)]))
            self.assertIs(ctx.report_plan(c,p),p)
        _,late,_ = self._opening_question("第6轮结束前必须升到四本。")
        p = hunt(**args,target=4)
        self.assertAlmostEqual(p["probability"],1-(1259/1287)**4)
        self.assertFalse(ctx.inspect(late,[(NAME,p)]))
        self.assertTrue(ctx.inspect(late,[(NAME,hunt(**args,target=4,by_opening=True))]))
        self.assertIn("第6轮结束",build_components(NAME,p)[0]["note"])

    def test_upgrade_deadline_is_a_constraint_not_the_empty_shop_path(self):
        from stronghold import round_context as ctx
        _,c,args = self._opening_question()
        # Free first upgrade. Even if both runs choose it, their constraints differ.
        same = dict(args,caps=0,purchase_prices={"角峰":1},upgrade_price=0)
        q,_,_ = self._opening_question()
        c = ctx.anchors(q.replace("升四本要1块","升四本要0块"))
        current = hunt(**same,target=4,by_opening=True)
        old = hunt(**same,max_level=4)
        self.assertFalse(ctx.inspect(c,[(NAME,current)]))
        self.assertTrue(ctx.inspect(c,[(NAME,old)]))
        self.assertNotIn("level_requirements",old)

    def test_late_corrections_and_hypothetical_level_questions_preserve_scope(self):
        from stronghold import round_context as ctx
        q,c,args = self._opening_question()
        for ask in ("下轮开店必须四本吗？","如果下轮开店就得四本，能买齐吗？",
                    "下轮开店要四本还是五本？","下轮不必开店就四本。","下轮开店可能已经四本。"):
            _,maybe,_ = self._opening_question(ask)
            options = json.loads(ctx.with_constraints(json.dumps(args),maybe))
            self.assertNotIn("target",options,ask)
            self.assertEqual(options.get("steps"),args["steps"])
        relaxed = ctx.anchors("更正，下轮改成结束前升到四本，其他不变。",[q])
        p = hunt(**args,caps=0,upgrade_price=1,target=4,purchase_prices={"角峰":1})
        self.assertFalse(ctx.inspect(relaxed,[(NAME,p)]))
        self.assertTrue(ctx.inspect(c,[(NAME,p)]))
        waived = ctx.anchors("更正，下轮不用升本了。",[q])
        self.assertNotIn("target",json.loads(ctx.with_constraints(json.dumps(args),waived)))
        self.assertFalse(ctx.inspect(waived,[(NAME,hunt(**args,caps=0,purchase_prices={"角峰":1}))]))

    def test_impossible_opening_cost_is_visible_even_without_any_purchase(self):
        from stronghold import round_context as ctx
        q,_,args = self._opening_question()
        c = ctx.anchors(q.replace("升四本要1块","升四本要3块"))
        args.update(caps=0,purchase_prices={"角峰":1},upgrade_price=3,target=4,by_opening=True)
        impossible = hunt(**args)
        self.assertFalse(impossible["feasible"])
        self.assertNotIn("probability",impossible)
        self.assertEqual((impossible["minimum_budget"],impossible["shortfall"]),(3,1))
        self.assertIn("差1块",ctx.finish_note([(NAME,impossible)],c))
        table, = build_components(NAME,ctx.report_plan(c,impossible))
        self.assertIn("第6轮开店",table["note"])
        self.assertNotIn("%",str(table))
        self.assertIn("差1块",str(table))
        self.assertNotIn("对照",table["title"])
        impossible = hunt(**dict(args,upgrade_price=1,steps=[dict(round_no=6,income=3,due=4)]))
        self.assertFalse(impossible["feasible"])
        self.assertNotIn("shortfall",impossible)
        table, = build_components(NAME,impossible)
        self.assertIn("只加本轮",str(table))
        self.assertNotIn("%",str(table))

    def test_correcting_a_dated_requirement_removes_the_previous_opening_hint(self):
        from stronghold import round_context as ctx
        q,_,args = self._opening_question("第6轮开店就得四本。")
        for text in ("更正，第6轮不用升本了。","下一轮不用在开店时升到四本。"):
            c = ctx.anchors(text,[q])
            self.assertNotIn("升本要求",c)
            self.assertNotIn("opening_level",c.get("未来必做候选",{}).get(6,{}))
        new = ctx.anchors("改成下轮结束前升四本。",[q])
        self.assertNotIn("opening_level",new.get("未来必做候选",{}).get(6,{}))
        self.assertEqual(new["升本要求"],{6:dict(end_level=4)})
        c = ctx.anchors("升本价改成2块。",[q])
        self.assertEqual(json.loads(ctx.with_constraints(json.dumps(args),c))["upgrade_price"],2)

    def test_intermediate_opening_requires_the_upgrade_before_the_purchase_deadline(self):
        from stronghold import round_context as ctx
        q,c,args = self._opening_question("第6轮开店已经是四本。")
        longer = ctx.anchors(q.replace("最迟第6轮","最迟第7轮"))
        args.update(deadline=7,steps=[dict(round_no=6,income=3),dict(round_no=7,income=4)],caps=0)
        prepared = json.loads(ctx.with_constraints(json.dumps(args),longer))
        self.assertEqual(prepared["steps"],[dict(round_no=6,income=3,opening_level=4),dict(round_no=7,income=4)])
        self.assertFalse(ctx.inspect(longer,[(NAME,hunt(**prepared))]))
        explicit = dict(args,steps=[dict(round_no=6,income=3,end_level=4),dict(round_no=7,income=4)])
        other = json.loads(ctx.with_constraints(json.dumps(explicit),longer))
        self.assertEqual(other["steps"],explicit["steps"])
        self.assertTrue(ctx.inspect(longer,[(NAME,hunt(**other))]))
        price_omitted = ctx.anchors(q.replace("升四本要1块，",""))
        self.assertNotIn("upgrade_price",json.loads(ctx.with_constraints(json.dumps(args),price_omitted)))

    def test_counterfactuals_show_both_charged_and_requested_prices(self):
        from stronghold import round_context as ctx
        _,c,args = self._opening_question()
        args.update(caps=0,target=4,by_opening=True,purchase_prices={"角峰":1},upgrade_price=1)
        for altered, old, wanted in ((dict(upgrade_price=2),"本次升本按2块","题设为1块"),
                                     (dict(purchase_prices={}),"本次按角峰2块","题设只指定角峰1块"),
                                     (dict(purchase_prices={"角峰":3}),"本次按角峰3块","题设只指定角峰1块")):
            p = hunt(**dict(args,**altered))
            for panel in build_components(NAME,ctx.report_plan(c,p)):
                self.assertIn(old,panel["note"])
                self.assertIn(wanted,panel["note"])
                self.assertNotIn("题设买价角峰3块",panel["note"])

    def test_abbreviated_upgrade_quote_is_not_the_wallet(self):
        from stronghold import round_context as ctx
        for phrase, cash, price in (("升四现在3块。手里8块",8,3),("升四花2块。我有7块",7,2)):
            q = ("联合终极 MATK，第6轮三本，" + phrase + "，当前一张目标都没有，下轮给4块。普通清零。"
                 "第7轮开店必须四本，不再升级。可锁，两轮都不手刷。买齐初雪和灵知的机会？")
            c = ctx.anchors(q)
            self.assertEqual((c["budget"],c.get("升本面板价")),(cash,price))
            args = dict(ban_code="MATK",round_no=6,deadline=7,budget=cash,level=3,steps=[dict(round_no=7,income=4)],
                        routes=[["初雪","灵知"]],offers=[])
            bound = json.loads(ctx.with_constraints(json.dumps(args),c))
            self.assertEqual((bound["target"],bound["upgrade_price"],bound["by_opening"]),(4,price,True))
            self.assertFalse(ctx.inspect(c,[(NAME,hunt(**bound))]))
            self.assertTrue(ctx.inspect(c,[(NAME,hunt(**dict(bound,upgrade_price=price-1)))]))
            self.assertTrue(ctx.inspect(c,[(NAME,hunt(**dict(bound,max_level=5)))]))
            for uncertain in ("如果升四花2块","升四花2块吗？","升四花2块还是3块","升五花2块"):
                self.assertNotIn("升本面板价",ctx.anchors(q.replace(phrase, uncertain+"。手里8块")))

    def test_buy_then_upgrade_and_upgrade_then_buy_reach_the_same_shop(self):
        from stronghold import round_context as ctx
        args = dict(ban_code="MATK", level=3, round_no=5, deadline=6, target=4, by_opening=True,
                    budget=2, upgrade_price=1, routes=[["角峰","蓝毒"]], purchase_prices={"角峰":1},
                    offers=["角峰"], caps=0, steps=[dict(round_no=6,income=3)])
        v = hunt(**args)
        paths = {r["action"]:r["opening"] for r in v["first"]}
        self.assertEqual(set(paths),{"买角峰","升本"})
        self.assertEqual(paths["升本"]["same_as"], "买角峰")
        self.assertEqual(paths["买角峰"]["actions"][0]["buy"], ["角峰"])
        self.assertEqual(paths["升本"]["actions"][1]["buy"], ["角峰"])
        for option in v["first"]:
            self.assertAlmostEqual(option["probability"],1-(1-28/1735)**5)
            branch = option["opening"]
            self.assertEqual((branch["left"],branch["level"],branch["fresh"],branch["money"]), (0,4,5,3))
        table = next(p for p in build_components(NAME,v) if p["id"].startswith("finish-opening-"))
        self.assertEqual(len(table["rows"]),2)
        self.assertIn("升4本花1块 → 买角峰花1块",str(table))
        self.assertIn("到下一排时条件相同",table["note"])
        self.assertIn("到下一排时条件相同",ctx.finish_note([(NAME,v)]))
        # With one less coin the upgrade only creates a new, still empty slot.
        poor = hunt(**dict(args,budget=1,steps=[dict(round_no=6,income=4)]))
        only, = poor["first"]
        self.assertEqual(only["action"],"升本")
        self.assertEqual(only["opening"]["fresh"],1)
        self.assertEqual(only["opening"]["actions"][-1]["keep"],["角峰"])
        self.assertFalse(ctx.opening_comparison(poor))

    def test_same_chance_different_held_cards_and_unused_covenant(self):
        from stronghold import round_context as ctx
        for holes in range(4):
            args = pair(offers=["灵知","初雪"], initial_free=0, budget=3, empty_slots=holes,
                        steps=[dict(round_no=7, income=5)])
            v = hunt(**args)
            paths = {r["action"]:r["opening"] for r in v["first"] if r.get("opening")}
            self.assertEqual(paths["锁店"]["fresh"],holes)
            for bought, keep in (("灵知","初雪"),("初雪","灵知")):
                move = paths["买"+bought]
                self.assertEqual(move["actions"][-1]["keep"],[keep])
                self.assertEqual((move["fresh"],move["left"],move["money"]), (1+holes,0,5))
                self.assertNotIn("same_as",move)
                self.assertNotIn("guarantee",move)
            self.assertFalse(ctx.opening_steps(v)[1])
            other = next(r["opening"] for r in v["without_freeze"]["first"] if r["action"]=="买灵知")
            self.assertEqual(other["guarantee"],dict(source="灵知",total=1735,copies=219))
            self.assertEqual(other["fresh"],5)
            table = next(p for p in build_components(NAME,v) if p["id"].startswith("finish-opening-"))
            self.assertIn(f"补{holes}格，留有",str(table["rows"]))
            self.assertIn(f"补{holes+1}格，留有",str(table["rows"]))
            odds = build_components(NAME,v)[0]["note"]
            self.assertIn("禁锁时先买灵知",odds)
            self.assertNotIn("可锁时先买灵知",odds)
            self.assertNotIn("禁锁时",table["note"])
            self.assertIn("219份谢拉格",ctx.finish_note([(NAME,v)]))
        ordinary = hunt(**dict(args,on_gain=False))
        self.assertFalse(ctx.opening_guarantees(ordinary))

    def test_non_target_locked_covenant_can_satisfy_the_guarantee(self):
        from stronghold import round_context as ctx
        for extra in ([],["角峰"]):
            r = hunt(**pair(offers=["蓝毒","灵知"]+extra,routes=[["蓝毒","灵知"]],initial_free=0,caps=0,
                            budget=3,steps=[dict(round_no=7,income=3)]))
            opt = next(v["opening"] for v in r["first"] if v["action"]=="买灵知")
            self.assertEqual(opt["actions"][-1]["keep"],["蓝毒"])
            self.assertEqual("guarantee" in opt,not extra)
            self.assertEqual("可锁时先买灵知" in ctx.opening_guarantees(r),not extra)

    def test_assignment_stops_at_the_first_new_row_and_keeps_the_real_fee(self):
        from stronghold import round_context as ctx
        s = dict(ban_code="GCSF", level=6, round_no=10, deadline=11, budget=5,
                 steps=[dict(round_no=11, income=6)], caps=[2,3], offers=["魔王"],
                 routes=[["魔王","妮芙"],["真理","折桠"]])
        for free in (0,1):
            r = hunt(**s,initial_free=free,purchase_limit=3)
            by_name = {row["action"]:row["opening"] for row in r["first"] if "opening" in row}
            self.assertEqual(by_name["锁店"]["fresh"],0)
            self.assertEqual(by_name["过轮"]["fresh"],5)
            buy = by_name["买魔王"]
            self.assertEqual((buy["left"], buy["money"], buy["round_no"]), (free,free,10))
            self.assertEqual(buy["actions"][-1]["rolls"],1)
            self.assertEqual(buy["actions"][-1]["paid"],1-free)
            self.assertIn("免费刷" if free else "手刷花1块",str(ctx.opening_steps(r)[0]))
        self.assertEqual(r["best_first"],"买魔王")
        # An on-gain free roll is usable immediately, without charging the wallet.
        earned = hunt(ban_code="AAAA",level=2,round_no=5,deadline=5,budget=6,caps=1,
                      routes=[["奥斯塔","蓝毒"]],offers=["奥斯塔"])
        path = next(a["opening"] for a in earned["first"] if a["buy"])
        self.assertEqual(path["actions"][-1]["paid"],0)
        self.assertEqual((path["left"],path["money"]), (3,3))

    def test_completed_purchase_still_shows_the_mandatory_upgrade(self):
        from stronghold import round_context as ctx
        v = hunt(ban_code="MATK",level=3,round_no=5,deadline=6,target=4,by_opening=True,
                 budget=4,upgrade_price=1,caps=0,offers=["蓝毒"],routes=[["蓝毒"]])
        choice = next(r["opening"] for r in v["first"] if r["action"]=="买蓝毒")
        self.assertEqual(choice["actions"][-1],{"to":4,"cost":1})
        self.assertEqual(choice["left"],0)
        self.assertNotIn("fresh",choice)
        self.assertIn("本轮已买齐",str(ctx.opening_steps(v)[0]))
        self.assertNotIn("same_as",choice)

    def test_moving_cash_across_a_required_payment_is_a_comparison(self):
        from stronghold import round_context as ctx
        ask = ("四本第7轮手上7块，已见初雪和灵知，可锁整排。利滚利，满池，禁止手刷。"
               "第8轮没有新发基础资金，先交5才能再领3。第8轮结束前能买齐两张吗？")
        c = ctx.anchors("条件改成只结转本金、完全没有利息，其余一样。", [ask])
        def run(**step):
            return hunt(**pair(round_no=7,deadline=8,budget=7,offers=["初雪","灵知"],caps=0,
                               economy="只结转",initial_free=0,steps=[dict(round_no=8,**step)]))
        real = run(income=0, due=5, late=3)
        self.assertEqual(real["probability"], 0)
        self.assertEqual(run(income=0, late=3)["probability"], 1)
        self.assertFalse(ctx.inspect(c, [(NAME, real)]))
        for other in (run(due=5,late=3), run(income=0,late=3), run(income=0,due=5),
                      run(income=3,due=5), run(income=0,due=2)):
            attempt = [(NAME, other)]
            self.assertIn("先付", ctx.inspect(c, attempt))
            self.assertFalse(ctx.finish_note(attempt, c))
            self.assertTrue(ctx.report_plan(c, other)["_condition_comparison"])
            self.assertFalse(ctx.inspect(c, attempt + [(NAME, real)]))
        no_fee = run(income=0, late=3)
        marked = ctx.report_plan(c, no_fee)
        for panel in build_components(NAME, marked):
            self.assertIn("第8轮先付0块，题设为5块。", panel["note"])
        self.assertNotIn("_payment_difference", no_fee)
        self.assertNotIn("题设为", build_components(NAME, ctx.report_plan(c, real))[0]["note"])
        self.assertTrue(ctx.inspect(c, [(NAME,run(income=0,late=3)), (NAME,run(income=0,due=5))]))
        self.assertFalse(ctx.inspect(c, [(NAME,run(income=0,due=5,late=3,extra=1))]))
        impossible = run(income=0,due=15,late=3)
        self.assertFalse(impossible["feasible"])
        self.assertTrue(ctx.inspect(c, [(NAME, impossible)]))
        high = ctx.anchors(ask.replace("先交5", "先交15").replace("利滚利", "只结转本金"))
        self.assertFalse(ctx.inspect(high, [(NAME, impossible)]))

    def test_both_turns_must_have_the_requested_reserve(self):
        from stronghold import round_context as ctx
        q = ("第7轮5块，四本不升，可锁店。第8轮共给4块，普通清零，"
             "两轮各至多手刷两次、各要留一块。两轮内买齐初雪灵知机会如何？")
        c = ctx.anchors(q)
        for x,y in product((0,1),repeat=2):
            p = hunt(**pair(round_no=7,deadline=8,budget=5,caps=[2,2],
                            steps=[dict(round_no=7,reserve=x),dict(round_no=8,income=4,reserve=y)]))
            self.assertEqual(bool(ctx.inspect(c, [(NAME, p)])), (x,y)!=(1,1))
            self.assertEqual(bool(ctx.report_plan(c, p).get("_condition_comparison")), (x,y)!=(1,1))

    def _payment_case(self, wallet=7, due=5, economy="利滚利", **changes):
        options = pair(budget=wallet, initial_free=0, caps=0, offers=["初雪","灵知"], economy=economy,
                       steps=[dict(round_no=7,income=0,due=due,late=3)])
        return hunt(**dict(options,**changes))

    def test_funding_times_separate_today_opening_and_late_cash(self):
        p = self._payment_case(2,0,"普通",steps=[dict(round_no=7,income=6,reserve=1)],funding_times=True)
        self.assertEqual(p["probability"],0)
        self.assertEqual([r["extra"] for r in p["funding_times"]],
                         [[None,1,1],[1,None,None],[1,None,None],[4,None,None]])
        table = build_components(NAME,p)[0]
        self.assertTrue(table["id"].startswith("finish-funding-"))
        self.assertIn("补钱",table["title"])
        self.assertIn("先买任一张",str(table))
        before = self._payment_case(7,5,"只结转",funding_times=True)
        lock,one,other,both = before["funding_times"]
        self.assertEqual(lock["extra"],[1,1,1])
        self.assertEqual(one["extra"],[1,1,None])
        self.assertEqual(other["extra"],one["extra"])
        self.assertEqual(both["extra"],[4,4,None])
        self.assertIn("先交5块",str(build_components(NAME,before)[0]))
        self.assertIn("能买人，不能付这5块",str(build_components(NAME,before)[0]))
        self.assertIn("下轮不用先交钱",table["note"])
        self.assertNotIn("funding_times",self._payment_case())

    def test_funding_times_reprice_interest_and_the_actual_first_payment(self):
        p = self._payment_case(8,6,"利滚利",funding_times=True)
        self.assertEqual([r["extra"] for r in p["funding_times"]],
                         [[0,0,0],[0,0,0],[0,0,0],[3,4,None]])
        p = self._payment_case(2,5,"利滚利",funding_times=True)
        self.assertFalse(p["feasible"])
        self.assertNotIn("payment_options",p)
        self.assertEqual(p["funding_times"][0]["extra"],[5,6,None])
        self.assertEqual(p["shortfall"],3)
        self.assertTrue(build_components(NAME,p)[0]["id"].startswith("finish-funding-"))
        p = self._payment_case(2,0,"普通",funding_times=True,
                              steps=[dict(round_no=6,due=4,late=10),dict(round_no=7,income=6)])
        self.assertEqual([r["extra"] for r in p["funding_times"]],[[2,None,None]]*4)

    def test_funding_times_keep_the_names_of_different_price_pairs(self):
        p = self._payment_case(3,0,"普通",steps=[dict(round_no=7,income=3)],
                               purchase_prices={"初雪":2,"灵知":4}, funding_times=True)
        rows = p["funding_times"]
        self.assertEqual([r["extra"] for r in rows],[[None,3,3],[None,1,1],[1,None,None],[3,None,None]])
        self.assertEqual(rows[2]["now"],["灵知"])
        table = build_components(NAME,p)[0]
        self.assertEqual(len(table["rows"]),4)
        self.assertIn("先买灵知",str(table))
        self.assertIn("先买初雪",str(table))
        for change in (dict(allow_freeze=False),dict(offers=["初雪"]),dict(deadline=8),
                       dict(max_level=5,upgrade_price=1),dict(routes=[["初雪"],["灵知"]])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self._payment_case(**change,funding_times=True)
        for bad in (1, [],"是"):
            with self.assertRaises(ValueError):
                self._payment_case(funding_times=bad)

    def test_funding_times_followup_keeps_known_bills(self):
        from stronghold import round_context as ctx
        q = "卫戍MATK，四本第6轮手上7块，已见初雪和灵知，可锁整排。只结转本金，满池，禁止手刷。第7轮没有新发基础资金，先交5才能再领3。第7轮结束前能买齐两张吗？"
        text = "这两张都要拿到，现在补钱、下轮先交之前补钱，和交完再给，分别最少得补几块？"
        self.assertTrue(ctx.refers_to_plan(text,[q]))
        c = ctx.anchors(text,[q])
        self.assertIn("funding_times",ctx.guide(c))
        args = dict(round_no=6,deadline=7,budget=7,level=4,ban_code="MATK",routes=[["初雪","灵知"]],economy="只结转")
        parsed = json.loads(ctx.with_constraints(json.dumps(args),c))
        self.assertTrue(parsed["funding_times"])
        reverse = json.loads(ctx.with_constraints(json.dumps(dict(args,routes=[["灵知","初雪"]])),c))
        self.assertTrue(reverse["funding_times"])
        for changed in (dict(offers=[]),dict(allow_freeze=False),dict(deadline=8),dict(routes=[["初雪","蓝毒"]])):
            params = json.loads(ctx.with_constraints(json.dumps(dict(args,**changed)),c))
            self.assertNotIn("funding_times",params)
        self.assertEqual(parsed["steps"],[dict(round_no=7,income=0,due=5,late=3)])
        p = hunt(**parsed)
        self.assertFalse(ctx.inspect(c,[(NAME,p)]))
        self.assertIn("补钱",ctx.finish_note([(NAME,p)],c))
        trial = json.loads(ctx.with_constraints(json.dumps(dict(args,steps=[dict(round_no=7,due=4)])),c))
        self.assertEqual(trial["steps"][0]["due"],4)
        for negative in ("新一局，现在补钱还是下轮补钱？","不要算怎么补钱，能买齐吗？",
                         "我补了1块钱，别的照旧。","下一轮先给1块还是送一次免刷？"):
            self.assertNotIn("补钱时点",ctx.anchors(negative,[q]),negative)
        self.assertNotIn("补钱时点",ctx.anchors("换成只买任意一个。",[q,text]))

    def test_visible_pair_interest_is_earned_after_paying_for_the_first_card(self):
        from stronghold import round_context as ctx
        for wallet,due,interest in ((7,5,1),(8,6,1)):
            p = self._payment_case(wallet,due)
            options = p.get("payment_options",[])
            self.assertEqual(len(options),4)
            lock,one,other,both = options
            self.assertEqual((lock["keep"],lock["interest"],lock["opening"],lock["spare"]),
                             (wallet,interest,wallet+1,0))
            for early in (one,other):
                self.assertEqual((early["keep"],early["left"],early["interest"]),(5,wallet-3,wallet-7))
                self.assertEqual(early["opening"],4 if wallet==7 else 6)
                self.assertEqual(early["failed_at"],"先付" if wallet==7 else "")
                self.assertEqual(early["shortfall"],8-wallet)
            self.assertEqual(both["failed_at"],"先付")
            self.assertIn("至少留",ctx.finish_note([(NAME,p)]))
            self.assertIn("满5块",str(build_components(NAME,p)))
            plain = self._payment_case(wallet,due,"只结转")
            skip,one,other,_ = plain["payment_options"]
            self.assertEqual((skip["keep"],skip["failed_at"],skip["shortfall"]),(wallet+1,"补买",1))
            self.assertEqual((one["keep"],one["failed_at"],one["shortfall"]),(due,"先付",1))
            self.assertEqual((other["opening"],other["interest"]),(wallet-3,0))

    def test_different_prices_require_the_expensive_card_first_when_money_expires(self):
        from stronghold import round_context as ctx
        args = dict(steps=[dict(round_no=7,income=3)],purchase_prices={"初雪":2,"灵知":4})
        failed = self._payment_case(3,0,"普通",**args)
        self.assertEqual(failed["probability"],0)
        self.assertEqual([r["shortfall"] for r in failed.get("payment_options",())],[3,1,1,3])
        good = self._payment_case(4,0,"普通",**args)
        self.assertEqual(good["probability"],1)
        options = good["payment_options"]
        self.assertEqual([row["now"] for row in options if not row["failed_at"]],[["灵知"]])
        self.assertIsNone(options[1]["keep"])
        self.assertEqual(options[2]["keep"],0)
        self.assertEqual(options[2]["spare"],0)
        self.assertIn("先买灵知",ctx.finish_note([(NAME,good)]))
        title = next(t for t in build_components(NAME,failed) if t["id"].startswith("finish-payment-"))
        self.assertIn("灵知",str(title["rows"]))
        self.assertIn("补买差1块",str(title["rows"]))
        self.assertIn("本轮差1块",str(title["rows"]))

    def test_both_rounds_keep_their_reserves_and_only_actual_interest_is_credited(self):
        data = self._payment_case(12,steps=[dict(round_no=6,due=4,late=2,spend=1,reserve=2),
                                           dict(round_no=7,income=1,due=4,late=3,spend=1,reserve=1)])
        options = data.get("payment_options",[])
        self.assertTrue(options)
        line = next(t for t in build_components(NAME,data) if t["id"].startswith("finish-payment-"))
        self.assertIn("第6轮先交4块，再领2块，另付1块，买人前有9块",line["note"])
        lock,one,_,both = options
        self.assertEqual((lock["left"],lock["keep"],lock["spare"]),(9,7,2))
        self.assertEqual((one["left"],one["keep"],one["spare"]),(6,5,1))
        self.assertEqual((both["left"],both["keep"],both["spare"]),(3,3,0))
        self.assertEqual((both["opening"],both["interest"]),(4,0))
        self.assertEqual((lock["available"],one["available"],both["available"]),(8,5,1))

    def test_locked_pair_does_not_require_redrawing_exhausted_names(self):
        p = self._payment_case(taken={"初雪":36,"灵知":32})
        self.assertTrue(p.get("payment_options"))
        self.assertEqual(p["probability"],1)
        for change in (dict(offers=["初雪"]),dict(allow_freeze=False),
                       dict(routes=[["初雪"],["灵知"]]),dict(routes=[["初雪","灵知"],["角峰","蓝毒"]]),
                       dict(deadline=8),dict(max_level=5,upgrade_price=1),dict(budget=1)):
            trial = self._payment_case(**change)
            self.assertNotIn("payment_options",trial,change)
            self.assertNotIn("finish-payment-",str(build_components(NAME,trial)))

    def test_late_cash_cannot_precede_a_mandatory_payment_in_a_lock_plan(self):
        args = dict(steps=[dict(round_no=7,income=0,due=5,late=20)])
        p = self._payment_case(7,5,"只结转",**args)
        self.assertTrue(p.get("payment_options"))
        lock,one,other,both = p["payment_options"]
        self.assertEqual((lock["spare"],lock["keep"]),(2,5))
        self.assertEqual((one["failed_at"],one["shortfall"],one.get("available")),("先付",1,None))
        self.assertEqual(both["shortfall"],4)
        self.assertIn("先付差1块",str(build_components(NAME,p)))

    def test_visible_pair_prices_survive_a_budget_correction_and_control_runs(self):
        from stronghold import round_context as ctx
        q = "联合终极 MATK 第6轮四本不升级，手上3块。店里有初雪和灵知，初雪买价2块，灵知买价4块。普通清零，可锁店，满池，两轮禁止手刷，下轮只给3块。第7轮末买齐这两人稳吗？"
        args = dict(round_no=6,deadline=7,level=4,budget=3,ban_code="MATK",steps=[dict(round_no=7,income=3)],
                    routes=[["初雪","灵知"]])
        prices = {"初雪":2,"灵知":4}
        for text in ("初雪买价2块，灵知买价4块","灵知和初雪买价分别为4块和2块",
                     "灵知四块一张、初雪两块一张","初雪和灵知，售价分别是2块、4块"):
            first = q.replace("初雪买价2块，灵知买价4块",text)
            c = ctx.anchors(first)
            self.assertEqual(c.get("指定买价"),prices,text)
            self.assertEqual(c.get("economy"),"普通")
            bound = json.loads(ctx.with_constraints(json.dumps(args),c))
            self.assertEqual(bound["purchase_prices"],prices)
            p = run_local_tool(NAME,bound)
            self.assertEqual(p["probability"],0)
            self.assertFalse(ctx.inspect(c,[(NAME,p)]))
            for trial in ({},{"初雪":3,"灵知":3},{"初雪":4,"灵知":2},{"灵知":4}):
                control = json.loads(ctx.with_constraints(json.dumps(dict(args,purchase_prices=trial)),c))
                self.assertEqual(control["purchase_prices"],trial)
                value = run_local_tool(NAME,control)
                self.assertIn("买价",ctx.inspect(c,[(NAME,value)]))
                self.assertTrue(ctx.report_plan(c,value)["_condition_comparison"])
                for order in ((p,value),(value,p)):
                    calls = [(NAME,v) for v in order]
                    self.assertFalse(ctx.inspect(c,calls))
                    self.assertIn("初雪2块",ctx.finish_note(calls,c))
            updated = ctx.anchors("更正，手里实际是4块，别的照旧。",[first])
            result = run_local_tool(NAME,json.loads(ctx.with_constraints(json.dumps(dict(args,budget=4)),updated)))
            self.assertEqual((result["best_first"],result["probability"]),("买灵知",1))
            self.assertFalse(ctx.inspect(updated,[(NAME,result)]))

    def test_pair_price_scope_excludes_questions_alternatives_and_new_sessions(self):
        from stronghold import round_context as ctx
        q = "联合终极 MATK 第6轮四本不升级，手上3块。店里有初雪和灵知，初雪买价2块，灵知买价4块。普通清零，可锁店，满池，两轮禁止手刷，下轮只给3块。第7轮末买齐这两人稳吗？"
        for text in ("初雪买价2块，灵知买价4块吗？","假如初雪买价2块，灵知买价4块",
                     "初雪买价2块，灵知买价4块还是3块","初雪剩2块，灵知剩4块",
                     "初雪和灵知各带2块和4块","圣聆初雪买价2块，灵知买价4块",
                     "初雪买价2块，灵知买价61块","初雪买价2块，灵知买价4块，灵知买价3块"):
            c = ctx.anchors(q.replace("初雪买价2块，灵知买价4块",text))
            self.assertNotIn("指定买价",c,text)
        for update in ("两人都恢复原价。","两张改回常规价，其他不变。","新一局，这回按原价。"):
            self.assertNotIn("指定买价",ctx.anchors(update,[q]),update)
        self.assertEqual(ctx.anchors("更正，初雪买价改为3块，其他不变。",[q])["指定买价"],{"初雪":3,"灵知":4})
        self.assertEqual(ctx.anchors("灵知恢复正常价。",[q])["指定买价"],{"初雪":2})
        self.assertEqual(ctx.anchors("初雪和灵知的买价分别是3块和3块。",[q])["指定买价"],{"初雪":3,"灵知":3})

    def test_pair_price_in_one_sentence_is_separate_from_a_question_about_the_prices(self):
        from stronghold import round_context as ctx
        head = "MATK，第6轮四本，手上3块，店里有初雪和灵知，普通清零，下轮3块，可锁店，两轮都不手刷，"
        pair_price = "初雪买价2块，灵知买价4块"
        for end in ("，第7轮末能买齐这两人吗？","，能不能买齐这两人？","，买齐这两人稳吗？"):
            question = head + pair_price + end
            self.assertEqual(ctx.anchors(question).get("指定买价"),{"初雪":2,"灵知":4})
        for words in ("如果"+pair_price,"不是"+pair_price,pair_price+"吗",pair_price+"还是3块"):
            question = head + words + "，第7轮末买齐这两人稳吗？"
            self.assertNotIn("指定买价",ctx.anchors(question),words)

    def test_two_visible_names_in_sentence_or_followup_are_not_a_fresh_shop(self):
        from stronghold import round_context as ctx
        options = dict(round_no=6,deadline=7,budget=2,level=4,ban_code="MATK",
                       routes=[["初雪","灵知"]],steps=[dict(round_no=7,income=6)])
        for visible,targets in (("已见初雪和灵知","买齐两张"),("初雪灵知各一张已经在店里","买齐这两人"),
                                ("商店里有初雪和灵知","买齐他们"),("眼前已经见到灵知与初雪","买齐这两张")):
            q = f"MATK第6轮四本手上2块，{visible}，普通清零，两轮都不能手刷，可锁店，下轮只发6块。第7轮结束前能{targets}吗？"
            for c in (ctx.anchors(q),ctx.anchors("还是要买齐，其他照旧。",[q])):
                bound = json.loads(ctx.with_constraints(json.dumps(options),c))
                self.assertEqual(bound.get("offers"),["初雪","灵知"],q)
                answer = run_local_tool(NAME,bound)
                self.assertEqual(answer["probability"],1)
                self.assertFalse(ctx.inspect(c,[(NAME,answer)]))
                for offers in ([],["灵知"],["初雪"]):
                    control = dict(options,offers=offers)
                    kept = json.loads(ctx.with_constraints(json.dumps(control),c))
                    self.assertEqual(kept.get("offers"),offers)
                    trial = run_local_tool(NAME,kept)
                    self.assertTrue(ctx.inspect(c,[(NAME,trial)]))
                    self.assertTrue(ctx.report_plan(c,trial)["_condition_comparison"])
                    self.assertFalse(ctx.inspect(c,[(NAME,answer),(NAME,trial)]))

    def test_hypothetical_or_unseen_pair_does_not_create_two_displayed_cards(self):
        from stronghold import round_context as ctx
        for clause in ("没见过初雪和灵知","如果已见初雪和灵知","队友已见初雪和灵知",
                       "假如初雪灵知各一张已经在店里","初雪灵知各一张已经在店里吗？",
                       "初雪和灵知各一张还不在店里","上轮已见初雪和灵知","已见初雪和灵知还有蓝毒"):
            c = ctx.anchors(f"第6轮四本手里2块，{clause}。下轮只给6块，能锁店，买齐他们吗？")
            self.assertFalse(c.get("双人商店",{}).get("眼前"),clause)

    def test_payment_shortfall_separates_due_before_income_from_saving(self):
        from stronghold import round_context as ctx
        setup = pair(budget=7, initial_free=0, caps=0, offers=["初雪","灵知"],
                     steps=[dict(round_no=7, income=0, due=5, late=3)])
        principal = hunt(**setup, economy="只结转")
        interest = hunt(**setup, economy="利滚利")
        self.assertEqual((principal["probability"], interest["probability"]), (0,1))
        self.assertNotIn("payment_gap",interest)
        gap = principal["payment_gap"]
        self.assertIn("最多只有4块，付不起先交的5块",gap)
        self.assertIn("先交5块，再领3块，可用5块",gap)
        self.assertIn("差1块",gap)
        self.assertIn(gap,build_components(NAME,principal)[0]["note"])
        self.assertIn(gap,ctx.finish_note([(NAME,principal)]))
        q = "第6轮四本手上7块，利滚利，禁止手刷。下轮先交5才能再领3，能买齐两人吗？"
        changed = ctx.anchors("条件改成只结转本金，其他一样。",[q])
        self.assertTrue(ctx.inspect(changed,[(NAME,interest)]))
        self.assertFalse(ctx.inspect(changed,[(NAME,principal)]))
        self.assertNotIn("economy",ctx.anchors("比较利滚利和只结转。",[q]))
        neither = hunt(**dict(setup,steps=[dict(round_no=7,income=10)],budget=2,allow_freeze=False,
                              taken={"初雪":36,"灵知":32}))
        self.assertEqual(neither["probability"],0)
        self.assertNotIn("payment_gap",neither)

    def test_reserve_is_recorded_and_comparisons_are_distinct_from_the_new_plan(self):
        from stronghold import round_context as ctx
        setup = pair(budget=2, initial_free=0, caps=0, offers=["初雪","灵知"])
        full, need_one = [hunt(**dict(setup,steps=[dict(round_no=7,income=6,reserve=n)])) for n in (0,1)]
        self.assertEqual((full["probability"],need_one["probability"]), (1,0))
        q = "第6轮四本手里2块，下轮总收入6块，满池可锁，两轮都不手刷。第7轮末能买齐两人吗？"
        c = ctx.anchors("更正，第7轮最后还必须留1块，能把两人都买下吗？",[q])
        self.assertIn("还要留1块，可用5块",need_one["payment_gap"])
        self.assertIn("差1块",need_one["payment_gap"])
        self.assertIn("最便宜的一张也要3块",need_one["payment_gap"])
        self.assertFalse(ctx.inspect(c,[(NAME,need_one)]))
        self.assertTrue(ctx.report_plan(c, full)["_condition_comparison"])
        self.assertIs(ctx.report_plan(c, need_one), need_one)
        self.assertFalse(ctx.anchors("第7轮最后留1块买人。",[q]).get("未来必做候选"))

    def test_no_cash_shortfall_proof_if_any_split_allows_the_pair(self):
        from stronghold.round_finish import _payment_gap
        # Independently try all four assignments to an early or late purchase.
        seen = 0
        for mode, prices, wallet, income, due, late, reserve in product(
                ("普通","只结转","利滚利"), ((0,2),(1,4),(3,3)), range(8), (0,2,5), (0,3), (0,2), (0,1)):
            p = Plan(round_no=4, deadline=5, budget=wallet, level=4, economy=mode,
                     steps=[dict(round_no=5, income=income, due=due, late=late, reserve=reserve)])
            def possible(choices, cost):
                current = wallet - sum(x for i,x in enumerate(cost) if choices[i])
                if current < 0:
                    return False
                start = income if mode == "普通" else income+current+int(mode=="利滚利" and current>=5)
                return start >= due and start-due+late >= reserve+sum(x for i,x in enumerate(cost) if not choices[i])
            if not possible([],[]):
                continue
            msg = _payment_gap(p, ("甲","乙"), {k:dict(price=n) for k,n in zip("甲乙",prices)})
            if msg:
                seen += 1
                self.assertFalse(any(possible(early, prices) for early in product((0,1),repeat=2)),msg)
        self.assertGreater(seen,100)

    def test_ordered_slots_lock_cash_and_adaptive_substitutes(self):
        for stock, groups, shown, limit, source in (
            ("AABZ", ["AB"], "AZ", 2, None), ("ABBZ", ["AB"], "AA", 2, "A"),
            ("ABCD", ["AB","CD"], "DZ", 3, None), ("ABCZ", ["AB","AC"], "A", 2, "A"),
            ("ABCD", ["AB","CD"], "AC", 2, None), ("BCD", ["AB", "C"], "AZ", 2, None),
            ("AABB", ["A", "B"], "", 2, None)):
            names = set("".join(groups))
            prices = {n: 1 + int(n in "AC") for n in names}
            details = {n:dict(price=prices[n]) for n in names}
            market = {4:(len(stock), 2, {n:stock.count(n) for n in names})}
            family = {"A", "B", "Z"} if source else set()
            effect = (source, family, {4:sum(n in family for n in stock)}) if source else None
            for budget, income, free in ((1,2,1),(2,3,0),(3,2,1)):
                for lock in (False, True):
                    with self.subTest(stock=stock, shown=shown, lock=lock, budget=budget):
                        p = Plan(round_no=4, deadline=5, budget=budget, initial_free=free,
                                 level=4, steps=[dict(round_no=5, income=income)])
                        v = _policy(p, {4:1,5:1}, market, details, [tuple(g) for g in groups],
                                    list(shown), 2-len(shown), lock, limit, effect)
                        expected = exhaustive(stock, prices, groups, shown, budget, income, 1, free, lock,
                                              limit, source, family)
                        self.assertAlmostEqual(v["probability"], float(expected), places=13)

    def test_current_match_and_single_round_reduction(self):
        for money in (3, 5, 7, 12):
            common = dict(level=6, budget=money, routes=[["魔王","妮芙"],["真理","折桠"]], offers=["魔王"])
            with match_scope("GCSF"):
                base = plan_shop_finish(**common, free_refreshes=1)
                now = hunt(**common, round_no=8, deadline=8, initial_free=1)
                self.assertEqual(now["ban_code"], "GCSF")
                self.assertAlmostEqual(now["probability"], base["probability"], places=13)
                with self.assertRaises(ValueError):
                    hunt(**common, round_no=8, deadline=9, ban_code="MATK")

    def test_pool_after_purchase_uses_remaining_stock_and_upgrade(self):
        from stronghold import round_context as ctx
        args = dict(ban_code="MATK", level=3, round_no=5, deadline=6, budget=3, target=4,
                    upgrade_price=1, by_opening=True, offers=["角峰"],routes=[["角峰","蓝毒"]],
                    steps=[dict(round_no=6,income=3)],caps=0)
        for occupied in (0,23,24):
            v = hunt(**args,taken={"角峰":occupied})
            buy = next(a for a in v["first"] if a["buy"] == ["角峰"])
            removed = min(occupied+1,24)
            self.assertEqual(buy["stock_after_buy"], {3:1288-removed,4:1736-removed})
            self.assertIn(f"4本剩{1736-removed}份",ctx.finish_note([(NAME,v)]))
            self.assertIn(f"4本{1736-removed}份", build_components(NAME,v)[0]["note"])
            self.assertFalse(any("stock_after_buy" in a for a in v["first"] if not a["buy"]))

    def test_group_advice_and_visible_ledger_use_actual_credits(self):
        from stronghold import round_context as ctx
        c = ctx.anchors("联合终极 MATK，6轮和7轮各4块，四本，禁止手刷，能买齐两张吗？")
        args = dict(ban_code="MATK",level=4,round_no=6,deadline=7,budget=4,caps=0,
                    offers=["角峰"],routes=[["角峰","蓝毒"]])
        actual = hunt(**args,steps=[dict(round_no=7,income=4)])
        stale = hunt(**args)
        self.assertEqual(actual["credits"],{"7":4})
        self.assertEqual(stale["credits"],{"7":10})
        self.assertTrue(ctx.inspect(c,[(NAME,stale)]))
        self.assertFalse(ctx.finish_note([(NAME,stale)],c))
        both = [(NAME,actual),(NAME,stale)]
        self.assertFalse(ctx.inspect(c,both))
        self.assertIn("7轮新发4",ctx.finish_note(both,c))
        self.assertIn("第7轮4块",build_components(NAME,actual)[0]["note"])
        self.assertIn("有放回",ctx.finish_review(c,both,"按无放回抽"))
        self.assertFalse(ctx.finish_review(c,both,"普通店有放回抽，买后扣库存。"))
        self.assertIn("清零",ctx.finish_review(c,both,"普通经济，余钱不清零"))
        self.assertIn("有放回",ctx.finish_review(c,both,"至少一张为1 − C(1707,5)/C(1735,5)"))
        self.assertFalse(ctx.finish_review(c,both,"至少一张为1 − (1 − 28/1735)^5"))
        self.assertIn("整排",ctx.finish_review(c,both,"锁店只会保留未售目标。"))
        self.assertIn("无条件",ctx.finish_review(c,both,"所以能锁就锁"))
        self.assertFalse(ctx.finish_review(c,both,"并非无放回，余钱不能结转到下一轮，不要能锁就锁。"))

    def test_finish_requires_one_result_matching_all_rounds(self):
        from stronghold import round_context as ctx
        c = ctx.anchors("联合终极 MATK，6轮和7轮各4块，四本，禁止手刷，能买齐角峰和蓝毒吗？")

        def trial(cash, income, caps=0):
            return NAME, hunt(ban_code="MATK", level=4, round_no=6, deadline=7, budget=cash, caps=caps,
                              offers=["角峰"], routes=[["角峰","蓝毒"]], steps=[dict(round_no=7, income=income)])

        actual = trial(4,4)
        wrong = [trial(4,2), trial(1,4), trial(4,4,[0,1])]
        self.assertAlmostEqual(actual[1]["probability"], 1-(1-28/1735)**5)
        self.assertTrue(ctx.inspect(c, wrong))
        self.assertFalse(ctx.finish_note(wrong,c))
        for rows in ([actual,*wrong], [*wrong,actual]):
            self.assertFalse(ctx.inspect(c,rows))
            self.assertIn("6轮现有4，7轮新发4",ctx.finish_note(rows,c))
            self.assertIn("7.81%",ctx.finish_note(rows,c))

    def test_future_free_roll_counts_in_multi_target_advice(self):
        from stronghold import round_context as ctx
        c = ctx.anchors("第6轮四本手里2块，联合终极 MATK，现在买角峰，下轮只给3块，下轮会新发一次免费刷，"
                        "不能锁，下轮手刷最多一次，能买齐角峰蓝毒吗？")
        def trial(grant):
            return NAME, hunt(ban_code="MATK", level=4, round_no=6, deadline=7, budget=2, caps=[0,1],
                              allow_freeze=False, offers=["角峰"], routes=[["角峰","蓝毒"]],
                              steps=[dict(round_no=7,income=3,free=grant)])
        yes, no = trial(1), trial(0)
        self.assertAlmostEqual(no[1]["probability"], 1-(1-28/1735)**5)
        self.assertAlmostEqual(yes[1]["probability"], 1-(1-28/1735)**10)
        self.assertEqual(yes[1]["free_grants"], {"7":1})
        self.assertIn("第7轮新领1次免费", build_components(*yes)[0]["note"])
        self.assertTrue(ctx.inspect(c,[no]))
        self.assertFalse(ctx.inspect(c,[yes,no]))
        self.assertIn("15.02%",ctx.finish_note([yes,no],c))
        original = "第6轮四本手里2块，下轮会新发一次免费刷，不能锁，下轮手刷最多一次，怎么能买齐两人？"
        changed = ctx.anchors("下轮不再送免费刷，照旧限一次。",[original])
        self.assertEqual(changed["题设新领免费次数"],{7:0})
        self.assertTrue(ctx.inspect(changed,[yes]))
        self.assertFalse(ctx.inspect(changed,[no,yes]))
        self.assertIn("7.81%",ctx.finish_note([no,yes],changed))

    def test_free_grant_update_does_not_authorize_earlier_rolls(self):
        from stronghold import round_context as ctx
        first = ("MATK第9轮五本，手里3块，不能锁。普通清零。本轮不手刷，下轮只发2块，"
                 "下一轮会送一次免费刷，手刷上限一次。第10轮末买齐两人吗？")
        c = ctx.anchors("更正，下轮不再送免费刷，其他照旧。",[first])
        self.assertEqual(c["手刷上限"],{9:0,10:1})
        self.assertIn("[0, 1]",ctx.guide(c))
        args = dict(ban_code="MATK",level=5,round_no=9,deadline=10,budget=3,
                    allow_freeze=False, offers=["哈洛德"], routes=[["哈洛德","野鬃"]],
                    steps=[dict(round_no=10,income=2)])
        wrong = NAME,hunt(caps=1,**args)
        correct = NAME,hunt(caps=[0,1],**args)
        self.assertTrue(ctx.inspect(c,[wrong]))
        self.assertFalse(ctx.inspect(c,[correct,wrong]))
        self.assertIn("余钱过轮清零",build_components(*correct)[1]["note"])
        self.assertIn("清零",ctx.finish_review(c,[correct],"留4块带进第10轮"))
        self.assertFalse(ctx.finish_review(c,[correct],"留4块不能带进第10轮"))
        self.assertNotIn("手刷上限",ctx.anchors("第7轮四本手里两块，下轮手刷最多一次吗？想买齐两人。"))
        self.assertEqual(ctx.anchors("本轮改成允许手刷两次。",[first])["手刷上限"],{9:2,10:1})

    @staticmethod
    def _last_shop(**changes):
        args = dict(round_no=6, deadline=7, level=4, ban_code="MATK", budget=3,
                    routes=[["角峰","蓝毒"]], offers=["角峰"], steps=[dict(round_no=7,income=3)],
                    purchase_prices={"角峰":3}, allow_freeze=False, caps=0)
        return dict(args, **changes)

    def test_next_option_missing_steps_and_other_trials_stay_distinct(self):
        from stronghold import round_context as ctx
        first = "MATK第6轮四本3块，眼前有角峰。第7轮总收入3块，下轮送一次免费刷。普通清零，不锁，两轮都不手刷。买齐角峰和蓝毒的概率？"
        question = "下一轮送一次免费刷还是多给一块，哪个划算？"
        c = ctx.anchors(question,[first])
        opts = dict(free=1, cash=1)
        self.assertEqual(c["次轮对照"],opts)
        raw = self._last_shop(steps=[],compare_next=opts)
        raw.pop("purchase_prices")
        params = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(params["steps"],[dict(round_no=7,income=3,free=1)])
        p = hunt(**params)
        self.assertFalse(ctx.report_plan(c,p).get("_condition_comparison"))
        self.assertIn("各项相对原条件",ctx.finish_note([(NAME,p)],c))
        for option in (None,dict(cash=2,free=1),dict(cash=1,free=1,combine=True)):
            params["compare_next"] = option
            trial = hunt(**params)
            marked = ctx.report_plan(c,trial)
            self.assertTrue(marked.get("_condition_comparison"))
            self.assertIn("选项",marked["_funding_difference"])
            self.assertNotIn("各项相对原条件",ctx.finish_note([(NAME,trial)],c))
        for line in ("下轮本来就送一次免刷，多给1块还是放宽上限？","下轮多给1块还是送一次免刷，先付两块。",
                     "下轮多给1块还是送一次免刷，改成可以买两个人吗？","下轮多给1块还是多给2块，还是送一次免刷？"):
            self.assertNotIn("次轮对照",ctx.anchors(line,[first]),line)

    def test_next_choices_reconsider_the_first_buy_and_lock(self):
        a = self._last_shop(offers=["角峰","砾"], routes=[["角峰","蓝毒"],["砾","初雪"]],
                            purchase_prices={"初雪":4}, on_gain=False, compare_next={"cash":1,"free":1})
        cases = hunt(**a)["next_options"]
        for row,action,count in zip(cases,["买角峰","买砾","买角峰"],[28,36,28]):
            self.assertEqual(row["first"],action)
            self.assertAlmostEqual(row["probability"],float(1-Fraction(1735-count,1735)**5))
        locked = self._last_shop(offers=["角峰","蓝毒"], allow_freeze=True, purchase_prices={},
                                 steps=[dict(round_no=7,income=4)], compare_next={"cash":1,"free":1})
        before,cash,free = hunt(**locked)["next_options"]
        self.assertEqual([r["probability"] for r in (before,cash,free)],[1.,1.,1.])
        self.assertTrue(before["first"].startswith("买"))
        self.assertEqual(cash["first"],"锁店")
        self.assertEqual(before["first"],free["first"])

    def test_extra_money_and_permission_can_need_each_other(self):
        a = self._last_shop(compare_next=dict(cash=1, cap=1, combine=True))
        original = json.dumps(a)
        p = hunt(**a)
        self.assertEqual(json.dumps(a), original)
        self.assertEqual(p["caps"], 0)
        self.assertEqual(p["credits"], {"7":3})
        choices = p["next_options"]
        self.assertEqual([r["change"] for r in choices], [{},{"cash":1},{"cap":1},{"cash":1,"cap":1}])
        for r,slots in zip(choices,[5,5,5,10]):
            self.assertEqual(r["first"],"买角峰")
            self.assertAlmostEqual(r["probability"],float(1-Fraction(1707,1735)**slots))
            self.assertEqual(sum(x["fresh"] for x in r["draws"]),slots)
            self.assertTrue(all(x["total"] == 1735 for x in r["draws"]))
        self.assertAlmostEqual(choices[3]["points"],7.202475784255073)
        table = build_components(NAME,json.loads(json.dumps(p)))[0]
        self.assertTrue(table["id"].startswith("finish-next-"))
        self.assertIn("7.20",str(table))
        self.assertIn("上限",str(table))
        self.assertNotIn("锁店",str(table["rows"]))
        self.assertNotIn("next_options",hunt(**self._last_shop()))

    def test_extra_free_roll_respects_cap_price_and_original_grant(self):
        args = dict(round_no=9, deadline=10, level=5, ban_code="MATK", budget=3, on_gain=False,
                    routes=[["哈洛德","野鬃"]], offers=["哈洛德"], steps=[dict(round_no=10,income=2)],
                    allow_freeze=False, caps=[0,1], compare_next=dict(cash=1,free=1,cap=1))
        p = hunt(**args)
        current,money,free,cap = p["next_options"]
        self.assertEqual(money["probability"],free["probability"])
        self.assertEqual(cap["probability"],current["probability"])
        self.assertEqual(money["draws"][-1]["source"],"付费刷")
        self.assertEqual(free["draws"][-1]["source"],"免费刷")
        self.assertEqual(money["draws"][-1]["total"], 2007)
        args["steps"][0]["free"] = 1
        rows = hunt(**args)["next_options"]
        self.assertEqual(rows[2]["grant"], 2)
        self.assertEqual(rows[2]["points"], 0)
        self.assertEqual(rows[3]["cap"], 2)
        self.assertEqual(rows[3]["points"], 0)

    def test_choice_can_pay_for_new_partners_but_free_does_not_relax_a_ban(self):
        p = hunt(**self._roster_input(caps=[0,0], allow_freeze=False, offers=["魔王"],
                                     steps=[dict(round_no=9,income=3)],
                                     compare_next={"cash":1,"free":1,"cap":1}))
        old, money, free, cap = p["next_options"]
        for row in (old,free,cap):
            self.assertEqual(row["draws"][0]["copies"],128)
            self.assertEqual(row["draws"][0]["total"],2142)
            self.assertEqual(row["probability"],old["probability"])
        self.assertEqual(money["draws"][0]["copies"],160)
        self.assertAlmostEqual(money["points"],5.6553603618)
        self.assertIn("圣聆初雪",str(build_components(NAME,p)[0]))

    def test_next_options_keep_infeasible_bills_separate_from_no_hit(self):
        args = self._last_shop(steps=[dict(round_no=7,income=1,due=2,late=3)],
                               compare_next={"cash":1,"free":1})
        p = hunt(**args)
        old,money,free = p["next_options"]
        self.assertFalse(old["feasible"])
        self.assertTrue(money["feasible"])
        self.assertGreater(money["probability"],0)
        self.assertIsNone(free["probability"])
        self.assertIsNone(money["points"])
        self.assertIn("无法履约",str(build_components(NAME,p)[0]))
        self.assertTrue(build_components(NAME,p)[1]["title"].startswith("原条件"))
        vals = hunt(**self._last_shop(steps=[dict(round_no=7,income=2)],compare_next={"cash":1}))["next_options"]
        self.assertEqual(vals[0]["probability"],0)
        self.assertGreater(vals[1]["points"],0)

    def test_next_option_invalid_inputs_are_not_silent(self):
        for changes in ({"compare_next":{}},{"compare_next":{"unknown":1}},{"compare_next":{"cash":True}},
                        {"compare_next":{"free":0}},{"compare_next":{"cap":1},"caps":None},
                        {"compare_next":{"cap":1},"caps":[0,200]}, {"compare_next":{"cash":1,"combine":"是"}},
                        {"compare_next":{"cash":1},"deadline":6,"steps":[]},
                        {"compare_next":{"free":1},"steps":[dict(round_no=7,free=200)]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                hunt(**self._last_shop(**changes))
        with self.assertRaises(ValueError):
            hunt(round_no=6, deadline=7, budget=4, row_chance=.1, buy_price=3, compare_next={"cash":1})

    def test_next_option_question_keeps_actual_income_and_resets_after_a_choice(self):
        from stronghold import round_context as ctx
        first = "MATK第6轮四本3块，眼前有角峰。第7轮总收入3块，普通清零，不锁，两轮都不手刷。买齐角峰和蓝毒的概率？"
        question = "下一轮送一次免费刷还是多给一块，哪个划算？"
        for line in (question,"下轮多给1块还是送1次免费手刷，选哪个？","下轮多一块钱和一次免刷二选一，买齐率各多少？"):
            self.assertTrue(ctx.refers_to_plan(line,[first]),line)
            c = ctx.anchors(line,[first])
            self.assertEqual(c["题设未来到账"],{7:3})
            self.assertNotIn("题设新领免费次数",c)
            params = json.loads(ctx.with_constraints(json.dumps(self._last_shop()),c))
            self.assertEqual(params["compare_next"],dict(cash=1,free=1))
            self.assertIn("compare_next",ctx.guide(c))
            self.assertNotIn("原条件",c)
        follow = ctx.anchors("改成下轮总收入4块，其他照旧。",[first,question])
        self.assertNotIn("次轮对照",follow)
        self.assertNotIn("题设新领免费次数",follow)
        self.assertEqual(follow["题设未来到账"],{7:4})
        q = "下轮多给一块、手刷上限加一次，分别算和一起算各提升多少？"
        context = ctx.anchors(q,[first])
        self.assertEqual(context["次轮对照"],{"cash":1,"cap":1,"combine":True})
        self.assertTrue(context["禁手刷"])
        for line in ("下轮送一次免费刷。","下一轮确定给4块，也送一次免费刷。",
                     "新一局，下轮多给1块还是送一次免费刷？","下轮多给一块还是两块？"):
            self.assertNotIn("次轮对照",ctx.anchors(line,[first]),line)
        self.assertEqual(ctx.anchors("下轮送一次免费刷。",[first])["题设新领免费次数"],{7:1})

    def _price_followup(self, change="下一轮改给4块，且只在下轮准我手刷一次，无免费，提升多少？"):
        from stronghold import round_context as ctx
        q = ("第6轮四本3块，眼前有角峰。第7轮总收入3块，普通清零，不锁，两轮都不手刷。"
             "只有角峰改成3块一张，蓝毒按普通价，满池。买齐两人的概率？")
        context = ctx.anchors(change, [q])
        args = dict(round_no=6, deadline=7, level=4, ban_code="MATK", budget=3,
                    routes=[["角峰","蓝毒"]], offers=["角峰"])
        return context, args

    def test_one_named_price_survives_followup_and_rejects_other_quotes(self):
        from stronghold import round_context as ctx
        c, args = self._price_followup()
        args.update(steps=[dict(round_no=7,income=4)])
        def bound(**extra):
            return json.loads(ctx.with_constraints(json.dumps(dict(args,**extra)),c))
        self.assertEqual(bound().get("purchase_prices"), {"角峰":3})
        for wrong in ({"角峰":1}, {"蓝毒":3}, {"角峰":3,"蓝毒":1}, {}):
            self.assertEqual(bound(purchase_prices=wrong)["purchase_prices"],wrong)
            v = hunt(**bound(purchase_prices=wrong))
            self.assertIn("买价",ctx.inspect(c,[(NAME,v)]))
            self.assertTrue(ctx.report_plan(c,v)["_condition_comparison"])
        self.assertFalse(ctx.inspect(c,[(NAME,hunt(**bound()))]))
        self.assertNotIn("purchase_prices",bound(routes=[["极光","砾"]], offers=[]))
        for clause in ("只有角峰改成3块一张吗？","只有角峰改成3块一张还是4块？","只有角峰改成3块一张的话呢？"):
            first = "第6轮四本3块，不锁，下轮3块，买齐两人概率？" + clause
            self.assertNotIn("指定买价",ctx.anchors(first))

    def test_changed_conditions_compare_unrounded_chances_not_two_openings(self):
        from stronghold import round_context as ctx
        c,args = self._price_followup()
        runs = []
        for income, cap in ((3,0),(4,[0,1])):
            raw = json.dumps(dict(args, steps=[dict(round_no=7,income=income)]))
            params = json.loads(ctx.with_constraints(raw,c))
            self.assertEqual(params["caps"], cap)
            runs.append((NAME,hunt(**params)))
        before, after = runs
        for results in (runs,runs[::-1],runs+[before,after]):
            tip = ctx.finish_note(results,c)
            self.assertIn("提高7.20个百分点",tip)
            self.assertNotIn("相差15.02个百分点",tip)
            self.assertIn("7.81%",tip)
            self.assertIn("15.02%",tip)
        self.assertIn("原条件",ctx.guide(c))
        self.assertFalse(ctx.finish_change(c,[after]))
        self.assertIn("原条件",ctx.finish_note([after],c))
        self.assertIn("7.20",ctx.finish_review(c,runs,"提高7.21个百分点"))
        self.assertFalse(ctx.finish_review(c,runs,"提高了7.20个百分点"))
        self.assertFalse(ctx.finish_review(c,runs,"增加约7.2个百分点"))
        self.assertIn("提高",ctx.finish_review(c,runs,"降低了7.20个百分点"))

    def test_losing_free_roll_and_no_change_when_cash_was_enough(self):
        from stronghold import round_context as ctx
        q = ("第9轮五本3块，买齐哈洛德和野鬃，店里有哈洛德，不能锁。本轮不手刷，"
             "下轮只发2块，下轮会送一次免费刷，手刷上限一次。")
        c = ctx.anchors("更正，下轮不再送免费刷，其他照旧。少了多少个百分点？",[q])
        def trials(cash):
            return [(NAME,hunt(round_no=9,deadline=10,budget=3,level=5,ban_code="MATK",
                              steps=[dict(round_no=10,income=cash,free=n)],offers=["哈洛德"],
                              routes=[["哈洛德","野鬃"]],allow_freeze=False,caps=[0,1],on_gain=False))
                    for n in (1,0)]
        self.assertIn("降低5.50个百分点",ctx.finish_note(trials(2),c))
        c = ctx.anchors("更正，下轮不再送免费刷，其他照旧。少了多少个百分点？",[q.replace("发2块","发3块")])
        self.assertIn("买齐率不变",ctx.finish_note(trials(3),c))

    def test_only_one_compatible_pair_in_report_and_no_stale_comparison(self):
        from stronghold import round_context as ctx
        from stronghold.report_layout import capture_report, compose_report, record_finish_change
        from stronghold.report_html import report_html_pages
        c,args = self._price_followup()
        def run(new,**options):
            trial = dict(args, steps=[dict(round_no=7,income=3+new)],caps=[0,int(new)],
                         purchase_prices={"角峰":3},allow_freeze=False)
            return NAME,hunt(**dict(trial,**options))
        runs = [run(False),run(True)]
        for v in (run(True,offers=[]),run(True,routes=[["角峰","极光"]]),run(True,taken={"蓝毒":1}),
                  run(True,initial_free=1),run(True,on_gain=False),run(True,allow_freeze=True),
                  run(True,steps=[dict(round_no=7,income=4,reserve=1)])):
            self.assertFalse(ctx.finish_change(c,[runs[0],v]))
        with capture_report(True) as report:
            record_finish_change(ctx.finish_change(c,runs))
            title,lead,items = compose_report(report,"变化","",[])
            self.assertEqual(len(items),1)
            html = "".join(report_html_pages(title,lead,items,""))
            for phrase in ("原条件","更改后","7.81%","15.02%","提高7.20个百分点","第7轮"):
                self.assertIn(phrase,html)
            record_finish_change(ctx.finish_change(c,runs+[run(True,taken={"蓝毒":1}),run(False,taken={"蓝毒":1})]))
            self.assertFalse(report.components)

    def test_do_not_compare_followups_asking_about_first_actions_or_new_targets(self):
        for change in ("下一轮改给4块，分别先买谁机会更大？差几个百分点？",
                       "下轮改给4块，目标改成买到任意一个，提升多少？",
                       "下轮改给4块，不用比较提升多少，只报现在的概率。",
                       "下轮改给4块，能多买几个人？","下轮改给4块，能多多少次手刷？"):
            self.assertNotIn("原条件",self._price_followup(change)[0])

    def test_price_corrections_cancel_old_overrides_and_keep_explicit_calls(self):
        from stronghold import round_context as ctx
        for text in ("改回常规价，其他一样。","角峰改成2块一张。","这次按原价来。","上轮看错了，角峰也是原价。"):
            c,args = self._price_followup(text)
            self.assertNotIn("指定买价",c)
            self.assertNotIn("purchase_prices",json.loads(ctx.with_constraints(json.dumps(args),c)))
        c,_ = self._price_followup("蓝毒仍是普通价，其余一样。")
        self.assertEqual(c["指定买价"],{"角峰":3})
        c,_ = self._price_followup("这次只有蓝毒改成1块一张。")
        self.assertEqual(c["指定买价"],{"蓝毒":1})
        c,_ = self._price_followup("改追另一组，下轮改给4块，提升多少？")
        self.assertNotIn("原条件",c)

    def test_stated_zero_grant_and_mixed_conditions_cannot_make_a_comparison(self):
        from stronghold import round_context as ctx
        c,args = self._price_followup()
        args.update(purchase_prices={"角峰":3},allow_freeze=False)
        def run(credit, caps, free=0):
            return NAME,hunt(**args,steps=[dict(round_no=7,income=credit,free=free)],caps=caps)
        self.assertTrue(ctx.inspect(c,[run(4,[0,1],1)]))
        self.assertFalse(ctx.finish_change(c,[run(3,[0,1]),run(4,0)]))
        self.assertFalse(ctx.finish_change(c,[run(3,0),run(4,[0,1],1)]))
        self.assertTrue(ctx.finish_change(c,[run(3,0),run(4,[0,1])]))
        self.assertFalse(ctx.finish_change(c,[run(3,0,1),run(4,[0,1])]))
        self.assertFalse(ctx.finish_change(c,[run(3,0),("plan_round_hunt",{"error":"无结果"})]))

    def test_followup_retains_no_lock_and_distinguishes_cash_on_each_table(self):
        from stronghold import round_context as ctx
        original = ("第6轮四本3块，眼前有角峰。第7轮总收入3块，普通清零，不锁，两轮都不手刷。"
                    "只有角峰改成3块一张，蓝毒按普通价，满池。买齐两人的概率？")
        c = ctx.anchors("下一轮改给4块，且只在下轮准我手刷一次，无免费。",[original])
        self.assertIs(c["allow_freeze"],False)
        self.assertEqual(c["手刷上限"],{6:0,7:1})
        base = dict(round_no=6,deadline=7,level=4,ban_code="MATK",budget=3,caps=[0,1],
                    routes=[["角峰","蓝毒"]],offers=["角峰"],purchase_prices={"角峰":3})
        for amount in (3,4):
            v = hunt(**base,steps=[dict(round_no=7,income=amount)],allow_freeze=False)
            first,dry = build_components(NAME,v)
            self.assertIn("0次、1次",first["note"])
            self.assertIn(f"第7轮起手{amount}块", dry["title"])
            self.assertNotIn("锁店",str(first["rows"]))
        wrong = hunt(**base,steps=[dict(round_no=7,income=4)])
        self.assertTrue(ctx.inspect(c,[(NAME,wrong)]))
        self.assertFalse(ctx.inspect(c,[(NAME,wrong),(NAME,v)]))
        self.assertFalse(ctx.anchors("第6轮四本3块，下轮买齐，不锁会更好吗？").get("allow_freeze") is False)

    def test_missing_flags_use_stated_limits_but_explicit_trial_is_labelled(self):
        from stronghold import round_context as ctx
        from stronghold.report_layout import capture_report, compose_report, record_components
        from stronghold.report_html import report_html_pages
        first = "第6轮四本3块，眼前角峰，不锁，两轮都不手刷，下轮总收入3块。按时买齐角峰和蓝毒？"
        change = "下轮改给4块，只有下轮允许手刷一次。"
        c = ctx.anchors(change, [first])
        args = dict(round_no=6,deadline=7,level=4,ban_code="MATK",budget=3,
                    steps=[dict(round_no=7,income=4)],routes=[["角峰","蓝毒"]],
                    offers=["角峰"],purchase_prices={"角峰":3})
        current = hunt(**json.loads(ctx.with_constraints(json.dumps(args),c)))
        self.assertIs(current["allow_freeze"],False)
        self.assertEqual(current["caps"],[0,1])
        self.assertAlmostEqual(current["probability"],1-(1-28/1735)**10)
        self.assertIs(ctx.report_plan(c,current),current)
        explicit = hunt(**{**args, "allow_freeze":True, "caps":0})
        self.assertNotIn("_condition_comparison",explicit)
        with capture_report(True) as report:
            for trial in (current,explicit):
                record_components(NAME,ctx.report_plan(c,trial))
            title,lead,items = compose_report(report,change,"",[])
            self.assertEqual(len(items),4)
            for table in items:
                if "对照 · " in table["title"]:
                    if "走法" in table["title"]:
                        self.assertIn("可锁",table["title"])
                else:
                    self.assertNotIn("锁店",str(table["rows"]))
            html = "".join(report_html_pages(title,lead,items,""))
        self.assertEqual(html.count("对照 · "),2)
        self.assertIn("禁锁",html)
        self.assertIn("全程不手刷",html)
        self.assertIn("0次、1次",html)
        self.assertNotIn("_condition_comparison",explicit)

    def test_schedule_comparison_and_price_scope(self):
        from stronghold import round_context as ctx
        q = "第5轮三本只有角峰在店，买价1块。手里2块，能锁店，下轮发3块，能买齐角峰和蓝毒吗？"
        c = ctx.anchors("如果手里实际是3块呢？同样算一下不让锁会怎样。",[q])
        self.assertTrue(c["比较锁店"])
        self.assertTrue(c["单独报价"])
        self.assertTrue(c["allow_freeze"])
        args = dict(ban_code="MATK", level=3, round_no=5, deadline=6, budget=3, target=4,
                    upgrade_price=1, by_opening=True, offers=["角峰"],routes=[["角峰","蓝毒"]],
                    steps=[dict(round_no=6,income=3)],purchase_prices={"角峰":1})
        denied = hunt(**args,allow_freeze=False)
        self.assertIn("可锁",ctx.finish_review(c,[(NAME,denied)],"禁锁"))
        actual = hunt(**args)
        self.assertFalse(ctx.finish_review(c,[(NAME,actual)],"两种做法"))
        self.assertIn("题设买价角峰1块",build_components(NAME,actual)[0]["note"])
        wrong = hunt(**dict(args,purchase_prices={"角峰":1,"蓝毒":1}))
        self.assertIn("买价",ctx.finish_review(c,[(NAME,wrong)],"同价"))
        self.assertFalse(ctx.finish_review(c,[(NAME,wrong),(NAME,actual)],"只变更角峰"))
        self.assertIn("蓝毒3块",ctx.finish_note([(NAME,actual),(NAME,wrong)],c))
        self.assertEqual(actual["details"]["蓝毒"]["price"],3)

    def test_saved_lineup_keeps_occupied_copies_when_listing_pairs(self):
        from stronghold import round_context as ctx
        team = ["角峰", "锏", "耶拉", "灵知", "野鬃"]
        first = ("第8轮六本我有4块，不锁店，两轮都不能手刷。第9轮总收入3块。"
                 "除在场五人各一张外满池。空两格，怎么补？\n本题已上阵干员为" + "、".join(team) + "。")
        context = ctx.anchors("下轮总数由3块改成4块，能买齐的搭配多几种？", [first])
        self.assertEqual(context["在场占用"],dict.fromkeys(team,1))
        base = dict(round_no=8, deadline=9, level=6, budget=4, offers=["魔王"],
                    caps=[0,0], allow_freeze=False, steps=[dict(round_no=9,income=4)])
        with match_scope("MATK"):
            board = hunt(**base,owned=team,targets={"谢拉格":6,"卡西米尔":3},slots=2)
            manual = dict(base,routes=board["routes"])
            untouched = hunt(**manual)
            bound = json.loads(ctx.with_stock(json.dumps(manual),context))
            actual = hunt(**bound)
        self.assertEqual(actual["taken"],board["taken"])
        self.assertAlmostEqual(actual["probability"],1-(1-160/2142)**5)
        self.assertAlmostEqual(untouched["probability"],1-(1-160/2147)**5)
        self.assertEqual(actual["first"],board["first"])
        self.assertIn("2142份",build_components(NAME,actual)[0]["note"])
        self.assertIn("在场",ctx.inspect(context,[(NAME,untouched)]))
        self.assertFalse(ctx.inspect(context,[(NAME,actual)]))
        self.assertIn("2142份", ctx.finish_note([(NAME,actual),(NAME,untouched)],context))

        self.assertIn("160/2142", ctx.finish_note([(NAME,actual)],context))
        self.assertIn("剩2142份",ctx.finish_review(context,[(NAME,actual)],"买魔王后算 1−(1983/2143)^5"))
        for ok in ("买魔王后分母是2142", "不买直接过轮时分母2143", "买入前有160/2143"):
            self.assertFalse(ctx.finish_review(context,[(NAME,actual)],ok))

    def test_inherited_copies_respect_exceptions_and_new_rosters(self):
        from stronghold import round_context as ctx
        q = ("第7轮四本手上4块，两轮不能手刷，空两格，已有角峰、野鬃各一张，"
             "下轮总共给3块，想买齐砾和初雪。")
        base = dict(level=4,ban_code="MATK",routes=[["砾","初雪"]])
        def bound(question, previous=(), **extra):
            return json.loads(ctx.with_stock(json.dumps(dict(base,**extra)),ctx.anchors(question,previous)))
        self.assertEqual(bound(q)["taken"],{"角峰":1,"野鬃":1})
        self.assertEqual(bound(q,taken={"野鬃":3, "角峰":0,"砾":2})["taken"],{"角峰":0,"野鬃":3,"砾":2})
        self.assertEqual(bound(q,taken={"角峰":3})["taken"],{"角峰":3,"野鬃":1})
        self.assertNotIn("taken",bound("野鬃卖掉了，其他不变。",[q]))
        self.assertNotIn("taken",bound("把野鬃换成哈洛德。",[q]))
        self.assertEqual(bound("只把下轮收入换成5块。",[q])["taken"],{"角峰":1,"野鬃":1})
        self.assertNotIn("taken",bound("现在改成全员不占池。",[q]))
        self.assertNotIn("taken",bound("这局上阵改为其他人。",[q]))
        self.assertNotIn("taken",bound(q.replace("野鬃","未知干员"),[q]))
        self.assertNotIn("taken",bound(q.replace("已有","队友有")))
        self.assertNotIn("taken",bound(q.replace("已有角峰、野鬃各一张","队友各一张")+"\n本题已上阵干员为角峰、野鬃。"))
        self.assertNotIn("taken",bound(q.replace("野鬃","不存在的名字")))
        self.assertEqual(bound(q.replace("野鬃","折桠"))["taken"],{"角峰":1})
        self.assertNotIn("taken",bound(q,owned=["角峰"],targets={"谢拉格":3}))
        self.assertNotIn("在场占用",ctx.anchors("这轮总收入改为六块。"))
        self.assertFalse(ctx.anchors("下轮给多少钱？"))
        self.assertEqual(ctx.with_stock("bad json",ctx.anchors(q)),"bad json")

    def test_named_duo_change_requires_same_shop_and_both_real_trials(self):
        from stronghold import round_context as ctx
        q = ("联合终极 MATK，第6轮四本不升级，手里4块，眼前没货，有1次免费刷。下轮只发5块，"
             "普通不结转，两轮各最多手刷2次，都得留1块。满池。第7轮结束前初雪和灵知各买一张机会？允许锁店。")
        c = ctx.anchors("改成两人里买到任意一个就行，别的条件不变，几率变多少？",[q])
        old, new = hunt(**pair()), hunt(**pair(routes=[["初雪"],["灵知"]]))
        self.assertTrue(ctx.inspect(c,[(NAME,old)]))
        self.assertFalse(ctx.inspect(c,[(NAME,new)]))
        self.assertTrue(ctx.inspect(ctx.anchors(q),[(NAME,new)]))
        for change in (dict(offers=["初雪"]),dict(level=5),dict(taken={"灵知":1}),
                       dict(steps=[dict(round_no=6,reserve=1),dict(round_no=7,income=5,reserve=1,free=1)])):
            self.assertTrue(ctx.inspect(c,[(NAME,hunt(**pair(routes=new["routes"],**change)))]))
        for calls in ([(NAME,old),(NAME,new)],[(NAME,new),(NAME,old)]):
            self.assertFalse(ctx.inspect(c,calls))
            self.assertIn("任一",ctx.finish_note(calls,c))
            self.assertAlmostEqual(ctx.finish_change(c,calls)["points"],50.5824268773,places=7)
            self.assertIn("50.58个百分点",ctx.finish_note(calls,c))
            self.assertIsNone(ctx.finish_change(c,calls[:1]))
        self.assertIsNone(ctx.finish_change(c,[(NAME,new),(NAME,hunt(**pair(budget=6)))]))
        self.assertIsNone(ctx.finish_change(c,[(NAME,new),(NAME,hunt(**pair(steps=[dict(round_no=6,reserve=1,spend=1),dict(round_no=7,income=5,reserve=1)])))]))
        for trial,word in ((old,"买齐"),(new,"任一")):
            blocks=build_components(NAME,ctx.report_plan(c,trial))
            self.assertIn(word,blocks[0]["title"])
            self.assertTrue(all(b["title"].startswith("对照")==bool(trial is old) for b in blocks))

    def test_seen_duo_cannot_be_erased_or_moved_to_plain_pool(self):
        from stronghold import round_context as ctx
        q = ("MATK第6轮四本，普通不结转，不升级，满池。这排有初雪和灵知各一张，没空格。"
             "我现在只有2块，下轮给5块，没免费刷。第7轮结束前把这两人都买下，能锁，成功率多少？")
        c = ctx.anchors("手里实际是3块，同样算一下不让锁会怎样。",[q])
        a=pair(offers=["初雪","灵知"],budget=3,initial_free=0,steps=[dict(round_no=7,income=5)])
        a.pop("caps")
        good=hunt(**a)
        self.assertFalse(ctx.inspect(c,[(NAME,good)]))
        for diff in (dict(offers=[]),dict(offers=["初雪"]),dict(initial_free=1),dict(on_gain=False),
                     dict(empty_slots=1),dict(purchase_prices={"初雪":1})):
            alt=hunt(**dict(a,**diff))
            self.assertTrue(ctx.inspect(c,[(NAME,alt)]),diff)
            self.assertTrue(ctx.report_plan(c,alt).get("_condition_comparison"))
        self.assertEqual(set(json.loads(ctx.with_constraints(json.dumps({k:v for k,v in a.items() if k!="offers"}),c))["offers"]),set(a["offers"]))
        self.assertEqual(json.loads(ctx.with_constraints(json.dumps(dict(a,offers=[])),c))["offers"],[])
        self.assertIn("保底",ctx.finish_review(c,[(NAME,good)],"禁锁先买灵知，15格全是普通独立抽取。"))
        self.assertIn("6块",ctx.finish_review(c,[(NAME,good)],"因为6块或更少的钱凑不齐两张。"))
        for line in ("6块刚够买两人。","没有6块凑不齐。","如果只剩5块，两张凑不齐。","不能把15格全当普通独立抽取。"):
            self.assertFalse(ctx.finish_review(c,[(NAME,good)],line))
        hint=ctx.finish_note([(NAME,good)],c)
        self.assertIn("首次",hint)
        self.assertIn("6块",hint)
        self.assertIn("26.99%",hint)

    def test_duo_dry_path_shows_when_a_hit_has_to_wait(self):
        any_one=hunt(**pair(routes=[["初雪"],["灵知"]]))
        self.assertEqual([(r["round_no"],r["money"],r["reserve"],r["manual"]) for r in any_one["hit_windows"]],
                         [(6,4,1,True),(6,3,1,True),(7,5,1,False),(7,4,1,True)])
        second=any_one["hit_windows"][1]
        self.assertEqual(second["choices"][0]["seen"],["初雪"])
        self.assertEqual(second["choices"][0]["steps"][0]["action"],"锁店")
        self.assertEqual(second["choices"][0]["next_buy"],["初雪"])
        self.assertEqual(second["choices"][0]["probability"],1.)
        self.assertIn("锁店",str(build_components(NAME,any_one)[-1]["rows"]))
        both=hunt(**pair())
        first=both["hit_windows"][0]
        joint=next(d for d in first["choices"] if len(d["seen"])==2)
        self.assertEqual(set(joint["steps"][0]["buy"]+joint["next_buy"]),{"初雪","灵知"})
        self.assertEqual(joint["steps"][1]["refill"],1)
        self.assertTrue(all(not r["manual"] or r["round_no"]==6 for r in both["hit_windows"]))
        self.assertNotIn("hit_windows",hunt(**pair(deadline=6,steps=[])))

    def test_income_is_not_a_carry_and_the_two_comparisons_are_distinct(self):
        from stronghold import round_context as ctx
        q = ("MATK，满池，四本不升。第7轮5块，见过这排都没用，有一次免费刷。"
             "第8轮共给4块，普通清零，可锁店，两轮各至多手刷两次、各要留一块。最迟第8轮结束，初雪灵知都买下的机会如何？")
        c=ctx.anchors("把目标改成两人里买到任意一个，其余不改。首步不变吗？概率多少？",[q])
        a=pair(round_no=7,deadline=8,budget=5,steps=[dict(round_no=7,reserve=1),dict(round_no=8,income=4,reserve=1)])
        p=hunt(**dict(a,routes=[["灵知"],["初雪"]]))
        calls=[(NAME,hunt(**a)),(NAME,p)]
        text=ctx.finish_note(calls,c)
        self.assertIn("12.14个百分点",text)
        self.assertIn("38.15个百分点",text)
        self.assertIn("清零",ctx.finish_review(c,calls,"留4块带进第8轮，第8轮收手。"))
        self.assertIn("12.14",ctx.finish_review(c,calls,"手刷45.08%，过轮32.94%，差12.15个百分点。"))
        for line in ("手刷和过轮差12.14个百分点。","手刷比过轮提高12.14个百分点。","改目标后提高38.15个百分点。","余下4块清零，第8轮新发4块。","不能留4块带进第8轮。"):
            self.assertFalse(ctx.finish_review(c,calls,line),line)

    def test_duo_renamed_targets_resets_and_non_assertions(self):
        from stronghold import round_context as ctx
        q = ("MATK第6轮四本，手里4块，满池，眼前没货。下轮只给5块，普通清零。"
             "第7轮结束前买齐角峰和蓝毒。")
        both = [sorted(["角峰","蓝毒"])]
        self.assertEqual(ctx.anchors(q).get("双人目标"),both)
        for goal in ("初雪和灵知任选其一","买到灵知或初雪任意一个","初雪与灵知任一人就行"):
            self.assertEqual(ctx.anchors(q.replace("买齐角峰和蓝毒",goal)).get("双人目标"),[["初雪"],["灵知"]])
        for phrase in ("如果改为买齐角峰和蓝毒，原来两人还要吗？","买齐角峰和蓝毒还是任选一个？",
                       "凑齐角峰和蓝毒和初雪","买齐角峰和蓝毒，初雪可以替补","买齐角峰和蓝毒或灵知",
                       "不需要买齐角峰和蓝毒","买齐角峰和蓝毒各一张吗，还是只买其中之一？"):
            self.assertNotIn("双人目标",ctx.anchors(q.replace("买齐角峰和蓝毒",phrase)),phrase)
        for phrase in ("新一局，眼前有砾。","改追初雪。","别管之前的组合，改成只要角峰。","不再需要蓝毒，只买角峰。"):
            self.assertNotIn("双人目标",ctx.anchors(phrase,[q]),phrase)
        any_one="只要任意一人就行，其他条件不变。"
        self.assertEqual(ctx.anchors(any_one,[q]).get("双人目标"),[[n] for n in both[0]])
        self.assertEqual(ctx.anchors("还是两人都要。",[q,any_one]).get("双人目标"),both)
        self.assertNotIn("原条件",ctx.anchors("改为任意一个就行，下轮只给4块。",[q]))
        self.assertNotIn("双人目标",ctx.anchors("只比较买齐和任意一个哪种划算？",[q]))

    def test_duo_only_refresh_in_the_first_special_shop(self):
        v = hunt(**pair(offers=["初雪","灵知"],budget=3,initial_free=0,steps=[dict(round_no=7,income=5)]))
        same = next(a["opening"] for a in v["first"] if a["action"]=="买灵知")
        self.assertNotIn("partner_draw",same)
        other = next(a["opening"] for a in v["without_freeze"]["first"] if a["action"]=="买灵知")
        hit = other["partner_draw"]
        self.assertEqual(hit["name"],"初雪")
        self.assertAlmostEqual(hit["natural"],1-(1699/1735)**5)
        self.assertAlmostEqual(hit["extra"],(1516/1735)**5*36/219)
        self.assertAlmostEqual(1-(1-hit["natural"]-hit["extra"])*(1699/1735)**10,
                               v["without_freeze"]["probability"],places=13)
        self.assertIn("后续刷新恢复普通",build_components(NAME,v)[0]["note"])

    def test_duo_comparison_preserves_selected_rows_and_fallback(self):
        from stronghold import round_context as ctx
        from stronghold.report_layout import (capture_report,compose_report,record_components,
                                                record_finish_change,text_report)
        q = "MATK第6轮四本，手里4块，眼前没货，有一次免费刷。下轮给5块，普通清零，两轮各最多手刷2次，各留1块，买齐初雪和灵知。"
        c = ctx.anchors("改成任意一人就行，其他不变。",[q])
        old, new = hunt(**pair()),hunt(**pair(routes=[["初雪"],["灵知"]]))
        for order in ((old,new),(new,old)):
            calls=[]
            with capture_report(True) as rep:
                for trial in order:
                    calls.append((NAME,trial))
                    record_finish_change(ctx.finish_change(c,calls))
                    record_components(NAME,ctx.report_plan(c,trial))
                _,_,tables = compose_report(rep,"","",[])
                self.assertEqual(len(tables),4)
                self.assertIn("提高50.58个百分点",tables[0]["title"])
                self.assertIn("任一",tables[1]["title"])
                self.assertIn("锁店，下轮买一人",text_report(rep,""))
                self.assertNotIn("对照 ·",text_report(rep,""))
                prior = next(t for t in rep.components.values() if t["title"].startswith("对照 ·"))
                rep.layout=[(prior["id"],"")]
                self.assertIn(prior["title"],text_report(rep,""))
                self.assertIn(prior["title"],[t.get("title") for t in compose_report(rep,"","",[])[2]])
                rep.layout=[]
                record_finish_change(None)
                self.assertIn("对照 ·",text_report(rep,""))

    @staticmethod
    def _cash_trial(field, value, **options):
        params = dict(round_no=8, deadline=9, budget=4, offers=["魔王"], level=6,
                      owned=["角峰","锏","耶拉","灵知","野鬃"],targets={"谢拉格":6,"卡西米尔":3},
                      slots=2, ban_code="MATK", allow_freeze=False, caps=0,
                      steps=[{"round_no":9,field:value}])
        return hunt(**{**params,**options})

    _cash_question = ("第8轮六本，眼前只有魔王有用，不锁店，我有4块，两轮都不能手刷，普通不结转。"
                      "没有别的占用。空两格，第9轮末六谢三卡。下轮另给3块。怎么补？\n本题已上阵干员为角峰、锏、耶拉、灵知、野鬃。")

    def test_funding_addition_is_not_a_replacement(self):
        from stronghold import round_context as ctx
        q = self._cash_question.replace("另给","在正常基础收入之外额外加")
        c = ctx.anchors("如果是在正常收入上额外加四块，概率会变吗？",[q])
        self.assertEqual(c["额外收入"],{9:4})
        self.assertEqual(c["原条件"]["额外收入"],{9:3})
        self.assertNotIn("题设未来到账",c)
        self.assertIn("steps.extra",ctx.guide(c))
        current = self._cash_trial("extra",4)
        for value in (4,15):
            other = self._cash_trial("income",value)
            self.assertIn("额外",ctx.inspect(c,[(NAME,other)]))
            self.assertTrue(ctx.report_plan(c,other)["_condition_comparison"])
        calls = [(NAME,self._cash_trial("extra",3)),(NAME,current)]
        self.assertFalse(ctx.inspect(c,calls))
        self.assertIn("买齐率不变",ctx.finish_note(calls,c))
        self.assertIn("15块",ctx.finish_change(c,calls)["rows"][1][1])
        self.assertIn("没有新增",ctx.finish_note(calls,c))

    def test_funding_both_interpretations_and_missing_trial(self):
        from stronghold import round_context as ctx
        from stronghold.report_layout import capture_report,compose_report,record_components,record_finish_change
        q = self._cash_question
        c = ctx.anchors("下轮实际上给四块，其他不变。多了哪几组，概率增加多少？",[q])
        self.assertEqual(c["另给待分"],{9:4})
        self.assertEqual(c["原条件"]["另给待分"],{9:3})
        self.assertEqual(c["在场占用"],dict.fromkeys(self._cash_trial("income",3)["owned"],1))
        calls = [(NAME,self._cash_trial(field,n)) for field in ("income","extra") for n in (3,4)]
        for i in range(4):
            short = calls[:i]+calls[i+1:]
            self.assertIsNone(ctx.finish_change(c,short))
            self.assertIn("两种",ctx.inspect(c,short))
        for seq in (calls,calls[::-1]):
            self.assertFalse(ctx.inspect(c,seq))
            change = ctx.finish_change(c,seq)
            self.assertTrue(change["income_split"])
            self.assertEqual([r[-1] for r in change["rows"]],["提高5.66个百分点","买齐率不变"])
            self.assertIn("圣聆初雪",change["note"])
            self.assertIn("凛御银灰",change["note"])
            with capture_report(True) as report:
                for _,p in seq:
                    record_components(NAME,ctx.report_plan(c,p))
                record_finish_change(change)
                tables = compose_report(report,"","",[])[2]
                self.assertIn("两种",tables[0]["title"])
                self.assertEqual(tables[0]["rows"],change["rows"])
            note = ctx.finish_note(seq,c)
            for word in ("26.51%","32.17%","0.62%","5.66个百分点","买齐率不变"):
                self.assertIn(word,note)
        mixed = calls[:2]+[(NAME,self._cash_trial("extra",n,taken={"初雪":2})) for n in (3,4)]
        self.assertIsNone(ctx.finish_change(c,mixed))
        self.assertTrue(ctx.inspect(c,mixed))

    def test_funding_corrections_are_scoped(self):
        from stronghold import round_context as ctx
        original = self._cash_question
        for clause, key in (("下轮总共只有四块，含基础。","题设未来到账"),
                            ("第9轮在正常收入外另给4块。","额外收入"),
                            ("下轮改成额外给4块。","额外收入")):
            c = ctx.anchors(clause,[original])
            self.assertEqual({k:c[k] for k in ("另给待分","题设未来到账","额外收入") if c.get(k)},{key:{9:4}})
        for phrase in ("额外给4块吗？","另给4块还是5块？","额外给4块钱吗？","额外给四次免费刷。"):
            c = ctx.anchors(original.replace("另给3块。",phrase))
            self.assertFalse(c.get("另给待分") or c.get("额外收入"))
        self.assertFalse(ctx.anchors(original.replace("没有别的占用","角峰已是精锐，没有别的占用")).get("在场占用"))

    def test_funding_partner_prices_and_pass(self):
        from stronghold import round_funding as cash
        for money,now,wait in ((2,0,0),(3,4,0),(4,6,0),(7,6,4),(8,6,6)):
            p = self._cash_trial("income",money)
            detail = cash.partners(json.loads(json.dumps(p)))
            self.assertEqual((len(detail["buy"]),len(detail["pass"])),(now,wait))
            self.assertIn("2142",detail["note"])
            self.assertIn("2143",detail["note"])
            self.assertIn("搭档",str(build_components(NAME,p)))
        p = self._cash_trial("income",4,steps=[dict(round_no=9,income=6,due=2,late=2,spend=1,reserve=2)])
        self.assertEqual(len(cash.partners(p)["buy"]),4)
        for kw in (dict(caps=1),dict(allow_freeze=True),dict(economy="只结转"),dict(deadline=10)):
            self.assertFalse(cash.partners(self._cash_trial("income",4,**kw)))
        p = self._cash_trial("income",4)
        p["first"][0]["probability"] = .5
        self.assertFalse(cash.partners(p))

    _partner_goal = ("MATK，满池四本第7轮商店只有角峰有用，现有2块，下轮只发3块，余钱清零。"
                     "两轮都不能手刷也不能锁。第8轮末要买齐角峰和蓝毒，蓝毒可以用初雪替补，角峰不可换。有几成机会？")

    @staticmethod
    def _partner_input(**kw):
        return dict(dict(round_no=7,deadline=8,budget=2,level=4,ban_code="MATK",
                         routes=[["角峰","蓝毒"],["角峰","初雪"]],steps=[dict(round_no=8,income=3)]),**kw)

    def test_required_partner_retains_the_one_known_offer(self):
        from stronghold import round_context as ctx
        c = ctx.anchors(self._partner_goal)
        a = json.loads(ctx.with_constraints(json.dumps(self._partner_input()),c))
        self.assertEqual(a["offers"],["角峰"])
        actual = hunt(**a)
        self.assertAlmostEqual(actual["probability"],1-(1-64/1735)**5)
        self.assertFalse(ctx.inspect(c,[(NAME,actual)]))
        for text in (ctx.guide(c),ctx.finish_note([(NAME,actual)],c),build_components(NAME,actual)[0]["note"]):
            self.assertIn("角峰必买",text)
            self.assertIn("初雪和蓝毒任选一人",text)

    def test_incorrect_partner_trials_stay_comparisons_including_equal_odds(self):
        from stronghold import round_context as ctx
        c = ctx.anchors(self._partner_goal)
        a = self._partner_input(offers=["角峰"],caps=0,allow_freeze=False)
        good = hunt(**a)
        for change in (dict(routes=a["routes"][:1]),dict(routes=[["角峰","蓝毒"],["初雪","蓝毒"]]),
                       dict(routes=[*a["routes"],["蓝毒","初雪"]]),dict(offers=[]),dict(offers=["初雪"]),
                       dict(taken={"初雪":1}),dict(economy="只结转")):
            given = dict(a,**change)
            self.assertEqual(json.loads(ctx.with_constraints(json.dumps(given),c)),given)
            trial = hunt(**given)
            self.assertTrue(ctx.inspect(c,[(NAME,trial)]),change)
            marked = ctx.report_plan(c,trial)
            self.assertTrue(marked["_condition_comparison"])
            self.assertIn("对照",build_components(NAME,marked)[0]["title"])
            self.assertFalse(ctx.inspect(c,[(NAME,trial),(NAME,good)]))
            self.assertIn("17.13%",ctx.finish_note([(NAME,good),(NAME,trial)],c))
        self.assertNotIn("offers",json.loads(ctx.with_constraints(json.dumps(self._partner_input(routes=a["routes"][:1])),c)))

    def test_directional_substitute_and_two_pair_wordings_agree(self):
        from stronghold import round_context as ctx
        start = "MATK第8轮六本，我有4块。店里只有灵知有用。下轮给3块，两轮不手刷，"
        expected = sorted([sorted(["灵知",n]) for n in ("极光","圣聆初雪")])
        for phrase in ("要凑齐极光与灵知，极光可用圣聆初雪代替","买齐灵知和极光，圣聆初雪可以替补极光",
                       "买齐灵知和极光，极光可以换成圣聆初雪","灵知必须有，极光和圣聆初雪二选一",
                       "买齐灵知和极光或圣聆初雪和灵知","第9轮末灵知必须有，极光和圣聆初雪二选一"):
            q = start+phrase+"。怎么选？"
            c = ctx.anchors(q)
            self.assertEqual(c.get("备选组合"),expected,phrase)
            self.assertEqual(c["备选明牌"],["灵知"])
            self.assertNotIn("双人目标",c)
            self.assertEqual(ctx.anchors("下轮改发4块，别的不变。",[q])["备选组合"],expected)
            for reset in ("换目标。","只买灵知。","取消替补。","新一局，目标另算。","改成只要极光。"):
                self.assertNotIn("备选组合",ctx.anchors(reset,[q]),reset)

    def test_uncertain_substitutes_do_not_assign_a_required_name(self):
        from stronghold import round_context as ctx
        start = "MATK第7轮四本手里2块，下轮3块，满池，买齐角峰和蓝毒，"
        for extra in ("初雪可以替补","初雪可用极光代替","蓝毒能用初雪替补吗？","如果蓝毒可用初雪代替，怎么算？",
                      "蓝毒可用初雪替补，蓝毒不能换。","蓝毒可用角峰代替。","蓝毒可用初雪或极光替补。",
                      "初雪可以替补蓝毒，极光也可以替补蓝毒。","蓝毒不可用初雪替补。","蓝毒可用不存在的干员代替。"):
            self.assertNotIn("备选组合",ctx.anchors(start+extra),extra)
        for row in ("队友的商店只有角峰有用","如果这排只有角峰有用","上轮商店只有角峰有用","听说店里只有角峰有用"):
            self.assertNotIn("备选明牌",ctx.anchors(self._partner_goal.replace("商店只有角峰有用",row)),row)
        c = ctx.anchors("这排现在只有蓝毒有用，别的照旧。",[self._partner_goal])
        self.assertEqual(c["备选明牌"],["蓝毒"])

    def test_depleted_substitute_does_not_turn_into_a_required_duo(self):
        from stronghold import round_context as ctx
        c = ctx.anchors("队友已把所有蓝毒拿走。其他条件不变。",[self._partner_goal])
        self.assertNotIn("原定组合",c)
        a = json.loads(ctx.with_constraints(json.dumps(self._partner_input()),c))
        p = hunt(**a)
        self.assertEqual(p["routes"],[["初雪","角峰"]])
        self.assertEqual(p["taken"],{"蓝毒":28})
        self.assertAlmostEqual(p["probability"],1-(1-36/1707)**5)
        self.assertFalse(ctx.inspect(c,[(NAME,p)]))
        self.assertNotIn("初雪和蓝毒任选一人",build_components(NAME,p)[0]["note"])

    _crowded = ("第8轮六本普通经济不继承，这排只有魔王有用。手上4块，下轮总共给4块，均不许手刷，不能锁。"
                "队友已买走全部16份凛御银灰，其他只扣我场上各一份。再补两人第9轮末达成六谢三卡，几率多少？"
                "\n本题已上阵干员为角峰、锏、耶拉、灵知、野鬃。")

    @staticmethod
    def _roster_input(**kw):
        return dict(dict(round_no=8,deadline=9,budget=4,level=6,ban_code="MATK",
                         owned=["野鬃","锏","角峰","耶拉","灵知"],targets={"谢拉格":6,"卡西米尔":3},
                         slots=2,steps=[dict(round_no=9,income=4)]),**kw)

    def test_roster_visible_goal_respects_bans_and_other_explicit_trials(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            c = ctx.anchors(self._cash_question.replace("另给3块","总共给4块"))
            def bound(**kw):
                return json.loads(ctx.with_constraints(json.dumps(self._roster_input(**kw)),c))
            self.assertEqual(bound()["offers"],["魔王"])
            p = hunt(**bound())
            self.assertAlmostEqual(p["probability"],1-(1-160/2142)**5)
            self.assertEqual(bound(offers=[])["offers"],[])
            for change in (dict(slots=1),dict(targets={"谢拉格":6}),dict(ban_code="GCSF"),dict(level=5),
                           dict(owned=["角峰"]),dict(candidates=["魔王","极光"]),dict(deadline=10),dict(owned=[{}])):
                self.assertNotIn("offers",bound(**change),change)
            manual = {k:v for k,v in self._roster_input().items() if k not in ("owned","targets","slots")}
            manual.update(routes=[list(reversed(r)) for r in reversed(p["routes"])])
            self.assertEqual(json.loads(ctx.with_constraints(json.dumps(manual),c))["offers"],["魔王"])
            manual["routes"].pop()
            self.assertNotIn("offers",json.loads(ctx.with_constraints(json.dumps(manual),c)))

    def test_stock_named_full_counts_accumulate_after_the_first_turn(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            qs = [self._crowded,"再加上队友也买走全部16份圣聆初雪，其余不变。差多少个百分点？"]
            calls = []
            for i,(num,den) in enumerate(((144,2126),(128,2110))):
                c = ctx.anchors(qs[i],qs[:i])
                a = json.loads(ctx.with_constraints(json.dumps(self._roster_input()),c))
                self.assertEqual(a.get("taken"),dict.fromkeys(["凛御银灰","圣聆初雪"][:i+1],16))
                self.assertEqual(a["offers"],["魔王"])
                p = hunt(**a)
                self.assertEqual(len(p["routes"]),5-i)
                calls.append((NAME,p))
                self.assertFalse(ctx.inspect(c,calls))
                self.assertAlmostEqual(p["probability"],1-(1-num/den)**5)
                for trial in (dict(taken={}),dict(offers=[]),dict(candidates=["魔王","初雪"])):
                    other = hunt(**dict(a,**trial))
                    self.assertTrue(ctx.inspect(c,[(NAME,other)]))
                    self.assertTrue(ctx.report_plan(c,other)["_condition_comparison"])
                given = self._roster_input(taken={"凛御银灰":0})
                self.assertEqual(json.loads(ctx.with_constraints(json.dumps(given),c))["taken"]["凛御银灰"],0)

    def test_stock_count_and_row_require_definite_current_observations(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            for part in ("队友已买走全部15份凛御银灰","队友只买走16份凛御银灰","如果队友已买走全部16份凛御银灰",
                         "队友已买走全部16份凛御银灰吗？","队友已买走全部16份假名","队友已买走全部16份凛御银灰，后来卖掉了"):
                c=ctx.anchors(self._crowded.replace("队友已买走全部16份凛御银灰",part))
                self.assertNotIn("题设总占用",c,part)
                self.assertNotIn("补位范围",c,part)
            for change in ("如果这排只有魔王有用","上轮这排只有魔王有用","队友店里只有魔王有用"):
                c=ctx.anchors(self._cash_question.replace("眼前只有魔王有用",change))
                self.assertNotIn("补位范围",c,change)

    def test_added_stock_compares_observed_runs_without_backdating(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            q = "再加上队友也买走全部16份圣聆初雪，其余不变。差多少个百分点？"
            c = ctx.anchors(q,[self._crowded])
            def trial(**kw):
                req = self._roster_input(**kw)
                return hunt(**json.loads(ctx.with_constraints(json.dumps(req),c)))
            before = trial(taken={"凛御银灰":16})
            after = trial()
            self.assertAlmostEqual(before["probability"],1-(1-144/2126)**5)
            self.assertAlmostEqual(after["probability"],1-(1-128/2110)**5)
            self.assertIn("占用",ctx.inspect(c,[(NAME,after)]))
            self.assertIn("圣聆初雪",ctx.guide(c))
            for old in (before,trial(taken={"凛御银灰":16,"圣聆初雪":0})):
                self.assertTrue(ctx.report_plan(c,old)["_prior_goal"])
                for calls in ([(NAME,after),(NAME,old)],[(NAME,old),(NAME,after)]):
                    self.assertFalse(ctx.inspect(c,calls))
                    change = ctx.finish_change(c,calls)
                    self.assertEqual(change["delta"],"降低2.71个百分点")
                    self.assertEqual([r[3] for r in change["rows"]],["29.58%","26.87%"])
                    self.assertIn("圣聆初雪",change["note"])
                    self.assertIn("降低2.71个百分点",ctx.finish_note(calls,c))
                    self.assertTrue(ctx.finish_review(c,calls,"提高了2.71个百分点。"))
                    self.assertFalse(ctx.finish_review(c,calls,"降低了2.71个百分点。"))
            for wrong in (trial(budget=5),trial(steps=[dict(round_no=9,income=4,reserve=1)]),trial(caps=1),trial(offers=[]),
                          trial(purchase_prices={"魔王":3}),trial(steps=[dict(round_no=9,income=3)])):
                self.assertIsNone(ctx.finish_change(c,[(NAME,before),(NAME,wrong)]))
            self.assertNotIn("原条件",ctx.anchors(q.replace("其余不变","下轮总共给3块"),[self._crowded]))

    def test_stock_comparison_does_not_assume_a_previous_empty_pool(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            first = self._cash_question.replace("另给3块","总共给4块")
            c = ctx.anchors("队友已买走全部16份圣聆初雪，其余不变，差多少个百分点？",[first])
            def trial(**kw):
                return hunt(**json.loads(ctx.with_constraints(json.dumps(self._roster_input(**kw)),c)))
            before = trial(taken={"圣聆初雪":0})
            after = trial()
            self.assertIsNone(ctx.finish_change(c,[(NAME,after)]))
            self.assertFalse(ctx.inspect(c,[(NAME,before),(NAME,after)]))
            self.assertEqual(ctx.finish_change(c,[(NAME,before),(NAME,after)])["delta"],"降低2.59个百分点")
            self.assertIsNone(ctx.finish_change(c,[(NAME,before),(NAME,after),(NAME,trial(on_gain=False))]))

    def test_substitute_change_keeps_the_fixed_partner_and_primary(self):
        from stronghold import round_context as ctx
        q = self._partner_goal
        c = ctx.anchors("把替补改成极光，其他照旧。",[q])
        self.assertEqual(c.get("备选组合"),[["极光","角峰"],["蓝毒","角峰"]])
        self.assertEqual(c["备选明牌"],["角峰"])
        c = ctx.anchors("替补换成砾。",[q,"把替补改成极光。"])
        self.assertEqual(c.get("备选组合"),[["砾","角峰"],["蓝毒","角峰"]])
        for change in ("如果把替补改成砾呢？","取消替补。","只追蓝毒。","这次只求角峰。","重新开一局。",
                       "把替补改成蓝毒。","把替补改成角峰。","替补换成假名。","角峰也可以换。","三个都买才行。"):
            self.assertNotIn("备选组合",ctx.anchors(change,[q]),change)
        direct = q.replace("角峰和蓝毒，蓝毒可以用初雪替补，角峰不可换","角峰和蓝毒或初雪和角峰")
        self.assertNotIn("备选组合",ctx.anchors("把替补改成极光。",[direct]))
        for change in ("如果角峰这次没有来呢？","原排换了。","商店改了。","第8轮商店只有初雪有用。"):
            self.assertNotIn("备选明牌",ctx.anchors(change,[q]),change)

    def test_comparison_cards_name_both_inventory_mismatches_and_actual_goal(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            q = "再加上队友也买走全部16份圣聆初雪，其余不变。差多少个百分点？"
            c = ctx.anchors(q,[self._crowded])
            p = hunt(**self._roster_input(offers=["魔王"],caps=0,allow_freeze=False))
            for t in build_components(NAME,ctx.report_plan(c,p)):
                self.assertIn("凛御银灰已占0份",t["note"])
                self.assertIn("圣聆初雪已占0份",t["note"])
            c = ctx.anchors(self._partner_goal)
            for extra in (["蓝毒","初雪"],["砾","初雪"]):
                p = hunt(**self._partner_input(offers=["角峰"],caps=0,allow_freeze=False,
                                                routes=[["蓝毒","角峰"],extra]))
                text = build_components(NAME,ctx.report_plan(c,p))[0]["note"]
                self.assertIn("题设是角峰必买",text)
                self.assertIn("本次按",text)
                self.assertIn("蓝毒必买" if extra[0]=="蓝毒" else "初雪和砾",text)

    _empty_roster = ("联合终极 MATK，第8轮六本，普通清零，眼前没货，还有8块。接下来两轮都给7块。"
                     "每轮最多手刷2次，没有免费刷和其他开销，可以锁。已有角峰、锏、耶拉、灵知、野鬃各一张，其他满池。"
                     "留着他们再上两人，第10轮末能同时凑到谢拉格6人和卡西米尔3人的概率？哪两人能补？")

    def test_empty_roster_keeps_both_incomes_and_all_partners(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            c = ctx.anchors(self._empty_roster)
            base = self._roster_input(budget=8,deadline=10,steps=[dict(round_no=9,income=7)])
            a = json.loads(ctx.with_constraints(json.dumps(base),c))
            self.assertEqual(a["steps"],[dict(round_no=r,income=7) for r in (9,10)])
            self.assertEqual(a["caps"],2)
            self.assertEqual(c["补位范围"]["offers"],[])
            self.assertEqual(len(c["补位范围"]["routes"]),6)
            p = hunt(**a)
            self.assertAlmostEqual(p["probability"],.1574124458425439)
            self.assertFalse(ctx.inspect(c,[(NAME,p)]))
            self.assertIn("6组",ctx.guide(c))
            named = {k:v for k,v in base.items() if k not in ("owned","slots","targets","steps")}
            named.update(routes=p["routes"])
            trial = json.loads(ctx.with_constraints(json.dumps(named),c))
            self.assertEqual(trial["steps"],a["steps"])
            self.assertEqual(hunt(**trial)["first"],p["first"])
            for suffix in ("谢拉格六人、卡西米尔三人","六谢三卡","卡西米尔3人和谢拉格6人"):
                q = self._empty_roster.replace("谢拉格6人和卡西米尔3人",suffix)
                self.assertEqual(ctx.anchors(q).get("补位范围"),c["补位范围"],suffix)

    def test_empty_roster_rejects_unrelated_trials_without_rewriting_them(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            c = ctx.anchors(self._empty_roster)
            base = self._roster_input(budget=8,deadline=10,caps=2,offers=[],
                                      steps=[dict(round_no=r,income=7) for r in (9,10)])
            correct = hunt(**base)
            for change in (dict(candidates=["魔王","初雪"]),dict(offers=["魔王"]),dict(taken={"角峰":2}),
                           dict(allow_freeze=False),dict(caps=1),dict(initial_free=1),dict(level=5),
                           dict(steps=[base["steps"][0],dict(round_no=10,income=8)]),
                           dict(steps=[dict(round_no=9,income=7,free=1),base["steps"][1]]),
                           dict(steps=[dict(round_no=9,income=7,spend=1),base["steps"][1]]),
                           dict(deadline=9,steps=base["steps"][:1])):
                a = dict(base,**change)
                self.assertEqual(json.loads(ctx.with_constraints(json.dumps(a),c)),a)
                trial = hunt(**a)
                self.assertTrue(ctx.inspect(c,[(NAME,trial)]),change)
                self.assertTrue(ctx.report_plan(c,trial)["_condition_comparison"],change)
                self.assertFalse(ctx.inspect(c,[(NAME,trial),(NAME,correct)]))
                self.assertIn("15.74%",ctx.finish_note([(NAME,correct),(NAME,trial)],c))
            other = hunt(**dict(base,offers=["魔王"]))
            self.assertIn("没有",build_components(NAME,ctx.report_plan(c,other))[0]["note"])

    def test_group_income_requires_per_round_amount_and_preserves_explicit_terms(self):
        from stronghold import round_context as ctx
        def bound(phrase,**kwargs):
            with match_scope("MATK"):
                c = ctx.anchors(self._empty_roster.replace("接下来两轮都给7块",phrase))
                a = self._roster_input(budget=8,deadline=10,steps=[])
                a.update(kwargs)
                return json.loads(ctx.with_constraints(json.dumps(a),c)).get("steps",[])
        for clause in ("接下来两轮都给7块","后两轮各给七块","接下来2轮各发7块","之后两轮每轮只发7块"):
            self.assertEqual(bound(clause),[dict(round_no=r,income=7) for r in (9,10)],clause)
        for clause in ("接下来两轮总共给7块","接下来两轮都额外给7块","接下来两轮可能各给7块",
                       "听说接下来两轮都给7块","如果接下来两轮都给7块呢？","接下来两轮都给7块还是8块"):
            self.assertEqual(bound(clause),[],clause)
        phrase="后两轮各给七块"
        for terms in ([dict(round_no=9,extra=2)], [dict(round_no=9),dict(round_no=9)], ["错误输入"]):
            self.assertEqual(bound(phrase,steps=terms),terms)
        supplied = [dict(round_no=9,income=5),dict(round_no=10,reserve=1)]
        self.assertEqual(bound(phrase,steps=supplied),[supplied[0],dict(round_no=10,reserve=1,income=7)])
        self.assertEqual(bound(phrase,slots=1),[])
        self.assertEqual(bound(phrase,deadline=9),[])

    def test_empty_roster_uncertainty_resets_and_follow_up(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            q = self._empty_roster
            for turn in ("只看魔王和初雪。","这次带转职算。","这轮先换下灵知。","改成只要六谢。",
                         "换局。","我现在有别的候选。","这排其实已经有魔王。"):
                self.assertNotIn("补位范围",ctx.anchors(turn,[q]),turn)
            for row in ("上轮眼前没货","队友眼前没货","如果眼前没货","眼前没货吗？"):
                self.assertNotIn("补位范围",ctx.anchors(q.replace("眼前没货",row)),row)
            c=ctx.anchors("第10轮只给6块，其他不变。",[q])
            self.assertEqual(c["题设未来到账"],{9:7,10:6})
            a=self._roster_input(budget=8,deadline=10,steps=[])
            self.assertEqual(json.loads(ctx.with_constraints(json.dumps(a),c))["steps"],
                             [dict(round_no=9,income=7),dict(round_no=10,income=6)])

    def _first_two(self, start=8, each=7, **options):
        args = self._roster_input(budget=start, deadline=10, caps=2, offers=[],
                                  steps=[dict(round_no=r, income=each) for r in (9, 10)])
        return hunt(**dict(args, **options))

    @staticmethod
    def _side_by_side(p, a, b):
        entries = p["next_row"]["two_targets"]
        return next(row for row in entries if a in row["groups"][0] and b in row["groups"][1])

    def test_first_pair_buy_both_or_split_payments_with_a_lock(self):
        p = self._first_two()
        now = self._side_by_side(p, "魔王", "初雪")
        self.assertEqual((now["action"], now["left"]), ("买齐", 0))
        split = self._side_by_side(p, "魔王", "凛御银灰")
        self.assertEqual(split["buy"], [1., 1.])
        self.assertEqual(split["wait"], 1.)
        self.assertEqual((split["action"], split["then"], split["left"]), ("买前者", "锁店", 3))
        self.assertTrue(split["next_paid"])
        self.assertEqual(len(p["next_row"]["two_targets"]), 5)

    def test_first_pair_no_lock_makes_the_order_matter(self):
        p = self._first_two(allow_freeze=False)
        split = self._side_by_side(p, "魔王", "圣聆初雪")
        self.assertAlmostEqual(split["buy"][0], .90261, places=5)
        self.assertAlmostEqual(split["buy"][1], .13098, places=5)
        self.assertEqual(split["action"], "买前者")
        self.assertNotIn("锁店", (split["then"], split["instead"]))
        self.assertFalse(split["next_paid"])

    def test_first_pair_two_alternatives_do_not_complete_the_roster(self):
        p = self._first_two(5, 4)
        diff = self._side_by_side(p, "初雪", "凛御银灰")
        self.assertGreater(diff["buy"][0], diff["buy"][1])
        self.assertEqual((diff["action"], diff["left"]), ("买前者", 1))
        same = self._side_by_side(p, "初雪", "极光")
        self.assertEqual(same["action"], "任选一人")
        self.assertEqual(same["buy"][0],same["buy"][1])
        denied = self._side_by_side(self._first_two(6, 3), "初雪", "极光")
        self.assertEqual(denied["buy"], [0., 0.])
        self.assertEqual(denied["action"], "手刷")
        self.assertGreater(denied["wait"], 0)
        empty = self._side_by_side(self._first_two(4, 7), "魔王", "凛御银灰")
        self.assertEqual(empty["buy"], [None, None])
        self.assertEqual(empty["action"], "锁店")
        self.assertFalse(empty["next_paid"])

    def test_first_pair_follows_only_a_new_row_in_the_same_game(self):
        from stronghold import round_context as ctx
        from stronghold.appendix import report_sections
        p = self._first_two()
        question = self._empty_roster
        with match_scope("MATK"):
            for follow in ("那首刷魔王和凛御银灰同排，先买谁？", "第一刷同时出初雪和极光呢？",
                           "首刷如果两张一起来呢？", "第一排新牌出了两种目标怎么办？"):
                self.assertTrue(ctx.refers_to_plan(follow,[question]),follow)
                c = ctx.anchors(follow,[question])
                self.assertEqual(c["补位范围"]["offers"],[])
                self.assertEqual(c["题设未来到账"], {9:7,10:7})
                after = ctx.report_plan(c,p)
                pairs = report_sections(build_components(NAME,after),False)[1]
                self.assertTrue(pairs["id"].startswith("finish-together-"))
                for part in ("魔王","初雪","4块","7块","同排","不能"):
                    self.assertIn(part,str(pairs))
                self.assertIn("同排",ctx.finish_note([(NAME,p)],c))
            for q in ("换局，首刷两张同排？","这排已有初雪和魔王","首刷只出一个怎么办","首刷三种目标同排"):
                self.assertFalse(ctx.refers_to_plan(q,[question]), q)
            self.assertNotIn("_show_together",p)
            self.assertIn("finish-lineup-",build_components(NAME,p)[1]["id"])
            self.assertNotIn("two_targets", self._first_two(offers=["魔王"]).get("next_row") or {})
            self.assertNotIn("two_targets", self._first_two(purchase_limit=3).get("next_row") or {})

    def test_first_pair_rejects_negation_and_purchases_before_the_draw(self):
        from stronghold.round_stock import together_question
        for q in ("首次手刷要是出了魔王和极光，俩人同一排该怎么选？", "首次刷新同时出极光和雪猎该怎么买？",
                  "第一次手动刷新两种目标同时来，先拿谁？"):
            self.assertEqual(together_question(q), "手刷")
        for q in ("要是首刷没有同排呢？", "首刷前要不要买两个同排的？", "首刷没能同时出现呢？",
                  "首刷同时出了三个人", "首刷不是同一排", "第一次手刷之前同排的两人能买吗？"):
            self.assertFalse(together_question(q), q)

    def test_pair_question_can_share_a_turn_with_the_roster_counts(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            c = ctx.anchors(self._empty_roster + "首刷魔王和凛御银灰同排时先买谁？")
            self.assertEqual(c.get("首次同排"), "手刷")
            self.assertEqual(c["补位范围"]["offers"], [])
            self.assertIn("next_row.two_targets", ctx.guide(c))
            for text in ("首刷三人同排", "第一刷同时出了三个目标", "第一次手刷三张牌同时出"):
                self.assertFalse(ctx.refers_to_plan(text, [self._empty_roster]), text)

    def test_pair_natural_opening_is_not_a_paid_reroll(self):
        from stronghold import round_context as ctx
        p = self._first_two(0)
        self.assertFalse(p["next_row"]["manual"])
        self.assertEqual(p["next_row"]["round_no"],9)
        with match_scope("MATK"):
            origin = self._empty_roster.replace("还有8块","还有0块")
            c = ctx.anchors("首刷两人同排该先拿谁？",[origin])
            self.assertNotIn("_show_together", ctx.report_plan(c,p))
            self.assertIn("不能当作本轮手刷",ctx.finish_note([(NAME,p)],c))
            c = ctx.anchors("第一排新牌两人同排呢？",[origin])
            show = ctx.report_plan(c,p)
            self.assertTrue(show["_show_together"])
            self.assertIn("第9轮开店后有7块",build_components(NAME,show)[1]["note"])

    def test_first_lone_partner_purchase_compared_to_best_nonpurchase(self):
        from stronghold import round_context as ctx
        a = self._roster_input(budget=8,deadline=10,caps=2,offers=[],steps=[dict(round_no=r,income=7) for r in (9,10)])
        p = hunt(**a)
        row = p["next_row"]
        self.assertEqual((row["round_no"],row["money"]),(8,7))
        expected = {"魔王","初雪","哈洛德","极光","雪猎","凛御银灰","圣聆初雪"}
        self.assertEqual(set(row["buy_or_wait"]),expected)
        for seen in expected:
            item = row["buy_or_wait"][seen]
            self.assertAlmostEqual(item["buy"],.9339388046402328 if seen=="魔王" else .1510723381685842)
            self.assertEqual(item["left"],7-p["details"][seen]["price"])
            self.assertGreater(item["buy"],item["wait"])
            self.assertIn(item["instead"],("锁店","手刷","过轮"))
            self.assertEqual(item["buy"],row["alone"][seen]["probability"])
        after = json.loads(json.dumps(p))
        tables = build_components(NAME,after)
        self.assertTrue(tables[1]["id"].startswith("finish-lineup-"))
        self.assertIn("魔王",tables[1]["note"])
        for text in (str(tables[1]),ctx.finish_note([(NAME,after)])):
            for s in (*expected,"93.39%","15.11%","只来"):
                self.assertIn(s,text)

    def test_lone_partner_cannot_be_bought_without_cash_or_used_twice(self):
        p = hunt(**self._roster_input(budget=4,deadline=10,caps=1,offers=[],steps=[dict(round_no=r,income=7) for r in (9,10)]))
        self.assertEqual(p["next_row"]["money"],3)
        options=p["next_row"]["buy_or_wait"]
        self.assertIsNone(options["魔王"]["buy"])
        self.assertIsNone(options["圣聆初雪"]["buy"])
        self.assertIsNotNone(options["极光"]["buy"])
        self.assertIn("买不起",str(build_components(NAME,p)[1]))
        for kw in (dict(offers=["魔王"]),dict(candidates=["魔王","初雪"]),dict(target=6,level=5,upgrade_price=1)):
            v=hunt(**self._roster_input(**dict(dict(budget=8,deadline=10,caps=2,steps=[dict(round_no=r,income=7) for r in (9,10)]),**kw)))
            self.assertNotIn("buy_or_wait",v.get("next_row") or {})

    def test_affordable_first_partner_can_make_required_purchase_impossible(self):
        from stronghold import round_context as ctx
        a = self._roster_input(budget=6,deadline=10,caps=2,offers=[],steps=[dict(round_no=r,income=3) for r in (9,10)])
        p = hunt(**a)
        group = p["next_row"]["buy_or_wait"]
        self.assertEqual(group["凛御银灰"]["buy"],0)
        self.assertGreater(group["凛御银灰"]["wait"],0)
        self.assertEqual(group["凛御银灰"]["instead"],"手刷")
        self.assertGreater(group["魔王"]["buy"],group["魔王"]["wait"])
        for text in (build_components(NAME,p)[1]["note"],ctx.finish_note([(NAME,p)])):
            self.assertIn("魔王要4块",text)
            self.assertIn("每轮最多3块",text)
        alt=hunt(**dict(a,economy="只结转"))
        self.assertNotIn("每轮最多3块",str(build_components(NAME,alt)))
        no_buy=hunt(**dict(a,budget=4,steps=[dict(round_no=r,income=7) for r in (9,10)]))
        prompt=ctx.finish_note([(NAME,no_buy)])
        self.assertIn("买不起",prompt)
        self.assertNotIn("买后买不起",prompt)
        self.assertNotIn("买下—",prompt)
        with match_scope("MATK"):
            guide=ctx.guide(ctx.anchors(self._empty_roster))
            self.assertIn("手刷和过轮",guide)
            self.assertNotIn("先买和先过轮",guide)

    def test_empty_roster_revised_costs_and_grants_are_not_stale(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            q=self._empty_roster
            base=ctx.anchors(q)
            self.assertTrue(base["补位范围"]["no_free"])
            self.assertTrue(base["补位范围"]["no_cost"])
            update=ctx.anchors("第9轮会多领一次免费手刷，其他不变。",[q])
            self.assertNotIn("no_free",update["补位范围"])
            update=ctx.anchors("第9轮另付1块，其他不变。",[q])
            self.assertNotIn("no_cost",update["补位范围"])
            for change in ("后两轮不确定给多少。","后两轮合计7块。","收入改成用基础。","后两轮各给6块。"):
                now=ctx.anchors(change,[q])
                self.assertNotEqual(now.get("题设未来到账"),{9:7,10:7},change)
            other=ctx.anchors("后两轮各给6块。",[q])
            self.assertEqual(other.get("题设未来到账"),{9:6,10:6})
            self.assertNotIn("补位范围",ctx.anchors("换局，这次用另一队。",[q]))
            self.assertNotIn("补位范围",ctx.anchors(q.replace("留着他们","不留他们")))

    def test_funding_lineup_excludes_shortlists_and_changed_inventory(self):
        from stronghold import round_context as ctx
        base = self._cash_question.replace("另给3块","总共给3块")
        with match_scope("MATK"):
            c = ctx.anchors(base)
            valid = self._cash_trial("income",3)
            self.assertFalse(ctx.inspect(c,[(NAME,valid)]))
            for kw in (dict(candidates=["初雪","魔王"]),dict(offers=[]),dict(deadline=10),
                       dict(taken={"角峰":2}),dict(taken={"初雪":1}),dict(offers=["魔王","极光"])):
                trial = self._cash_trial("income",3,**kw)
                self.assertTrue(ctx.inspect(c,[(NAME,trial)]),kw)
                self.assertTrue(ctx.report_plan(c,trial)["_condition_comparison"])
            for add in ("只考虑初雪和极光。","下轮魔王换成初雪。","这次要换人。","带转职算。"):
                self.assertFalse(ctx.anchors(add,[base]).get("补位范围"))
            manual = {k:valid[k] for k in ("routes","round_no","deadline","budget","offers","level","ban_code")}
            manual["steps"] = [dict(round_no=9,income=3)]
            args = json.loads(ctx.with_constraints(json.dumps(manual),c))
            self.assertEqual(args["taken"],valid["taken"])
            self.assertFalse(ctx.inspect(c,[(NAME,hunt(**args))]))
            self.assertTrue(ctx.inspect(c,[(NAME,hunt(**{**args,"routes":args["routes"][:-1]}))]))

    def test_funding_ambiguous_answer_cannot_suppress_the_other_basis(self):
        from stronghold import round_context as ctx
        c = ctx.anchors(self._cash_question)
        trials = [(NAME,self._cash_trial(key,3)) for key in ("income","extra")]
        self.assertIn("两种",ctx.finish_review(c,trials,"只需考虑额外到账，过轮为0%。"))
        self.assertFalse(ctx.finish_review(c,trials,"总共3块时先买26.51%，过轮0%。额外给3块时先买32.17%，过轮0.62%。"))
        self.assertIn("过轮",ctx.finish_review(c,trials,"按总额先买26.51%。按额外收入先买32.17%，过轮是0%。"))
        self.assertIn("过轮",ctx.finish_review(c,trials[1:],"总共3块时先买26.51%。额外收入时先买32.17%，过轮0%。"))

    def test_one_or_both_and_on_gain(self):
        r = run_local_tool(NAME, pair())
        json.dumps(r, allow_nan=False)
        self.assertAlmostEqual(r["ordinary_only"], .03831816339387886, places=13)
        self.assertEqual(r["gain_effects"]["灵知"]["copies_before_purchase"][4], 220)
        self.assertGreater(r["probability"], r["ordinary_only"])
        self.assertEqual(r["dry_route"][0]["actions"][0]["paid"], 0)
        self.assertEqual(r["next_row"]["alone"]["初雪"]["action"], "买初雪")
        any_one = hunt(**pair(routes=[["灵知"],["初雪"]]))
        self.assertAlmostEqual(any_one["probability"], 1-(1668/1736)**20, places=13)
        self.assertEqual(any_one["gain_effects"], {})
        self.assertIn("第一次见到目标",build_components(NAME,r)[2]["title"])

    def test_lineup_display_identifies_examples(self):
        from stronghold.lineup_search import plan_lineup
        r = plan_lineup(ban_code="MATK",level=6,slots=2,owned=["角峰","锏","耶拉","灵知","野鬃"],
                        targets={"谢拉格":6,"卡西米尔":3})
        panel = build_components("plan_lineup",r)[0]
        self.assertIn(f"{len(panel['rows'])}组补位示例",panel["note"])

    def test_ordinary_draw_baseline_separated_by_lock_policy(self):
        from stronghold import round_context as ctx
        params = pair(offers=["灵知","初雪"], initial_free=0, budget=3,steps=[dict(round_no=7, income=5)])
        plan = hunt(**params)
        plain = plan["without_freeze"]["ordinary_only"]
        self.assertAlmostEqual(plain,1-(1699/1735)**15)
        self.assertAlmostEqual(plain,hunt(**params,on_gain=False,allow_freeze=False)["probability"])
        self.assertEqual(plan["ordinary_only"],1)
        self.assertNotIn("ordinary_only",hunt(**params,on_gain=False)["without_freeze"])
        self.assertIn("不锁最高26.99%",build_components(NAME,plan)[0]["note"])
        note = ctx.finish_note([(NAME,plan)])
        self.assertIn("禁锁且关闭获得时刷新效果才是26.99%",note)
        self.assertIn("保底一次",note)
        self.assertIn("可跨轮分别付款",note)
        self.assertFalse(ctx._purchase_formula(plan))

    def test_buy_and_freeze_preserves_only_unsold_positions(self):
        a = pair(offers=["灵知", "初雪"], initial_free=0, budget=2,
                 steps=[dict(round_no=7, income=5)])
        self.assertEqual(hunt(**a)["probability"], 0)
        v = hunt(**dict(a,budget=3))
        self.assertEqual(v["probability"], 1.)
        bought, locked = v["dry_route"][0]["actions"]
        self.assertEqual(locked["refill"], 1)
        self.assertEqual(set(locked["keep"] + bought["buy"]), {"初雪","灵知"})
        self.assertEqual(v["dry_route"][1]["closing"], 2)
        # Three fresh rows. If none of the first five slots is from the
        # covenant, the replacement in the final slot can still give 初雪.
        reserve = (1699/1735)**5 - (1516/1735)**5 * 36/219
        self.assertAlmostEqual(v["without_freeze"]["probability"], 1-reserve*(1699/1735)**10)

    def _paired_options(self, **change):
        return dict(dict(round_no=10,deadline=11,level=6,budget=5,ban_code="GCSF",
                         caps=[2,3],offers=["魔王"],steps=[dict(round_no=11,income=6)],
                         routes=[["魔王","妮芙"],["折桠","真理"]]),**change)

    def _upgrade_trace(self, **changes):
        args = dict(round_no=6,deadline=7,budget=8,level=3,target=4,upgrade_price=3,by_opening=True,
                    initial_free=1,caps=[2,2],steps=[dict(round_no=7,income=5)],
                    ban_code="MATK",routes=[["初雪","灵知"]])
        return hunt(**{**args,**changes})

    def _two_in_shop(self, **changes):
        raw = dict(round_no=6,deadline=7,level=4,ban_code="MATK",budget=3,
                   routes=[["灵知","初雪"]],offers=["灵知","初雪"],steps=[dict(round_no=7,income=5)])
        return hunt(**{**raw,**changes})

    def test_goal_switch_reuses_two_reserved_turns_and_either_order_of_observations(self):
        from stronghold import round_context as ctx
        base = ("联合终极 MATK，第6轮四本不升，手里4块，眼前没货，有1次免费刷。下轮只发5块，"
                "普通不结转，两轮各最多手刷2次，都得留1块。满池。第7轮结束前初雪和灵知各买一张机会？允许锁店。")
        change = "我改主意了，俩里买到任意一个就行，别的条件都不变，几率变多少？"
        miss = "我刚用掉免费刷，什么都没出，接下来呢？"
        again = "我又刷了一次，只出了灵知，接下来呢？"
        revert = "还是两人都要，其他不变。"
        for tail in ([change],[miss,change],[change,miss],[miss,again,change],[change,miss,again],[miss,change,revert]):
            c = ctx.anchors(tail[-1],[base,*tail[:-1]])
            self.assertTrue(ctx.refers_to_plan(tail[-1],[base,*tail[:-1]]))
            raw = dict(round_no=6,deadline=7,level=4,budget=4,ban_code="MATK",routes=c["双人目标"])
            args = json.loads(ctx.with_constraints(json.dumps(raw),c))
            self.assertTrue(args["compare_pair"])
            self.assertEqual(sorted(args["steps"],key=lambda s:s["round_no"]),pair()["steps"])
            self.assertEqual((args["caps"],args["initial_free"]),([2,2],1))
            plan = run_local_tool(NAME,args)
            calls = [(NAME,plan)]
            self.assertFalse(ctx.inspect(c,calls))
            diff = ctx.finish_change(c,calls)
            text = ctx.finish_note(calls,c)
            self.assertIn(diff["delta"],text)
            if miss not in tail:
                self.assertEqual(diff["delta"],"提高50.58个百分点")
                self.assertEqual([r[2] for r in diff["rows"]],["免费手刷"]*2)
            elif again in tail:
                self.assertEqual((plan["best_first"],plan["probability"]),("锁店",1.0))
                self.assertEqual(plan["resume"]["rolls_left"],0)
                self.assertEqual([e["cost"] for e in plan["resume"]["history"]],[0,1])
                self.assertIn("下轮能花4块",text)
                self.assertIn("下轮买灵知",str(build_components(NAME,plan)))
            else:
                self.assertEqual(plan["resume"]["money"],4)
                self.assertEqual(len(plan["played"]),1)
                self.assertEqual(diff["delta"],("降低" if revert in tail else "提高")+"45.08个百分点")
                self.assertIn("买一人至少要3块",text)

    def test_switch_after_buy_uses_only_the_remaining_cash_and_preserves_later_rolls(self):
        from stronghold import round_context as ctx
        base = ("MATK，满池，四本不升。第7轮5块，见过这排都没用，有一次免费刷。"
                "第8轮共给4块，普通清零，可锁店，两轮各至多手刷两次、各要留一块。最迟第8轮结束，初雪灵知都买下的机会如何？")
        switch = "把目标改成两人里买到任意一个，其余不改。首步不变吗？概率多少？"
        prior = [base,"我刚用掉免费刷，只出了灵知，接下来呢？","我已经买了灵知，接下来呢？"]
        for after in ([],["我又刷了一次，什么都没出，接下来呢？"]):
            c = ctx.anchors(switch,prior+after)
            a = pair(round_no=7,deadline=8,budget=5,routes=c["双人目标"],
                     steps=[dict(round_no=7,reserve=1),dict(round_no=8,income=4,reserve=1)])
            args = json.loads(ctx.with_constraints(json.dumps(a),c))
            p = hunt(**args)
            self.assertEqual((p["best_first"],p["resume"]["money"]),("已达成",2-len(after)))
            self.assertIn("无需再买",str(build_components(NAME,p)))
            self.assertNotIn("已买齐",str(build_components(NAME,p)))
            alt = hunt(**dict(args,routes=[["初雪","灵知"]],compare_pair=False))
            self.assertEqual(p["other_goal"]["probability"],alt["probability"])
            self.assertIsNotNone(ctx.finish_change(c,[(NAME,p)]))
            if not after:
                both = hunt(**dict(args,compare_pair=False))
                self.assertIsNone(ctx.finish_change(c,[(NAME,both)]))
                self.assertIsNotNone(ctx.finish_change(c,[(NAME,both),(NAME,alt)]))
                self.assertIsNone(ctx.finish_change(c,[(NAME,both),(NAME,hunt(**dict(args,routes=alt["routes"],played=args["played"][:1])))]))

    def test_compare_pair_requires_two_names_and_retains_explicit_comparison_inputs(self):
        from stronghold import round_context as ctx
        for override in (dict(compare_pair="true"),dict(routes=[["初雪"]]),dict(routes=[["初雪"],["初雪"]]),
                         dict(routes=[["初雪","灵知"],["灵知"]]),dict(compare_next=dict(income=1)),
                         dict(funding_times=True),dict(routes=[["初雪","灵知"],["蓝毒","角峰"]])):
            with self.assertRaises(ValueError):
                hunt(**dict(pair(compare_pair=True),**override))
        base = ("MATK第6轮四本不升级，手里4块，眼前没货，有1次免费刷。下轮给5块，"
                "两轮各最多手刷2次，都得留1块。满池。第7轮结束前买齐初雪和灵知。")
        c = ctx.anchors("改成任一人就行。",[base])
        trial = pair(routes=c["双人目标"],compare_pair=False,initial_free=0,caps=0,steps=[dict(round_no=7,income=7,reserve=0)])
        a = json.loads(ctx.with_constraints(json.dumps(trial),c))
        for key in ("caps","initial_free","compare_pair"):
            self.assertEqual(a[key],trial[key])
        self.assertIn(trial["steps"][0],a["steps"])
        self.assertNotIn("other_goal",hunt(**a))
        self.assertIsNone(ctx.finish_change(c,[(NAME,hunt(**dict(a,compare_pair=True)))]))

    def test_change_and_verified_roll_in_one_message(self):
        from stronghold import round_context as ctx
        base = ("MATK第6轮四本不升级，手里4块，眼前没货，有1次免费刷。下轮给5块，"
                "两轮各最多手刷2次，都得留1块。满池。第7轮结束前买齐初雪和灵知。")
        for phrase in ("我刚用掉免费刷，只出了初雪，改成任一个就行。","任意一个就行。我刚用掉免费刷，只出了初雪。"):
            c=ctx.anchors(phrase,[base])
            self.assertEqual(c["本轮实况"],[dict(roll=["初雪"],used_free=True)])
            self.assertEqual(c["双人目标"],[["初雪"],["灵知"]])
            self.assertEqual(c["原条件"]["双人目标"],pair()["routes"])
        for phrase in ("我刚用掉免费刷，出了一个，改成任一个就行。","队友用掉了免费刷，只出了初雪。任一人就行。"):
            self.assertNotIn("原条件",ctx.anchors(phrase,[base]))

    def test_no_automatic_switch_after_uncertain_observation_or_hypothetical_target(self):
        from stronghold import round_context as ctx
        base = ("MATK第6轮四本不升级，手里4块，眼前没货，有1次免费刷。下轮给5块，"
                "两轮各最多手刷2次，都得留1块。满池。第7轮结束前买齐初雪和灵知。")
        roll = "我刚用掉免费刷，只出了初雪，现在买还是锁？"
        for phrase in ("我刚用掉免费刷，出了一个，接下来呢？","队友刚用掉免费刷，只出了初雪。",
                       "假如我买了初雪呢？","改追角峰。","换局了。","我刚刷了，还不知道出了谁。"):
            c=ctx.anchors("改成任意一人就行。",[base,phrase])
            self.assertNotIn("本轮实况",c)
            self.assertNotIn("原条件",c)
        for phrase in ("不改成任意一个就行。","任意一个先买，后面买齐。","如果改成任意一个就行呢？"):
            c=ctx.anchors(phrase,[base,roll])
            self.assertNotIn("原条件",c)
            self.assertNotEqual(c.get("双人目标"),[["初雪"],["灵知"]])

    def test_find_partner_references_track_amount_corrections_and_stock(self):
        from stronghold import round_context as ctx
        original = ("联合终极 MATK，四本满池不升。第6轮手上3块，眼前有砾和极光各一张，普通不结转，禁止锁店，"
                    "两轮都不手刷。不计任何获得时触发。下轮总收入2块。最迟第7轮末能把这两个人买齐吗？")
        prior = [original,"说反了，手上实际是2块，下轮总收入改为3块。其他不变，还能买齐吗？",
                 "手上改成3块，别的仍按刚才说的。分别先买谁机会更大？差几个百分点？"]
        for i,(budget,income) in enumerate(((3,2),(2,3),(3,3))):
            c = ctx.anchors(prior[i],prior[:i])
            raw = dict(round_no=6,deadline=7,level=4,ban_code="MATK",routes=[["砾","极光"]],budget=budget)
            a = json.loads(ctx.with_constraints(json.dumps(raw),c))
            self.assertEqual(a["steps"],[dict(round_no=7,income=income)])
            self.assertEqual(a["offers"],["极光","砾"])
            self.assertFalse(a["on_gain"])
            self.assertFalse(a["allow_freeze"])
            self.assertEqual(a["caps"],0)
            p = hunt(**a)
            self.assertFalse(ctx.inspect(c,[(NAME,p)]))
            if i<2:
                self.assertEqual(p["probability"],0)
            if i==0:
                self.assertGreater(p["partner_search"][0]["first_seen"],0)
                self.assertEqual(p["partner_search"][0]["direct"],0)
                self.assertIn("还差1块",build_components(NAME,p)[1]["note"])
        self.assertEqual(p["best_first"],"买砾")
        by_name = {r["bought"]:r for r in p["partner_search"]}
        for name,missing,copies in (("砾","极光",36),("极光","砾",28)):
            result = by_name[name]
            self.assertEqual((result["target"],result["copies"],result["total"]),(missing,copies,1735))
            self.assertNotIn("locked",result)
            self.assertAlmostEqual(result["direct"],1-(1-copies/1735)**5)
        self.assertIn("先买砾比先买极光高2.14个百分点",ctx.finish_note([(NAME,p)],c))
        done = ctx.anchors("我先拿了砾，直接过轮呢？",prior)
        a = json.loads(ctx.with_constraints(json.dumps(dict(raw,offers=["砾","极光"])),done))
        self.assertEqual(hunt(**a)["partner_search"],[by_name["砾"]])

    def test_find_partner_only_attaches_to_two_current_offers(self):
        from stronghold import round_context as ctx
        def read(shop,goal):
            return ctx.anchors(f"MATK，第6轮四本3块，{shop}，下轮给3块，两轮不手刷。最晚第7轮能{goal}吗？")
        for goal in ("把这两个买齐","买齐这两位","把这两张都拿下","把这两个人凑齐","把这俩买齐"):
            self.assertEqual(read("眼前有砾和极光",goal)["双人商店"]["眼前"],["极光","砾"])
        for clause in ("队友眼前有砾和极光","上轮这排有砾和极光","店里有砾和极光吗？","眼前有砾和极光，还有初雪",
                       "如果这排有砾和极光","这排没有砾和极光","眼前有砾和极光和灵知"):
            self.assertNotIn("双人目标",read(clause,"把这两个人买齐"),clause)

    def test_find_partner_freeze_and_first_guarantee_pay_for_the_missing_card(self):
        p = self._two_in_shop()
        by_name = {r["bought"]:r for r in p["partner_search"]}
        for name,x in by_name.items():
            self.assertEqual((x["locked"],x["free"],x["paid"],x["cost"],x["available"]),(1.,0,2,3,5))
            actual = self._two_in_shop(played=[dict(buy=name)])
            self.assertEqual(actual["partner_search"],[x])
            self.assertAlmostEqual(actual["without_freeze"]["probability"],x["direct"])
        boost = (1516/1735)**5*36/219
        g = by_name["灵知"]
        self.assertAlmostEqual(g["first_change"],boost)
        self.assertAlmostEqual(g["first_seen"],1-(1699/1735)**5+boost)
        self.assertAlmostEqual(g["direct"],1-((1699/1735)**5-boost)*(1699/1735)**10)
        self.assertAlmostEqual(by_name["初雪"]["direct"],1-(1703/1735)**15)
        off = self._two_in_shop(on_gain=False,played=[dict(buy="灵知")])["partner_search"][0]
        self.assertNotIn("first_change",off)
        self.assertAlmostEqual(off["direct"],1-(1699/1735)**15)
        self.assertEqual(self._two_in_shop(budget=6)["probability"],1.)
        self.assertNotIn("partner_search",self._two_in_shop(budget=6))

    def test_find_partner_guarantee_can_displace_a_nonmember(self):
        p = self._two_in_shop(routes=[["灵知","蓝毒"]],offers=["灵知","蓝毒"],played=[dict(buy="灵知")])
        x, = p["partner_search"]
        loss = ((1735-219-28)/1735)**4 * 28/1735
        self.assertAlmostEqual(x["first_change"],-loss)
        self.assertAlmostEqual(x["direct"],1-((1707/1735)**5+loss)*(1707/1735)**10)
        self.assertIn("概率少",build_components(NAME,p)[1]["note"])

    def test_find_partner_paid_cap_reserve_and_grants_after_purchase(self):
        p = self._two_in_shop(steps=[dict(round_no=7,income=6,free=1,reserve=1,due=3,late=2)],caps=[0,2])
        for option in p["partner_search"]:
            self.assertEqual((option["available"],option["free"],option["paid"]),(4,1,1))
        paid = self._two_in_shop(economy="利滚利",budget=8,played=[dict(buy="灵知")],
                                 steps=[dict(round_no=7,income=0)],caps=[0,4])
        self.assertEqual(paid["partner_search"][0]["available"],6)
        self.assertEqual(paid["partner_search"][0]["paid"],3)
        self.assertEqual(paid["best_first"],"买初雪")
        self.assertLess(paid["partner_search"][0]["direct"],paid["probability"])

    def test_find_partner_not_locking_still_allows_a_purchase_now(self):
        from stronghold import round_context as ctx
        q = ("MATK，第6轮四本，普通不结转，不升级，满池。这排有初雪和灵知各一张，没空格。"
             "手上6块，下轮给5块。想在第7轮结束前把这两人都买下，可锁店，成功率多少？")
        p = self._two_in_shop(budget=6,played=[dict(buy="灵知")])
        self.assertEqual(p["without_freeze"]["probability"],1.)
        for line,flag in (("那不锁店呢？","只问不锁"),("那不锁直接过轮呢？","直接过轮")):
            c = ctx.anchors(line,[q,"我刚买了灵知，接下来呢？"])
            self.assertTrue(c.get(flag))
            marked = ctx.report_plan(c,p)
            first = build_components(NAME,marked)[0]
            self.assertIn("33.77%",first["rows"][0])
            self.assertIn("现在买初雪",first["note"])
            self.assertIn("100.00%",first["note"])
            self.assertEqual("直接过轮" in first["title"],flag=="直接过轮")
            table = build_components(NAME,marked)[1]
            choices = {r[0]:r[-1] for r in table["rows"]}
            if flag=="只问不锁":
                self.assertNotIn("锁店",choices)
                self.assertEqual(choices["手刷"],"26.99%")
                self.assertIn("不锁店的走法",table["title"])
            else:
                self.assertIn("可锁店",table["title"])
                self.assertEqual(choices["手刷"],"51.65%")

    def test_find_partner_response_distinguishes_seen_and_bought_after_followup(self):
        from stronghold import round_context as ctx
        q = ("联合终极 MATK，第6轮四本，普通不结转，不升级，满池。这排有初雪和灵知各一张，没空格。"
             "我现在只有3块，下轮给5块，没免费刷。想在第7轮结束前把这两人都买下，能锁，成功率多少？")
        first = "我刚买了灵知，接下来呢？"
        for last in ("我刚买了灵知，不锁店呢？","那不锁的话还有几成？","直接过轮呢？"):
            old = [q] if "买了" in last else [q,first]
            self.assertTrue(ctx.refers_to_plan(last,old))
            c = ctx.anchors(last,old)
            self.assertEqual(c["本轮实况"],[dict(buy="灵知")])
            self.assertTrue(c["直接过轮" if "过轮" in last else "只问不锁"])
            p = self._two_in_shop(played=c["本轮实况"])
            report = ctx.report_plan(c,p)
            parts = build_components(NAME,report)
            self.assertTrue(parts[0]["id"].startswith("finish-search-"))
            self.assertIn("18.33%",parts[0]["rows"][0])
            self.assertIn("33.77%",parts[0]["rows"][0])
            self.assertIn("100.00%",parts[0]["rows"][0])
            self.assertIn("8.37个百分点",ctx.finish_note([(NAME,p)],c))
        for line in ("我刚买了灵知，已经过轮了。","假如我刚买了灵知，接下来呢？","我没买灵知，不锁呢？"):
            self.assertNotIn("本轮实况",ctx.anchors(line,[q]))
        self.assertNotIn("本轮实况",ctx.anchors("不锁呢？",[q,first,"换局了。"]))

    def test_played_level_preserves_the_visible_single_card_and_cost(self):
        from stronghold import round_context as ctx
        q,_,args = self._opening_question()
        for key in ("offers","level","steps"):
            args.pop(key)
        for line in ("我已升到四本了，还没刷，接下来呢？","我刚升了一级，剩一块，下一步呢？"):
            context = ctx.anchors(line,[q])
            self.assertTrue(ctx.refers_to_plan(line,[q]))
            raw = json.loads(ctx.with_constraints(json.dumps(args),context))
            self.assertEqual(raw["offers"],["角峰"])
            self.assertEqual(raw["steps"],[dict(round_no=6,income=3)])
            plan = hunt(**raw)
            s = plan["resume"]
            self.assertEqual((s["level"],s["money"],s["empty"],s["seen"]),(4,1,1,["角峰"]))
            self.assertEqual((s["free"],s["rolls_left"],s["total"]),(0,0,1736))
            self.assertEqual(plan["best_first"],"买角峰")
            self.assertAlmostEqual(plan["probability"],1-(1707/1735)**5)
            self.assertFalse(ctx.inspect(context,[(NAME,plan)]))
            self.assertIn("升本没有换排",build_components(NAME,plan)[0]["note"])

    def test_played_upgrade_and_purchase_commute_before_new_draws(self):
        from stronghold import round_context as ctx
        _,base,args = self._opening_question()
        bound = json.loads(ctx.with_constraints(json.dumps(args),base))
        pick,up = dict(buy="角峰"),dict(to=4)
        plan = hunt(**bound,played=[pick])
        self.assertEqual(plan["resume"]["required_cash"],1)
        self.assertEqual(plan["resume"]["required_level"],4)
        self.assertEqual(plan["best_first"],"升本")
        for events in ([pick,up],[up,pick]):
            p = hunt(**bound,played=events)
            s = p["resume"]
            self.assertEqual((s["empty"],s["money"],s["total"]),(2,0,1735))
            self.assertEqual(p["best_first"],"过轮")
            self.assertAlmostEqual(p["probability"],plan["probability"])

    def test_played_level_before_and_after_roll_change_lock_refill(self):
        for early in (True,False):
            trace = [dict(to=4),dict(roll=["初雪"],used_free=False)]
            if not early:
                trace.reverse()
            p = self._upgrade_trace(played=trace,initial_free=0,caps=[1,2],steps=[dict(round_no=7,income=6)])
            s = p["resume"]
            self.assertEqual((s["empty"],s["money"],s["rolls_left"]),(int(not early),4,0))
            lock = next(m for m in p["first"] if m["action"]=="锁店")
            self.assertEqual(lock["opening"]["fresh"],s["empty"])
            self.assertAlmostEqual(lock["probability"],0 if early else 32/1736)

    def test_played_empty_last_roll_explains_expiring_money(self):
        p = self._upgrade_trace(initial_free=0,caps=[1,2],steps=[dict(round_no=7,income=4)],
                                played=[dict(to=4),dict(roll=[])])
        self.assertEqual(p["probability"],0)
        self.assertEqual(p["resume"]["last_shortfall"],dict(cost=6,funds=4,gap=2))
        note = build_components(NAME,p)[0]["note"]
        self.assertIn("余钱不结转，下轮新领4块",note)
        self.assertIn("买齐要6块，还差2块",note)
        self.assertNotIn("last_shortfall", self._upgrade_trace(played=[dict(to=4),dict(roll=[])])["resume"])

    def test_played_free_roll_and_pending_covenant_after_upgrade(self):
        p = self._upgrade_trace(played=[dict(to=4),dict(roll=["灵知"],used_free=True),dict(buy="灵知",left=2)])
        s = p["resume"]
        self.assertEqual((s["level"],s["money"],s["free"],s["rolls_left"]),(4,2,0,1))
        self.assertEqual(s["pending"],"灵知")
        self.assertEqual([x["cost"] for x in s["history"]],[3,0,3])
        self.assertIn("谢拉格保底",build_components(NAME,p)[0]["note"])
        move = next(m for m in p["first"] if m["action"]=="过轮")
        drawn = move["opening"]["partner_draw"]
        self.assertAlmostEqual(drawn["extra"],(1516/1735)**5*36/219)
        self.assertAlmostEqual(drawn["natural"],1-(1699/1735)**5)

    def test_played_upgrade_caps_and_prices_are_checked_at_each_step(self):
        for events in ([dict(to=5)],[dict(to=4),dict(to=4)],[dict(to=4,roll=[])],[dict(to=True)],
                       [dict(to=4,left=4)],[dict(roll=["灵知"])],[dict(roll=[],used_free=False)],
                       [dict(to=4),dict(buy="初雪")],[dict(to=4),dict(roll=[],used_free=1)]):
            with self.subTest(events=events),self.assertRaises(ValueError):
                self._upgrade_trace(played=events)
        with self.assertRaisesRegex(ValueError,"不能升到"):
            self._upgrade_trace(by_opening=False,steps=[dict(round_no=6,ceiling=3)],played=[dict(to=4)])
        p = self._upgrade_trace(budget=30,target=5,played=[dict(to=4),dict(to=5)])
        s = p["resume"]
        self.assertEqual(s["money"],27-Plan(round_no=6,deadline=7,budget=30).prices[4])
        self.assertEqual(s["empty"],p["rows"][5]["slots"]-p["rows"][3]["slots"])

    def test_played_completion_before_an_upgrade_still_requires_it(self):
        from stronghold import round_context as ctx
        _,c,args = self._opening_question()
        raw = json.loads(ctx.with_constraints(json.dumps(args),c))
        raw.update(budget=5,offers=["角峰","蓝毒"])
        events = [dict(buy="角峰"),dict(buy="蓝毒")]
        p = hunt(**raw,played=events)
        self.assertTrue(p["already_met"])
        self.assertEqual(p["resume"]["required_level"],4)
        self.assertIn("还需升4本",str(build_components(NAME,p)[0]["rows"]))
        done = hunt(**raw,played=events+[dict(to=4)])
        self.assertEqual(done["resume"]["money"],0)
        self.assertNotIn("required_level",done["resume"])

    def test_played_upgrade_followup_carries_the_coupon_across_messages(self):
        from stronghold import round_context as ctx
        q = ("联合终极 MATK，第6轮三本，升四现在3块。手里8块，1次免费刷，眼前没货。普通不结转，下轮只领5块。"
             "第7轮开店必须四本，不再升级。两轮各最多手刷2次，可锁店。按满池，想7轮结束前买齐初雪和灵知，是先升还是先刷？")
        prior = [q,"我刚用掉了免费刷，只出了初雪，先拿吗？","买了初雪，下一步呢？"]
        c = ctx.anchors("我升到四本了，剩两块，下一步呢？",prior)
        raw = dict(round_no=6,deadline=7,ban_code="MATK",budget=8,routes=[["灵知","初雪"]])
        a = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(a["played"],[dict(roll=["初雪"],used_free=True),dict(buy="初雪"),dict(to=4,left=2)])
        self.assertEqual(a["initial_free"],1)
        plan = hunt(**a)
        self.assertEqual(plan["resume"]["empty"],2)
        self.assertFalse(ctx.inspect(c,[(NAME,plan)]))
        self.assertTrue(ctx.report_plan(c,self._upgrade_trace())["_condition_comparison"])
        for override in (dict(budget=2),dict(level=4),dict(offers=["初雪"])):
            self.assertNotIn("played",json.loads(ctx.with_constraints(json.dumps({**raw,**override}),c)))
        for line in ("我打算升到四本，接下来呢？","假如我已经升到四本了，接下来呢？","我刚用掉了免费刷，下一步呢？",
                     "我已经升了四本吗？","我已升到四本，接着又花钱干别的，下一步呢？","我刚升本了，我没买初雪。"):
            self.assertNotIn("本轮实况",ctx.anchors(line,[q]),line)

    def test_played_roll_recomputes_even_when_the_player_disagreed(self):
        from stronghold import round_context as ctx
        for limit in (2,3):
            raw = self._paired_options(purchase_limit=limit)
            prior = hunt(**raw)
            played = [{"roll":["妮芙"]}]
            p = hunt(**raw,played=played)
            self.assertEqual(p["played"],played)
            state = p["resume"]
            self.assertEqual((state["money"],state["rolls_left"],state["seen"],state["free"]),(4,1,["妮芙"],0))
            self.assertEqual(state["held"],[])
            self.assertEqual(state["total"],2070)
            alt = hunt(**dict(raw,budget=4,caps=[1,3],offers=["妮芙"]))
            self.assertAlmostEqual(p["probability"],alt["probability"])
            self.assertNotEqual(prior["probability"],p["probability"])
            if limit==2:
                self.assertEqual(p["best_first"],"手刷")
                chosen = next(x for x in prior["next_row"]["choices"] if x["seen"]==["妮芙"])
                self.assertAlmostEqual(p["probability"],chosen["probability"])
            table = build_components(NAME,p)[0]
            self.assertTrue(table["id"].startswith("finish-played-"))
            self.assertIn("还剩4块",table["note"])
            self.assertIn("妮芙",ctx.finish_note([(NAME,p)]))
            self.assertNotIn("原排只见",str(table))

    def test_played_purchase_counts_stock_limit_and_actual_holes(self):
        history = [dict(buy="魔王"),dict(roll=["真理","折桠"])]
        p = hunt(**self._paired_options(played=history,purchase_limit=3))
        s = p["resume"]
        self.assertEqual((s["money"],s["held"],s["slots_left"],s["total"]),(0,["魔王"],2,2069))
        self.assertEqual(s["empty"],0)
        self.assertEqual((s["rolls_left"],s["can_roll_now"]),(1,0))
        self.assertIn("还能刷0次",str(build_components(NAME,p)))
        self.assertEqual(p["probability"],1)
        self.assertEqual(p["best_first"],"锁店")
        lock = next(r for r in p["first"] if r["action"]=="锁店")
        self.assertEqual(lock["opening"]["fresh"],0)
        self.assertEqual(set(lock["opening"]["next_buy"]),{"真理","折桠"})
        self.assertIn("补0格",str(build_components(NAME,p)[0]))
        two = hunt(**self._paired_options(played=history))
        self.assertEqual(two["resume"]["slots_left"],1)
        self.assertEqual(two["resume"]["remaining"],[["妮芙"]])
        self.assertAlmostEqual(two["probability"],float(1-Fraction(2059,2069)**15))
        self.assertEqual(two["if_third_allowed"]["probability"],1)
        self.assertEqual(two["if_third_allowed"]["resume"]["held"],["魔王"])
        self.assertNotIn("锁店",[m["action"] for m in two["first"]])
        p = hunt(**self._paired_options(played=[dict(roll=["妮芙","魔王"]),dict(buy="魔王")]))
        self.assertEqual(p["resume"]["empty"],1)
        self.assertEqual(p["probability"],1)
        self.assertEqual(p["best_first"],"锁店")
        self.assertEqual(next(x for x in p["first"] if x["action"]=="锁店")["opening"]["fresh"],1)

    def test_played_multiple_rows_use_free_then_cash_and_no_stale_offers(self):
        p = hunt(**self._paired_options(initial_free=1,played=[dict(roll=["妮芙"]),dict(roll=[])]))
        r = p["resume"]
        self.assertEqual((r["money"],r["free"],r["rolls_left"],r["seen"]),(4,0,0,[]))
        self.assertEqual([item["action"] for item in p["first"]],["过轮"])
        self.assertEqual([item["cost"] for item in r["history"]],[0,1])
        self.assertEqual(p["budget"],5)
        self.assertEqual(p["offers"],["魔王"])
        done = hunt(**self._paired_options(played=[dict(roll=["真理","折桠"]),dict(buy="真理"),dict(buy="折桠")]))
        self.assertTrue(done["already_met"])
        self.assertEqual(done["resume"]["money"],1)
        self.assertEqual(done["probability"],1)
        self.assertIn("已买齐",str(build_components(NAME,done)))

    def test_played_impossible_observations_do_not_become_a_new_start(self):
        for changes in (dict(played=[]),dict(played="手刷"),dict(played=[{}]),dict(played=[{"roll":None}]),
                        dict(played=[{"buy":"魔王","roll":["妮芙"]}]),dict(played=[dict(buy="真理")]),
                        dict(played=[dict(roll=["没这人"])]),dict(played=[dict(roll=["真理"]*2)]),
                        dict(played=[dict(roll=["真理"])],taken={"真理":36}),
                        dict(played=[dict(buy="魔王")],budget=3),dict(played=[dict(roll=[])]*3),
                        dict(played=[dict(roll=[]),dict(buy="魔王")]),
                        dict(played=[dict(roll=[])],steps=[dict(round_no=10,reserve=5)]),
                        dict(played=[dict(buy="魔王"),dict(roll=[])],budget=4)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                hunt(**self._paired_options(**changes))
        with self.assertRaises(ValueError):
            hunt(round_no=2,deadline=3,budget=3,row_chance=.5,buy_price=2,played=[dict(roll=[])])

    def test_played_followups_preserve_original_caps_and_known_income(self):
        from stronghold import round_context as ctx
        q = ("联合终极 GCSF，第10轮六本只剩5块，11轮只给6块，普通清零。当前排只有魔王有用，满格。"
             "手刷上限这轮2次下轮3次，没免费，可锁。满池，魔王加妮芙或折桠加真理，最迟下轮买齐一组，最多买两人。买还是刷？")
        line = "我刚刷了一次，只出了妮芙，现在买还是接着刷？"
        again = "我又刷了一次，这次只出了真理和折桠，接下来呢？"
        self.assertTrue(ctx.refers_to_plan(line,[q]))
        self.assertTrue(ctx.refers_to_plan(again,[q,line]))
        c = ctx.anchors(again,[q,line])
        self.assertEqual(c["本轮实况"],[dict(roll=["妮芙"]),dict(roll=["折桠","真理"])])
        raw = self._paired_options()
        for k in ("caps","offers","steps"):
            raw.pop(k)
        args = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(args["steps"],[dict(round_no=11,income=6)])
        self.assertEqual(args["caps"],[2,3])
        self.assertEqual(args["offers"],["魔王"])
        self.assertEqual(args["played"],c["本轮实况"])
        plan = hunt(**args)
        self.assertEqual(plan["resume"]["money"],3)
        self.assertEqual(plan["resume"]["rolls_left"],0)
        self.assertEqual(plan["probability"],1.)
        self.assertFalse(ctx.inspect(c,[(NAME,plan)]))
        self.assertIn("played",ctx.guide(c))
        self.assertNotIn("_condition_comparison",ctx.report_plan(c,plan))
        old = hunt(**self._paired_options())
        self.assertTrue(ctx.report_plan(c,old).get("_condition_comparison"))
        self.assertIn("实况",ctx.report_plan(c,old)["_pair_difference"])
        alt = json.loads(ctx.with_constraints(json.dumps(dict(raw,budget=3,offers=["真理","折桠"])),c))
        self.assertNotIn("played",alt)
        other = "我先买了魔王，然后刷了一次，只来了妮芙，接下来呢？"
        self.assertEqual(ctx.anchors(other,[q])["本轮实况"],[dict(buy="魔王"),dict(roll=["妮芙"])])
        for text in ("要是首刷只出了妮芙呢？","我还没刷，只是问问。","这次我没买魔王。","队友刚刷了一次，只出了真理。",
                     "新一局，我刚刷了一次，只出了真理。","刚刷了一次，只出了妮芙和未知干员。",
                     "刚刷了一次，只出了真理，钱是借来的。","我刚刷了一次，还能买齐吗？"):
            self.assertNotIn("本轮实况",ctx.anchors(text,[q]),text)
        for text in ("换局了。","这排我说错了。","改成只要真理。","回到没刷之前。"):
            self.assertNotIn("本轮实况",ctx.anchors(text,[q,line]),text)

    def test_played_remaining_cash_is_a_checkpoint_never_another_fee(self):
        from stronghold import round_context as ctx
        q = ("联合终极 GCSF，第10轮六本只剩5块，11轮只给6块，普通清零。当前排只有魔王有用，满格。"
             "手刷上限这轮2次下轮3次，没免费，可锁。满池，魔王加妮芙或折桠加真理，最迟下轮买齐一组，最多买两人。买还是刷？")
        for line in ("我刚刷了一次，只出了妮芙，还剩4块，接着刷吗？","我刚手刷了一次，手里还剩四块，这一排只有妮芙，怎么办？"):
            c = ctx.anchors(line,[q])
            self.assertEqual(c["本轮实况"],[dict(roll=["妮芙"],left=4)])
            a = json.loads(ctx.with_constraints(json.dumps(self._paired_options()),c))
            self.assertEqual(hunt(**a)["resume"]["money"],4)
        self.assertEqual(ctx.anchors("能多买一人转路了，其他不变。",[q,line])["purchase_limit"],3)
        self.assertEqual(ctx.anchors("能多买一人转路了，其他不变。",[q,line])["本轮实况"],c["本轮实况"])
        mismatch = ctx.anchors("刚刷了一次，只出了妮芙，钱还剩2块。",[q])
        with self.assertRaisesRegex(ValueError,"剩4块"):
            hunt(**self._paired_options(played=mismatch["本轮实况"]))
        for text in ("刚刷了一次，只出了妮芙，刚又刷了两次，还剩什么？",
                     "我刷了一次，只来了真理，应该再刷吗？我已经买了魔王，怎么办？",
                     "我又刷了一次，只出了真理。","第2刷只来了真理。","我没买魔王，刚刷了一次，只出了真理。"):
            self.assertNotIn("本轮实况",ctx.anchors(text,[q]),text)

    def test_played_no_roll_limit_and_exact_card_count(self):
        a = self._paired_options(played=[dict(roll=["魔王","妮芙"]),dict(buy="魔王")],caps=None)
        p = hunt(**a)
        self.assertIsNone(p["resume"]["rolls_left"])
        self.assertEqual(p["resume"]["total"],2069)
        self.assertEqual(p["resume"]["can_roll_now"],0)
        self.assertEqual(p["best_first"],"锁店")
        self.assertEqual(p["resume"]["slots_left"],1)
        for event in (dict(roll=[],left=True),dict(buy="魔王",left=0),dict(roll=[],left=4,unknown=True)):
            with self.assertRaises(ValueError):
                hunt(**self._paired_options(played=[event]))
        p = hunt(**self._paired_options(offers=["魔王"],taken={"魔王":10},played=[dict(buy="魔王")]))
        self.assertEqual(p["resume"]["total"],2060)
        a = self._paired_options(played=[dict(roll=["魔王"]),dict(buy="魔王"),dict(roll=["妮芙"])],budget=6)
        self.assertEqual(hunt(**a)["probability"],1)

    def test_played_names_are_unordered_only_within_a_single_row(self):
        from stronghold import round_context as ctx
        q = ("联合终极 GCSF，第10轮六本只剩5块，11轮只给6块，普通清零。当前排只有魔王有用，满格。"
             "手刷上限这轮2次下轮3次，没免费，可锁。满池，魔王加妮芙或折桠加真理，最迟下轮买齐一组，最多买两人。买还是刷？")
        c = ctx.anchors("我刷了一次，这排有真理和折桠，还剩4块，怎么走？",[q])
        raw = self._paired_options(played=[{"roll":["真理","折桠"]}])
        trial = hunt(**raw)
        self.assertFalse(ctx.inspect(c,[(NAME,trial)]))
        self.assertFalse(ctx.report_plan(c,trial).get("_condition_comparison"))
        raw.pop("steps")
        filled = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(filled["steps"],[dict(round_no=11,income=6)])
        self.assertEqual(filled["played"][0]["left"],4)
        for alt in ([dict(roll=["折桠"])],[dict(roll=[]),dict(roll=["真理","折桠"])]):
            other = hunt(**self._paired_options(played=alt))
            self.assertIn("实况",ctx.report_plan(c,other)["_pair_difference"])
        wrong = self._paired_options(played=[dict(roll=["真理","折桠"],left=2)])
        explicit = json.loads(ctx.with_constraints(json.dumps(wrong),c))
        self.assertEqual(explicit["played"],wrong["played"])
        with self.assertRaisesRegex(ValueError,"应剩4块"):
            hunt(**explicit)

    def test_both_accepted_pairs_and_the_original_shop_must_match(self):
        from stronghold import round_context as ctx
        q = ("联合终极 GCSF，第10轮六本只剩5块，11轮只给6块，普通清零。当前排只有魔王有用，满格。"
             "手刷上限这轮2次下轮3次，没免费，可锁。满池，魔王加妮芙或折桠加真理，最迟下轮买齐一组，最多买两人。买还是刷？")
        for i, c in enumerate([ctx.anchors(q),ctx.anchors("能多买一人转路了，仍然要原来两对中的一整对。",[q])]):
            original = self._paired_options(purchase_limit=2+i)
            correct = hunt(**original)
            self.assertFalse(ctx.inspect(c,[(NAME,correct)]))
            self.assertIn("不能混搭",ctx.guide(c))
            missing = dict(original)
            del missing["offers"]
            self.assertEqual(json.loads(ctx.with_constraints(json.dumps(missing),c))["offers"],["魔王"])
            for delta in (dict(routes=[["妮芙","真理"],["魔王","折桠"]]), dict(routes=[["真理","折桠"]]),
                          dict(offers=[]),dict(offers=["真理","魔王"]),dict(empty_slots=1)):
                bad = dict(original,**delta)
                self.assertEqual(json.loads(ctx.with_constraints(json.dumps(bad),c)),bad)
                wrong = hunt(**bad)
                self.assertTrue(ctx.inspect(c,[(NAME,wrong)]),delta)
                alt = ctx.report_plan(c,wrong)
                self.assertTrue(alt["_condition_comparison"])
                for table in build_components(NAME,alt):
                    self.assertTrue(table["title"].startswith("对照"))
                    self.assertIn("题设",table["note"])
                for order in ((correct,wrong),(wrong,correct)):
                    runs = [(NAME,v) for v in order]
                    self.assertFalse(ctx.inspect(c,runs))
                    self.assertEqual(ctx.finish_note(runs,c),ctx.finish_note([(NAME,correct)],c))

    def test_other_names_and_revision_of_alternative_pairs(self):
        from stronghold import round_context as ctx
        start = "MATK第9轮五本我有3块，下轮给6块。当前排只有蓝毒有用，没空格。"
        for phrase in ("蓝毒和角峰或者砾和极光","极光+砾或角峰＋蓝毒","角峰蓝毒成对或者砾极光成对"):
            q = start+phrase+"，最迟下轮买齐一组，不能混搭。"
            c = ctx.anchors(q)
            self.assertEqual(c.get("备选组合"),[["极光","砾"],["蓝毒","角峰"]],phrase)
            self.assertEqual(ctx.anchors("这排现在只有砾有用，其他不变。",[q])["备选明牌"],["砾"])
            self.assertNotIn("备选组合",ctx.anchors("改成只买蓝毒就算成功。",[q]))
        for phrase in ("角峰和蓝毒或极光和砾或初雪和灵知","如果砾和极光或角峰和蓝毒","不要蓝毒和角峰或者砾和极光",
                       "角峰和蓝毒或极光和砾，可以混搭","某人加蓝毒或砾加极光","角峰、蓝毒、砾、极光四选二"):
            self.assertNotIn("备选组合",ctx.anchors(start+phrase+"，最迟下轮买齐一组。"),phrase)

    def test_first_reveal_coincidences_and_split_payment(self):
        from stronghold import round_context as ctx
        result = hunt(**self._paired_options())
        row = result["next_row"]
        self.assertEqual(row["money"],4)
        choices = {frozenset(r["seen"]):r for r in row["choices"]}
        self.assertEqual(len(choices),16)
        self.assertAlmostEqual(sum(c["mass"] for c in choices.values()),1)
        self.assertAlmostEqual(sum(c["mass"]*c["probability"] for c in choices.values()),result["probability"])
        high = choices[frozenset(("魔王","妮芙"))]
        self.assertEqual(high["probability"],1)
        self.assertEqual(high["steps"][-1]["action"],"锁店")
        self.assertEqual(high["steps"][-1]["refill"],1)
        self.assertEqual(set(high["steps"][0]["buy"] + high["next_buy"]),{"魔王","妮芙"})
        cheap = choices[frozenset(("真理","折桠"))]
        self.assertTrue(cheap["steps"][0]["complete"])
        self.assertEqual(cheap["left"],1)
        single = choices[frozenset(["魔王"])]
        self.assertEqual(single["steps"],[dict(rolls=1,paid=1,level=6)])
        self.assertLess(choices[frozenset(["魔王","真理"])]["probability"],1)
        text = str(build_components(NAME,result))
        for part in ("同时出现","补1格","下轮买","0.49个百分点"):
            self.assertIn(part,text)
            self.assertIn(part,ctx.finish_note([(NAME,result)]))
        self.assertEqual(json.loads(json.dumps(result,ensure_ascii=False))["next_row"],row)

    def test_turning_to_another_pair_when_no_money_is_left(self):
        from stronghold import round_context as ctx
        result = hunt(**self._paired_options(purchase_limit=3))
        row = result["next_row"]
        self.assertEqual((row["held"],row["money"]),(["魔王"],0))
        self.assertEqual(len(row["choices"]),8)
        for option in row["choices"]:
            if option["seen"]:
                self.assertEqual(option["steps"],[dict(action="锁店",keep=option["seen"],refill=0)])
        both = next(v for v in row["choices"] if v["seen"]==["折桠","真理"])
        self.assertEqual(both["next_buy"],["折桠","真理"])
        self.assertEqual(both["probability"],1.)
        self.assertIn("补0格",str(build_components(NAME,result)))
        self.assertIn("4.29个百分点",ctx.finish_note([(NAME,result)]))
        two = hunt(**self._paired_options())
        self.assertEqual(two["if_third_allowed"]["next_row"],row)
        fixed = ctx.report_plan({"purchase_limit":2},two)
        self.assertNotIn("4.29个百分点",str(build_components(NAME,fixed)))

    def test_no_invented_fresh_slots_or_same_turn_requirement(self):
        from stronghold import round_context as ctx
        c = ctx.anchors("GCSF第10轮六本手里6块，下轮给6块，两轮各能手刷3次，可锁。下轮买齐一组。")
        plan = hunt(**self._paired_options(budget=6,caps=3))
        self.assertFalse(ctx.inspect(c,[(NAME,plan)]))
        def review(line):
            return ctx.finish_review(c,[(NAME,plan)],line)
        for line in ("锁店留到第11轮用6块买第11轮自然开店（5格新牌）。","把妮芙锁住，下轮自然开店有五格新牌。"):
            self.assertIn("空格",review(line),line)
        for line in ("普通经济不结转，所以刷到一组就必须当轮付清。","两个人得在同一轮买齐。"):
            self.assertIn("跨轮",review(line),line)
        for line in ("不锁店，下轮自然开店有5格新牌。","锁住妮芙后，下轮手刷再看5格新牌。",
                     "锁店后下轮没有5格新牌。","并非必须当轮付清。","若要求同一轮买齐，就得换组。",
                     "这轮钱不结转，但两人不用同一轮买齐。","不能说两个人得在同一轮买齐。"):
            self.assertFalse(review(line),line)

    def test_pair_facts_allow_new_goals_but_not_invented_money_or_stock(self):
        from stronghold import round_context as ctx
        q = ("联合终极 GCSF，六本第10轮，普通清零。现在6块，眼前只有魔王有用，没空格。"
             "下轮给6块，两轮各能手刷3次，没有免费次数，可以锁。假设满池，"
             "11轮结束前凑齐魔王加妮芙或者真理加折桠都算赢，不能混搭。现在拿魔王还是刷？")
        c = ctx.anchors(q)
        base = self._paired_options(budget=6,caps=3)
        good = hunt(**base)
        self.assertFalse(ctx.inspect(c,[(NAME,good)]))
        for updates,reason in ((dict(taken={"妮芙":1}),"满池"),(dict(economy="只结转"),"普通"),
                              (dict(initial_free=2),"免费"),(dict(steps=[dict(round_no=11,income=6,free=1)]),"免费"),
                              (dict(deadline=12,steps=[dict(round_no=11,income=6),dict(round_no=12,income=5)]),"11轮")):
            wrong = hunt(**dict(base,**updates))
            self.assertIn(reason,ctx.inspect(c,[(NAME,wrong)]))
            self.assertIn(reason,build_components(NAME,ctx.report_plan(c,wrong))[0]["note"])
        for text in ("改成买齐折桠和真理，其他不变。","目标改为买齐妮芙和魔王。","现在不追魔王那组，改买另一组。",
                     "现在可以混搭了。","只要任意两人就行。","新一局，先前两对不算。"):
            self.assertNotIn("备选组合",ctx.anchors(text,[q]),text)
        c = ctx.anchors("改成当前排有两个空格，其他不变。",[q])
        self.assertEqual(c.get("备选明牌"),["魔王"])
        self.assertEqual(json.loads(ctx.with_constraints(json.dumps(base),c))["empty_slots"],2)
        for msg in ("如果这排只有真理有用，应该怎么拿？","假如明牌换成折桠呢？"):
            self.assertNotIn("备选明牌",ctx.anchors(msg,[q]),msg)
        self.assertEqual(ctx.anchors("改为本排只有3个空格，别的照旧。",[q])["原排空格"],3)
        self.assertNotIn("满池",ctx.anchors("如果队友拿走一半妮芙呢？",[q]).get("备选条件",{}))
        self.assertNotIn("无免费刷",ctx.anchors("如果手里有两次免费刷呢？",[q]).get("备选条件",{}))
        c = ctx.anchors("换成蓝毒加角峰或极光加砾，不能混搭。",[q])
        self.assertEqual(c.get("备选组合"),[["极光","砾"],["蓝毒","角峰"]])
        self.assertNotIn("备选明牌",c)
        for text,delta in (("队友把妮芙买光了。",dict(taken={"妮芙":10})),
                           ("现在换成只结转。",dict(economy="只结转")),
                           ("下轮另送1次免费手刷。",dict(steps=[dict(round_no=11,income=6,free=1)]))):
            now=ctx.anchors(text,[q])
            p=hunt(**dict(base,**delta))
            self.assertFalse(ctx.inspect(now,[(NAME,p)]),text)

    def test_pair_reveal_respects_manual_and_natural_draw_limits(self):
        from stronghold import round_context as ctx
        p = hunt(**self._paired_options(deadline=10,caps=1,steps=[]))
        self.assertTrue(p["next_row"]["choices"])
        table = str(build_components(NAME,p))
        self.assertNotIn("跨轮分别付款",table)
        self.assertNotIn("下轮买",table)
        self.assertIn("收手",table)
        c = {"跨轮组合":True,"有手刷限制线索":True}
        self.assertFalse(ctx.finish_review(c,[(NAME,p)],"这两人必须当轮付清。"))
        tri = hunt(**self._paired_options(budget=6,caps=3))
        for text in (ctx.finish_note([(NAME,tri)]),str(build_components(NAME,tri))):
            self.assertIn("妮芙10份",text)
            self.assertIn("真理28份",text)
            self.assertIn("折桠24份",text)
            self.assertIn("魔王10份",text)
        self.assertIn("来真理就买下",ctx.finish_note([(NAME,tri)]))

    def test_room_for_a_third_purchase_can_reverse_first_move(self):
        a = dict(ban_code="GCSF", level=6, round_no=10, deadline=11, budget=6,
                 steps=[dict(round_no=11, income=6)], caps=3, offers=["魔王"],
                 routes=[["魔王","妮芙"], ["真理","折桠"]])
        v = hunt(**a)
        self.assertEqual(v["best_first"], "手刷")
        self.assertEqual(v["if_third_allowed"]["best_first"], "买魔王")
        self.assertEqual(v["if_third_allowed"]["first"], hunt(**a, purchase_limit=3)["first"])
        self.assertIn("可买三张", str(build_components(NAME, v)))

    def test_price_and_purchase_limit_change_single_hit_advice(self):
        from stronghold import round_context as ctx
        params = dict(ban_code="GCSF", level=6, round_no=10, deadline=11, budget=5,
                      steps=[dict(round_no=11, income=6)], caps=[2,3], offers=["魔王"],
                      routes=[["魔王","妮芙"], ["真理","折桠"]])
        a = hunt(**params)
        b = hunt(**params,purchase_limit=3)
        for r,expected in [(a,"来妮芙或魔王就手刷"),(b,"手上0块")]:
            self.assertIn(expected,ctx.finish_note([(NAME,r)]))
            self.assertIn(expected,build_components(NAME,r)[1]["note"])
            self.assertFalse(ctx.pending_partner(r))
        self.assertIn("就锁店",ctx.first_draw_note(b))
        c = ctx.anchors("GCSF第10轮六本手里5块，11轮只给6块。手刷上限这轮2次下轮3次，可锁。下轮买齐一组。")
        self.assertTrue(c["跨轮组合"])
        self.assertIn("手刷",ctx.finish_review(c,[(NAME,a)],"这时看到任一目标就买。"))
        self.assertFalse(ctx.finish_review(c,[(NAME,a)],"不要看到任一目标就买。"))

    def test_pending_partner_counts_only_the_unbought_target(self):
        from stronghold import round_context as ctx
        v = hunt(**pair(budget=3,offers=["极光","砾"],initial_free=0,caps=0,allow_freeze=False,
                        routes=[["砾","极光"]],steps=[dict(round_no=7,income=3)]))
        for expected in ("买砾后还缺极光，池中有极光36份", "买极光后还缺砾，池中有砾28份"):
            self.assertIn(expected,ctx.finish_note([(NAME,v)]))
            self.assertIn(expected,build_components(NAME,v)[0]["note"])
        self.assertEqual(ctx.pending_partner(json.loads(json.dumps(v))),ctx.pending_partner(v))
        self.assertFalse(ctx.first_draw_note(v))

    def test_compare_stock_of_remaining_partner_on_the_same_branch(self):
        from stronghold import round_context as ctx

        def plan(**changes):
            args = pair(budget=3, offers=["极光", "砾"], initial_free=0, caps=0, on_gain=False,
                        allow_freeze=False, routes=[["砾", "极光"]], steps=[dict(round_no=7, income=3)])
            return hunt(**(args | changes))

        base = plan()
        depleted = plan(taken={"极光": 13})

        def review(claim, *options):
            origin = {"跨轮组合": True, "禁手刷": True, "allow_freeze": False}
            self.assertTrue(all(ctx._finish_matches(origin, option) for option in options))
            return ctx.finish_review(origin, [(NAME, option) for option in options], claim)

        for s in ("砾比极光在池里份数多，故先买砾。", "砾的库存比极光多。", "极光比砾剩余份数少。",
                  "极光的池内份数比砾更少。", "四本，**砾** 比 **极光** 的库存更多。"):
            with self.subTest(claim=s):
                note = review(s, base)
                self.assertIn("砾28份", note)
                self.assertIn("极光36份", note)
                self.assertFalse(review(s, depleted))
                self.assertFalse(review(s, base, depleted))
        self.assertIn("极光23份", review("极光比砾库存多。", depleted))
        for ok in ("极光比砾库存多。", "砾比极光在池里份数少。", "先买砾比先买极光概率高。",
                   "先买砾比极光更好。", "极光比砾占用份数少。", "砾比极光在池里份数多吗？",
                   "不能说砾比极光库存多。", "如果砾比极光库存多，换路吗？",
                   "砾比极光份数多的说法不对。", "不是砾比极光库存多，恰好相反。"):
            self.assertFalse(review(ok, base), ok)
        for occupied in (7, 8, 9):
            self.assertFalse(review("极光比砾库存少。", plan(taken={"极光": occupied})))
        self.assertFalse(review("砾比极光库存多。", plan(routes=[["砾", "极光"], ["极光", "初雪"]])))

    def test_partner_summary_accounts_for_each_purchase_once(self):
        from stronghold import round_context as ctx
        args = pair(budget=3, offers=["极光", "砾"], initial_free=0, caps=0, on_gain=False,
                    allow_freeze=False, routes=[["砾", "极光"]], steps=[dict(round_no=7, income=3)])
        for taken in (0, 5, 27):
            p = hunt(**args, taken={"砾": taken})
            expected = f"买砾后还缺极光，池中有极光36份，砾剩{27-taken}份"
            other = f"买极光后还缺砾，池中有砾{28-taken}份，极光剩35份"
            for text in (ctx.finish_note([(NAME, p)]), build_components(NAME, p)[0]["note"]):
                self.assertIn(expected, text)
                self.assertIn(other, text)
        denied = hunt(**args)
        allowed = hunt(**(args | {"allow_freeze": True}))
        self.assertNotIn("锁住的原排", ctx.finish_note([(NAME, denied)]))
        self.assertIn("锁住的原排", ctx.finish_note([(NAME, allowed)]))
        sold = hunt(**args, taken={"砾": 28})
        self.assertNotIn("剩-1份", ctx.pending_partner(sold))

    def test_retain_team_count_dual_thresholds_and_total_holding(self):
        v = hunt(ban_code="MATK", level=6, round_no=8, deadline=10, budget=8, caps=2,
                 steps=[dict(round_no=i,income=7) for i in (9,10)],
                 owned="角峰 锏 耶拉 灵知 野鬃".split(), slots=2, targets={"谢拉格":6,"卡西米尔":3})
        self.assertEqual(len(v["routes"]), 6)
        self.assertTrue(all("魔王" in g for g in v["routes"]))
        self.assertEqual(sum(v["taken"].values()), 5)
        self.assertEqual(v["gain_effects"], {})
        self.assertAlmostEqual(v["probability"], .1574124458425439)

    def test_upgrade_cost_and_timing(self):
        v = hunt(**pair(level=3, upgrade_price=3, target=4, by_opening=True, budget=8,
                        steps=[dict(round_no=7,income=5)]))
        self.assertEqual(v["best_first"], "升本")
        self.assertEqual(v["rows"][3]["copies"]["灵知"], 0)
        self.assertEqual(v["rows"][4]["copies"]["灵知"], 32)
        self.assertAlmostEqual(v["ordinary_only"], .106195758068407)
        v = hunt(**pair(level=3, target=4, by_opening=True, budget=2, upgrade_price=3))
        self.assertFalse(v["feasible"])

    def test_need_future_cash_before_late_grant_and_interest(self):
        x = pair(budget=8, economy="利滚利", offers=["初雪","灵知"], caps=0,
                 steps=[dict(round_no=7,income=0,due=6,late=3)])
        v = hunt(**x)
        self.assertEqual(v["probability"], 1)
        self.assertEqual(v["dry_route"][0]["closing"], 8)
        self.assertEqual(v["dry_route"][1]["opening"], 9)
        self.assertEqual(v["dry_route"][1]["closing"], 0)
        self.assertEqual(next(m["probability"] for m in v["first"] if m["action"] == "买初雪"), 1)
        self.assertEqual(hunt(**dict(x,economy="只结转"))["probability"], 0.)

    def test_acquisition_grants_a_roll_but_never_coins(self):
        k = dict(ban_code="AAAA", level=2, round_no=5, deadline=5, budget=6, caps=1,
                 routes=[["奥斯塔","蓝毒"]], offers=["奥斯塔"])
        v = hunt(**k)
        self.assertGreater(v["probability"], 0)
        self.assertEqual(v["ordinary_only"], 0)
        self.assertEqual(hunt(**dict(k, budget=5))["probability"], 0)
        self.assertEqual(v["dry_route"][0]["actions"][1]["paid"], 0)
        shown = hunt(**dict(k, offers=["奥斯塔","蓝毒"]))
        self.assertEqual(shown["dry_route"][0]["free_left"], 1)
        self.assertEqual(shown["dry_route"][0]["closing"], 0)

    def test_upgrade_does_not_draw_but_adds_a_refill_on_lock(self):
        v = hunt(ban_code="MATK", level=3, round_no=5, deadline=6, target=4, by_opening=True,
                 budget=1, upgrade_price=1, routes=[["角峰","蓝毒"]], purchase_prices={"角峰":1},
                 offers=["角峰"], caps=0, steps=[dict(round_no=6, income=4)])
        self.assertAlmostEqual(v["probability"], 28/1736)
        self.assertEqual(v["dry_route"][0]["actions"][-1]["refill"], 1)

    def _depletion_case(self):
        from stronghold import round_context as ctx
        question = ("MATK 第9轮，五本不升，现在只有3块。当前排只有蓝毒有用，没空格。"
                    "本轮不能手刷，第10轮有6块能手刷一次，两轮普通不结转。"
                    "要买下蓝毒和角峰各一张，满池无额外效果，可锁店。先买和整排锁到下轮，哪个更有希望？")
        update = "队友已经把所有角峰都拿走了，其他照旧。那还能达成吗？"
        params = dict(round_no=9,deadline=10,budget=3,level=5,ban_code="MATK",routes=[["蓝毒","角峰"]],
                      offers=["蓝毒"],steps=[dict(round_no=10,income=6)],on_gain=False)
        return question,update,ctx.anchors(update,[question]),params

    def test_only_useful_offer_and_two_purchase_dates_are_carried_into_minimal_calls(self):
        from stronghold import round_context as ctx
        first,_,_,args = self._depletion_case()
        for clause in ("当前排只有蓝毒有用","这排只有蓝毒","我店里只有蓝毒一张"):
            c = ctx.anchors(first.replace("当前排只有蓝毒有用",clause))
            raw = {k:v for k,v in args.items() if k not in ("offers","steps","on_gain")}
            bound = json.loads(ctx.with_constraints(json.dumps(raw),c))
            self.assertEqual(bound,dict(args,caps=[0,1]))
            p = run_local_tool(NAME,bound)
            self.assertFalse(ctx.inspect(c,[(NAME,p)]))
            self.assertEqual(p["best_first"],"买蓝毒")
            self.assertEqual(p["credits"],{"10":6})
            for text in (ctx.finish_note([(NAME,p)],c),build_components(NAME,p)[0]["note"]):
                for phrase in ("10个新格","先锁店不补新牌","5.50个百分点"):
                    self.assertIn(phrase,text)
        c = ctx.anchors(first.replace("没空格","空了两格"))
        p = hunt(**json.loads(ctx.with_constraints(json.dumps(raw),c)))
        self.assertIn("先锁店只补2格",ctx.finish_note([(NAME,p)],c))

    def test_bought_first_then_sold_out_retains_the_actual_receipt_and_never_wins(self):
        from stronghold import round_context as ctx
        first,update,_,args = self._depletion_case()
        bought = "我刚买下了蓝毒，剩0块，接下来呢？"
        for tail in ([bought,update],[update,bought],["我刚买了蓝毒，角峰库存已空。"],
                     ["角峰库存已空。我已经买了蓝毒，接下来呢？"]):
            c=ctx.anchors(tail[-1],[first,*tail[:-1]])
            bound=json.loads(ctx.with_constraints(json.dumps(args),c))
            p=hunt(**bound)
            self.assertEqual((p["routes"],p["requested_routes"],p["probability"]),([],args["routes"],0))
            s=p["resume"]
            self.assertEqual((s["money"],s["total"],s["held"],s["remaining"],s["empty"]),(0,1983,["蓝毒"],[["角峰"]],1))
            self.assertEqual(s["history"][0]["cost"],3)
            self.assertFalse(ctx.inspect(c,[(NAME,p)]))
            for out in (ctx.finish_note([(NAME,p)],c),str(build_components(NAME,p))):
                for phrase in ("已买蓝毒","角峰库存已空","24份","0块","0%"):
                    self.assertIn(phrase,out)
        for bad in (dict(buy="角峰"),dict(buy="蓝毒",left=1),dict(roll=["角峰"])):
            with self.assertRaises(ValueError):
                hunt(**dict(bound,played=[bad]))
        quoted=hunt(**dict(bound,played=[dict(buy="蓝毒",left=1)],purchase_prices={"蓝毒":2}))
        self.assertEqual(quoted["resume"]["money"],1)

    def test_bought_first_revising_last_copy_and_conditional_opening_miss(self):
        from stronghold import round_context as ctx
        first,update,_,args = self._depletion_case()
        bought = "我刚买下了蓝毒，接下来呢？"
        revision = "更正，角峰库存还剩一份，别的照旧。"
        ask = "如果下轮开店没出角峰，还能手刷几次？"
        for history,n in (([first,bought],24),([first,update,bought,revision],1),([first,bought,update,revision],1)):
            c = ctx.anchors(ask,history)
            self.assertTrue(ctx.refers_to_plan(ask,history))
            self.assertTrue(c["下轮落空"])
            p = hunt(**json.loads(ctx.with_constraints(json.dumps(args),c)))
            self.assertEqual(p["played"],[dict(buy="蓝毒")])
            option, = p["partner_search"]
            miss = (1983/(1983+n))**5
            self.assertAlmostEqual(option["first_seen"],1-miss)
            self.assertAlmostEqual(option["after_miss"],1-miss)
            self.assertAlmostEqual(option["direct"],1-miss**2)
            self.assertNotIn("locked",option)
            self.assertEqual((option["free"],option["paid"],option["available"],option["cost"]),(0,1,6,2))
            table=build_components(NAME,ctx.report_plan(c,p))[0]
            self.assertIn("开店没出角峰",table["title"])
            self.assertEqual([r[-1] for r in table["rows"]],["11.33%","5.84%"] if n==24 else ["0.50%","0.25%"])
            self.assertIn("留2块买角峰",ctx.finish_note([(NAME,p)],c))
        same=ctx.anchors("我刚买了蓝毒，剩0块。如果下轮开店没出角峰呢？",[first])
        self.assertTrue(same["下轮落空"])
        self.assertEqual(same["本轮实况"],[dict(buy="蓝毒",left=0)])

    def test_opening_miss_keeps_the_purchase_price_and_spends_a_guarantee_once(self):
        _,_,_,a = self._depletion_case()
        for income,free,reserve,rolls in ((1,0,0,0),(2,0,0,0),(2,1,0,1),(2,1,1,0),(5,1,2,2)):
            p = hunt(**dict(a,caps=[0,3],played=[dict(buy="蓝毒")],
                            steps=[dict(round_no=10,income=income,free=free,reserve=reserve)]))
            o,=p["partner_search"]
            self.assertEqual(o["free"]+o["paid"],rolls)
            self.assertAlmostEqual(o["after_miss"],1-(1983/2007)**(5*rolls))
            if income-reserve<2:
                self.assertGreater(o["first_seen"],0)
                self.assertEqual(o["direct"],0)
                self.assertIn("见到也买不起",str(build_components(NAME,p)))
        p=self._two_in_shop(played=[dict(buy="灵知")])
        entry,=p["partner_search"]
        self.assertGreater(entry["first_change"],0)
        self.assertAlmostEqual(entry["after_miss"],1-(1699/1735)**10)
        self.assertAlmostEqual(entry["direct"],1-(1-entry["first_seen"])*(1-entry["after_miss"]))

    def test_last_visible_copy_must_not_be_replaced_by_a_paid_refresh(self):
        from stronghold import round_context as ctx
        first,update,_,params = self._depletion_case()
        shop=first.replace("当前排只有蓝毒有用","眼前有蓝毒和角峰各一张")
        history=[shop,"我已经拿了蓝毒，接下来呢？",update]
        c=ctx.anchors(update,history[:-1])
        raw=dict(params,offers=["蓝毒","角峰"])
        p=hunt(**json.loads(ctx.with_constraints(json.dumps(raw),c)))
        self.assertEqual((p["best_first"],p["probability"]),("锁店",1))
        for text in (ctx.finish_note([(NAME,p)],c),str(build_components(NAME,p))):
            self.assertIn("刷掉就买不到",text)
            self.assertNotIn("付费1",text)
        more=ctx.anchors("下轮开店没出角峰怎么办？",history)
        table=build_components(NAME,ctx.report_plan(more,p))[0]
        self.assertEqual(table["rows"][-1],["开店没出","不再刷","0.00%"])
        self.assertIn("现在锁住角峰",table["note"])
        for cash,limit,reason in ((2,1,"刷完就买不起"),(6,0,"下轮不能手刷")):
            run=hunt(**dict(params,played=[dict(buy="蓝毒")],steps=[dict(round_no=10,income=cash)],caps=[0,limit]))
            self.assertIn(reason,str(build_components(NAME,run)))

    def test_stock_changes_do_not_create_a_purchase_or_an_extra_roll(self):
        from stronghold import round_context as ctx
        first,update,_,args = self._depletion_case()
        for report in ("如果我买了蓝毒呢？","队友拿了蓝毒。","我想先买蓝毒，如何？","上轮我刚拿了蓝毒。","我还没拿蓝毒。"):
            c=ctx.anchors(update,[first,report])
            self.assertNotIn("本轮实况",c)
        for statement in ("队友这排只有蓝毒有用","假如当前排只有蓝毒有用","当前排只有蓝毒有用吗？","上轮眼前只有蓝毒有用"):
            c=ctx.anchors(first.replace("当前排只有蓝毒有用",statement))
            self.assertNotIn("眼前",c.get("双人商店",{}))
        for ask in ("下轮开店没出蓝毒怎么办？","下轮第一排没出砾呢？","换局，下轮开店没来怎么办？"):
            c=ctx.anchors(ask,[first,"我已经拿了蓝毒，接下来呢？"])
            self.assertNotIn("下轮落空",c)
        c=ctx.anchors("我刚买下了蓝毒，接下来呢？",[first,update])
        explicit=dict(args,offers=[],taken={"角峰":23},caps=[0,0],steps=[dict(round_no=10,income=0)])
        self.assertEqual(json.loads(ctx.with_constraints(json.dumps(explicit),c)),explicit)

    def test_pool_depletion_preserves_the_required_pair_and_shows_zero(self):
        from stronghold import round_context as ctx
        first,update,c,args = self._depletion_case()
        self.assertTrue(ctx.refers_to_plan(update,[first]))
        bound = json.loads(ctx.with_constraints(json.dumps(args),c))
        self.assertEqual(bound.get("taken"),{"角峰":24})
        self.assertEqual(bound["caps"],[0,1])
        p = hunt(**bound)
        self.assertEqual(p["probability"],0)
        self.assertEqual(p["routes"],[])
        self.assertEqual(p["requested_routes"],[["蓝毒","角峰"]])
        self.assertEqual(p["unavailable"],{"角峰":"库存已空"})
        self.assertFalse(ctx.inspect(c,[(NAME,p)]))
        self.assertIn("角峰",ctx.guide(c))
        hint = ctx.finish_note([(NAME,p)],c)
        for word in ("蓝毒","角峰","库存已空","0%"):
            self.assertIn(word,hint)
        table, = build_components(NAME,ctx.report_plan(c,p))
        for word in ("蓝毒","角峰","库存已空","24份","0%"):
            self.assertIn(word,str(table))
        self.assertNotIn("100%",str(table))
        self.assertNotIn("对照",table["title"])

    def test_depleted_target_cannot_be_deleted_or_added_to_the_shop(self):
        from stronghold import round_context as ctx
        _,_,c,args = self._depletion_case()
        args.update(taken={"角峰":24},caps=[0,1])
        p = hunt(**args)
        for change in (dict(taken={"角峰":23}), dict(taken={"角峰":0}), dict(offers=["蓝毒","角峰"]),
                       dict(offers=[]),dict(routes=[["蓝毒"]]),dict(routes=[["蓝毒"],["角峰"]]),
                       dict(steps=[dict(round_no=10,income=10)])):
            raw = dict(args,**change)
            self.assertEqual(json.loads(ctx.with_constraints(json.dumps(raw),c)),raw)
            trial = hunt(**raw)
            self.assertTrue(ctx.inspect(c,[(NAME,trial)]),change)
            label = ctx.report_plan(c,trial)
            self.assertTrue(label["_condition_comparison"])
            self.assertNotIn("_condition_comparison",trial)
            tables = build_components(NAME,label)
            self.assertTrue(tables)
            self.assertTrue(all(t["title"].startswith("对照 · ") for t in tables))
            for order in ([(NAME,trial),(NAME,p)],[(NAME,p),(NAME,trial)]):
                self.assertFalse(ctx.inspect(c,order))
                self.assertIn("库存已空",ctx.finish_note(order,c))
                self.assertNotIn("100%",ctx.finish_note(order,c))
        self.assertIn("买齐",ctx.finish_review(c,[(NAME,p)],"只买蓝毒就已成组，这样也算成功。"))
        self.assertFalse(ctx.finish_review(c,[(NAME,p)],"只买蓝毒不算成功，买齐的概率为0%。"))

    def test_zero_remaining_shown_copy_is_still_buyable(self):
        from stronghold import round_context as ctx
        first,update,_,args = self._depletion_case()
        c = ctx.anchors(update,[first.replace("只有蓝毒有用","只有角峰有用")])
        args.update(offers=["角峰"])
        p = hunt(**json.loads(ctx.with_constraints(json.dumps(args),c)))
        self.assertEqual(p["best_first"],"买角峰")
        self.assertAlmostEqual(p["probability"],1-(1-28/1984)**10)
        buy = next(x for x in p["first"] if x["buy"])
        self.assertEqual(buy["stock_after_buy"],{5:1984})
        for text in (str(build_components(NAME,p)),ctx.finish_note([(NAME,p)],c)):
            self.assertIn("角峰",text)
            self.assertIn("明牌",text)
            self.assertIn("0份",text)
        both = hunt(**dict(args,offers=["角峰","蓝毒"],taken={"角峰":24},caps=[0,1]))
        self.assertEqual(both["probability"],1)
        self.assertIn("明牌",str(build_components(NAME,both)))

    def test_certainty_and_later_stock_revisions_are_respected(self):
        from stronghold import round_context as ctx
        first,update,_,args = self._depletion_case()
        def bound(questions):
            c = ctx.anchors(questions[-1],[first]+questions[:-1])
            return json.loads(ctx.with_constraints(json.dumps(args),c)).get("taken",{})
        for uncertain in ("队友把所有角峰都拿走了吗？","如果队友把所有角峰都拿走了，还能买齐吗？",
                          "角峰没来，难道库存已空？","队友没把角峰拿光。","角峰这一排没货。",
                          "队友把所有不认识的卡都拿走了。","角峰可能都被拿走了。","队友把所有角峰都拿走了还是留了1份？"):
            self.assertNotIn("角峰",bound([uncertain]),uncertain)
        self.assertEqual(bound([update,"下轮改给5块，其他照旧。"]),{"角峰":24})
        self.assertEqual(bound([update,"更正，角峰库存还剩1份。"]),{"角峰":23})
        self.assertEqual(bound(["角峰库存已空。","更正，角峰现在满池。"]).get("角峰",0),0)
        self.assertNotIn("角峰",bound([update,"队友把角峰卖了，具体还剩多少不知道。"]))
        for text in ("队友把角峰拿光了。","角峰全被队友拿走了。","角峰库存已空。"):
            self.assertEqual(bound([text]),{"角峰":24},text)

    def test_passive_exhaustion_and_known_remaining_copies(self):
        from stronghold import round_context as ctx
        first,update,_,args = self._depletion_case()
        def total(message, history=()):
            c = ctx.anchors(message,[first,*history])
            return json.loads(ctx.with_constraints(json.dumps(args),c)).get("taken",{}).get("角峰")
        for msg in ("角峰被队友拿光了。","角峰已经被队友全部买走了。","角峰库存剩零张。"):
            self.assertEqual(total(msg),24,msg)
        for msg,expected in (("角峰库存还剩一张。",23),("更正，角峰在池里只剩两张。",22),
                             ("角峰在池中剩十份。",14),("角峰库存剩19张。",5)):
            self.assertEqual(total(msg,[update]),expected,msg)
        self.assertIsNone(total("更正，角峰库存剩25张。",[update]))
        for msg in ("角峰被队友拿走了。","角峰被队友买了一张。","角峰已经被队友拿光了吗？",
                    "如果角峰被队友买光了，怎么办？","角峰库存还剩25张。","这排角峰只剩一张。"):
            self.assertIsNone(total(msg),msg)

    def test_an_available_alternative_keeps_its_own_success_criterion(self):
        from stronghold import round_context as ctx
        first,update,_,args = self._depletion_case()
        args.update(taken={"角峰":24},caps=[0,1])
        c = ctx.anchors("改成只需要买到蓝毒，别的照旧。",[first,update])
        single = hunt(**dict(args,routes=[["蓝毒"]]))
        self.assertFalse(ctx.inspect(c,[(NAME,single)]))
        self.assertEqual(single["probability"],1)
        alternate = hunt(**dict(args,routes=[["蓝毒","角峰"],["砾","极光"]]))
        self.assertGreater(alternate["probability"],0)
        self.assertEqual(alternate["routes"],[["极光","砾"]])
        text = str(build_components(NAME,alternate))
        for word in ("砾","极光","角峰","库存已空"):
            self.assertIn(word,text)
        self.assertNotIn("买齐率为0%",text)

    def test_lock_and_buy_have_different_numbers_of_affordable_draws(self):
        from stronghold import round_context as ctx
        first,_,_,args = self._depletion_case()
        p = hunt(**args,caps=[0,1])
        paths = {a["action"]:a.get("partner_draws") for a in p["first"]}
        self.assertFalse(paths["过轮"])
        for action,origins in (("锁店",["付费刷"]),("买蓝毒",["自然开店","付费刷"])):
            draws = paths[action]
            self.assertTrue(draws)
            self.assertEqual([s["source"] for s in draws],origins)
            for s in draws:
                self.assertEqual((s["fresh"],s["copies"],s["total"],s["targets"]),(5,24,2007,["角峰"]))
        hint = ctx.finish_note([(NAME,p)],ctx.anchors(first))
        self.assertIn("24/2007",hint)
        self.assertIn("锁店",hint)
        self.assertIn("10格",hint)
        self.assertIn("24/2007",str(build_components(NAME,p)))

    def test_locked_holes_draw_before_payment_manual_roll_after(self):
        from stronghold import round_context as ctx
        _,_,_,args = self._depletion_case()
        p = hunt(**args,caps=[0,1],empty_slots=2)
        move = next(v for v in p["first"] if v["action"]=="锁店")
        self.assertAlmostEqual(move["probability"],1-(1-24/2008)**2*(1-24/2007)**5)
        self.assertEqual([(s["source"],s["fresh"],s["total"]) for s in move.get("partner_draws",())],
                         [("锁店补位",2,2008),("付费刷",5,2007)])
        for output in (ctx.finish_note([(NAME,p)]),str(build_components(NAME,json.loads(json.dumps(p))))):
            for word in ("买蓝毒前","买蓝毒后","24/2008","24/2007"):
                self.assertIn(word,output)

    def test_paid_roll_is_not_an_extra_chance_if_it_spends_the_purchase_price(self):
        _,_,_,args = self._depletion_case()
        for free,reserve,want in ((0,0,5),(1,0,10),(1,1,0)):
            opts = dict(args,steps=[dict(round_no=10,income=2,free=free,reserve=reserve)])
            plan = hunt(**opts,caps=[0,1],allow_freeze=False)
            line = next(a for a in plan["first"] if a["action"]=="买蓝毒")
            self.assertEqual(sum(d["fresh"] for d in line.get("partner_draws",())),want)
            self.assertAlmostEqual(line["probability"],1-(1-24/2007)**want)
            if want==10:
                self.assertEqual(line["partner_draws"][-1]["source"],"免费刷")

    def test_partner_fraction_changes_when_only_the_cheaper_substitute_remains_affordable(self):
        p = hunt(round_no=8,deadline=9,level=6,budget=4,ban_code="MATK",caps=[0,1],
                 routes=[["魔王","初雪"],["魔王","凛御银灰"]],offers=["魔王"],
                 steps=[dict(round_no=9,income=4)],allow_freeze=False,on_gain=False)
        line = next(a for a in p["first"] if a["action"]=="买魔王")
        self.assertEqual([set(v["targets"]) for v in line.get("partner_draws",())],
                         [{"初雪","凛御银灰"},{"初雪"}])
        first,last = line["partner_draws"]
        self.assertEqual(first["total"],2147)
        self.assertAlmostEqual(line["probability"],1-(1-first["copies"]/2147)**5*(1-last["copies"]/2147)**5)

    def test_ordinary_partner_grid_does_not_replace_a_guarantee_or_a_locked_win(self):
        params = pair(offers=["灵知","初雪"], initial_free=0, budget=3,steps=[dict(round_no=7, income=5)])
        for v in (hunt(**params),hunt(**dict(params,on_gain=False))):
            self.assertEqual(v["probability"],1)
            self.assertFalse(any(a.get("partner_draws") for a in v["first"] if a["probability"]==1))
        boosted = hunt(**dict(params,allow_freeze=False))
        self.assertFalse(next(a for a in boosted["first"] if a["action"]=="买灵知").get("partner_draws"))

    def test_player_resale_is_not_the_source_of_the_post_purchase_draws(self):
        from stronghold import round_context as ctx
        c,args = self._price_followup()
        plan = hunt(**dict(args,purchase_prices={"角峰":3},caps=[0,1],allow_freeze=False,
                           steps=[dict(round_no=7,income=4)]))
        def review(line):
            return ctx.finish_review(c,[(NAME,plan)],line)
        for phrase in ("卖掉角峰后四本池为1735份。","先卖出角峰后，卡池剩 1735 份。"):
            self.assertIn("买角峰",review(phrase))
        for phrase in ("买下角峰后四本池为1735份。","不要卖掉角峰后再刷。",
                       "卖掉角峰后四本池为1735份吗？","若卖掉角峰后四本池为1735份。",
                       "卖掉角峰后四本池为1735份的说法不对。","卖掉蓝毒后卡池剩1735份。",
                       "卖掉角峰后四本池为1736份。","先买角峰，不是卖掉角峰后四本池为1735份。"):
            self.assertFalse(review(phrase),phrase)

    def test_purchase_formula_can_combine_distinct_draw_pools(self):
        from stronghold import round_context as ctx
        first,_,_,args = self._depletion_case()
        p = hunt(**args,caps=[0,1],empty_slots=2)
        c = ctx.anchors(first.replace("没空格","有两个空格"))
        hint = ctx.finish_note([(NAME,p)],c)
        self.assertIn("1−(1−24/2008)^2×(1−24/2007)^5",hint)
        self.assertIn("1−(1−24/2007)^10",hint)
        self.assertFalse(ctx.finish_review(c,[(NAME,p)],"先买蓝毒后每格24/2007，锁店补位时每格24/2008。"))

    def test_delayed_purchase_changes_the_denominator_after_the_locked_opening(self):
        from stronghold import round_context as ctx
        first,_,_,args = self._depletion_case()
        c = ctx.anchors(first)
        runs = [(NAME,hunt(**args,caps=[0,1]))]
        def review(line):
            return ctx.finish_review(c,runs,line)
        self.assertIn("2007",review("锁到下轮不买，第二轮先买蓝毒，再刷一次，按24/2008抽五格。"))
        self.assertIn("2007",review("这轮不买，锁到下轮先花3金买蓝毒，按24/2008抽。"))
        for text in ("锁到下轮不买，先买蓝毒再刷一次，按24/2007抽五格。",
                     "本轮不买蓝毒，直接过轮按24/2008抽。","买蓝毒前按24/2008抽。",
                     "若未买蓝毒，按24/2008抽。","买蓝毒后不能用24/2008。"):
            self.assertFalse(review(text),text)

    def test_only_a_change_of_goal_can_make_a_partial_purchase_succeed(self):
        from stronghold import round_context as ctx
        first,update,c,args = self._depletion_case()
        original = hunt(**args,taken={"角峰":24},caps=[0,1])
        easier = hunt(**dict(args,routes=[["蓝毒"]]),taken={"角峰":24},caps=[0,1])
        def review(line):
            return ctx.finish_review(c,[(NAME,original),(NAME,easier)],line)
        for text in ("角峰库存已空，只剩蓝毒一组。","先花3块买蓝毒就已成组。","只买蓝毒就能买齐。"):
            self.assertIn("买齐",review(text),text)
        for text in ("只买蓝毒不算成组。","若改为只买蓝毒就能成功。","买蓝毒不能算买齐。",
                     "两人买齐率为0%。如果目标改成只买蓝毒就能成功。"):
            self.assertFalse(review(text),text)

    def test_empty_stock_separate_from_a_ban_or_a_tier_requirement(self):
        from stronghold import round_context as ctx
        _,_,_,args = self._depletion_case()
        for target,reason in (("折桠","本局出池"),("魔王","超过5本")):
            p = hunt(**dict(args,routes=[["蓝毒",target]]),caps=[0,1])
            self.assertEqual(p["probability"],0)
            table, = build_components(NAME,p)
            self.assertIn(reason,str(table))
            self.assertNotIn("库存已空",str(table))
            self.assertIn(reason,ctx.finish_note([(NAME,p)]))

    def _board_stock_plan(self,**changes):
        return hunt(**dict(dict(round_no=8,deadline=9,level=6,ban_code="MATK",budget=4,caps=0,
                          steps=[dict(round_no=9,income=4)],allow_freeze=False,slots=2,
                          owned="角峰 锏 耶拉 灵知 野鬃".split(),targets={"谢拉格":6,"卡西米尔":3}),**changes))

    def test_all_board_completions_need_the_same_absent_partner(self):
        from stronghold import round_context as ctx
        for args,why in ((dict(taken={"魔王":10}),"库存已空"),(dict(level=5),"超过5本")):
            result = self._board_stock_plan(**args)
            self.assertEqual(result["probability"],0)
            table, = build_components(NAME,result)
            self.assertIn("保留现有阵容",table["note"])
            self.assertNotIn("干员都要买到",table["note"])
            self.assertNotIn("按原组合",ctx.finish_note([(NAME,result)]))
            for text in (result["reason"],str(table),ctx.finish_note([(NAME,result)])):
                self.assertIn("6种补法都需要魔王",text)
                self.assertIn(why,text)
            if "level" in args:
                self.assertNotIn("库存已空",result["reason"])
            else:
                self.assertIn("10份",result["reason"])
        live = self._board_stock_plan(taken={"魔王":10},offers=["魔王"])
        self.assertNotIn("blocked_lineup",live)
        self.assertAlmostEqual(live["probability"],1-(1-160/2133)**5)
        self.assertIn("明牌",str(build_components(NAME,live)))

    def test_different_absent_partners_are_not_each_called_indispensable(self):
        candidates = ["魔王","初雪","极光"]
        result = self._board_stock_plan(candidates=candidates,taken={"极光":36,"初雪":36})
        self.assertFalse(result["routes"])
        self.assertIn("2种补法",result["reason"])
        self.assertNotIn("都需要",result["reason"])
        for name in ("初雪","极光"):
            self.assertIn(name+"库存已空",result["reason"])
        alternative = self._board_stock_plan(candidates=candidates,taken={"初雪":36},offers=["魔王"])
        self.assertNotIn("blocked_lineup",alternative)
        self.assertEqual(alternative["routes"],[["极光","魔王"]])
        self.assertAlmostEqual(alternative["probability"],1-(1-36/2106)**5)
        from stronghold import round_context as ctx
        for text in (str(build_components(NAME,alternative)),ctx.finish_note([(NAME,alternative)])):
            self.assertIn("初雪库存已空",text)
            self.assertIn("极光和魔王",text)
            self.assertNotIn("都需要初雪",text)

    def test_zero_chance_from_slots_limit_and_cash_distinct_from_stock(self):
        limited = self._board_stock_plan(purchase_limit=1,taken={"魔王":10})
        self.assertIn("限买1人",limited["reason"])
        self.assertIn("至少要补2人",limited["reason"])
        too_few = self._board_stock_plan(slots=1,taken={"魔王":10})
        self.assertIn("1个空位",too_few["reason"])
        for result in (limited,too_few):
            self.assertNotIn("库存已空",str(build_components(NAME,result)))
            self.assertIn(result["reason"].rstrip("。"),str(build_components(NAME,result)))
        funds = self._board_stock_plan()
        self.assertEqual(funds["probability"],0)
        self.assertEqual(len(funds["routes"]),6)
        self.assertNotIn("blocked_lineup",funds)
        self.assertIn("付款",funds["reason"])

    def test_invalid_inputs_and_unavailable(self):
        for kw in (dict(shown=True), dict(offers=["初雪"],empty_slots=5), dict(routes=[["初雪","初雪"]]),
                   dict(level=None), dict(purchase_limit=0), dict(on_gain=1), dict(offers=["灵知"],level=3),
                   dict(operator="初雪"), dict(buy_price=3), dict(row_chance=.4), dict(steps=[dict(round_no=7,rolls=1)])):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                hunt(**pair(**kw))
        self.assertEqual(hunt(**pair(taken={"初雪":36}))["probability"], 0)
        self.assertEqual(hunt(**pair(offers=["初雪"], taken={"初雪":36}, budget=6, steps=[],
                                     purchase_prices={"初雪":1}, deadline=6, caps=1, initial_free=0)
                              )["dry_route"][0]["actions"][0]["buy"], ["初雪"])

    def test_last_slot_receipt_uses_visible_common_card_and_paid_inventory(self):
        from stronghold import round_context as ctx, round_funding
        q = self._cash_question.replace("另给","总共给")
        base = self._roster_input()
        del base["steps"]
        with match_scope("MATK"):
            buy = "我已买魔王，手上剩0块。最后一格能补谁？"
            self.assertTrue(ctx.refers_to_plan(buy,[q]))
            c = ctx.anchors(buy,[q])
            self.assertEqual(c["budget"],4)
            args = json.loads(ctx.with_constraints(json.dumps(base),c))
            self.assertEqual(args["played"],[{"buy":"魔王","left":0}])
            self.assertEqual(args["steps"],[dict(round_no=9,income=3)])
            p = hunt(**args)
            self.assertEqual(p["resume"]["slots_left"],1)
            self.assertEqual(p["resume"]["total"],2142)
            self.assertAlmostEqual(p["probability"],1-(1-128/2142)**5)
            data = round_funding.last_slot(p)
            self.assertEqual(set(data["buy"]),{"初雪","极光","哈洛德","雪猎"})
            self.assertEqual(data["rows"][1][-2:],["32份","差1块"])
            self.assertIn("128/2142",ctx.finish_note([(NAME,p)],c))
            self.assertIn("最后一格",build_components(NAME,p)[0]["title"])
            self.assertIsNone(round_funding.last_slot(hunt(**dict(args,caps=[0,1]))))
            self.assertIsNone(round_funding.last_slot(hunt(**dict(args,allow_freeze=True))))
            self.assertIsNone(round_funding.last_slot(dict(p,probability=.8)))

    def test_last_slot_receipt_respects_cash_and_offer_conflicts(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            q = self._cash_question.replace("另给","总共给")
            for line in ("队友已买魔王。","要是我买了魔王呢？","我没买魔王。","我买了初雪。",
                         "我买了魔王吗？","上一局已买魔王。","我已买魔王，然后又手刷了。"):
                self.assertNotIn("本轮实况",ctx.anchors(line,[q]),line)
            c = ctx.anchors("我已买魔王，剩1块。",[q])
            with self.assertRaisesRegex(ValueError,"实报"):
                hunt(**json.loads(ctx.with_constraints(json.dumps(self._roster_input()),c)))
            for change in (dict(offers=[]),dict(budget=3),dict(candidates=["魔王"]),dict(owned=["锏"]),
                           dict(offers=["初雪"]),dict(slots=1),dict(level=5),dict(taken={"初雪":7})):
                args = json.loads(ctx.with_constraints(json.dumps(self._roster_input(**change)),c))
                self.assertNotIn("played",args,change)
            explicit = self._roster_input(played=[dict(buy="魔王")])
            amended = json.loads(ctx.with_constraints(json.dumps(explicit),c))
            self.assertEqual(amended["steps"],explicit["steps"])
            self.assertEqual(amended["played"],explicit["played"])
            self.assertTrue(ctx.report_plan(c,hunt(**amended))["_condition_comparison"])

    def test_last_slot_income_change_after_purchase_never_reopens_the_first_slot(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            ask = self._cash_question
            bought = "我已经买下了魔王，接下来呢？"
            c = ctx.anchors("下轮实际上给四块，其他不变。多了哪几种？",[ask,bought])
            calls = [(NAME,self._cash_trial(key,n,played=[dict(buy="魔王")]))
                     for key in ("extra","income") for n in (4,3)]
            change = ctx.finish_change(c,calls)
            self.assertEqual([r[-1] for r in change["rows"]],["提高5.66个百分点","买齐率不变"])
            self.assertIn("凛御银灰、圣聆初雪",change["note"])
            self.assertNotIn("先买",ctx.finish_note(calls,c))
            self.assertIsNone(ctx.finish_change(c,calls[:-1]))
            self.assertIsNone(ctx.finish_change(c,calls[:-1]+[(NAME,self._cash_trial("income",3))]))

    def test_last_slot_applies_stock_before_or_after_a_purchase(self):
        from stronghold import round_context as ctx, round_funding
        q = self._cash_question.replace("另给3块","总共给4块")
        with match_scope("MATK"):
            buy = "我刚买了魔王。"
            for empty in ("队友已经把所有凛御银灰都拿走了，其他照旧。","队友已买走全部16份凛御银灰。"):
                for a,b in ((empty,buy),(buy,empty)):
                    c = ctx.anchors(b,[q,a])
                    args = json.loads(ctx.with_constraints(json.dumps(self._roster_input()),c))
                    p = hunt(**args)
                    slot = round_funding.last_slot(p)
                    self.assertNotIn("凛御银灰",slot["buy"])
                    self.assertEqual((slot["copies"],slot["total"]),(144,2126))
                    self.assertAlmostEqual(p["probability"],1-(1-144/2126)**5)

    def test_last_slot_stock_change_depends_on_whether_the_missing_card_was_affordable(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            buy = "我已经买了魔王。"
            gone = "队友已买走全部16份凛御银灰，其他照旧。差多少个百分点？"
            for amount,copies,delta in ((3,128,"提高0.18"),(4,144,"降低2.59")):
                q = self._cash_question.replace("另给3块",f"总共给{amount}块")
                c = ctx.anchors(gone,[q,buy])
                for joined in (buy+gone, "队友已买走全部16份凛御银灰，"+buy):
                    self.assertEqual(ctx.anchors(joined,[q])["本轮实况"],c["本轮实况"])
                results = []
                for taken in ({},{"凛御银灰":0}):
                    args = self._roster_input(taken=taken)
                    del args["steps"]
                    p = hunt(**json.loads(ctx.with_constraints(json.dumps(args),c)))
                    self.assertEqual(p["resume"]["held"],["魔王"])
                    results.append((NAME,p))
                change = ctx.finish_change(c,results)
                self.assertIn(delta,change["delta"])
                self.assertIn(f"{copies}/2126",change["note"])
                self.assertIn("能买的搭档没少" if amount==3 else "少了能买的凛御银灰",change["note"])

    def test_both_income_readings_fit_the_brief_before_and_after_buying(self):
        from stronghold import round_context as ctx
        from stronghold.report_layout import capture_report,compose_report,record_components,record_finish_change
        from stronghold.appendix import report_sections
        with match_scope("MATK"):
            for bought in (True,False):
                c = ctx.anchors("我刚买了魔王。",[self._cash_question]) if bought else ctx.anchors(self._cash_question)
                opts = dict(played=[dict(buy="魔王")]) if bought else {}
                pair = [(NAME,self._cash_trial(key,3,**opts)) for key in ("income","extra")]
                for cases in (pair,pair[::-1]):
                    self.assertIsNone(ctx.finish_table(c,cases[:1]))
                    comparison = ctx.finish_table(c,cases)
                    self.assertEqual([r[1] for r in comparison["rows"]],["3块","14块"])
                    self.assertEqual([r[-1] for r in comparison["rows"]],["26.51%","32.17%"] if bought else ["0.00%","0.62%"])
                    with capture_report(True) as report:
                        for _,p in cases:
                            record_components(NAME,ctx.report_plan(c,p))
                        record_finish_change(comparison)
                        brief = report_sections(compose_report(report,"","",[])[2],False)
                        self.assertEqual(brief[0]["rows"],comparison["rows"])
                        record_finish_change(None)
                        self.assertNotIn("finish-change",report.components)
                bad = self._cash_trial("extra",3,offers=[]) if not bought else self._cash_trial("extra",3)
                self.assertIsNone(ctx.finish_table(c,[pair[0],(NAME,bad)]))

    def test_last_slot_dated_extra_does_not_unban_refreshes(self):
        from stronghold import round_context as ctx
        q = self._cash_question.replace("两轮都不能手刷","本轮没法手刷").replace("另给3块","额外给3块也没法手刷")
        with match_scope("MATK"):
            c = ctx.anchors("我已经买下了魔王。",[q])
            args = self._roster_input()
            del args["steps"]
            bound = json.loads(ctx.with_constraints(json.dumps(args),c))
            self.assertEqual(bound["caps"],[0,0])
            self.assertEqual(bound["steps"],[dict(round_no=9,extra=3)])
            p = hunt(**bound)
            self.assertEqual(p["credits"]["9"],14)
            self.assertAlmostEqual(p["probability"],1-(1-160/2142)**5)
            self.assertFalse(ctx.inspect(c,[(NAME,p)]))
            c = ctx.anchors(q.replace("没法手刷。怎么补","没法手刷吗？怎么补"))
            self.assertNotIn(9,c.get("手刷上限",{}))

    def _receipt(self, **kw):
        return self._roster_input(**dict(dict(offers=["魔王"],played=[{"buy":"魔王"}],
                                               caps=[0,1],allow_freeze=False),**kw))

    def test_last_shop_only_counts_still_payable_rows(self):
        from stronghold import round_funding as funding
        before = hunt(**self._receipt())
        after = hunt(**self._receipt(missed_rows=1))
        a,b = before["last_shop"]["draws"]
        self.assertEqual((a["copies"],b["copies"],a["total"],b["total"]),(160,128,2142,2142))
        self.assertEqual(b["lost"],["凛御银灰","圣聆初雪"])
        self.assertEqual(b["targets"],["初雪","哈洛德","极光","雪猎"])
        self.assertAlmostEqual(before["probability"],1-((1-160/2142)*(1-128/2142))**5)
        self.assertAlmostEqual(after["probability"],1-(1-128/2142)**5)
        self.assertAlmostEqual(a["after"],after["probability"])
        self.assertEqual(after["last_shop"]["draws"],[b])
        self.assertEqual(after["resume"]["money"],0)
        self.assertEqual(after["last_shop"]["available"],4)
        self.assertIn("128/2142",funding.remaining_note(after))
        self.assertIn("买不起凛御银灰、圣聆初雪",str(build_components(NAME,after)))

    def test_last_shop_new_coupon_cannot_refund_a_prior_refresh(self):
        for free,expected in [(0,4),(1,5)]:
            p = hunt(**self._receipt(missed_rows=2,caps=[0,3],steps=[dict(round_no=9,income=5,free=free)],
                                     compare_next={"cash":1,"free":1,"cap":1,"combine":True}))
            shop = p["last_shop"]
            self.assertEqual((shop["free_used"],shop["paid_used"],shop["available"],shop["cap"]),(free,1-free,expected,2))
            old,cash,gift,cap,both = p["next_options"]
            self.assertEqual(gift["draws"][0]["funds"],expected)
            self.assertEqual(gift["draws"][0]["source"],"免费刷")
            self.assertEqual(cash["draws"][0]["source"],"付费刷")
            self.assertAlmostEqual(cash["probability"],gift["probability"])
            self.assertEqual(both["draws"][0]["funds"],expected+1)
            self.assertAlmostEqual(old["probability"],cap["probability"])

    def test_last_shop_requires_both_roll_and_supplier_budget(self):
        from stronghold import round_funding as funding
        for money,limit,needed,reason in [(3,1,"cash","刷完买不起"),(4,0,"cap","不能手刷")]:
            p = hunt(**self._receipt(missed_rows=1,caps=[0,limit],steps=[dict(round_no=9,income=money+2,reserve=2)],
                                     compare_next={"cash":1,"free":1,"cap":1}))
            self.assertIn(reason,funding.remaining_note(p))
            self.assertEqual(p["probability"],0)
            self.assertEqual(p["last_shop"]["available"],money)
            for alt in p["next_options"]:
                works = needed in alt["change"] or needed=="cash" and "free" in alt["change"]
                self.assertAlmostEqual(alt["probability"],1-(1-128/2142)**5 if works else 0.)

    def test_last_shop_cannot_replay_invalid_or_unpaid_rows(self):
        for change in [dict(missed_rows=x) for x in (False,True,0,-1,1.0,202,3)]+[
                dict(played=None),dict(played=[]),dict(offers=["魔王","初雪"]),dict(deadline=10,caps=0),
                dict(missed_rows=2,steps=[dict(round_no=9,income=4,reserve=4)])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                hunt(**self._receipt(**dict(dict(missed_rows=1),**change)))

    def test_last_shop_consumes_first_draw_effect_after_one_miss(self):
        p = hunt(**pair(budget=5,offers=["灵知"],played=[dict(buy="灵知")],initial_free=0,
                        caps=[0,1],missed_rows=1,allow_freeze=False))
        self.assertEqual(p["resume"]["pending"],"灵知")
        self.assertAlmostEqual(p["probability"],1-(1-36/1735)**5)
        self.assertNotIn("special_hit",p["last_shop"]["draws"][0])

    def test_last_shop_observations_survive_resource_comparison(self):
        from stronghold import round_context as ctx
        q = self._cash_question.replace("两轮都不能手刷","本轮不能手刷").replace("另给3块","总共给4块能手刷一次")
        offer = "多给1块还是送1次免刷？"
        blank = "下轮开店一个都没出"
        with match_scope("MATK"):
            for seq in [["我已买魔王",blank+"，"+offer],["我已买魔王，"+blank+"，"+offer],
                        ["我已买魔王",blank,"现在"+offer],["我已买魔王",blank,"下轮"+offer]]:
                prior = [q,*seq[:-1]]
                self.assertTrue(ctx.refers_to_plan(seq[-1],prior))
                c = ctx.anchors(seq[-1],prior)
                a = self._roster_input()
                del a["steps"]
                args = json.loads(ctx.with_constraints(json.dumps(a),c))
                self.assertEqual(args["played"],[dict(buy="魔王")])
                self.assertEqual(args["compare_next"],dict(cash=1,free=1))
                self.assertEqual(args["missed_rows"],1)
                p = run_local_tool(NAME,args)
                self.assertAlmostEqual(p["probability"],1-(1-128/2142)**5)
                self.assertFalse(ctx.inspect(c,[(NAME,p)]))
                self.assertFalse(ctx._finish_matches(c,{**p,"missed_rows":2}))

    def test_last_shop_does_not_infer_an_entire_miss_from_one_name(self):
        from stronghold import round_context as ctx
        with match_scope("MATK"):
            q = self._cash_question.replace("另给3块","总共给4块")
            for line in ("下轮开店没出初雪，还能买谁？","第一排没来凛御银灰","第一排一个都没出，刷了几次",
                         "第一排没中，又手刷了一次没出初雪","又手刷一次没中","新局第一排没中"):
                self.assertNotIn("末轮空排",ctx.anchors(line,[q,"我买了魔王"]))
            for action in ("还没买魔王","队友买了魔王","假如我已买魔王","我已经买了初雪"):
                self.assertNotIn("末轮空排",ctx.anchors("首排没中",[q,action]))

    def test_last_shop_two_named_targets_and_second_blank(self):
        from stronghold import round_context as ctx
        q = ("第9轮五本不升，手上3块。当前排只有蓝毒有用，没空格。本轮不能手刷，第10轮有6块能手刷一次，"
             "两轮普通不结转。要买下蓝毒和角峰各一张，满池无额外效果，可锁店。")
        args = dict(round_no=9,deadline=10,budget=3,level=5,routes=[["蓝毒","角峰"]],ban_code="MATK")
        prior = [q,"我已买蓝毒"]
        question = "要是下轮自然开店没来搭档怎么办？"
        c = ctx.anchors(question,prior)
        self.assertTrue(c["下轮落空"])
        self.assertNotIn("末轮空排",c)
        p = hunt(**json.loads(ctx.with_constraints(json.dumps(args),c)))
        table = build_components(NAME,ctx.report_plan(c,p))[0]
        self.assertEqual([row[-1] for row in table["rows"]],["11.33%","5.84%"])
        c = ctx.anchors("现在多给1块还是送1次免刷？",[*prior,question])
        self.assertEqual(c["末轮空排"],1)
        for line,n in [("开店没来搭档",1),("又手刷了一次也没中",2)]:
            c = ctx.anchors(line,prior)
            bound = json.loads(ctx.with_constraints(json.dumps(args),c))
            self.assertEqual(bound["missed_rows"],n)
            p = hunt(**bound)
            self.assertAlmostEqual(p["probability"],1-(1-24/2007)**5 if n==1 else 0)
            prior.append(line)
