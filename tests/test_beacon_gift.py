import json
import unittest

from stronghold.assistant import Assistant
from stronghold.beacon_gift import NAME, plan_beacon_gift
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_metric_routing import call, reply
from tests.test_route_paths import response


def example(**overrides):
    return dict(dict(carrier="锏",elite=True,want="乙",mates=[
        dict(board=["角峰","耶拉"]), dict(board=["初雪","野鬃"],hand=["魔王"])]),**overrides)


class BeaconGift(unittest.TestCase):
    def test_harmony_changes_two_scores_but_no_empty_family(self):
        r=plan_beacon_gift(**example())
        self.assertEqual([t["score"] for t in r["teams"]],[2,2])
        self.assertEqual(r["leaders"],["甲","乙"])
        self.assertIn("精锐",r["delivery"])
        self.assertEqual((r["adjust"]["before"],r["adjust"]["best"]),(.5,1))
        move=r["adjust"]["moves"][0]
        self.assertEqual((move["team"],move["add"],move["drop"]),("乙","魔王",None))
        self.assertEqual(move["counts"],{"卡西米尔":2,"谢拉格":2,"莱塔尼亚":0})
        tables=build_components(NAME,r)
        self.assertEqual(tables[0]["rows"][0],["甲","0","2","0","2","50.00%"])
        self.assertEqual(tables[1]["rows"][0],["乙","—","魔王","4"])

    def test_hand_and_deployed_deduplicate_per_bond(self):
        for carrier,member,other in (("耶拉","星源","阿米娅"),("老鲤","锡人","山"),("渡桥","空弦","寒檀")):
            r=plan_beacon_gift(carrier=carrier,mates=[dict(board=[member],hand=[member]),
                                                     dict(board=[],hand=[member,other])])
            self.assertEqual([t["score"] for t in r["teams"]],[1,2])
            self.assertEqual(r["leaders"],["乙"])
        self.assertEqual(plan_beacon_gift(carrier="角峰",mates=[dict(board=[],hand=["拜松"])])["teams"][0]["score"],0)
        both=plan_beacon_gift(carrier="角峰",mates=[dict(board=["角峰"])])
        self.assertEqual(both["teams"][0]["score"],2)

    def test_no_receiver_final_round_and_lost_teammate(self):
        for args in (dict(mates=[],want=None),dict(round_no=15)):
            r=plan_beacon_gift(**example(**args))
            self.assertFalse(r["leaders"])
            self.assertTrue(r["reason"])
            self.assertNotIn("adjust",r)
            self.assertFalse(build_components(NAME,r))
        teams=[dict(board=["角峰"]),dict(board=["野鬃"]),dict(board=["拜松"])]
        r=plan_beacon_gift(carrier="锏",mates=teams,eliminated=["甲"])
        self.assertEqual(r["after_elimination"]["probability"],{"甲":0,"乙":1,"丙":0})
        r=plan_beacon_gift(carrier="锏",mates=teams,eliminated=["乙","甲"])
        self.assertEqual(r["after_elimination"]["probability"]["丙"],1)
        r=plan_beacon_gift(carrier="锏",mates=teams,eliminated=["甲","丙","乙"])
        self.assertEqual(r["after_elimination"]["missed"],1)
        r=plan_beacon_gift(carrier="锏",mates=[dict(board=[]) for _ in range(3)])
        self.assertEqual([t["probability"] for t in r["teams"]],[1/3]*3)

    def test_freeze_preserve_and_capacity(self):
        args=example()
        a,b=args["mates"]
        a["keep"]=["角峰","耶拉"]
        b["fixed"]=True
        r=plan_beacon_gift(**args)
        self.assertEqual(r["adjust"]["tried"],0)
        b.update(fixed=False,board=["初雪","野鬃","山","黍","余","锡人","佩佩","拜松"])
        r=plan_beacon_gift(**args)
        self.assertEqual(r["adjust"]["best"],1)
        self.assertTrue(all(m["drop"] and m["add"]=="魔王" for m in r["adjust"]["moves"]))
        a=dict(board=["角峰"],hand=["黍","余","锡人","拜松","山","棘刺","老鲤","凛御银灰","艾丽妮","薇薇安娜"])
        r=plan_beacon_gift(carrier="锏",mates=[a,dict(board=[],fixed=True)],want="乙")
        self.assertEqual(r["adjust"]["best"],.5)
        self.assertTrue(all(m["drop"] and m["add"] for m in r["adjust"]["moves"]))

    def test_reject_missing_names_or_unsupported_sources(self):
        for bad in (dict(carrier="维什戴尔"),dict(elite=1),dict(round_no=16),dict(want="丙"),
                    dict(eliminated=["甲","甲"]),dict(eliminated=["丙"]),dict(mates=[{}]),
                    dict(mates=[dict(board=[])]*4),dict(mates=[dict(board=["角峰","角峰"])]),
                    dict(mates=[dict(board=["初雪"],keep=["锏"])]),dict(mates=[dict(board=[],boost=2)])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                plan_beacon_gift(**example(**bad))


class BeaconChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_signed_request_share_codes_and_no_ban(self):
        router=TopicRouter(mode="model",model_primary=TracingProvider([
            response(paths=["calculation"],compare=True),response(paths=["pool","draw"],followup=True)]))
        self.addAsyncCleanup(router.aclose)
        provider=TracingProvider([call(NAME,**example()),
            reply("先让乙上魔王，谢拉格和卡西米尔各加一，从2比2变成2比4。按社区引擎估算，乙被选中从50%变为100%。"),
            call(NAME,**example(mates=[dict(board=["角峰","耶拉"]),dict(board=["初雪","野鬃","魔王"])],
                               eliminated=["乙"],want=None)),
            reply("原先选中乙。按社区引擎的假设，乙淘汰后只剩甲，下个休整期精锐锏改送给甲。")])
        bot=Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                      allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ask -队 T1.OJSU6NY -对照 T1.B57YESI 我给精锐锏装信标，队友是甲、乙。"
                            "乙手里有魔王，先让谁动一下能稳送乙？各多少概率？")
            self.assertIn("100%",self.last())
            await self.post("/follow 乙上了魔王。我给精锐锏装了信标，但这轮乙淘汰了，最后送谁？")
            self.assertIn("改送给甲",self.last())
        for i in range(2):
            task=self.store.get(i+1)
            self.assertEqual(task.stage,"complete")
            self.assertNotIn("T1.",task.question)
            first,final=provider.requests[2*i:2*i+2]
            self.assertIn(NAME,{tool["name"] for tool in first["tools"]})
            data=json.loads(next(row["output"] for row in reversed(final["history"])
                                 if row.get("call_id")==NAME and "output" in row))
            self.assertEqual(data["leaders"],["甲","乙"] if i==0 else ["乙"])
