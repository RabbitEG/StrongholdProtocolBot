"""Regression coverage for activation evidence and skill-window tasks."""
import copy
import json
import os
import unittest

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine, BATTLE_NAME, normalize_plan_fields
from stronghold.battle_inputs import BattleInputs
from stronghold.observation_grid import ObservationGrid
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_layout import capture_report, compose_report
from stronghold.report_data import capture_charts
from stronghold.routing import TopicRouter
from stronghold.settings import load_config
from stronghold.skill_schedule import ScheduleRequest
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route
from tests.test_requested_battle import request, measured


Q = "精锐逻各斯S3单人无装备，领袖轮固定靶防御1200、法抗50，种子1，120战斗秒内实际开几次？列每次启动、结束和合计生效时长。"
GRID = ("精锐逻各斯S3，单人无装备，同为领袖轮，普通固定靶和领袖固定靶，防御1200、法抗50，"
        "种子1和2，分别打60/120战斗秒，列每个种子的每次开关时间、开几次和覆盖率。")


def query(q=Q):
    s = ScheduleRequest(q, ["逻各斯"], {"逻各斯":(3,)}, ["skill_time","event_count"])
    s.grid = ObservationGrid.parse(q, BattleInputs.parse(q))
    return s


def record(rank="BOSS", seed=1, trials=1):
    # Two different seeded histories. A missing closing event is a right-censored interval.
    r = measured(request(seconds=120,defense=1200,resist=50,seed=seed,trials=trials))
    r.update(battle_result_id=1, rules={}, plans=r["plans"][1:])
    r["clock"]["boss_round"] = True
    r["targets"]["fixed"]["rank"] = rank
    p = r["plans"][0]
    f = p["points"][0]["fights"][0]
    f["panels_first_seed"]["逻各斯"].update(elite=True,skill=dict(activation="MANUAL",number=3,duration_s=30))
    u = f["units"]["逻各斯"]
    samples = ([dict(start=[12.85,61,110.6],end=[42.85,91],opening_extra_sp={"trait":14.15}),
                dict(start=[11.25,61.2,110.45],end=[41.25,91.2])] if rank=="BOSS" else
               [dict(start=[26.95,101.9],end=[56.95])]*2)[:trials]
    u.update(times_first_seed=copy.deepcopy(samples[0]),skill_times_by_seed=samples,
             first_start_s=sum(s['start'][0] for s in samples)/trials,starts_seen=trials)
    return r


class ScheduleTests(unittest.TestCase):
    def test_single_window_clip_and_conflicting_text(self):
        s = query()
        self.assertTrue(s.required)
        res = s.observe(record())
        self.assertFalse(s.reminder())
        self.assertIn("110.6–120（截窗）",res.tables.summary)
        self.assertIn("14.15 技力",res.tables.summary)
        self.assertEqual(res.tables.tables[0]['rows'][0][1:],["3","69.4","57.83%"])
        for text in ("实际开了2次","累计生效48秒。","总覆盖时间为48秒","实际覆盖率为40%。"):
            self.assertTrue(res.conflict(text),text)
        for text in ("120秒内开3次，合计69.4秒。","只按自然回复可开2次。","一共覆盖46.27现实秒", "全程覆盖率约58%"):
            self.assertFalse(res.conflict(text),text)

    def test_wrong_elite_panel_not_accepted(self):
        s=query()
        r=record()
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["逻各斯"]["elite"]=False
        self.assertIsNone(s.observe(r))
        self.assertIn("精锐",s.reminder())

    def test_latest_rank_wins_over_old_schedule_text(self):
        from stronghold.loadout_evidence import Loadouts
        change = "改成普通，其他不变"
        choices = Loadouts.parse(change, {"逻各斯"}, [Q])
        s = ScheduleRequest(Q + change, {"逻各斯"}, {"逻各斯":(3,)}, ["skill_time"], loadouts=choices)
        r = record()
        self.assertIsNone(s.observe(r))
        self.assertIn("普通", s.reminder())
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["逻各斯"]["elite"]=False
        self.assertIsNotNone(s.observe(r))

    def test_mixed_targets_and_times_use_actual_events_across_seeds(self):
        parsed = BattleInputs.parse(GRID)
        self.assertEqual((parsed.fixed,parsed.defense,parsed.resistance),(True,1200,50))
        s=query(GRID)
        s.observe(record(trials=2))
        self.assertIn("2/4",s.reminder())
        wrong = record(rank="NORMAL",trials=2)
        wrong["plans"][0]["roster"][0]["items"]=["装备"]
        s.observe(wrong)
        s.observe(record(rank="NORMAL",seed=21,trials=2))
        self.assertIn("2/4",s.reminder())
        b=s.observe(record(rank="NORMAL",trials=2))
        self.assertEqual(s.reminder(),"")
        rows=b.tables.tables[0]['rows']
        self.assertEqual(len(rows),8)
        self.assertEqual([r[2] for r in rows],["30","30","48.1","48.1","30","30","69.4","69.55"])
        self.assertIn("普通靶",rows[0][0])
        self.assertIn("领袖靶",rows[-1][0])
        self.assertNotIn("110.6",b.tables.tables[1]['rows'][4][1])

    def test_uncertain_or_wrong_evidence_is_not_a_complete_cycle(self):
        for kind in ("clock","missing","mismatch","early","slot","order","open","warnings","wrong_num"):
            with self.subTest(kind=kind):
                r=record(trials=2)
                p=r["plans"][0]
                u=p["points"][0]["fights"][0]["units"]["逻各斯"]
                second=u["skill_times_by_seed"][1]
                if kind=="clock": r["clock"]["boss_round"]=False
                if kind=="missing": del u["skill_times_by_seed"]
                if kind=="mismatch": u["times_first_seed"]["start"][0]=11.1
                if kind=="early": second["end"][0]=11
                if kind=="slot": p["roster"][0]["skillIndex"]=0
                if kind=="order": second["start"].reverse()
                if kind=="open": second["end"].pop()
                if kind=="warnings": r["warnings"]=["bad"]
                if kind=="wrong_num": u["skill_stats"]={"casts":1}
                s=query()
                self.assertIsNone(s.observe(r))
                self.assertTrue(s.reminder())

    def test_manual_hypotheses_and_generic_counts_do_not_force_engine(self):
        self.assertFalse(query("假设只按自然回复，逻各斯S3在固定靶120秒内开几次？").required)
        self.assertFalse(ScheduleRequest("需要几次普通攻击？",{"甲"},{},{"event_count"}).enabled)

    def test_nested_clock_is_normalized_without_mutation(self):
        a={"target":dict(kind="fixed",boss_round=False,leader_threshold=True)}
        b=normalize_plan_fields(a)
        self.assertFalse(b["boss_round"])
        self.assertNotIn("boss_round",b["target"])
        self.assertIn("boss_round",a["target"])
        with self.assertRaises(ValueError):
            normalize_plan_fields(dict(a,boss_round=True))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
class TimingDelivery(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine=BattleEngine.configured()

    async def ask(self,q,decision,turns):
        router=TopicRouter(mode="model",model_primary=TracingProvider([decision]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider(turns+[ModelTurn("资料还不全。",[],[])]*4)
        app=Assistant(provider,KnowledgeStore(),router=router,battle_engine=self.engine,
                      public_search=False,allow_python=True,require_numeric_workflow=True)
        with capture_answer_receipt() as rec,capture_report(True) as report,capture_charts() as charts:
            answer=await app.answer(q,"test","synthetic")
            _,_,sections=compose_report(report,q,answer,charts)
            self.charts=list(charts)
        self.trace=rec.trace
        self.answer=answer
        self.verified=any(e["stage"]=="verified_answer" for e in rec.trace)
        self.tables=[s for s in sections if s["kind"]=="table"]

    def scenario(self,boss=True,trials=1):
        args=dict(plans=[dict(label="实测",units=[dict(name="逻各斯",skill=3)])],
                  target=dict(kind="fixed",defense=1200,resistance=50,leader_threshold=boss),
                  seed=1,trials=trials,boss_round=True,time_s=120)
        return ToolCall(BATTLE_NAME,json.dumps(args),str(boss))

    async def test_real_seed_correction_and_no_unrelated_damage(self):
        d=route("timing",topic="arknights_numeric",objectives=["skill_time","event_count"])
        await self.ask(Q,d,[ModelTurn("",[self.scenario()],[]),
                            ModelTurn("实际开启2次，累计生效48秒。",[],[]),
                            ModelTurn("共开3次，合计生效69.4秒。",[],[])])
        self.assertTrue(self.verified,self.answer)
        self.assertTrue(any(e['stage']=='damage_conflict' for e in self.trace))
        self.assertIn("69.4",self.answer)
        self.assertEqual([t["id"] for t in self.tables],["measured-skill-uptime","measured-skill-events"])
        self.assertFalse(self.charts)

    async def test_same_unit_different_enemy_ranks(self):
        d=route("timing",compare=True,objectives=["skill_time","overlap","event_count"])
        await self.ask(GRID,d,[ModelTurn("",[self.scenario(True,2)],[]),ModelTurn("都算完了。",[],[])])
        self.assertFalse(self.verified)
        self.assertIn("普通靶",self.answer)
        self.assertIn("2/4",self.answer)
        await self.ask(GRID,d,[ModelTurn("",[self.scenario(False,2),self.scenario(True,2)],[]),
                               ModelTurn("前60秒两靶均只开一次。",[],[])])
        self.assertTrue(self.verified,self.answer)
        self.assertEqual(len(self.tables[0]["rows"]),8)
        self.assertIn("69.55",str(self.tables[0]["rows"]))

    async def test_wrong_sp_input_rejected_then_corrected(self):
        def sp(cost,initial):
            kw=dict(required_sp=cost,current_sp=initial,recovery_type="natural")
            return ModelTurn("",[ToolCall("calculate_sp_readiness",json.dumps(kw),str(cost))],[])
        await self.ask("精锐克莱门莎S3首开要多久？",route("timing",objectives=["skill_time"]),
                       [sp(50,0),sp(45,28),ModelTurn("需要17秒。",[],[])])
        calls=[e['success'] for e in self.trace if e.get("tool")=="calculate_sp_readiness"]
        self.assertEqual(calls,[False,True])
        self.assertTrue(self.verified,self.answer)

    async def test_non_attacking_support_only_exempt_for_timing(self):
        args=dict(plans=[dict(label="实测",units=[dict(name="浊心斯卡蒂",skill=2,elite=True)])],
                  target=dict(kind="fixed"), seed=1,trials=1,boss_round=True,time_s=120)
        damage=self.engine.run(BATTLE_NAME,dict(args,record_skill_times=True))
        self.assertFalse(damage["complete"])
        self.assertIn("未观察到命中",str(damage["warnings"]))
        await self.ask("精锐浊心斯卡蒂S2单人无装备，领袖轮固定靶120战斗秒内实际开几次？覆盖多久？",
                       route("timing",objectives=["skill_time","event_count"]),
                       [ModelTurn("",[ToolCall(BATTLE_NAME,json.dumps(args),"t")],[]),
                        ModelTurn("共开1次，累计生效56.05秒。",[],[])])
        self.assertTrue(self.verified,self.answer)
        self.assertIn("63.95–120（截窗）",str(self.tables))
        self.assertFalse(self.charts)

    async def test_multi_support_axis_report_preserves_overlap_only(self):
        from tests.test_skill_axis import args
        await self.ask("浊心斯卡蒂和魔王对克莱门莎的技能轴，比较普通和精锐的组合，至少一个辅助覆盖多久？",
                       route("timing",compare=True,objectives=["overlap","union"]),
                       [ModelTurn("",[ToolCall(BATTLE_NAME,json.dumps(args()),"axis")],[]),
                        ModelTurn("看表内的覆盖秒数。",[],[])])
        self.assertTrue(self.verified,self.answer)
        self.assertIn("重叠秒",str(self.tables))
        self.assertNotIn("累计伤害",str(self.tables))
        self.assertFalse(self.charts)
