"""One unopened or revealed coupon, down to the ordering of two reward clicks."""
import json
from itertools import combinations
from math import comb
import unittest

from stronghold.assistant import Assistant, run_local_tool, _computed_cases
from stronghold.coupon import NAME, plan_coupon as plan
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response

HELM="天马之盔"
SPEAR="天马之枪"
SCOPE="精准狙击镜"
WATCH="可靠怀表"
SHOW=[SPEAR,HELM,WATCH,SCOPE,"随身身份牌","盟约之币"]
BOTH=[dict(name="角峰",equipped=[HELM]),dict(name="锏",want=["天马之耀"])]


def opened(**extra):
    return dict(dict(levels=[6],grade="金",shown=SHOW,wearers=BOTH),**extra)


class Coupon(unittest.TestCase):
    def test_lower_level_can_be_better_than_level_six(self):
        args=dict(levels=[4,5,6],grade="对比",targets=[["狙击镜"],[WATCH]])
        result=run_local_tool(NAME,args)
        self.assertEqual(result["targets"],[[SCOPE],[WATCH]])
        self.assertEqual([r["pool"] for r in result["rows"]],[43,43,55,55,61,61])
        for i,r in enumerate(result["rows"]):
            n,k=r["pool"],(3,6)[i%2]
            self.assertEqual((r["wins"],r["total"]),(comb(n,k)-comb(n-2,k),comb(n,k)))
        self.assertEqual(build_components(NAME,result)[0]["rows"][0][2],"13.62%")
        _,cases=_computed_cases(NAME,json.dumps(args),result,timeline_required=False,window_required=False)
        self.assertEqual(len(cases),6)

    def test_both_items_not_just_some_and_no_duplicates_in_a_menu(self):
        args=dict(levels=[4,6],grade="对比",targets=[[SCOPE,WATCH]])
        rows=plan(**args)["rows"]
        self.assertEqual([r["fraction"] for r in rows],["0","5/301","0","1/122"])
        self.assertIn("只能拿一件",rows[0]["reason"])
        self.assertEqual(plan(**args,occupied=4)["rows"][1]["wins"],0)
        self.assertEqual(plan(levels=[6],grade="金",wearers=[dict(name="锏",want=["金"+SCOPE])])["rows"][0]["wins"],0)
        r=plan(levels=[6],grade="金",wearers=[dict(name="锏",want=["金"+SCOPE])],reserve=[SCOPE])
        self.assertEqual(r["rows"][0]["fraction"],"6/61")

    def test_depletion_keeps_the_original_denominator(self):
        rows=plan(levels=[4,5],targets=[[WATCH],[HELM]],depleted=[WATCH])["rows"]
        self.assertIn("拿空",rows[0]["reason"])
        self.assertEqual((rows[1]["available"],rows[1]["fraction"]),(54,"3/55"))
        self.assertEqual(plan(levels=[4],targets=[[WATCH]],depleted=[SCOPE])["rows"][0]["fraction"],"3/43")
        self.assertIn("解锁",plan(levels=[5],targets=[[SPEAR]])["rows"][0]["reason"])
        self.assertEqual(plan(**opened(targets=[[WATCH]],wearers=None,shown=[WATCH]))["plan"]["indices"],[1])

    def test_intersecting_pairs_and_singles_have_no_double_count(self):
        pool=["维式重锤","坚守盾牌","盟约之币","随身身份牌","源石溶剂","虹彩活血饮料","雪祀之衣"]
        for n in range(1,6):
            groups=[[pool[0],pool[1]],[pool[1],pool[2]],[pool[2],pool[3]],[pool[3],pool[0]],[pool[4]]][:n]
            for blocked in ([],pool[1:3]):
                r=plan(levels=[1],targets=groups,depleted=blocked,grade="对比")
                for row in r["rows"]:
                    hit=sum(any(len(g)<=row["picks"] and set(g)<=set(menu).difference(blocked) for g in groups)
                            for menu in combinations(pool,row["draw"]))
                    self.assertEqual(row["wins"],hit)

    def test_worn_component_keep_original_versus_put_back(self):
        result=plan(**opened())
        safe,strip=result["openings"]
        self.assertEqual(result["plan"]["indices"],[2,1])
        self.assertTrue(safe["steps"][1]["spare_first"])
        self.assertEqual(safe["equip_after"],{"锏":["天马之耀"]})
        self.assertEqual(strip["steps"][0]["lost_by"],"角峰")
        self.assertEqual(strip["equip_after"]["角峰"],[HELM])
        self.assertEqual(strip["final"],safe["final"])
        table,=build_components(NAME,result)
        self.assertEqual(table["rows"][1][1],"角峰的天马之盔")
        self.assertEqual(table["rows"][0][0],"第2格拿天马之盔 → 第1格拿天马之枪")
        kept=plan(**opened(keep_on=["角峰"]))
        self.assertEqual([x["indices"] for x in kept["openings"]],[[2,1]])
        odds=plan(**opened(shown=None,levels=[5,6],grade="对比",keep_on=["角峰"]))
        self.assertEqual([r["fraction"] for r in odds["rows"]],["0","0","0","1/122"])

    def test_equip_between_clicks_or_merge_a_spare_to_free_a_slot(self):
        opts=opened(occupied=4,wearers=[dict(name="锏",want=[SCOPE,WATCH])])
        r=plan(**opts)
        for path in r["openings"]:
            self.assertEqual(path["between"],{"name":"锏","equip":path["take"][0]})
            self.assertEqual(path["equip_after"],{"锏":[path["take"][1]]})
        self.assertIn("锏穿",build_components(NAME,r)[0]["rows"][0][0])
        upgraded=plan(**opened(occupied=3,reserve=[SCOPE],wearers=[dict(name="锏",want=["金"+SCOPE,WATCH])]))
        self.assertEqual(upgraded["plan"]["indices"],[4,3])
        self.assertNotIn("between",upgraded["plan"])
        self.assertTrue(upgraded["plan"]["steps"][0]["used_reserve"])
        replace=plan(**opened(occupied=4))
        self.assertEqual(replace["plan"]["indices"],[1,2])
        self.assertEqual(replace["plan"]["between"],{"name":"锏","equip":"天马之耀"})
        self.assertEqual(replace["plan"]["equip_after"],{"角峰":[HELM]})
        blocked=plan(**opened(occupied=4,keep_on=["角峰"]))
        self.assertIsNone(blocked["plan"])
        self.assertIn("不能凑齐",build_components(NAME,blocked)[0]["rows"][0][0])

    def test_already_owned_and_unsupported_stock(self):
        goal=[dict(name="初雪",want=[WATCH])]
        r=plan(levels=[4],wearers=goal,reserve=[WATCH])
        self.assertEqual(r["rows"][0]["fraction"],"1")
        self.assertEqual(r["rows"][0]["plan"]["take"],[])
        ready=plan(**opened(wearers=goal,reserve=[WATCH]))
        self.assertEqual(ready["openings"],[])
        self.assertIn("无需再拿",build_components(NAME,ready)[0]["rows"][0][0])
        with self.assertRaisesRegex(ValueError,"无法确认"):
            plan(**opened(wearers=[*BOTH,dict(name="乙",equipped=[HELM])]))

    def test_bad_inputs(self):
        for opts in [dict(levels=[True]),dict(levels=[]),dict(levels=[6,6]),dict(levels=[7]),dict(levels=[5]),
                     dict(grade="对比"),dict(grade="普通"),dict(grade="未知"),dict(shown=[SCOPE,"狙击镜"]),
                     dict(shown=[SCOPE]*7),dict(shown=["战栗维式重锤"]),dict(shown=[{}]),dict(occupied=5),
                     dict(occupied=False),dict(occupied=4,reserve=[WATCH]),dict(depleted=[]),dict(keep_on=["没人"]),
                     dict(targets=[["狙击镜"]]),dict(wearers=None),dict(wearers=[dict(name="大丑")])]:
            with self.subTest(opts=opts),self.assertRaises(ValueError):
                plan(**opened(**opts))
        for target in [[],[[]],[[WATCH]*2],[[WATCH]*3],[[HELM]]*13,[["天马之耀"]],[["金狙击镜"]],"怀表"]:
            with self.subTest(target=target),self.assertRaises(ValueError):
                plan(levels=[5],targets=target)


class CouponChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_before_leveling_and_revealed_coupon(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["shop"],compare=True),response(paths=["calculation"],followup=True,compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([
            call(NAME,levels=[4,6],targets=[["狙击镜"],[WATCH]]),
            reply("四本开。按社区引擎，普通券三选一，出现其中任一件的机会约13.62%，六本只有9.67%。"),
            call(NAME,**opened(occupied=4,wearers=[dict(name="锏",want=["狙击镜",WATCH])])),
            reply("先点第3格可靠怀表，让锏穿上腾格，再点第4格精准狙击镜给锏。反过来先穿镜子也行。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ask 四本有一张普通促销券，狙击镜或可靠怀表都行。现在开还是升六再开？")
            self.assertIn("13.62%",self.last())
            await self.post("/follow 实际升六后开了金券，依次是天马之枪、天马之盔、可靠怀表、精准狙击镜、随身身份牌和盟约之币。开完装备区只空一格，锏空装，怎么让他两件都穿上？")
            self.assertIn("腾格",self.last())
        for i in range(2):
            self.assertEqual(self.store.get(i+1).stage,"complete")
            first,last=provider.requests[2*i:2*i+2]
            self.assertIn(NAME,{tool["name"] for tool in first["tools"]})
            data=json.loads(next(row["output"] for row in reversed(last["history"])
                                 if row.get("call_id")==NAME and "output" in row))
            if i==0:
                self.assertEqual(data["rows"][0]["fraction"],"41/301")
            else:
                self.assertEqual(data["plan"]["indices"],[3,4])
                self.assertEqual(data["plan"]["between"],{"name":"锏","equip":WATCH})
