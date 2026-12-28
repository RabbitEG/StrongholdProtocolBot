"""Reversible catalog compaction within one answer, independent of provider format."""
import json
from dataclasses import dataclass

_FIELDS = ("operators", "candidates", "bonds", "items", "round15")
_KEEP = {"id", "name", "elite", "catalog_row_id", "unchanged_catalog_row",
         "default_skill", "group_skill_preference", "equipment_slots"}


def tool_output_chars(history):
    """Count tool payloads in both Responses and Chat Completions format."""
    return sum(len(m.get("output") or "") if m.get("type") == "function_call_output"
               else len(m.get("content") or "") if m.get("role") == "tool" else 0
               for m in history)


@dataclass
class _Read:
    turn: int
    position: int
    view: dict
    full: str
    index: str
    archived: bool = False


class CatalogHistory:
    def __init__(self):
        self.reads = {}
        self.hidden = {}

    def expand(self, view):
        """A narrower query must not point at a row whose numbers are hidden."""
        if not self.hidden:
            return view
        out = dict(view)
        for field in _FIELDS:
            if field in view:
                out[field] = [self.hidden.get(row.get("unchanged_catalog_row"), row)
                              for row in view[field]]
        return out

    def track(self, turn, position, call_id, view, payload):
        if len(payload) < 2500 or view.get("error") or view.get("missing"):
            return
        index = dict(view)
        for field in _FIELDS:
            if field in view:
                index[field] = [{k: v for k, v in row.items() if k in _KEEP} for row in view[field]]
        index["说明"] = "旧资料索引。核对数值请用原参数再次调用 lookup_battle_catalog，可取回原文，无需重新查库。"
        short = json.dumps(index, ensure_ascii=False, separators=(",", ":"))
        if len(short) < len(payload) * .75:
            self.reads[call_id] = _Read(turn, position, view, payload, short)

    def fold(self, turn, history, provider, *, stable_prefix=False):
        live = sum(len(r.full) for r in self.reads.values() if not r.archived)
        # Use a high-water mark before rewriting earlier inputs.
        # If tool output is already large, keep the original compaction policy.
        if stable_prefix and live <= 48_000 and tool_output_chars(history) <= 120_000:
            return 0
        saved = 0
        for key, read in self.reads.items():
            if live <= 18000:
                break
            if read.archived or turn - read.turn < 3:
                continue
            history[read.position] = provider.tool_result(key, read.index)
            read.archived = True
            for field in _FIELDS:
                for row in read.view.get(field, ()):
                    if "catalog_row_id" in row:
                        self.hidden[row["catalog_row_id"]] = row
            live -= len(read.full)
            saved += len(read.full) - len(read.index)
        return saved

    def recall(self, previous, turn, position, call_id):
        read = self.reads.get(previous)
        if not read or not read.archived:
            return None
        view = self.expand(read.view)
        payload = json.dumps(view, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        self.track(turn, position, call_id, view, payload)
        return payload


class RoundHistory:
    """Measure structural reuse within one question, without logging message bodies."""

    def __init__(self):
        self.previous = []
        self.lengths = []
        self.tools = None
        self.instructions = None

    def measure(self, instructions, history, tools, *, update_chars=0):
        # Existing messages are replaced, never edited in place. Count the
        # common leading messages, not the provider's actual cached tokens.
        shared = 0
        for old, new in zip(self.previous, history):
            if old is not new and old != new:
                break
            shared += 1
        sizes = self.lengths[:shared]
        common = sum(sizes)
        sizes.extend(len(json.dumps(m, ensure_ascii=False, separators=(",", ":"))) for m in history[shared:])
        result = dict(shared_history_chars=common, history_chars=sum(sizes),
                      instruction_chars=len(instructions), update_chars=update_chars,
                      tool_output_chars=tool_output_chars(history),
                      tool_schema_chars=len(json.dumps(tools, ensure_ascii=False, separators=(",", ":"))),
                      instructions_changed=self.instructions is not None and self.instructions != instructions,
                      tools_changed=self.tools is not None and self.tools != tools)
        self.previous, self.lengths = list(history), sizes
        self.instructions, self.tools = instructions, list(tools)
        return result
