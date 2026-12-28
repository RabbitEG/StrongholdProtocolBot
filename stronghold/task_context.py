"""Bind an answer attempt to its original conversation and local calculation evidence."""

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import asyncio
import json
import logging
from pathlib import Path
import sqlite3

from .cancellation import check_cancelled
from .task_evidence import EvidenceStore
from .usage import UsageTotals
from .tasks import TaskStore, Ticket, encode, commit_in_thread
from .battle_engine import BATTLE_NAME, PYTHON_NAME

_CURRENT = ContextVar("stronghold_task", default=None)
_LOG = logging.getLogger(__name__)


def current_run():
    return _CURRENT.get()


@contextmanager
def task_context(store: TaskStore | None, ticket: Ticket | None):
    run = TaskRun(store, ticket) if store and ticket else None
    token = _CURRENT.set(run)
    try:
        yield run
    finally:
        _CURRENT.reset(token)


def source_version(db_path, engine):
    digest = sha256()
    # A change in the adapter, calculators or reference snapshot invalidates old results.
    root = Path(__file__).resolve().parent
    for path in [*sorted(root.glob("*.py")), *sorted((root / "data").glob("*.json")),
                 *sorted((root.parent / "tools").glob("*.mjs")), *sorted((root.parent / "tools").glob("*.py"))]:
        if path.name.startswith(("report_", "task_", "help_")) or path.stem in {"qq", "tasks", "group_help"}:
            continue
        digest.update(path.read_bytes())
    if isinstance(db_path, Path) and db_path.is_file():
        with db_path.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                digest.update(chunk)
    digest.update(str(getattr(engine, "commit", None)).encode())
    return digest.hexdigest()


class TaskRun:
    def __init__(self, store, ticket):
        self.store = store
        self.ticket = ticket
        self.research = None
        self.defer_exchange = False
        self.evidence = None
        self.plan = {}
        self.inflight = 0
        self.saved = 0
        self.battle_keys = {}
        self.last_battle_id = 0
        self.experiments = {}
        self.equipment_base = None
        self.storage_problem = False
        self.note = None
        self.pending_plan = False
        self._meter_lock = asyncio.Lock()

    async def checkpoint(self, usage, change=0):
        # Serialize overlapping calls and snapshot only once the previous commit is durable.
        async with self._meter_lock:
            count = max(0, self.inflight + change)
            totals = usage.totals()
            note = self.note
            plan = encode(self.plan) if self.pending_plan else None
            if not change and not count and not self.storage_problem and note is None and plan is None and totals == usage._last_snapshot:
                return await asyncio.to_thread(self.store.memory.record_group_usage, self.store.group, UsageTotals())
            total = await commit_in_thread(self.store.meter, self.ticket, totals,
                                           inflight=count, note=note, plan=plan)
            if total is None:
                raise RuntimeError("Task attempt is no longer current")
            self.inflight = count
            if self.note == note:
                self.note = None
            self.pending_plan = False
            usage._last_snapshot = totals
            return total

    def model(self, entering):
        self.inflight = max(0, self.inflight + (1 if entering else -1))
        self.store.update(self.ticket.id, inflight=self.inflight)

    def prepare(self, db_path, engine, scope, conditions, analysis_question, skills, player_skills):
        version = source_version(db_path, engine)
        self.plan = dict(conditions, analysis=analysis_question, skills=skills, player_skills=player_skills,
                         required=list(scope.cells), axes=scope.grid_axes, constraints=scope.conditions.description)
        if self.equipment_base:
            self.plan['equipment_base'] = self.equipment_base
        # The primary method affects planning. Reordering the very same
        # secondary suggestions changes display order, not stored measurements.
        identity = self.plan
        paths = self.plan.get("paths")
        if paths and len(paths) > 2:
            identity = dict(self.plan, paths=[paths[0], *sorted(paths[1:])])
        key = sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        version += '-' + key
        if self.ticket.attempt > 1 and self.ticket.version:
            # A -> B -> A is a fresh calculation, even when A's original
            # directory still exists. Only consecutive attempts share files.
            if self.ticket.version.partition("@")[0] == version:
                version = self.ticket.version
            else:
                version += f"@{self.ticket.attempt}"
        self.evidence = EvidenceStore(self.store.root / 'evidence', self.ticket.id, version)
        self.plan['progress'] = self.ticket.plan.get('progress', '') if self.ticket.version == version else ''
        resuming = self.ticket.attempt > 1 and self.ticket.version == version
        self.battle_keys = {}
        self.last_battle_id = 0
        if resuming:
            last_ref = self.ticket.plan.get("last_battle_id")
            if type(last_ref) is int and last_ref > 0:
                self.plan["last_battle_id"] = self.last_battle_id = last_ref
        if self.research and self.ticket.attempt > 1:
            # Save the counters even if interrupted again while loading evidence.
            self.research.restore(self.ticket.plan.get('research'), same_version=resuming)
            self.plan['research'] = self.research.snapshot()
        self.store.update(self.ticket.id, version=version, plan=encode(self.plan))
        if resuming:
            rows = self.evidence.previous(number_legacy=True)
            self.battle_keys = self.evidence.battle_keys.copy()
            self.last_battle_id = max(self.last_battle_id, self.evidence.last_battle_id)
            return rows
        return []

    def remember_baseline(self, result):
        if result.get('_partial_verified') and not result.get('warnings') and all(
                p.get('roster') and p.get('focus') for p in result.get('plans', ())):
            self.experiments[result['battle_result_id']] = result

    def select_baseline(self, fields, refs=()):
        from .task_baseline import select
        self.plan.update(select(self.experiments, fields, refs))
        if self.store and self.experiments:
            self._progress(self.plan.get('progress', ''))

    def save(self, name, arguments, result):
        ref = None
        if name == BATTLE_NAME and "error" not in result:
            self.last_battle_id += 1
            self.plan["last_battle_id"] = self.last_battle_id
            ref = self.last_battle_id
            result = dict(result, battle_result_id=ref)
        try:
            if name == PYTHON_NAME and not (result.get('error') or result.get("partial_sources")):
                ids = json.loads(arguments).get('battle_result_ids', [])
                if ids:
                    if not all(type(i) is int and i in self.battle_keys for i in ids):
                        return
                    result = dict(result, _dependencies=[self.battle_keys[i] for i in ids])
            if source := self.evidence.save_record(name, arguments, result):
                if ref is not None:
                    self.battle_keys[ref] = source
                self.saved += 1
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            self.storage_problem = True
            _LOG.warning("Task T%s checkpoint failed (%s)", self.ticket.id, type(exc).__name__)
        return ref

    def matrix_progress(self, processed, total, completed, planned, failed):
        progress = f"实验分批 {processed}/{total} · 已计算 {completed}/{planned} 场"
        if failed:
            progress += f" · 失败 {failed} 批"
        self._progress(progress)

    def advance(self, pending, round_number):
        progress = f"第 {round_number} 轮 · 已保存 {self.saved} 份计算结果"
        if pending:
            progress += f" · 待核对 {len(pending)} 项"
        self.plan["pending"] = pending
        self.plan["progress"] = progress
        self.pending_plan = True

    def _progress(self, progress):
        check_cancelled()
        self.plan["progress"] = progress
        try:
            self.store.update(self.ticket.id, plan=encode(self.plan))
            self.pending_plan = False
        except sqlite3.Error:
            self.storage_problem = True
            _LOG.warning("Could not persist progress for T%s", self.ticket.id)


READ_CASES = {
    "type": "function", "name": "read_saved_cases", "strict": True,
    "description": "按行读取本题续算时已恢复的试算表，不重新计算。table 和 start 均从 1 开始，start 可填 next_start。",
    "parameters": {"type": "object", "additionalProperties": False,
                   "properties": {"table": {"type": "integer"}, "start": {"type": "integer"}},
                   "required": ["table", "start"]},
}


def case_grid(rows):
    """Factor out repeated conditions and fields without rounding any computed cell."""
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    first = rows[0]
    if not isinstance(first.get("conditions"), dict) or not first["conditions"] or "value" not in first:
        return None
    if not all(isinstance(r, dict) and r.keys() == first.keys()
               and isinstance(r["conditions"], dict) and r["conditions"].keys() == first["conditions"].keys()
               for r in rows):
        return None
    fixed, columns, values = {}, [], []
    for keys, records, prefix in ((first["conditions"], [r["conditions"] for r in rows], "conditions."),
                                  (first, rows, "")):
        for key in keys:
            if not prefix and key == "conditions":
                continue
            cells = [r[key] for r in records]
            if key != "value" and all(encode(v) == encode(cells[0]) for v in cells):
                fixed[prefix + key] = cells[0]
            else:
                columns.append(prefix + key)
                values.append(cells)
    if len(set(columns) | set(fixed)) != len(first) - 1 + len(first["conditions"]):
        return None
    return {"fixed": fixed, "columns": columns, "rows": list(zip(*values))}


def read_cases(tables, arguments, *, limit=6000):
    """A table is only addressable inside the same model conversation."""
    try:
        params = json.loads(arguments)
        table, start = params["table"], params["start"]
        if set(params) != {"table", "start"} or type(table) is not int or table not in tables or type(start) is not int:
            raise ValueError
        grid = tables[table]
        rows = grid["rows"]
        if not 1 <= start <= len(rows):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return encode({"error": "请使用本次恢复提供的试算表号和有效的起始行号。"})
    page = {**grid, "rows": [], "table": table, "start": start, "total": len(rows)}
    remaining = limit - len(encode(page)) - 64
    for index in range(start-1, len(rows)):
        row = rows[index]
        remaining -= len(encode(row)) + 1
        if remaining < 0:
            if not page["rows"]:
                error = {"table": table, "total": len(rows), "start": start,
                         "error": "该行过长，无法完整显示。"}
                if limit < 6000:
                    error.update(error="本页需要单独读取。", next_start=start)
                return encode(error)
            page["next_start"] = index + 1
            break
        page["rows"].append(row)
    return encode(page)


def restored_view(name, result, payload, *, tables=None):
    if len(payload) <= 2400:
        return payload
    if name == 'run_battle_experiment':
        if result.get("matrix"):
            from .experiment_matrix import matrix_view
            return encode(matrix_view(result, brief=True))
        return encode({'battle_result_id': result['battle_result_id'], 'model': result['model'],
                       'labels': [p['label'] for p in result['plans']], 'metric': result['metric'],
                       'window_s': result['window_s'], 'targets': list(result['targets']),
                       'note': '按编号调用 read_battle_result 或 calculate_python 读取已恢复的完整结果。'})
    if (tables is not None and name == PYTHON_NAME and result.get("execution") == "isolated_python"
            and not result.get("error") and isinstance(result.get("result"), dict)):
        body = result["result"]
        rows = body.get("cases")
        if isinstance(rows, list) and rows:
            grid = case_grid(rows) or {"rows": rows}
            # Keep annotations from the validated model view, without
            # reintroducing fields that were excluded from that view.
            view = json.loads(payload)
            view.pop("table_format", None)
            view["result"]["cases"] = grid
            compact = encode(view)
            if len(compact) <= 2400:
                return compact
            table = len(tables) + 1
            tables[table] = grid
            return encode({"note": "仅摘录已执行的试算。fixed 是每行共有字段，rows 按 columns 顺序排列。"
                                   "其余行用 read_saved_cases 按表号和起始行读取。",
                           "cases": json.loads(read_cases(tables, encode(dict(table=table, start=1)), limit=2150))})
    return payload[:2200] + '…（此处仅显示已存数据的摘要）'
