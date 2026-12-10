"""Run local numerical tools without inheriting the bot's environment or data directory."""

import json
import os
import shutil
import signal
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from threading import BoundedSemaphore


_TOOLS = Path(__file__).resolve().parent.parent / "tools"
_EXECUTION_SLOTS = BoundedSemaphore(2)
_PYTHON = Path("/usr/bin/python3.11")
_PRLIMIT = Path("/usr/bin/prlimit")
_PYTHON_LIBS = tuple(path for path in (Path("/usr/lib64/python3.11"), Path("/usr/lib/python3.11")) if path.is_dir())


def _reject_constant(value: str):
    raise ValueError(f"无效的 JSON 数值 {value}")


def isolation_available() -> bool:
    return bool(shutil.which("bwrap") and _PRLIMIT.is_file())


def run_isolated(
    argv: list[str], payload: dict, *, mounts: dict[str, Path], cpu: int, wall: int,
    output_limit: int, memory: int,
) -> dict:
    bwrap = shutil.which("bwrap")
    if not bwrap or not isolation_available():
        raise ValueError("本机没有可用的计算隔离环境（需要 Bubblewrap 和 prlimit）")
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(encoded) > 160_000:
        raise ValueError("本次计算输入超过 160 KB")
    args = [
        bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
        "--ro-bind-try", "/lib64", "/lib64", "--ro-bind-try", "/lib", "/lib",
        "--ro-bind", str(_PRLIMIT), str(_PRLIMIT),
        "--proc", "/proc", "--dev", "/dev", "--dir", "/work", "--chdir", "/work",
    ]
    for dest, source in mounts.items():
        args.extend(("--ro-bind", str(source), dest))
    args.extend([
        "--", str(_PRLIMIT), f"--cpu={cpu}:{cpu + 1}", f"--as={memory}:{memory}",
        f"--fsize={output_limit}:{output_limit}", "--core=0:0", "--nofile=64:64", "--", *argv,
    ])
    if not _EXECUTION_SLOTS.acquire(timeout=15):
        raise ValueError("本地计算正忙，请稍后再试")
    try:
        with TemporaryFile() as output, TemporaryFile() as errors:
            with subprocess.Popen(
                args, env={}, stdin=subprocess.PIPE, stdout=output, stderr=errors, start_new_session=True,
            ) as worker:
                try:
                    worker.communicate(encoded, timeout=wall)
                except subprocess.TimeoutExpired as exc:
                    try:
                        os.killpg(worker.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    worker.wait()
                    raise ValueError(f"本地计算超过 {wall} 秒，请分批运行") from exc
            output.seek(0)
            data = output.read(output_limit + 1)
            if worker.returncode != 0:
                errors.seek(0)
                if errors.read(300).startswith(b"bwrap:"):
                    raise ValueError("本机无法启动隔离进程，请检查 Bubblewrap 命名空间")
                raise ValueError("本地计算进程异常退出或超过了 CPU、内存及输出限制")
            if len(data) > output_limit:
                raise ValueError("本地计算输出超过限制")
        try:
            result = json.loads(data, parse_constant=_reject_constant)
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise ValueError("计算进程必须返回单个有效 JSON 对象") from exc
        if not isinstance(result, dict):
            raise ValueError("计算进程必须返回单个 JSON 对象")
        return result
    finally:
        _EXECUTION_SLOTS.release()


def python_available() -> bool:
    return isolation_available() and _PYTHON.is_file() and bool(_PYTHON_LIBS)


def calculate_python(arguments: dict, *, measured_rows=None) -> dict:
    if set(arguments) - {"code", "inputs"}:
        raise ValueError("Python 工具只接受 code 和 inputs")
    code = arguments.get("code")
    inputs = arguments.get("inputs", {})
    if not isinstance(code, str) or not 0 < len(code.encode()) <= 16_000 or not isinstance(inputs, dict):
        raise ValueError("请提供不超过 16 KB 的 Python 代码及 JSON 对象 inputs")
    if not python_available():
        raise ValueError("本机没有可用的隔离 Python")
    mounts = {str(_PYTHON): _PYTHON, "/runner.py": _TOOLS / "numeric_python.py"}
    mounts.update({str(path): path for path in _PYTHON_LIBS})
    payload = {"code": code, "inputs": inputs}
    with TemporaryDirectory(prefix="stronghold-python-") as temp:
        if measured_rows is not None:
            path = Path(temp) / "battle.json"
            with path.open("w", encoding="utf-8") as out:
                json.dump(list(measured_rows), out, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            mounts["/battle.json"] = path
            payload["battle_rows"] = True
        return run_isolated(
            [str(_PYTHON), "-I", "-S", "/runner.py"], payload, mounts=mounts, cpu=4, wall=8,
            memory=256 * 1024**2, output_limit=64_000,
        )
