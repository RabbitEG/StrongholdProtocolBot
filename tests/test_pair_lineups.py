"""Two cooperating boards. Local temporary databases, no real chat or model."""
import json
from itertools import combinations,product
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.ban_codes import match_scope
from stronghold.pair_lineups import NAME, plan_pair_lineups
from stronghold.pool_state import snapshot
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


BASE = dict(owned="角峰 锏 耶拉 灵知 野鬃 初雪".split(), slots=1, targets={"谢拉格":6, "卡西米尔":3})


def request(**overrides):
    return dict(dict(a=BASE,b=dict(BASE,slots=2),scarce=["魔王"]),**overrides)


class JointBoards(unittest.TestCase):
    def test_last_copy_allocated_to_the_shorter_board(self):
        with match_scope("MATK"):
            result=run_local_tool(NAME,request(),store=KnowledgeStore())
        best=result["best"]
        self.assertEqual((best["additions"],best["cost"]),(3,10))
        self.assertEqual((best["a"]["buy"],best["b"]["buy"]),(["魔王"],["历阵锐枪芬","哈洛德"]))
        for key in ("a","b"):
            self.assertEqual(best[key]["counts"],BASE["targets"])
        case=result["compare"][0]
        self.assertEqual(case["a"],best)
        self.assertFalse(case["b"]["feasible"] or case["neither"]["feasible"])
        rows=build_components(NAME,result)[0]["rows"]
        self.assertIn(["甲拿魔王","魔王（4）","历阵锐枪芬、哈洛德（6）","10"],rows)
        self.assertIn(["乙拿魔王","—","—","无法同开"],rows)

    def test_individually_feasible_can_still_clash(self):
        for b in (BASE,dict(BASE,slots=2,budget=5),dict(BASE,slots=2,candidates=["魔王","哈洛德"])):
            r=plan_pair_lineups(**request(b=b,ban_code="MATK"))
            self.assertFalse(r["best"]["feasible"])
            self.assertIn("必须新买魔王",r["reason"])
            for side in r["sides"].values():
                self.assertTrue(side["feasible_alone"])
                self.assertEqual(side["needs"],["魔王"])
        free=plan_pair_lineups(**request(b=BASE,scarce=[],ban_code="MATK"))
        self.assertEqual(free["best"]["cost"],8)

    def test_held_copies_are_sunk_and_both_can_skip_the_contested_piece(self):
        small=dict(owned=["角峰","耶拉"],targets={"谢拉格":3},slots=1)
        r=plan_pair_lineups(**request(a=small,b=small,ban_code="MATK"))
        self.assertEqual(r["best"],r["compare"][0]["neither"])
        self.assertEqual([r["compare"][0][k]["cost"] for k in ("a","b","neither")],[7,7,6])
        a=dict(owned=["魔王","角峰","耶拉"],slots=0,targets={"谢拉格":3},budget=0)
        r=plan_pair_lineups(**request(a=a,b=BASE,ban_code="MATK"))
        self.assertEqual(r["best"]["a"]["buy"],[])
        self.assertEqual(r["best"]["b"]["buy"],["魔王"])
        self.assertIn("已经上阵",r["sides"]["a"]["blocked"]["魔王"])

    def test_multiple_reservations_against_all_small_products(self):
        # MATK leaves all of these ordinary recruits at six. Count raw memberships independently.
        data=snapshot()
        rows={r["name"]:r for r in data["operators"]}
        people="魔王 哈洛德 初雪 砾 历阵锐枪芬 极光".split()
        owned="角峰 锏 耶拉 灵知 野鬃".split()
        def enumerate_buys(available,budget):
            for k in range(4):
                for picked in combinations(available,k):
                    cost=sum(data["ultimate_shop"]["buy_prices"][str(rows[n]["tier"])] for n in picked)
                    if cost>budget:continue
                    if all(sum(bond in rows[n]["covenants"] for n in owned+list(picked))+int("魔王" in picked)>=goal
                           for bond,goal in BASE["targets"].items()):
                        yield set(picked),cost
        for scarce,budget,exclude in product([["魔王","初雪"],people[:3],people],(7,9,12),([],["极光"])):
            a=dict(BASE,owned=owned,slots=3,candidates=people)
            b=dict(a,budget=budget,exclude=exclude)
            answer=plan_pair_lineups(a=a,b=b,scarce=scarce,ban_code="MATK")
            all_pairs=[(x,y,(len(x)+len(y),u+v)) for x,u in enumerate_buys(people,12)
                       for y,v in enumerate_buys([n for n in people if n not in exclude],budget) if not x&y&set(scarce)]
            def verify(actual, scores):
                self.assertEqual(actual["feasible"],bool(scores))
                if scores:self.assertEqual((actual["additions"],actual["cost"]),min(scores))
            verify(answer["best"],[v for x,y,v in all_pairs])
            for c in answer["compare"]:
                for who in ("a","b","neither"):
                    verify(c[who],[v for x,y,v in all_pairs if
                                   ("a" if c["name"] in x else "b" if c["name"] in y else "neither")==who])

    def test_require_complete_match_and_apply_level_exclusions_and_limits(self):
        r=plan_pair_lineups(**request(ban_code="MATK",a=dict(BASE,level=5)))
        self.assertIn("甲单独",r["reason"])
        self.assertIn("超过",r["sides"]["a"]["blocked"]["魔王"])
        with self.assertRaisesRegex(ValueError,"禁用"):
            plan_pair_lineups(**request())
        with match_scope("MATK"):
            for bad in [dict(ban_code="AAAA"),dict(scarce=["魔王","魔王"]),dict(scarce=["锏"]*9),
                        dict(a=dict(BASE,budget=True)),dict(b=dict(BASE,slots=3)),dict(b=dict(BASE,level=0)),
                        dict(a=dict(BASE,targets={"奇迹":3})),dict(b=dict(BASE,transfer={})),
                        dict(a=dict(BASE,exclude=["初雪"])),dict(a=dict(BASE,candidates=["重岳"]))]:
                with self.subTest(bad=bad),self.assertRaises(ValueError):
                    plan_pair_lineups(**request(**bad))


class PairChat(unittest.IsolatedAsyncioTestCase):
    setUp=durable.DurableQQTest.setUp
    service=durable.DurableQQTest.service
    post=durable.DurableQQTest.post
    bridge=durable.DurableQQTest.bridge
    last=durable.DurableQQTest.last

    async def test_two_saved_lists_and_match_followup(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["pool","calculation"],compare=True),response(paths=["pool"],followup=True,compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([
            call(NAME,**request()),reply("魔王留给甲花4块。乙拿历阵锐枪芬和哈洛德花6块，两边都能开六谢三卡。"),
            call(NAME,**request(b=dict(BASE,slots=2,budget=5))),reply("乙只有5块时，两边都得买魔王。只剩一份就没法同时开约。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 雪 "+" ".join(BASE["owned"]))
            await self.post("/ban use MATK")
            await self.post("/ask -局 -队 雪 -对照 雪 两边都要六谢三卡，各自六本。甲空一格，乙空两格，最后一张魔王让给谁？两边还要买谁？")
            self.assertIn("魔王留给甲",self.last())
            await self.post("/follow -局 乙只有5块买牌，还能同时开吗？")
            self.assertIn("没法同时",self.last())
        for i in (0,1):
            self.assertEqual(self.store.get(i+1).stage,"complete")
            first,final=provider.requests[2*i:2*i+2]
            self.assertIn(NAME,{t["name"] for t in first["tools"]})
            data=json.loads(next(e["output"] for e in reversed(final["history"])
                                 if e.get("call_id")==NAME and "output" in e))
            self.assertEqual((data["ban_code"],data["best"]["feasible"]),("MATK",i==0))
