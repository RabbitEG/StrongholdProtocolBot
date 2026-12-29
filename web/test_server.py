import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from server import Handler, ThreadingHTTPServer
from local_compute import capabilities, data_status, run
from stronghold.local_execution import python_available


class LocalWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.site = Path(cls.tmp.name).resolve()
        (cls.site / "index.html").write_text("hello")
        (cls.site / ".env").write_text("secret")
        (cls.site / "secret.html").symlink_to(Path(__file__).resolve().parents[1] / ".env")
        (cls.site / "private").mkdir()
        (cls.site / "private" / "hidden.json").write_text('{"secret": true}')
        (cls.site / "leaked.json").symlink_to(cls.site / "private" / "hidden.json")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.site = cls.site
        cls.server.engine_root = cls.server.engine_node = ""
        cls.server.sandbox = False
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.tmp.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=45)
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        data = response.read()
        status = response.status
        conn.close()
        return status, data

    def test_status_and_files(self):
        status, data = self.request("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertIn("calculate_draw_probability", json.loads(data)["tools"])
        self.assertNotIn("calculate_python", json.loads(data)["tools"])
        self.assertEqual(self.request("GET", "/")[1], b"hello")
        for path in ("/.env", "/%2e%2e/.env", "/secret.html", "/leaked.json", "/missing.html"):
            self.assertEqual(self.request("GET", path)[0], 404)
        self.assertEqual(self.request("GET", "/", headers={"Host": "evil.example"})[0], 403)

    def test_real_calculation_and_unsafe_requests(self):
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        payload = json.dumps({"name": "calculate_draw_probability", "args": {"population": 10, "targets": 2, "draws": 3}})
        status, data = self.request("POST", "/api/calc", payload, headers)
        self.assertEqual(status, 200, data)
        self.assertAlmostEqual(json.loads(data)["result"]["probability"], 8 / 15)
        self.assertEqual(self.request("POST", "/api/calc", payload, {"Origin": "https://evil.example", "Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.request("POST", "/api/calc", payload, {"Content-Type": "application/json"})[0], 403)
        self.assertEqual(self.request("POST", "/api/calc", json.dumps({"name": "calculate_python", "args": {}}), headers)[0], 503)
        self.assertEqual(self.request("POST", "/api/calc", "{", headers)[0], 400)

    def test_local_operator(self):
        headers = {"Origin": self.origin, "Content-Type": "application/json"}
        payload = json.dumps({"name": "lookup_cn_operator", "args": {"name": "银灰"}})
        status, data = self.request("POST", "/api/calc", payload, headers)
        if not (Path(__file__).resolve().parents[1] / "data/operators.sqlite3").exists():
            self.assertEqual(status, 503)
            return
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(data)["result"]["name"], "银灰")

    def test_missing_or_invalid_data_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            (root / "data/knowledge.sqlite3").write_text("not a database")
            self.assertEqual(data_status(root), {"knowledge": False, "operators": False})
        empty = {"knowledge": False, "operators": False}
        info = capabilities(False, data=empty)
        self.assertIn("calculate_draw_probability", info["tools"])
        self.assertNotIn("search_local", info["tools"])
        self.assertNotIn("lookup_cn_operator", info["tools"])
        self.assertNotIn("plan_layer_deadline", info["tools"])
        self.assertIn("资料库", info["unavailable"]["search_local"])
        self.assertIn("干员目录", info["unavailable"]["lookup_cn_operator"])
        self.assertIn("战斗引擎", info["unavailable"]["run_battle_experiment"])
        with patch("local_compute.data_status", return_value=empty):
            status, data = self.request("GET", "/api/status")
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(data)["knowledge"])
            headers = {"Origin": self.origin, "Content-Type": "application/json"}
            payload = json.dumps({"name": "lookup_cn_operator", "args": {"name": "银灰"}})
            status, data = self.request("POST", "/api/calc", payload, headers)
            self.assertEqual(status, 503)
            self.assertIn("干员目录", json.loads(data)["error"])

    def test_sandbox_fail_closed(self):
        self.assertFalse(capabilities(False)["sandbox"])
        self.assertNotIn("calculate_python", capabilities(False)["tools"])
        with self.assertRaisesRegex(ValueError, "未启用"):
            run("calculate_python", {"code": "result = {'n': 1}"})
        with patch("local_compute.python_available", return_value=False):
            info = capabilities(False, sandbox=True)
            self.assertFalse(info["sandbox"])
            self.assertIn("没有可用", info["unavailable"]["calculate_python"])
            with self.assertRaisesRegex(ValueError, "未启用"):
                run("calculate_python", {"code": "result = {'n': 1}"}, sandbox=True)

    @unittest.skipUnless(sys.platform == "linux" and python_available(), "本机未安装隔离环境")
    def test_opt_in_sandbox_calculates_without_host_access(self):
        self.server.sandbox = True
        try:
            code = """
import socket
import os
def blocked(action):
    try:
        action()
    except OSError:
        return True
    return False
result = {'value': 2 + 3, 'file_blocked': blocked(lambda: open(inputs['path'])),
          'network_blocked': blocked(socket.socket), 'process_blocked': blocked(os.fork)}
"""
            payload = json.dumps({"name": "calculate_python", "args": {
                "code": code, "inputs": {"path": str(self.site / ".env")}}})
            status, body = self.request("POST", "/api/calc", payload, {
                "Origin": self.origin, "Content-Type": "application/json"})
            self.assertEqual(status, 200, body)
            result = json.loads(body)["result"]
            self.assertEqual(result["execution"], "isolated_python")
            self.assertEqual(result["result"], {"value": 5, "file_blocked": True,
                                                "network_blocked": True, "process_blocked": True})
        finally:
            self.server.sandbox = False


if __name__ == "__main__":
    unittest.main()
