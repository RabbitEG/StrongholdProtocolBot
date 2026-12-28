"""Previously observed shop windows are part of the requested event."""
import unittest
from stronghold.shop_probability import SHOP_NAME, calculate_shop_odds, shop_followup_context, shop_request_gap, observed_pool_actor, conditional_shop_table
from tests.test_assistant import SampleStore


class ObservedWindowEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = SampleStore()
        cls.kw = dict(operator='空弦', banned_covenants=[], level=4)
        cls.plain = calculate_shop_odds(cls.store, rows=3, **cls.kw)
        cls.miss = calculate_shop_odds(cls.store, rows=3, missed_rows=5, **cls.kw)
        cls.seen = calculate_shop_odds(cls.store, rows=3, seen_rows=5, **cls.kw)
        cls.first = calculate_shop_odds(cls.store, rows=3, first_hit_row=5, **cls.kw)
        cls.seen_one = calculate_shop_odds(cls.store, rows=1, seen_rows=5, **cls.kw)

    def gap(self, q, result, answer=''):
        return shop_request_gap(q, [(SHOP_NAME, result)], {'空弦'}, answer=answer)

    def test_card_wait_does_not_demand_battle_damage(self):
        from stronghold.routing import AnalysisIntent, Work, checked_intent
        battle = AnalysisIntent(Work.BATTLE, "L2", False, True, True, True, False,
                                True, True, True, None, ("battle_damage",))
        for q in ("被队友拿掉了13张空弦，算一下四本和三本分别数学期望上刷几面能找到空弦",
                  "队友拿了2张华法琳，四本平均D几下能见到？", "三本刷5次抽到某干员的概率？"):
            routed = checked_intent(q, battle)
            self.assertIs(routed.work, Work.SHOP)
            self.assertEqual(routed.objectives, ())
            self.assertFalse(routed.all_leaders)
        for q in ("四本能见到空弦的概率和拿到后开技伤害？", "四本买到华法琳，全队输出期望？",
                  "四本干员刷到技能后暴击的概率？"):
            self.assertIs(checked_intent(q, battle).work, Work.BATTLE)

    def test_previous_miss_with_and_without_verb(self):
        for q in ('四本刷5排没有空弦，之后3排见到空弦概率',
                  '四本刷过5排没见到空弦，接下来3排再见到的概率',
                  '四本已经刷过5排没出空弦，之后刷3排能出空弦的概率',
                  '四本先看5排未出空弦，再刷3排至少出一张的概率'):
            with self.subTest(q=q):
                state=shop_followup_context(q, (), {'空弦'})
                self.assertEqual(state['row_scenarios'], {(3, 5)})
                self.assertTrue(self.gap(q, self.plain))
                self.assertFalse(self.gap(q, self.miss, '前5排未出，之后3排的条件概率约19.85%。'))

    def test_seen_and_first_then_implicit_next_rows(self):
        for q, key, correct in [
            ('四本之前5排见过空弦，之后3排再看到空弦的概率', 'seen_rows', 'seen'),
            ('四本前5排至少出现一次空弦，后面3排再次见到概率', 'seen_rows', 'seen'),
            ('四本第5排第一次见到空弦，之后3排再看到空弦的概率', 'first_hit_row', 'first'),
        ]:
            with self.subTest(q=q):
                state=shop_followup_context(q, (), {'空弦'})
                self.assertEqual(state[key], 5)
                self.assertEqual(state['rows'], {3})
                self.assertTrue(self.gap(q, self.seen_one))
                sample=getattr(self, correct)
                self.assertFalse(self.gap(q, sample, f'库存固定且未购买，后3排概率{sample["rows_only"]:.2%}。'))

    def test_comparable_cases_keep_different_conditionals(self):
        self.assertGreater(self.seen['retained_given_observations'], self.miss['retained_given_observations'])
        self.assertAlmostEqual(self.seen['retained_given_observations'], 1)
        self.assertNotAlmostEqual(self.seen['rows_only'], self.first['rows_only'])
        self.assertLess(self.miss['rows_only'], self.seen['rows_only'])
        # The unknown ban outcome is fixed for an entire game. Averaging its
        # per-row probability before exponentiation changes the distribution.
        self.assertAlmostEqual(self.plain['rows_only'], 0.22396858350563273)
        self.assertAlmostEqual(self.miss['rows_only'], 0.19848976704991952)
        for result in (self.plain, self.miss):
            naive = 1-(1-result['next_row'])**3
            self.assertGreater(abs(naive-result['rows_only']), .004)

    def test_seen_target_makes_ban_impossible_without_inventing_row_count(self):
        for q in ('四本商店已经见到空弦，这局空弦被禁的概率是多少？',
                  '四本之前刷到空弦，本局空弦被ban概率是多少？',
                  '假设四本商店已经见到空弦，被禁概率是多少？'):
            with self.subTest(q=q):
                self.assertTrue(self.gap(q, self.plain, '空弦被禁概率是18.18%。'))
                self.assertFalse(self.gap(q, self.plain, '已经在普通商店见过，空弦被禁概率为0%。'))
        q = '四本商店一直没看到空弦，这局空弦被禁的概率是多少？'
        self.assertFalse(self.gap(q, self.plain, '当前排数未知，暂时无法给出被禁的条件概率。'))
        q = '四本曾经刷到空弦，重新开始后，这局被禁的概率？'
        self.assertFalse(self.gap(q, self.plain, '新局空弦被禁概率约18.18%。'))
        q = '四本商店之前看到空弦被禁，这局被禁的概率？'
        self.assertFalse(self.gap(q, self.plain, '已看到空弦被禁，本局被禁概率为100%。'))

    def test_pool_actor_is_only_for_prior_observation_and_pool_question(self):
        for q in ('四本普通商店见过华法琳，这一局她被ban出池的概率是多少？',
                  '四本商店已经见到华法琳，这局华法琳被禁的概率是多少？'):
            self.assertEqual(observed_pool_actor(q, {'华法琳'}), '华法琳')
        for q in ('四本普通商店没有见过华法琳，这一局她被禁概率是多少？',
                  '四本曾见过华法琳，重开一局她会被禁吗？',
                  '四本见过华法琳，空弦是否被禁？',
                  '四本已经见到华法琳，后续三排刷到她的概率是多少？',
                  '四本之前看到华法琳被禁，她被ban的概率？'):
            self.assertIsNone(observed_pool_actor(q, {'华法琳','空弦'}),q)

    def test_mixture_and_conditional_probabilities(self):
        result=self.miss
        self.assertAlmostEqual(result['rows_only'], .19848976704991952)
        self.assertAlmostEqual(result['rows_only_if_retained'],
                               result['rows_only']/result['retained_given_observations'])
        self.assertAlmostEqual(result['next_row_if_retained'],
                               result['next_row']/result['retained_given_observations'])
        explicit=calculate_shop_odds(self.store, rows=3, missed_rows=5, target_retained=True, **self.kw)
        self.assertAlmostEqual(explicit['rows_only'], result['rows_only_if_retained'])
        self.assertEqual(explicit['retained_given_observations'], 1)
        q='四本刷5排没有空弦，之后3排见到空弦概率'
        state=shop_followup_context(q, (), {'空弦'})
        table=conditional_shop_table(state, [(SHOP_NAME,result)]).tables[0]
        self.assertIn('后 3 排（已留池）',table['headers'])
        self.assertEqual(table['rows'][0][-1], f"{result['rows_only_if_retained']:.2%}")
        wrong='这3排里至少见到一次空弦的概率是19.85%，下一排命中7.33%；前提是空弦仍留在池中。'
        self.assertIn('混合',self.gap(q,result,wrong))
        correct=f"前5排未中，后3排混合命中率为{result['rows_only']:.2%}。已知留池时命中率为{result['rows_only_if_retained']:.2%}。"
        self.assertFalse(self.gap(q,result,correct))

    def test_question_specifies_retained(self):
        q='已知空弦留池，四本看3排至少出一张的概率是多少？'
        result=self.plain
        self.assertTrue(shop_followup_context(q,(),{'空弦'})['target_retained'])
        self.assertTrue(self.gap(q,result,f"已知留池时的概率{result['rows_only']:.2%}。"))
        self.assertFalse(self.gap(q,result,f"已知留池，3排概率为{result['rows_only_if_retained']:.2%}。"))
        mixed='被Ban后华法琳还在池中的概率多少？在池的情况下四本刷三排至少见一次她的概率呢？'
        context=shop_followup_context(mixed,(),{'华法琳'})
        self.assertTrue(context['target_retained'])
        self.assertEqual(context['rows'],{3})
        self.assertEqual(context['metric'],'ordinary_at_least_one')
        r=calculate_shop_odds(self.store, operator='华法琳', level=4, banned_covenants=[], rows=3)
        self.assertIn('混合',shop_request_gap(mixed,[(SHOP_NAME,r)],{'华法琳'},
                      answer=f"华法琳在池情况下四本三排至少见一次概率为{r['rows_only']:.2%}。"))
        self.assertFalse(shop_request_gap(mixed,[(SHOP_NAME,r)],{'华法琳'},
                      answer=f"华法琳在池概率为{r['retained_given_observations']:.2%}，"
                             f"在池情况下三排命中概率为{r['rows_only_if_retained']:.2%}。"))

    def test_unknown_and_explicit_conditional_comparison(self):
        q = '四本刷5排没有空弦，之后3排见到空弦概率'
        r = self.miss
        mixed, conditional = r['rows_only'], r['rows_only_if_retained']
        for qualifier in ('不确定是否留池', '未确认空弦留池', '尚未确认留池',
                          '未确定是否留池', '未知是否留池', '不能确认留池', '还不知道是否留池'):
            with self.subTest(qualifier=qualifier):
                self.assertFalse(self.gap(q, r, f'前5排未出，{qualifier}时，之后3排概率为{mixed:.2%}。'))
                self.assertFalse(shop_followup_context(f'{qualifier}，四本刷3排见到空弦概率', (), {'空弦'})['target_retained'])
        for joiner in ('，若已知留池', '，如果确认留池', '，已知留池', '，但已知留池'):
            with self.subTest(joiner=joiner):
                self.assertFalse(self.gap(q, r,
                    f'前5排未出，后3排概率{mixed:.2%}{joiner}，则是{conditional:.2%}。'))
                self.assertIn('混合', self.gap(q, r,
                    f'前5排未出，后3排概率{mixed:.2%}{joiner}，则是{mixed:.2%}。'))
        self.assertIn('混合', self.gap(q, r,
            f'之后3排为{mixed:.2%}；前提是空弦留池。'))

    def test_retention_is_specific_to_target_and_condition(self):
        prev = ("已知空弦留池，四本刷三排见到她的概率？",)
        for q in ("不确定是否留池呢", "改成华法琳呢"):
            context = shop_followup_context(q, prev, {"空弦", "华法琳"})
            self.assertFalse(context["target_retained"])
        q = "四本刷5排没有空弦，之后3排见到空弦概率"
        context = shop_followup_context(q, (), {"空弦"})
        self.assertEqual(context["metric"], "ordinary_at_least_one")
        conditional = calculate_shop_odds(self.store, rows=3, missed_rows=5, target_retained=True, **self.kw)
        self.assertTrue(self.gap(q, conditional))
        self.assertIsNone(conditional_shop_table(context, [(SHOP_NAME, conditional)]))
        table = conditional_shop_table(context, [(SHOP_NAME, self.miss), (SHOP_NAME, conditional)])
        self.assertFalse(self.gap(q, self.miss, table.lead))
        self.assertIn("19.85%", table.lead)
        self.assertIn("27.37%", table.lead)


class MeasuredRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_repeated_condition_disagreement_keeps_matching_window_and_model(self):
        from tests.test_shop_invariants import ShopParameterReplay
        from stronghold.providers import ModelTurn
        self.QUESTION = "四本刷5排没有空弦，之后3排见到空弦概率"
        incorrect = ModelTurn("前5排没有出，后3排已知留池时命中率19.85%。", [], [])
        turns = [ShopParameterReplay.turn(level=4, rows=3, missed_rows=5), incorrect, incorrect]
        receipt, reply, _ = await ShopParameterReplay.replay(self, turns)
        self.assertFalse(receipt.failure, receipt.trace)
        self.assertIn("19.85%", reply)
        self.assertIn("27.37%", reply)
        self.assertFalse(any(e["stage"] == "evidence_advisory" for e in receipt.trace))
        self.assertTrue(reply.startswith(incorrect.text))


if __name__ == '__main__':
    unittest.main()
