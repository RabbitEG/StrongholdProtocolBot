"""Run local numerical tools without inheriting the bot's environment or data directory."""

import json
import math
import os
import shutil
import signal
import subprocess
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Condition
from time import monotonic

from .cancellation import check_cancelled, isolated_child

_TOOLS = Path(__file__).resolve().parent.parent / "tools"
class _ExecutionQueue:
    """Bound concurrency and admit waiting tool calls in arrival order."""

    def __init__(self, capacity):
        self._capacity = capacity
        self._running = 0
        self._waiters = deque()
        self._condition = Condition()

    def acquire(self, timeout):
        deadline = monotonic() + timeout
        waiter = object()
        with self._condition:
            self._waiters.append(waiter)
            try:
                while True:
                    check_cancelled()
                    left = deadline - monotonic()
                    if left <= 0:
                        return False
                    if self._waiters[0] is waiter and self._running < self._capacity:
                        self._waiters.popleft()
                        self._running += 1
                        self._condition.notify_all()
                        return True
                    # Cancellation can come from a different thread and has no
                    # condition signal. Poll it while preserving FIFO ordering.
                    self._condition.wait(min(left, 0.2))
            finally:
                if waiter in self._waiters:
                    self._waiters.remove(waiter)
                    self._condition.notify_all()

    def release(self):
        with self._condition:
            if self._running <= 0:
                raise ValueError("本地计算槽位释放次数异常")
            self._running -= 1
            self._condition.notify_all()


_EXECUTION_SLOTS = _ExecutionQueue(2)
_PYTHON = Path("/usr/bin/python3.11")
_PRLIMIT = Path("/usr/bin/prlimit")
_PYTHON_LIBS = tuple(path for path in (Path("/usr/lib64/python3.11"), Path("/usr/lib/python3.11")) if path.is_dir())


def _reject_constant(value: str):
    raise ValueError(f"无效的 JSON 数值 {value}")


def isolation_available() -> bool:
    return bool(shutil.which("bwrap") and _PRLIMIT.is_file())


def isolated_command(argv, *, mounts, cpu, memory, output_limit):
    """Use the same read-only filesystem, network isolation and limits for both engine modes."""
    bwrap = shutil.which("bwrap")
    if not bwrap or not isolation_available():
        raise ValueError("本机没有可用的计算隔离环境（需要 Bubblewrap 和 prlimit）")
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
    return args


def run_isolated(
    argv: list[str], payload: dict, *, mounts: dict[str, Path], cpu: int, wall: int,
    output_limit: int, memory: int,
) -> dict:
    check_cancelled()
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(encoded) > 160_000:
        raise ValueError("本次计算输入超过 160 KB")
    args = isolated_command(argv, mounts=mounts, cpu=cpu, memory=memory, output_limit=output_limit)
    queue_wait = min(300, max(60, 2 * wall))
    if not _EXECUTION_SLOTS.acquire(timeout=queue_wait):
        raise ValueError(f"本地计算排队超过 {queue_wait} 秒，请稍后重试")
    try:
        check_cancelled()
        with TemporaryFile() as output, TemporaryFile() as errors:
            with subprocess.Popen(
                args, env={}, stdin=subprocess.PIPE, stdout=output, stderr=errors, start_new_session=True,
            ) as worker, isolated_child(worker):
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


def _normalize_python_cases(response: dict) -> dict:
    """Expose named scalar components without changing scenario conditions."""
    body = response.get("result")
    rows = body.get("cases") if isinstance(body, dict) else None
    if response.get("execution") != "isolated_python" or not isinstance(rows, list):
        return response
    if "case_value_maps" in response:
        return response
    expanded, originals, invalid = [], [], False
    for index, row in enumerate(rows):
        value = row.get("value") if isinstance(row, dict) else None
        if not isinstance(value, dict):
            expanded.append(row)
            if (not isinstance(row, dict) or not isinstance(row.get("conditions"), dict) or not row["conditions"]
                    or not isinstance(row.get("metric"), str) or not row["metric"].strip()
                    or not isinstance(row.get("unit"), str) or not row["unit"].strip()
                    or type(value) not in (int, float) or abs(value) > 1e100 or not math.isfinite(value)):
                invalid = True
            continue
        valid = (isinstance(row.get("conditions"), dict) and bool(row["conditions"])
                 and isinstance(row.get("metric"), str) and bool(row["metric"].strip())
                 and isinstance(row.get("unit"), str) and bool(row["unit"].strip())
                 and 0 < len(value) <= 128
                 and all(isinstance(key, str) and key.strip() and type(num) in (int, float)
                         and abs(num) <= 1e100 and math.isfinite(num) for key, num in value.items()))
        if not valid:
            expanded.append(row)
            invalid = True
            continue
        originals.append({"case_index": index, "value": value})
        expanded.extend({**row, "metric": row["metric"] + " · " + key, "value": number}
                        for key, number in value.items())
    if originals and len(expanded) > 128:
        return {**response, "case_normalization_note": "分项过多，请分批返回每个指标的数值。"}
    if not originals:
        return ({**response, "case_normalization_note": "请按非空条件、指标、数值和单位逐项返回计算结果。"}
                if invalid else response)
    candidate = {**response, "result": {**body, "cases": expanded}, "case_value_maps": originals}
    if invalid:
        candidate["case_normalization_note"] = "部分分项无法展开，请按非空条件、指标、数值和单位逐项返回。"
    if len(json.dumps(candidate, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()) > 64_000:
        return {**response, "case_normalization_note": "展开分项超过输出限制，请分批返回。"}
    return candidate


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
                count = 0
                for count, row in enumerate(measured_rows, 1):
                    out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n")
                payload["row_count"] = count
            mounts["/battle.json"] = path
            payload["battle_rows"] = True
        response = run_isolated(
            [str(_PYTHON), "-I", "-S", "/runner.py"], payload, mounts=mounts, cpu=4, wall=8,
            memory=256 * 1024**2, output_limit=64_000,
        )
        return _normalize_python_cases(response)
