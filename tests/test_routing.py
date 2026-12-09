import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from stronghold.routing import JEV_MODEL, JEV_URL, RoutingMode, Topic, TopicRouter, fallback_topic


def _response(topic: Topic, probability=0.96, confidence=0.9):
    return httpx.Response(200, json={
        "model": JEV_MODEL,
        "answers": {
            "topic": {
                "type": "choice",
                "choice": topic,
                "confidence": confidence,
                "probabilities": {
                    option: probability if option == topic else (1 - probability) / 3
                    for option in Topic
                },
            },
        },
    })


class FallbackTopicTests(unittest.TestCase):
    def test_recognizes_mode_and_normal_game_math_without_jev(self):
        cases = {
            "卫戍协议里克莱门莎吃 700 阿怎么比？": Topic.STRONGHOLD,
            "700阿怎么打？": Topic.STRONGHOLD,
            "位数协议第二回合呢": Topic.STRONGHOLD,
            "换迅捷作战粮呢？": Topic.STRONGHOLD,
            "帮我算算红蒂带2和3哪个对克莱门莎3增伤更多": Topic.STRONGHOLD,
            "给我一下三个拐干员拐和没拐到差多少收益": Topic.STRONGHOLD,
            "鼓舞是不是不重叠，魔王比蒂强吗": Topic.STRONGHOLD,
            "克莱门莎本体的攻击还是吞的更重要？": Topic.STRONGHOLD,
            "序列Ⅰ克莱门莎三技能": Topic.STRONGHOLD,
            "序列I克莱门莎三技能": Topic.STRONGHOLD,
            "浊心斯卡蒂Ｓ３怎么样？": Topic.STRONGHOLD,
            "伤害是直接乘算还是最终乘算？": Topic.STRONGHOLD,
            "明日方舟本体的伤害是直接乘算还是最终乘算？": Topic.ARKNIGHTS_NUMERIC,
            "罗德岛剧情讲了什么？": Topic.ARKNIGHTS_OTHER,
            "查一下天气预报": Topic.OFF_TOPIC,
            "诺亚方舟是什么故事？": Topic.OFF_TOPIC,
            "方舟生存进化的攻击力": Topic.OFF_TOPIC,
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                self.assertEqual(fallback_topic(question), expected)
        self.assertEqual(fallback_topic("澄闪S1的CD", game_hint=True), Topic.STRONGHOLD)

    def test_followup_uses_prior_topic_only_for_a_related_continuation(self):
        self.assertEqual(fallback_topic("那换防御500呢？", Topic.STRONGHOLD), Topic.STRONGHOLD)
        self.assertEqual(fallback_topic("那么晚饭吃什么？", Topic.STRONGHOLD), Topic.OFF_TOPIC)
        self.assertEqual(
            fallback_topic("那明日方舟常规关卡防御按多少？", Topic.STRONGHOLD),
            Topic.ARKNIGHTS_NUMERIC,
        )
        self.assertEqual(fallback_topic("那换防御500呢？", Topic.OFF_TOPIC), Topic.STRONGHOLD)
        self.assertEqual(fallback_topic("那换防御500呢？", Topic.ARKNIGHTS_NUMERIC), Topic.ARKNIGHTS_NUMERIC)
        self.assertEqual(fallback_topic("不讨论卫戍协议，明日方舟攻速怎么计算？", Topic.STRONGHOLD), Topic.ARKNIGHTS_NUMERIC)


class JevTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_mode_never_contacts_typesafe_with_a_key(self):
        def unexpected_request(request):
            self.fail("local mode must not call TypeSafe")

        router = TopicRouter("test-key", mode=RoutingMode.LOCAL, transport=httpx.MockTransport(unexpected_request))
        self.addAsyncCleanup(router.aclose)
        self.assertFalse(router.enabled)
        self.assertEqual(router.status_label, "本地分流")
        self.assertEqual(await router.classify("精锐克莱门莎 S3"), Topic.STRONGHOLD)

    async def test_shadow_records_only_decision_labels_and_does_not_apply_remote_result(self):
        requests = []

        def handler(request):
            requests.append(request)
            return _response(Topic.OFF_TOPIC)

        router = TopicRouter("test-key", mode=RoutingMode.SHADOW, transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(router.aclose)
        with self.assertLogs("stronghold.routing", level="INFO") as logs:
            self.assertEqual(await router.classify("精锐克莱门莎 S3"), Topic.STRONGHOLD)
        self.assertEqual(len(requests), 1)
        self.assertIn("local=stronghold remote=off_topic confident=True", logs.output[0])
        self.assertNotIn("克莱门莎", logs.output[0])
        self.assertIn("试运行", router.status_label)

    async def test_jev_mode_with_missing_key_degrades_to_local(self):
        router = TopicRouter(mode=RoutingMode.JEV)
        self.addAsyncCleanup(router.aclose)
        self.assertFalse(router.enabled)
        self.assertIn("未配置", router.status_label)
        self.assertEqual(await router.classify("查一下天气预报"), Topic.OFF_TOPIC)

    async def test_native_request_uses_typed_choice_and_redacts_context(self):
        async def handler(request):
            self.assertEqual(str(request.url), JEV_URL)
            self.assertEqual(request.headers["Authorization"], "Bearer test-jev-key")
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], JEV_MODEL)
            self.assertNotIn("messages", payload)
            self.assertNotIn("tools", payload)
            self.assertEqual(payload["questions"]["topic"]["type"], "choice")
            self.assertEqual(set(payload["questions"]["topic"]["criteria"]), set(Topic))
            self.assertIn("防御500", payload["state"]["current_question"])
            self.assertIn("卫戍协议", payload["state"]["previous_question"])
            self.assertEqual(payload["state"]["previous_topic"], Topic.STRONGHOLD.value)
            self.assertNotIn("123456789", request.content.decode())
            self.assertNotIn("testsecretkeydo-not-forward", request.content.decode())
            return _response(Topic.STRONGHOLD)

        router = TopicRouter("test-jev-key", transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(router.aclose)
        self.assertEqual(await router.classify(
            "那把防御500呢？ QQ号123456789",
            "卫戍协议里算技能覆盖，密码：testsecretkeydo-not-forward",
            Topic.STRONGHOLD,
        ), Topic.STRONGHOLD)

    async def test_new_topic_omits_previous_question_and_uses_remote_choice(self):
        async def handler(request):
            self.assertEqual(set(json.loads(request.content)["state"]), {"current_question"})
            return _response(Topic.ARKNIGHTS_NUMERIC)

        router = TopicRouter("test-key", transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(router.aclose)
        self.assertEqual(await router.classify(
            "明日方舟本体里泡普卡精二增加多少攻击？", "卫戍协议里克莱门莎", Topic.STRONGHOLD,
        ), Topic.ARKNIGHTS_NUMERIC)

    async def test_weak_and_malformed_decisions_fall_back_without_forcing_core(self):
        responses = [
            _response(Topic.STRONGHOLD, 0.46, 0.3),
            httpx.Response(200, json={"answers": {"topic": {"choice": "core-and-web"}}}),
        ]
        router = TopicRouter("test-key", transport=httpx.MockTransport(lambda request: responses.pop(0)))
        self.addAsyncCleanup(router.aclose)
        self.assertEqual(await router.classify("今天吃什么？"), Topic.OFF_TOPIC)
        self.assertEqual(await router.classify("明日方舟本体的技能怎么回技？"), Topic.ARKNIGHTS_NUMERIC)

    async def test_excluding_the_mode_never_opens_core_on_a_wrong_remote_choice(self):
        router = TopicRouter("test-key", transport=httpx.MockTransport(lambda request: _response(Topic.STRONGHOLD)))
        self.addAsyncCleanup(router.aclose)
        self.assertEqual(await router.classify("这次不是卫戍协议，明日方舟常规关卡防御怎么算？"), Topic.ARKNIGHTS_NUMERIC)

    async def test_explicit_stronghold_scope_takes_precedence_over_jev(self):
        router = TopicRouter("test-key", transport=httpx.MockTransport(lambda request: _response(Topic.OFF_TOPIC)))
        self.addAsyncCleanup(router.aclose)
        self.assertEqual(await router.classify("卫戍协议的第15轮怎么打？"), Topic.STRONGHOLD)

    async def test_cross_member_followup_keeps_the_local_topic_without_sending_prior_text(self):
        def handler(request):
            self.assertEqual(set(json.loads(request.content)["state"]), {"current_question"})
            return _response(Topic.OFF_TOPIC)

        router = TopicRouter("test-key", transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(router.aclose)
        reply = await router.classify("那换成 500 呢？", previous_topic=Topic.STRONGHOLD)
        self.assertEqual(reply, Topic.STRONGHOLD)

    async def test_non_json_response_and_rate_limit_use_local_fallback(self):
        responses = [httpx.Response(200, text="invalid JSON"), httpx.Response(429), _response(Topic.OFF_TOPIC)]
        router = TopicRouter("test-key", transport=httpx.MockTransport(lambda request: responses.pop(0)))
        self.addAsyncCleanup(router.aclose)
        with patch("stronghold.routing.monotonic", return_value=100) as clock:
            self.assertEqual(await router.classify("精锐克莱门莎 S3"), Topic.STRONGHOLD)
            self.assertEqual(await router.classify("精锐克莱门莎 S3"), Topic.STRONGHOLD)
            self.assertIn("暂不可用", router.status_label)
            self.assertEqual(await router.classify("精锐克莱门莎 S3"), Topic.STRONGHOLD)
            self.assertEqual(len(responses), 1)
            clock.return_value = 131
            self.assertEqual(await router.classify("精锐克莱门莎 S3"), Topic.OFF_TOPIC)
        self.assertEqual(responses, [])

    async def test_probe_identifies_missing_and_bad_credentials(self):
        with self.assertRaisesRegex(RuntimeError, "JEV_API_KEY"):
            await TopicRouter().probe("卫戍协议")
        rejected = TopicRouter("test-key", transport=httpx.MockTransport(
            lambda request: httpx.Response(401, json={"message": "secret of the test"}),
        ))
        self.addAsyncCleanup(rejected.aclose)
        with self.assertRaisesRegex(RuntimeError, "^TypeSafe HTTP 401$"):
            await rejected.probe("卫戍协议")
        self.assertEqual(await rejected.classify("卫戍协议 700阿"), Topic.STRONGHOLD)

    async def test_probe_explains_regional_restriction_and_preserves_local_routing(self):
        router = TopicRouter("test-key", transport=httpx.MockTransport(
            lambda request: httpx.Response(451, json={"title": "Typesafe is not available in your region."}),
        ))
        self.addAsyncCleanup(router.aclose)
        with self.assertRaisesRegex(RuntimeError, "HTTP 451.*当前部署地区"):
            await router.probe("卫戍协议")
        self.assertEqual(await router.classify("卫戍协议 700阿"), Topic.STRONGHOLD)

    async def test_region_restriction_pauses_automatic_requests_but_keeps_probe_available(self):
        responses = [
            httpx.Response(451),
            httpx.Response(451),
            _response(Topic.ARKNIGHTS_NUMERIC),
        ]
        router = TopicRouter("test-key", transport=httpx.MockTransport(lambda request: responses.pop(0)))
        self.addAsyncCleanup(router.aclose)
        with patch("stronghold.routing.monotonic", return_value=100) as clock:
            self.assertEqual(await router.classify("卫戍协议 700阿"), Topic.STRONGHOLD)
            self.assertEqual(await router.classify("明日方舟本体攻速怎么算？"), Topic.ARKNIGHTS_NUMERIC)
            self.assertEqual(len(responses), 2)
            with self.assertRaisesRegex(RuntimeError, "HTTP 451"):
                await router.probe("卫戍协议")
            self.assertEqual(len(responses), 1)
            clock.return_value = 401
            self.assertEqual(await router.classify("泡普卡精二了？"), Topic.ARKNIGHTS_NUMERIC)
            self.assertEqual(responses, [])

    async def test_only_explicit_jev_proxy_is_applied(self):
        with patch("stronghold.routing.httpx.AsyncClient", wraps=httpx.AsyncClient) as make_client:
            router = TopicRouter("test-key", proxy_url="http://127.0.0.1:17890")
        self.addAsyncCleanup(router.aclose)
        self.assertFalse(make_client.call_args.kwargs["trust_env"])
        self.assertEqual(str(make_client.call_args.kwargs["proxy"].url), "http://127.0.0.1:17890")

    async def test_probe_reports_real_choice_without_fallback(self):
        router = TopicRouter("test-key", transport=httpx.MockTransport(lambda request: _response(Topic.OFF_TOPIC)))
        self.addAsyncCleanup(router.aclose)
        report = await router.probe("卫戍协议")
        self.assertEqual(report, {
            "provider": "typesafe", "model": JEV_MODEL, "topic": Topic.OFF_TOPIC.value,
            "probability": 0.96, "confidence": 0.9,
        })

    async def test_timeout_uses_local_route_and_does_not_retry(self):
        call_count = 0

        async def handler(request):
            nonlocal call_count
            call_count += 1
            await asyncio.sleep(0.1)
            return _response(Topic.STRONGHOLD)

        router = TopicRouter("test-key", timeout=0.005, transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(router.aclose)
        self.assertEqual(await router.classify("旅游找餐厅"), Topic.OFF_TOPIC)
        self.assertEqual(call_count, 1)


if __name__ == "__main__":
    unittest.main()
