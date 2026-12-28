"""Player-specified experiment conditions survive the Assistant tool chain."""
import copy
import json
import unittest
from unittest.mock import patch

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_layout import capture_report
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
from tests.test_assistant import SampleStore, TracingProvider


class Store(SampleStore):
    def operator_names(self):
        return ['逻各斯']


class Router:
    def __init__(self, followup=False):
        self.followup = followup
    async def route(self, *args, **kwargs):
        return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION,
                           AnalysisIntent(Work.BATTLE, "L1", self.followup, True, False, False, False, False, False, False, None))


def request(seconds=100, layers=200, defense=1000, resist=45, seed=42, trials=1):
    return dict(model='L1', target=dict(kind='fixed', defense=defense, resistance=resist),
                time_s=seconds, seed=seed, trials=trials,
                plans=[dict(label='S1', units=[dict(name='逻各斯', skill=1)], focus=['逻各斯'], layers={'奥术': layers}),
                       dict(label='S3', units=[dict(name='逻各斯', skill=3)], focus=['逻各斯'], layers={'奥术': layers})])


def measured(args):
    seconds = args['time_s']
    seeds = list(range(args['seed'], args['seed'] + args['trials']))
    target = {'name':'固定目标', 'stats':{'def':args['target']['defense'], 'res':args['target']['resistance']}}
    plans=[]
    for index, p in enumerate(args['plans'],1):
        slot='逻各斯'
        units={slot:dict(leader_damage=100*index, damage=100*index, seed_values=[100*index],
                         first_deploy_s=0, first_start_s=0, attempts=1)}
        group=dict(leader_damage=100*index, damage=100*index)
        fight=dict(target='fixed', units=units, focus=group.copy(), team=group.copy(), seed_values=[100*index],
                   team_seed_values=[100*index], warnings=[], panels_first_seed={
                       slot:{'skill':{'number':p['units'][0]['skill']}, 'elite':p['units'][0].get('elite', True)}})
        roster=[dict(name=slot,uid=slot,chessId='chess_'+str(index),skillIndex=p['units'][0]['skill']-1,
                     row=10,col=5,items=[])]
        point=dict(x=None, complete=True, bonds={'arcaneShip':dict(count=3,layers=p['layers']['奥术'])},
                   fights=[fight], target_values={'fixed':dict(value=100*index)},value=100*index)
        plans.append(dict(label=p['label'], focus=[slot], layers={'arcaneShip':p['layers']['奥术']},
                          roster=roster, points=[point], effective_output_s=seconds))
    return dict(complete=True, engine_commit='local-test', model='L1', metric='leader_damage', layer_names={'arcaneShip':'奥术'}, clock={'speed': 1.5,'battle_s':seconds,'real_s':seconds/1.5,'fps':20},
                seeds=seeds, simulations=2*len(seeds), times=[0,seconds], window_s=seconds,
                target_kind='fixed', targets={'fixed':target}, plans=plans, warnings=[],
                comparisons=[dict(left='S1',right='S3')])


class Engine:
    def __init__(self, actual=None):
        self.requests=[]
        self.actual=actual
    def run(self,name,arguments,**kwargs):
        assert name==BATTLE_NAME
        self.requests.append(copy.deepcopy(arguments))
        return measured(self.actual or arguments)


def experiment(args, call_id):
    return ToolCall(BATTLE_NAME,json.dumps(args,ensure_ascii=False),call_id)


class RequestedBattle(unittest.IsolatedAsyncioTestCase):
    async def answer(self, question, waves, *, actual=None, previous=None, followup=False, draft='比较结果如实测。'):
        turns=[ModelTurn('', calls, []) for calls in waves]
        turns += [ModelTurn(draft,[],[])]*5
        provider=TracingProvider(turns)
        self.model_requests = provider.requests
        engine=Engine(actual)
        app=Assistant(provider, Store(), router=Router(followup), battle_engine=engine,
                      public_search=False, require_numeric_workflow=True)
        if previous:
            app._conversation(('group','user')).exchanges.append((Topic.STRONGHOLD,previous,'旧回答不可作为条件依据。'))
        # The fixture exercises the condition checker at the real dispatch seam.
        # Serialization and rendering are intentionally outside this test.
        with patch('stronghold.battle_delivery.measurement_gap',return_value=''), \
             patch('stronghold.assistant.battle_evidence_gap',return_value=''), \
             patch('stronghold.assistant.battle_evidence_complete',return_value=True), \
             patch('stronghold.assistant.project_experiment',return_value={}), \
             patch('stronghold.assistant.compact_tool_result',return_value={}), \
             patch('stronghold.assistant.record_calculation'), capture_answer_receipt() as receipt:
            text=await app.answer(question,'group','user')
        return text,receipt.trace,engine.requests

    @staticmethod
    def verified(trace):
        return any(x['stage']=='verified_answer' for x in trace)

    async def test_promotion_reminder_reports_actual_ranks_without_forcing_a_second_run(self):
        def prompts():
            return [r['instructions'] + ''.join(str(m.get('content', '')) for m in r['history']
                    if m.get('role') in ('developer','system')) for r in self.model_requests]

        q = '逻各斯两种配装含空装，分别区分进阶与否，比较伤害。'
        await self.answer(q, [[experiment(request(), 'first')]])
        self.assertIn('干员普通→精锐', prompts()[0])
        self.assertIn('matrix.elite_slots', ''.join(prompts()))
        self.assertIn('逻各斯共1套配装，只有精锐1套', prompts()[-1])
        q = '精锐逻各斯只比较狙击镜进阶前后的伤害，差距再小也要算。'
        _, _, runs = await self.answer(q, [[experiment(request(), 'gear')]])
        self.assertIn('「进阶狙击镜」只改装备品质', prompts()[0])
        self.assertEqual(len(runs), 1)
        await self.answer('比较逻各斯两技能的伤害。', [[experiment(request(), 'skill')]])
        self.assertNotIn('干员普通→精锐', ''.join(prompts()))

    async def test_wrong_and_correct_single_inputs(self):
        cases=[('三奥术200层时，逻各斯对固定靶打160战斗秒，比较两种方案累计伤害。',request(seconds=160)),
               ('三奥术500层时，逻各斯对固定靶打100战斗秒，比较两种方案累计伤害。',request(layers=500)),
               ('三奥术200层时，逻各斯对防御力2000、法术抗性45的固定靶打100战斗秒，比较两种方案累计伤害。',request(defense=2000)),
               ('三奥术200层时，逻各斯对防御力1000、法术抗性70的固定靶打100战斗秒，比较两种方案累计伤害。',request(resist=70))]
        for question,good in cases:
            with self.subTest(question=question):
                _,trace,_=await self.answer(question,[[experiment(request(),'bad')]])
                self.assertFalse(self.verified(trace),trace)
                _,trace,_=await self.answer(question,[[experiment(good,'good')]])
                self.assertTrue(self.verified(trace),trace)
                _,trace,_=await self.answer(question,[[experiment(request(),'bad'),experiment(good,'good')]])
                self.assertTrue(self.verified(trace),trace)
                _,trace,_=await self.answer(question,[[experiment(request(),'bad')],[experiment(good,'good')]])
                self.assertTrue(self.verified(trace),trace)
                # Even if the submitted tool parameters look right, an engine
                # result produced under different conditions is not evidence.
                _,trace,_=await self.answer(question,[[experiment(good,'good')]],actual=request())
                self.assertFalse(self.verified(trace),trace)

    async def test_sensitivity_can_change_non_fixed_defense(self):
        question='三奥术200层时，逻各斯对固定靶打100战斗秒，比较两种方案伤害，再测不同防御。'
        _,trace,_=await self.answer(question,[[experiment(request(),'base')],[experiment(request(defense=2000),'review')]])
        self.assertTrue(self.verified(trace),trace)

    async def test_followup_inherits_unchanged_conditions_and_overrides_resistance(self):
        previous='三奥术200层，逻各斯对固定靶防御力1200、法抗35，打90战斗秒，种子51和52，比较两种方案伤害。'
        question='其余条件不变，只把法抗改成65，比较两种方案伤害。'
        good=request(seconds=90,layers=200,defense=1200,resist=65,seed=51,trials=2)
        cases=[request(seconds=100,layers=200,defense=1200,resist=65,seed=51,trials=2),
               request(seconds=90,layers=300,defense=1200,resist=65,seed=51,trials=2),
               request(seconds=90,layers=200,defense=1000,resist=65,seed=51,trials=2),
               request(seconds=90,layers=200,defense=1200,resist=35,seed=51,trials=2),
               request(seconds=90,layers=200,defense=1200,resist=65,seed=52,trials=2)]
        for bad in cases:
            _, trace, _ = await self.answer(question,[[experiment(bad,'bad')]],previous=previous,followup=True)
            self.assertFalse(self.verified(trace),trace)
        _, trace, _ = await self.answer(question,[[experiment(good,'good')]],previous=previous,followup=True)
        self.assertTrue(self.verified(trace),trace)
        _, trace, _ = await self.answer(question,[[experiment(cases[0],'bad')],[experiment(good,'good')]],
                                         previous=previous,followup=True)
        self.assertTrue(self.verified(trace),trace)

    async def test_new_question_does_not_inherit_previous_values(self):
        previous='三奥术200层，固定靶防御力1200、法抗35，打90战斗秒，种子51和52。'
        current='逻各斯对固定靶打100战斗秒，比较两种方案伤害。'
        _,trace,_=await self.answer(current,[[experiment(request(),'good')]],previous=previous,followup=False)
        self.assertTrue(self.verified(trace),trace)

    async def test_followup_shortening_the_fight_requires_evidence_at_the_new_time(self):
        previous = "固定靶防御1000、法抗45，三奥术200层，逻各斯打到30秒谁强，拖到90秒呢？"
        question = "其余不变，只打到第45秒，比较两种方案累计伤害。"
        for seconds in (30,45):
            _, trace, _ = await self.answer(question, [[experiment(request(seconds=seconds),'sample')]],
                                            previous=previous, followup=True)
            self.assertEqual(self.verified(trace), seconds == 45, trace)

    async def test_persistent_mismatch_is_visible_in_structured_report_until_corrected(self):
        q = "三奥术200层，逻各斯对固定靶打满80秒，比较两种方案累计伤害。"
        claim = "实测结果显示，80秒时第二种方案更高。"
        doc = json.dumps(dict(title="对照", conclusion=claim, completion="answered",
                              blocks=[dict(note="原有讨论。")]),ensure_ascii=False)
        stale = [experiment(request(seconds=60),'stale')]
        good = [experiment(request(seconds=80),'good')]
        with capture_report(True) as report:
            text, trace, runs = await self.answer(q, [stale], draft=doc)
            self.assertFalse(self.verified(trace))
            self.assertEqual((len(self.model_requests),len(runs)),(3,1))
            self.assertIn("80 战斗秒",report.conclusion)
            self.assertIn("60 战斗秒",report.conclusion)
            self.assertEqual(report.layout[0][1],"待核对的判断 · " + claim)
            self.assertEqual(report.layout[1][1],"原有讨论。")
            self.assertEqual(text.count("实测条件核对"),1)
        for queries in ([stale,good], [good], [good,stale]):
            with capture_report(True):
                text, trace, _ = await self.answer(q, queries, draft=doc)
                self.assertTrue(self.verified(trace))
                self.assertNotIn("实测条件核对", text)
                self.assertEqual(len(self.model_requests),len(queries)+1)

    async def test_old_level_cannot_supply_a_relative_followup_even_if_the_model_declares_it_done(self):
        previous = "三奥术200层，逻各斯对固定靶打100战斗秒，比较两种方案伤害。"
        q = "那奥术再多35层呢？"
        claim = "本次固定靶实测，第二种方案更高。"
        doc = json.dumps(dict(title="对照", conclusion=claim, completion="answered", blocks=[]))
        old = [experiment(request(layers=200), "old")]
        new = [experiment(request(layers=235), "new")]
        with capture_report(True) as report:
            text, trace, _ = await self.answer(q, [old], previous=previous, followup=True, draft=doc)
            self.assertFalse(self.verified(trace))
            self.assertEqual(len(self.model_requests), 3)
            self.assertIn("奥术 235 层", self.model_requests[2]["instructions"])
            self.assertIn("200 层", report.conclusion)
            self.assertIn("待核对的判断", report.layout[0][1])
            self.assertIn("实测条件核对", text)
        with capture_report(True):
            text, trace, _ = await self.answer(q, [old, new], previous=previous, followup=True, draft=doc)
            self.assertTrue(self.verified(trace))
            self.assertNotIn("实测条件核对", text)

    async def test_wrong_target_resampling_cannot_fill_or_erase_the_requested_measurement(self):
        q = "三奥术200层，逻各斯对固定靶法抗45打满80秒，比较两种方案累计伤害。"
        claim = "实测结果显示，40秒时S1累计伤害更高。"
        doc = json.dumps(dict(title="对照", conclusion=claim, completion="answered", blocks=[]))
        base_measurement = measured

        def timeline(args):
            result = base_measurement(args)
            times = [0, 40, 80] if args['sample_every_s'] == 40 else [0, 80]
            result["times"] = times
            for plan in result["plans"]:
                p = plan["points"][0]
                p["timeline"] = [p["value"] * t / 80 for t in times]
                p["target_values"]["fixed"]["timeline"] = p["timeline"]
                p["fights"][0]["timeline"] = [dict(t=t, leader_damage=v) for t, v in zip(times, p["timeline"])]
            return result
        for rate, expected in ((80, "40 战斗秒没有采样"), (40, "「S3」多 50.000 点")):
            good = [experiment(dict(request(seconds=80), sample_every_s=rate), 'good')]
            wrong = [experiment(dict(request(seconds=80, resist=20), sample_every_s=120-rate), 'wrong')]
            for queries in ([good, wrong], [wrong, good]):
                with self.subTest(rate=rate, queries=queries[0][0].call_id), \
                     patch(__name__ + ".measured", side_effect=timeline), capture_report(True) as report:
                    text, trace, runs = await self.answer(q, queries, draft=doc)
                    self.assertIn(expected, report.conclusion)
                    self.assertIn(expected, text)
                    self.assertEqual(len(runs), 2)

if __name__ == '__main__':
    unittest.main()
