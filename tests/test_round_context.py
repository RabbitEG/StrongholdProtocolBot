from unittest import TestCase
from stronghold import round_context as ctx
from stronghold.round_budget import plan_round_budget


class RoundContextTest(TestCase):
    def test_explicit_pay_then_receive_follows_the_named_turn(self):
        start = "第7轮四本手里7块，利滚利，整排可锁，禁止手刷，第8轮末能买齐两人吗？"
        for clause in ("第8轮没有新发基础资金，先交5才能再领3。",
                       "下轮起手另发0块，必须先交五块，交完能领三块。",
                       "下一轮基础收入为0块，先付5元后再领3元。"):
            with self.subTest(clause=clause):
                c = ctx.anchors(start + clause)
                self.assertEqual(c["逐轮收支"][8], dict(income=0, due=5, late=3))
                self.assertIn("先付", ctx.guide(c))
                n = ctx.anchors("改成只结转本金，原先的先交后领不变。", [start + clause])
                self.assertEqual(n["逐轮收支"], c["逐轮收支"])
                self.assertEqual(n["economy"], "只结转")
        original = start + "下轮先付5块再领3块。"
        changed = ctx.anchors("更正，下轮改成先交6块再领两块。", [original])
        self.assertEqual(changed["逐轮收支"], {8: dict(due=6, late=2)})
        self.assertFalse(ctx.anchors("更正，下轮不用先交也不再领钱。", [original]).get("逐轮收支"))
        self.assertTrue(ctx.refers_to_plan("下轮先付6块再领2块。", [original]))

    def test_timing_needs_a_clear_cash_pair_and_an_unambiguous_round(self):
        start = "第7轮四本手里7块，利滚利，整排可锁，禁止手刷。第8轮末能买齐两人吗？"
        for clause in ("先交5再领3。", "下轮先交5块再领3次免费刷。", "下轮先付4块领3张牌。",
                       "下轮是否先交5块再领2块？", "如果下轮先交5块再领2块呢？",
                       "下轮先付5块再领3块还是先付6块再领4块？", "下轮先交5块再领3块吗？",
                       "第16轮先交5再领3。", "下轮先付5再领3？", "下轮不确定是否有基础资金。", "下轮额外给0块。",
                       "每轮想留一块买人。", "这两轮各留一块买牌。"):
            self.assertFalse(ctx.anchors(start + clause).get("逐轮收支"), clause)
        pair = ctx.anchors(start + "两轮各至多手刷两次、各要留一块。")
        self.assertEqual(pair["逐轮收支"], {7:dict(reserve=1), 8:dict(reserve=1)})
        updated = ctx.anchors("下轮改成轮末留2块，别的不变。", [start + "这两轮各留1块。"])
        self.assertEqual(updated["逐轮收支"], {7:dict(reserve=1), 8:dict(reserve=2)})

    def test_schedule_changes_are_scoped_to_cash_and_round(self):
        start = "第7轮四本，手上7块，利滚利，可锁店。最迟第8轮要买齐两人。"
        old = start + "第8轮没有新发基础资金，先交五块才能再领三块。"
        for case in ("下轮先付5再领3，能买齐吗？", "第8轮先交5块，交完再领3块，还能做到吗？"):
            with self.subTest(case=case):
                self.assertEqual(ctx.anchors(start + case)["逐轮收支"], {8: dict(due=5, late=3)})
        correction = ctx.anchors("更正，下轮基础收入改成两块，先付后领不变。", [old])
        self.assertEqual(correction["逐轮收支"], {8: dict(income=2, due=5, late=3)})
        later = ctx.anchors("下轮先交4才能领2，第9轮先付6元再领1元。", [old])
        self.assertEqual(later["逐轮收支"], {8: dict(income=0, due=4, late=2), 9: dict(due=6, late=1)})
        for text in ("如果两轮各留一块，成功率如何？", "假设两轮各留两块。", "下轮先交5块领3次免费刷。"):
            self.assertFalse(ctx.anchors(start + text).get("逐轮收支"), text)

    def test_paid_round_and_next_income(self):
        question = "第4轮已领完8块，5轮开店只领3块，含下轮自然排。"
        r = ctx.anchors(question)
        self.assertEqual(r["round_no"],4)
        self.assertEqual(r["budget"],8)
        self.assertEqual(r["次轮"],5)
        self.assertEqual(r["题设未来到账"],{5:3})
        self.assertEqual(ctx.anchors("第5轮不用再留钱了",[question]), r)
        self.assertIn("先付",ctx.anchors("要付完5块后才能领",[question])["时点"])

    def test_horizon_excludes_rolls_and_prices(self):
        for q in ("先刷3轮，每轮有5块","11轮要买10块的东西","手刷2轮3块","第7轮要买8块的牌"):
            self.assertFalse(ctx.anchors(q),q)
        self.assertEqual(ctx.anchors("十二回合，手里八块，下轮要买东西")["budget"],8)
        self.assertEqual(ctx.anchors("第7轮三本9块，8轮只领4块")["round_no"],7)
        self.assertFalse(ctx.anchors("第15轮余额9块，下个回合呢").get("次轮"))

    def test_cash_and_rolls_stay_with_each_obligation(self):
        r = ctx.anchors("第5轮现金9块，已有两次免费刷，第8轮开店已五本再花3块，第6轮还得刷两排并花5块。")
        self.assertEqual(r["initial_free"], 2)
        self.assertEqual(r["未来必做候选"], {8:dict(opening_level=5, spend=3), 6:dict(rolls=2, spend=5)})
        self.assertIn("付费手刷1块", ctx.guide(r))
        self.assertIn("免费",ctx.inspect(r,[("plan_level_route", dict(round_no=5,budget=9))]))
        self.assertFalse(ctx.inspect(r,[("plan_round_budget", dict(round_no=5,budget=9))]))
        self.assertFalse(ctx.anchors("第6轮余额5块，7轮最多要刷两排。").get("未来必做候选"))

    def test_increment_is_not_the_natural_shop(self):
        q = "第9轮我有5块，现在可以手刷几次？"
        r = ctx.anchors("下轮开店还会再领一次免费刷，手刷上限呢？", [q])
        self.assertEqual(r["题设新领免费次数"], {10:1})
        self.assertFalse(ctx.anchors("下轮会再领一次免费刷新吗？", [q]).get("题设新领免费次数"))
        def run(extra):
            return ("plan_round_budget",plan_round_budget(round_no=9, deadline=10, budget=5,
                                                         steps=[dict(round_no=10, free=extra)]))
        self.assertTrue(ctx.inspect(r,[run(0)]))
        self.assertFalse(ctx.inspect(r,[run(0),run(1)]))
        self.assertFalse(ctx.anchors("第15轮会再领一次免费刷吗？", [q]).get("题设新领免费次数"))

    def test_recheck_pool_and_caps(self):
        ctx1 = ctx.anchors("卫戍MATK，第5轮三本8块，5轮最多手刷一次，6轮不手刷。怎么能买到目标？")
        self.assertEqual(ctx1["手刷上限"], {5:1,6:0})
        self.assertEqual(ctx1["ban_code"], "MATK")
        def check(**kw):
            return ctx.inspect(ctx1,[("plan_round_hunt",dict(round_no=5, budget=8, **kw))])
        self.assertTrue(check(caps=[1,0]))
        self.assertTrue(check(ban_code="MATK",caps=1))
        self.assertFalse(check(ban_code="MATK",caps=[1,0]))
        self.assertFalse(ctx.anchors("卫戍X0XX，7轮手里4块，怎么手刷买到目标？").get("ban_code"))

    def test_changed_cap_is_not_a_new_balance(self):
        q = "第3轮余额7块，3轮最多刷两排，4轮不手刷。每排一成出货，不能锁，买到概率多少？"
        r = ctx.anchors("第3轮现在也不手刷了。", [q])
        self.assertEqual(r["手刷上限"], {3:0,4:0})
        self.assertIs(r["allow_freeze"], False)
        self.assertIs(ctx.anchors("改成允许锁店。", [q])["allow_freeze"], True)
        correct = dict(round_no=3, budget=7, caps=[0,0], allow_freeze=False)
        self.assertFalse(ctx.inspect(r,[("plan_round_hunt",correct)]))
        self.assertTrue(ctx.inspect(r,[("plan_round_hunt",dict(correct, caps=[2,0]))]))

    def test_cash_is_not_a_cap_on_search(self):
        r = ctx.anchors("第5轮手上5块，每排两成出货。第6轮只领3块，手刷一块，买到率多少？")
        def review(**kw):
            return ctx.inspect(r, [("plan_round_hunt",dict(round_no=5, budget=5, **kw))])
        self.assertTrue(review(caps=[2,0]))
        self.assertTrue(review(allow_freeze=False))
        self.assertFalse(review(caps=None,allow_freeze=True))

    def test_natural_only_when_broke(self):
        c = ctx.anchors("第7轮我领了奖励。本轮没货也没钱。下轮买一张，每排独立2成出货，不能手刷。买到率多高？")
        self.assertEqual((c["round_no"],c["budget"]),(7,0))
        self.assertTrue(c["禁手刷"])
        self.assertIn("caps=0",ctx.guide(c))
        self.assertNotIn("禁手刷",ctx.anchors("第7轮手上3块，7轮最多手刷一次，8轮不能手刷。买到率呢？"))

    def test_across_round_groups_keep_incomes_and_caps(self):
        q = "六本，8轮和9轮各6块。两套不能混搭，先拿还是先刷？每轮手刷最多3次。"
        c = ctx.anchors(q)
        self.assertTrue(c["有手刷限制线索"])
        self.assertEqual((c["round_no"], c["budget"], c["题设未来到账"]),(8,6,{9:6}))
        base = dict(round_no=8,budget=6,caps=3,routes=[["甲","乙"]])
        def audit(income):
            return ctx.inspect(c,[("plan_round_hunt",dict(base,credits={"9":income}))])
        self.assertIn("覆盖", audit(11))
        self.assertFalse(audit(6))
        self.assertTrue(ctx.refers_to_plan("允许多买一张改走另一套。",[q]))
        self.assertFalse(ctx.multi_round("第七轮手刷可以花几块？"))
        self.assertFalse(ctx.finish_guide("商店升本几块？"))

    def test_upgrade_price_does_not_set_wallet(self):
        q = "第5轮三本，升四现在3块。手里9块，有1次免费刷。下轮只发5块，7轮前买齐两人。"
        c = ctx.anchors(q)
        self.assertEqual((c["budget"], c["initial_free"],c["题设未来到账"]), (9,1,{6:5}))
        self.assertEqual(ctx.anchors("如果手里实际是4块呢？",[q])["budget"],4)
        self.assertEqual(ctx.anchors("如果下轮手里有4块呢？",[q])["budget"],9)
        self.assertFalse(ctx.anchors("第5轮升四现在3块，怎么升？"))
        self.assertIn("商店",ctx.finish_guide(q))

    def test_shop_schedule_hint_for_model_without_a_game_title(self):
        for q in ("第6轮四本3块，第7轮只给3块，普通清零，两轮都不手刷。买齐两人几率？",
                  "五本第8轮，满池。下轮给3块，两人各买一张能成吗？"):
            self.assertIn("局内资金",ctx.shop_schedule_hint(q))
        for q in ("第6轮买四本书，下轮还要买齐一套。", "升本后买齐要几块？",
                  "第8轮四本，下一轮收入多少？", "本轮技能，下轮打满伤害还要多少攻速？"):
            self.assertFalse(ctx.shop_schedule_hint(q))

    def test_relaxing_one_round_does_not_drop_the_other_zero(self):
        q = "第8轮五本只剩3块，两轮都不许手刷，下轮总收入5块，怎样买齐这两张？"
        self.assertTrue(ctx.anchors(q)["禁手刷"])
        c = ctx.anchors("下轮改给6块，下一轮允许手刷两次。",[q])
        self.assertNotIn("禁手刷",c)
        self.assertEqual(c["手刷上限"],{8:0,9:2})
        self.assertEqual(c["题设未来到账"],{9:6})
        c = ctx.anchors("改为本轮能手刷一次。",[q])
        self.assertEqual(c["手刷上限"],{8:1,9:0})
        self.assertEqual(c["budget"],3)
        self.assertFalse(ctx.anchors("第8轮花3块升本，升完找谁？"))

    def test_explicit_total_income_and_followup_are_not_additional_cash(self):
        base = "第4轮四本还剩3块，手里有3块，满池，两轮不能手刷，普通不结转，想买齐两张。"
        first = base + "第5轮总共只有两块，已经包含基础收入。"
        extra = ctx.anchors("下轮改成在正常基础收入之外额外给四块。",[first])
        self.assertFalse(extra.get("题设未来到账"))
        self.assertEqual(ctx.anchors(first)["题设未来到账"],{5:2})
        self.assertEqual(ctx.anchors("下轮总数从两块改到四块，其他不变。",[first])["题设未来到账"],{5:4})
        for s in ("下轮共给4块", "第5轮总收入四块", "下一轮一共发四块"):
            self.assertEqual(ctx.anchors(base+s)["题设未来到账"],{5:4})
        for s in ("第5轮在正常收入外另给4块","下轮另给四块","下轮总收入有四块吗？",
                  "下轮给4块还是5块？","第5轮总共要交四块"):
            self.assertNotIn("题设未来到账",ctx.anchors(base+s),s)

    def test_scoped_followup(self):
        prior = ["第4轮余额7块，怎么选奖励才能多刷？"]
        self.assertTrue(ctx.refers_to_plan("还是这两个选项，多一次免费刷能刷几次？",prior))
        self.assertFalse(ctx.refers_to_plan("还是这两个选项，怎么刷几排？",[]))
        self.assertFalse(ctx.refers_to_plan("免费刷从哪来？",prior))
        self.assertFalse(ctx.refers_to_plan("第7轮手上9块，改为手刷能刷几次？",prior))
        self.assertFalse(ctx.refers_to_plan("还是这对干员，选谁？",prior))

    def test_notice_is_advisory_and_allows_comparisons(self):
        r = ctx.anchors("第3轮手上2块，下一轮领4块")
        wrong = ("plan_round_budget",plan_round_budget(round_no=4,deadline=5,budget=4))
        right = ("plan_round_budget",plan_round_budget(round_no=3,deadline=4,budget=2))
        self.assertTrue(ctx.inspect(r,[wrong]))
        self.assertFalse(ctx.inspect(r,[wrong,right]))
        self.assertFalse(ctx.inspect(r,[]))
        self.assertFalse(ctx.inspect({},[right]))

    def test_continue_only_a_known_plan_when_revising_limits_or_payment(self):
        first = "第6轮四本手里3块，满池。下轮只发3块，两轮都不手刷，想买齐两人。"
        for follow in ("下一轮改给4块，且只在下轮准我手刷一次，无免费，提升多少？",
                       "能多买一人转路了，还要原来的一组。", "更正，第7轮最后还必须留1块。"):
            self.assertTrue(ctx.refers_to_plan(follow, [first]), follow)
            self.assertFalse(ctx.refers_to_plan(follow, ["第6轮买什么装备？"]), follow)
        self.assertFalse(ctx.refers_to_plan("下轮给谁打伤害？", [first]))
        self.assertFalse(ctx.refers_to_plan("第9轮手里4块，改给后排加攻。", [first]))

    def test_bind_omitted_restrictions_only_for_matching_time_and_full_limits(self):
        import json
        first = "第6轮四本手里3块。第7轮总收入3块，不锁，两轮都不手刷，买齐两人。"
        q = "下一轮改给4块，且只在下轮准我手刷一次，无免费，提升多少？"
        c = ctx.anchors(q, [first])
        raw = dict(round_no=6, deadline=7, routes=[["蓝毒","角峰"]])
        def bound(context=c, **updates):
            return json.loads(ctx.with_constraints(json.dumps({**raw, **updates}), context))
        self.assertEqual(bound(), dict(raw, allow_freeze=False, caps=[0,1]))
        self.assertEqual(bound(allow_freeze=True, caps=2),dict(raw,allow_freeze=True,caps=2))
        self.assertEqual(bound(round_no=7),dict(raw,round_no=7))
        self.assertNotIn("caps",bound(deadline=8))
        self.assertNotIn("caps",bound(ctx.anchors("第6轮手里3块，四本满池。本轮不手刷，下轮买齐两人。")))
        self.assertEqual(ctx.with_constraints("bad",c),"bad")
        self.assertEqual(ctx.with_constraints("[]",c),"[]")
        for text in ("不锁店会好些吗？","如果不锁呢？","能不能锁店？","不锁店还是锁店？"):
            c2 = ctx.anchors(first.replace("不锁，","") + text)
            self.assertNotIn("allow_freeze",bound(c2),text)
        both = ctx.anchors("再对比允许锁店和禁锁。",[first])
        self.assertNotIn("allow_freeze",bound(both))
        allowed = ctx.anchors("现在改成可锁店。",[first])
        self.assertNotIn("allow_freeze",bound(allowed))

    def test_each_round_default_and_one_round_change(self):
        import json
        q = "第8轮手上6块，六本普通商店。每轮最多手刷2次，第10轮末买齐两张。"
        req = dict(round_no=8,deadline=10,routes=[["甲","乙"]])
        base = ctx.anchors(q)
        self.assertEqual(json.loads(ctx.with_constraints(json.dumps(req),base))["caps"],2)
        update = ctx.anchors("下轮改成允许手刷一次，其余不变。",[q])
        self.assertEqual(json.loads(ctx.with_constraints(json.dumps(req),update))["caps"],[2,1,2])
        self.assertTrue(ctx._hunt_matches(dict(req,caps=[2,1,2]),update))
        self.assertFalse(ctx._hunt_matches(dict(req,caps=2),update))
        for text in ("其余不变，少了几个百分点？", "如果在基础收入上额外给五块，能多买哪几组？"):
            self.assertTrue(ctx.refers_to_plan(text,[q]))
            self.assertFalse(ctx.refers_to_plan(text,["第5轮伤害怎么算？"]))
        fixed = "第6轮手里3块，满池，最迟下轮买齐两人。"
        for clause, wanted in (("手刷这轮最多一次下轮最多两次。",{6:1,7:2}),
                               ("两轮各能手刷3次。",{6:3,7:3}),
                               ("本轮没法手刷，下轮另给3块也没法手刷。",{6:0,7:0}),
                               ("本轮不手刷，第7轮有6块能手刷一次。",{6:0,7:1})):
            self.assertEqual(ctx.anchors(fixed+clause)["手刷上限"],wanted)
        for clause in ("每轮最多手刷3次吗？","两轮各能手刷2次吗？","第7轮有6块能手刷一次？"):
            request = dict(req,round_no=6,deadline=7)
            self.assertNotIn("caps",json.loads(ctx.with_constraints(json.dumps(request),ctx.anchors(fixed+clause))))

    def test_single_dated_restrictions_are_not_a_global_ban(self):
        first = "第6轮手里4块，四本满池，买齐两人。"
        for date in ("第7轮","下轮","下一轮"):
            c = ctx.anchors(first+date+"给3块，不能手刷。")
            self.assertNotIn("禁手刷",c)
            self.assertEqual(c["手刷上限"],{7:0})
            for query in ("不能手刷吗？","只能手刷一次？","手刷最多一次吗？"):
                c = ctx.anchors(first+date+query)
                self.assertFalse(c.get("手刷上限"))
                self.assertFalse(c.get("禁手刷"))
        both = ctx.anchors(first+"第7轮不锁店和允许锁店差多少？")
        self.assertTrue(both["比较锁店"])
        for query in ("下轮不锁店的话怎么样？","下轮能不能锁店？","下轮禁锁会少几成？"):
            self.assertNotIn("allow_freeze",ctx.anchors(first+query))
        self.assertTrue(ctx.anchors("下一轮起可以锁店了。",[first+"下轮不能锁。"])["allow_freeze"])

    def test_pair_limits_are_distinct_from_granted_free_rolls(self):
        question = "第7轮5块，四本下轮开店，两轮各至多手刷两次。买齐两张难不难？"
        self.assertEqual(ctx.anchors(question)["手刷上限"],{7:2,8:2})
        grant = ctx.anchors("下轮会再送一次免费刷。",[question])
        self.assertEqual(grant["手刷上限"],{7:2,8:2})
        self.assertEqual(grant["题设新领免费次数"],{8:1})
        for ask in ("两轮都不手刷吗？","能不能手刷？","两轮都不能手刷？"):
            c = ctx.anchors("第6轮手里3块，满池，想下轮买齐两人。"+ask)
            self.assertNotIn("禁手刷",c)

    def test_relative_and_named_limits_keep_individual_turns(self):
        p = "第8轮六本我有4块，本轮不能手刷。第9轮总共只有3块，含所有收入，也不能手刷。空两格，下轮能买齐吗？"
        self.assertEqual(ctx.anchors(p)["手刷上限"],{8:0,9:0})
        self.assertEqual(ctx.anchors("第9轮只许手刷两次。",[p])["手刷上限"],{8:0,9:2})
        self.assertEqual(ctx.anchors("第9轮给4块，本轮不手刷，下轮允许手刷一次。",[p])["手刷上限"],{8:0,9:1})
        base = "第10轮六本手里5块，下轮满池，买齐一组。"
        for phrase in ("手刷上限这轮2次下轮3次。","手刷上限本轮两次、下一轮三次。"):
            self.assertEqual(ctx.anchors(base+phrase)["手刷上限"],{10:2,11:3})
        self.assertFalse(ctx.anchors(base+"手刷上限本轮两次、下一轮三次吗？").get("手刷上限"))
        self.assertFalse(ctx.anchors(base+"第11轮给2块，能不能手刷？").get("手刷上限"))


class BoardRevealTest(TestCase):
    original = ("联合终极 MATK，第8轮六本，普通清零，眼前没货，还有8块。接下来两轮都给7块。"
                "每轮最多手刷2次，没有免费刷和其他开销，可以锁。已有角峰、锏、耶拉、灵知、野鬃各一张，"
                "其他满池。留着他们再上两人，第10轮末能同时凑到谢拉格6人和卡西米尔3人的概率？")
    spec = dict(round_no=8, deadline=10, level=6, budget=8, ban_code="MATK",
                owned=["角峰","锏","耶拉","灵知","野鬃"], targets={"谢拉格":6,"卡西米尔":3}, slots=2)

    def plan(self, *lines, start=None):
        from json import dumps, loads
        from stronghold.round_hunt import plan_round_hunt
        previous = [start or self.original,*lines[:-1]]
        self.assertTrue(ctx.refers_to_plan(lines[-1],previous))
        context = ctx.anchors(lines[-1],previous)
        args = loads(ctx.with_constraints(dumps(self.spec),context))
        result = plan_round_hunt(**args)
        self.assertTrue(ctx._finish_matches(context,result))
        return result,ctx.finish_note([("plan_round_hunt",result)],context)

    def test_known_reveal_uses_original_board_and_prices_every_next_action(self):
        p,note = self.plan("首刷只见初雪，现在买还是接着刷？")
        s = p["resume"]
        self.assertEqual((s["money"],s["rolls_left"],s["total"],s["held"]),(7,1,2143,[]))
        self.assertEqual(len(p["routes"]),6)
        self.assertEqual({a["action"]:round(100*a["probability"],2) for a in p["first"]},
                         {"买初雪":15.11,"手刷":13.27,"锁店":11.04,"过轮":10.57})
        self.assertIn("还需魔王，再从",note)
        self.assertNotIn("补0格",note)

    def test_partner_on_screen_cannot_fill_the_other_partner_slot(self):
        p,note = self.plan("我刷了一次，只出了初雪和极光。","这排先拿谁？","我买了初雪，怎么办？")
        s = p["resume"]
        self.assertEqual((s["money"],s["empty"],s["total"],s["remaining"]),(4,1,2142,[["魔王"]]))
        self.assertNotIn("买极光",[a["action"] for a in p["first"]])
        self.assertIn("极光补不齐",note)

    def test_first_miss_and_paid_second_row_consume_both_rolls(self):
        p,note = self.plan("刚刷了一次，没出目标。","第二次手刷只来魔王，怎么办？","还能再刷几次？")
        self.assertEqual(p["resume"]["money"],6)
        self.assertIn("不能再刷",note)
        self.assertNotIn("手刷",[a["action"] for a in p["first"]])

    def test_free_roll_does_not_consume_money_or_add_a_third_attempt(self):
        original = self.original.replace("没有免费刷和其他开销","已有一次免费手刷，没有其他开销")
        p,_ = self.plan("我已用掉了一次免费刷新，只出了初雪，剩8块，怎么走？",start=original)
        s = p["resume"]
        self.assertEqual((s["money"],s["free"],s["rolls_left"]),(8,0,1))

    def test_enough_to_buy_one_but_need_to_freeze_the_other(self):
        p,_ = self.plan("我手刷了一次，只来了初雪，买了初雪。","又刷了一次，只出了魔王，接下来呢？")
        self.assertEqual((p["resume"]["money"],p["best_first"],p["probability"]),(3,"锁店",1.0))
        banned,_ = self.plan("我手刷了一次，只来了初雪，买了初雪。","又刷了一次，只出了魔王，接下来呢？",
                             start=self.original.replace("可以锁","不锁店"))
        self.assertLess(banned["probability"],1)
        self.assertNotIn("锁店",[a["action"] for a in banned["first"]])

    def test_complete_pair_does_not_restart_the_search(self):
        p,note = self.plan("首刷只出了魔王和初雪，买谁？","我先买了魔王，然后拿了初雪。")
        self.assertTrue(p["already_met"])
        self.assertEqual(p["resume"]["money"],0)
        self.assertIn("无需再买",note)

    def test_ignore_unseen_or_stale_refreshes(self):
        for line in ("首刷只出魔王？","如果首刷只来魔王，怎么办？","队友手刷了一次，只出了魔王。",
                     "我刚刷了一次，能出魔王吗？","我买下了初雪。","第二次手刷只来初雪，怎么买？"):
            self.assertNotIn("本轮实况",ctx.anchors(line,[self.original]),line)
        for change in ("这是下轮了。","我想换替补。","别的阵容呢？","我把锏卖了。"):
            self.assertNotIn("本轮实况",ctx.anchors("首刷只来魔王，怎么买？",[self.original,change]))

    def test_only_same_complete_board_can_supply_missing_actions(self):
        from json import dumps,loads
        c = ctx.anchors("我刷了一次，只出了魔王，剩7块。",[self.original])
        def apply(**changes):
            return loads(ctx.with_constraints(dumps(dict(self.spec,**changes)),c))
        for change in (dict(level=5),dict(budget=6),dict(ban_code="GCSF"),dict(offers=["魔王"]),
                       dict(deadline=9),dict(taken={"魔王":1}),dict(slots=1),dict(owned=["锏"])):
            self.assertNotIn("played",apply(**change))
        self.assertEqual(apply(played=[dict(roll=["魔王"])])["played"],[dict(roll=["魔王"],left=7)])
        self.assertEqual(apply(played=[dict(roll=[])])["played"],[dict(roll=[])])


class PassedShopTest(TestCase):
    start = BoardRevealTest.original

    def opening(self, previous=None, line="我没锁直接过轮，第9轮开店没出目标，接下来怎么办？",
                name="魔王", start=None, **overrides):
        import json
        from stronghold.round_hunt import plan_round_hunt
        before = previous or [start or self.start, f"首刷只见{name}，我买了{name}。"]
        self.assertTrue(ctx.refers_to_plan(line,before))
        c = ctx.anchors(line,before)
        args = dict(BoardRevealTest.spec,owned=[*BoardRevealTest.spec["owned"],name],
                    round_no=9,budget=c["budget"])
        args.pop("slots")
        args.update(overrides)
        request = json.loads(ctx.with_constraints(json.dumps(args),c))
        return c,request,plan_round_hunt(**request)

    def test_new_store_carries_the_buy_but_no_old_wallet_or_rolls(self):
        for who,copies in (("魔王",160),("初雪",10)):
            c,a,p = self.opening(name=who)
            self.assertEqual((a["slots"],a["purchase_limit"],a["budget"],a["caps"]),(1,1,7,2))
            self.assertEqual((a["offers"],a["steps"]),([],[dict(round_no=10,income=7)]))
            self.assertNotIn("played",a)
            self.assertEqual(p["taken"][who],1)
            self.assertEqual(p["rows"][6]["total"],2142)
            self.assertAlmostEqual(p["probability"],1-(1-copies/2142)**25,places=12)
            self.assertTrue(ctx._finish_matches(c,p))
            self.assertIn("只剩一格",ctx.guide(c))
            self.assertNotIn("还有两格",ctx.guide(c))

    def test_opening_can_be_bought_now_without_repricing_the_reveal(self):
        from stronghold.report_components import build_components
        c,a,p = self.opening(previous=[self.start,"首刷只来魔王，怎么买？"],
                             line="我买了魔王，没锁直接过轮，下轮自然开店只出了极光和初雪，现在怎么买？")
        self.assertEqual(a["offers"],["初雪","极光"])
        self.assertEqual(p["probability"],1)
        brief = build_components("plan_round_hunt",ctx.report_plan(c,p))[:2]
        self.assertIn("上轮已买魔王",brief[0]["note"])
        self.assertIn("可直接买",str(brief[1]["rows"]))

    def test_income_limit_can_make_a_different_lock_valuable(self):
        c,_,p = self.opening(start=self.start.replace("都给7块","都给3块"),
                             line="没锁直接过轮，第9轮开店只见圣聆初雪，怎么办？")
        self.assertEqual(p["best_first"],"手刷")
        self.assertAlmostEqual(p["probability"],1-(1-128/2142)**15)
        self.assertAlmostEqual(p["without_freeze"]["probability"],1-(1-128/2142)**5)
        self.assertIn("锁住等下轮再买",ctx.finish_note([("plan_round_hunt",p)],c))

    def test_a_free_roll_used_before_the_pass_does_not_return(self):
        original = self.start.replace("没有免费刷和其他开销","已有一次免费手刷，没有其他开销")
        c,a,p = self.opening(start=original)
        self.assertEqual(c["接续开店"]["left"],4)
        self.assertEqual(p["initial_free"],0)
        self.assertEqual(a["budget"],7)

    def test_clear_roll_count_even_when_two_rolls_were_spent(self):
        prior = [self.start,"我刚手刷了一次，没出目标。","我又刷了一次，只出了魔王。","已买下了魔王。"]
        c,a,p = self.opening(previous=prior)
        self.assertEqual(c["接续开店"]["left"],2)
        self.assertEqual(a["caps"],2)
        self.assertAlmostEqual(p["probability"],1-(1-160/2142)**25)

    def test_a_reported_purchase_must_be_possible_before_passing(self):
        end = "我没锁直接过轮，第9轮开店没出目标，怎么办？"
        for prior in (["我手刷了一次，没出目标。","买了魔王。"],
                      ["我手刷了一次，只出了魔王。","我买下了魔王，剩7块。"],
                      ["我手刷了一次，只出了极光。","我买了魔王。"],
                      ["我手刷了一次，只出了魔王。","要不要买魔王？"]):
            self.assertNotIn("接续开店",ctx.anchors(end,[self.start,*prior]))
        for end in ("我锁店过轮，第9轮开店没出目标。","没锁直接过轮，第10轮开店没出目标。",
                    "如果没锁直接过轮，下轮开店只见极光，怎么办？","没锁直接过轮，第9轮开店没来初雪。",
                    "没锁直接过轮，第9轮开店只见极光？","没锁直接过轮，第9轮开店只见野鬃。"):
            self.assertNotIn("接续开店",ctx.anchors(end,[self.start,"首刷只来魔王，我买了魔王。"]))

    def test_preserve_explicit_alternatives_without_the_arrival_label(self):
        for change in (dict(offers=[]),dict(budget=4),dict(played=[dict(roll=[])]),dict(caps=1)):
            c,a,p = self.opening(line="没锁直接过轮，第9轮开店只见极光，怎么办？",**change)
            for k,v in change.items():
                self.assertEqual(a[k],v)
            self.assertFalse(ctx._finish_matches(c,p))
            marked = ctx.report_plan(c,p)
            self.assertTrue(marked["_condition_comparison"])
            self.assertNotIn("_arrival",marked)


class SpendLimitTest(TestCase):
    first = [BoardRevealTest.original,"首刷只见魔王，我已经买了魔王。","我没锁直接过轮，第9轮开店没出目标，怎么办？"]
    request = "那我这轮最多还能先花几块买别的，才能保八成补齐？"

    def spend(self, prior, question=None, **change):
        import json
        from stronghold.round_hunt import plan_round_hunt
        q = question or self.request
        c = ctx.anchors(q,prior)
        self.assertTrue(ctx.refers_to_plan(q,prior))
        spec = dict(BoardRevealTest.spec,round_no=9,budget=7,owned=[*BoardRevealTest.spec["owned"],"魔王"],slots=1)
        args = json.loads(ctx.with_constraints(json.dumps({**spec,**change}),c))
        return c,plan_round_hunt(**args)

    def test_purchase_confidence_changes_the_cash_that_can_be_spent(self):
        c,p = self.spend(self.first)
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertEqual((p["budget"],p["round_no"],p["caps"]),(7,9,2))
        control = p["without_freeze"]["spend_limit"]
        main = p["spend_limit"]
        self.assertEqual((main["max_spend"],control["max_spend"]),(5,2))
        self.assertEqual((main["at_limit"]["left"],main["at_limit"]["action"]),(2,"手刷"))
        self.assertAlmostEqual(main["at_limit"]["probability"],1-(1-160/2142)**25)
        self.assertAlmostEqual(main["one_more"]["probability"],1-(1-160/2142)**20)
        self.assertLess(control["one_more"]["probability"],.8)
        self.assertIn("禁锁时最多另花2块",ctx.finish_note([("plan_round_hunt",p)],c))

    def test_spending_all_cash_can_require_locking_instead_of_buying(self):
        from stronghold.report_components import build_components
        c,p = self.spend([*self.first[:-1],self.first[-1].replace("没出目标","只见极光")])
        test = p["spend_limit"]
        self.assertEqual(p["best_first"],"买极光")
        self.assertEqual((test["max_spend"],test["at_limit"]["action"]),(7,"锁店"))
        self.assertNotIn("one_more",test)
        self.assertEqual(p["without_freeze"]["spend_limit"]["max_spend"],4)
        tables = build_components("plan_round_hunt",ctx.report_plan(c,p))
        self.assertIn("保80%",tables[0]["title"])
        self.assertLessEqual(len(tables[0]["headers"]),5)
        self.assertIn("不另花",tables[1]["title"])

    def test_change_only_the_threshold_after_the_new_shop(self):
        prev = [*self.first,self.request]
        _,low = self.spend(prev,"那保85.64%呢？")
        _,high = self.spend(prev,"那改成85.65%呢？")
        self.assertEqual(low["round_no"],9)
        self.assertEqual(low["spend_limit"]["max_spend"],5)
        self.assertIsNone(high["spend_limit"]["max_spend"])
        self.assertNotIn("at_limit",high["spend_limit"])
        self.assertEqual(low["probability"],high["probability"])

    def test_cash_limit_does_not_replay_a_roll_or_debit_a_second_purchase(self):
        import json
        from stronghold.round_hunt import plan_round_hunt
        c = ctx.anchors("想保八成，这轮最多能另花多少块？",self.first[:2])
        a = json.loads(ctx.with_constraints(json.dumps(BoardRevealTest.spec),c))
        p = plan_round_hunt(**a)
        self.assertEqual((p["budget"],p["spend_limit"]["wallet"],p["resume"]["rolls_left"]),(8,3,1))
        self.assertEqual(p["resume"]["total"],2142)
        self.assertEqual(p["spend_limit"]["max_spend"],3)

    def test_no_dropped_turn_can_reactivate_old_opening(self):
        for line in ("这把换人了。","我刚买了初雪。","我现在手里还剩7块。","我已经过轮了。","我手刷了一次。"):
            self.assertNotIn("另花门槛",ctx.anchors(self.request,[*self.first,line]))
        for q in ("想保八成，最多能先花几块买初雪？","我先花三块还能保八成吗？","想保八成，最多能刷几次？",
                  "想保八成，下轮能花多少？","那七成呢？"):
            self.assertNotIn("另花门槛",ctx.anchors(q,self.first))

    def test_an_explicit_what_if_target_keeps_its_own_label(self):
        c,p = self.spend(self.first,spend_confidence=.7)
        self.assertEqual(p["spend_limit"]["confidence"],.7)
        self.assertFalse(ctx._finish_matches(c,p))
        self.assertTrue(ctx.report_plan(c,p)["_condition_comparison"])

    def test_zero_allowed_is_distinct_from_unattainable(self):
        from stronghold.round_hunt import plan_round_hunt
        base = dict(round_no=7,deadline=7,row_chance=.5,buy_price=3,budget=4,caps=1)
        ok = plan_round_hunt(**base,spend_confidence=.5)["spend_limit"]
        self.assertEqual(ok["max_spend"],0)
        self.assertEqual(ok["one_more"]["probability"],0)
        no = plan_round_hunt(**base,spend_confidence=.51)["spend_limit"]
        self.assertIsNone(no["max_spend"])

    def test_report_after_fixed_debit_with_a_hard_floor(self):
        from stronghold.round_hunt import plan_round_hunt
        plan = plan_round_hunt(round_no=6,deadline=7,budget=7,buy_price=0,row_chance=.5,initial_free=1,
                               steps=[dict(round_no=6,due=3,late=2,spend=1,reserve=3),
                                      dict(round_no=7,income=5,due=4)],caps=1,spend_confidence=.7)
        m = plan["spend_limit"]
        self.assertEqual((m["wallet"],m["required"],m["max_spend"]),(5,3,2))
        self.assertEqual(m["one_more"],dict(left=2,feasible=False))

    def test_current_purchase_deadline_does_not_borrow_tomorrows_income(self):
        from stronghold.round_hunt import plan_round_hunt
        s = dict(round_no=6,deadline=7,budget=6,buy_price=3,shown=True,row_chance=.1,
                 steps=[dict(round_no=7,income=5,due=4)],spend_confidence=1)
        # With only one coin after tomorrow's payment the card must be bought now.
        self.assertEqual(plan_round_hunt(**s)["spend_limit"]["max_spend"],3)
        s["steps"] = [dict(round_no=7,income=7,due=4)]
        self.assertEqual(plan_round_hunt(**s)["spend_limit"]["max_spend"],6)
        self.assertEqual(plan_round_hunt(**s,buy_by=6)["spend_limit"]["max_spend"],3)

    def test_invalid_thresholds_are_not_silently_rounded(self):
        from stronghold.round_hunt import plan_round_hunt
        for bad in (0,-.2,8,True,"0.8",float("inf"),float("nan")):
            with self.assertRaisesRegex(ValueError,"八成"):
                plan_round_hunt(round_no=5,deadline=6,budget=4,buy_price=2,row_chance=.5,spend_confidence=bad)


class OccupancyLimitTest(TestCase):
    opening = SpendLimitTest.first
    ask = "如果还想保八成五，其他人总共最多能占几张初雪？"
    known = "已知其他人一共占了2张初雪，想保85%，他们还能再拿几张？"
    spec = dict(BoardRevealTest.spec,round_no=9,budget=7,owned=[*BoardRevealTest.spec["owned"],"魔王"],slots=1)
    request = dict(operator="初雪",confidence=.85)

    def plan(self,*lines,prior=None,**change):
        import json
        from stronghold.round_hunt import plan_round_hunt
        q = lines[-1]
        previous = [*(prior or self.opening),*lines[:-1]]
        c = ctx.anchors(q,previous)
        self.assertTrue(ctx.refers_to_plan(q,previous))
        args = json.loads(ctx.with_constraints(json.dumps({**self.spec,**change}),c))
        return c,plan_round_hunt(**args)

    def test_reverse_bound_keeps_the_wallet_and_actual_purchase(self):
        c,p = self.plan(self.ask)
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertEqual((p["round_no"],p["budget"],p["caps"],p["rows"][6]["total"]),(9,7,2,2142))
        self.assertIn("occupancy_limit=",ctx.guide(c))
        for trial in [p,p["without_freeze"]]:
            m = trial["occupancy_limit"]
            self.assertEqual((m["max_total"],m["additional"],m["ranges"]),(3,3,[[0,3]]))
            self.assertAlmostEqual(m["at_limit"]["probability"],1-(1982/2139)**25)
            self.assertAlmostEqual(m["one_more"]["probability"],1-(1982/2138)**25)

    def test_known_copies_are_totals_and_survive_rate_and_name_changes(self):
        c,p = self.plan(self.known,"那保八成呢？")
        self.assertEqual(c["接续开店"]["total"],2140)
        m = p["occupancy_limit"]
        self.assertEqual((m["max_total"],m["additional"]),(28,26))
        c,p = self.plan(self.known,"那极光呢？")
        m = p["occupancy_limit"]
        self.assertEqual(m["operator"],"极光")
        self.assertEqual((p["taken"]["初雪"],m["max_total"],m["additional"]),(2,1,1))
        self.assertTrue(ctx._finish_matches(c,p))

    def test_boundary_is_decided_before_display_rounding(self):
        for value,expected in [("85.129634%",3),("85.129635%",2)]:
            c,p = self.plan("想保"+value+"，其他人最多能占多少份初雪？")
            self.assertEqual(p["occupancy_limit"]["max_total"],expected)

    def test_no_headroom_and_already_below_target_are_distinct(self):
        for n,extra in [(3,0),(4,None)]:
            c,p = self.plan(self.known.replace("2张",f"{n}张"))
            self.assertEqual(p["occupancy_limit"]["additional"],extra)
            self.assertEqual(bool(p["occupancy_limit"]["ranges"]),n==3)

    def test_current_offer_survives_depletion(self):
        prior = [*self.opening[:-1],self.opening[-1].replace("没出目标","只见初雪")]
        c,p = self.plan(self.known.replace("2张","36张"),prior=prior)
        self.assertEqual(p["rows"][6]["copies"]["初雪"],0)
        self.assertEqual(p["probability"],1)
        self.assertEqual(p["occupancy_limit"]["ranges"],[[36,36]])
        self.assertTrue(ctx._finish_matches(c,p))

    def test_single_clause_after_opening_and_separate_observation(self):
        line = self.opening[-1].split("，怎么办")[0]+"，"+self.ask
        c,p = self.plan(line,prior=self.opening[:-1])
        self.assertEqual(p["occupancy_limit"]["max_total"],3)
        c,p = self.plan("其他人已经拿走两张初雪。","想保八成五，他们还能再拿几张？")
        self.assertEqual(p["occupancy_limit"]["additional"],1)

    def test_pool_reduction_can_help_when_an_expensive_card_is_unaffordable(self):
        prior = [self.opening[0].replace("都给7块","都给3块"),*self.opening[1:]]
        c,p = self.plan("想保60.5%，其他人最多能占几份圣聆初雪？",prior=prior,budget=3)
        m = p["occupancy_limit"]
        self.assertEqual(m["ranges"],[[11,16]])
        self.assertIsNone(m["additional"])
        self.assertAlmostEqual(m["at_limit"]["probability"],1-(1-128/2126)**15)
        self.assertEqual(p["without_freeze"]["occupancy_limit"]["ranges"],[])

    def test_singleton_routes_with_no_stock_are_still_a_valid_question(self):
        from stronghold.round_hunt import plan_round_hunt
        p = plan_round_hunt(ban_code="MATK",level=6,round_no=9,deadline=10,budget=9,caps=1,
                            routes=[["初雪"]],taken={"初雪":36},occupancy_limit=self.request)
        self.assertEqual(p["occupancy_limit"]["ranges"],[])
        self.assertEqual(p["without_freeze"]["occupancy_limit"]["best"]["probability"],0)

    def test_table_labels_an_explicit_counterfactual(self):
        from stronghold.report_components import build_components
        c,p = self.plan(self.ask,occupancy_limit=dict(operator="初雪",confidence=.8))
        self.assertFalse(ctx._finish_matches(c,p))
        marked = ctx.report_plan(c,p)
        self.assertTrue(marked["_condition_comparison"])
        panels = build_components("plan_round_hunt",marked)
        self.assertIn("对照",panels[0]["title"])
        self.assertIn("当前占用",panels[1]["title"])
        self.assertEqual(panels[0]["rows"][0][1:3],["0至28份","28份"])

    def test_no_speculation_or_stale_board(self):
        for change in ("那卖人呢？","我刷过一排了。","我买了极光。","给我讲讲别的。","其他人已占了2张初雪？"):
            self.assertNotIn("占用门槛",ctx.anchors(self.ask,[*self.opening,change]))
        for q in ("那极光呢？","想保八成，我能再拿几张初雪？","想保八成，其他人最多能占几张魔王？",
                  "想保八成，其他人最多能占几张初雪和极光？","想保110%，其他人最多能占几张初雪？",
                  self.known.replace("2张","37张"),"他们现在占了几张初雪？"):
            self.assertNotIn("占用门槛",ctx.anchors(q,self.opening))
        self.assertNotIn("占用门槛",ctx.anchors(self.ask,self.opening[:-1]))

    def test_reject_unknown_candidates_extra_copies_and_wrong_request_shapes(self):
        from stronghold.round_hunt import plan_round_hunt
        for mode in (False,{},dict(operator="初雪",confidence=True),dict(operator="初雪",confidence=1.1),
                     dict(operator="角峰",confidence=.6),dict(self.request,count=2)):
            with self.assertRaises(ValueError):
                plan_round_hunt(**self.spec,caps=0,occupancy_limit=mode)
        for change in [dict(taken={"初雪":37}),dict(spend_confidence=.7),dict(played=[{"roll":[]}])]:
            with self.assertRaises(ValueError):
                plan_round_hunt(**self.spec,caps=0,occupancy_limit=self.request,**change)
        with self.assertRaises(ValueError):
            plan_round_hunt(**BoardRevealTest.spec,caps=0,occupancy_limit=self.request)


class RouteScoreTest(TestCase):
    base = ("联合终极 GCSF，第10轮六本只剩5块，11轮只给6块，普通清零。当前排只有魔王有用，满格。"
            "手刷上限这轮2次下轮3次，没免费，可锁。满池，魔王加妮芙或折桠加真理，最迟下轮买齐一组，"
            "最多买两人。买还是刷？各有多大把握？")
    ask = "如果魔王加妮芙算满分，折桠加真理只值一半，空手算零分，按平均得分我该先买还是刷？"
    extra = "能多买一人转路了，仍然要原来两对中的一整对。这轮先做什么？"
    spec = dict(ban_code="GCSF",level=6,round_no=10,deadline=11,budget=5,
                routes=[["折桠","真理"],["妮芙","魔王"]])

    def plan(self,*lines,**change):
        import json
        from stronghold.round_hunt import plan_round_hunt
        seq = [self.base,self.ask,*lines]
        c = ctx.anchors(seq[-1],seq[:-1])
        self.assertTrue(ctx.refers_to_plan(seq[-1],seq[:-1]))
        args = json.loads(ctx.with_constraints(json.dumps({**self.spec,**change}),c))
        return c,plan_round_hunt(**args)

    def test_scores_reoptimize_each_branch(self):
        c,p = self.plan()
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertIn("route_scores=",ctx.guide(c))
        self.assertEqual(p["best_first"],"手刷")
        self.assertEqual(p["caps"],[2,3])
        self.assertEqual(p["credits"],{"11":6})
        best = p["route_strategy"]["best"]
        self.assertEqual(best["opening"],["买魔王","手刷"])
        self.assertAlmostEqual(best["expected"],9.235270216930166)
        self.assertEqual(best["probabilities"][1],0)
        other = p["without_freeze"]["route_strategy"]["best"]
        self.assertEqual(other["opening"],["买魔王","过轮"])
        self.assertAlmostEqual(other["expected"],7.009659,places=5)
        for row in p["route_strategy"]["first"]:
            x,y = row["probabilities"]
            self.assertAlmostEqual(x+y+row["miss"],1.)
            self.assertAlmostEqual(x*100+y*50,row["expected"])
        self.assertIn("建议买魔王，再手刷",ctx.finish_note([("plan_round_hunt",p)],c))

    def test_named_score_change_can_flip_the_first_purchase(self):
        for score,step in [("94.84","买魔王"),("94.86","手刷")]:
            c,p = self.plan(f"那真理配折桠改成{score}分呢？")
            self.assertTrue(ctx._finish_matches(c,p))
            self.assertEqual(p["route_strategy"]["best"]["action"],step)

    def test_equal_weights_recover_the_original_success_chance(self):
        c,p = self.plan("那两组同分呢？")
        for result in [p,p["without_freeze"],p["if_third_allowed"]]:
            self.assertAlmostEqual(result["route_strategy"]["best"]["expected"],100*result["probability"])

    def test_tied_guaranteed_results_do_not_reward_float_noise(self):
        from stronghold.round_value import _value
        self.assertEqual(_value(.4,.6000000000000001,0.,100,100),(100.,1.))
        c,p = self.plan("那两组同分呢？",offers=["折桠","真理","妮芙","魔王"],budget=9,
                        route_scores=[dict(members=g,points=100) for g in self.spec["routes"]])
        self.assertEqual(p["route_strategy"]["best"]["expected"],100)
        self.assertIn("和",p["route_strategy"]["best"]["action"])

    def test_purchase_limit_change_preserves_both_routes(self):
        c,p = self.plan(self.extra)
        self.assertEqual(p["purchase_limit"],3)
        best = p["route_strategy"]["best"]
        self.assertAlmostEqual(best["expected"],11.089668882183554)
        self.assertGreater(min(best["probabilities"]),0)

    def test_name_order_and_real_receipts(self):
        c,p = self.plan("我已经买了魔王。","我刷了一次，只出了妮芙。",routes=[["魔王","妮芙"],["真理","折桠"]])
        self.assertTrue(ctx._finish_matches(c,p))
        best = p["route_strategy"]["best"]
        self.assertEqual((p["resume"]["money"],best["action"],best["expected"]),(0,"锁店",100))
        self.assertEqual(best["probabilities"],[1.,0.])

    def test_two_affordable_visible_pairs_can_have_different_payouts(self):
        c,p = self.plan(route_scores=[dict(members=g,points=v) for g,v in zip(self.spec["routes"],[10,100])],
                        offers=["魔王","妮芙","折桠","真理"],budget=8)
        self.assertEqual(p["best_first"],"买折桠和真理")
        self.assertEqual(p["route_strategy"]["best"]["action"],"买妮芙和魔王")
        self.assertTrue(ctx.report_plan(c,p)["_condition_comparison"])

    def test_can_skip_an_available_pair_when_its_value_is_too_low(self):
        c,p = self.plan(offers=["折桠","真理"],budget=11,caps=[3,3],
                        route_scores=[dict(members=g,points=v) for g,v in zip(self.spec["routes"],[1,100])])
        best = p["route_strategy"]["best"]
        self.assertEqual(best["action"],"手刷")
        self.assertGreater(best["expected"],1)
        self.assertGreater(best["miss"],.5)

    def test_depletion_keeps_both_columns_and_does_not_award_impossible_points(self):
        c,p = self.plan(taken={"妮芙":10})
        self.assertEqual(p["route_strategy"]["best"]["probabilities"][0],0.)
        c,p = self.plan(taken={"妮芙":10,"真理":28})
        self.assertEqual(p["route_strategy"]["best"]["miss"],1.)

    def test_report_starts_with_distinct_lock_rules_and_labels_the_old_policy(self):
        from stronghold.report_components import build_components
        c,p = self.plan()
        panels = build_components("plan_round_hunt",ctx.report_plan(c,p))
        self.assertIn("可锁",panels[0]["title"])
        self.assertIn("禁锁",panels[1]["title"])
        self.assertIn("只看买齐率",panels[2]["title"])
        self.assertEqual(panels[0]["rows"][0][0],"买魔王")

    def test_reject_stale_boards_and_unnamed_or_conflicting_weights(self):
        for line in ("换局了。","额外收到两块。","我已经过轮。","刚刷了，但没说出了谁。","队友变了。"):
            self.assertNotIn("组合分值",ctx.anchors("那真理配折桠改成70分呢？",[self.base,self.ask,line]))
        for line in ("魔王加妮芙算满分。","第一组100分，第二组50分。","折桠和魔王100分，妮芙和真理50分。",
                     "魔王妮芙0分，真理折桠0分。","魔王与妮芙算100分，折桠和真理半价。"):
            self.assertNotIn("组合分值",ctx.anchors(line,[self.base]))

    def test_no_scoring_without_user_values_or_for_ambiguous_pairs(self):
        from stronghold.round_hunt import plan_round_hunt
        plain = plan_round_hunt(**self.spec,caps=0)
        self.assertNotIn("route_strategy",plain)
        good = [dict(members=g,points=10) for g in self.spec["routes"]]
        for value in [[],{},good[:1],good*2,[good[0],good[0]],[good[0],dict(members=["折桠","妮芙"],points=20)],
                      *[[good[0],dict(good[1],points=x)] for x in [True,-1,float("inf"),float("nan"),"10"]]]:
            with self.assertRaises(ValueError):
                plan_round_hunt(**self.spec,caps=0,route_scores=value)
        for option in [dict(purchase_limit=4),dict(spend_confidence=.5),dict(compare_next={"cash":1})]:
            with self.assertRaises(ValueError):
                plan_round_hunt(**self.spec,caps=0,route_scores=good,**option)


class PromotionChoiceTest(TestCase):
    opening = ("联合终极 GCSF，第10轮六本，普通清零，手里5块，第11轮只给6块。"
               "现在商店没有目标，手刷上限这轮2次下轮3次，没免费，可锁。"
               "其他人合计占了0份真理，其他满池。魔王加真理、妮芙加折桠、锏加史尔特尔，最迟下轮买齐任一整组。")
    offer = ("眼前晋升三选一是魔王、妮芙、锏，手牌有空位，必须先免费拿一人，"
             "按占一份普通库存、不动现排、不触发额外效果算。连领带买最多两个人，选谁成组率最高？")

    def setUp(self):
        self.params = dict(round_no=10,deadline=11,level=6,budget=5,ban_code="GCSF",caps=[2,3],
                           steps=[dict(round_no=11,income=6)],purchase_limit=2,on_gain=False,
                           routes=[["魔王","真理"],["妮芙","折桠"],["锏","史尔特尔"]],
                           promotion=dict(options=["魔王","妮芙","锏"],hand_space=True))

    def plan(self, **changes):
        from stronghold.round_hunt import plan_round_hunt
        return plan_round_hunt(**dict(self.params,**changes))

    def test_already_displayed_choice_and_shared_stock(self):
        for taken,winners in ((0,["魔王"]),(4,["魔王","妮芙"]),(5,["妮芙"])):
            p = self.plan(taken={"真理":taken})
            self.assertEqual(p["best_choices"],winners)
            for row,stock in zip(p["reward_choices"],[28-taken,24,10],strict=True):
                self.assertEqual(row["total"],2069-taken)
                # A four-coin partner leaves only two paid rolls next turn.
                cells = 25 if row["choice"]=="锏" else 30
                self.assertAlmostEqual(row["probability"],1-(1-stock/(2069-taken))**cells)
                self.assertLessEqual(row["without_freeze"],row["probability"])

    def test_visible_partner_may_be_bought_without_reroll(self):
        p = self.plan(offers=["折桠"],budget=2)
        self.assertEqual((p["best_choices"],p["probability"]),(["妮芙"],1))
        pick = p["reward_choices"][1]
        self.assertEqual(pick["best_first"],"买折桠")
        self.assertEqual(pick["opening"]["left"],0)

    def test_choosing_does_not_make_a_hole_or_spend_money(self):
        for empty in (0,1,3):
            p = self.plan(offers=["折桠"],budget=0,empty_slots=empty)
            pick = p["reward_choices"][1]
            self.assertEqual(pick["best_first"],"锁店")
            self.assertEqual(pick["opening"]["fresh"],empty)
            self.assertEqual(pick["opening"]["next_buy"],["折桠"])
            self.assertLess(pick["without_freeze"],1)

    def test_option_above_shop_counts_only_after_upgrade(self):
        base = self.plan(level=5)
        pick = base["reward_choices"][0]
        self.assertEqual(pick["total"],1900)
        self.assertEqual(base["reward_choices"][2]["probability"],0)
        p = self.plan(level=5,upgrade_price=1,max_level=6)
        pick = p["reward_choices"][2]
        self.assertEqual(pick["stock_after"],{5:1900,6:2069})
        self.assertEqual(pick["best_first"],"升本")
        self.assertGreater(pick["probability"],0)

    def test_zero_stock_never_removes_a_displayed_reward_or_offer(self):
        taken = {"魔王":10,"真理":28}
        base = self.plan(taken=taken)
        self.assertEqual(base["reward_choices"][0]["probability"],0)
        p = self.plan(taken=taken,offers=["真理"])
        self.assertEqual(p["best_choices"],["魔王"])
        self.assertEqual([o["total"] for o in p["reward_choices"]],[2032,2031,2031])
        self.assertEqual(p["probability"],1)

    def test_gift_counts_against_the_limit_and_may_finish_a_single(self):
        p = self.plan(purchase_limit=1)
        self.assertEqual((p["best_choices"],p["probability"]),([],0))
        p = self.plan(purchase_limit=1,routes=[["锏"]],budget=0)
        self.assertEqual((p["best_choices"],p["probability"]),(["锏"],1))
        self.assertEqual(p["reward_choices"][2]["remaining"],[[]])

    def test_extra_slot_can_switch_to_a_different_pair(self):
        opts = dict(self.params["promotion"],chosen="魔王")
        base = dict(offers=["妮芙","折桠"],budget=6,promotion=opts)
        self.assertLess(self.plan(**base)["probability"],1)
        p = self.plan(**base,purchase_limit=3)
        self.assertEqual(p["probability"],1)
        self.assertEqual(len(p["reward_choices"]),1)
        self.assertIn(["妮芙","折桠"],p["reward_choices"][0]["remaining"])

    def test_held_board_and_automatic_partners(self):
        from stronghold.round_hunt import plan_round_hunt
        team = ["角峰","锏","耶拉","灵知","野鬃"]
        p = plan_round_hunt(round_no=8,deadline=9,level=6,budget=4,caps=0,ban_code="MATK",
                            allow_freeze=False,owned=team,targets={"谢拉格":6,"卡西米尔":3},slots=2,
                            steps=[dict(round_no=9,income=4)],
                            promotion=dict(options=["魔王","妮芙","初雪"],hand_space=True))
        self.assertEqual(p["taken"],dict.fromkeys(team,1))
        self.assertEqual(p["best_choices"],["魔王"])
        self.assertAlmostEqual(p["probability"],1-(1-160/2142)**5)
        self.assertEqual(p["reward_choices"][1]["remaining"],[])
        self.assertEqual(p["reward_choices"][2]["remaining"],[["魔王"]])

    def test_earned_free_roll_applies_before_first_buy(self):
        args = dict(ban_code="AAAA",level=2,round_no=5,deadline=5,budget=3,caps=1,steps=[],
                    routes=[["奥斯塔","蓝毒"]],promotion=dict(options=["奥斯塔","砾","真理"],hand_space=True))
        self.assertEqual(self.plan(**args)["probability"],0)
        p = self.plan(**args,on_gain=True)
        pick = p["reward_choices"][0]
        self.assertEqual((pick["free_after"],pick["opening"]["money"]),(1,3))
        self.assertAlmostEqual(p["probability"],1-(1-28/683)**4)

    def test_guarantee_triggered_by_choice_only_once(self):
        args = dict(ban_code="MATK",budget=0,caps=0,steps=[dict(round_no=11,income=3)],
                    routes=[["灵知","初雪"]],promotion=dict(options=["灵知","锏","妮芙"],hand_space=True))
        ordinary = self.plan(**args)
        p = self.plan(**args,on_gain=True)
        row = p["reward_choices"][0]
        self.assertEqual(row["pending"],"灵知")
        self.assertAlmostEqual(ordinary["probability"],1-(1-36/2147)**5)
        self.assertAlmostEqual(p["probability"]-ordinary["probability"],(1-261/2147)**5*36/261)

    def test_reject_missing_hand_space_invalid_offer_and_conflicting_inputs(self):
        offer = self.params["promotion"]
        for bad in [dict(offer,hand_space=False),dict(offer,hand_space=1),dict(options=offer["options"]),
                    dict(offer,chosen="真理"),dict(offer,options=["魔王","魔王","妮芙"]),
                    dict(offer,options=["锏","妮芙"]),dict(offer,options=["角峰","妮芙","锏"])]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.plan(promotion=bad)
        for change in [dict(level=4),dict(played=[dict(buy="锏")]),dict(compare_pair=True),
                       dict(steps=[dict(round_no=10,due=8)]),dict(route_scores=[])]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.plan(**change)

    def test_stock_followup_keeps_offers_and_conditions(self):
        import json
        from stronghold.round_hunt import plan_round_hunt
        history = [self.opening,self.offer,"其他人合计占了5份真理。","如果现在商店只有折桠呢？"]
        final = "我已经领了妮芙，接下来呢？"
        self.assertTrue(ctx.refers_to_plan(final,history))
        c = ctx.anchors(final,history)
        spec = {k:v for k,v in self.params.items() if k in ("round_no","deadline","budget","level","routes","ban_code")}
        bound = json.loads(ctx.with_constraints(json.dumps(spec),c))
        p = plan_round_hunt(**bound)
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertEqual(p["offers"],["折桠"])
        self.assertEqual(p["taken"],{"真理":5})
        self.assertEqual(p["best_first"],"已领妮芙")
        self.assertEqual(len(p["reward_choices"]),1)
        self.assertFalse(p["on_gain"])
        self.assertEqual(p["caps"],[2,3])
        self.assertEqual(p["credits"],{"11":6})
        self.assertIn("买折桠",ctx.finish_note([("plan_round_hunt",p)],c))

    def test_different_question_or_uncertain_action_cannot_reuse_gift(self):
        for mid in ["另开一局。","换一排了。","如果我拿了妮芙呢？","先卖谁合适？","我刚买了折桠。"]:
            self.assertNotIn("晋升选择",ctx.anchors("别人占了5份真理呢？",[self.opening,self.offer,mid]))
        for suffix in ["手牌满了。","不占池。","直接合成。","已经领了妮芙。"]:
            self.assertNotIn("晋升选择",ctx.anchors(self.offer+suffix,[self.opening]))

    def test_context_does_not_override_or_mix_counterfactuals(self):
        import json
        c = ctx.anchors(self.opening+self.offer)
        self.assertTrue(ctx._finish_matches(c,self.plan()))
        for change in (dict(offers=["真理"]),dict(level=5),dict(taken={"真理":1}),
                       dict(promotion=dict(self.params["promotion"],chosen="锏")),dict(on_gain=True)):
            actual = dict(self.params,**change)
            bound = json.loads(ctx.with_constraints(json.dumps(actual),c))
            self.assertTrue(all(bound[k]==v for k,v in actual.items()))
            self.assertTrue(ctx.report_plan(c,self.plan(**change))["_condition_comparison"])

    def test_brief_preserves_actual_choice_and_no_lock_comparison(self):
        from stronghold.report_components import build_components
        p = self.plan(budget=0,offers=["折桠"])
        panels = build_components("plan_round_hunt",p)
        self.assertEqual(len(panels),2)
        self.assertIn("先领妮芙",panels[0]["title"])
        self.assertIn("锁店，下轮买折桠",str(panels[0]["rows"]))
        self.assertIn("禁锁",panels[1]["headers"])
        self.assertEqual(len(panels[0]["rows"]),3)


class MergeNowTest(TestCase):
    opening = ("联合终极GCSF，第10轮六本手里4块，下轮只给0块，普通清零。两轮各最多手刷3次，没免费。"
               "可以锁店。别人已经拿了0份魔王，我手里两张蓝毒，当前排只有蓝毒，其他满池。最迟下轮魔王或真理拿到一个就行。")
    ask = ("现在买第三张蓝毒碰精赌晋升三选一，还是省下这三块直接找人？"
           "手牌有空位，按只碰这一次、拿奖也扣池、没额外效果算，落空能继续买。")

    def setUp(self):
        self.params = dict(round_no=10,deadline=11,budget=4,level=6,ban_code="GCSF",purchase_limit=1,
                           routes=[["魔王"],["真理"]],offers=["蓝毒"],steps=[dict(round_no=11,income=0)],
                           merge_now=dict(buy="蓝毒",held=2,hand_space=True),caps=3,on_gain=False)

    def plan(self,**changes):
        from stronghold.round_hunt import plan_round_hunt
        return plan_round_hunt(**dict(self.params,**changes))

    def test_choosing_to_merge_is_not_monotone_in_cash(self):
        for cash,winner in ((3,"先碰精"),(4,"直接找"),(5,"先碰精")):
            result = self.plan(budget=cash)
            d = result["merge_decision"]
            self.assertEqual(d["best"],winner)
            self.assertEqual(d["price"],3)
            self.assertAlmostEqual(d["merge"]["offer_hit"],3/17)
            miss = (1-(1-28/2066)**5) if cash==5 else 0
            self.assertAlmostEqual(d["merge"]["after_miss"],miss)
            self.assertAlmostEqual(d["merge"]["probability"],3/17+14/17*miss)
            self.assertAlmostEqual(result["probability"],max(i["probability"] for i in result["first"]))

    def test_other_players_change_reward_weights_and_regular_stock(self):
        p = self.plan(taken={"魔王":9,"蓝毒":4})
        d = p["merge_decision"]
        self.assertEqual(d["direct"]["stock"],{6:2057})
        self.assertAlmostEqual(d["merge"]["offer_hit"],1-160/161*150/151*140/141)
        self.assertTrue(all(b["stock"]=={6:2055} for b in d["merge"]["choices"]))

    def test_last_displayed_copy_can_still_be_used_without_negative_stock(self):
        d = self.plan(taken={"蓝毒":28})["merge_decision"]
        self.assertEqual(d["direct"]["stock"],{6:2042})
        self.assertEqual(d["merge"]["choices"][0]["stock"],{6:2041})

    def test_two_copy_recipe_also_consumes_three_pool_shares(self):
        d = self.plan(ban_code="AAAA",merge_now=dict(buy="星极",held=1,hand_space=True),
                      offers=["星极"])["merge_decision"]
        self.assertEqual(d["direct"]["stock"][6]-d["merge"]["choices"][0]["stock"][6],3)
        with self.assertRaisesRegex(ValueError,"先持有1张"):
            self.plan(ban_code="AAAA",merge_now=dict(buy="星极",held=2,hand_space=True),offers=["星极"])

    def test_opening_dues_before_late_income_and_non_discretionary_money(self):
        for steps in ([dict(round_no=10,reserve=2)],[dict(round_no=10,due=3,late=1)]):
            m = self.plan(steps=steps)["merge_decision"]["merge"]
            self.assertEqual((m["feasible"],m["probability"],m["shortfall"]),(False,None,1))
        m = self.plan(steps=[dict(round_no=10,due=4,late=3)])["merge_decision"]["merge"]
        self.assertEqual(m["left"],0)
        with self.assertRaisesRegex(ValueError,"无法按时"):
            self.plan(steps=[dict(round_no=10,due=5,late=7)])

    def test_mandatory_upgrade_can_block_merge(self):
        m = self.plan(level=5,upgrade_price=2,target=6,by_opening=True)["merge_decision"]["merge"]
        self.assertFalse(m["feasible"])
        self.assertEqual(m["shortfall"],1)

    def test_one_tier_above_shop_and_future_stock(self):
        p = self.plan(level=5,budget=7,routes=[["魔王"]],upgrade_price=2,target=6,by_opening=True)
        d = p["merge_decision"]
        self.assertEqual(d["tiers"],[dict(tier=6,names=17,copies=170)])
        self.assertEqual(d["merge"]["choices"][0]["stock"],{5:1897,6:2066})
        self.assertEqual(d["merge"]["choices"][0]["remaining"],[[]])
        self.assertEqual(self.plan(level=5,routes=[["魔王"]])["merge_decision"]["direct"]["probability"],0)

    def test_reward_can_be_partial_and_only_purchase_opens_a_shop_slot(self):
        d = self.plan(routes=[["真理","锏"]],offers=["蓝毒","真理"],budget=3,empty_slots=1,
                      steps=[dict(round_no=11,income=1)])["merge_decision"]
        self.assertEqual(d["direct"]["probability"],0)
        m = d["merge"]
        self.assertEqual((m["empty_slots"],m["offers"]),(2,["真理"]))
        best = m["choices"][0]
        self.assertEqual(best["remaining"],[["真理"]])
        self.assertEqual((best["next"],best["opening"]["fresh"],best["opening"]["next_buy"]),("锁店",2,["真理"]))
        self.assertAlmostEqual(m["probability"],3/17)
        self.assertLess(d["no_lock"]["merge"],m["probability"])

    def test_reward_having_a_target_does_not_guarantee_the_pair(self):
        m = self.plan(routes=[["妮芙","魔王"]],level=5)["merge_decision"]["merge"]
        self.assertGreater(m["offer_hit"],0)
        self.assertEqual(m["probability"],0)
        self.assertAlmostEqual(sum(o["selected"] for o in m["choices"]),1)

    def test_reward_gets_priority_by_continuation_value(self):
        m = self.plan(routes=[["魔王","真理"],["锏","折桠"]],level=5,budget=6,
                      steps=[dict(round_no=11,income=6)])["merge_decision"]["merge"]
        self.assertEqual([q["choice"] for q in m["choices"]],["魔王","锏","其他6阶"])
        self.assertAlmostEqual(m["choices"][0]["selected"],3/17)
        self.assertAlmostEqual(m["choices"][1]["selected"],14/17*3/16)
        self.assertAlmostEqual(m["probability"],sum(q["selected"]*q["probability"] for q in m["choices"]))

    def test_zero_target_reward_availability_and_explicit_trigger_price(self):
        d = self.plan(taken={"魔王":10},merge_now=dict(self.params["merge_now"],price=0))["merge_decision"]
        self.assertEqual(d["merge"]["offer_hit"],0)
        self.assertEqual(d["merge"]["left"],4)
        self.assertEqual(d["merge"]["probability"],d["merge"]["after_miss"])

    def test_invalid_or_conflicting_start_is_rejected(self):
        req = self.params["merge_now"]
        for updates in (dict(merge_now=dict(req,held=1)),dict(merge_now=dict(req,hand_space=False)),
                        dict(merge_now=dict(req,price=True)),dict(merge_now=dict(req,buy="角峰")),
                        dict(offers=[]),dict(routes=[["蓝毒"]]),dict(taken={"蓝毒":1}),
                        dict(on_gain=True),dict(promotion={}),dict(played=[dict(buy="蓝毒")]),dict(compare_pair=True)):
            with self.subTest(updates=updates),self.assertRaises(ValueError):
                self.plan(**updates)

    def test_context_preserves_the_original_pair_and_partial_stock_updates(self):
        import json
        from stronghold.round_hunt import plan_round_hunt
        prior = [self.opening,self.ask,"别人合计拿了7份魔王。"]
        phrase = "我手里改成5块呢？"
        self.assertTrue(ctx.refers_to_plan(phrase,prior))
        c = ctx.anchors(phrase,prior)
        raw = dict(round_no=10,deadline=11,budget=5,ban_code="GCSF",routes=[["真理"],["魔王"]],taken={"蓝毒":2})
        args = json.loads(ctx.with_constraints(json.dumps(raw),c))
        p = plan_round_hunt(**args)
        self.assertEqual((p["taken"],p["credits"]),({"魔王":7,"蓝毒":2},{"11":0}))
        self.assertEqual(p["caps"],[3,3])
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertIn("merge_now=",ctx.guide(c))
        self.assertIn("整条路线",ctx.finish_note([("plan_round_hunt",p)],c))

    def test_revealed_or_bought_is_not_an_unseen_offer(self):
        for change in ("晋升三选一已经翻出来了。","已经碰了。","我刚买了蓝毒。","手牌满了。","不占池。"):
            self.assertNotIn("碰精决策",ctx.anchors(self.ask+change,[self.opening]))
            self.assertNotIn("碰精决策",ctx.anchors("我手里改成5块呢？",[self.opening,self.ask,change]))

    def test_extra_trials_are_labelled_and_do_not_replace_the_primary_result(self):
        from stronghold.report_components import build_components
        c = ctx.anchors(self.opening+self.ask)
        base = self.plan()
        self.assertTrue(ctx._finish_matches(c,base))
        panels = build_components("plan_round_hunt",base)
        self.assertEqual(len(panels),2)
        self.assertIn("直接找",panels[0]["title"])
        self.assertIn("没见到目标",panels[0]["note"])
        for change in (dict(merge_now=dict(self.params["merge_now"],price=1)),dict(taken={"魔王":7}),
                       dict(offers=["蓝毒","真理"]),dict(allow_freeze=False),dict(merge_now=None)):
            trial = self.plan(**change)
            report = ctx.report_plan(c,trial)
            self.assertTrue(report["_condition_comparison"])
            self.assertTrue(all("对照" in p["title"] for p in build_components("plan_round_hunt",report)))
            self.assertEqual(ctx.finish_note([("plan_round_hunt",base),("plan_round_hunt",trial)],c),
                             ctx.finish_note([("plan_round_hunt",base)],c))


class MergeUpgradeTest(TestCase):
    start = ("联合终极GCSF第8轮四本，手里5块，面板升五要1块。下轮开店必须五本，普通清零。"
             "下轮只给0块，两轮各最多手刷三次，没免刷，可锁。其他人拿了0份怒潮凛冬。"
             "手牌有空，自己手里两张蓝毒。这排只有蓝毒，其他满池。最迟下轮真理、怒潮凛冬、魔王任意一个就行。")
    ask = ("买第三张蓝毒碰精，先升五再碰、四本先碰完再升，还是不碰直接找？"
           "只算一次普通晋升，没其他效果，领了也能继续花钱找人。")

    def setUp(self):
        self.choice = dict(buy="蓝毒",held=2,hand_space=True,compare_upgrade=True)
        self.params = dict(ban_code="GCSF",round_no=8,deadline=9,budget=5,level=4,
                           upgrade_price=1,target=5,by_opening=True,steps=[dict(round_no=9,income=0)],caps=3,
                           taken={"蓝毒":2,"怒潮凛冬":0},routes=[["真理"],["怒潮凛冬"],["魔王"]],purchase_limit=1,
                           offers=["蓝毒"],allow_freeze=True,on_gain=False,merge_now=self.choice)

    def plan(self,**changes):
        from stronghold.round_hunt import plan_round_hunt
        return plan_round_hunt(**dict(self.params,**changes))

    def test_quote_then_depletion_flip_the_best_action(self):
        for price,used,best in [(1,0,"直接找"),(2,0,"4本先碰"),(2,4,"升5再碰")]:
            p = self.plan(upgrade_price=price,taken={"怒潮凛冬":used})
            d = p["merge_decision"]
            self.assertEqual(d["best"],best)
            self.assertEqual(p["best_first"],best)
            self.assertAlmostEqual(d["upgraded"]["probability"],3/17)
            self.assertAlmostEqual(d["merge"]["probability"],1-224/(240-used)*208/(224-used)*192/(208-used))
            self.assertEqual(len(p["first"]),3)

    def test_both_steps_deduct_exactly_once_after_dues(self):
        d = self.plan(steps=[dict(round_no=8,due=2,late=3,spend=1),dict(round_no=9,income=0)])["merge_decision"]
        self.assertEqual([d[k]["left"] for k in ("merge","upgraded")],[2,1])
        self.assertEqual(d["upgraded"]["choices"][0]["stock"][5],1897)
        self.assertEqual(d["merge"]["choices"][0]["stock"][5],1896)

    def test_upgrade_adds_a_vacancy_and_retains_the_original_shop(self):
        d = self.plan(level=3,target=4,budget=4,offers=["蓝毒","真理"],routes=[["怒潮凛冬","真理"]],
                      steps=[dict(round_no=9,income=2)])["merge_decision"]
        up = d["upgraded"]
        self.assertEqual((up["left"],up["offers"],up["empty_slots"]),(0,["真理"],2))
        self.assertEqual(d["merge"]["empty_slots"],1)
        self.assertAlmostEqual(up["probability"],.2)
        pick = up["choices"][0]
        self.assertEqual((pick["next"],pick["opening"]["fresh"],pick["opening"]["next_buy"]),("锁店",2,["真理"]))
        self.assertLess(d["no_lock"]["upgraded"],.04)
        with self.assertRaises(ValueError):
            self.plan(offers=["蓝毒","怒潮凛冬"])

    def test_only_extra_optional_level_is_unaffordable(self):
        p = self.plan(target=None,by_opening=False,budget=3)
        d = p["merge_decision"]
        self.assertEqual((p["target"],p["max_level"]),(4,5))
        self.assertEqual(d["upgraded"]["shortfall"],1)
        self.assertTrue(d["merge"]["feasible"])
        self.assertEqual(len(p["first"]),2)
        self.assertNotIn("level_requirements",p)

    def test_ceiling_and_reserve_cannot_be_bypassed(self):
        p = self.plan(target=None,by_opening=False,steps=[dict(round_no=8,ceiling=4),dict(round_no=9,income=3)])
        self.assertIn("受限",p["merge_decision"]["upgraded"]["reason"])
        self.assertIsNone(p["merge_decision"]["no_lock"]["upgraded"])
        p = self.plan(steps=[dict(round_no=8,reserve=2),dict(round_no=9,income=3)])
        self.assertEqual([p["merge_decision"][k]["shortfall"] for k in ("merge","upgraded")],[1,1])
        self.assertEqual(len(p["first"]),1)

    def test_level_six_ceiling_and_real_tie(self):
        d = self.plan(level=5,target=6,routes=[["魔王"]])["merge_decision"]
        self.assertEqual(d["tiers"],d["upgraded_tiers"])
        self.assertEqual(d["best"],"5本先碰或升6再碰")
        self.assertEqual(self.plan(budget=1)["best_first"],"无法按时补齐")

    def test_quote_zero_is_known_and_missing_quote_is_not(self):
        d = self.plan(upgrade_price=0)["merge_decision"]
        self.assertEqual(d["upgraded"]["left"],2)
        for changes in (dict(upgrade_price=None,target=None,by_opening=False),dict(level=6,target=6,upgrade_price=0),
                        dict(max_level=4,target=None,by_opening=False),dict(merge_now=dict(self.choice,compare_upgrade=1)),
                        dict(merge_now=dict(self.choice,hand_space=False)),dict(budget=1,upgrade_price=2)):
            with self.assertRaises(ValueError):
                self.plan(**changes)

    def test_no_lock_decision_is_separately_optimized(self):
        changes = dict(budget=6,steps=[dict(round_no=8,reserve=2),dict(round_no=9,income=2)])
        d = self.plan(**changes)["merge_decision"]
        alt = self.plan(**changes,allow_freeze=False)["merge_decision"]
        self.assertEqual((d["best"],d["no_lock"]["best"],alt["best"]),("直接找","4本先碰","4本先碰"))
        for k in ("direct","merge","upgraded"):
            self.assertAlmostEqual(d["no_lock"][k],alt[k]["probability"])

    def test_double_promotion_is_not_inferred_from_level_wording(self):
        for phrase in (self.ask.replace("先升五","先升六"),self.ask+"已经碰了。",self.ask+"手牌满了。",
                       self.ask+"晋升已经翻出来了。",self.ask+"面板价是2块。"):
            self.assertNotIn("碰精决策",ctx.anchors(phrase,[self.start]))
        for old in (self.start.replace("面板升五要1块。",""),self.start.replace("面板升五","升六"),
                    self.start.replace("两张蓝毒","一张蓝毒")):
            self.assertNotIn("碰精决策",ctx.anchors(self.ask,[old]))

    def test_updated_quote_and_stock_do_not_leak_to_other_scenarios(self):
        import json
        from stronghold.round_hunt import plan_round_hunt
        c = ctx.anchors("别人合计拿了4份怒潮凛冬。",[self.start,self.ask,"面板价改成2块"])
        args = {k:self.params[k] for k in ("ban_code","round_no","deadline","routes","budget")}
        p = plan_round_hunt(**json.loads(ctx.with_constraints(json.dumps(args),c)))
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertIn("upgraded",ctx.guide(c))
        self.assertEqual(p["best_first"],"升5再碰")
        for extra in (self.plan(),self.plan(upgrade_price=2,taken=p["taken"],merge_now=dict(self.choice,compare_upgrade=False))):
            self.assertFalse(ctx._finish_matches(c,extra))
            self.assertTrue(ctx.report_plan(c,extra)["_condition_comparison"])

    def test_summary_exposes_both_reward_and_final_probability(self):
        from stronghold.report_components import build_components
        p = self.plan(budget=9)
        overview,choices = build_components("plan_round_hunt",p)
        self.assertEqual(len(overview["rows"]),3)
        self.assertIn("提前凑齐也要按时升本",overview["note"])
        self.assertIn("还没扣升本费",overview["note"])
        self.assertNotEqual(overview["rows"][1][2],overview["rows"][1][3])
        self.assertEqual({r[0] for r in choices["rows"]},{"4本先碰","升5再碰"})
        self.assertIn("三条走法",ctx.finish_note([("plan_round_hunt",p)],ctx.anchors(self.start.replace("手里5块","手里9块")+self.ask)))


class PurchasedPromotionTest(TestCase):
    start = ("联合终极GCSF第8轮四本，手里4块，面板升五要1块。下轮开店必须五本，普通清零。"
             "下轮只给2块，两轮各最多手刷三次，没免刷，可锁。自己手里两张蓝毒，手牌有空。"
             "原排有蓝毒、真理，没有空格，其他满池。最迟下轮买齐真理和魔王。")
    ask = ("买第三张蓝毒碰精，先升五再碰、四本先碰完再升，还是不碰直接找？"
           "只算一次普通晋升，没其他效果，领了也能继续花钱找人。")
    event = "我已经先升五本再买了蓝毒，没刷过，晋升三选一是魔王、妮芙、逻各斯。没领，接下来怎么走？"

    def play(self,questions=None,**update):
        import json
        from stronghold.round_hunt import plan_round_hunt
        questions = questions or [self.start,self.ask,self.event]
        c = ctx.anchors(questions[-1],questions[:-1])
        self.assertIn("碰精实购",c)
        args = dict(round_no=8,deadline=9,budget=c["budget"],ban_code=c["ban_code"],routes=c["晋升组合"])
        explicit = dict(update)
        # A different wallet is a fully specified comparison. It should
        # receive no implicit purchase from the player's primary question.
        alternate = explicit.pop("budget",None)
        args.update(explicit)
        params = json.loads(ctx.with_constraints(json.dumps(args),c))
        if alternate is not None:
            params["budget"] = alternate
        return c,plan_round_hunt(**params)

    def test_revealed_choice_no_longer_has_to_be_drawn(self):
        c,p = self.play()
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertTrue(ctx.refers_to_plan(self.event,[self.start,self.ask]))
        self.assertEqual((p["level"],p["budget"],p["offers"],p["empty_slots"]),(5,0,["真理"],1))
        self.assertNotIn("upgrade_price",p)
        self.assertNotIn("level_requirements",p)
        self.assertEqual(p["taken"],{"蓝毒":3})
        self.assertEqual((p["best_first"],p["probability"]),("先领魔王",1))
        item = p["reward_choices"][0]
        self.assertEqual(item["opening"]["next_buy"],["真理"])
        self.assertEqual(item["total"],1897)
        self.assertAlmostEqual(item["without_freeze"],1-(1-28/1897)**10)

    def test_two_types_of_vacancy_do_not_include_space_in_hand(self):
        first = self.start.replace("四本","三本").replace("五","四").replace("魔王","怒潮凛冬")
        first = first.replace("手牌有空","手牌还有一个空格").replace("没有空格","原来空一格")
        ask = self.ask.replace("四本","三本").replace("五","四")
        event = self.event.replace("五","四").replace("魔王、妮芙、逻各斯","怒潮凛冬、棘刺、黍")
        c,p = self.play([first,ask,event])
        self.assertEqual((c["碰精实购"]["old_empty"],c["碰精实购"]["extra"]),(1,1))
        self.assertEqual(p["empty_slots"],3)
        self.assertEqual(p["reward_choices"][0]["opening"]["fresh"],3)

    def test_offer_and_action_can_be_reported_on_separate_turns(self):
        action,reveal = self.event.split("，晋升")
        c,p = self.play([self.start,self.ask,action,"晋升"+reveal,"我已领了魔王，下一步呢？"])
        self.assertEqual(p["best_first"],"已领魔王")
        self.assertEqual(len(p["reward_choices"]),1)
        self.assertEqual(p["reward_choices"][0]["best_first"],"锁店")
        self.assertTrue(ctx._finish_matches(c,p))

    def test_selected_filler_is_never_silently_replaced(self):
        c,p = self.play([self.start,self.ask,self.event.replace("没领","我刚选了妮芙")])
        self.assertEqual(p["best_first"],"已领妮芙")
        self.assertEqual(p["probability"],0)
        self.assertEqual(p["reward_choices"][0]["blocked"],"魔王未解锁")
        self.assertIn("已领妮芙",ctx.finish_note([("plan_round_hunt",p)],c))

    def test_free_choice_does_not_spend_a_paid_target_slot(self):
        first = self.start.replace("真理和魔王","真理和折桠").replace("蓝毒、真理","蓝毒、真理、折桠").replace("手里4块","手里7块")
        _,p = self.play([first,self.ask,self.event])
        self.assertEqual((p["purchase_limit"],p["budget"]),(3,3))
        self.assertEqual([r["probability"] for r in p["reward_choices"]],[1,1,1])

    def test_only_the_purchased_copy_is_removed(self):
        first = self.start.replace("蓝毒、真理","蓝毒、蓝毒、真理")
        _,p = self.play([first,self.ask,"其他人拿了4份蓝毒。",self.event],taken={"真理":0})
        self.assertEqual((p["offers"],p["taken"],p["empty_slots"]),(["蓝毒","真理"],{"蓝毒":7,"真理":0},1))

    def test_level_six_two_copy_recipe_and_discounted_purchase(self):
        for code,lv,buyer,partner,held,ordinal,cost in [
            ("GCSF",6,"蓝毒","真理","两","三",3),("AAAA",5,"星极","真理","一","二",3),("GCSF",5,"真理","折桠","两","三",1)
        ]:
            start = (f"联合终极{code}第8轮{lv}本，手里5块，普通清零。下轮只给2块，两轮各最多手刷三次，没免刷，可锁。"
                     f"自己手里{held}张{buyer}，手牌有空。原排有{buyer}、{partner}，没有空格，其他满池。最迟下轮买齐{partner}和魔王。")
            ask = f"买第{ordinal}张{buyer}碰精还是不碰直接找？只算普通晋升，没其他效果。"
            event = self.event.replace("先升五本再买了蓝毒","买了"+buyer)
            c,p = self.play([start,ask,event])
            self.assertEqual((p["budget"],p["taken"],p["level"]),(5-cost,{buyer:3},lv))
            self.assertEqual(c["碰精实购"]["upgrade"],0)

    def test_quote_before_and_updates_after_the_purchase(self):
        c,p = self.play([self.start,self.ask,"面板价改成0块。","这轮已有2次免费刷。",self.event,"下轮总收入改成1块","改成不锁店"])
        self.assertEqual((p["credits"],p["initial_free"],p["allow_freeze"]),({"9":1},2,False))
        self.assertEqual((p["budget"],p["reward_choices"][0]["best_first"]),(1,"买真理"))
        self.assertIn("budget=1",ctx.guide(c))

    def test_remaining_upgrade_is_not_treated_as_paid(self):
        msg = "我还没升本，刚买了蓝毒，晋升三选一是怒潮凛冬、黍、棘刺。怎么选？"
        c,p = self.play([self.start,self.ask,msg])
        self.assertEqual((p["level"],p["budget"],p["upgrade_price"]),(4,1,1))
        self.assertEqual(p["level_requirements"],{"9":{"opening_level":5}})
        self.assertEqual(c["碰精实购"]["upgrade"],0)

    def test_observation_needs_no_earlier_comparison(self):
        statement = self.start+"只算普通晋升，没其他效果。"
        for words in [[statement,self.event],[statement+self.event]]:
            c,p = self.play(words)
            self.assertEqual(p["probability"],1)
            self.assertIn("原排还留着真理",ctx.finish_note([("plan_round_hunt",p)],c))

    def test_ambiguous_or_conflicting_observations_are_not_replayed(self):
        for before,after in (("我已经","如果我已经"),("先升五本再",""),("先升五本再","先升六本再"),
                             ("买了蓝毒","买了角峰"),("没刷过","又刷了一次"),("魔王、妮芙","妮芙、妮芙"),
                             ("魔王、妮芙","魔王、真理"),("没领","我已领了角峰"),("没领","换局了"),("没领","现在剩4块")):
            c = ctx.anchors(self.event.replace(before,after),[self.start,self.ask])
            self.assertNotIn("碰精实购",c)
            self.assertNotIn("晋升选择",c)
        for start in (self.start.replace("手里4块","手里3块"),self.start.replace("手牌有空","手牌满了"),
                      self.start.replace("原排有蓝毒","原排有怒潮凛冬、蓝毒"),self.start.replace("没有空格","有4个空格")):
            self.assertNotIn("碰精实购",ctx.anchors(self.event,[start,self.ask]))

    def test_receipt_is_specific_to_the_matching_plan(self):
        from stronghold.report_components import build_components
        c,p = self.play()
        report = ctx.report_plan(c,p)
        first = build_components("plan_round_hunt",report)[0]
        self.assertIn("升到5本花1块",first["note"])
        self.assertIn("商店空1格",first["note"])
        for change in (dict(taken={"蓝毒":2}),dict(empty_slots=0),dict(budget=1),dict(initial_free=1)):
            _,trial = self.play(**change)
            self.assertFalse(ctx._finish_matches(c,trial))
            extra = ctx.report_plan(c,trial)
            self.assertNotIn("_merge_receipt",extra)
            self.assertTrue(extra["_condition_comparison"])


class SpareSaleTest(TestCase):
    question = ("联合终极GCSF第8轮六本，手里2块，下轮只给0块，普通清零。两轮各最多手刷3次，没免刷，可锁。"
                "当前排没有目标，其他满池。最晚下轮真理、魔王任意一个就行。手牌有空，"
                "有一张可卖的精锐温蒂能卖6块，正常回池，不计其他效果。现在就卖还是缺钱才卖？")

    def plan(self,**changes):
        from stronghold.round_hunt import plan_round_hunt
        base = dict(level=6,round_no=8,deadline=9,budget=2,ban_code="GCSF",caps=3,
                    routes=[["真理"],["魔王"]],purchase_limit=1,spare=dict(name="温蒂",elite=True),
                    steps=[dict(round_no=9,income=0)])
        return plan_round_hunt(**dict(base,**changes))

    def test_holding_card_across_reset_beats_all_three_fixed_policies(self):
        p = self.plan()
        self.assertEqual(p["taken"]["温蒂"],3)
        result = p["sale_strategy"]
        for k,value in [("never",.06592070450171846),("upfront",.24264347343746465),
                        ("needed",.2429517565898185),("flex",.4123968718685989)]:
            self.assertAlmostEqual(result[k]["probability"],value,places=13)
        self.assertAlmostEqual(result["flex"]["sale_rate"],(1-28/2067)**5)
        self.assertEqual([s["action"] for s in result["path"][:4]],["手刷","手刷","过轮","卖温蒂再手刷"])
        self.assertEqual(sum(s["sell_now"] for s in result["path"]),1)
        self.assertEqual(result["path"][3]["cash"],0)
        self.assertEqual(result["path"][4]["cash"],5)

    def test_sell_before_the_next_roll_when_a_lock_changes_the_best_policy(self):
        p = self.plan(budget=0,spare=dict(name="温蒂"),steps=[dict(round_no=9,income=3)])
        self.assertEqual(p["best_first"],"卖温蒂再手刷")
        self.assertEqual(p["without_freeze"]["best_first"],"过轮")

    def test_locked_offer_keeps_the_spare_when_winning_chance_ties(self):
        p = self.plan(offers=["魔王"],steps=[dict(round_no=9,income=4)])
        self.assertEqual((p["best_first"],p["probability"]),("锁店",1))
        self.assertEqual(p["sale_strategy"]["flex"]["sale_rate"],0)
        other = p["without_freeze"]
        self.assertEqual((other["best_first"],other["probability"]),("卖温蒂再买魔王",1))
        self.assertEqual(other["sale_strategy"]["flex"]["sale_rate"],1)

    def test_one_display_is_not_drawn_again_and_already_paid_cash_is_untouched(self):
        p = self.plan(offers=["真理"],caps=0)
        self.assertEqual(p["best_first"],"买真理")
        self.assertEqual(p["sale_strategy"]["flex"]["sale_rate"],0)
        self.assertEqual(p["budget"],2)
        self.assertEqual(self.plan(offers=["魔王"],caps=0)["best_first"],"卖温蒂再买魔王")

    def test_no_manual_cap_includes_rolls_paid_from_sale(self):
        self.assertEqual(self.plan(deadline=8,budget=0,steps=[],caps=0)["probability"],0)
        p = self.plan(deadline=8,budget=0,steps=[],caps=None)
        self.assertGreater(p["probability"],0)
        self.assertEqual(p["best_first"],"卖温蒂再手刷")

    def test_no_inventory_no_point_selling(self):
        p = self.plan(taken={"真理":28,"魔王":10})
        self.assertEqual((p["probability"],p["best_first"]),(0,"无法按时补齐"))
        self.assertEqual(p["sale_strategy"]["path"],[])
        self.assertEqual(p["sale_strategy"]["flex"]["sale_rate"],0)

    def test_return_pays_down_an_overdrawn_pool_before_new_draws(self):
        for occupied,added in ((3,3),(32,3),(33,2),(34,1),(35,0)):
            p = self.plan(taken={"温蒂":occupied},caps=0)
            self.assertEqual(p["spare"]["visible_added"],added)
            self.assertAlmostEqual(p["sale_strategy"]["needed"]["probability"],1-(1-38/(2070-min(32,occupied)))**5)

    def test_sold_higher_tier_card_only_returns_to_its_own_pool(self):
        p = self.plan(level=2,routes=[["真理"]])
        self.assertEqual((p["spare"]["returned"],p["spare"]["visible_added"]),(3,0))

    def test_special_prices_use_the_turn_of_sale(self):
        p = self.plan(spare=dict(name="海沫",prices=[1,4]),caps=0,budget=0,offers=["魔王"])
        self.assertEqual((p["best_first"],p["probability"]),("锁店",1))
        self.assertEqual(p["sale_strategy"]["path"][1]["price"],4)
        self.assertEqual(self.plan(ban_code="MATK",routes=[["角峰"]],spare=dict(name="铸铁",elite=True))["spare"]["prices"],[4,4])

    def test_reject_unfunded_obligations_and_incompatible_modes(self):
        for change in [dict(spare={"name":"真理"}),dict(spare={"name":"海沫"}),dict(spare={"name":"海沫","prices":[3,7]}),
                       dict(spare={"name":"温蒂","prices":[1]}),dict(spare={"name":"温蒂","sell_price":True}),
                       dict(taken={"温蒂":2}),dict(on_gain=True),dict(played=[]),dict(compare_pair=True),
                       dict(steps=[dict(round_no=8,reserve=3)]),dict(level=5,max_level=6,upgrade_price=1)]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.plan(**change)

    def test_pair_can_buy_first_and_roll_for_partner_after_selling_once(self):
        p = self.plan(routes=[["真理","魔王"]],purchase_limit=2,offers=["魔王"],empty_slots=1,
                      budget=0,steps=[dict(round_no=9,income=4)])
        self.assertEqual(p["best_first"],"卖温蒂再买魔王")
        # Two searches before reset, the next opening and three paid rolls.
        self.assertEqual([s["action"] for s in p["sale_strategy"]["path"]].count("手刷"),5)
        self.assertAlmostEqual(p["probability"],1-(1-28/2069)**30)

    def test_follow_price_stock_holes_and_wallet_without_adding_proceeds(self):
        import json
        turns = [self.question,"手上改成3块。","别人拿了2份温蒂。","这排空了1格。"]
        c = ctx.anchors("面板卖价改成4块呢？",turns)
        raw = dict(ban_code="GCSF",budget=3,round_no=8,deadline=9,level=6,routes=[["魔王"],["真理"]])
        args = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(args["spare"],dict(name="温蒂",elite=True,sell_price=4))
        self.assertEqual((args["budget"],args["taken"],args["empty_slots"]),(3,{"温蒂":5},1))
        self.assertIn("闲牌未卖",ctx.guide(c))

    def test_stop_replay_at_confirmed_sale_or_unclear_form(self):
        self.assertEqual(ctx.anchors(self.question)["闲牌"]["name"],"温蒂")
        for phrase in ("已经卖了。","手牌满了。","我买了真理。","改成精锐宴，能卖4块。","重开了。"):
            self.assertNotIn("闲牌",ctx.anchors(phrase,[self.question]))
        self.assertNotIn("闲牌",ctx.anchors(self.question.replace("有一张可卖的","队友有一张可卖的")))

    def test_display_and_note_only_use_the_matching_quote(self):
        from stronghold.report_components import build_components
        c = ctx.anchors(self.question)
        p,other = self.plan(),self.plan(spare=dict(name="温蒂",elite=True,sell_price=5))
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertFalse(ctx._finish_matches(c,other))
        key = "plan_round_hunt"
        self.assertEqual(ctx.finish_note([(key,p),(key,other)],c),ctx.finish_note([(key,p)],c))
        panels = build_components(key,ctx.report_plan(c,p))
        self.assertEqual(len(panels),2)
        self.assertIn("卖出率",panels[0]["note"])
        self.assertIn("卖温蒂再手刷",str(panels[1]["rows"]))
        self.assertTrue(all(t["title"].startswith("对照") for t in build_components(key,ctx.report_plan(c,other))))


class TwoSpareTest(TestCase):
    base = ("联合终极GCSF第8轮六本，手里1块，下轮只给0块，普通清零。两轮各最多手刷3次，没免刷，可锁。"
            "当前排没有目标，其他满池。最晚下轮真理、魔王任意一个就行。手牌有空，"
            "初始蓝毒能卖1块，初始温蒂能卖3块，正常回池，不计其他效果。")
    question = base+"哪张该先留着？只许卖一张和两张都能卖差多少？机会一样就少卖。"

    def plan(self,**changes):
        from stronghold.round_hunt import plan_round_hunt
        base = dict(level=6,round_no=8,deadline=9,budget=1,ban_code="GCSF",caps=3,
                    routes=[["真理"],["魔王"]],purchase_limit=1,spares=[dict(name="蓝毒"),dict(name="温蒂")],
                    steps=[dict(round_no=9,income=0)])
        return plan_round_hunt(**dict(base,**changes))

    def test_miss_twice_then_release_one_card_into_the_next_pool(self):
        p = self.plan()
        d = p["sale_options"]
        self.assertEqual(p["best_first"],"手刷")
        self.assertEqual(p["taken"],{"蓝毒":1,"温蒂":1})
        self.assertAlmostEqual(p["probability"],1-(1-38/2068)**10*(1-28/2069)**15,places=13)
        self.assertAlmostEqual(d["one"]["probability"],.23858492582399873,places=13)
        self.assertAlmostEqual(d["extra_chance"],.08425281431816016,places=13)
        self.assertEqual([r["action"] for r in d["path"][:3]],["手刷","过轮","卖温蒂再手刷"])
        self.assertEqual(d["path"][2]["proceeds"],3)
        self.assertEqual(d["path"][3]["sold"],["温蒂"])

    def test_actual_sales_are_disjoint_and_not_a_success_probability(self):
        d = self.plan()["sale_options"]
        for key in ("never","first","second","one","two"):
            pick = d[key]
            one = sum(pick["sell_only"].values())
            self.assertAlmostEqual(pick["keep_both"]+one+pick["sell_both"],1)
            self.assertAlmostEqual(pick["expected_sold"],one+2*pick["sell_both"])
        self.assertEqual(d["one"]["sell_both"],0)
        self.assertEqual(d["first"]["sell_only"]["温蒂"],0)
        self.assertEqual(d["second"]["sell_only"]["蓝毒"],0)
        self.assertAlmostEqual(d["two"]["expected_sold"],1.0910763872211955)

    def test_each_new_single_and_both_have_their_own_action(self):
        row = self.plan()["sale_options"]["path"][0]
        self.assertEqual({s["name"]:s["action"] for s in row["singles"]},
                         {"真理":"卖蓝毒再买真理","魔王":"卖蓝毒和温蒂再买魔王"})
        self.assertEqual(row["together"]["action"],"卖蓝毒再买真理")

    def test_restricting_to_one_is_a_hard_limit_on_every_branch(self):
        p = self.plan(budget=0,offers=["魔王"],caps=0,max_sales=1)
        for plan in (p,p["without_freeze"]):
            d = plan["sale_options"]
            self.assertNotIn("two",d)
            self.assertNotIn("extra_chance",d)
            self.assertEqual(d["chosen"],"one")
            self.assertAlmostEqual(plan["probability"],1-(1-28/2068)**5)
            self.assertEqual(d["one"]["sell_both"],0)

    def test_can_sell_both_for_current_offer_but_lock_if_next_income_covers_it(self):
        p = self.plan(budget=0,offers=["魔王"],caps=0)
        self.assertEqual(p["best_first"],"卖蓝毒和温蒂再买魔王")
        self.assertEqual(p["sale_options"]["two"]["sell_both"],1)
        later = self.plan(budget=0,offers=["魔王"],caps=0,steps=[dict(round_no=9,income=4)])
        self.assertEqual(later["best_first"],"锁店")
        self.assertEqual(later["sale_options"]["two"]["keep_both"],1)
        self.assertEqual(later["without_freeze"]["sale_options"]["two"]["sell_both"],1)

    def test_equal_probability_and_same_number_of_sales_keep_higher_quote(self):
        for names in (["蓝毒","温蒂"],["温蒂","蓝毒"]):
            p = self.plan(budget=0,caps=1,steps=[dict(round_no=9,income=4)],spares=[dict(name=n) for n in names])
            self.assertEqual(p["best_first"],"卖蓝毒再手刷")
            self.assertAlmostEqual(p["probability"],.242746148164311)

    def test_already_affordable_keeps_both(self):
        d = self.plan(offers=["真理"])["sale_options"]
        self.assertEqual(d["two"]["action"],"买真理")
        self.assertEqual(d["two"]["expected_sold"],0)
        self.assertEqual(d["two"]["keep_both"],1)

    def test_quotes_use_actual_sale_turn_even_after_lock(self):
        p = self.plan(budget=0,caps=0,offers=["魔王"],spares=[
            dict(name="宴",elite=True,prices=[2,6]),dict(name="海沫",prices=[1,4])])
        self.assertEqual(p["best_first"],"锁店")
        row = p["sale_options"]["path"][1]
        self.assertEqual((row["action"],row["proceeds"]),("卖海沫再买魔王",4))

    def test_buy_one_then_draw_other_deducts_only_the_purchase(self):
        p = self.plan(budget=0,offers=["魔王"],empty_slots=1,routes=[["魔王","真理"]],purchase_limit=2,
                      steps=[dict(round_no=9,income=4)])
        self.assertEqual(p["best_first"],"卖蓝毒和温蒂再买魔王")
        self.assertAlmostEqual(p["probability"],1-(1-28/2069)**20)
        self.assertEqual(p["sale_options"]["path"][1]["held"],["魔王"])

    def test_only_visible_positive_shares_add_to_later_denominators(self):
        p = self.plan(level=2,taken={"蓝毒":30,"温蒂":3},routes=[["真理"]],spares=[
            dict(name="蓝毒",elite=True),dict(name="温蒂",elite=True)])
        self.assertEqual([c["returned"] for c in p["spares"]],[1,3])
        self.assertEqual([c["visible_added"] for c in p["spares"]],[1,0])

    def test_sale_funded_rolls_do_not_disappear_if_caps_omitted(self):
        p = self.plan(budget=0,deadline=8,steps=[],caps=None)
        self.assertGreater(p["probability"],0)
        self.assertEqual(self.plan(budget=0,deadline=8,steps=[],caps=0)["probability"],0)

    def test_no_stock_does_not_suggest_a_pointless_sale(self):
        p = self.plan(taken={"真理":28,"魔王":10})
        self.assertEqual(p["best_first"],"无法按时补齐")
        self.assertEqual(p["sale_options"]["path"],[])
        self.assertEqual(p["sale_options"]["two"]["keep_both"],1)

    def test_reject_duplicates_unknown_occupancy_and_incompatible_requests(self):
        c = dict(name="蓝毒")
        for change in [dict(spares=[c,c]),dict(spares=[c]),dict(spares=[c,dict(name="真理")]),dict(spare=c),
                       dict(max_sales=True),dict(max_sales=0),dict(max_sales=3),dict(spares=None,max_sales=1),
                       dict(spares=[c,dict(name="宴")]),dict(taken={"蓝毒":0}),dict(taken={"温蒂":0}),
                       dict(on_gain=True),dict(played=[]),dict(promotion={}),dict(merge_now={}),dict(compare_pair=True)]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.plan(**change)

    def test_named_quote_and_new_form_preserve_other_holders(self):
        import json
        turns = [self.question,"蓝毒卖价改成2块。","别人拿了3份温蒂。","温蒂改成精锐，能卖6块。"]
        c = ctx.anchors("至少留一张。",turns)
        raw = dict(ban_code="GCSF",budget=1,round_no=8,deadline=9,level=6,routes=[["魔王"],["真理"]])
        args = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(args["max_sales"],1)
        self.assertEqual(args["taken"],{"温蒂":6,"蓝毒":1})
        self.assertEqual([s["sell_price"] for s in args["spares"]],[2,6])
        self.assertEqual(args["budget"],1)

    def test_never_turn_a_protected_name_into_an_either_card_choice(self):
        for clause in ("蓝毒不能动","留住蓝毒","只许卖温蒂","蓝毒不卖"):
            c = ctx.anchors(clause,[self.question])
            self.assertEqual(c["保护闲牌"],"蓝毒")
            self.assertEqual(c["闲牌"]["name"],"温蒂")
            self.assertEqual(c["卖前条件"]["taken"],{"温蒂":1,"蓝毒":1})
            self.assertNotIn("两张闲牌",c)
            self.assertIn("保留蓝毒",ctx.guide(c))
        self.assertNotIn("保护闲牌",ctx.anchors("两张都可以卖。",[self.question,"留住蓝毒。"]))

    def test_informal_limits_and_confirmed_sales_do_not_enable_both(self):
        for phrase in ("只卖一张","至少得留一个","最多只卖一个","不要全卖","两张不能都卖","只能卖掉其中一张"):
            self.assertEqual(ctx.anchors(phrase,[self.question])["max_sales"],1)
            self.assertEqual(ctx.anchors(self.base+phrase)["max_sales"],1)
        for phrase in ("卖掉温蒂了。","我已经卖了蓝毒。","卖价改成2块。","刚买了魔王。","都不卖。"):
            self.assertNotIn("两张闲牌",ctx.anchors(phrase,[self.question]))

    def test_report_does_not_use_a_trial_with_different_permissions(self):
        from stronghold.report_components import build_components
        c = ctx.anchors(self.question)
        p,other = self.plan(),self.plan(max_sales=1)
        key = "plan_round_hunt"
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertFalse(ctx._finish_matches(c,other))
        self.assertEqual(ctx.finish_note([(key,p),(key,other)],c),ctx.finish_note([(key,p)],c))
        panels = build_components(key,ctx.report_plan(c,p))
        self.assertIn("8.43个百分点",panels[0]["note"])
        self.assertIn("同出",panels[1]["note"])
        self.assertIn("最终卖掉了谁",panels[-1]["title"])
        self.assertTrue(all(t["title"].startswith("对照") for t in build_components(key,ctx.report_plan(c,other))))


class ClearOfferTest(TestCase):
    question = ("联合终极GCSF第8轮六本，普通清零，手里2块，下轮只给6块，本轮最多手刷1次，下轮最多手刷1次。"
                "没免刷，可以锁。满排有魔王和灰喉，其余无关，满池。下轮结束前要买齐魔王和真理。"
                "手牌空位够，没持有灰喉，这张能花2块买、卖回1块，只许现在动这张一次，不计合成和额外效果。"
                "为锁店多补一格，要不要先买走旁边这张？留在手里还是马上卖掉，和不动它相比差多少？")

    @staticmethod
    def plan(**overrides):
        from stronghold.round_hunt import plan_round_hunt
        raw = dict(round_no=8,deadline=9,level=6,budget=2,ban_code="GCSF",caps=[1,1],
                   steps=[dict(round_no=9,income=6)],routes=[["魔王","真理"]],offers=["魔王","灰喉"],
                   clear_offer=dict(name="灰喉",hand_space=3))
        return plan_round_hunt(**{**raw,**overrides})

    def test_probability_counts_refill_before_buying_the_locked_anchor(self):
        p = self.plan()
        d = p["clear_decision"]
        self.assertEqual(d["best"],"keep")
        self.assertEqual(d["no_lock_best"],"direct")
        self.assertEqual(d["keep"]["best_first"],"锁店")
        self.assertEqual(d["keep"]["opening"]["actions"],[dict(action="锁店",keep=["魔王"],refill=1)])
        self.assertAlmostEqual(d["direct"]["probability"],1-(1-28/2069)**5)
        self.assertAlmostEqual(d["keep"]["probability"],1-(1-28/2069)*(1-28/2068)**5)
        self.assertAlmostEqual(d["resell"]["probability"],1-(1-28/2070)*(1-28/2069)**5)
        self.assertEqual(p["budget"],2)
        self.assertEqual(p["taken"],{})
        self.assertNotIn("dry_route",p)

    def test_cannot_float_the_full_price_with_prospective_resale(self):
        d = self.plan(budget=1)["clear_decision"]
        self.assertEqual(d["best"],"direct")
        for k in ("keep","resell"):
            self.assertFalse(d[k]["feasible"])
            self.assertIn("差1块",d[k]["reason"])
            self.assertNotIn("probability",d[k])

    def test_two_free_spaces_make_immediate_return_better(self):
        d = self.plan(clear_offer=dict(name="灰喉",hand_space=2))["clear_decision"]
        self.assertEqual(d["best"],"resell")
        self.assertFalse(d["keep"]["feasible"])
        self.assertEqual(d["resell"]["hand_space"],2)
        self.assertEqual(d["resell"]["left"],1)
        self.assertEqual(d["resell"]["total"],2070)

    def test_money_floor_applies_after_the_return(self):
        d = self.plan(steps=[dict(round_no=8,reserve=1),dict(round_no=9,income=6)])["clear_decision"]
        self.assertEqual(d["best"],"resell")
        self.assertFalse(d["keep"]["feasible"])
        self.assertTrue(d["direct"]["feasible"])

    def test_blocked_hand_has_no_made_up_success_or_action(self):
        for room in (0,1):
            p = self.plan(clear_offer=dict(name="灰喉",hand_space=room))
            self.assertIsNone(p["clear_decision"]["best"])
            self.assertFalse(p["feasible"])
            self.assertNotIn("probability",p)
            self.assertFalse(p["first"])

    def test_removes_one_displayed_copy_without_mutating_the_row(self):
        before = ["灰喉","魔王","灰喉"]
        taken = {"灰喉":23}
        p = self.plan(offers=before,taken=taken,empty_slots=1)
        self.assertEqual(before,["灰喉","魔王","灰喉"])
        self.assertEqual(taken,{"灰喉":23})
        d = p["clear_decision"]
        for k in ("keep","resell"):
            self.assertEqual(d[k]["offers"],["魔王","灰喉"])
            self.assertEqual(d[k]["empty_slots"],2)
        self.assertEqual(d["keep"]["total"]+1,d["resell"]["total"])

    def test_already_empty_stock_never_grows_on_buy_and_return(self):
        for stock in (24,26):
            d = self.plan(taken={"灰喉":stock})["clear_decision"]
            self.assertEqual({d[k]["total"] for k in ("direct","keep","resell")},{2046})
            self.assertEqual(d["keep"]["occupied"],stock+1)
            self.assertEqual(d["resell"]["occupied"],stock)

    def test_original_target_should_sometimes_be_bought_directly(self):
        d = self.plan(offers=["真理","灰喉"])["clear_decision"]
        self.assertEqual(d["best"],"direct")
        self.assertEqual(d["direct"]["best_first"],"买真理")
        self.assertEqual(d["advantage"],0.)
        self.assertEqual(self.plan(allow_freeze=False)["probability"],self.plan()["clear_decision"]["direct"]["no_lock"])

    def test_fixed_and_variable_prices_must_be_separate(self):
        d = self.plan(offers=["魔王","温蒂"],budget=3,clear_offer=dict(name="温蒂",hand_space=3))
        self.assertEqual(d["clear_offer"]["sell_price"],3)
        self.assertEqual(d["clear_decision"]["resell"]["left"],3)
        with self.assertRaises(ValueError):
            self.plan(offers=["宴"],clear_offer=dict(name="宴",hand_space=3))
        d = self.plan(offers=["宴"],budget=3,clear_offer=dict(name="宴",hand_space=3,sell_price=2))
        self.assertEqual(d["clear_decision"]["resell"]["left"],2)

    def test_route_limits_and_free_spaces_use_the_stricter_cap(self):
        d = self.plan(routes=[["魔王"],["真理","幽灵鲨"]],purchase_limit=3,
                      clear_offer=dict(name="灰喉",hand_space=2))["clear_decision"]
        self.assertEqual(d["direct"]["purchase_limit"],2)
        self.assertEqual(d["keep"]["purchase_limit"],1)

    def test_reject_other_transactions_hidden_targets_and_malformed_numbers(self):
        invalid = [dict(offers=["魔王"]),dict(routes=[["魔王"],["灰喉"]]),dict(on_gain=True),
                   dict(spare=dict(name="温蒂")),dict(played=[]),dict(compare_pair=True),dict(deadline=8,steps=[]),
                   dict(steps=[dict(round_no=8,due=1)]),dict(steps=[dict(round_no=8,late=1)]),dict(empty_slots=4)]
        for params in (dict(hand_space=True),dict(hand_space=-1),dict(hand_space=11),dict(sell_price=False),
                       dict(buy_price=None),dict(buy_price=-1),dict(elite=True),dict(sell_price=201)):
            invalid.append(dict(clear_offer=dict({"name":"灰喉","hand_space":2},**params)))
        for bad in invalid:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.plan(**bad)

    def test_same_row_when_money_or_hand_capacity_changes(self):
        import json
        c = ctx.anchors("本轮至少留1块。",[self.question,"手牌只剩两格。","手里改成4块。","其他人已拿了3份灰喉。"])
        self.assertEqual(c["腾格"]["hand_space"],2)
        self.assertIn("clear_offer=",ctx.guide(c))
        bare = dict(level=6,budget=4,round_no=8,deadline=9,routes=[["魔王","真理"]])
        args = json.loads(ctx.with_constraints(json.dumps(bare),c))
        self.assertEqual(args["taken"],{"灰喉":3})
        self.assertEqual(args["offers"],["魔王","灰喉"])
        self.assertEqual(args["steps"],[dict(round_no=8,reserve=1),dict(round_no=9,income=6)])
        self.assertEqual(args["clear_offer"]["buy_price"],2)
        self.assertNotIn("clear_offer",json.loads(ctx.with_constraints(json.dumps(dict(bare,budget=2)),c)))

    def test_no_inheritance_for_ambiguous_or_executed_trade(self):
        for changed in ("买了灰喉。","刚刷了。","我已经卖了。","温蒂卖价改成3块。","改追蓝毒。","换局了。","空格不确定。"):
            self.assertNotIn("腾格",ctx.anchors(changed,[self.question]))
        for old,new in [("没持有灰喉","已持有灰喉"),("手牌空位够","手牌挺多"),("不计合成和额外效果","会合成"),
                        ("满排有魔王和灰喉","满排有真理和魔王"),("满排有魔王和灰喉","这排有魔王和灰喉")]:
            self.assertNotIn("腾格",ctx.anchors(self.question.replace(old,new)))

    def test_omitted_quotes_only_match_the_real_ordinary_prices(self):
        q = self.question.replace("这张能花2块买、卖回1块，","")
        c = ctx.anchors(q)
        self.assertTrue(ctx._finish_matches(c,self.plan()))
        for k in ("buy_price","sell_price"):
            other = self.plan(clear_offer=dict(name="灰喉",hand_space=3,**{k:0}))
            self.assertFalse(ctx._finish_matches(c,other))

    def test_gain_from_a_sale_cannot_be_used_for_an_earlier_payment(self):
        with self.assertRaises(ValueError):
            self.plan(budget=1,steps=[dict(round_no=8,due=2,late=6)],clear_offer=dict(name="灰喉",hand_space=2,buy_price=0))
        p = self.plan(budget=2,steps=[dict(round_no=9,due=8,income=1,late=9)])
        self.assertFalse(p["feasible"])
        self.assertFalse(p["first"])

    def test_report_keeps_the_small_difference_and_labels_other_trials(self):
        from stronghold.report_components import build_components
        c = ctx.anchors(self.question)
        p,other = self.plan(),self.plan(clear_offer=dict(name="灰喉",hand_space=2))
        key = "plan_round_hunt"
        self.assertTrue(ctx._finish_matches(c,p))
        self.assertFalse(ctx._finish_matches(c,other))
        self.assertEqual(ctx.finish_note([(key,p),(key,other)],c),ctx.finish_note([(key,p)],c))
        panels = build_components(key,ctx.report_plan(c,p))
        self.assertIn("0.003667个百分点",panels[0]["note"])
        self.assertEqual(panels[0]["rows"][1][2],"7.8531%")
        self.assertEqual(panels[0]["rows"][2][2],"7.8494%")
        self.assertTrue(all(t["title"].startswith("对照") for t in build_components(key,ctx.report_plan(c,other))))


class TwoOffersTest(TestCase):
    question = ("联合终极GCSF第8轮六本，普通清零，手里3块，下轮给5块，两轮各最多手刷0次，没免刷，可以锁。"
                "满排有魔王、灰喉和温蒂，其他无关，满池。下轮结束前要买齐魔王和真理。"
                "手牌只剩3格，灰喉和温蒂都没持有。灰喉买2块卖1块，温蒂买3块卖3块。"
                "不计合成和额外效果。只许现在动旁边这两张，每张能留手或马上卖回。"
                "要腾几格，先买哪张，再锁还是刷？比只动一张多多少机会？")

    @staticmethod
    def plan(room=3,maximum=2,cards=None,**overrides):
        from stronghold.round_hunt import plan_round_hunt
        if cards is None:
            cards = [dict(name="灰喉"),dict(name="温蒂")]
        raw = dict(round_no=8,deadline=9,level=6,budget=3,ban_code="GCSF",caps=0,
                   steps=[dict(round_no=9,income=5)],routes=[["魔王","真理"]],offers=["魔王","灰喉","温蒂"],
                   clear_offers=dict(cards=cards,hand_space=room,max_clear=maximum))
        return plan_round_hunt(**{**raw,**overrides})

    def test_both_slots_are_refilled_from_the_post_trade_pool(self):
        p = self.plan()
        d = p["clear_choices"]
        self.assertEqual(d["best"],2)
        self.assertAlmostEqual(d["one"]["probability"],28/2069)
        self.assertAlmostEqual(p["probability"],1-(1-28/2069)**2)
        self.assertAlmostEqual(d["advantage"],p["probability"]-28/2069)
        best = d["exact"][2]
        self.assertEqual(best["offers"],["魔王"])
        self.assertEqual(best["occupied"],{"灰喉":1,"温蒂":0})
        self.assertEqual(best["opening"]["actions"],[dict(action="锁店",keep=["魔王"],refill=2)])

    def test_return_the_more_expensive_card_before_the_cheaper_purchase(self):
        d = self.plan()["clear_choices"]["exact"][2]
        self.assertEqual([(s["name"],s["before"],s["paid"],s["refund"],s["left"]) for s in d["steps"]],
                         [("温蒂",3,3,3,3),("灰喉",3,2,0,1)])
        self.assertFalse(d["reversible"])
        self.assertEqual(d["reverse_reason"],"买温蒂还差2块")
        self.assertEqual(d["best_first"],"锁店")

    def test_space_for_two_targets_forces_both_refunds(self):
        r = self.plan(room=2)["clear_choices"]["exact"][2]
        self.assertTrue(all(not s["keep"] for s in r["steps"]))
        self.assertEqual((r["left"],r["hand_space"],r["total"]),(2,2,2070))
        self.assertAlmostEqual(r["probability"],1-(1-28/2070)**2)
        self.assertEqual(r["reverse_reason"],"买温蒂还差1块")

    def test_show_minimum_over_both_orders_not_the_first_failure(self):
        d = self.plan(budget=2)["clear_choices"]
        self.assertEqual(d["best"],1)
        blocked = d["exact"][2]
        self.assertFalse(blocked["feasible"])
        self.assertEqual(blocked["shortfall"],1)
        self.assertEqual(blocked["minimum_budget"],3)
        self.assertEqual(blocked["reason"],"至少还差1块")
        self.assertEqual(d["one"],d["two"])

    def test_reserve_and_first_payment_bind_at_different_steps(self):
        for reserve,needed in [(1,3),(2,3),(3,4),(5,6)]:
            terms = [dict(round_no=8,reserve=reserve),dict(round_no=9,income=5)]
            d = self.plan(steps=terms,budget=needed-1)["clear_choices"]["exact"][2]
            self.assertEqual(d["minimum_budget"],needed)
            self.assertTrue(self.plan(steps=terms,budget=needed)["clear_choices"]["exact"][2]["feasible"])

    def test_sell_first_branch_can_create_a_valid_budget(self):
        cards = [dict(name="灰喉",buy_price=1,sell_price=4),dict(name="温蒂")]
        p = self.plan(budget=1,cards=cards,steps=[dict(round_no=8,reserve=3),dict(round_no=9,income=5)])
        self.assertFalse(p["clear_choices"]["direct"]["feasible"])
        self.assertTrue(p["clear_choices"]["two"]["feasible"])
        self.assertEqual(p["clear_choices"]["exact"][2]["steps"][0]["left"],4)

    def test_limit_one_is_not_an_instruction_to_make_a_purchase(self):
        p = self.plan(maximum=1)
        self.assertEqual(p["clear_choices"]["best"],1)
        self.assertNotIn("two",p["clear_choices"])
        self.assertNotIn("advantage",p["clear_choices"])
        self.assertEqual(self.plan(maximum=1,budget=5)["clear_choices"]["best"],0)

    def test_controls_use_their_own_checkout_and_target_action(self):
        d = self.plan()["clear_choices"]
        alt = self.plan(allow_freeze=False)["clear_choices"]
        self.assertEqual(d["without_freeze"]["action"],alt["two"]["action"])
        self.assertEqual(d["without_freeze"]["probability"],alt["two"]["probability"])
        self.assertNotIn("without_freeze",alt)
        self.assertNotEqual(d["two"]["action"],d["without_freeze"]["action"])

    def test_reverse_input_order_does_not_change_the_only_legal_sequence(self):
        cards = [dict(name="温蒂"),dict(name="灰喉")]
        p = self.plan(cards=cards)
        self.assertEqual(p["clear_choices"]["two"],self.plan()["clear_choices"]["two"])
        self.assertEqual(cards,[dict(name="温蒂"),dict(name="灰喉")])
        self.assertTrue(ctx._finish_matches(ctx.anchors(self.question),p))

    def test_two_identical_cards_need_two_slots_and_leave_existing_ownership_alone(self):
        cards = [dict(name="灰喉")]*2
        with self.assertRaises(ValueError):
            self.plan(cards=cards)
        with self.assertRaises(ValueError):
            self.plan(cards=[cards[0],dict(name="灰喉",buy_price=0)],offers=["魔王","灰喉","灰喉"])
        before = ["灰喉","魔王","灰喉","灰喉"]
        taken = {"灰喉":25}
        p = self.plan(cards=cards,offers=before,budget=4,room=4,taken=taken)
        r = p["clear_choices"]["exact"][2]
        self.assertEqual(r["offers"],["魔王","灰喉"])
        self.assertEqual(r["total"],2046)
        self.assertEqual(r["empty_slots"],2)
        self.assertEqual(len(before),4)
        self.assertEqual(taken,{"灰喉":25})

    def test_no_available_hand_and_unaffordable_goals_stay_distinct(self):
        for space in (0,1):
            p = self.plan(room=space)
            self.assertFalse(p["feasible"])
            self.assertNotIn("probability",p)
            self.assertIsNone(p["clear_choices"]["best"])
        p = self.plan(steps=[dict(round_no=9,income=0)])
        self.assertTrue(p["feasible"])
        self.assertEqual(p["probability"],0.)
        self.assertEqual(p["best_first"],"不动")

    def test_visible_targets_and_real_holes_are_preserved(self):
        p = self.plan(empty_slots=1)
        d = p["clear_choices"]["exact"][2]
        self.assertEqual(d["empty_slots"],3)
        self.assertEqual(p["offers"],["魔王","灰喉","温蒂"])
        self.assertAlmostEqual(d["probability"],1-(1-28/2069)**3)
        self.assertEqual(self.plan(budget=5,offers=["真理","魔王","灰喉","温蒂"])["best_first"],"不动")

    def test_missing_prices_extra_effects_and_conflicting_requests_are_rejected(self):
        for bad in [dict(cards=[]),dict(cards=[dict(name="灰喉")]),dict(cards=["灰喉","温蒂"]),
                    dict(cards=[dict(name="灰喉"),dict(name="魔王")]),dict(offers=["灰喉","温蒂"],routes=[["温蒂"]]),
                    dict(cards=[dict(name="宴"),dict(name="灰喉")],offers=["宴","灰喉"]),
                    dict(on_gain=True),dict(maximum=True),dict(room=11),dict(clear_offer=dict(name="灰喉",hand_space=3)),
                    dict(spare=dict(name="蓝毒")),dict(played=[]),dict(compare_pair=True),dict(steps=[dict(round_no=8,spend=1)])]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.plan(**bad)

    def test_two_prices_are_not_interchangeable_in_followups(self):
        import json
        c = ctx.anchors("温蒂卖价改为2块。",[self.question,"手牌只剩两格。","灰喉的买价改成1块。"])
        raw = dict(level=6,budget=3,round_no=8,deadline=9,routes=[["魔王","真理"]])
        params = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(params["clear_offers"]["hand_space"],2)
        self.assertEqual(params["clear_offers"]["cards"],[dict(name="灰喉",buy_price=1,sell_price=1),
                                                         dict(name="温蒂",buy_price=3,sell_price=2)])
        self.assertIn("clear_offers=",ctx.guide(c))
        self.assertNotIn("clear_offers",json.loads(ctx.with_constraints(json.dumps(dict(raw,budget=2)),c)))
        self.assertNotIn("clear_offers",json.loads(ctx.with_constraints(json.dumps(dict(raw,clear_offer={})),c)))

    def test_limits_are_distinct_from_the_comparison_baseline(self):
        q = self.question.replace("比只动一张","比最多动一张")
        self.assertEqual(ctx.anchors(q)["两张腾格"]["max_clear"],2)
        for limit in ("这轮最多动一张","只许买其中一张","只能腾一个空位"):
            self.assertEqual(ctx.anchors(limit,[q])["两张腾格"]["max_clear"],1)
            self.assertTrue(ctx.refers_to_plan(limit,[q]))
            self.assertEqual(ctx.anchors("两张都可以动。",[q,limit])["两张腾格"]["max_clear"],2)

    def test_ambiguous_quotes_protected_names_and_actual_purchases_stop_inheritance(self):
        for phrase in ("灰喉不能卖。","只能卖一张。","买完了。","改成两张蓝毒。","买价改成0块。","手牌满了。","升本了。"):
            self.assertNotIn("两张腾格",ctx.anchors(phrase,[self.question]))
        for bad in ("灰喉买2卖1","灰喉2买1卖，灰喉3买3卖","灰喉买2卖1，温蒂买3","灰喉买2卖1，温蒂不许卖"):
            self.assertNotIn("两张腾格",ctx.anchors(self.question.replace("灰喉买2块卖1块，温蒂买3块卖3块",bad)))

    def test_same_turn_can_use_ordinary_or_short_quotes(self):
        for wording in ("","灰喉2买1卖，温蒂3买3卖。","温蒂买3卖3，灰喉买2卖1。"):
            c = ctx.anchors(self.question.replace("灰喉买2块卖1块，温蒂买3块卖3块。",wording))
            self.assertIn("两张腾格",c)
            self.assertTrue(ctx._finish_matches(c,self.plan()))
            self.assertFalse(ctx._finish_matches(c,self.plan(cards=[dict(name="灰喉",buy_price=1),dict(name="温蒂")])))

    def test_report_shows_the_real_payments_and_never_uses_a_cheaper_trial(self):
        from stronghold.report_components import build_components
        c = ctx.anchors(self.question)
        p,other = self.plan(),self.plan(room=2)
        key = "plan_round_hunt"
        self.assertEqual(ctx.finish_note([(key,p),(key,other)],c),ctx.finish_note([(key,p)],c))
        tables = build_components(key,ctx.report_plan(c,p))
        self.assertIn("腾几格",tables[0]["title"])
        self.assertIn("买温蒂还差2块",tables[0]["note"])
        self.assertEqual(tables[1]["rows"],[["温蒂","3","3","3","3"],["灰喉","3","2","留手","1"]])
        self.assertTrue(all(row["title"].startswith("对照") for row in build_components(key,ctx.report_plan(c,other))))


class TimingTest(TestCase):
    question = ("联合终极GCSF第8轮六本，普通清零，手头5块，下轮发3块，本轮有1次免刷。"
                "本轮最多手刷2次，下轮最多手刷1次，可以锁店。满排只有真理是目标，满池。"
                "真理和魔王、灰喉和蓝毒，任一整组都行，最多买两人，不升本，不计其他效果。"
                "如果先保本轮和先保下轮末，各该怎么开头？")

    def setUp(self):
        from stronghold.round_hunt import plan_round_hunt
        self.base = dict(level=6,ban_code="GCSF",budget=5,round_no=8,deadline=9,
                         routes=[["真理","魔王"],["蓝毒","灰喉"]])
        self.args = dict(self.base,offers=["真理"],caps=[2,1],purchase_limit=2,initial_free=1,
                         steps=[dict(round_no=9,income=3)],on_gain=False,compare_timing=8)
        self.hunt = plan_round_hunt

    def run_plan(self,**changes):
        return self.hunt(**{**self.args,**changes})

    def test_one_policy_per_pair_of_rates(self):
        p = self.run_plan()
        a,b = (p["timing"][key] for key in ("early","deadline"))
        self.assertEqual(a["opening"],["买真理","手刷"])
        self.assertEqual(b["opening"],["手刷"])
        self.assertAlmostEqual(a["by_checkpoint"],1-(1-10/2069)**5,places=13)
        self.assertAlmostEqual(b["probability"],.04001100669378489,places=13)
        self.assertEqual(p["best_first"],b["action"])
        self.assertEqual(p["probability"],b["probability"])
        self.assertAlmostEqual(p["timing"]["early_gain"],.019643536948067877)
        self.assertAlmostEqual(p["timing"]["final_cost"],.01607721978442379)

    def test_rescue_only_after_an_early_miss(self):
        line = self.run_plan()["timing"]["deadline"]
        self.assertGreater(line["rescue_if_missed"],line["later"])
        self.assertAlmostEqual(line["rescue_if_missed"]*(1-line["by_checkpoint"]),line["later"])
        self.assertAlmostEqual(line["by_checkpoint"]+line["later"]+line["miss"],1)

    def test_free_roll_and_empty_branch(self):
        t = self.run_plan()["timing"]
        self.assertTrue(t["deadline"]["next_shop"]["free_used"])
        self.assertEqual(t["early"]["next_shop"]["if_no_new"],["过轮"])
        self.assertEqual(t["deadline"]["next_shop"]["if_no_new"],["付费刷"])
        self.assertEqual(t["early"]["paid"],0)
        self.assertAlmostEqual(t["deadline"]["paid"],1.1382739546853398)

    def test_paid_replaces_one_voucher(self):
        old = self.run_plan()["timing"]
        new = self.run_plan(budget=6,initial_free=0)["timing"]
        for k in ("early","deadline"):
            self.assertEqual(old[k]["probability"],new[k]["probability"])
            self.assertAlmostEqual(old[k]["paid"]+1,new[k]["paid"])
            self.assertFalse(new[k]["next_shop"]["free_used"])

    def test_no_freeze_reoptimizes_both(self):
        old = self.run_plan()["without_freeze"]["timing"]
        new = self.run_plan(allow_freeze=False)
        self.assertNotIn("without_freeze",new)
        self.assertEqual(old,new["timing"])
        self.assertLess(new["probability"],self.run_plan()["probability"])

    def test_certain_has_no_conditional_denominator(self):
        p = self.run_plan(offers=["真理","魔王"])
        self.assertIsNone(p["timing"]["early"]["rescue_if_missed"])
        self.assertIn("无需补救",ctx.finish_note([("plan_round_hunt",p)],{}))

    def test_impossible_purchase_not_a_payment_shortfall(self):
        p = self.run_plan(purchase_limit=1)
        self.assertTrue(p["feasible"])
        self.assertEqual(p["timing"]["deadline"]["miss"],1.)
        self.assertEqual(p["timing"]["early"]["action"],"无可行组合")

    def test_necessary_payment_has_priority(self):
        p = self.run_plan(steps=[dict(round_no=8,due=6)])
        self.assertFalse(p["feasible"])
        self.assertEqual(p["shortfall"],1)
        self.assertNotIn("timing",p)

    def test_three_turns_split_and_sum(self):
        p = self.run_plan(compare_timing=9,deadline=10,caps=1)
        for k in ("early","deadline"):
            line = p["timing"][k]
            self.assertAlmostEqual(line["by_checkpoint"],line["by_round"]["8"]+line["by_round"]["9"])
            self.assertEqual(line["later"],line["by_round"]["10"])
            self.assertAlmostEqual(sum(line["by_round"].values()),line["probability"])

    def test_bad_cutoffs_and_conflicts(self):
        for cutoff in (True,7,9,10,"8",8.25):
            with self.assertRaises(ValueError):
                self.run_plan(compare_timing=cutoff)
        for key,value in (("compare_next",[]),("spend_confidence",.2),("route_scores",[]),
                          ("clear_offers",{}),("played",[]),("missed_rows",1),("promotion",{})):
            with self.assertRaises(ValueError):
                self.run_plan(**{key:value})

    def test_plan_uses_both_named_times_and_groups(self):
        import json
        c = ctx.anchors(self.question)
        self.assertIn("compare_timing=8",ctx.guide(c))
        args = json.loads(ctx.with_constraints(json.dumps(self.base),c))
        self.assertEqual(args["offers"],["真理"])
        self.assertEqual(args["caps"],[2,1])
        self.assertTrue(ctx._finish_matches(c,self.hunt(**args)))

    def test_plan_corrections_keep_other_fields(self):
        import json
        previous = [self.question,"本轮结束至少留1块。","下轮只发4块。","别人拿了3份魔王"]
        self.assertTrue(ctx.refers_to_plan("改成不锁店。",previous))
        c = ctx.anchors("改成不锁店。",previous)
        args = json.loads(ctx.with_constraints(json.dumps(self.base),c))
        self.assertEqual(args["taken"],{"魔王":3})
        self.assertFalse(args["allow_freeze"])
        self.assertEqual(args["steps"],[dict(round_no=8,reserve=1),dict(round_no=9,income=4)])
        self.assertTrue(ctx._finish_matches(c,self.hunt(**args)))

    def test_cannot_fill_from_another_counterfactual(self):
        c = ctx.anchors(self.question)
        for changes in (dict(compare_timing=None),dict(allow_freeze=False),dict(offers=[]),dict(taken={"真理":3}),
                        dict(purchase_prices={"魔王":2}),dict(caps=[2,0]),dict(initial_free=2),dict(budget=4)):
            self.assertFalse(ctx._finish_matches(c,self.run_plan(**changes)),changes)

    def test_no_assumption_on_unknown_update(self):
        for tail in ("已经买了真理。","新局手里5块。","满排只有角峰是目标。","改成另外一组。","先卖一张。"):
            self.assertNotIn("成组时点",ctx.anchors(tail,[self.question]))
        for s in ("优先第十十轮还是下轮","优先下轮和先保本轮","优先本轮或第16轮"):
            self.assertNotIn("成组时点",ctx.anchors(self.question.replace("先保本轮和先保下轮末",s)))

    def test_before_and_after_tables(self):
        from stronghold.report_components import build_components
        p = self.run_plan()
        first,second = build_components("plan_round_hunt",p)
        self.assertIn("买真理 → 免费刷",str(first["rows"]))
        self.assertIn("3.5721%",str(first["rows"]))
        self.assertIn("3.5875%",str(second["rows"]))
        self.assertIn("付费刷",second["note"])
        self.assertIn("1.9644个百分点",first["note"])

    def test_different_wording_and_dates(self):
        for words,turn in (("优先这轮还是下轮",8),("先保第九轮末和先保第十轮末",9)):
            c = ctx.anchors(self.question.replace("先保本轮和先保下轮末",words))
            self.assertEqual(c["成组时点"],turn)
            self.assertEqual(c["时点原排"]["deadline"],turn+1)


class PaidRollTest(TestCase):
    question = ("联合终极GCSF第8轮六本，普通清零，手头4块，下轮发3块，本轮有1次免刷。"
                "本轮最多手刷2次，下轮最多手刷2次，可以锁店。满排只有真理是目标，满池。"
                "真理和魔王、灰喉和蓝毒，任一整组都行，最多买两人，不升本，不计其他效果。"
                "到下轮末两轮合计最多付费刷1次，免刷不占。该现在用还是留到下轮？")

    def setUp(self):
        from stronghold.round_hunt import plan_round_hunt
        self.hunt = plan_round_hunt
        self.base = dict(level=6,ban_code="GCSF",budget=4,round_no=8,deadline=9,
                         routes=[["真理","魔王"],["蓝毒","灰喉"]])
        self.args = dict(self.base,offers=["真理"],caps=[2,2],purchase_limit=2,initial_free=1,
                         steps=[dict(round_no=9,income=3)],on_gain=False,paid_limit=1)

    def plan(self,**changes):
        return self.hunt(**{**self.args,**changes})

    def test_wait_for_free_observation(self):
        p = self.plan()
        t = p["paid_strategy"]
        self.assertEqual(t["flex"]["opening"],["免费刷"])
        self.assertAlmostEqual(t["now"]["probability"],.02805631690815091)
        self.assertAlmostEqual(t["later"]["probability"],.017414126427596217)
        self.assertAlmostEqual(t["none"]["probability"],.012731303354124538)
        self.assertAlmostEqual(p["probability"],.029333209451244634)
        self.assertAlmostEqual(t["flexible_gain"],.0012768925430937247)
        self.assertAlmostEqual(t["gain"],.016601906097120096)

    def test_breakdown_of_one_payment(self):
        x = self.plan()["paid_strategy"]["flex"]
        self.assertAlmostEqual(x["paid_now"]+x["paid_later"],x["paid"])
        self.assertAlmostEqual(x["paid"]+x["no_payment"],1)
        self.assertAlmostEqual(x["paid"],.9907311094674234)
        self.assertEqual(x["free"],1)

    def test_see_entire_row_before_paying(self):
        t = self.plan()["paid_strategy"]
        shop = t["next_shop"]
        self.assertEqual((shop["left"],shop["money"],shop["free"]),(1,4,0))
        rows = {tuple(b["seen"]):b for b in shop["branches"]}
        self.assertEqual(len(rows),16)
        self.assertEqual(rows[()]["opening"],["付费刷"])
        self.assertEqual(rows[("魔王",)]["opening"],["买魔王","过轮"])
        self.assertEqual(rows[("灰喉",)]["opening"],["买灰喉","付费刷"])
        self.assertAlmostEqual(sum(r["weight"] for r in rows.values()),1)
        self.assertAlmostEqual(sum(r["weight"]*r["probability"] for r in rows.values()),t["flex"]["probability"])

    def test_zero_paid_allows_voucher(self):
        x = self.plan(paid_limit=0)["paid_strategy"]
        self.assertEqual(x["flex"]["action"],"免费刷")
        self.assertEqual(x["flex"]["paid"],0)
        self.assertGreater(x["flex"]["probability"],self.plan(caps=0)["probability"])

    def test_no_manual_rolls_still_opens_a_shop(self):
        t = self.plan(caps=0,offers=["魔王"])["paid_strategy"]
        self.assertEqual(t["flex"]["opening"],["买魔王","过轮"])
        self.assertEqual(t["next_shop"]["round_no"],9)
        self.assertEqual(t["next_shop"]["left"],1)
        self.assertEqual(t["next_shop"]["free"],1)
        self.assertAlmostEqual(t["flex"]["probability"],1-(1-28/2069)**5)

    def test_shop_and_no_lock_separately(self):
        t = self.plan()["without_freeze"]["paid_strategy"]
        p = self.plan(allow_freeze=False)
        self.assertEqual(t,p["paid_strategy"])
        self.assertNotIn("without_freeze",p)
        self.assertLess(p["probability"],self.plan()["probability"])

    def test_traced_roll_and_purchase(self):
        r = self.plan(played=[dict(roll=["魔王"],used_free=True),dict(buy="魔王",left=0)])
        self.assertEqual(r["resume"]["total"],2069)
        self.assertEqual(r["resume"]["paid_left"],1)
        self.assertEqual(r["resume"]["rolls_left"],1)
        self.assertEqual(r["resume"]["can_roll_now"],0)
        self.assertEqual(r["paid_strategy"]["flex"]["opening"],["过轮"])
        self.assertAlmostEqual(r["probability"],1-(1-28/2069)**10)

    def test_already_paid_no_double_count(self):
        p = self.plan(played=[dict(roll=[],used_free=True),dict(roll=["蓝毒"],used_free=False,left=3)])
        t = p["paid_strategy"]
        self.assertEqual((t["used"],t["left"],p["resume"]["money"]),(1,0,3))
        self.assertEqual(t["flex"]["paid"],0)
        self.assertEqual(t["flex"]["no_payment"],1)
        self.assertEqual(t["flex"]["probability"],t["none"]["probability"])

    def test_paid_limit_does_not_replenish_next_turn(self):
        p = self.plan(played=[dict(roll=[]),dict(roll=["魔王"])],budget=6,steps=[dict(round_no=9,income=6)])
        self.assertEqual(p["paid_strategy"]["next_shop"]["left"],0)
        self.assertEqual(p["paid_strategy"]["flex"]["paid"],0)

    def test_bad_receipt_is_not_a_new_budget(self):
        for delta in (dict(played=[dict(roll=[],used_free=False)]),
                      dict(played=[dict(roll=[]),dict(roll=[]),dict(roll=[])],caps=3),
                      dict(played=[dict(roll=[]),dict(roll=[],left=4)]),
                      dict(played=[dict(roll=[])],caps=0)):
            with self.assertRaises(ValueError):
                self.plan(**delta)

    def test_three_rounds_different_payments(self):
        p = self.plan(deadline=10,caps=[1,2,2],paid_limit=2,
                      steps=[dict(round_no=9,income=3),dict(round_no=10,income=5)])
        t = p["paid_strategy"]
        self.assertEqual(t["later"]["paid_now"],0)
        self.assertEqual(t["now"]["paid_later"],0)
        self.assertGreater(t["flex"]["paid"],1)
        self.assertLessEqual(t["flex"]["paid"],2)
        self.assertAlmostEqual(t["flex"]["probability"],.114076139184439)

    def test_mandatory_costs_can_block_a_plan(self):
        p = self.plan(steps=[dict(round_no=8,due=5)])
        self.assertFalse(p["feasible"])
        self.assertEqual(p["shortfall"],1)
        self.assertNotIn("paid_strategy",p)

    def test_free_first_and_late_grant(self):
        p = self.plan(offers=["魔王"],paid_limit=0,initial_free=0,caps=[0,1],
                      steps=[dict(round_no=9,income=1,free=1)])
        t = p["paid_strategy"]
        self.assertEqual(t["next_shop"]["free"],1)
        self.assertEqual(t["next_shop"]["left"],0)
        self.assertGreater(t["flex"]["free"],.9)

    def test_already_satisfied_and_unavailable(self):
        t = self.plan(budget=5,offers=["真理","魔王"],played=[dict(buy="真理"),dict(buy="魔王")])
        self.assertEqual(t["probability"],1.)
        self.assertEqual(t["best_first"],"已成组")
        q = self.plan(purchase_limit=1)
        self.assertEqual(q["probability"],0.)
        self.assertEqual(q["best_first"],"无可行组合")

    def test_same_paid_limit_as_wallet_is_not_reserved(self):
        p = self.plan(budget=5,offers=["真理","魔王"],paid_limit=5)
        self.assertEqual(p["probability"],1)
        self.assertEqual(p["paid_strategy"]["flex"]["paid"],0)

    def test_invalid_input_and_conflicts(self):
        for limit in (True,False,-1,"1",1.5,201):
            with self.assertRaises(ValueError):
                self.plan(paid_limit=limit)
        for key,value in (("compare_next",[]),("compare_timing",8),("promotion",{}),("route_scores",[]),
                          ("spend_confidence",.5),("spares",[]),("merge_now",{}),("clear_offer",{})):
            with self.assertRaises(ValueError):
                self.plan(**{key:value})

    def test_reconstructed_empty_and_shown_rows(self):
        import json
        previous = [self.question,"刚免费刷了一次，没有目标。"]
        latest = "又付费刷了一次，这排只有蓝毒是目标。"
        c = ctx.anchors(latest,previous)
        self.assertTrue(ctx.refers_to_plan(latest,previous))
        self.assertIn("paid_limit=1",ctx.guide(c))
        args = json.loads(ctx.with_constraints(json.dumps(self.base),c))
        self.assertEqual(args["played"],[dict(roll=[],used_free=True),dict(roll=["蓝毒"],used_free=False)])
        self.assertEqual(args["offers"],["真理"])
        self.assertTrue(ctx._finish_matches(c,self.hunt(**args)))

    def test_disagreeing_conditions_not_substituted(self):
        c = ctx.anchors(self.question)
        self.assertTrue(ctx._finish_matches(c,self.plan()))
        for delta in (dict(paid_limit=None),dict(paid_limit=0),dict(caps=[1,2]),dict(played=[dict(roll=[])])):
            self.assertFalse(ctx._finish_matches(c,self.plan(**delta)))

    def test_unclear_or_non_total_limits(self):
        for phrase in ("每轮最多付费刷1次","两轮合计最多手刷1次","两轮合计最多付费刷1次，免刷也占",
                       "两轮合计最多付费刷1次，必须付费刷完","两轮合计最多付费刷2次或付费刷3次"):
            text = self.question.replace("到下轮末两轮合计最多付费刷1次",phrase)
            self.assertNotIn("付费总上限",ctx.anchors(text))
        for line in ("刚付费刷了一次。","假如免费刷后只有真理是目标。","已卖掉真理。","手里2块，新局。"):
            self.assertNotIn("付费总上限",ctx.anchors(line,[self.question]))

    def test_brief_report_and_completed_spend(self):
        from stronghold.report_components import build_components
        tables = build_components("plan_round_hunt",self.plan())
        self.assertIn("2.9333%",str(tables[0]["rows"]))
        self.assertIn("1.6602个百分点",tables[0]["note"])
        self.assertIn("买魔王 → 过轮",str(tables[1]["rows"]))
        self.assertEqual(sum(len(t["rows"]) for t in tables[1:-1]),16)
        no = build_components("plan_round_hunt",self.plan(paid_limit=0))
        self.assertEqual(len(no[0]["rows"]),1)


class PaidThresholdTest(TestCase):
    question = ("联合终极GCSF第8轮六本，普通清零，手头4块，下轮发3块，本轮有1次免刷。"
                "本轮最多手刷2次，下轮最多手刷2次，可以锁店。满排只有真理是目标，满池。"
                "真理和魔王、灰喉和蓝毒，任一整组都行，最多买两人，不升本，不计其他效果。"
                "到下轮末至少有3%机会成组，两轮合计最少要允许付费刷几次，免刷不占？"
                "少一次够不够？如果放开付费次数也不够，最多多少？")

    def setUp(self):
        from stronghold.round_hunt import plan_round_hunt
        self.hunt = plan_round_hunt
        self.base = dict(level=6,ban_code="GCSF",budget=4,round_no=8,deadline=9,
                         routes=[["真理","魔王"],["蓝毒","灰喉"]])
        self.args = dict(self.base,offers=["真理"],caps=[2,2],purchase_limit=2,initial_free=1,
                         steps=[dict(round_no=9,income=3)],on_gain=False,paid_confidence=.03)

    def plan(self,**changes):
        return self.hunt(**{**self.args,**changes})

    def test_at_least_two_allowed_even_though_average_is_lower(self):
        r = self.plan()
        t = r["paid_requirement"]
        self.assertTrue(t["reachable"])
        self.assertEqual((t["minimum"],t["minimum_total"],t["used"]),(2,2,0))
        self.assertAlmostEqual(t["at_limit"]["paid"],1.1196391285843437)
        self.assertAlmostEqual(t["zero"]["probability"],.012731303354124538)
        self.assertAlmostEqual(t["one_less"]["probability"],.029333209451244634)
        self.assertAlmostEqual(t["at_limit"]["probability"],.03662183693808927)
        self.assertEqual(t["at_limit"]["probability"],r["probability"])
        self.assertEqual(t["at_limit"]["action"],"免费刷")

    def test_one_suffices_without_changing_the_maximum(self):
        t = self.plan(paid_confidence=.02)["paid_requirement"]
        self.assertEqual(t["minimum"],1)
        self.assertEqual(t["zero"],t["one_less"])
        self.assertLess(t["at_limit"]["probability"],t["unlimited"]["probability"])

    def test_zero_is_valid_and_has_no_smaller_option(self):
        p = self.plan(paid_confidence=.01)
        t = p["paid_requirement"]
        self.assertEqual(t["minimum"],0)
        self.assertNotIn("one_less",t)
        self.assertEqual(t["at_limit"],t["zero"])
        self.assertEqual(t["next_shop"]["left"],0)
        self.assertEqual(p["without_freeze"]["paid_requirement"]["minimum"],1)

    def test_impossible_even_when_total_is_unlimited(self):
        r = self.plan(paid_confidence=.05)
        t = r["paid_requirement"]
        self.assertTrue(r["feasible"])
        self.assertFalse(t["reachable"])
        self.assertIsNone(t["minimum"])
        self.assertIsNone(t["minimum_total"])
        self.assertNotIn("at_limit",t)
        self.assertNotIn("one_less",t)
        self.assertEqual(r["probability"],t["unlimited"]["probability"])

    def test_one_ulp_above_is_not_the_same_goal(self):
        from math import nextafter
        for n in range(3):
            val = self.plan(paid_confidence=None,paid_limit=n)["probability"]
            self.assertEqual(self.plan(paid_confidence=val)["paid_requirement"]["minimum"],n)
            above = self.plan(paid_confidence=nextafter(val,1.))["paid_requirement"]
            self.assertEqual(above["minimum"],n+1 if n<2 else None)

    def test_unlimited_does_not_override_cash_and_caps(self):
        r = self.plan(caps=0)
        self.assertEqual(r["paid_requirement"]["unlimited"]["probability"],0.)
        self.assertFalse(r["paid_requirement"]["reachable"])
        q = self.plan(budget=0,initial_free=0,steps=[dict(round_no=9,income=0)])
        self.assertEqual(q["paid_requirement"]["unlimited"]["probability"],0.)

    def test_lock_is_a_real_counterfactual(self):
        without = self.plan()["without_freeze"]["paid_requirement"]
        self.assertEqual(without,self.plan(allow_freeze=False)["paid_requirement"])
        self.assertFalse(without["reachable"])
        self.assertAlmostEqual(without["unlimited"]["probability"],.024254,places=5)

    def test_remaining_after_free_reveal(self):
        r = self.plan(played=[dict(roll=["魔王"],used_free=True)])
        t = r["paid_requirement"]
        self.assertEqual((t["minimum"],t["minimum_total"],t["used"]),(0,0,0))
        self.assertEqual(t["at_limit"]["opening"],["买魔王","过轮"])
        self.assertAlmostEqual(t["at_limit"]["probability"],1-(1-28/2069)**5)

    def test_already_paid_is_not_reset(self):
        r = self.plan(played=[dict(roll=[],used_free=True),dict(roll=["蓝毒"],used_free=False,left=3)],
                      paid_confidence=.1)
        t = r["paid_requirement"]
        self.assertEqual((t["minimum"],t["minimum_total"],t["used"]),(1,2,1))
        self.assertEqual(r["resume"]["paid_left"],1)
        self.assertEqual(r["resume"]["money"],3)
        self.assertEqual(r["resume"]["can_roll_now"],0)
        self.assertAlmostEqual(t["one_less"]["probability"],1-(1-24/2069)**5)

    def test_cash_shortfall_is_not_a_failed_odds_target(self):
        p = self.plan(steps=[dict(round_no=8,due=5)])
        self.assertFalse(p["feasible"])
        self.assertEqual(p["shortfall"],1)
        self.assertNotIn("paid_requirement",p)

    def test_already_purchased_and_empty_pool(self):
        r = self.plan(budget=5,offers=["真理","魔王"],played=[dict(buy="真理"),dict(buy="魔王")],paid_confidence=1)
        self.assertEqual((r["best_first"],r["paid_requirement"]["minimum"]),("已成组",0))
        t = self.plan(purchase_limit=1)["paid_requirement"]
        self.assertFalse(t["reachable"])
        self.assertEqual(t["unlimited"]["action"],"无可行组合")

    def test_late_grant_is_not_payment(self):
        p = self.plan(offers=["魔王"],initial_free=0,steps=[dict(round_no=9,income=1,free=1)],
                      caps=[0,1],paid_confidence=.1)
        t = p["paid_requirement"]
        self.assertEqual(t["minimum"],0)
        self.assertEqual(t["next_shop"]["free"],1)
        self.assertGreater(t["at_limit"]["free"],.9)

    def test_full_four_payments_can_be_necessary(self):
        p = self.plan(initial_free=0,steps=[dict(round_no=9,income=7)],paid_confidence=.10)
        t = p["paid_requirement"]
        self.assertEqual(t["minimum"],4)
        self.assertEqual(t["one_less"]["limit"],3)
        self.assertLess(t["one_less"]["probability"],.10)
        self.assertGreater(t["at_limit"]["probability"],.10)

    def test_third_round_uses_same_limit(self):
        t = self.plan(deadline=10,caps=[1,2,2],paid_confidence=.1,
                      steps=[dict(round_no=9,income=3),dict(round_no=10,income=5)])["paid_requirement"]
        self.assertEqual(t["minimum"],2)
        self.assertLess(t["one_less"]["probability"],.1)
        self.assertGreater(t["unlimited"]["probability"],t["at_limit"]["probability"])

    def test_conflicting_and_invalid_inputs(self):
        for threshold in (True,False,0,-.1,1.1,"3%",float("inf"),float("nan")):
            with self.assertRaises(ValueError):
                self.plan(paid_confidence=threshold)
        for k,v in (("paid_limit",0),("spend_confidence",.2),("promotion",{}),("compare_timing",8),
                    ("clear_offer",{}),("occupancy_limit",{}),("compare_next",[]),("route_scores",[])):
            with self.assertRaises(ValueError):
                self.plan(**{k:v})

    def test_changed_goal_after_known_roll(self):
        import json
        prior = [self.question,"刚免费刷了一次，这排只有魔王是目标。"]
        question = "改成至少一成机会。"
        c = ctx.anchors(question,prior)
        self.assertEqual(c["付费概率门槛"],.1)
        self.assertTrue(ctx.refers_to_plan(question,prior))
        self.assertIn("paid_confidence=0.1",ctx.guide(c))
        args = json.loads(ctx.with_constraints(json.dumps(self.base),c))
        self.assertEqual(args["played"],[dict(roll=["魔王"],used_free=True)])
        self.assertTrue(ctx._finish_matches(c,self.hunt(**args)))

    def test_fixed_budget_can_be_followed_by_an_inverse_question(self):
        old = self.question.split("到下轮末")[0]+"到下轮末两轮合计最多付费刷1次。"
        c = ctx.anchors("那想有3%机会成组，最少要允许付费刷几次？",[old])
        self.assertEqual(c["付费概率门槛"],.03)
        self.assertNotIn("付费总上限",c)
        self.assertTrue(ctx._finish_matches(c,self.plan()))
        self.assertFalse(ctx._finish_matches(c,self.plan(paid_confidence=.04)))
        self.assertFalse(ctx._finish_matches(c,self.plan(paid_confidence=None,paid_limit=1)))

    def test_rate_formats_and_ambiguous_goals(self):
        for word,val in (("两成五",.25),("一成",.1),("3.6622％",.036622),("十成",1)):
            self.assertEqual(ctx.anchors("至少"+word+"呢？",[self.question])["付费概率门槛"],val)
        for word in ("0%","101%","2%还是3%","约两成","三成到四成"):
            self.assertNotIn("付费概率门槛",ctx.anchors(self.question.replace("3%",word)))

    def test_conditional_rows_use_minimum_on_every_branch(self):
        t = self.plan(paid_confidence=.02)["paid_requirement"]
        shop = t["next_shop"]
        self.assertEqual(shop["left"],1)
        self.assertEqual(len(shop["branches"]),16)
        self.assertAlmostEqual(sum(b["probability"]*b["weight"] for b in shop["branches"]),
                               t["at_limit"]["probability"])

    def test_rounded_probability_does_not_pass(self):
        from stronghold.report_components import build_components
        p = self.plan(paid_confidence=.036622)
        table = build_components("plan_round_hunt",p)[0]
        self.assertIn("3.662184%",str(table["rows"]))
        self.assertNotIn("达标",str(table["rows"]))
        self.assertIn("达不到门槛",table["note"])
        self.assertIn("达不到门槛",ctx.finish_note([("plan_round_hunt",p)],{}))


class NextChoiceTest(TestCase):
    def setUp(self):
        self.question = ("联合终极GCSF第8轮六本，普通清零，手头4块，下轮发2块，本轮有1次免刷。"
                         "本轮最多手刷2次，下轮最多手刷2次，可以锁店。满排只有真理是目标，满池。"
                         "真理和魔王、灰喉和蓝毒，任一整组都行，最多买两人，不升本，不计其他效果。"
                         "假设下轮额外1块或2次免刷二选一。等本轮买完、决定锁不锁，再在下轮开店前选，"
                         "比现在就选好能多几个百分点？到下轮末的成组率多少，这排先干什么？")
        self.args = dict(level=6,round_no=8,deadline=9,ban_code="GCSF",budget=4,initial_free=1,
                         offers=["真理"],steps=[dict(round_no=9,income=2)],caps=[2,2],
                         routes=[["真理","魔王"],["灰喉","蓝毒"]],on_gain=False,
                         choose_next=dict(cash=1,free=2))

    def plan(self,**options):
        from stronghold.round_hunt import plan_round_hunt
        return plan_round_hunt(**{**self.args,**options})

    def test_choose_after_purchases_can_improve_both_fixed_plans(self):
        p = self.plan()
        c = p["next_choice"]
        self.assertEqual(p["best_first"],"免费刷")
        self.assertEqual((c["preferred"],c["selected"]),("cash","after"))
        self.assertAlmostEqual(c["gain_points"],.5677334623580814)
        self.assertAlmostEqual(p["probability"],.04229917156167008)
        self.assertAlmostEqual(c["after"]["paid"],.9742787022773942)
        self.assertEqual(p["credits"],{"9":2})
        self.assertNotIn("free_grants",p)

    def test_fixed_trials_equal_independent_resource_changes(self):
        old = self.plan(choose_next=None,compare_next=dict(cash=1,free=2,combine=True))
        c = self.plan()["next_choice"]
        self.assertEqual(len(old["next_options"]),4)
        for key,trial in zip(("base","cash","free"),old["next_options"]):
            self.assertAlmostEqual(c[key]["probability"],trial["probability"])
        self.assertLess(c["after"]["probability"],old["next_options"][3]["probability"])

    def test_actual_choices_change_with_partner_cost(self):
        rows = self.plan()["next_choice"]["branches"]
        by_name = {r["held"][0]:r for r in rows if r["held"] and not r["kept"]}
        blue,grey = by_name["蓝毒"],by_name["灰喉"]
        self.assertEqual((blue["choice"],grey["choice"]),("free","cash"))
        self.assertAlmostEqual(blue["cash"],1-(1-24/2069)**10)
        self.assertAlmostEqual(blue["voucher"],1-(1-24/2069)**15)
        self.assertAlmostEqual(grey["cash"],1-(1-28/2069)**5)
        self.assertEqual(grey["voucher"],0.)

    def test_observed_state_distribution_prices_the_answer(self):
        for p in (self.plan(),self.plan(allow_freeze=False),self.plan(budget=5)):
            c = p["next_choice"]
            self.assertAlmostEqual(c["completed"]+sum(c["shares"].values()),1.)
            self.assertAlmostEqual(c["completed"]+sum(r["weight"]*max(r["cash"],r["voucher"] or 0.)
                                                      for r in c["branches"]),p["probability"])

    def test_cannot_choose_by_peeking_at_next_shop(self):
        c = self.plan(offers=[],caps=[0,2],budget=0,initial_free=0,
                      steps=[dict(round_no=9,income=5)])["next_choice"]
        self.assertEqual(c["count"],1)
        self.assertEqual(c["gain_points"],0)
        self.assertEqual(c["after"]["probability"],max(c[k]["probability"] for k in ("cash","free")))

    def test_forced_to_preselect_uses_the_better_fixed_policy(self):
        p = self.plan(choose_next=dict(cash=1,free=2,timing="now"))
        c = p["next_choice"]
        self.assertEqual(c["selected"],"cash")
        self.assertAlmostEqual(p["probability"],.03662183693808927)
        self.assertEqual(p["probability"],c["cash"]["probability"])
        self.assertGreater(c["after"]["probability"],p["probability"])

    def test_preselect_free_when_locking_forbidden(self):
        p = self.plan(allow_freeze=False,choose_next=dict(cash=1,free=2,timing="now"))
        self.assertEqual(p["next_choice"]["selected"],"free")
        self.assertEqual(p["next_choice"]["preferred"],"free")
        self.assertNotIn("without_freeze",p)

    def test_unlock_comparison_is_independent(self):
        direct = self.plan(allow_freeze=False)
        c = self.plan()["without_freeze"]["next_choice"]
        self.assertEqual(c,direct["next_choice"])
        self.assertTrue(all(not r["kept"] for r in c["branches"]))

    def test_mandatory_debit_has_priority_over_late_income(self):
        p = self.plan(steps=[dict(round_no=9,income=2,due=3,late=4)])
        t = p["next_choice"]
        self.assertFalse(t["base"]["feasible"])
        self.assertIsNone(t["free"]["probability"])
        self.assertTrue(t["cash"]["feasible"])
        self.assertTrue(all(r["voucher"] is None and r["choice"]=="cash" for r in t["branches"]))
        self.assertEqual(t["gain_points"],0)
        with self.assertRaisesRegex(ValueError,"即使选择"):
            self.plan(steps=[dict(round_no=9,income=2,due=4,late=9)])

    def test_a_confirmed_purchase_can_rule_out_free(self):
        p = self.plan(economy="只结转",played=[dict(roll=["魔王"]),dict(buy="魔王")],
                      steps=[dict(round_no=9,income=2,due=3,late=1)])
        self.assertEqual(p["resume"]["money"],0)
        self.assertFalse(p["next_choice"]["free"]["feasible"])
        self.assertGreater(p["probability"],0.)

    def test_cannot_pay_current_cost_from_next_grant(self):
        with self.assertRaisesRegex(ValueError,"钱不够"):
            self.plan(budget=3,played=[dict(roll=["魔王"]),dict(buy="魔王")],
                      choose_next=dict(cash=20,free=2))

    def test_no_extra_voucher_roll_above_cap(self):
        p = self.plan(offers=["灰喉"],played=[dict(buy="灰喉")],caps=[0,0],initial_free=0,
                      choose_next=dict(cash=1,free=100))
        c = p["next_choice"]
        self.assertEqual(c["free"]["probability"],0.)
        self.assertAlmostEqual(c["cash"]["probability"],1-(1-28/2069)**5)
        self.assertEqual(c["after"]["free"],0.)

    def test_lock_can_make_money_required_even_with_fresh_slot(self):
        p = self.plan(played=[dict(roll=["灰喉","蓝毒"]),dict(buy="灰喉")])
        self.assertEqual(p["best_first"],"锁店")
        row, = p["next_choice"]["branches"]
        self.assertEqual((row["held"],row["kept"],row["fresh"]),(["灰喉"],["蓝毒"],1))
        self.assertEqual((row["cash"],row["voucher"],row["choice"]),(1.,0.,"cash"))

    def test_reverse_purchase_order_can_tie(self):
        p = self.plan(played=[dict(roll=["灰喉","蓝毒"]),dict(buy="蓝毒")])
        self.assertEqual(p["next_choice"]["preferred"],"tie")
        self.assertEqual(p["probability"],1.)
        self.assertEqual(p["resume"]["money"],1)
        self.assertEqual(p["next_choice"]["branches"][0]["choice"],"tie")

    def test_award_is_once_even_for_three_turns(self):
        p = dict(deadline=10,caps=[2,1,2],steps=[dict(round_no=9,income=2),dict(round_no=10,income=5)])
        c = self.plan(**p)["next_choice"]
        self.assertAlmostEqual(c["after"]["probability"],.155976,places=6)
        for k,field in [("cash",{"extra":1}),("free",{"free":2})]:
            trial = self.plan(**{**p,"choose_next":None,"steps":[{**p["steps"][0],**field},p["steps"][1]]})
            self.assertAlmostEqual(trial["probability"],c[k]["probability"])

    def test_actual_goal_already_met_obeys_payment_floor(self):
        p = self.plan(budget=5,offers=["真理","魔王"],played=[dict(buy="真理"),dict(buy="魔王")],
                      economy="只结转",steps=[dict(round_no=9,income=2,due=3)])
        self.assertEqual((p["probability"],p["best_first"]),(1.,"已成组"))
        self.assertFalse(p["next_choice"]["free"]["feasible"])

    def test_no_upgrade_assumption_or_invalid_option(self):
        for wrong in ([],{},True,{"cash":0,"free":1},{"cash":1,"free":True},{"free":1,"cash":201},
                      {"cash":1,"free":1,"timing":"seen"},{"cash":1,"free":1,"combine":True}):
            with self.subTest(wrong=wrong),self.assertRaises(ValueError):
                self.plan(choose_next=wrong)
        for field,value in (("paid_limit",0),("paid_confidence",.01),("compare_next",{}),("compare_timing",8),
                            ("promotion",{}),("route_scores",[]),("clear_offer",{}),("spare",{})):
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.plan(**{field:value})

    def test_question_does_not_negate_locking(self):
        c = ctx.anchors(self.question)
        self.assertEqual(c["次轮二选一"],{"cash":1,"free":2})
        self.assertTrue(c["allow_freeze"])
        self.assertEqual(c["题设未来到账"],{9:2})
        self.assertNotIn("题设新领免费次数",c)
        self.assertNotIn("次轮对照",c)
        self.assertIn("choose_next=",ctx.guide(c))
        self.assertTrue(ctx._finish_matches(c,self.plan(choose_next=dict(cash=1,free=2,timing="after"))))

    def test_time_change_does_not_reuse_the_other_policy(self):
        c = ctx.anchors("必须现在就选呢？",[self.question])
        self.assertEqual(c["次轮二选一"]["timing"],"now")
        self.assertFalse(ctx._finish_matches(c,self.plan()))
        self.assertTrue(ctx._finish_matches(c,self.plan(choose_next=c["次轮二选一"])))
        self.assertNotIn("timing",ctx.anchors("过轮前再选。",[self.question,"必须现在就选呢？"])["次轮二选一"])

    def test_known_actions_and_revision_keep_the_earlier_ledger(self):
        import json
        c = ctx.anchors("改成额外两块或一次免刷二选一。",[self.question,"刚免费刷了一次，这排只有灰喉是目标。","已买下灰喉。"])
        raw = {k:self.args[k] for k in ("round_no","deadline","ban_code","budget","routes")}
        args = json.loads(ctx.with_constraints(json.dumps(raw),c))
        self.assertEqual(args["played"],[dict(roll=["灰喉"],used_free=True),dict(buy="灰喉")])
        self.assertEqual(args["choose_next"],dict(cash=2,free=1))
        self.assertEqual(args["initial_free"],1)
        self.assertEqual(args["steps"],[dict(round_no=9,income=2)])

    def test_do_not_convert_random_or_already_seen_options(self):
        for phrase in ("下轮开店后再选","下轮开店前选，随机发","先看下轮首排再选","下轮开店前选，两项都给"):
            self.assertNotIn("次轮二选一",ctx.anchors(self.question.replace("下轮开店前选",phrase)))
        for phrase in ("新局","刚买了角峰。","上轮已领奖","假设已买蓝毒","如果免刷落空"):
            self.assertNotIn("次轮二选一",ctx.anchors(phrase,[self.question]))

    def test_brief_includes_decision_and_visible_branches(self):
        from stronghold.report_components import build_components
        p = self.plan()
        tables = build_components("plan_round_hunt",p)
        self.assertEqual(len(tables[0]["rows"]),4)
        self.assertIn("0.5677个百分点",tables[0]["note"])
        self.assertIn("蓝毒",str(tables[1]["rows"]))
        self.assertIn("灰喉",str(tables[1]["rows"]))
        self.assertIn("下轮开店前",tables[1]["note"])
        self.assertIn("4.2299%",ctx.finish_note([("plan_round_hunt",p)],ctx.anchors(self.question)))

    def test_preselection_report_does_not_recommend_waiting(self):
        from stronghold.report_components import build_components
        p = self.plan(choose_next=dict(cash=1,free=2,timing="now"))
        table, = build_components("plan_round_hunt",p)
        self.assertEqual(len(table["rows"]),3)
        self.assertNotIn("过轮前再选",str(table))
        self.assertIn("必须现在选",table["note"])
