"""Serve the web interface and local calculations on this computer only."""
import argparse
import json
import mimetypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from local_compute import TOOLS, capabilities

MAX_INPUT = 160_000
MAX_OUTPUT = 8_000_000
EXTENSIONS = {".html", ".css", ".js", ".json", ".png", ".svg", ".webp", ".ico", ".zip", ".wasm", ".woff2", ".txt"}
SLOTS = threading.BoundedSemaphore(2)


class Handler(BaseHTTPRequestHandler):
    server_version = "StrongholdLocal"

    def log_message(self, *_):
        pass

    def valid_host(self):
        return self.headers.get("Host") in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

    def send_json(self, status, obj):
        self.write_response(status, "application/json; charset=utf-8",
                            json.dumps(obj, ensure_ascii=False, allow_nan=False).encode())

    def write_response(self, status, mime, data):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.valid_host():
            return self.send_json(403, {"error": "无效的访问地址"})
        path = urlsplit(self.path).path
        if path == "/api/status":
            status = capabilities(bool(self.server.engine_root), sandbox=self.server.sandbox)
            status["setup"] = {
                "knowledge": "在项目目录运行 python -m stronghold.ingest --all-operators",
                "operators": "在项目目录运行 python -m stronghold.operator_index --sync-cn",
                "engine": "以 --engine-root 和 --engine-node 启动本地服务",
                "calculator": "独立计算器需另行安装",
                "sandbox": "确认 Linux 隔离环境可用后，可用 --sandbox 启用隔离 Python",
            }
            return self.send_json(200, status)
        decoded = unquote(path)
        if "\x00" in decoded or "\\" in decoded:
            return self.send_json(404, {"error": "页面不存在"})
        parts = Path(decoded.lstrip("/") or "index.html").parts
        if any(p.startswith(".") or p in {"private", "backup", "backups", "__pycache__"} for p in parts):
            return self.send_json(404, {"error": "页面不存在"})
        target = (self.server.site / Path(*parts)).resolve()
        if not target.is_relative_to(self.server.site):
            return self.send_json(404, {"error": "页面不存在"})
        target_parts = target.relative_to(self.server.site).parts
        if (any(p.startswith(".") or p in {"private", "backup", "backups", "__pycache__"} for p in target_parts)
                or target.suffix.lower() not in EXTENSIONS or not target.is_file()):
            return self.send_json(404, {"error": "页面不存在"})
        try:
            data = target.read_bytes()
        except OSError:
            return self.send_json(404, {"error": "页面不存在"})
        if target.name == "meta.json" and target.parent == self.server.site:
            return self.send_json(200, {**json.loads(data), "local": True})
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return self.write_response(200, mime, data)

    def do_POST(self):
        if not self.valid_host() or urlsplit(self.path).path != "/api/calc":
            return self.send_json(403, {"error": "无效请求"})
        origin = self.headers.get("Origin")
        if origin not in {f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"}:
            return self.send_json(403, {"error": "请求来源不受信任"})
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in {"same-origin", "none"}:
            return self.send_json(403, {"error": "请求来源不受信任"})
        if self.headers.get_content_type() != "application/json":
            return self.send_json(415, {"error": "请发送 JSON"})
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 < size <= MAX_INPUT:
                raise ValueError
            request = json.loads(self.rfile.read(size), parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            if (not isinstance(request, dict) or set(request) != {"name", "args"} or
                    not isinstance(request["name"], str) or request["name"] not in TOOLS or
                    not isinstance(request["args"], dict)):
                raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError):
            return self.send_json(400, {"error": "计算请求格式无效"})
        missing = capabilities(bool(self.server.engine_root), sandbox=self.server.sandbox)["unavailable"].get(request["name"])
        if missing:
            return self.send_json(503, {"error": missing})
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8",
               "PYTHONDONTWRITEBYTECODE": "1", "OPENBLAS_NUM_THREADS": "1"}
        if request["name"] == "check_terminal_dps":
            # HOME is deliberately isolated. Expose the browser binaries only.
            cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
            env["PLAYWRIGHT_BROWSERS_PATH"] = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", str(cache / "ms-playwright"))
        if self.server.engine_root:
            env["STRONGHOLD_ENGINE_ROOT"] = self.server.engine_root
            if self.server.engine_node:
                env["STRONGHOLD_ENGINE_NODE"] = self.server.engine_node
        if self.server.sandbox:
            env["STRONGHOLD_WEB_SANDBOX"] = "1"
        if not SLOTS.acquire(blocking=False):
            return self.send_json(429, {"error": "计算任务较多，请稍后再试"})
        try:
            with tempfile.TemporaryDirectory(prefix="stronghold-web-") as home, tempfile.TemporaryFile() as output:
                env["HOME"] = home
                proc = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "web/local_compute.py")],
                                      input=json.dumps(request, ensure_ascii=False).encode(),
                                      stdout=output, stderr=subprocess.DEVNULL, env=env,
                                      cwd=ROOT, timeout=90, check=False)
                output.seek(0)
                data = output.read(MAX_OUTPUT + 1)
            if proc.returncode or len(data) > MAX_OUTPUT:
                return self.send_json(500, {"error": "计算未完成，请检查输入或本机数据"})
            response = json.loads(data)
            if not isinstance(response, dict) or not ({"result"} <= response.keys() or {"error"} <= response.keys()):
                raise ValueError
            # Never return local filesystem paths in exception messages.
            if "error" in response and ("/" in response["error"] or "\\" in response["error"]):
                response["error"] = "计算失败，请检查输入或本机数据"
            return self.send_json(200 if "result" in response else 400, response)
        except subprocess.TimeoutExpired:
            return self.send_json(504, {"error": "计算超时，请缩小计算范围"})
        except (ValueError, OSError):
            return self.send_json(500, {"error": "计算未完成"})
        finally:
            SLOTS.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, type=Path, help="网页构建目录")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--engine-root", default="", help="可选的战斗引擎目录")
    parser.add_argument("--engine-node", default="", help="战斗引擎的 Node 可执行文件")
    parser.add_argument("--sandbox", action="store_true", help="启用本机隔离 Python 计算")
    args = parser.parse_args()
    site = args.site.resolve(strict=True)
    if not site.is_dir() or not (site / "index.html").is_file():
        parser.error("网页目录必须包含 index.html")
    if args.sandbox:
        from stronghold.local_execution import python_available, calculate_python
        if sys.platform != "linux" or not python_available():
            parser.error("隔离 Python 不可用，请检查 Linux、Bubblewrap 和 prlimit")
        try:
            probe = calculate_python({"code": "result = {'ready': 1}"})
            if probe.get("execution") != "isolated_python" or probe.get("result") != {"ready": 1}:
                raise ValueError("隔离环境未返回预期结果")
        except Exception:
            parser.error("隔离 Python 启动失败，请检查 Bubblewrap 是否支持当前环境")
    if args.engine_root:
        from stronghold.battle_engine import BattleEngine
        try:
            BattleEngine.configured({"STRONGHOLD_ENGINE_ROOT": args.engine_root,
                                     "STRONGHOLD_ENGINE_NODE": args.engine_node})
        except ValueError as error:
            parser.error(str(error))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.site, server.engine_root, server.engine_node = site, args.engine_root, args.engine_node
    server.sandbox = args.sandbox
    print(f"本机网页 http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
