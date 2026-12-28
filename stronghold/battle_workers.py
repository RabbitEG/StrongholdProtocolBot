"""A request-scoped, isolated Node pool. Only trusted engine frames enter this pipe."""
import json
import logging
import os
import selectors
import signal
import struct
import subprocess
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from contextvars import copy_context
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from .cancellation import check_cancelled, isolated_child
from .local_execution import isolated_command, _reject_constant
from .regulation_rules import RULE_REVISION, regulation_mounts
from .simulation_pool import active_pool

LOG = logging.getLogger(__name__)
_MAX_PART = 32_000_000
_MAX_ASSEMBLY = 160_000_000
_HEADER = struct.Struct(">IB")


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


class _Worker:
    def __init__(self, command):
        self.command = command
        self.process = None
        self.starts = 0

    def close(self):
        proc, self.process = self.process, None
        if proc is None:
            return
        proc.stdin.close()
        proc.stdout.close()
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.wait()

    def _transfer(self, stream, size, deadline, data=None):
        # Both directions have a hard wall deadline, even if a child stalls mid-frame.
        reading = data is None
        buf = bytearray(size) if reading else data
        view = memoryview(buf)
        with selectors.DefaultSelector() as selector:
            selector.register(stream, selectors.EVENT_READ if reading else selectors.EVENT_WRITE)
            while view:
                remaining = deadline - monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError("引擎进程等待超时")
                try:
                    n = stream.readinto(view) if reading else stream.write(view)
                except BlockingIOError:
                    continue
                if n is None:
                    continue
                if n == 0:
                    raise EOFError("引擎进程提前退出")
                view = view[n:]
        return buf

    def exchange(self, data, limit):
        check_cancelled()
        if self.process is None:
            self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, env={}, bufsize=0, start_new_session=True)
            self.starts += 1
            os.set_blocking(self.process.stdin.fileno(), False)
            os.set_blocking(self.process.stdout.fileno(), False)
        deadline = monotonic() + 100
        try:
            with isolated_child(self.process):
                self._transfer(self.process.stdin, 4, deadline, struct.pack(">I", len(data)))
                self._transfer(self.process.stdin, len(data), deadline, data)
                size, retire = _HEADER.unpack(self._transfer(self.process.stdout, _HEADER.size, deadline))
                if not 0 < size <= limit:
                    raise ValueError("本地计算输出超过限制")
                body = self._transfer(self.process.stdout, size, deadline)
            if retire:
                self.close()
            return body
        except BaseException:
            self.close()
            raise


class ResidentBattles:
    """One copy of the reviewed rules per engine, with fresh battle objects on every run."""
    def __init__(self, pool, engine, mounts):
        self.engine = engine
        self.pool = pool
        self.command = isolated_command(
            ["/node", "--max-old-space-size=1024", "--v8-pool-size=1", "/adapter.mjs", "--resident"],
            mounts=mounts, memory=5 * 1024**3, output_limit=_MAX_ASSEMBLY, cpu=75)
        self.workers = []
        self.lock = threading.Lock()
        self.local = threading.local()
        self.executor = ThreadPoolExecutor(max_workers=pool.workers, thread_name_prefix="battle")
        self.calls = 0

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
        for worker in self.workers:
            worker.close()
        LOG.info("Resident simulation pool closed: workers=%d starts=%d jobs=%d",
                 len(self.workers), sum(w.starts for w in self.workers), self.calls)

    def _request(self, data, limit):
        with self.pool.worker_slot():
            if not hasattr(self.local, "worker"):
                self.local.worker = _Worker(self.command)
                with self.lock:
                    self.workers.append(self.local.worker)
            # A worker near the OS lifetime CPU limit may exit during this job.
            # Replaying exactly this frame with the same seeds has no side effects.
            for attempt in range(2):
                try:
                    return self.local.worker.exchange(data, limit)
                except (OSError, EOFError) as exc:
                    if attempt or isinstance(exc, TimeoutError):
                        raise ValueError("隔离引擎进程退出或超时") from exc

    def _submit(self, payload, *, parts=None):
        check_cancelled()
        data = _encode(dict(payload, rules_revision=RULE_REVISION))
        if len(data) > 160_000:
            raise ValueError("本次计算输入超过 160 KB")
        if parts is not None:
            # Only engine-produced bytes, never arbitrary model input. No round trip
            # through Python dictionaries for the individual sample blocks.
            if sum(len(body) for _, _, body in parts) > _MAX_ASSEMBLY:
                raise ValueError("分批结果超出内存汇总上限")
            frames = []
            for start, end, body in parts:
                if frames:
                    frames.append(b",")
                frames.extend((f"[{start},{end},".encode(), body, b"]"))
            data = b"".join([data[:-1], b',"memory":[', *frames, b"]}"])
        with self.lock:
            self.calls += 1
        return self.executor.submit(copy_context().run, self._request, data, _MAX_ASSEMBLY if parts is not None else _MAX_PART)

    def run(self, payload, manifest=None):
        if manifest is None:
            response = json.loads(self._submit(payload).result(), parse_constant=_reject_constant)
            if "batch_plan" not in response:
                return response
            manifest = response["batch_plan"]
        # Keep the same engine-issued seed boundaries and consume results in order.
        ranges = manifest["ranges"]
        with ExitStack() as stack:
            spool = None
            parts, index = [], []
            size = 0

            def spill():
                nonlocal spool
                if spool is None:
                    spool = Path(stack.enter_context(TemporaryDirectory(prefix="stronghold-battle-")))
                    for start, _, raw in parts:
                        (spool / f"{start}.json").write_bytes(raw)
                    parts.clear()
                return spool

            samples = self._samples(payload, ranges)
            stack.callback(samples.close)
            for start, end, job in samples:
                try:
                    raw = job.result()
                except (ValueError, OSError) as exc:
                    from .battle_engine import _run_battle_part
                    LOG.warning("Retrying only simulation range [%d, %d): %s", start, end, exc)
                    with self.pool.worker_slot():
                        index.extend(_run_battle_part((self.engine, payload, spill(), start, end)))
                    continue
                if not raw.startswith(b'{"blocks":'):
                    error = json.loads(raw, parse_constant=_reject_constant)
                    if "error" not in error:
                        raise ValueError("分批结果格式异常")
                    index.append((start, end, error["error"]))
                    spill()
                    continue
                index.append((start, end, None))
                size += len(raw)
                if spool is not None or size > _MAX_ASSEMBLY:
                    (spill() / f"{start}.json").write_bytes(raw)
                else:
                    parts.append((start, end, raw))

            if spool is None:
                try:
                    assembled = self._submit(dict(payload, batch={"mode": "assemble"}), parts=parts)
                    result = json.loads(assembled.result(), parse_constant=_reject_constant)
                    if "error" not in result:
                        result["batch_progress"] = dict(
                            total=len(ranges), completed=len(parts), planned_simulations=manifest["simulations"],
                            completed_simulations=result["simulations"])
                        return result
                except (ValueError, OSError) as exc:
                    LOG.warning("Reusing completed samples after in-memory assembly failed: %s", exc)
            # Large or incomplete batches reuse the existing file assembler and
            # its partial-result reporting. Never replay completed samples here.
            return self.engine._assemble_batches(payload, manifest, spill(), index)

    def _samples(self, payload, ranges):
        # Bound queued frames even for very large sweeps. Results are consumed
        # in seed order and released as soon as their group has been processed.
        pending = deque()
        try:
            for start, end in ranges:
                request = dict(payload, batch=dict(mode="sample", start=start, end=end))
                pending.append((start, end, self._submit(request)))
                if len(pending) >= self.pool.workers:
                    yield pending.popleft()
            while pending:
                yield pending.popleft()
        finally:
            for _, _, job in pending:
                job.cancel()


@contextmanager
def resident_battles(engine, payload, *, enabled=True):
    pool = active_pool()
    if not enabled or pool is None or not hasattr(engine, "node"):
        yield None
        return
    from .battle_engine import ADAPTER
    with regulation_mounts(engine.root, boss_round=payload["clock"]["boss_round"]) as overlay:
        resident = ResidentBattles(pool, engine, {"/node": engine.node, "/adapter.mjs": ADAPTER, "/engine": engine.root,
                                         "/battle_stream.mjs": ADAPTER.with_name("battle_stream.mjs"), **overlay})
        try:
            yield resident
        finally:
            resident.close()


def reusable_parts(inputs, store):
    """Validate one saved part at a time without retaining the full matrix in RAM."""
    saved = set()
    if store and store.directory.is_dir():
        for index, batch in enumerate(inputs):
            check_cancelled()
            if store.lookup("experiment_part", _encode_ordered(batch)):
                saved.add(index)
    return saved


@contextmanager
def matrix_batches(engine, payload, inputs, store, *, enabled, reuse=()):
    """Overlap adjacent plan groups so the pool stays busy through stragglers and assembly."""
    with resident_battles(engine, payload, enabled=enabled) as resident:
        window = min(8, max(2, (resident.pool.workers + 7) // 8)) if resident else 1

        def execute(index, key, batch):
            check_cancelled()
            cached = store.lookup("experiment_part", key) if store else None
            if cached:
                return index, key, cached, True
            if index in reuse:
                # The reservation excluded this part. Do not silently launch it.
                return index, key, {"error": "原有批次已无法恢复，请重新核对补测规模。", "failure_stage": "preflight"}, False
            try:
                result = engine._execute(batch, resident=resident) if resident else engine._execute(batch)
            except (ValueError, OSError) as exc:
                result = {"error": str(exc), "failure_stage": "simulation"}
            return index, key, result, False

        def stream(executor):
            queue = deque()
            for index, batch in enumerate(inputs):
                check_cancelled()
                key = _encode_ordered(batch)
                if executor is None:
                    yield execute(index, key, batch)
                else:
                    queue.append(executor.submit(copy_context().run, execute, index, key, batch))
                    if len(queue) >= window:
                        yield queue.popleft().result()
            while queue:
                yield queue.popleft().result()

        if resident:
            with ThreadPoolExecutor(max_workers=window, thread_name_prefix="matrix") as executor:
                yield stream(executor)
        else:
            yield stream(None)


def _encode_ordered(batch):
    return json.dumps(batch, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
