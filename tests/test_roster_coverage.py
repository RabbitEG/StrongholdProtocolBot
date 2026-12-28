from contextlib import closing
from itertools import combinations
import json
import unittest

from stronghold.assistant import Assistant
from stronghold.ban_codes import CORE, ADDON, match_scope
from stronghold.match_pool import match_pool
from stronghold.pool_query import query_pool
from stronghold.pool_state import snapshot
from stronghold.report_components import build_components
from stronghold.roster_coverage import NAME, plan_roster_coverage
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_match_selection as harness
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_pool_query import operators, event
from tests.test_qq import MEMBER
from tests.test_route_paths import response


SNOW = "角峰 锏 耶拉 灵知 野鬃 初雪 魔王".split()
SIMILAR = "角峰 灵知 耶拉 初雪 砾 锏 魔王".split()
FIRE = "拜松 余 黍 老鲤 佩佩".split()


class IndependentCoverage(unittest.TestCase):
    def test_teams_cross_checked_against_pool_queries(self):
        teams = [SNOW, SIMILAR, FIRE]
        r = plan_roster_coverage(rosters=teams,max_teams=2,anchor=1)
        events = {str(i):event(operators(names=t),relation="all") for i,t in enumerate(teams,1)}
        events["共存"]=event(operators(names=list(set(SNOW+FIRE))),relation="all")
        actual = query_pool(KnowledgeStore(),dict(events=events))["events"]
        for i,entry in enumerate(r["individual"],1):
            self.assertEqual(actual[str(i)]["mass_numerator"],entry["draws"])
        self.assertEqual(r["chosen"],[1,3])
        self.assertEqual(r["best"]["draws"],actual["1"]["mass_numerator"]+actual["3"]["mass_numerator"]
                         -actual["共存"]["mass_numerator"])
        self.assertEqual([c["draws"] for c in r["unique_coverage"]],[23100,23100])
        self.assertEqual(r["best"]["draws"],48972)
        self.assertEqual(build_components(NAME,r)[0]["rows"][1][-1],"23,100")
        for i in r["unique_coverage"]:
            with match_scope(i["example"]):
                seen=plan_roster_coverage(rosters=teams,anchor=1)
                self.assertEqual(set(seen["also_check"]["available"]) & {1,3},{i["index"]})
        reduced=plan_roster_coverage(rosters=teams[:2],max_teams=2)
        self.assertEqual((len(reduced["chosen"]),reduced["tie_count"]),(1,2))

    def test_harmony_multi_membership_and_conditional_replay(self):
        with match_scope("AHAA"):
            r=plan_roster_coverage(rosters=[SNOW],backup_slots=2)
        self.assertEqual((r["base"]["draws"],r["extra"]["draws"],r["best"]["draws"]),(25872,16170,42042))
        self.assertEqual(r["thresholds"],{"谢拉格":6,"卡西米尔":3})
        self.assertEqual(r["chosen"],["薇薇安娜"])
        self.assertEqual(r["also_check"],dict(code="AHAA",full=False,swaps=[dict(add="薇薇安娜",drop="野鬃")]))
        self.assertEqual(build_components(NAME,r)[0]["rows"][0][:3],["薇薇安娜","野鬃","16,170"])
        for opts in [dict(keep=["野鬃"]),dict(candidates=["砾","瑕光"]),dict(candidates=[])]:
            answer=plan_roster_coverage(rosters=[SNOW],backup_slots=2,**opts)
            self.assertEqual(answer["chosen"],[])
            self.assertEqual(answer["base"],answer["best"])
        self.assertEqual(plan_roster_coverage(rosters=[SNOW],backup_slots=1,level=5)["best"]["draws"],0)

    def test_two_substitutes_overlapping_on_the_same_draw(self):
        team="W 砾 拜松 余 初雪".split()
        fresh="棘刺 耶拉 艾丽妮 伊桑 引星棘刺".split()
        r=plan_roster_coverage(rosters=[team],backup_slots=2,candidates=fresh)
        self.assertEqual(set(r["chosen"]),{"耶拉","伊桑"})
        self.assertEqual(r["thresholds"],{})
        self.assertEqual(sum(x["draws"] for x in r["swaps"]),30772)
        self.assertEqual(r["extra"]["draws"],20090)
        # Enumerate ACTIVE covenants, count only one missing name. No bitsets,
        # banned groups, or flattened sums across overlapping repairs.
        visible = {o["name"]:set(o["covenants"]) for o in snapshot()["operators"]}
        relevant = {k:visible[k].intersection(CORE) or visible[k] for k in team+fresh}
        counts = {pair:0 for pair in combinations(fresh,2)}
        for major in combinations(CORE,5):
            standby = set(major)
            for minor in combinations(ADDON,6):
                live = standby.union(minor)
                if sum(not relevant[k].isdisjoint(live) for k in team)!=len(team)-1:
                    continue
                for pair in counts:
                    if any(not relevant[k].isdisjoint(live) for k in pair):
                        counts[pair]+=1
        self.assertEqual(max(counts.values()),r["extra"]["draws"])
        self.assertEqual(set(max(counts,key=counts.get)),set(r["chosen"]))
        for swap in r["swaps"]:
            match=match_pool(None,swap["example"],None,6,None)
            blocked={row["name"] for row in match.rows if match.blocked(row)}
            self.assertEqual(set(team)&blocked,{swap["drop"]})
            self.assertNotIn(swap["add"],blocked)

    def test_boundaries_and_incompatible_conditions(self):
        x=plan_roster_coverage(rosters=[["魔王"],SNOW,FIRE],max_teams=3)
        self.assertEqual(x["chosen"],[1])
        self.assertEqual(x["best"]["probability"],1)
        self.assertIsNone(x["miss_example"])
        for bad in [dict(rosters=[]),dict(rosters=[[]]),dict(rosters=[["重岳"]]),dict(rosters=[SNOW+["锏"]]),
                    dict(rosters=[SNOW]*21),dict(level=True),dict(backup_slots=0),dict(max_teams=4),dict(anchor=2),
                    dict(keep=["锏"]),dict(backup_slots=1,keep=["拜松"]),dict(backup_slots=1,candidates=["锏"]),
                    dict(backup_slots=1,max_teams=1),dict(backup_slots=1,rosters=[SNOW,FIRE])]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                plan_roster_coverage(**dict(dict(rosters=[SNOW]),**bad))


class CoverageChat(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def test_personal_library_skips_reinforcements_never_calls_model(self):
        for name,team in (("雪队",SNOW),("雪二",SIMILAR),("炎队",FIRE),("外援",["重岳"])):
            await self.send("/team save "+name+" "+" ".join(team))
        await self.send("/team save 雪队 魔王",MEMBER+1)
        msg=await self.send("/team cover 2 雪队")
        self.assertIn("42.06%",msg)
        self.assertIn("炎队",msg)
        self.assertIn("外援",msg)
        self.assertIn("100.00%",await self.send("/team cover",MEMBER+1))
        self.assertNotIn("炎队",await self.send("/team cover",MEMBER+1))
        bench=await self.send("/team bench 雪队 2")
        self.assertIn("36.11%",bench)
        self.assertIn("薇薇安娜",bench)
        self.assertIn("必留队含外援",await self.send("/team cover 2 外援"))
        self.assertIn("最多",msg)
        await self.send("/ban use AAAA")
        self.assertEqual(await self.send("/team cover 2 雪队"),msg)
        self.assertIn("36.11%",await self.send("/team bench T1.OKBGKUL7B6HOO2I",MEMBER+1))
        self.assertFalse(self.asked)
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("select count(*) from answer_tasks").fetchone()[0],0)
            self.assertEqual(db.execute("select count(*) from player_teams").fetchone()[0],5)


class CoverageAsk(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_ask_and_followup_with_held_draw(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["pool","calculation"],compare=True),response(paths=["pool"],followup=True,compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([
            call(NAME,rosters=[SNOW,FIRE],max_teams=2,anchor=1),
            reply("雪队与炎队各有22.22%的开局全员留池。两队一起准备，至少一队全员留池的比例为42.06%。"),
            call(NAME,rosters=[SNOW],backup_slots=1),
            reply("练薇薇安娜，原队全留为22.22%，允许替补后为36.11%。AHAA 这局换下野鬃就能保住六谢三卡。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 炎 "+" ".join(FIRE))
            await self.post("/ask -队 T1.OKBGKUL7B6HOO2I -对照 炎 开局前两队都练，至少一队能全员留池的概率多少？分开呢？")
            self.assertIn("42.06%",self.last())
            await self.post("/ban use AHAA")
            await self.post("/follow -局 只给甲队多练一个替补，谁能多救最多开局还保核心档？这把能用吗？")
            self.assertIn("36.11%",self.last())
        for i in range(2):
            self.assertEqual(self.store.get(i+1).stage,"complete")
            first,final=provider.requests[2*i:2*i+2]
            self.assertIn(NAME,{tool["name"] for tool in first["tools"]})
            data=json.loads(next(row["output"] for row in reversed(final["history"])
                                 if row.get("call_id")==NAME and "output" in row))
            self.assertEqual(data["best"]["draws"],[48972,42042][i])
            if i:
                self.assertEqual(data["also_check"]["swaps"][0]["add"],"薇薇安娜")
