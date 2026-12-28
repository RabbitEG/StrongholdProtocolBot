"""Task-scoped, versioned checkpoints for numerical tool results.

An ordinary new question must receive a new task ID. A resumed task may read
its own checkpoints. Deliberate reuse as a comparison requires the caller to
explicitly open the referenced task and check its conditions and version.
The caller must include every effective input, including implicit skill and
data settings, in the arguments or version. Checkpoint completeness does not
replace the assistant's task-specific acceptance checks.
"""

import gzip
import hashlib
import json
import os
import re
import tempfile
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import time_ns


_SCHEMA = 2
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
_MAX_ARGUMENTS = 2_000_000
_MAX_RECORD = 192_000_000
_SUMMARY_LIMIT = 16_000
_BATTLE_FILE = re.compile(r"[0-9a-f]{64}\.battle-([1-9][0-9]*)(?:\.partial)?\.json\.gz")


def _invalid_constant(value: str):
    raise ValueError(f"无效的 JSON 数值 {value}")


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 参数存在重复字段")
        result[key] = value
    return result


def _canonical(arguments: str) -> str:
    if not isinstance(arguments, str) or len(arguments.encode("utf-8")) > _MAX_ARGUMENTS:
        raise ValueError("计算参数必须是大小合理的 JSON 字符串")
    try:
        value = json.loads(arguments, object_pairs_hook=_object, parse_constant=_invalid_constant)
        if not isinstance(value, dict):
            raise ValueError("计算参数必须是 JSON 对象")
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("计算参数不是有效的 JSON 对象") from exc


def _reusable(name: str, result: dict) -> bool:
    if not isinstance(result, dict) or not result or "error" in result or result.get("complete") is False:
        return False
    if "partial_blocks" in result or result.get("partial_sources"):
        # A successful program may have read only a subset of an experiment.
        # Neither its output nor the presence of repair inputs proves coverage.
        return False
    progress = result.get("batch_progress")
    if isinstance(progress, dict) and (progress.get("failed") or (
        type(progress.get("completed")) is int and type(progress.get("total")) is int
        and progress["completed"] != progress["total"]
    )):
        return False
    if name == "run_battle_experiment" and result.get("complete") is not True:
        return False
    if name == "run_battle_experiment" and isinstance(result.get("plans"), list):
        for plan in result["plans"]:
            if isinstance(plan, dict) and isinstance(plan.get("points"), list):
                if any(isinstance(point, dict) and point.get("complete") is False for point in plan["points"]):
                    return False
    return True


def _trial_name(key, result):
    """Same program and input can yield several different samples."""
    text = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return f"{key}.{hashlib.sha256(text.encode()).hexdigest()}.json.gz"


def _record_name(key, name, result, valid):
    ref = result.get("battle_result_id")
    if name == "run_battle_experiment" and type(ref) is int and ref > 0:
        key += f".battle-{ref}"
    return key + (".json.gz" if valid else ".partial.json.gz")


@dataclass(frozen=True)
class _Record:
    filename: str
    checksum: str
    order_ns: int
    saved_ns: int | None
    entry: tuple[str, str, dict]


class EvidenceStore:
    """Store complete evidence separately for each task, version and effective input.

    Failed and incomplete results are saved for diagnosis but never returned
    by lookup() or previous(). Previous records are returned oldest first.
    """

    def __init__(self, root: Path, task_id: int, version: str):
        if type(task_id) is not int or task_id < 1:
            raise ValueError("任务编号必须是正整数")
        if not isinstance(version, str) or not version.strip() or len(version.encode("utf-8")) > 4096:
            raise ValueError("计算版本必须是非空字符串")
        self.task_id = task_id
        self.version = version
        version_key = hashlib.sha256(version.encode("utf-8")).hexdigest()
        self.directory = Path(root) / str(task_id) / version_key
        self._last_stamp = 0
        self._stamp_lock = Lock()
        self.last_battle_id = 0
        self.battle_keys = {}
        self._references = {}

    def _key(self, name: str, arguments: str) -> tuple[str, str]:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError("无效的计算工具名称")
        canonical = _canonical(arguments)
        digest = hashlib.sha256((name + "\0" + canonical).encode("utf-8")).hexdigest()
        return digest, canonical

    def save(self, name: str, arguments: str, result: dict) -> bool:
        """Return whether the record contributes a reusable measurement."""
        return bool(self.save_record(name, arguments, result))

    def save_record(self, name: str, arguments: str, result: dict) -> str | None:
        """Return the checked record identity for use by dependent calculations."""
        key, canonical = self._key(name, arguments)
        if not isinstance(result, dict):
            raise ValueError("计算结果必须是 JSON 对象")
        valid = _reusable(name, result)
        # File timestamps can tie, and copying a directory can change them.
        # Keep order inside the checked record, even if the wall clock moves back.
        with self._stamp_lock:
            self._last_stamp = stamp = max(time_ns(), self._last_stamp + 1)
        record = {"schema": _SCHEMA, "task_id": self.task_id, "version": self.version, "saved_ns": stamp,
                  "name": name, "arguments": canonical, "result": result, "reusable": valid}
        try:
            data = json.dumps(record, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, RecursionError) as exc:
            raise ValueError("计算结果不是有效 JSON") from exc
        # Bind the full result, not only the file name and normalized inputs.
        checksum = hashlib.sha256(data).hexdigest()
        data = data[:-1] + b',"sha256":"' + checksum.encode() + b'"}'
        if len(data) > _MAX_RECORD:
            raise ValueError("计算检查点超过大小上限")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.directory / _record_name(key, name, result, valid)
        staged = None
        try:
            fd, temporary = tempfile.mkstemp(prefix=".evidence-", dir=self.directory)
            staged = Path(temporary)
            with os.fdopen(fd, "wb") as stream:
                with gzip.GzipFile(fileobj=stream, mode="wb", compresslevel=1) as compressed:
                    compressed.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if _BATTLE_FILE.fullmatch(path.name):
                os.link(staged, path)
            elif valid and name == "calculate_python" and result.get("execution") == "isolated_python":
                # Keep the first sample at the original path. Never replace
                # it or move an identical result later in the replay order.
                try:
                    os.link(staged, path)
                except FileExistsError:
                    first = self._read(path)
                    variant = _trial_name(key, result)
                    if first and _trial_name(key, first[2]) == variant:
                        return None
                    extra = self.directory / variant
                    try:
                        os.link(staged, extra)
                        path = extra
                    except FileExistsError:
                        if self._read(extra):
                            return None
                        raise OSError("同一份试算的存档无法核验")
            else:
                os.replace(staged, path)
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
        if valid:
            self._references[path.name] = (name, checksum)
            return checksum
        return None

    def _read(self, path: Path, *, reusable=True) -> tuple[str, str, dict] | None:
        row = self._record(path, reusable=reusable)
        return row.entry if row else None

    def _record(self, path: Path, *, reusable=True):
        try:
            if path.is_symlink() or not path.is_file():
                return None
            with gzip.open(path, "rb") as stream:
                raw = stream.read(_MAX_RECORD + 1)
            if len(raw) > _MAX_RECORD:
                return None
            prefix, marker, checksum = raw.rpartition(b',"sha256":"')
            if not marker or checksum != hashlib.sha256(prefix + b'}').hexdigest().encode() + b'"}':
                return None
            del prefix
            record = json.loads(raw, object_pairs_hook=_object, parse_constant=_invalid_constant)
            if not isinstance(record, dict) or record.get("schema") != _SCHEMA or record.get("task_id") != self.task_id:
                return None
            if record.get("version") != self.version or record.get("reusable") is not reusable:
                return None
            name, arguments, result = record["name"], record["arguments"], record["result"]
            key, canonical = self._key(name, arguments)
            if (arguments != canonical or not isinstance(result, dict)
                    or _reusable(name, result) is not reusable):
                return None
            if path.name != _record_name(key, name, result, reusable) and not (
                    reusable and name == "calculate_python" and result.get("execution") == "isolated_python"
                    and path.name == _trial_name(key, result)):
                return None
            saved = record.get("saved_ns")
            stamp = path.stat().st_mtime_ns if saved is None else saved
            if type(stamp) is not int or stamp < 0:
                return None
            return _Record(path.name, checksum[:-2].decode("ascii"), stamp, saved, (name, arguments, result))
        except (OSError, ValueError, TypeError, KeyError, EOFError, RecursionError, zlib.error):
            return None

    def lookup(self, name: str, arguments: str) -> dict | None:
        key, canonical = self._key(name, arguments)
        if name in ("calculate_python", "run_battle_experiment"):
            # A single lookup cannot express disagreement or ambiguous sources.
            matches = [r for n, args, r in self.previous() if (n, args) == (name, canonical)]
            return matches[0] if len(matches) == 1 else None
        record = self._read(self.directory / f"{key}.json.gz")
        return record[2] if record and record[:2] == (name, canonical) else None

    def diagnostics(self):
        """Local review only. Never return a failed program, its output, or partial measurements."""
        from .research import public_note
        files = []
        for path in self.directory.glob("*.partial.json.gz"):
            try:
                if not path.is_symlink() and path.is_file():
                    files.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue
        rows = []
        for stamp, path in sorted(files, reverse=True):
            record = self._read(path, reusable=False)
            if not record:
                continue
            tool, raw, result = record
            args = json.loads(raw)
            params = {k: args[k] for k in ("time_s","real_time_s","remaining_lp","trials","seed","sample_every_s")
                      if type(args.get(k)) in (int,float)}
            target = args.get("target")
            if isinstance(target,dict) and target.get("kind") == "fixed":
                params["target"] = {k:target[k] for k in ("defense","resistance") if type(target.get(k)) in (int,float)}
            reason = "该次计算没有完整结果。"
            if "error" in result:
                reason = "执行失败，详情见本机记录。"
                if tool == "run_battle_experiment":
                    reason = public_note(result["error"])[:240] or reason
            elif result.get("partial_sources"):
                reason = "原批次排除了部分目标，需核对补测和统计范围。"
            rows.append(dict(tool=tool, saved_at=stamp/1e9, file=path.name, parameters=params, reason=reason))
            if len(rows) == 8:
                break
        return rows

    def for_review(self, tool: str):
        """Yield untrusted input and schema only. Never restore a legacy result."""
        verified = None
        marker = b',"name":' + json.dumps(tool).encode() + b',"arguments":'
        for path in sorted(self.directory.glob("*.json.gz")):
            if path.name.endswith(".partial.json.gz") or path.is_symlink() or not path.is_file():
                continue
            try:
                with gzip.open(path, "rb") as stream:
                    header = stream.read(8192)
                    if marker not in header:
                        continue
                    if header.startswith(b'{"schema":1,'):
                        # Early records have no result checksum. Validate the input hash,
                        # scope and metadata but expose only the source for manual review.
                        raw = header + stream.read(4_000_001)
                        if len(raw) > 4_000_000:
                            continue
                        data = json.loads(raw, object_pairs_hook=_object, parse_constant=_invalid_constant)
                        if (data["name"] != tool or data["task_id"] != self.task_id
                                or data["version"] != self.version or data["reusable"] is not True):
                            continue
                        key, canonical = self._key(tool, data["arguments"])
                        if path.name != key + ".json.gz" or data["arguments"] != canonical:
                            continue
                        result = data["result"]
                        if not _reusable(tool, result):
                            continue
                        schema = 1
                    else:
                        row = self._record(path)
                        if not row or row.entry[0] != tool:
                            continue
                        _, canonical, result = row.entry
                        if "_dependencies" in result or json.loads(canonical).get("battle_result_ids"):
                            # Only open large battle files for dependent programs.
                            if verified is None:
                                verified = {item.checksum for item in self._checked_records()}
                            if row.checksum not in verified:
                                continue
                        schema = _SCHEMA
            except (OSError, ValueError, TypeError, KeyError, EOFError, RecursionError, zlib.error):
                continue
            if result.get("execution") == "isolated_python" and isinstance(result.get("result"), dict):
                yield json.loads(canonical), schema

    def previous(self, *, number_legacy=False):
        rows = list(self._checked_records(number_legacy))
        self._references = {row.filename: (row.entry[0], row.checksum) for row in rows}
        return [row.entry for row in rows]

    def references(self):
        """Only identifiers encountered by this run, without reloading battle files on the QQ path."""
        return [{"tool": name, "record": checksum} for name, checksum in self._references.copy().values()]

    def _checked_records(self, number_legacy=False):
        """Replay, review and lookup must agree on the origin of every statistic."""
        records = []
        slots = Counter()
        for path in sorted(self.directory.glob("*.json.gz")):
            if match := _BATTLE_FILE.fullmatch(path.name):
                # Reserve damaged and diagnostic slots too. A repeated number
                # has no unambiguous referent, even if one file cannot be read.
                slots[int(match[1])] += 1
            if path.name.endswith(".partial.json.gz"):
                continue
            if row := self._record(path):
                records.append(row)
        records.sort(key=lambda row: (row.order_ns, row.filename))
        if records:
            with self._stamp_lock:
                self._last_stamp = max(self._last_stamp, records[-1].order_ns)
        self.last_battle_id = max(self.last_battle_id, max(slots, default=0))
        keys = self.battle_keys = {}
        for row in records:
            name, args, result = row.entry
            source = row.checksum
            if name == "run_battle_experiment":
                ref = result.get("battle_result_id")
                if ref is None:
                    # Earlier versions bound statistics to ordered inputs only.
                    ref = max(keys, default=0) + 1
                    if ref in slots:
                        continue
                    if number_legacy:
                        result["battle_result_id"] = ref
                    source = hashlib.sha256(args.encode()).hexdigest()
                elif type(ref) is not int or ref <= 0 or slots[ref] != 1:
                    continue
                self.last_battle_id = max(self.last_battle_id, ref)
                keys[ref] = source
            elif name == "calculate_python":
                ids = json.loads(args).get("battle_result_ids", [])
                if not isinstance(ids, list) or not all(type(i) is int and i > 0 for i in ids):
                    continue
                if ids:
                    self.last_battle_id = max(self.last_battle_id, max(ids))
                if any(i not in keys for i in ids) or result.pop("_dependencies", []) != [keys[i] for i in ids]:
                    continue
            yield row

    def summary(self) -> str:
        return self._summary(self.previous())

    def inspect_record(self, checksum: str) -> dict:
        """Look up only a complete revalidated result. Never treat user input as a path."""
        if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise ValueError("请从提案的 evidence_timeline 复制完整的 record 编号。")
        for row in self._checked_records():
            if row.checksum == checksum:
                tool, arguments, result = row.entry
                return dict(record=row.checksum, tool=tool, saved_ns=row.saved_ns,
                            arguments=json.loads(arguments), result=result)
        raise ValueError("该提案的任务和版本中找不到可核验的这条记录。请检查编号、原记录及相关依赖。")

    def proposal_evidence(self, submitted: float):
        """One verified read for both the bounded narrative and the local review index."""
        from .case_details import case_details
        entries, timeline = [], []
        for row in self._checked_records():
            entries.append(row.entry)
            tool, _, result = row.entry
            # File mtimes help order legacy records for replay, but cannot
            # date them relative to a proposal after a copy or restoration.
            saved = row.saved_ns / 1e9 if row.saved_ns and 0 < row.saved_ns < 2**63 else None
            relative = "先后未知"
            if saved is not None and abs(saved - submitted) > 1e-6:
                relative = "提交前保存" if saved < submitted else "提交后保存"
            item = dict(record=row.checksum, file=row.filename, tool=tool, saved_at=saved, timing=relative)
            if tool == "run_battle_experiment" and "battle_result_id" in result:
                item["battle_result_id"] = result["battle_result_id"]
            if tool == "calculate_python" and isinstance(result.get("result"), dict):
                cases = result["result"].get("cases")
                if isinstance(cases, list):
                    item["case_count"] = len(cases)
                    details = case_details([(tool, result)])
                    if estimate := details.estimate():
                        conditions, metric, value, unit = estimate.point
                        item["estimate"] = dict(conditions=conditions, metric=metric, value=value, unit=unit,
                                                standard_error=estimate.error, error_unit=estimate.error_unit)
                    if details.notice:
                        item["notice"] = details.notice
            timeline.append(item)
        return self._summary(entries), timeline

    @staticmethod
    def _summary(entries) -> str:
        if not entries:
            return ""
        chunks = ["同一任务已保存的完整计算结果。仍需核对条件并执行本题验收。"]
        used = len(chunks[0])
        for index, (name, arguments, result) in enumerate(reversed(entries), 1):
            text = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            arg_excerpt = arguments[:3000] + ("…（参数已截断，可读取检查点）" if len(arguments) > 3000 else "")
            result_excerpt = text[:5000] + ("…（结果已截断，可读取检查点）" if len(text) > 5000 else "")
            chunk = f"\n{index}. {name}\n参数 {arg_excerpt}\n结果 {result_excerpt}"
            if used + len(chunk) > _SUMMARY_LIMIT:
                chunks.append(f"\n另有 {len(entries) - index + 1} 条结果未列出。")
                break
            chunks.append(chunk)
            used += len(chunk)
        return "".join(chunks)
