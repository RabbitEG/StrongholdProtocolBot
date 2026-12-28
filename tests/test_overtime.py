"""A threshold must agree with a separate, shorter battle at both sides of it."""
import json
import os
import unittest

from stronghold import methods
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_clock import clock_for, COUNTDOWN, BOSS_FPS, BOSS_SPEED
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.overtime import summarize
from stronghold.providers import ToolCall, ModelTurn
from stronghold.report_layout import capture_report
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider
from tests.test_damage_goal import route


def sample(starts, reached=None, lp=40):
    clock = clock_for(dict(remaining_lp=lp))
    n = len(starts)
    row = dict(id=1, plan="测试", x=None, target="fixed", model="L1", window_s=clock["battle_s"],
               seeds=list(range(1,n+1)), comparison_scope=dict(clock=clock, rules={"damage_goal":100}),
               units={"主":dict(skill_times_by_seed=[dict(start=s) for s in starts])})
    if reached is not None:
        row["goal"] = dict(team=dict(trials=n, reached=n-reached.count(None), first_s_by_seed=reached))
    return row


def result(row, **args):
    return summarize(dict(parameters=args, leader_clock=[COUNTDOWN, BOSS_FPS, BOSS_SPEED],
                          battle_rows=[row]))["experiments"][0]["rows"][0]


class OvertimeTests(unittest.TestCase):
    def test_boundary_frame_belongs_to_next_life_point(self):
        row = sample([[179.95],[180],[181.45],[181.5],[]])
        x = result(row, slot="主", casts=1, check_lp=[0,1,2], success_pct=60)
        self.assertEqual([t["reached"] for t in x["checks"]], [1,3,4])
        self.assertEqual((x["min_lp"],x["reached_one_less"],x["reached_at_min"]), (1,1,3))
        self.assertEqual(x["decisive_battle_s"],181.45)
        y = result(row, slot="主", casts=1, success_pct=20)
        self.assertEqual(y["min_lp"],0)
        self.assertIsNone(y["reached_one_less"])
        z = result(row, slot="主", casts=1, success_pct=81)
        self.assertIsNone(z["min_lp"])
        self.assertEqual(z["reached_at_cap"],4)

    def test_two_goals_use_the_same_seed_and_never_drop_failures(self):
        row = sample([[1,179], [1], [1,180], [1,182]], [None,100,184.5,183])
        args = dict(slot="主", casts=2, success_pct=50)
        self.assertEqual(result(row, **args)["min_lp"],1)
        self.assertEqual(result(row, side="team", success_pct=50)["min_lp"],3)
        joint = result(row, side="team", **args)
        self.assertEqual((joint["min_lp"],joint["reached_one_less"],joint["reached_at_min"]), (4,1,2))
        self.assertIsNone(result(row, side="team", slot="主", casts=2)["min_lp"])

    def test_bad_or_out_of_window_evidence_is_not_a_failed_seed(self):
        req = dict(slot="主", casts=1)
        for bad in (dict(casts=True), dict(check_lp=[41]), dict(check_lp=[-1]), dict(check_lp=[True]),
                    dict(slot="另"), dict(casts=0), dict(success_pct=0), dict(side="other"),
                    dict(side="team"), dict(success_pct=101), dict(code="pass")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                result(sample([[0]]), **{**req, **bad})
        for starts in ([[240]], [[.01]], [[2,1]], [[None]], [None]):
            with self.subTest(starts=starts), self.assertRaises(ValueError):
                result(sample(starts), **req)
        row = sample([[1]])
        row["comparison_scope"]["clock"]["boss_round"] = False
        with self.assertRaises(ValueError):
            result(row, **req)
        row = sample([[1]], [None])
        row["goal"]["team"]["reached"] = 1
        with self.assertRaises(ValueError):
            result(row, side="team")

    def test_only_complete_life_intervals_can_be_compared(self):
        row = sample([[180.75]])
        row["comparison_scope"]["clock"] = clock_for(dict(time_s=181))
        row["window_s"] = 181
        partial = result(row, slot="主", casts=1)
        self.assertIsNone(partial["min_lp"])
        self.assertEqual(partial["reached_at_cap"],0)
        with self.assertRaisesRegex(ValueError,"只完整测到"):
            result(row, slot="主", casts=1, check_lp=[1])


def scenario(name="锏", trials=1, **kw):
    return dict(target=dict(kind="fixed", defense=800, resistance=30), seed=1, trials=trials,
                plans=[dict(label="单人", units=[dict(name=name,skill=3,elite=True)])],
                record_skill_times=True, boss_round=True, **kw)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需配置独立上游引擎")
class LiveOvertimeTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()
        cls.store = KnowledgeStore()

    def measured(self, args):
        r = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(r.get("complete"), r.get("error") or r.get("warnings"))
        return dict(r,battle_result_id=1)

    def test_random_joint_goal_matches_two_new_simulations(self):
        args = scenario("逻各斯", trials=4, damage_goal=340000)
        data = self.measured(dict(args,remaining_lp=40))
        output = methods.run_program(dict(method="overtime",inputs=dict(slot="逻各斯",casts=5,
                                     side="team",success_pct=75)),[data],self.store.status(),self.engine)
        self.assertEqual(output.get("execution"),"isolated_python",output)
        point = output["result"]["experiments"][0]["rows"][0]
        self.assertGreater(point["min_lp"],0)
        for delta, key in [(-1,"reached_one_less"),(0,"reached_at_min")]:
            rerun = self.measured(dict(args,remaining_lp=point["min_lp"]+delta))
            f = rerun["plans"][0]["points"][0]["fights"][0]
            observed = sum(len(trace["start"]) >= 5 and damage >= 340000 for trace, damage in
                           zip(f["units"]["逻各斯"]["skill_times_by_seed"],f["team_seed_values"],strict=True))
            self.assertEqual(observed,point[key])
            self.assertEqual(observed >= 3,delta == 0)

    async def test_timing_router_can_measure_and_request_postprocessing_in_one_wave(self):
        question = "领袖轮固定靶防御800法抗30，精锐锏S3单人无装备，种子1，要开出第七次技能，至少留几血？"
        router = TopicRouter(mode="model",model_primary=TracingProvider([
            route("timing",objectives=["skill_time","event_count"])]))
        self.addAsyncCleanup(router.aclose)
        stats = dict(method="overtime",inputs=dict(slot="锏",casts=7,check_lp=[35,36]),include_current_wave=True)
        answer = "种子1里至少留36点加时生命。第七次在233.65战斗秒开启，35点只能打到232.5秒。"
        provider = TracingProvider([ModelTurn("", [ToolCall("calculate_python",json.dumps(stats),"life"),
                                     ToolCall(BATTLE_NAME,json.dumps(scenario()),"battle")],[]),
                                    ModelTurn(answer,[],[])]+[ModelTurn("无法补充。",[],[])]*3)
        bot = Assistant(provider,self.store,router=router,battle_engine=self.engine,
                        public_search=False,allow_python=True,require_numeric_workflow=True)
        with capture_answer_receipt() as rec, capture_report(True) as report:
            reply = await bot.answer(question,"test","synthetic")
        self.assertIn("overtime",provider.requests[0]["instructions"])
        self.assertTrue(any(e["stage"]=="method_run" and e["success"] for e in rec.trace),reply)
        output = next(m for m in provider.requests[1]["history"] if m.get("call_id")=="life")
        row = json.loads(output["output"])["result"]["experiments"][0]["rows"][0]
        self.assertEqual((row["min_lp"],row["decisive_battle_s"]), (36,233.65))
        self.assertEqual([t["reached"] for t in row["checks"]],[0,1])
        self.assertIn("36点",reply)
        self.assertTrue(any(e["stage"]=="verified_answer" for e in rec.trace))
        table = next(t for k,t in report.components.items() if k.startswith("overtime-"))
        self.assertEqual(table["rows"][0][1:], ["36 点","0/1","1/1"])
