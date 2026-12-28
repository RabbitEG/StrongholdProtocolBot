import base64
import io
from contextlib import redirect_stdout
import hashlib
import json
import os
import re
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from stronghold import _LEGACY_PERSONAL, personal, _personal_auth as auth
from stronghold.probability import DRAW_TOOL, calculate_draw_probability
from stronghold.providers import IncompleteModelResponse, with_reasoning_effort
from stronghold.settings import make_provider


class PersonalInterfaceTests(unittest.TestCase):
    def test_command_help(self):
        from stronghold import __main__
        for args in ([], ["personal"], [_LEGACY_PERSONAL], ["personal", "probe"]):
            out = io.StringIO()
            with patch.object(__main__, "load_config"), patch("sys.argv", ["bot", *args, "--help"]), \
                    redirect_stdout(out), self.assertRaises(SystemExit) as result:
                __main__.main()
            self.assertEqual(result.exception.code, 0)
            self.assertIn("personal", out.getvalue())
            self.assertNotIn(_LEGACY_PERSONAL, out.getvalue().lower())

    def test_previous_import(self):
        from importlib import import_module
        previous = import_module("stronghold." + _LEGACY_PERSONAL)
        self.assertIs(getattr(previous, "open_" + _LEGACY_PERSONAL), personal.open_personal)

    def test_move_whole_profile_directory_once(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)):
            parent = Path(folder) / ".config" / "stronghold-protocol-bot"
            previous = parent / _LEGACY_PERSONAL
            previous.mkdir(mode=0o700, parents=True)
            (previous / "host-id").write_text("device")
            (previous / "work.json").write_text("{}")
            session = personal.PersonalSession("work")
            self.assertEqual(session.root, parent / "personal")
            self.assertEqual(session.path.read_text(), "{}")
            self.assertEqual((session.root / "host-id").read_text(), "device")
            self.assertFalse(previous.exists())
            self.assertEqual(personal.PersonalSession().root, session.root)

    def test_migration_does_not_follow_links(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)):
            parent = Path(folder) / ".config" / "stronghold-protocol-bot"
            parent.mkdir(parents=True)
            (parent / _LEGACY_PERSONAL).symlink_to(folder)
            with self.assertRaisesRegex(ValueError, "符号链接"):
                personal.PersonalSession()

    def test_missing_login_hint(self):
        with tempfile.TemporaryDirectory() as folder:
            session = personal.PersonalSession(root=Path(folder))
            with self.assertRaisesRegex(ValueError, "personal login") as error:
                session.access_token()
            self.assertNotIn(_LEGACY_PERSONAL, str(error.exception).lower())


class LoginTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.session = auth.PersonalSession(root=Path(tmp.name))
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.tokens = dict(scope=auth.SCOPES, token_type="Bearer", refresh_token="rotate", expires_in=3600,
                           access_token="test-access")
        self.subject = "person"
        self.nonce = None
        self.exchange_count = 0
        self.refresh_error = None
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))
        self.addCleanup(self.client.close)

    def browser(self, params, port):
        self.params = params.copy()
        params["redirect_uri"] = "http://127.0.0.1:1455/auth/callback"
        return {"code": "temporary-code", "client_id": "issued"}

    def handle(self, request):
        if request.url.path.endswith("/jwks.json"):
            key = jwt.algorithms.RSAAlgorithm.to_jwk(self.private.public_key(), as_dict=True)
            return httpx.Response(200, json={"keys": [dict(key, kid="test")]})
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(200, json={"revocation_endpoint": auth.ISSUER + "/api/accounts/oauth/revoke"})
        fields = dict((k, v[0]) for k, v in parse_qs(request.content.decode()).items())
        self.assertEqual(fields["client_id"], "issued")
        if request.url.path.endswith("/revoke"):
            self.assertEqual(fields["token"], "rotate")
            return httpx.Response(200)
        self.assertEqual(str(request.url), auth.TOKEN_URL)
        self.assertEqual(fields["resource"], auth.RESOURCE)
        self.exchange_count += 1
        if fields["grant_type"] == "refresh_token":
            self.assertNotIn("scope", fields)
            self.assertEqual(fields["refresh_token"], "rotate")
            if self.refresh_error:
                return httpx.Response(400, json={"error": self.refresh_error})
            return httpx.Response(200, json=dict(self.tokens, access_token="renewed", refresh_token="replaced"))
        self.assertEqual(fields["code"], "temporary-code")
        self.assertEqual(fields["redirect_uri"], "http://127.0.0.1:1455/auth/callback")
        digest = hashlib.sha256(fields["code_verifier"].encode()).digest()
        self.assertEqual(self.params["code_challenge"], base64.urlsafe_b64encode(digest).decode().rstrip("="))
        claims = dict(sub=self.subject, iss=auth.ISSUER, aud="issued", exp=int(time.time()) + 120,
                      nonce=self.nonce or self.params["nonce"])
        signed = jwt.encode(claims, self.private, algorithm="RS256", headers={"kid": "test"})
        return httpx.Response(200, json=dict(self.tokens, id_token=signed))

    def login(self):
        client = httpx.Client(transport=httpx.MockTransport(self.handle))
        with patch.object(auth, "_browser", self.browser), patch.object(httpx, "Client", return_value=client):
            self.session.login()

    def test_loopback_callback_rejects_wrong_state_and_duplicate_fields(self):
        output = Queue()
        with ThreadPoolExecutor(1) as pool, patch("builtins.print", side_effect=lambda s, **kw: output.put(s)):
            params = {"state": "expected"}
            future = pool.submit(auth._browser, params, 0)
            start = re.search(r"http://\S+", output.get(timeout=3)).group()
            with httpx.Client(trust_env=False) as client:
                location = client.get(start).headers["Location"]
                self.assertTrue(location.startswith(auth.ISSUER + "/api/accounts/authorize?"))
                callback = params["redirect_uri"]
                for query in ("state=wrong", "state=expected&code=x&code=y"):
                    self.assertEqual(client.get(callback + "?" + query).status_code, 400)
                client.get(callback + "?state=expected&code=ok")
            self.assertEqual(future.result(timeout=3)["code"], "ok")

    def test_login_reuse_and_logout(self):
        self.login()
        self.assertEqual(self.params["client_id"], auth.DYNAMIC)
        host_id = self.params["ext_agent_host_id"]
        self.assertEqual(self.session.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.session.access_token(), "test-access")
        self.login()
        self.assertEqual(self.params["client_id"], "issued")
        self.assertEqual(self.params["ext_agent_host_id"], host_id)
        self.assertNotIn("agent_name_hint", self.params)
        with patch.object(httpx, "Client", return_value=self.client):
            self.assertTrue(self.session.logout())
        self.assertEqual(json.loads(self.session.path.read_text()), {"client_id": "issued", "subject": "person"})

    def test_no_permission_no_inference(self):
        self.tokens["scope"] = "openid profile email"
        with self.assertRaisesRegex(ValueError, "订阅额度"):
            self.login()
        with self.assertRaisesRegex(ValueError, "login"):
            self.session.access_token()
        self.assertNotIn("test-access", self.session.path.read_text())

    def test_wrong_nonce_or_changed_user_does_not_replace_credentials(self):
        self.login()
        original = self.session.path.read_bytes()
        self.nonce = "wrong"
        with self.assertRaisesRegex(ValueError, "身份校验"):
            self.login()
        self.nonce, self.subject = None, "different"
        with self.assertRaisesRegex(ValueError, "不匹配"):
            self.login()
        self.assertEqual(self.session.path.read_bytes(), original)

    def test_refresh_once_and_rotate(self):
        self.tokens["expires_in"] = 1
        self.login()
        self.tokens["expires_in"] = 3600
        with patch.object(httpx, "Client", return_value=self.client), ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(lambda _: self.session.access_token(), range(2))), ["renewed"] * 2)
        self.assertEqual(self.exchange_count, 2)
        self.assertEqual(json.loads(self.session.path.read_text())["refresh_token"], "replaced")

    def test_invalid_grant_clears_tokens(self):
        self.tokens["expires_in"] = 1
        self.login()
        self.refresh_error = "invalid_grant"
        with patch.object(httpx, "Client", return_value=self.client), self.assertRaisesRegex(ValueError, "失效"):
            self.session.access_token()
        self.assertNotIn("refresh_token", self.session.path.read_text())


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.events = []
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.session = auth.PersonalSession(root=Path(temp.name))
        self.session.access_token = lambda: "plan-only"
        handler = self.handle

        class MockClient(httpx.AsyncClient):
            def __init__(self, **kwargs):
                super().__init__(transport=httpx.MockTransport(handler))

        self.enterContext(patch.object(httpx, "AsyncClient", MockClient))
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "unused", "OPENAI_CUSTOM_HEADERS": "",
                                                  "OPENAI_BASE_URL": "https://example.invalid"}))

    def handle(self, request):
        self.assertEqual(request.headers["Authorization"], "Bearer plan-only")
        if str(request.url) == auth.RESOURCE + "/models":
            return httpx.Response(200, json={"models": [dict(visibility="list", slug="test", display_name="Test"),
                                                       dict(visibility="hide", slug="hidden")]})
        self.assertEqual(str(request.url), auth.RESOURCE + "/responses")
        body = json.loads(request.content)
        self.requests.append(body)
        self.assertIs(body["stream"], True)
        self.assertIs(body["store"], False)
        self.assertIsInstance(body["input"], list)
        self.assertFalse({"max_output_tokens", "service_tier", "max_tool_calls"} & body.keys())
        event, output = self.events.pop(0)
        response = dict(id="resp", model="test", object="response", created_at=1,
                        status=event.split(".")[-1], output=output)
        if event == "response.failed":
            response["error"] = {"code": "subscription_sharing_usage_limit_exceeded", "message": "limit"}
        data = json.dumps(dict(type=event, sequence_number=0, response=response))
        text = f"event: {event}\ndata: {data}\n\n" if event else "data: [DONE]\n\n"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=text)

    def reply(self, text):
        self.events.append(("response.completed", [dict(type="message", role="assistant", id="msg", status="completed",
                            content=[dict(type="output_text", text=text, annotations=[])])]))

    async def test_probe_and_account_models(self):
        self.assertEqual(await personal.models(self.session), {"test": "Test"})
        self.reply("OK")
        async with personal.open_personal(self.session, "test") as provider:
            report = await with_reasoning_effort(provider, "medium").probe()
            self.assertEqual(report["provider"], "personal")
            self.assertEqual(report["reply"], "OK")
        self.assertEqual(self.requests[0]["reasoning"], {"effort": "medium"})

    async def test_personal_ask(self):
        self.reply("你好，博士。")
        opts = SimpleNamespace(profile="default", action="ask", model="test", effort="low", question="你好")
        with patch.object(personal, "PersonalSession", return_value=self.session):
            self.assertEqual(await personal.run(opts), "你好，博士。")
        self.assertEqual(len(self.requests), 1)

    async def test_tool_round_trip(self):
        call = dict(type="function_call", namespace="stronghold", name=DRAW_TOOL["name"], call_id="call1",
                    id="fc1", status="completed", arguments=json.dumps(dict(population=10, targets=2, draws=3)))
        self.events.append(("response.completed", [call]))
        self.reply("53.33%")
        async with personal.open_personal(self.session, "test") as provider:
            history = [dict(role="user", content="无放回抽取")]
            turn = await provider.request("计算", history, [DRAW_TOOL])
            self.assertEqual(self.requests[0]["tools"][0]["tools"], [DRAW_TOOL])
            tool, = turn.calls
            result = calculate_draw_probability(**json.loads(tool.arguments))
            history.extend(turn.replay)
            history.append(provider.tool_result(tool.call_id, json.dumps(result)))
            self.assertEqual((await provider.request("回答", history, [])).text, "53.33%")
            self.assertEqual(self.requests[1]["input"][-2]["namespace"], "stronghold")
            self.assertAlmostEqual(json.loads(self.requests[1]["input"][-1]["output"])["probability"], 8/15)

    async def test_no_fallback_or_partial_success(self):
        self.events = [("response.failed", []), ("", []), ("response.incomplete", [])]
        async with personal.open_personal(self.session, "test") as provider:
            with self.assertRaisesRegex(RuntimeError, "额度"):
                await provider.probe()
            for _ in range(2):
                with self.assertRaises(IncompleteModelResponse):
                    await provider.probe()
        self.assertEqual(len(self.requests), 3)

    async def test_unavailable_model_and_qq_config(self):
        with self.assertRaisesRegex(ValueError, "没有该模型"):
            async with personal.open_personal(self.session, "hidden"):
                self.fail("hidden model")
        configured = make_provider(values={"MODEL_PROVIDER": "personal"})
        self.assertEqual(configured.model, "gpt-6.2-sol")
