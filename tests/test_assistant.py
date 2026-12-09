import asyncio
import hmac
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from openai import APITimeoutError, AsyncOpenAI

from stronghold.__main__ import make_assistant
from stronghold.assistant import Assistant
from stronghold.calculator import DEFAULT_CLEMENTIA_TRIALS, MAX_CLEMENTIA_TRIALS
from stronghold.clementia_analysis import PREPARED_ROUND15, prepare_round15_tradeoff
from stronghold.damage_windows import compare_damage_windows
from stronghold.providers import ModelTurn, OpenAIProvider, ToolCall
from stronghold.qq import EVENT_PATH, create_app
from stronghold.report_data import capture_charts
from stronghold.report_layout import capture_report, compose_report
from stronghold.routing import Topic


class SampleStore:
    def status(self):
        return {"available": True, "patch": "1.0.1", "path": "/local/private"}

    def search(self, query, limit):
        return [{"title": "精锐红蒂", "text": "红蒂 S3 需要 38 技力", "revision": 30}]


def small_round15_tradeoff(layers):
    return prepare_round15_tradeoff(layers, trials=12)


def model_response(output, service_tier="ultrafast"):
    return httpx.Response(200, json={
        "id": "resp_test",
        "model": "gpt-6.2-sol",
        "object": "response",
        "status": "completed",
        "service_tier": service_tier,
        "output": output,
    })


class AssistantTest(unittest.IsolatedAsyncioTestCase):
    async def test_group_mention_through_responses_tools_and_back(self):
        requests = []
        sent = asyncio.Event()

        def model(request):
            payload = json.loads(request.content)
            requests.append(payload)
            self.assertEqual(request.url.path, "/v1/responses")
            self.assertEqual(payload["model"], "gpt-6.2-sol")
            self.assertEqual(payload["service_tier"], "ultrafast")
            self.assertFalse(payload["store"])
            serialized = json.dumps(payload["input"], ensure_ascii=False)
            for private_value in ("778899", "223344", "556677", "/local/private"):
                self.assertNotIn(private_value, serialized)
            self.assertIn("1.0.1", serialized)
            if len(requests) == 1:
                return model_response([
                    {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "cipher"},
                    {
                        "type": "function_call", "name": "compare_skill_timing",
                        "call_id": "call_1", "arguments": '{"ammo_duration_s":40,"rounds":2}',
                    },
                ])

            self.assertEqual(payload["input"][-3]["encrypted_content"], "cipher")
            tool_output = payload["input"][-1]
            self.assertEqual(tool_output["call_id"], "call_1")
            self.assertNotIn("error", json.loads(tool_output["output"]))
            return model_response([{
                "type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": "已算出两轮对轴。", "annotations": []}],
            }])

        def bridge(request):
            self.assertEqual(request.url.path, "/send_group_msg")
            self.assertEqual(request.headers["Authorization"], "Bearer local-api")
            payload = json.loads(request.content)
            self.assertEqual(payload["group_id"], 778899)
            self.assertEqual(payload["message"][0]["type"], "text")
            self.assertEqual(payload["message"][0]["data"]["text"].split("\n\n本次处理｜")[0], "已算出两轮对轴。")
            sent.set()
            return httpx.Response(200, json={"retcode": 0, "status": "ok"})

        async with AsyncOpenAI(
            api_key="sample", base_url="https://api.example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(model)),
        ) as client:
            assistant = Assistant(OpenAIProvider(client, "gpt-6.2-sol", "ultrafast", "medium"), SampleStore())
            app = create_app(
                assistant.answer, bot_qq="223344", onebot_api_token="local-api",
                onebot_post_secret="local-sign", allowed_groups=["778899"], transport=httpx.MockTransport(bridge),
            )
            event = json.dumps({
                "post_type": "message", "message_type": "group", "self_id": 223344,
                "user_id": 556677, "group_id": 778899, "message_id": 56,
                "message": [
                    {"type": "at", "data": {"qq": "223344"}},
                    {"type": "text", "data": {"text": " /ask 卫戍协议里红蒂怎么对轴，弹药 40 秒"}},
                ],
            }).encode()
            signature = hmac.digest(b"local-sign", event, "sha1").hex()
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                base_url="http://localhost", transport=httpx.ASGITransport(app=app),
            ) as webhook:
                response = await webhook.post(EVENT_PATH, content=event, headers={
                    "X-Self-ID": "223344", "X-Signature": f"sha1={signature}",
                })
                self.assertEqual(response.status_code, 204)
                await asyncio.wait_for(sent.wait(), timeout=2)
        self.assertEqual(len(requests), 2)

    async def test_probe_rejects_unexpected_tier(self):
        async with AsyncOpenAI(
            api_key="sample", base_url="https://api.example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(
                lambda request: model_response([], service_tier="default"),
            )),
        ) as client:
            assistant = Assistant(OpenAIProvider(client, "gpt-6.2-sol", "ultrafast", "medium"), SampleStore())
            with self.assertRaisesRegex(ValueError, "default"):
                await assistant.probe()

    def test_damage_ratio_with_two_enemy_positions(self):
        result = compare_damage_windows(40, [
            {"name": "贝贝", "windows": [{"start_s": 3, "end_s": 15, "dps": 320400, "multiplier": 1.34}]},
            {"name": "斥罪", "windows": [{"start_s": 3, "end_s": 15, "dps": 116000, "multiplier": 1.34}]},
            {"name": "异拉", "windows": [{"start_s": 0, "end_s": 15, "dps": 82300, "multiplier": 1.34}]},
        ])
        self.assertEqual(
            [round(row["relative_damage"], 2) for row in result["comparison"]], [40.0, 14.48, 12.84],
        )

    async def test_refusals_do_not_call_main_model(self):
        for topic in (Topic.OFF_TOPIC, Topic.ARKNIGHTS_OTHER):
            provider = TracingProvider([])
            assistant = Assistant(provider, object(), router=FixedRouter(topic))
            reply = await assistant.answer("这个问题超出范围", "group", "member")
            self.assertIn("数值题" if topic == Topic.ARKNIGHTS_OTHER else "数值问题", reply)
            self.assertEqual(provider.requests, [])

    async def test_base_game_does_not_offer_or_execute_web_even_if_model_requests_it(self):
        provider = TracingProvider([
            ModelTurn("", [ToolCall("search_web_reference", '{"query":"伤害"}', "call_1")], []),
            ModelTurn("可以按给定面板计算。", [], []),
        ])
        store = BaseGameStore()
        assistant = Assistant(provider, store, RejectingCache(), router=FixedRouter(Topic.ARKNIGHTS_NUMERIC))
        reply = await assistant.answer("明日方舟常规关卡怎么计算伤害？一定要联网。", "group", "member")
        self.assertTrue(reply.startswith("仅供参考"))
        self.assertEqual(store.calls, [(2, True)])
        self.assertTrue(all(item["compact"] for item in provider.requests))
        for item in provider.requests:
            self.assertFalse(any("web" in tool["name"] or "public" in tool["name"] for tool in item["tools"]))
        self.assertIn("该工具本轮不可用", provider.requests[-1]["history"][-1]["output"])

    async def test_default_safe_mode_disables_classifier_cache_and_web_for_vague_core_question(self):
        provider = TracingProvider([
            ModelTurn("", [
                ToolCall("search_web_reference", '{"query":"鼓舞"}', "call_1"),
                ToolCall("search_public_reference", '{"query":"鼓舞"}', "call_2"),
            ], []),
            ModelTurn("按本地资料核对鼓舞。", [], []),
        ])
        store = SampleStore()
        with (
            patch.dict(os.environ, {"PRTS_LIVE_SEARCH": "true", "MODEL_PUBLIC_SEARCH": "true"}, clear=True),
            patch("stronghold.__main__.make_provider", return_value=provider),
            patch("stronghold.settings.jev_config", side_effect=AssertionError("Jev initialized in default mode")),
            patch("stronghold.__main__.LiveReferenceStore", side_effect=AssertionError("Web store initialized in safe mode")),
        ):
            assistant = make_assistant(store)
            await assistant.answer("鼓舞是不是不重叠，魔王跟蒂比呢？帮我上网查查。", "group", "member")

        self.assertFalse(assistant.router.enabled)
        self.assertEqual(assistant.conversations[("group", "member")].exchanges[-1][0], Topic.STRONGHOLD)
        self.assertIn("序列Ⅰ", provider.requests[0]["instructions"])
        self.assertIn("只使用本地资料", provider.requests[0]["instructions"])
        tools = provider.requests[0]["tools"]
        self.assertIn("compare_skill_timing", {tool["name"] for tool in tools})
        self.assertTrue(all(tool["type"] == "function" for tool in tools))
        self.assertTrue({"search_web_reference", "search_public_reference"}.isdisjoint(tool["name"] for tool in tools))
        for result in provider.requests[1]["history"][-2:]:
            self.assertIn("该工具本轮不可用", result["output"])

    async def test_core_reads_skill_each_turn_and_keeps_classifier_history_per_member(self):
        provider = TracingProvider([ModelTurn("已核对。", [], []) for _ in range(3)])
        router = FixedRouter(Topic.STRONGHOLD)
        assistant = Assistant(provider, SampleStore(), router=router)
        with tempfile.TemporaryDirectory() as directory:
            skill = Path(directory) / "SKILL.md"
            header = "---\nname: stronghold-protocol\ndescription: Test\n---\n"
            with patch("stronghold.assistant.SKILL_PATH", skill):
                skill.write_text(header + "初次加载的实际规则", encoding="utf-8")
                await assistant.answer("卫戍协议克莱门莎技能轴", "same-group", "first-member")
                skill.write_text(header + "已更新的实际规则", encoding="utf-8")
                await assistant.answer("那改带茶呢？", "same-group", "first-member")
                await assistant.answer("卫戍协议另一个问题", "same-group", "second-member")
        self.assertIn("初次加载的实际规则", provider.requests[0]["instructions"])
        self.assertIn("已更新的实际规则", provider.requests[1]["instructions"])
        self.assertEqual(router.previous[1], ("卫戍协议克莱门莎技能轴", Topic.STRONGHOLD))
        self.assertEqual(router.previous[2], (None, None))
        self.assertIn("search_public_reference", [tool["name"] for tool in provider.requests[0]["tools"]])

    async def test_quantitative_tradeoff_retries_a_draft_with_no_calculation(self):
        question = "玩阿戈尔找100灵巧还是找进阶克莱门莎？如果找100灵就来不及进阶的话。"
        scenarios = [
            {"base_attack": 840, "defense": 800, "elite": False, "agility_layers": 100, "trials": 8},
            {"base_attack": 954, "defense": 800, "elite": True, "trials": 8},
        ]
        provider = TracingProvider([
            ModelTurn("优先进阶。", [], []),
            ModelTurn("", [ToolCall("simulate_clementia_s3", json.dumps(scenario), str(i))
                           for i, scenario in enumerate(scenarios)], []),
            ModelTurn("两边的单轮总伤已经算出。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer(question, "group", "member")

        self.assertEqual(reply, "两边的单轮总伤已经算出。")
        self.assertEqual(len(provider.requests), 3)
        self.assertIn("先调用适用的本地计算工具", provider.requests[1]["instructions"])
        results = [json.loads(result["output"]) for result in provider.requests[2]["history"][-2:]]
        self.assertTrue(all(result["trials"] == 8 for result in results))
        self.assertNotEqual(results[0]["mean_dps"], results[1]["mean_dps"])

    async def test_common_forty_agility_tradeoff_provides_simulated_cases_up_front(self):
        provider = TracingProvider([ModelTurn("已按算例说明。", [], [])])
        assistant = Assistant(provider, SampleStore(), public_search=False)
        question = "玩阿戈尔找40灵巧还是找进阶克莱门莎？如果找40灵就来不及进阶的话。"

        with patch("stronghold.assistant.prepare_round15_tradeoff", side_effect=small_round15_tradeoff) as prepare:
            self.assertEqual(await assistant.answer(question, "group", "member"), "已按算例说明。")
        prepare.assert_called_once_with(())

        request = provider.requests[0]
        self.assertEqual(request["tools"], [])
        content = request["history"][-1]["content"]
        evidence = json.loads(content.split("：\n", 1)[1].split("\n当前提问：\n", 1)[0])
        examples = evidence[PREPARED_ROUND15]
        self.assertEqual(examples["trials"], 12)
        self.assertEqual([(case["aegir_layers"], case["elite_agility_layers"]) for case in examples["cases"]],
                         [(300, None), (700, None), (300, 39), (300, 20)])
        for case in examples["cases"]:
            self.assertEqual([boss["boss"] for boss in case["per_boss"]], list("胄铳管械茧鳍"))
            for side in ("a", "b"):
                average = case["equal_mean"][f"plan_{side}"]
                self.assertEqual(average["completed_trials"], 6 * 12)
                actual = sum(boss[f"window_damage_{side}"] for boss in case["per_boss"]) / 6
                self.assertAlmostEqual(average["battle_window"]["mean_damage"], actual, delta=0.01)
                self.assertEqual(average["battle_window"]["duration_s"], 120)

    async def test_timed_out_agility_comparison_returns_locally_computed_results(self):
        timeout = APITimeoutError(httpx.Request("POST", "https://api.example.test/v1/responses"))
        provider = TracingProvider([timeout])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        question = "假设阿戈尔300层或500层，找40灵巧还是找进阶克莱门莎？如果找40灵就来不及进阶的话。"
        with patch("stronghold.assistant.prepare_round15_tradeoff", side_effect=small_round15_tradeoff):
            reply = await assistant.answer(question, "group", "member")

        self.assertIn("模型生成超时", reply)
        self.assertIn("首轮 S3", reply)
        self.assertIn("每个领袖每种方案仿真 12 次", reply)
        self.assertIn("六种隐秘核心", reply)
        self.assertIn("500 阿、已有 20 灵覆盖", reply)
        self.assertNotIn("700 阿", reply)
        self.assertEqual(len(provider.requests), 1)
        self.assertEqual(provider.requests[0]["tools"], [])
        content = provider.requests[0]["history"][-1]["content"]
        examples = json.loads(content.split("：\n", 1)[1].split("\n当前提问：\n", 1)[0])[PREPARED_ROUND15]
        cases = {(case["aegir_layers"], case["elite_agility_layers"]): case for case in examples["cases"]}
        windows = [cases[300, 20]["equal_mean"][f"plan_{side}"]["battle_window"] for side in ("a", "b")]
        damages = [next(point["mean_cumulative_damage"] for point in window["timeline"]
                        if point["battle_time_s"] == 60) for window in windows]
        self.assertIn(f"第 60 秒累计 {damages[0] / 1e4:.2f} / {damages[1] / 1e4:.2f} 万", reply)
        self.assertIn("第 120 秒累计", reply)

    async def test_agility_comparison_with_additional_question_keeps_tools(self):
        scenarios = [
            {"base_attack": 840, "defense": 800, "elite": False, "agility_layers": 40, "trials": 8},
            {"base_attack": 954, "defense": 800, "elite": True, "trials": 8},
        ]
        provider = TracingProvider([
            ModelTurn("", [ToolCall("simulate_clementia_s3", json.dumps(scenario), str(index))
                           for index, scenario in enumerate(scenarios)], []),
            ModelTurn("已说明两轮的适用条件。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("玩阿戈尔找40灵巧还是找进阶克莱门莎？追加归鲨时又该怎么算？", "group", "member")

        self.assertIn("simulate_clementia_s3", [tool["name"] for tool in provider.requests[0]["tools"]])
        self.assertEqual(reply, "已说明两轮的适用条件。")

    async def test_equipment_scope_conditions_can_be_compared_in_the_six_boss_tool(self):
        plan = {"base_attack": 954, "swallowed_attack": 4700, "scope_damage_multiplier": 1.5}
        inputs = {
            "plan_a": plan, "plan_b": plan, "trials": 8,
            "scope_coverage_by_boss": {"胄": {"A": True}},
        }
        provider = TracingProvider([
            ModelTurn("", [ToolCall("evaluate_equipment", json.dumps({
                "equipped": [{"name": "变形同构体"}, {"name": "精准狙击镜", "quality": "进阶"}],
            }, ensure_ascii=False), "gear")], []),
            ModelTurn("", [ToolCall("compare_round15_clementia_bosses", json.dumps(inputs), "bosses")], []),
            ModelTurn("六种领袖都已计算，只有胄的 A 方案触发了狙击镜。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("克莱门莎打六种隐秘核心，狙击镜只在打胄时触发和全程没触发，累计伤害差多少？",
                                       "group", "member")

        self.assertIn("只有胄", reply)
        gear = json.loads(provider.requests[1]["history"][-1]["output"])
        self.assertEqual(gear["conversion"]["granted_covenant"], "精准")
        self.assertEqual(gear["precision_scope"]["combined_multiplier_if_active"], 1.5)
        comparison = json.loads(provider.requests[2]["history"][-1]["output"])
        self.assertEqual([row["scope_applied_multipliers"]["A"] for row in comparison["bosses"]],
                         [1.5, 1, 1, 1, 1, 1])
        self.assertGreater(comparison["equal_mean"]["battle_damage_delta_a_minus_b"], 0)

    async def test_provider_timeout_names_stage_without_available_examples(self):
        timeout = APITimeoutError(httpx.Request("POST", "https://api.example.test/v1/responses"))
        provider = TracingProvider([timeout])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("卫戍协议克莱门莎技能轴", "group", "member")

        self.assertIn("模型生成超时", reply)

    async def test_model_wait_limit_does_not_include_local_tools(self):
        class SlowLocalAssistant(Assistant):
            async def _call_tool(self, *args, **kwargs):
                await asyncio.sleep(0.12)
                return await super()._call_tool(*args, **kwargs)

        provider = TracingProvider([
            ModelTurn("", [ToolCall("search_reference", '{"query":"灵巧"}', "call_lookup")], []),
            ModelTurn("本地灵巧资料已读完。", [], []),
        ])
        assistant = SlowLocalAssistant(provider, SampleStore(), public_search=False, model_wait_seconds=0.06)

        reply = await assistant.answer("卫戍协议的灵巧是啥？", "group", "member")

        self.assertEqual(reply, "本地灵巧资料已读完。")
        self.assertEqual(len(provider.requests), 2)

    async def test_model_wait_budget_cancels_a_stalled_provider(self):
        class NeverResponds(TracingProvider):
            async def request(self, *args, **kwargs):
                await asyncio.Event().wait()

        assistant = Assistant(NeverResponds([]), SampleStore(), public_search=False, model_wait_seconds=0.02)

        reply = await assistant.answer("卫戍协议的灵巧是啥？", "group", "member")

        self.assertIn("模型生成超时", reply)

    async def test_cumulative_damage_requires_timed_results_before_a_recommendation(self):
        scenarios = [
            {"base_attack": 840, "defense": 800, "elite": False, "agility_layers": 40, "trials": 8},
            {"base_attack": 954, "defense": 800, "elite": True, "trials": 8},
        ]
        provider = TracingProvider([
            ModelTurn("", [ToolCall("simulate_clementia_s3", json.dumps(scenario), str(i))
                           for i, scenario in enumerate(scenarios)], []),
            ModelTurn("一直选精锐。", [], []),
            ModelTurn("还是选精锐。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("只比较普通克和精锐克从开战到第60秒的累计伤害，差多少？", "group", "member")

        self.assertIn("没有得到可核对的累计伤害", reply)
        self.assertNotIn("选精锐", reply)
        self.assertEqual(len(provider.requests), 3)

    async def test_whole_window_comparison_requires_damage_from_ordinary_attacks(self):
        overall = {"base_attack": 954, "swallowed_attack": 4700, "defense": 800,
                   "start_time_s": 17, "trials": 8, "battle_checkpoints_s": [0, 60]}

        def compare(**options):
            return ModelTurn("", [ToolCall("simulate_clementia_s3", json.dumps({
                **overall, **options, "elite": elite,
            }), str(elite)) for elite in (False, True)], [])

        provider = TracingProvider([
            compare(), ModelTurn("只看首轮技能，选精锐。", [], []), compare(battle_duration_s=60),
            ModelTurn("已计算 60 秒窗口的技能和普攻。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("比较普通和精锐克莱门莎的整场60秒累计伤害，计入普攻。", "group", "member")

        self.assertEqual(reply, "已计算 60 秒窗口的技能和普攻。")
        self.assertEqual(len(provider.requests), 4)
        self.assertTrue(all("battle_window" in json.loads(row["output"]) for row in provider.requests[-1]["history"][-2:]))

    async def test_group_report_is_arranged_in_the_same_model_turn_as_the_explanation(self):
        tool = ToolCall("simulate_clementia_s3", json.dumps({
            "base_attack": 954, "defense": 800, "trials": 8,
            "start_time_s": 17, "battle_duration_s": 20, "battle_checkpoints_s": [0, 20],
        }), "simulation")
        provider = TracingProvider([
            ModelTurn("", [tool], []),
            ModelTurn(json.dumps({
                "title": "克莱门莎短窗", "conclusion": "第 20 秒使用累计伤害。",
                "blocks": [{"id": "chart-extra-1", "note": "本题目标防御 800。"}],
            }, ensure_ascii=False), [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)
        question = "卫戍协议克莱门莎的整场20秒累计伤害怎么算？"
        with capture_report(True) as report, capture_charts() as charts:
            reply = await assistant.answer(question, "group", "member")
            title, _, sections = compose_report(report, question, reply, charts)
        self.assertEqual(title, "克莱门莎短窗")
        self.assertEqual(sections[0]["kind"], "chart")
        self.assertIn("本题目标防御 800。", reply)
        self.assertEqual(len(provider.requests), 2)
        self.assertIn('"chart-extra-1"', provider.requests[1]["instructions"])
        self.assertEqual(report.metadata, "规程 1.0.1")

    async def test_simulation_trial_limit_applies_across_all_rounds_of_one_reply(self):
        def sample_calls(*counts):
            return [ToolCall("simulate_clementia_s3", json.dumps({
                "base_attack": 954, "defense": 800, "trials": count,
            }), str(index)) for index, count in enumerate(counts)]

        provider = TracingProvider([
            ModelTurn("", sample_calls(MAX_CLEMENTIA_TRIALS), []),
            ModelTurn("", sample_calls(MAX_CLEMENTIA_TRIALS, 1), []),
            ModelTurn("已完成仿真。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        def calculate(name, arguments):
            return {"trials": arguments["trials"], "inputs": arguments}

        with patch.object(assistant, "_calculate", side_effect=calculate) as simulated:
            reply = await assistant.answer("卫戍协议克莱门莎的仿真", "group", "member")

        self.assertEqual(reply, "已完成仿真。")
        self.assertEqual([entry.args[1]["trials"] for entry in simulated.call_args_list], [MAX_CLEMENTIA_TRIALS] * 2)
        results = [json.loads(item["output"]) for item in provider.requests[-1]["history"][-3:]]
        self.assertEqual([result["trials"] for result in results[:2]], [MAX_CLEMENTIA_TRIALS] * 2)
        self.assertIn(f"上限为 {2 * MAX_CLEMENTIA_TRIALS:,} 次", results[2]["error"])
        self.assertIn("剩余 0 次", results[2]["error"])

    async def test_simulation_trial_limit_checks_the_default_for_omitted_trials(self):
        remaining = DEFAULT_CLEMENTIA_TRIALS - 1
        trials = (MAX_CLEMENTIA_TRIALS, MAX_CLEMENTIA_TRIALS - remaining)
        arguments = {"base_attack": 954, "defense": 800}
        calls = [ToolCall("simulate_clementia_s3", json.dumps({**arguments, "trials": count}), str(index))
                 for index, count in enumerate(trials)]
        calls.append(ToolCall("simulate_clementia_s3", json.dumps(arguments), "omitted"))
        provider = TracingProvider([ModelTurn("", calls, []), ModelTurn("已完成仿真。", [], [])])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        def calculate(name, inputs):
            return {"trials": inputs.get("trials", DEFAULT_CLEMENTIA_TRIALS), "inputs": inputs}

        with patch.object(assistant, "_calculate", side_effect=calculate) as simulated:
            reply = await assistant.answer("卫戍协议克莱门莎的仿真", "group", "member")

        self.assertEqual(reply, "已完成仿真。")
        self.assertEqual(simulated.call_count, 2)
        result = json.loads(provider.requests[-1]["history"][-1]["output"])
        self.assertIn(f"剩余 {remaining:,} 次", result["error"])

    async def test_dps_comparison_cannot_use_only_per_hit_damage(self):
        provider = TracingProvider([
            ModelTurn("", [ToolCall("calculate_damage_packet", json.dumps({
                "attack": amount, "damage_type": "physical", "mitigation_stat": 100,
            }), str(amount)) for amount in (500, 800)], []),
            ModelTurn("选攻击高的。", [], []),
            ModelTurn("还是选攻击高的。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("普通跟精锐哪个 DPS 高？", "group", "member")

        results = [json.loads(item["output"]) for item in provider.requests[1]["history"][-2:]]
        self.assertTrue(all("error" not in result for result in results))
        self.assertIn("没有得到可核对的计算结果", reply)

    async def test_probability_comparison_uses_valid_results_from_the_local_scan(self):
        args = {
            "calculator": "calculate_draw_probability",
            "baseline": {"population": 4, "targets": 2, "draws": 1},
            "cases": [{"label": "抽两个", "overrides": {"draws": 2}}],
            "metric_path": ["probability"],
        }
        provider = TracingProvider([
            ModelTurn("", [ToolCall("scan_scenarios", json.dumps(args), "scan")], []),
            ModelTurn("抽一个的命中概率是50%，抽两个是83.3%。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("Ban 位四个候选其中两个是目标，抽一个还是抽两个，等权无放回概率差多少？", "group", "member")

        self.assertEqual(reply, "抽一个的命中概率是50%，抽两个是83.3%。")
        self.assertEqual(len(provider.requests), 2)
        result = json.loads(provider.requests[1]["history"][-1]["output"])
        self.assertEqual(result["baseline"]["value"], 0.5)
        self.assertAlmostEqual(result["cases"][0]["value"], 5 / 6)


class FixedRouter:
    def __init__(self, topic):
        self.topic = topic
        self.previous = []

    async def classify(self, question, *, previous_question, previous_topic, game_hint):
        self.previous.append((previous_question, previous_topic))
        return self.topic


class TracingProvider:
    supports_web_search = True
    supports_public_search = False
    requires_tool_reasoning_replay = False

    def __init__(self, turns):
        self.turns = iter(turns)
        self.requests = []

    async def request(self, instructions, history, tools, *, compact=False):
        self.requests.append({"instructions": instructions, "history": list(history), "tools": tools, "compact": compact})
        turn = next(self.turns)
        if isinstance(turn, Exception):
            raise turn
        return turn

    def tool_result(self, call_id, output):
        return {"type": "function_call_output", "call_id": call_id, "output": output}


class BaseGameStore:
    def __init__(self):
        self.calls = []

    def search(self, query, limit, *, base_game_only=False):
        self.calls.append((limit, base_game_only))
        return []


class RejectingCache:
    def search_cached(self, *args, **kwargs):
        raise AssertionError("The base game lane must not consult web supplements")

    async def search_web(self, *args, **kwargs):
        raise AssertionError("The base game lane must never execute web search")
