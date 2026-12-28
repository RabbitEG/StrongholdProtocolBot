"""Exact pool answers should address the same event the player asked about."""
import json
from fractions import Fraction
from math import comb
import unittest
from unittest.mock import patch

from stronghold import equipment_shop, pool_delivery
from stronghold.assistant import Assistant
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.ban_pool import lookup_ban_pool, describe_ban_pool, describe_pool_queries
from stronghold.pool_query import query_pool
from stronghold.providers import ToolCall, ModelTurn
from stronghold.report_layout import capture_report
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Work, Topic
from stronghold.store import KnowledgeStore
from tests.test_assistant import TracingProvider

STORE = KnowledgeStore("/nonexistent/pool-check.sqlite3")
NAME = "lookup_ban_pool"


def person(name):
    return dict(operators=dict(names=[name]))


def actor_condition(name, outcome):
    return dict(count=person(name), relation=outcome)


class LocalPool(KnowledgeStore):
    def __init__(self):
        super().__init__("/nonexistent/pool-test.sqlite3")

    def status(self):
        return dict(available=True,season="卫戍协议·规程",sequence="Ⅰ",patch="1.0.1")

    def roster(self):
        return []

    def operator_names(self):
        return ["空弦","华法琳","佩佩"]


class ExactProbabilities(unittest.TestCase):
    def test_conditional_legacy_fields(self):
        for known,target,expected in [("精准","奥术",4/10),("精准","精准",1),("精准","炎",1/2),
                                      ("炎","谢拉格",4/9),("精准","投资人",0)]:
            result = lookup_ban_pool(LocalPool(),banned_covenants=[known],covenants=[target])
            self.assertAlmostEqual(result['probabilities']['individual'][target],expected)
            self.assertIn(known,describe_ban_pool(result).text())
            self.assertIn(f"{expected:.2%}",describe_ban_pool(result).text())
        known = lookup_ban_pool(LocalPool(),banned_covenants=['精准'],covenants=['灵巧','聚合'])
        p=known["probabilities"]
        self.assertAlmostEqual(p["none"],comb(8,4)/comb(10,4))
        self.assertAlmostEqual(p["all"],comb(8,2)/comb(10,4))
        self.assertAlmostEqual(p["any"],1-p["none"])

    def test_events_use_predicate_not_arbitrary_labels(self):
        r=query_pool(STORE,dict(events={"华法琳留池概率99%":actor_condition("华法琳","none")},
                                roster=person("华法琳")["operators"]))
        self.assertEqual(r['events']["华法琳留池概率99%"]["description"],"华法琳出池")
        rendered=describe_pool_queries([r]).text()
        for s in ("华法琳留池","81.82%","出池","18.18%","灵巧","聚合"):
            self.assertIn(s,rendered)
        for s in ("99%","没有任何","仅部分组合"):
            self.assertNotIn(s,rendered)

    def test_tier_count_complements_on_same_denominator(self):
        r=query_pool(STORE,dict(known_banned=["精准"],known_active=["远见"],metric=dict(operators={"tier":4})))
        m=r["metric"]
        self.assertEqual(len(m["selected"]),27)
        self.assertAlmostEqual(m["expected"]+m["excluded"]["expected"],27)
        self.assertEqual((m['excluded']['min'],m['excluded']['max']),(9,14))
        self.assertTrue(all(row['count']+row['excluded']==27 for row in m['distribution']))
        text=describe_pool_queries([r]).text()
        self.assertIn("平均出池 11.44",text)
        self.assertIn("平均留池 15.56",text)

    def test_conditions_keep_numerators_and_denominators_separate(self):
        outcomes = [query_pool(STORE,dict(given=actor_condition("空弦",s),metric=person("华法琳")))
                    for s in ("all","none")]
        self.assertEqual([Fraction(r["individual"]["excluded"]["fraction"]) for r in outcomes],
                         [Fraction(77,378),Fraction(7,84)])
        answer=describe_pool_queries(outcomes)
        self.assertIn("空弦留池时",answer.conclusion)
        self.assertIn("20.37%",answer.conclusion)
        self.assertIn("8.33%",answer.conclusion)

    def test_impossible_condition_is_not_zero_probability(self):
        r=query_pool(STORE,dict(known_banned=['投资人'],metric=person("华法琳")))
        self.assertIn("未定义",describe_pool_queries([r]).conclusion)
        self.assertNotIn("0.00%",describe_pool_queries([r]).conclusion)

    def test_combined_named_group_and_complement(self):
        subjects = {"operators": {"names": ["空弦", "华法琳", "佩佩"]}}
        by_count = query_pool(STORE, dict(events={str(n): dict(count=subjects, exactly=n) for n in range(4)}))
        detail = query_pool(STORE, dict(metric=subjects))
        metric = detail["metric"]
        self.assertEqual(metric["any_excluded"]["mass_numerator"], 116424 - 37926)
        self.assertEqual(metric["any_retained"]["mass_numerator"], 116424 - 882)
        for results in ([by_count, detail], [detail, by_count, detail]):
            answer = describe_pool_queries(results)
            self.assertIn("至少一人出池", answer.conclusion)
            self.assertNotIn("第 2 组", answer.conclusion)
            self.assertEqual(answer.text().count("计数对象"), 1)
            for n, mass in enumerate([37926, 57330, 20286, 882]):
                self.assertIn(f"出池 {n} 人，留池 {3-n} 人 · {mass:,} / 116,424", answer.text())

    def test_filtered_names_and_nonmatching_scores(self):
        wrong = query_pool(STORE, dict(metric={"operators":{"names":["空弦"], "tier":1}}))
        self.assertFalse(wrong["metric"]["selected"])
        self.assertNotIn("individual", wrong)
        basis = dict(known_banned=["精准","灵巧"])
        count = {"operators":{"tier":4}}
        metric = query_pool(STORE, dict(**basis, metric=count))
        for tier in (4, 5):
            rank = query_pool(STORE, dict(**basis, combinations=dict(limit=1,
                              score=[dict(count={"operators":{"tier":tier}})])))
            answer = describe_pool_queries([metric, rank])
            self.assertEqual("最多可留池 18 人" in answer.conclusion, tier == 4)
            if tier == 4:
                self.assertIn("、".join(rank["combinations"]["items"][0]["disabled"]), answer.conclusion)
        self.assertNotIn("combinations", metric)

    def test_ban_and_conditional_inputs(self):
        q="华法琳不被ban的概率？什么条件下她才会出池？"
        general=query_pool(STORE,dict(metric=person("华法琳")))
        partial=query_pool(STORE,dict(known_banned=["灵巧"],metric=person("华法琳")))
        review=pool_delivery.review(q,{"华法琳"},[(NAME,general),(NAME,partial)])
        self.assertIn("81.82%",review.exact().conclusion)
        self.assertNotIn("60.00%",review.exact().conclusion)
        conditional=pool_delivery.review("已知空弦在池，华法琳出池的概率？",{"华法琳","空弦"},[(NAME,general)])
        self.assertIn("given",conditional.missing)
        self.assertFalse(conditional.exact())

    def test_direct_eligibility_does_not_override_derived_work(self):
        measured=query_pool(STORE,dict(events={"两人出池":dict(count=dict(operators={"names":["空弦","华法琳"]}),relation="none")}))
        prior=[(NAME,measured)]
        actual=prior+[("calculate_python",{"result":{"joint_then_condition":7/84},"execution":"isolated_python"})]
        review=pool_delivery.review("已知空弦出池，华法琳出池的概率？",{"空弦","华法琳"},actual)
        self.assertTrue(review.derived)
        self.assertIsNone(review.exact())

    def test_manual_scenarios_and_shop_are_not_real_ban_events(self):
        for q in ("Ban位有四个候选，抽其中两个，抽到甲的概率？","禁用精准后四本刷5排见到空弦的概率？",
                  "假想池中禁用两个盟约的概率是多少？","Ban了精准，仇白伤害多少？"):
            self.assertFalse(pool_delivery.native_request(q,{"空弦"}),q)


class Router:
    def __init__(self,work):
        self.work=work

    async def route(self,*args,**kwargs):
        return RouteResult(Topic.STRONGHOLD,AnalysisProfile.MECHANICS,
                           AnalysisIntent(self.work,"L1",False,False,False,False,False,False,False,False,None))


class Workflow(unittest.IsolatedAsyncioTestCase):
    async def test_operator_gift_uses_equal_weights_when_unspecified(self):
        async def inline(func, /, *args, **kwargs):
            return func(*args, **kwargs)

        model = TracingProvider([ModelTurn("三种赠装按等概率计算，每件平均抓取 3 次。", [], [])])
        app = Assistant(model, LocalPool(), router=Router(Work.CALCULATION), public_search=False)
        with patch("asyncio.to_thread", inline), capture_answer_receipt() as receipt:
            reply = await app.answer("想合金可靠怀表，抓取甲的期望次数？", "group", "member")
        instructions = model.requests[0]["instructions"]
        self.assertIn(equipment_shop.GIFT_GUIDE, instructions)
        self.assertNotIn(equipment_shop.GUIDE, instructions)
        self.assertIn("默认等概率", instructions)
        self.assertIn("平均抓取 3 次", reply)
        self.assertIsNone(receipt.failure)
        self.assertNotIn("partial_answer", [event["stage"] for event in receipt.trace])

    async def run_turn(self,q,work,*queries):
        steps=[ModelTurn("",[ToolCall(NAME,json.dumps(dict(query=query)),str(i))],[]) for i,query in enumerate(queries)]
        steps.append(ModelTurn("以下按题设的条件统计。",[],[]))
        provider=TracingProvider(steps)
        app=Assistant(provider,LocalPool(),router=Router(work),public_search=False,require_numeric_workflow=True)
        with capture_report(True) as report,capture_answer_receipt() as receipt:
            result=await app.answer(q,"group","member")
            self.assertFalse(receipt.failure,result)
            self.assertTrue(any(e["stage"]=="verified_answer" for e in receipt.trace),receipt.trace[-1:])
            self.assertTrue(result.startswith('以下按题设的条件统计。'))
            self.assertIn(report.conclusion,result)
        self.assertEqual(len(provider.requests), len(queries)+1)
        return str(provider.requests[-1]["history"])

    async def test_native_ban_probability_under_draw_router(self):
        q="已知精准被ban，奥术也被ban的概率多大？"
        query=dict(known_banned=["精准"],events={"不可信标题":dict(count={"bonds":["奥术"]},exactly=1)})
        self.assertIn("0.4",await self.run_turn(q,Work.DRAW,query))

    async def test_native_ban_expected_count_under_generic_calculation_router(self):
        q="纯随机ban位，三阶卡出池人数期望？"
        self.assertIn("11.36",await self.run_turn(q,Work.CALCULATION,dict(metric={"operators":{"tier":3}})))

    async def test_observed_operator_is_not_a_new_shop_roll(self):
        q="四本普通商店见过华法琳，这一局她被ban出池的概率是多少？"
        query=dict(given=actor_condition("华法琳","all"),metric=person("华法琳"))
        self.assertIn("华法琳",await self.run_turn(q,Work.SHOP,query))
