import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME
from stronghold.combat_review import CombatReview, default_devour
from stronghold.decision_flow import open_build_choice
from stronghold.providers import ModelTurn
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
from tests.test_assistant import SampleStore, TracingProvider


class ChoiceTests(unittest.IsolatedAsyncioTestCase):
    def test_narrow_questions_stay_narrow(self):
        for q in ('转谢还是转维？只比较单次增伤', '精锐还是灵巧哪个首开早几秒',
                  '副约优先升本还是刷新', '转谢还是转维理论覆盖率临界值',
                  '不需要模拟，先查精锐还是普通的技能原文', '追精锐还是追40灵巧，比较面板攻击力'):
            self.assertFalse(open_build_choice(q), q)
        for q in ('叙转谢还是转维？', '炎转维还是转谢', '甲追精锐还是40灵巧？',
                  '多件狙击镜集中还是分散？'):
            self.assertTrue(open_build_choice(q), q)

    async def test_model_owns_decision_even_without_measurements(self):
        for work, question in ((Work.LOOKUP, '克莱门莎是追精锐还是40灵巧？'),
                               (Work.CONVERSION, '叙转谢还是转维？')):
            class Router:
                async def route(self, *args, **kwargs):
                    intent = AnalysisIntent(work, 'L1', False, False, False, False, False,
                                            False, False, False, None)
                    return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION, intent)
            model = TracingProvider([ModelTurn('建议随便选一个。', [], []),
                                     ModelTurn('部分完成，缺少同条件输出对照。', [], [])])
            bot = Assistant(model, SampleStore(), router=Router(), public_search=False,
                            battle_engine=object(), require_numeric_workflow=True)
            with capture_answer_receipt() as receipt:
                answer = await bot.answer(question, 'test', 'member')
            plan = next(e for e in receipt.trace if e['stage'] == 'plan')
            self.assertEqual(plan['goal'], 'battle')
            self.assertTrue(plan['all_leaders'])
            self.assertEqual(plan['required_cases'], 2)
            self.assertIn(BATTLE_NAME, {t['name'] for t in model.requests[0]['tools']})
            self.assertNotIn('verified_answer', [e['stage'] for e in receipt.trace])
            self.assertNotIn('evidence_advisory', [e['stage'] for e in receipt.trace])
            self.assertIsNone(receipt.failure)
            self.assertEqual(answer,'建议随便选一个。')

    def test_opening_defaults_respect_scope(self):
        for q in ('克莱门莎追精锐还是40灵巧', '克莱门莎400阿戈尔吃满40层灵巧，和精锐比较',
                  '克莱门莎不带装备，400层阿戈尔'):
            self.assertTrue(default_devour(q), q)
        for q in ('克莱门莎400阿戈尔只吞4个', '克莱门莎不吞任何人追精锐还是灵巧',
                  '阿戈尔浊心斯卡蒂吃克莱门莎', '阿戈尔克莱门莎吃浊心斯卡蒂',
                  '不带队友的克莱门莎40灵巧', '克莱门莎技能倍率'):
            self.assertFalse(default_devour(q), q)

    def test_five_victims_from_another_loadout_cannot_validate_four(self):
        def fight(gear, count):
            victims = [dict(slot=str(i), name='乌尔比安' if not i else str(i), attack=100)
                       for i in range(count)]
            panel = dict(name='克莱门莎', devour_targets=victims, devour={'atkFinal':100*count})
            battle = dict(target='x', panels_first_seed={'main':panel,'u':{'name':'乌尔比安'}})
            plan = dict(focus=['main'], roster=[dict(uid='main', items=[gear])],
                        placements={'x':{'main':[1,1], 'u':[1,2]}}, points=[dict(fights=[battle])])
            return dict(model='L1', complete=True, plans=[plan])
        review = CombatReview('克莱门莎追精锐还是40灵巧', 'L1')
        review.observe(fight('A', 4))
        review.observe(fight('B', 5))
        self.assertIn('吞五人', review.gap())
        review.observe(fight('A', 5))
        self.assertFalse(review.gap())
