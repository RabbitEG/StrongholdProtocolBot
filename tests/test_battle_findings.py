"""Final claims must agree with verified measurements in text and rendered reports."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import ENGINE_COMMIT
from stronghold.battle_findings import Comparison
from stronghold.providers import ModelTurn
from stronghold.report_layout import capture_report, compose_report
from tests.test_assistant import TracingProvider
from tests.test_requested_battle import Engine, Router, Store, experiment, measured, request


def result(a=777415.983, b=1112623.13):
    r = measured(request())
    r["_partial_verified"] = True
    for p, value in zip(r["plans"], (a,b)):
        p["points"][0]["target_values"]["fixed"]["value"] = value
    return r


class DamageFindings(unittest.TestCase):
    def test_authoritative_summary(self):
        pair = Comparison.from_results([result()], "L1")
        self.assertIn("逻各斯 S3 累计伤害 1,112,623.13", pair.summary)
        self.assertIn("逻各斯 S1 为 777,415.983", pair.summary)
        self.assertIn("335,207.147", pair.summary)
        self.assertIn("43.12%", pair.summary)
        self.assertEqual(pair.review(pair.summary), ("",pair.summary))

    def test_precision_and_relative_base(self):
        pair = Comparison.from_results([result()], "L1")
        for text in ("S1 总伤 777,416，S3 总伤 1,112,623。S3 比 S1 提升 43.12%。",
                     "S3 伤害更高，S1 77.74 万，S3 111.26 万，提升 43.12%。",
                     "S3 约111万，S1约78万，S1比S3低30.1%。"):
            self.assertEqual(pair.review(text), ("",text))
        for text in ("S1 总伤更高。", "S1 低于 S3，S1 伤害 111.26 万。",
                     "S1和S3分别打了111.26万和77.74万。", "S1总伤比S3高。",
                     "S3高出S1 110%。", "S3多了5万。", "S1和S3打平。",
                     "S1 总伤 1,112,623，S3 总伤 777,416。",
                     "S3比S1提升110%。", "S1比S3低43.12%。",
                     "S1 打了30万，S3打了90万。", "S3 约 111 万，S1 约 78 万，提升110%。"):
            self.assertTrue(pair.review(text)[0],text)

    def test_no_unrelated_totals(self):
        pair = Comparison.from_results([result()], "L1")
        for text in ("S1首轮高30%。", "全队 S1 累计 777 万。", "S3 每秒 11000。", "S1 30秒开始输出。"):
            self.assertFalse(pair.review(text)[0])
        for text in ("S1提升攻速，S3总伤更高。", "S1伤害多段。", "S3高出S1 43.12%。",
                     "S1和S3的累计伤害分别为777,416、1,112,623。", "S1比S3少33.52万。"):
            self.assertFalse(pair.review(text)[0], text)
        for key in ("title","condition_review","blocks","conditions"):
            wrong = "S1伤害更高。"
            fields = dict(title="实测",conclusion=pair.summary,blocks=[])
            fields[key] = [{"note":wrong}] if key=="blocks" else [wrong] if key=="conditions" else wrong
            self.assertTrue(pair.review(json.dumps(fields))[0],key)

    def test_tie_zero_and_actors(self):
        for a,b,term in ((1,1,"持平"), (0,1,"无法计算百分比"), (60,50,"20.00%")):
            data=result(a,b)
            data["plans"][0]["roster"][0]["name"]="甲"
            data["plans"][1]["roster"][0]["name"]="乙"
            pair=Comparison.from_results([data],"L1")
            self.assertIn(term, pair.summary)
            self.assertIn("甲 S1",pair.summary)
            self.assertIn("乙 S3",pair.summary)
            self.assertFalse(pair.review(pair.summary)[0])
            self.assertTrue(pair.review("甲累计伤害100万。")[0])

    def test_unverified_or_ambiguous_results_are_never_flattened(self):
        r = result()
        self.assertIsNone(Comparison.from_results([r,r],"L1"))
        for update in (dict(_partial_verified=False), dict(complete=False),dict(warnings=["未命中"]),
                       dict(sweep={"points":[0,100]}),dict(model="L2"),dict(missing_focus="乙"),
                       dict(targets={"a":{}, "b":{}}), dict(skills_missing_for_comparison=["S2"])):
            self.assertIsNone(Comparison.from_results([{**r,**update}],"L1"))
        same=deepcopy(r)
        same["plans"][1]["roster"][0]["skillIndex"]=0
        self.assertIsNone(Comparison.from_results([same],"L1"))


class RecordedEngine(Engine):
    def run(self, *args, **kwargs):
        data = super().run(*args, **kwargs)
        data.update(engine_commit=ENGINE_COMMIT, sweep=None)
        for plan in data["plans"]:
            plan["points"][0]["fights"][0]["timeline_length"] = 2
        return data


class FindingsDelivery(unittest.IsolatedAsyncioTestCase):
    async def answer(self, *claims):
        turns=[ModelTurn("",[experiment(request(),"measure")],[])]
        for claim in claims:
            if isinstance(claim, Exception):
                turns.append(claim)
            else:
                turns.append(ModelTurn(json.dumps(dict(title="技能对比",conclusion=claim,blocks=[])),[],[]))
        model=TracingProvider(turns)
        engine=RecordedEngine()
        app=Assistant(model,Store(),router=Router(),battle_engine=engine,
                      public_search=False, require_numeric_workflow=True)
        question="逻各斯 S1 和 S3 打固定靶 100 战斗秒，累计伤害各多少，差距多少？"
        with patch("stronghold.assistant.project_experiment",return_value={}), \
             patch("stronghold.assistant.compact_tool_result",return_value={}), \
             capture_report(True) as report, capture_answer_receipt() as receipt:
            text=await app.answer(question,"group","user")
            title,lead,sections=compose_report(report,question,text,[])
        self.assertIsNone(receipt.failure)
        self.assertEqual(len(engine.requests),1)
        if len(model.requests)>2:
            self.assertIn("自行判断", model.requests[2]["instructions"])
        self.assertEqual(lead, claims[-1] if isinstance(claims[-1], str) else claims[0])
        self.assertIn("100",text)
        self.assertIn("200",text)
        return [e["stage"] for e in receipt.trace]

    async def test_correct_after_one_rewrite(self):
        stages=await self.answer("S1 更高。", "S3累计伤害200，S1累计伤害100，提升100%。")
        self.assertIn("damage_conflict",stages)
        self.assertIn("verified_answer",stages)
        self.assertNotIn("recovered_answer",stages)

    async def test_disagreement_preserves_author_and_attaches_measurements(self):
        for last in ("S1 更高。",TimeoutError()):
            stages=await self.answer("S1 更高。",last)
            self.assertIn("model_answer",stages)
            self.assertIn("damage_conflict",stages)
            if isinstance(last, TimeoutError):
                self.assertIn("review_unavailable",stages)
            self.assertNotIn("verified_answer",stages)

    async def test_absent_numbers_supplemented_without_retry(self):
        stages=await self.answer("已对比。")
        self.assertIn("damage_summary",stages)
        self.assertIn("verified_answer",stages)
