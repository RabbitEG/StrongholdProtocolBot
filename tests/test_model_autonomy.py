"""Regression coverage for flexible tool choice and model-only recovery."""
import asyncio
import unittest
from unittest.mock import patch
from stronghold.store import KnowledgeStore
from stronghold.routing import RouteUnavailable
from tests.test_route_paths import response

from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.routing import TopicRouter
from tests.test_assistant import SampleStore, TracingProvider
from tests.test_damage_goal import route
from tests.test_metric_routing import call, reply


class ModelAutonomy(unittest.IsolatedAsyncioTestCase):
    async def run_question(self, question, decision, *turns, python=True, store=None, engine=None):
        self.classifier = TracingProvider([decision]*3)
        self.provider = TracingProvider(turns)
        router = TopicRouter(mode="model", model_primary=self.classifier)
        self.addAsyncCleanup(router.aclose)
        app = Assistant(self.provider, store or SampleStore(), battle_engine=engine, router=router, public_search=False,
                        require_numeric_workflow=True, allow_python=python)
        with capture_answer_receipt() as receipt:
            self.result = await app.answer(question, "g", "u")
        self.trace = receipt.trace
        self.receipt = receipt

    async def test_flat_probability_result_survives_delivery(self):
        answer = "假定留池且有15人，每次等概率独立抽取，至少一次的概率约为29.18%。"
        await self.run_question("碰五个五本，出现至少一个佩佩的概率", route("draw"),
                                call("calculate_python", code="result={'p_replace_given_in':1-(14/15)**5}"),
                                reply(answer), reply(answer), reply(answer))
        self.assertIn("29.18%", self.result)
        self.assertEqual(len(self.classifier.requests), 1)

    async def test_general_calculation_can_expand_specialized_s3_tools_without_reclassification(self):
        special = {"simulate_clementia_s3", "compare_round15_clementia_bosses", "calculate_swallow_sensitivity"}
        decision = response(paths=["calculation"])
        await self.run_question("卫戍协议里用本地工具选个精锐干员举例，防御711，基础攻击934，八次平均伤害多少？",
                                decision, call("choose_paths", paths=["calculation"]),
                                call("simulate_clementia_s3", base_attack=934, defense=711, trials=8, seed=29),
                                reply("以克莱门莎三技能为例。"))
        first, second, last = self.provider.requests
        available = [{t["name"] for t in r["tools"]} for r in (first, second)]
        self.assertFalse(available[0] & special)
        self.assertTrue({"choose_paths", "calculate_python", "calculate_attack_interval"} <= available[0])
        self.assertEqual(available[1] - available[0], special)
        self.assertIn("408149.88", str(last["history"]))
        self.assertEqual(len(self.classifier.requests), 1)
        for q in ("克莱门莎对固定目标的平均输出", "进阶克还是40灵巧？", "换阿戈尔吞噬300攻呢？"):
            await self.run_question(q, decision, reply("条件待核对。"), reply("条件待核对。"))
            self.assertTrue(special <= {t["name"] for t in self.provider.requests[0]["tools"]}, q)

    async def test_failure_gets_direct_model_answer(self):
        answer = "设每次独立命中率为 p，五次至少命中一次的概率是 1−(1−p)⁵。"
        await self.run_question("给个五次里至少成功一次的通式", response(paths=["draw"]),
                                reply("资料不足"), call("choose_paths", paths=["direct"]), reply(answer))
        self.assertIn("1−(1−p)⁵", self.result)
        self.assertFalse(self.provider.requests[-1]["tools"])
        self.assertEqual(len(self.classifier.requests), 1)
        self.assertNotIn("verified_answer", {e["stage"] for e in self.trace})

    async def test_failed_direct_synthesis_tells_players_what_is_unfinished(self):
        await self.run_question("怎么估算五次至少成功一次", response(paths=["draw"]),
                                call("choose_paths", paths=["direct"]), reply(""))
        self.assertTrue(self.receipt.failure)
        self.assertIn("未能整理出完整结论", self.result)
        self.assertNotIn("保留原问要求", self.result)
        self.assertEqual(len(self.provider.requests), 2)

    async def test_model_can_add_multiple_paths_after_seeing_reference(self):
        await self.run_question("比较一个公式和卡池条件", response(paths=["lookup"]),
                                call("search_reference",query="概率"),
                                call("choose_paths",paths=["shop","hit","calculation"]),
                                call("choose_paths",paths=["direct"]),
                                reply("独立抽取时可用补事件计算。"), python=False)
        tools = [{t["name"] for t in req["tools"]} for req in self.provider.requests]
        self.assertIn("choose_paths", tools[0])
        self.assertNotIn("review_goal", tools[0])
        self.assertNotIn("calculate_shop_odds", tools[0])
        self.assertIn("calculate_hit_scan", tools[2])
        self.assertIn("calculate_shop_odds", tools[2])
        self.assertIn("lookup_ban_pool", tools[2])
        self.assertIn("calculate_draw_probability", tools[2])
        self.assertFalse(any("calculate_python" in s for s in tools))
        self.assertIn("独立抽取", self.result)
        self.assertFalse(tools[-1])
        self.assertIn("38 技力", str(self.provider.requests[-1]["history"]))
        self.assertEqual(len(self.classifier.requests),1)

    async def test_direct_choice_without_mandatory_tool(self):
        await self.run_question("给个思路", response(paths=["direct"]), reply("先看每次命中的反面。"))
        self.assertIn("每次命中", self.result)
        self.assertIsNone(self.receipt.failure)
        self.assertEqual(len(self.provider.requests), 1)

    async def test_broken_classifier_does_not_prevent_reasoning(self):
        with patch.object(TopicRouter, "route", side_effect=RouteUnavailable("不可用")):
            await self.run_question("独立事件至少命中一次怎样计算", response(), reply("考虑所有事件均未命中的概率。"))
        self.assertIn("均未命中", self.result)
        self.assertFalse(self.provider.requests[0]["tools"])
        self.assertTrue(self.receipt.failure)

    async def test_clean_recovery_with_successful_flat_result(self):
        await self.run_question("独立事件至少命中一次的概率",response(paths=["draw","calculation"]),
                                call("calculate_python", code="result={'p':1-(1-.5)**2}"),
                                reply("未完成"),call("choose_paths",paths=["direct"]),reply("每次一半时，结果为75%。"))
        final = self.provider.requests[-1]
        self.assertFalse(final["tools"])
        self.assertNotIn("choose_paths", str(final))
        self.assertIn("0.75", str(final["history"]))
        self.assertIn("75%", self.result)
        self.assertNotIn("verified_answer", {e["stage"] for e in self.trace})

    async def test_cancel_never_restarts_generation(self):
        with patch.object(TracingProvider, "request", side_effect=[
            response(), call("choose_paths", paths=["direct"]), asyncio.CancelledError()
        ]) as request:
            with self.assertRaises(asyncio.CancelledError):
                await self.run_question("推导", response())
            self.assertEqual(request.await_count, 3)

    async def test_real_pool_flows_into_sandbox_and_same_question(self):
        program = """row=inputs['pool_results'][-1]
sizes=row['tier_size_weights_if_retained']
value=row['retained_given_observations']*sum(w*(1-(1-1/int(n))**5) for n,w in sizes.items())/sum(sizes.values())
result={'cases':[{'conditions':{'independent':True,'draws':5},'metric':'probability','unit':'ratio','value':value}]}"""
        await self.run_question("碰五个五本，出现至少一个佩佩的概率", response(paths=["draw","pool","shop","calculation"]),
                                call("calculate_shop_odds",operator="佩佩",level=4,banned_covenants=[],rows=0),
                                call("calculate_python",code=program),
                                reply("按每次独立抽一名五阶计算，未知禁用时约14.30%。"),store=KnowledgeStore())
        first = {t["name"] for t in self.provider.requests[0]["tools"]}
        self.assertTrue({"lookup_ban_pool","calculate_shop_odds","calculate_python","calculate_draw_probability"} <= first)
        self.assertIn("0.143029", str(self.provider.requests[2]["history"]))
        self.assertIn("14.30%", self.result)
        self.assertIn("verified_answer", {e["stage"] for e in self.trace})

    async def test_shop_budget_scan_uses_posterior_row_rates_in_sandbox_only(self):
        program = """rates=inputs['pool_results'][-1]['row_distribution']
result={'cases':[dict(conditions={'预算':n},value=100*sum(w*(1-(1-p)**(n+1)) for p,w in rates),
              metric='至少命中一次',unit='%') for n in (7,8)]}"""
        await self.run_question("三本先看15排没有空弦，升到四本，预算七或八次，另送一排，分别什么概率？",
                                response(paths=["shop","calculation"]),
                                call("calculate_shop_odds",operator="空弦",level=4,observed_level=3,
                                     banned_covenants=[],rows=1,missed_rows=15),
                                call("calculate_python", code=program),
                                reply("前三本15排未中，四本多一排，分别为24.39%和26.22%。"),
                                store=KnowledgeStore())
        first, second, last = self.provider.requests
        self.assertNotIn("row_distribution", first["instructions"])
        self.assertIn("row_distribution", second["instructions"])
        self.assertNotIn("row_distribution", str(second["history"]))
        self.assertIn("26.2239", str(last["history"]))
        self.assertIn("26.22%", self.result)

    async def test_direct_path_does_not_fabricate_a_battle(self):
        claim = "已用真实引擎完成六领袖仿真，甲输出为100万。"
        await self.run_question("实际跑一下六领袖", response(paths=["direct"], objectives=["battle_damage"],
                               all_leaders=True), reply(claim), reply("部分完成，缺少战斗实测。"))
        self.assertIn("没有成功的战斗引擎记录", self.provider.requests[-1]["instructions"])
        self.assertNotIn("100万", self.result)
        self.assertTrue(self.receipt.failure)
        self.assertNotIn("verified_answer", {e["stage"] for e in self.trace})

    async def test_a_lookup_does_not_prove_an_output_objective(self):
        await self.run_question("比较两人的输出",response(paths=["lookup"], objectives=["battle_damage"], compare=True),
                                call("search_reference",query="技能"),call("choose_paths",paths=["battle"]),
                                reply("甲的实际伤害是乙的两倍。"), reply("部分完成，缺少各自的有效时间。"))
        self.assertTrue(self.receipt.failure)
        self.assertNotIn("verified_answer", {e["stage"] for e in self.trace})

    async def test_deepseek_legacy_key_is_a_hint_and_fallback_usage_is_counted(self):
        import json
        import httpx
        from openai import AsyncOpenAI
        from stronghold.providers import DeepSeekProvider
        from stronghold.settings import make_topic_router
        from stronghold.usage import measure_usage

        requests = []
        def handler(request):
            requests.append(json.loads(request.content))
            message = {"role": "assistant", "content": None}
            if len(requests) == 1:
                message["content"] = route("draw").text
            elif len(requests) == 2:
                message.update(reasoning_content="hidden", tool_calls=[{
                    "type": "function", "id": "switch",
                    "function": {"name": "choose_paths", "arguments": '{"paths":["direct"]}'}}])
            else:
                message["content"] = "至少一次的概率用补事件推导。"
            return httpx.Response(200, json=dict(
                id="mock", object="chat.completion", created=1, model="deepseek-flash",
                usage=dict(prompt_tokens=1000, completion_tokens=100, total_tokens=1100,
                           prompt_cache_hit_tokens=200, prompt_cache_miss_tokens=800),
                choices=[dict(index=0, message=message, finish_reason="tool_calls" if "tool_calls" in message else "stop")]))
        async with AsyncOpenAI(api_key="sample", base_url="https://deepseek.example.test",
                               http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))) as client:
            provider = DeepSeekProvider(client, "deepseek-flash")
            router = make_topic_router(values={"JEV_MODE":"model"}, model_provider=provider)
            self.addAsyncCleanup(router.aclose)
            app = Assistant(provider, SampleStore(), router=router, public_search=False, require_numeric_workflow=True)
            with capture_answer_receipt(), measure_usage() as meter:
                result = await app.answer("至少出现一次的概率怎么求", "g", "u")
        self.assertIn("补事件", result)
        self.assertEqual(len(requests), 3)
        self.assertEqual(meter.calls, 3)
        self.assertEqual(meter.priced_calls, 3)
        self.assertIn("choose_paths", str(requests[1]["tools"]))
        self.assertNotIn("review_goal", str(requests[1]["tools"]))
        self.assertNotIn("tools", requests[-1])
        self.assertNotIn("hidden", str(requests[-1]))

    async def test_reward_interpretation_is_deliverable_from_different_starting_points(self):
        answer = "按四本升精五次、每次五阶三选一，未知禁用时约33.13%。"
        for start in ("shop","pool","draw","lookup"):
            with self.subTest(start=start):
                paths = list(dict.fromkeys([start, "shop", "pool", "draw"]))
                await self.run_question("碰五个五本，出现至少一个佩佩的概率", response(paths=paths),
                    call("calculate_shop_odds", operator="佩佩", level=4, banned_covenants=[],
                         rows=0, offers=5, promotion_level=4),
                    *[reply(answer)]*4, store=KnowledgeStore())
                self.assertIn("0.331269", str(self.provider.requests[1]["history"]))
                self.assertIn("33.13%", self.result)
                self.assertEqual(len(self.classifier.requests), 1)
