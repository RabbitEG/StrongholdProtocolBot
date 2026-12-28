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
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.calculator import DEFAULT_CLEMENTIA_TRIALS, MAX_CLEMENTIA_TRIALS
from stronghold.damage_windows import compare_damage_windows
from stronghold.group_memory import GroupMemory
from stronghold.providers import ModelTurn, OpenAIProvider, ToolCall
from stronghold.qq import EVENT_PATH, create_app
from stronghold.report_data import capture_charts
from stronghold.report_html import report_html_pages
from stronghold.report_layout import capture_report, compose_report
from stronghold.routing import AnalysisProfile, RouteResult, Topic, TopicRouter
from stronghold.store import KnowledgeStore
from stronghold.usage import measure_usage


class SampleStore:
    def status(self):
        return {"available": True, "patch": "1.0.1", "path": "/local/private"}

    def search(self, query, limit):
        return [{"title": "精锐红蒂", "text": "红蒂 S3 需要 38 技力", "revision": 30}]


def compare_clementia_bosses(layers):
    plan_a = {"base_attack": 840, "swallowed_attack": 4700, "agility_layers": 40, "start_time_s": 31}
    plan_b = {"base_attack": 954, "swallowed_attack": 4700, "elite": True, "start_time_s": 17}
    return ToolCall("compare_round15_clementia_bosses", json.dumps({
        "plan_a": dict(plan_a, aegir_layers=layers), "plan_b": dict(plan_b, aegir_layers=layers),
        "battle_checkpoints_s": [0, 17, 31, 60, 120], "trials": 8,
    }), f"bosses_{layers}")


def model_response(output, service_tier="ultrafast", **fields):
    return httpx.Response(200, json={
        "id": "resp_test",
        "model": "gpt-6.2-sol",
        "object": "response",
        "status": "completed",
        "service_tier": service_tier,
        "output": output,
        **fields,
    })


class AssistantTest(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
    async def test_mode_talent_lookup_exposes_resolved_loadout_without_hit_objectives(self):
        from stronghold.battle_engine import BattleEngine
        from tests.test_route_paths import response
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["lookup"])]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([ModelTurn("按当前配置核对天赋原文。", [], [])])
        assistant = Assistant(provider, KnowledgeStore(), router=router, public_search=False,
                              battle_engine=BattleEngine.configured())
        await assistant.answer("规程里精锐蓝毒的天赋效果是什么？", "room", "actor")
        request = provider.requests[0]
        evidence = json.dumps(request["history"], ensure_ascii=False)
        self.assertIn("卫戍当前配置下的天赋和特质", evidence)
        self.assertIn("中毒", evidence)
        self.assertIn("潜能", evidence)
        self.assertIn("天赋与卫戍特质分别核对", request["instructions"])

    async def test_controller_reference_available_without_named_unit_only_in_mode(self):
        from stronghold.operator_aliases import OperatorAliases
        from stronghold.covenants import MANUAL_CAST_RULE
        store = SampleStore()
        store.search = lambda query, **kwargs: []
        assistant = Assistant(TracingProvider([]), store, public_search=False)
        aliases = OperatorAliases()
        for text in ("手动触发后有操作间隔么", "自动施放的条件", "充能技能的释放"):
            with self.subTest(text=text):
                data = await assistant._evidence(text, limit=2, core=True, aliases=aliases)
                self.assertFalse(data["matches"])
                self.assertEqual(data["manual_cast_rule"], MANUAL_CAST_RULE)
        for text, core in (("手动触发", False), ("刷新概率", True)):
            data = await assistant._evidence(text, limit=2, core=core, aliases=aliases)
            self.assertNotIn("manual_cast_rule", data)
        for core in (False, True):
            data = await assistant._evidence("单段上限是如何处理的", limit=2, core=core, aliases=aliases)
            self.assertEqual("hit_limit_rule" in data, core)
            if core:
                self.assertIn("固定训练靶默认关闭", data["hit_limit_rule"])
                self.assertIn("领袖仿真始终启用", data["hit_limit_rule"])

    async def test_covenant_identity_uses_roster_before_model_and_saves_original_question(self):
        store = SampleStore()
        store.operator_names = lambda: ["波登可", "锏"]
        store.covenant_operator_aliases = lambda: {
            "迅捷聚合": ("波登可",), "卡西米尔莱塔尼亚谢拉格": ("锏",),
        }
        route = TracingProvider([ModelTurn(json.dumps({
            "topic": topic, "profile": None, "work": "lookup", "followup": False, "reference_id": None,
            "damage_model": "L1", "compare": False, "compare_targets": False, "sweep": False,
            "equal_damage": False, "all_leaders": False, "aggregate_leaders": False, "review_conditions": False,
        }), [], []) for topic in ("arknights_other", "off_topic", "off_topic")])
        provider = TracingProvider([ModelTurn(text, [], []) for text in (
            "波登可拥有迅捷、聚合盟约。", "卡西米尔、莱塔尼亚、谢拉格共同对应锏。",
            "迅捷和聚合的交集是波登可。")])
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            assistant = Assistant(provider, store, group_memory=memory, public_search=False,
                                  router=TopicRouter(mode="model", model_primary=route), require_numeric_workflow=True)
            for question, name, bonds in (
                ("迅捷聚合是谁", "波登可", ["迅捷", "聚合"]),
                ("卡莱谢是谁", "锏", ["卡西米尔", "莱塔尼亚", "谢拉格"]),
                ("请问迅捷 + 聚合是哪位干员？", "波登可", ["迅捷", "聚合"]),
            ):
                with self.subTest(question=question), capture_answer_receipt() as receipt:
                    reply = await assistant.answer(question, "group", "member")
                    self.assertIn(name, reply)
                    for bond in bonds:
                        self.assertIn(bond, reply)
                    saved = memory.recent_exchanges("group", 1, limit=1)[0]
                    self.assertEqual((saved.id, saved.topic, saved.question), (receipt.exchange_id, "stronghold", question))
                    self.assertIn(name, saved.answer)
                    self.assertIn("盟约组合名册核对", str(provider.requests[-1]["history"]))
                    self.assertIn(name, str(provider.requests[-1]["history"]))
                    self.assertIn("卫戍协议盟约", str(route.requests[-1]["history"]))
        self.assertEqual((len(route.requests), len(provider.requests)), (3, 3))

    async def test_covenant_identity_keeps_ambiguous_overridden_and_other_questions_on_router(self):
        store = SampleStore()
        store.operator_names = lambda: ["波登可", "锏", "真理", "塔露拉"]
        store.covenant_operator_aliases = lambda: {
            "迅捷聚合": ("波登可",), "卡西米尔莱塔尼亚谢拉格": ("锏",), "奥术乌萨斯": ("真理", "塔露拉"),
        }
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            memory.save_operator_alias("group", "卡莱谢", "真理")
            memory.save_operator_alias("group", "迅捷聚合", "塔露拉")
            assistant = Assistant(TracingProvider([]), store, group_memory=memory, public_search=False)
            for group, question in (
                ("group", "卡莱谢是谁"), ("group", "迅捷聚合是谁"),
                ("other", "奥术乌萨斯是谁"), ("other", "波登可是谁"), ("other", "迅捷是谁"),
                ("other", "凑迅捷聚合是谁"), ("other", "迅捷聚合是谁，打领袖伤害多少？"),
                ("other", "明日方舟本体迅捷聚合是谁"), ("other", "卡莱谢谢是谁"), ("other", "和卡莱谢是谁"),
            ):
                with self.subTest(question=question), patch.object(
                    assistant.router, "route", return_value=RouteResult(Topic.OFF_TOPIC),
                ) as route:
                    await assistant.answer(question, group, "member")
                    route.assert_awaited_once()

    async def test_size_question_without_quote_uses_previous_members_own_actor(self):
        provider = TracingProvider([ModelTurn("差别不大。", [], []) for _ in range(3)])
        store = SampleStore()
        store.operator_names = lambda: ["塔露拉", "克莱门莎"]
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            memory.add_exchange("g", 1, "a", "stronghold", "200奥术要叠灵巧吗", "塔露拉领袖输出接近。")
            memory.add_exchange("g", 1, "b", "stronghold", "阿戈尔", "克莱门莎")
            assistant = Assistant(provider, store, group_memory=memory, public_search=False,
                                  battle_engine=object(), require_numeric_workflow=True)
            with capture_answer_receipt() as receipt:
                await assistant.answer("打大型boss是不是应该比小boss伤害高很多，为什么看上去差不多", "g", "a")
        plan = next(e for e in receipt.trace if e["stage"] == "plan")
        self.assertTrue(plan["compare_targets"])
        self.assertEqual(plan["required_calculators"], ["run_battle_experiment"])
        payload = json.loads(provider.requests[0]["history"][-1]["content"].split("\n")[1])
        self.assertEqual(payload["沿用的输出干员"], "塔露拉")

    async def test_quoted_size_followup_uses_actor_from_answer_and_rejects_untested_targets(self):
        route = TracingProvider([ModelTurn(json.dumps({
            "topic": "stronghold", "profile": "mechanics", "work": "lookup", "followup": False,
            "reference_id": None, "damage_model": "L1", "compare": False, "compare_targets": False,
            "sweep": False, "equal_damage": False, "all_leaders": False,
            "aggregate_leaders": False, "review_conditions": False,
        }), [], [])])
        provider = TracingProvider([ModelTurn("差别不大。", [], []) for _ in range(3)])
        store = SampleStore()
        store.operator_names = lambda: ["塔露拉", "克莱门莎"]
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            old = memory.add_exchange("g", 1, "a", "stronghold", "200奥术229迅捷还要叠灵巧吗？", "只看塔露拉打领袖，收益很低。")
            memory.bind_reply("g", old, "-301")
            memory.add_exchange("g", 1, "b", "stronghold", "克莱门莎能吞几个？", "另一个话题")
            assistant = Assistant(provider, store, group_memory=memory, public_search=False,
                                  router=TopicRouter(mode="model", model_primary=route), battle_engine=object(),
                                  require_numeric_workflow=True)
            with capture_answer_receipt() as receipt:
                await assistant.answer("打大型boss是不是应该比小boss伤害高很多，为什么看上去差不多",
                                       "g", "b", reply_message_id="-301")
        plan = next(e for e in receipt.trace if e["stage"] == "plan")
        self.assertTrue(plan["compare_targets"])
        self.assertEqual(plan["required_calculators"], ["run_battle_experiment"])
        payload = json.loads(provider.requests[0]["history"][-1]["content"].split("\n")[1])
        self.assertEqual(payload["沿用的输出干员"], "塔露拉")
        self.assertNotIn("克莱门莎", str(payload))
        self.assertNotIn("verified_answer", [e["stage"] for e in receipt.trace])

    async def test_model_route_uses_battle_workflow_and_anchors_an_unmarked_followup(self):
        route = TracingProvider([ModelTurn(json.dumps({
            "topic": "stronghold", "profile": "mechanics", "work": "battle",
            "followup": True, "reference_id": None, "damage_model": "L1",
            "compare": False, "compare_targets": True, "sweep": False, "equal_damage": False, "all_leaders": False,
            "aggregate_leaders": False, "review_conditions": False,
        }), [], [])])
        router = TopicRouter(mode="model", model_primary=route)
        provider = TracingProvider([ModelTurn("两次的结果差不多。", [], []) for _ in range(2)])
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            memory.add_exchange("group", 1, "member", "stronghold", "塔露拉打大小体型领袖", "同条件下伤害接近")
            memory.add_exchange("group", 1, "other", "stronghold", "克莱门莎打胄", "结论")
            assistant = Assistant(provider, SampleStore(), group_memory=memory, public_search=False, router=router,
                                  battle_engine=object(), require_numeric_workflow=True)
            with capture_answer_receipt() as receipt:
                await assistant.answer("按理说怎么会差不多？", "group", "member")
        plan = next(event for event in receipt.trace if event["stage"] == "plan")
        self.assertEqual(plan["required_calculators"], ["run_battle_experiment"])
        self.assertEqual(plan["damage_model"], "L1")
        state = json.loads(route.requests[0]["history"][0]["content"])
        self.assertEqual(state["previous_question"], "塔露拉打大小体型领袖")
        anchor = json.loads(provider.requests[0]["history"][-1]["content"].split("\n")[1])["本轮承接的问答"]
        self.assertEqual(anchor["提问者"], "当前提问者")
        self.assertEqual(anchor["问题"], "塔露拉打大小体型领袖")

    async def test_model_route_runs_before_local_pool_parser(self):
        route = TracingProvider([ModelTurn(json.dumps({
            "topic": "off_topic", "profile": None, "work": "lookup",
            "followup": False, "reference_id": None, "damage_model": "L1",
            "compare": False, "compare_targets": False, "sweep": False, "equal_damage": False, "all_leaders": False,
            "aggregate_leaders": False, "review_conditions": False,
        }), [], [])])
        router = TopicRouter(mode="model", model_primary=route)
        assistant = Assistant(TracingProvider([]), SampleStore(), public_search=False, router=router)
        with patch("stronghold.assistant.ban_arguments", side_effect=AssertionError("local pool parser")):
            with capture_answer_receipt() as receipt:
                await assistant.answer("ban精灵奥迅远、乌萨斯萨尔贡叙拉古炎维，五本还剩哪些干员", "group", "member")
        decision = next(event for event in receipt.trace if event["stage"] == "route")
        self.assertEqual((decision["source"], decision["topic"]), ("model", "off_topic"))

    async def test_multiple_banned_roster_tiers_and_followup_reuse_the_same_bans(self):
        store = KnowledgeStore()
        if store.status().get("patch") != "1.0.1" or not store.roster():
            self.skipTest("需要当前版本的干员名册")
        assistant = Assistant(object(), store, public_search=False, require_numeric_workflow=True)
        bans = "ban炎灵奥不屈乌萨斯谢叙莱坚守助力，"
        for question in (bans + "四本五本还剩谁", bans + "四阶五阶还剩谁", "那四阶和五阶呢"):
            reply = await assistant.answer(question, "group", "player")
            self.assertIn("4 阶常驻调配池剩 17 / 27 人", reply)
            self.assertIn("5 阶常驻调配池剩 15 / 25 人", reply)
            self.assertIn("4 阶常驻\n", reply)
            self.assertIn("5 阶常驻\n", reply)

    async def test_jev_resolves_skill_words_and_keeps_local_fallback(self):
        store = KnowledgeStore()
        name = "荒芜拉普兰德"
        if store.skill_titles((name,)).get(name, {}).get(3) != "终幕·浩劫":
            self.skipTest("需要荒芜拉普兰德的本地技能资料")

        class Router:
            skill_intent_enabled = True

            def __init__(self):
                self.calls = []
                self.decision = {}

            async def classify_skills(self, question, **kwargs):
                self.calls.append((question, kwargs))
                return self.decision

        router = Router()
        assistant = Assistant(object(), store, router=router, public_search=False)
        aliases = assistant._operator_aliases(None)
        resolve = assistant._resolve_player_skills
        self.assertEqual(await resolve("异拉带2件狙击镜，叠300层奥术", aliases), {})
        self.assertEqual(router.calls, [])

        router.decision = {name: (3,)}
        self.assertEqual(await resolve("异拉这次用终幕·浩劫", aliases), {name: (3,)})
        self.assertEqual(router.calls[0][0], "荒芜拉普兰德这次用终幕·浩劫")
        self.assertEqual(router.calls[0][1]["skill_titles"][name][3], "终幕·浩劫")
        self.assertEqual(await resolve("异拉带S2", aliases), {name: (2,)})

        router.decision = {name: (2,)}
        self.assertEqual(await resolve("异拉S3先别用，这次只算S2", aliases), {name: (2,)})
        self.assertEqual(await resolve("那换成S3呢", aliases, previous_question="异拉用S2打胄"), {name: (3,)})
        self.assertEqual(router.calls[-1][1]["previous_question"], "荒芜拉普兰德用s2打胄")

        router.decision = {name: ()}
        self.assertEqual(await resolve("异拉S3先别用，这次按默认", aliases), {})

        router.decision = {}
        self.assertEqual(await resolve("异拉带S2", aliases), {name: (2,)})

        router.decision = {"浊心斯卡蒂": (2, 3), "克莱门莎": (2, 3)}
        self.assertEqual(await resolve("红蒂带二还是三对克莱门莎增伤多", aliases), {"浊心斯卡蒂": (2, 3)})
        self.assertEqual(router.calls[-1][1]["operators"], ("浊心斯卡蒂",))

        router.decision = {"浊心斯卡蒂": (3,), "克莱门莎": (3,)}
        both = {"浊心斯卡蒂": (3,), "克莱门莎": (3,)}
        self.assertEqual(await resolve("红蒂和克莱门莎都用S3，算一场的输出", aliases), both)

    async def test_reported_round_seven_shop_question_answers_acquisition(self):
        store = KnowledgeStore()
        if store.status().get("patch") != "1.0.1" or "华法琳" not in store.operator_names():
            self.skipTest("需要当前名册和策略资料")

        class NoModel:
            supports_web_search = False

            async def request(self, *args, **kwargs):
                raise AssertionError("应按调配池和商店抽取模型计算")

        assistant = Assistant(NoModel(), store, public_search=False, require_numeric_workflow=True)
        reply = await assistant.answer(
            "在ban精准不屈远见突袭和坚守的情况下，第7回合能抓到华法林的概率有多大，策略是复奏",
            "group", "member",
        )
        self.assertIn("每排", reply.splitlines()[0])
        self.assertIn("9.25%", reply)
        self.assertIn("二重奏", reply)
        self.assertIn("53.98%", reply)

    async def test_group_skill_defaults_reach_lookup_and_explicit_choices_win(self):
        store = KnowledgeStore()
        if not store.skill_profiles("浊心斯卡蒂", 3):
            self.skipTest("需要包含浊心斯卡蒂技能的本地资料")
        requests = []

        def model(request):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                return model_response([
                    {"type": "function_call", "name": "lookup_operator", "call_id": call_id,
                     "arguments": json.dumps({"name": "红蒂", "skill_number": skill}, ensure_ascii=False)}
                    for call_id, skill in (("default", None), ("manual", 2))
                ], service_tier="default")
            return model_response([{"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": "浊心斯卡蒂技能资料", "annotations": []},
            ]}], service_tier="default")

        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            async with AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(model))) as client:
                assistant = Assistant(OpenAIProvider(client, "gpt-6.2-sol", "default", "max"), store,
                                      group_memory=memory, public_search=False)
                await assistant.skill_preferences("group", "skill_set", "红蒂 S3 S2")
                self.assertEqual(memory.skill_preferences("group"), {"浊心斯卡蒂": (3, 2)})
                self.assertEqual(memory.skill_preferences("other"), {"浊心斯卡蒂": (3, 2)})
                self.assertIn("浊心斯卡蒂技能资料", await assistant.answer("只查表：红蒂的技能说明", "group", "user"))

        self.assertIn("本题相关的全局实战技能偏好", requests[0]["input"][-1]["content"])
        outputs = {
            message["call_id"]: json.loads(message["output"])
            for message in requests[1]["input"] if message.get("type") == "function_call_output"
        }
        self.assertEqual(outputs["default"]["skills"][0]["skill_number"], 3)
        self.assertEqual(outputs["manual"]["skills"][0]["skill_number"], 2)
        self.assertEqual(outputs["default"]["group_skill_preference"]["alternatives"], [2])

    async def test_group_alias_reaches_retrieval_and_tools_with_request_only_reasoning(self):
        store = KnowledgeStore()
        if "霍尔海雅" not in store.operator_names():
            self.skipTest("需要包含霍尔海雅的本地资料快照")
        requests = []

        def model(request):
            payload = json.loads(request.content)
            requests.append(payload)
            turn = len(requests)
            if turn == 1:
                return model_response([{"type": "function_call", "name": "lookup_operator_alias",
                                        "call_id": "a", "arguments": '{"query":"群雅"}'}], service_tier="default")
            if turn == 2:
                return model_response([{"type": "function_call", "name": "lookup_operator",
                                        "call_id": "b", "arguments": '{"name":"群雅","skill_number":3}'}],
                                      service_tier="default")
            return model_response([{"type": "message", "role": "assistant",
                                    "content": [{"type": "output_text", "text": "霍尔海雅", "annotations": []}]}], service_tier="default")

        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            transport = httpx.MockTransport(model)
            async with AsyncOpenAI(api_key="test", http_client=httpx.AsyncClient(transport=transport)) as client:
                provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")
                assistant = Assistant(provider, store, group_memory=memory, public_search=False)
                await assistant.operator_aliases("local", "alias_group_set", "群雅 雅雅", author_id="member")
                await assistant.operator_aliases("local", "alias_group_set", "海雅 霍尔海娅", author_id="member")
                await assistant.operator_aliases("local", "alias_confirm", "", author_id="member")
                await assistant.operator_aliases("local", "alias_group_set", "转职件 蛋", author_id="member")
                self.assertEqual(memory.operator_aliases("local"), {
                    "群雅": "霍尔海雅", "海雅": "霍尔海雅", "转职件": "变形同构体",
                })
                memory.save_operator_alias("local", "两个候选", "贝洛内/佩佩")
                choices = await assistant.operator_aliases("local", "alias_group_set", "歧义 两个候选", author_id="member")
                self.assertIn("贝洛内（干员）", choices)
                self.assertIn("/yes 2", choices)
                self.assertIn("霍尔海雅", await assistant.answer(
                    "群雅的三技能需要多少初始技力？", "local", "member", reasoning_effort="high",
                ))
                self.assertIn("霍尔海雅", await assistant.answer("霍尔海娅的第三技能是什么？", "local", "member"))

        self.assertEqual([item["reasoning"]["effort"] for item in requests], ["high", "high", "high", "max"])
        first = requests[0]["input"][-1]["content"]
        self.assertIn("本题干员别名", first)
        self.assertIn("霍尔海雅", first)
        mapping = json.loads(requests[1]["input"][-1]["output"])
        self.assertEqual(mapping["operators"], ["霍尔海雅"])
        self.assertEqual(mapping["aliases"][0]["source"], "本群")
        details = json.loads(requests[2]["input"][-1]["output"])
        self.assertEqual(details["skills"][0]["operator"], "霍尔海雅")
        self.assertIn("本题干员名称候选", requests[3]["input"][-1]["content"])
        self.assertEqual(provider.reasoning_effort, "max")

    async def test_group_mention_through_responses_tools_and_back(self):
        requests = []
        sent = asyncio.Event()

        def model(request):
            payload = json.loads(request.content)
            requests.append(payload)
            self.assertEqual(request.url.path, "/v1/responses")
            self.assertEqual(payload["model"], "gpt-6.2-sol")
            self.assertEqual(payload["service_tier"], "ultrafast")
            self.assertEqual(payload["reasoning"]["effort"], "max")
            self.assertEqual(payload["max_output_tokens"], 64_000)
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
            self.assertEqual(payload["message"][0]["data"]["text"].split("\n", 1)[0], "已算出两轮对轴。")
            sent.set()
            return httpx.Response(200, json={"retcode": 0, "status": "ok"})

        async with AsyncOpenAI(
            api_key="sample", base_url="https://api.example.test/v1",
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(model)),
        ) as client:
            assistant = Assistant(OpenAIProvider(client, "gpt-6.2-sol", "ultrafast", "max"), SampleStore())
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

    async def test_capped_tool_free_max_reply_finishes_at_high_with_same_evidence(self):
        requests = []
        steps = (
            ("search_reference", '{"query":"不融冰"}'),
            ("evaluate_equipment", '{"equipped":[{"name":"不融冰"}]}'),
            ("compare_secondary_conversion", '{"kjerag_layers":100,"victoria_layers":100}'),
        )
        final = "已按相同条件算出谢拉格和维多利亚的收益。"

        def model(request):
            payload = json.loads(request.content)
            requests.append(payload)
            attempt = len(requests)
            capped = attempt == 4
            output_tokens = 12_000 if capped else 100
            fields = {
                "reasoning": {"effort": payload["reasoning"]["effort"]},
                "usage": {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 0},
                          "output_tokens": output_tokens,
                          "output_tokens_details": {"reasoning_tokens": 12_000 if capped else 50},
                          "total_tokens": 100 + output_tokens},
            }
            if attempt <= len(steps):
                name, arguments = steps[attempt - 1]
                return model_response([{"type": "function_call", "name": name, "arguments": arguments,
                                        "call_id": f"call_{attempt}"}], "default", **fields)
            if capped:
                return model_response([], "default", status="incomplete",
                                      incomplete_details={"reason": "max_output_tokens"}, **fields)
            return model_response([{
                "type": "message", "id": "final", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": final, "annotations": []}],
            }], "default", **fields)

        async with AsyncOpenAI(
            api_key="sample", base_url="https://api.example.test/v1", max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(model)),
        ) as client:
            provider = OpenAIProvider(client, "gpt-6.2-sol", "default", "max")
            assistant = Assistant(provider, SampleStore(), public_search=False, require_numeric_workflow=True)
            with capture_answer_receipt() as receipt, measure_usage() as usage:
                reply = await assistant.answer("叙转谢还是转维？", "group", "member")

        self.assertEqual(reply, final)
        self.assertIsNone(receipt.failure)
        self.assertEqual(provider.reasoning_effort, "max")
        self.assertEqual([request["reasoning"]["effort"] for request in requests], ["max"] * 4 + ["high"])
        capped, retried = requests[-2:]
        self.assertEqual(capped["max_output_tokens"], 64_000)
        self.assertEqual(capped["tools"], [])
        self.assertEqual(retried["tools"], [])
        capped_results = [item for item in capped["input"] if item.get("type") == "function_call_output"]
        self.assertEqual([item["call_id"] for item in capped_results], ["call_1", "call_2", "call_3"])
        self.assertEqual([item for item in retried["input"] if item.get("type") == "function_call_output"], capped_results)
        results = [json.loads(item["output"]) for item in capped_results]
        self.assertTrue(all("error" not in result for result in results))
        self.assertTrue(results[-1]["worked_examples"]["rows"])
        responses = [event for event in receipt.trace if event["stage"] == "model_response"]
        self.assertEqual([(event["requested_reasoning_effort"], event["status"]) for event in responses[-2:]],
                         [("max", "incomplete"), ("high", "completed")])
        self.assertEqual([event["reasoning_effort"] for event in receipt.trace if event["stage"] == "model_fallback"],
                         ["high"])
        self.assertEqual(usage.calls, 5)
        self.assertEqual(usage.reasoning_tokens, 12_200)

    async def test_connection_loss_after_a_local_calculation_reports_partial_results(self):
        requests = []

        def model(request):
            payload = json.loads(request.content)
            requests.append(payload)
            if len(requests) == 1:
                return model_response([{
                    "type": "function_call", "name": "compare_skill_timing", "call_id": "call_1",
                    "arguments": '{"ammo_duration_s":40,"rounds":2}',
                }])
            raise httpx.RemoteProtocolError("synthetic sensitive transport detail", request=request)

        async with AsyncOpenAI(
            api_key="sample", base_url="https://api.example.test/v1", max_retries=0,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(model)),
        ) as client:
            assistant = Assistant(OpenAIProvider(client, "gpt-6.2-sol", "ultrafast", "medium"), SampleStore())
            with self.assertLogs("stronghold.assistant", "WARNING") as logs:
                reply = await assistant.answer("卫戍协议里红蒂怎么对轴，弹药 40 秒", "group", "member")
        self.assertEqual(len(requests), 2)
        self.assertNotIn("error", json.loads(requests[1]["input"][-1]["output"]))
        self.assertIn("第 2 轮模型调用连接中断", reply)
        self.assertIn("本地计算已完成一部分", reply)
        self.assertIn("RemoteProtocolError", logs.output[0])
        self.assertNotIn("synthetic sensitive transport detail", logs.output[0])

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
            self.assertIn("## QQ 答复写法", item["instructions"])
            self.assertFalse(any("web" in tool["name"] or "public" in tool["name"] for tool in item["tools"]))
        self.assertIn("该工具本轮不可用", provider.requests[-1]["history"][-1]["output"])

    async def test_local_routing_and_default_safe_mode_keep_vague_core_questions_off_the_web(self):
        provider = TracingProvider([
            ModelTurn("", [
                ToolCall("search_web_reference", '{"query":"鼓舞"}', "call_1"),
                ToolCall("search_public_reference", '{"query":"鼓舞"}', "call_2"),
            ], []),
            ModelTurn("按本地资料核对鼓舞。", [], []),
        ])
        store = SampleStore()
        with (
            patch.dict(os.environ, {
                "JEV_MODE": "local", "PRTS_LIVE_SEARCH": "true", "MODEL_PUBLIC_SEARCH": "true",
            }, clear=True),
            patch("stronghold.__main__.make_provider", return_value=provider),
            patch("stronghold.settings.jev_config", side_effect=AssertionError("Jev initialized in local routing mode")),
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

    async def test_timed_out_agility_comparison_returns_locally_computed_results(self):
        timeout = APITimeoutError(httpx.Request("POST", "https://api.example.test/v1/responses"))
        provider = TracingProvider([ModelTurn("", [compare_clementia_bosses(300)], []), timeout])
        assistant = Assistant(provider, SampleStore(), public_search=False, require_numeric_workflow=True)

        question = "假设阿戈尔300层，打第15回合六种隐秘核心，找40灵巧还是找进阶克莱门莎？"
        reply = await assistant.answer(question, "group", "member")

        self.assertIn("第 2 轮模型生成超时", reply)
        result = json.loads(provider.requests[1]["history"][-1]["output"])
        self.assertIn("240 战斗秒", reply)
        self.assertNotIn("equal_mean", result)
        for row in result["bosses"]:
            self.assertIn(row["boss"]["alias"], reply)
            for side in ("a", "b"):
                damage = row[f"plan_{side}"]["battle_window"]["mean_damage"]
                self.assertIn(f"{damage / 1e4:.2f}", reply)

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

    async def test_live_agility_comparison_uses_lookup_calculation_and_final_model_turns(self):
        question = "假设阿戈尔300层或500层，找40灵巧还是找进阶克莱门莎？如果找40灵就来不及进阶的话。"
        comparisons = [compare_clementia_bosses(layers) for layers in (300, 500)]
        final = "已根据两个阿戈尔层数下六种领袖的累计伤害比较进阶和灵巧。"
        provider = TracingProvider([
            ModelTurn("", [ToolCall("lookup_round15_bosses", "{}", "lookup")], []),
            ModelTurn("", comparisons, []),
            ModelTurn(final, [], []),
        ])
        with tempfile.TemporaryDirectory() as directory, patch(
            "stronghold.__main__.make_provider", return_value=provider,
        ), capture_answer_receipt() as receipt, capture_charts() as charts:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            assistant = make_assistant(SampleStore(), group_memory=memory, values={"JEV_MODE": "local"})
            reply = await assistant.answer(question, "group", "member")

        self.assertEqual(len(provider.requests), 3)
        self.assertEqual(reply, final)
        self.assertIsNone(receipt.failure)
        self.assertIsNotNone(receipt.exchange_id)
        self.assertIn("lookup_round15_bosses", {tool["name"] for tool in provider.requests[0]["tools"]})
        self.assertEqual(json.loads(provider.requests[1]["history"][-1]["output"])["round"], 15)
        for result in provider.requests[2]["history"][-2:]:
            evidence = json.loads(result["output"])
            self.assertEqual([row["boss"]["alias"] for row in evidence["bosses"]], list("胄铳管械茧鳍"))
            self.assertNotIn("equal_mean", evidence)
            for row in evidence["bosses"]:
                for side in ("a", "b"):
                    self.assertEqual(row[f"plan_{side}"]["battle_window"]["duration_s"], 240)
        self.assertFalse(charts)
        self.assertEqual(
            [(event["stage"], event.get("round"), event.get("tool")) for event in receipt.trace
             if event["stage"] in {"model_round", "tool", "verified_answer"}],
            [("model_round", 1, None), ("tool", 1, "lookup_round15_bosses"), ("model_round", 2, None),
             ("tool", 2, "compare_round15_clementia_bosses"), ("tool", 2, "compare_round15_clementia_bosses"),
             ("model_round", 3, None), ("verified_answer", 3, None)],
        )

    async def test_explicit_first_s3_window_accepts_single_target_timelines_for_crossover(self):
        shared = {"defense": 800, "swallowed_attack": 4700, "aegir_layers": 300, "trials": 12,
                  "seed": 42, "battle_checkpoints_s": [0, 17, 31, 60, 90, 95, 105, 120]}
        normal = dict(shared, base_attack=840, agility_layers=40, start_time_s=31)
        elite = dict(shared, base_attack=954, elite=True, start_time_s=17)
        comparisons = [ToolCall("simulate_clementia_s3", json.dumps(plan), label)
                       for label, plan in (("normal", normal), ("elite", elite))]
        final = "已按固定单目标首轮 S3 的累计伤害对照时间。"
        provider = TracingProvider([
            ModelTurn("", [ToolCall("search_reference", '{"query":"克莱门莎 侵蚀"}', "lookup")], []),
            ModelTurn("", comparisons, []),
            ModelTurn(final, [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False, require_numeric_workflow=True)
        question = "阿戈尔300层时，普通克莱门莎吃40灵巧和精锐相比，累计伤害何时反超？只算首轮S3，固定单目标。"
        with capture_charts() as charts, capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "member")

        self.assertEqual(reply, final)
        self.assertEqual(len(provider.requests), 3)
        self.assertIsNone(receipt.failure)
        for result in provider.requests[2]["history"][-2:]:
            evidence = json.loads(result["output"])
            self.assertNotIn("battle_window", evidence)
            self.assertTrue(evidence["first_s3_timeline"])
        self.assertEqual(len(charts), 1)
        self.assertEqual(len(charts[0].series), 2)

    async def test_research_completes_six_simulations_after_eight_preparation_calls(self):
        preparation = [ToolCall("search_reference", json.dumps({"query": term}), f"source-{index}")
                       for index, term in enumerate(("克莱门莎面板", "克莱门莎三技能", "克莱门莎特质", "侵蚀", "灵巧"))]
        preparation.extend(ToolCall("evaluate_covenant", json.dumps({
            "covenant": "灵巧", "layers": layers, "member_count": 2,
        }), f"agility-{layers}") for layers in (20, 40))
        preparation.append(ToolCall("calculate_attack_interval", '{"base_interval_seconds":1.2,"attack_speed":150}',
                                    "attack-interval"))
        setups = [(False, 40), (True, None), (True, 20)]
        configurations = [(layers, elite, agility) for layers in (300, 500) for elite, agility in setups]
        simulations = [ToolCall("simulate_clementia_s3", json.dumps({
            "base_attack": 954 if elite else 840, "defense": 800, "swallowed_attack": 4700,
            "aegir_layers": layers, "elite": elite,
            **({"agility_layers": agility} if agility is not None else {}),
            "start_time_s": 17 if elite else 31, "trials": 2, "seed": 42,
            "battle_checkpoints_s": [0, 60, 90, 120],
        }), f"scenario-{index}") for index, (layers, elite, agility) in enumerate(configurations)]
        final = "已根据两档阿戈尔的六个单目标仿真结果比较累计伤害。"
        provider = TracingProvider([
            ModelTurn("", preparation, []), ModelTurn("", simulations, []), ModelTurn(final, [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False, require_numeric_workflow=True)
        question = ("阿戈尔300和500层时，普通克莱门莎40灵巧和精锐无灵巧或20灵巧相比，"
                    "仿真累计伤害何时反超？只算首轮S3，固定单目标。")

        with capture_answer_receipt() as receipt:
            reply = await assistant.answer(question, "group", "member")

        self.assertEqual(len(provider.requests), 3)
        self.assertEqual(reply, final)
        self.assertIsNone(receipt.failure)
        preparation_outputs = [json.loads(item["output"]) for item in provider.requests[1]["history"][-8:]]
        self.assertTrue(all("error" not in result for result in preparation_outputs))
        simulation_turns = provider.requests[2]["history"][-6:]
        self.assertEqual([item["call_id"] for item in simulation_turns], [call.call_id for call in simulations])
        results = [json.loads(item["output"]) for item in simulation_turns]
        self.assertEqual([result["error"] for result in results if "error" in result], [])
        self.assertTrue(all(result.get("completed_trials") == 2 for result in results))
        self.assertEqual([(result["inputs"]["aegir_layers"], result["inputs"]["elite"],
                           result["inputs"].get("agility_layers")) for result in results], configurations)
        self.assertEqual(next(event["plan"] for event in receipt.trace if event["stage"] == "plan"), "research")
        self.assertFalse(any(event["stage"] == "tool_skipped" for event in receipt.trace))

    async def test_short_conversion_uses_the_standard_model_and_tool_loop(self):
        inputs = {"kjerag_layers": 150, "victoria_layers": 60}
        provider = TracingProvider([
            ModelTurn("", [ToolCall("compare_secondary_conversion", json.dumps(inputs), "conversion")], []),
            ModelTurn("在这些示例层数下，转谢要有三成伤害在寒冷中打出才能追平。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)
        with capture_report(True) as report, patch.object(assistant, "_calculate", wraps=assistant._calculate) as calculate:
            answer = await assistant.answer("叙转谢还是转维", "group", "member")

        self.assertEqual(len(provider.requests), 2)
        calculate.assert_called_once_with("compare_secondary_conversion", inputs)
        self.assertIn("三成伤害", answer)
        request = provider.requests[0]
        self.assertIn("QQ 答复写法", request["instructions"])
        self.assertIn("卫戍协议领域决策分析", request["instructions"])
        self.assertIn("compare_secondary_conversion", {tool["name"] for tool in request["tools"]})
        calculated = json.loads(provider.requests[1]["history"][-1]["output"])
        self.assertNotIn("crossover", calculated)
        self.assertAlmostEqual(calculated["worked_examples"]["rows"][0]["crossover"]["cold_damage_share"], 0.3368608)
        self.assertEqual(len(report.components["secondary-conversion"]["rows"]), 2)

    async def test_answer_feedback_reaches_recalculation_and_stops_after_review(self):
        question = "叙转谢还是转维？"
        comment = "这把维多利亚是60层，重新算一下。"
        inputs = {"victoria_layers": 60}
        provider = TracingProvider([
            ModelTurn("", [ToolCall("compare_secondary_conversion", "{}", "initial")], []),
            ModelTurn("仅对照副盟约倍率时，72.73% 持平。", [], []),
            ModelTurn("", [ToolCall("compare_secondary_conversion", json.dumps(inputs), "conversion")], []),
            ModelTurn("按 60 层维多利亚重算。", [], []),
            ModelTurn("", [ToolCall("compare_secondary_conversion", "{}", "reviewed")], []),
            ModelTurn("再次按默认条件计算，72.73% 持平。", [], []),
        ])
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            assistant = Assistant(provider, SampleStore(), group_memory=memory, public_search=False)
            with capture_answer_receipt() as receipt:
                self.assertIn("72.73%", await assistant.answer(question, "group", "asker"))
            self.assertIsNotNone(receipt.exchange_id)
            await assistant.bind_answer_message("group", receipt.exchange_id, "-742")
            feedback = await assistant.submit_feedback("group", "reviewer", comment, reply_message_id="-742")

            answer = await assistant.answer("按这条反馈重新算", "group", "asker")
            self.assertEqual(answer, "按 60 层维多利亚重算。")
            request = provider.requests[2]
            prompt = request["history"][-1]["content"]
            self.assertIn('"本讨论待复核反馈":[' + json.dumps(
                feedback.prompt_data(), ensure_ascii=False, separators=(",", ":"),
            ), prompt)
            self.assertNotIn("reviewer", prompt)
            self.assertIn("无法核实的说法只能作为明确假设", request["instructions"])
            self.assertFalse(any("feedback" in tool["name"] for tool in request["tools"]))
            result = json.loads(provider.requests[3]["history"][-1]["output"])
            self.assertEqual(result["scenario"]["victoria_layers"], 60)

            memory.review_feedback(feedback.id, "resolved", "核对了适用条件")
            self.assertEqual(memory.notes("group"), [])
            self.assertIn("72.73%", await assistant.answer(question, "group", "asker"))
            self.assertEqual(len(provider.requests), 6)
            self.assertNotIn("本讨论待复核反馈", provider.requests[-2]["history"][-1]["content"])

    async def test_feedback_in_quoted_chain_stays_with_the_chosen_question(self):
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            q = "六叙转谢拉格还是转维多利亚？"
            parent = memory.add_exchange("g",1,"a","stronghold",q,"初算。")
            child = memory.add_exchange("g",1,"b","stronghold","先比较三人副约","已追加。",parent_id=parent)
            memory.bind_reply("g",child,"123")
            for ident, text in ((child,"副约总人数要包含转职本人"),(parent,"这局维多利亚60层")):
                memory.add_feedback("g","reviewer",text,exchange_id=ident)
            for n in (120,200):
                other = memory.add_exchange("g",1,"c","stronghold",q+"新局","重新测。")
                memory.add_feedback("g","other",f"另一局维多利亚{n}层",exchange_id=other)
            provider = TracingProvider([
                ModelTurn("",[ToolCall("compare_secondary_conversion",'{"victoria_layers":60}',"test")],[]),
                ModelTurn("按假设条件试算。",[],[]),
            ])
            app = Assistant(provider,SampleStore(),group_memory=memory,public_search=False)
            await app.answer("接着这条，按本题反馈试算。","g","d",reply_message_id="123")
            prompt = provider.requests[0]["history"][-1]["content"]
            self.assertLess(prompt.index("要包含转职本人"),prompt.index("这局维多利亚60层"))
            self.assertNotIn("另一局维多利亚",prompt)
            self.assertNotIn("reviewer",prompt)
            self.assertEqual(len(provider.requests),2)

    async def test_conversion_conflict_is_visible_once_unless_the_model_used_an_alternative(self):
        for mode in ("answered", "partial", "alternative"):
            with self.subTest(mode=mode):
                fields = dict(title="转职", completion="answered", conclusion="按这档条件比较。", blocks=[])
                if mode == "partial":
                    fields.update(completion="partial", conclusion="部分完成，仍缺指定层数。")
                if mode == "alternative":
                    fields["alternative"] = "以线性插值另算，表内是对照。"
                draft = ModelTurn(json.dumps(fields, ensure_ascii=False), [], [])
                provider = TracingProvider([
                    ModelTurn("", [ToolCall("compare_secondary_conversion", "{}", "demo")], []),
                    draft, draft,
                ])
                bot = Assistant(provider, SampleStore(), public_search=False)
                with capture_report(True) as report, capture_answer_receipt() as receipt:
                    answer = await bot.answer("六叙转谢还是转维？这次谢拉格改到125层。", "g", "member")
                if mode == "answered":
                    self.assertEqual(len(provider.requests), 3)
                    self.assertIn("谢拉格 125 层", report.conclusion)
                    self.assertIn("谢拉格 100 层", report.conclusion)
                    self.assertEqual(answer.count("待核对的判断"), 1)
                    self.assertFalse(any(e["stage"] == "verified_answer" for e in receipt.trace))
                else:
                    self.assertNotIn("待核对的判断", answer)
                    self.assertEqual(len(provider.requests), 2)

    async def test_conversion_with_supplied_setup_gets_skill_and_calculates_actual_inputs(self):
        inputs = {"kjerag_layers": 150, "victoria_layers": 60, "cold_damage_share": 0.5}
        provider = TracingProvider([
            ModelTurn("", [ToolCall("compare_secondary_conversion", json.dumps(inputs), "conversion")], []),
            ModelTurn("按 150 谢、60 维和一半有效寒冷完成比较。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)
        answer = await assistant.answer("叙转谢还是转维？150层谢、60层维，寒冷覆盖50%。", "group", "member")

        self.assertIn("150 谢", answer)
        self.assertIn("卫戍协议领域决策分析", provider.requests[0]["instructions"])
        result = json.loads(provider.requests[1]["history"][-1]["output"])
        self.assertEqual(result["scenario"]["kjerag_layers"], 150)
        self.assertEqual(result["scenario"]["victoria_layers"], 60)
        self.assertEqual(result["worked_examples"]["cold_damage_share"], 0.5)
        self.assertAlmostEqual(result["worked_examples"]["rows"][0]["crossover"]["cold_damage_share"], 0.3368608)

    async def test_jev_conversion_decision_requires_the_conversion_calculator(self):
        conversion = ToolCall("compare_secondary_conversion", "{}", "conversion")
        packets = [ToolCall("calculate_damage_packet", json.dumps({
            "damage_type": "physical", "attack": attack, "mitigation_stat": 100,
        }), str(attack)) for attack in (1200, 1300)]
        provider = TracingProvider([
            ModelTurn("", packets, []),
            ModelTurn("只说了两刀的伤害。", [], []),
            ModelTurn("", [conversion], []),
            ModelTurn("已比较转谢和转维。", [], []),
        ])
        assistant = Assistant(
            provider, SampleStore(), router=FixedRouter(Topic.STRONGHOLD, AnalysisProfile.DECISION), public_search=False,
        )

        reply = await assistant.answer("叙转谢还是转维", "group", "member")

        self.assertEqual(reply, "已比较转谢和转维。")
        self.assertIn("compare_secondary_conversion", provider.requests[2]["instructions"])

    async def test_explicit_no_chart_keeps_conversion_table(self):
        for choice, count in [("只看表，不出图", 0), ("画图。算了，改成只要表格", 0), ("", 2), ("给张图", 2)]:
            with self.subTest(choice=choice), capture_charts() as charts, capture_report(True) as report:
                provider = TracingProvider([
                    ModelTurn("", [ToolCall("compare_secondary_conversion", "{}", "conversion")], []),
                    ModelTurn("已比较转谢和转维。", [], []),
                ])
                bot = Assistant(provider, SampleStore(), public_search=False)
                await bot.answer("叙转谢还是转维？" + choice, "group", "member")
                self.assertEqual(len(provider.requests), 2)
                self.assertEqual(len(charts), count)
                self.assertIn("secondary-conversion", report.components)

    async def test_chart_followup_recalculates_and_plots_the_previous_comparison(self):
        conversion = ToolCall("compare_secondary_conversion", "{}", "conversion")
        provider = TracingProvider([
            ModelTurn("", [conversion], []), ModelTurn("两种方案在一定覆盖率下伤害相同。", [], []),
            ModelTurn("", [conversion], []), ModelTurn("折线图如下。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)
        await assistant.answer("叙转谢还是转维？", "group", "member")
        with capture_charts() as charts:
            await assistant.answer("给个折线图", "group", "member")
        self.assertEqual(len(charts), 2)
        self.assertIn("答复用全名", provider.requests[-1]["instructions"])
        self.assertTrue(all(chart.connect_points for chart in charts))

    async def test_equal_damage_function_followup_requires_the_battle_engine(self):
        provider = TracingProvider([ModelTurn("两个人差不多。", [], []),
                                    ModelTurn("部分完成，未能测出等伤关系。", [], [])])
        question = "别的都不变，乌萨斯400层229迅捷，只变奥术和灵巧的话，要求奥尔加和塔露拉伤害差不多，大致奥术和灵巧层数是什么函数关系，每个boss每个阶段都给一张函数图，不需要再列伤害表格"
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            memory.add_exchange("group", 1, "member", Topic.STRONGHOLD.value,
                                "沿用精锐、无装备，90 秒窗口。", "先固定阵容和技能。")
            assistant = Assistant(provider, SampleStore(), group_memory=memory, public_search=False,
                                  battle_engine=object(), require_numeric_workflow=True)
            with capture_answer_receipt() as receipt:
                reply = await assistant.answer(question, "group", "member")
        plan = next(event for event in receipt.trace if event["stage"] == "plan")
        self.assertEqual(plan["plan"], "research")
        self.assertEqual(plan["damage_model"], "L1")
        self.assertEqual(plan["required_calculators"], ["run_battle_experiment"])
        self.assertIn("本轮承接的问答", str(provider.requests[0]["history"]))
        self.assertIn("省略伤害表格", provider.requests[0]["instructions"])
        self.assertIn("等伤关系", reply)

    async def test_standalone_repeated_question_does_not_feed_the_old_reply_back(self):
        provider = TracingProvider([
            ModelTurn("", [ToolCall("compare_secondary_conversion", "{}", "conversion")], []),
            ModelTurn("第一轮实算答复。", [], []),
            ModelTurn("", [ToolCall("compare_secondary_conversion", "{}", "conversion-again")], []),
            ModelTurn("重新用计算器比较了两套转职。", [], []),
        ])
        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "memory.sqlite3")
            assistant = Assistant(provider, SampleStore(), group_memory=memory, public_search=False,
                                  require_numeric_workflow=True)
            question = "叙转谢还是转维？"
            with patch.object(assistant, "_calculate", wraps=assistant._calculate) as calculate:
                first = await assistant.answer(question, "group", "member")
                second = await assistant.answer(question, "group", "member")
            self.assertEqual([item.answer for item in memory.recent_exchanges("group", 1)], [first, second])

        self.assertEqual(first, "第一轮实算答复。")
        self.assertEqual(second, "重新用计算器比较了两套转职。")
        self.assertEqual(len(provider.requests), 4)
        self.assertEqual([call.args[0] for call in calculate.call_args_list], ["compare_secondary_conversion"] * 2)
        for request in provider.requests[2:]:
            self.assertNotIn(first, json.dumps(request["history"], ensure_ascii=False))

    async def test_open_ended_decision_requires_more_than_lookup_rows(self):
        provider = TracingProvider([
            ModelTurn("", [
                ToolCall("evaluate_covenant", '{"covenant":"炎","layers":100,"member_count":3}', "initial"),
                ToolCall("evaluate_covenant", '{"covenant":"炎","layers":100,"member_count":6}', "extended"),
            ], []),
            ModelTurn("一定要开六炎。", [], []),
            ModelTurn("部分完成。只查了盟约，没有得到可核对的计算结果。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)
        answer = await assistant.answer("终局六炎值不值？", "group", "member")
        self.assertIn("没有得到可核对的计算结果", answer)
        self.assertNotIn("一定", answer)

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
        self.assertNotIn("equal_mean", comparison)
        self.assertGreater(comparison["bosses"][0]["battle_damage_delta_a_minus_b"], 0)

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
            ModelTurn("部分完成。只有技能期数据，没有得到可核对的累计伤害。", [], []),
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
        self.assertIn("## QQ 答复写法", provider.requests[1]["instructions"])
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
            ModelTurn("部分完成。单次伤害缺少时间分母，没有得到可核对的计算结果。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False)

        reply = await assistant.answer("普通跟精锐哪个 DPS 高？", "group", "member")

        results = [json.loads(item["output"]) for item in provider.requests[1]["history"][-2:]]
        self.assertTrue(all("error" not in result for result in results))
        self.assertIn("没有得到可核对的计算结果", reply)

    async def test_battle_crossover_rejects_invented_baseline_damage(self):
        estimates = {
            "baseline": 100,
            "combatants": [
                {"name": "荒芜拉普兰德", "windows": [{"start_s": 0, "end_s": 120, "dps": 8000, "multiplier": 1}]},
                {"name": "贝洛内", "windows": [{"start_s": 0, "end_s": 120, "dps": 10000, "multiplier": 1}]},
            ],
        }
        provider = TracingProvider([
            ModelTurn("", [ToolCall("compare_damage_windows", json.dumps(estimates), "sample")], []),
            ModelTurn("估计 226 层就能超过贝洛内。", [], []),
            ModelTurn("部分完成。给定的假设无法确定整场伤害。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False,
                              router=FixedRouter(Topic.STRONGHOLD, AnalysisProfile.MECHANICS))

        with capture_charts() as charts:
            reply = await assistant.answer("六叙400层，荒芜拉普兰德奥术多少才能超过贝洛内？", "group", "member")

        self.assertNotIn("226 层", reply)
        self.assertIn("整场伤害", reply)
        self.assertIn("卫戍协议领域决策分析", provider.requests[0]["instructions"])
        self.assertNotIn("compare_damage_windows", {tool["name"] for tool in provider.requests[0]["tools"]})
        self.assertEqual(list(charts), [])

    async def test_battle_crossover_returns_verified_effects_without_unevidenced_threshold(self):
        provider = TracingProvider([
            ModelTurn("", [ToolCall("evaluate_covenant",
                                    '{"covenant":"奥术","layers":400,"member_count":3}', "arcane")], []),
            ModelTurn("现在已经算出 226 层会反超。",
                      [ToolCall("lookup_round15_bosses", "{}", "boss-rules")], []),
            TimeoutError(),  # The final model turn gets to use both results.
        ])
        assistant = Assistant(provider, SampleStore(), public_search=False, require_numeric_workflow=True)

        with capture_answer_receipt() as receipt:
            reply = await assistant.answer("六叙400层，荒芜拉普兰德奥术多少才能超过贝洛内？", "group", "member")

        self.assertNotIn("226", reply)
        self.assertIn("单次附加法术伤害为攻击力的 180%", reply)
        self.assertIn("法术抗性最多降低 50 点", reply)
        self.assertEqual(len(provider.requests), 3)
        self.assertTrue(receipt.failure)
        self.assertEqual([(event["round"], event["tool"]) for event in receipt.trace if event.get("success")],
                         [(1, "evaluate_covenant"), (2, "lookup_round15_bosses")])

    async def test_jev_lookup_loads_only_the_short_reference_skill_and_tools(self):
        provider = TracingProvider([ModelTurn("这是查到的精锐特质。", [], [])])
        assistant = Assistant(
            provider, SampleStore(), router=FixedRouter(Topic.STRONGHOLD, AnalysisProfile.LOOKUP), public_search=False,
        )
        self.assertIn("查到的精锐特质", await assistant.answer("克莱门莎的精锐特质是什么？", "group", "member"))
        [request] = provider.requests
        self.assertIn("卫戍协议事实查询", request["instructions"])
        self.assertNotIn("用 Python 计算", request["instructions"])
        self.assertNotIn("卫戍协议领域决策分析", request["instructions"])
        tools = {tool["name"] for tool in request["tools"]}
        self.assertIn("lookup_operator", tools)
        self.assertNotIn("simulate_clementia_s3", tools)
        self.assertNotIn("search_web_reference", tools)

    async def test_jev_lookup_cannot_override_an_open_ended_comparison(self):
        provider = TracingProvider([
            ModelTurn("", [ToolCall("compare_secondary_conversion", "{}", "conversion")], []),
            ModelTurn("按本地格式算出两套转职倍率。", [], []),
        ])
        assistant = Assistant(
            provider, SampleStore(), router=FixedRouter(Topic.STRONGHOLD, AnalysisProfile.LOOKUP), public_search=False,
        )
        reply = await assistant.answer("叙转谢还是转维", "group", "member")
        self.assertIn("两套转职", reply)
        self.assertIn("卫戍协议领域决策分析", provider.requests[0]["instructions"])

    async def test_ban_roster_question_routes_directly_and_can_change_tier(self):
        class RosterStore:
            def status(self):
                return {"season": "卫戍协议·规程", "sequence": "Ⅰ", "patch": "1.0.1"}

            def roster(self):
                return [
                    {"tier": 5, "names": ["棘刺"], "covenants": ["伊比利亚", "奥术"]},
                    {"tier": 5, "names": ["隐德来希"], "covenants": ["灵巧", "不屈"]},
                    {"tier": 5, "names": ["冻河"], "covenants": ["乌萨斯", "迅捷"]},
                    {"tier": 5, "names": ["维娜·维多利亚"], "covenants": ["维多利亚", "奇迹"]},
                    {"tier": 6, "names": ["魔王"], "covenants": ["调和"]},
                ]

        provider = TracingProvider([])
        router = FixedRouter(Topic.OFF_TOPIC)
        assistant = Assistant(provider, RosterStore(), router=router, public_search=False)
        question = "ban精灵奥迅远、乌萨斯萨尔贡叙拉古炎维，五本还剩哪些干员"
        with capture_report(True, show_citations=False) as report:
            reply = await assistant.answer(question, "group", "member")
            title, conclusion, sections = compose_report(report, question, reply, ())
        self.assertEqual(conclusion, "5 阶常驻调配池剩 2 / 4 人。")
        self.assertEqual(title, "Ban 后 5 阶调配池还剩谁？")
        document = "".join(report_html_pages(title, conclusion, sections, "", metadata=report.metadata))
        positions = [document.index(marker) for marker in (
            "<h1>Ban 后 5 阶调配池还剩谁？</h1>", ">结论<", ">模拟条件<", "已 Ban 大盟约",
            ">完整分析<", "棘刺（伊比利亚）", ">附录<", "补位原型另计",
        )]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("5 阶常驻调配池剩 2 / 4 人", reply)
        self.assertIn("棘刺（伊比利亚）", reply)
        self.assertIn("隐德来希（不屈）", reply)
        self.assertNotIn("维娜", reply)
        self.assertIn("魔王（调和）", await assistant.answer("那六本呢？", "group", "member"))
        rules = await assistant.answer("Ban 位怎么抽，哪些小盟约不能被 Ban？", "group", "member")
        self.assertIn("11 选 5", rules)
        self.assertIn("免禁 投资人、调和、协防干员、独行、绝技", rules)
        self.assertEqual(provider.requests, [])
        self.assertEqual(router.previous, [])

    async def test_pool_query_preserves_model_interpretation_and_exact_counts(self):
        arguments = {"query": {"events": {"五人全留": {
            "count": {"operators": {"names": ["空弦", "华法琳", "佩佩", "霍尔海雅", "阿米娅"]}},
            "relation": "all",
        }}}}
        provider = TracingProvider([
            ModelTurn("", [ToolCall("lookup_ban_pool", json.dumps(arguments), "pool")], []),
            ModelTurn("五人同时留池看联合事件。", [], []),
        ])
        assistant = Assistant(provider, SampleStore(), router=FixedRouter(Topic.OFF_TOPIC), public_search=False)
        question = "空弦、华法琳、佩佩、霍尔海雅、阿米娅都留在常驻池的概率？"
        with capture_report(True, show_citations=False) as report:
            reply = await assistant.answer(question, "group", "member")
        self.assertIn("14,616 / 116,424", reply)
        self.assertTrue(reply.startswith("五人同时留池看联合事件。"))
        self.assertEqual(len(provider.requests), 2)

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
    def __init__(self, topic, profile=None):
        self.topic = topic
        self.profile = profile
        self.previous = []

    async def route(self, question, *, previous_question, previous_topic, game_hint):
        self.previous.append((previous_question, previous_topic))
        return RouteResult(self.topic, self.profile)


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
