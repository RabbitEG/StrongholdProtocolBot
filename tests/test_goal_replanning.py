"""The agent can repair an unsuitable workflow without silently changing the question."""
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.routing import TopicRouter
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route
from tests.test_invalid_samples import experiment
from tests.test_metric_routing import call, reply
import json


class GoalRevision(IsolatedAsyncioTestCase):
    def test_same_battle_shares_do_not_imply_temporal_overlap(self):
        router = TopicRouter(mode='model', model_primary=TracingProvider([]))
        self.addAsyncCleanup(router.aclose)
        def classify(q, **fields):
            raw = route('battle', objectives=['battle_damage','overlap'], **fields)
            state = {'current_question': q, 'previous_question': '两人技能交叠多久？'}
            return router._parse_primary(state, raw).intent.objectives
        question = "同一场，逐档算两位主力各自的领袖伤害、占全队比例和谁领先。"
        self.assertEqual(classify(question), ('battle_damage',))
        for extra in ('技能重合多久', '同时开技能的比例', '再算覆盖率', '空窗几秒'):
            self.assertIn('overlap', classify(question + extra))
        self.assertIn('overlap', classify(question, followup=True))

    async def revision(self, question, initial, new):
        classifier = TracingProvider([new])
        router = TopicRouter(mode='model', model_primary=classifier)
        self.addAsyncCleanup(router.aclose)
        original = router._parse_primary({'current_question': question}, initial).intent
        args = json.dumps(dict(work=json.loads(new.text)['work'],reason="根据原问调整计划"))
        return await router.review_goal(question, '', original, args)

    async def test_second_classifier_must_not_drop_the_other_requested_metric(self):
        q = '技能重叠多久，整场总伤多少？'
        initial=route("battle", objectives=["battle_damage","overlap"])
        self.assertIsNone(await self.revision(q,initial,route("timing",objectives=["overlap"])))
        self.assertIsNone(await self.revision(q,initial,route("battle",objectives=["battle_damage"])))

    async def test_valid_correction_when_damage_is_excluded(self):
        q="不用算伤害，只要两位辅助的技能各重叠多久。"
        new=await self.revision(q,route("battle",objectives=["battle_damage"]),
                                route("timing",objectives=["overlap"]))
        self.assertEqual(new.work,"timing")

    async def test_same_category_correction_may_restore_a_missing_axis(self):
        q="六种领袖各算一遍，给出等权均值。"
        new=await self.revision(q,route("battle",all_leaders=False),route("battle",aggregate_leaders=True))
        self.assertTrue(new.all_leaders and new.aggregate_leaders)
        self.assertIsNone(await self.revision(q,route("battle",aggregate_leaders=True),
                                              route("battle",all_leaders=False)))

    async def test_failed_battle_does_not_block_analytic_replanning(self):
        q='还差4点技力，攻回还需要打几次？'
        from tests.test_metric_routing import MetricRouting
        ctx=MetricRouting()
        ctx.addAsyncCleanup = self.addAsyncCleanup
        with patch.object(BattleEngine,"run",return_value=experiment()):
            await ctx.run_case(q,[route("battle",all_leaders=False),route("events",objectives=["event_count"])],
                call(BATTLE_NAME,plans=[{}]),call("review_goal",work="events",reason="只问事件次数"),
                call("calculate_sp_readiness",recovery_type="on_attack",required_sp=6,current_sp=2),
                reply("还需4次攻击。"),engine=True)
        self.assertIn("review_goal",ctx.toolsets[1])
        self.assertEqual([p['goal'] for p in ctx.plans],['battle','events'])
        self.assertTrue(ctx.verified,ctx.result)
