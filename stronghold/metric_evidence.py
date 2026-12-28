"""Check the observable requested by the player, independently of the solver."""
import json
import math
import re

from .case_conditions import condition_key

TIMING = "compare_skill_timing"
PYTHON = "calculate_python"
SP = "calculate_sp_readiness"
DURATION = "calculate_buff_duration"
TIME_GUIDE = """
这题交付的是技能时刻、持续时间、覆盖或事件次数。先查干员在本规程的技能文本、特质和档位，
推导开关技能、暂停回复、初始技力、复活重置和触发顺序。可自选解析、逐事件 Python 或适用的专用工具。
只算时间或次数不用交伤害表。未知持续时间用多档情景。compare_skill_timing 只给固定弹药窗和单辅助，
不能代表多辅助联合覆盖。Python 返回 result.cases，每组含非空 conditions、metric、value、unit。
时刻或时长用 metric=skill_time，unit=秒；次数用 event_count、次；交叠用 overlap、秒。
多来源任一生效先将有效区间取并集再与主力窗口求交，metric=union，value 填覆盖秒数，unit=秒，
同一行另给 active_s（主力开技秒数）、sources（不同来源名称数组）。开技时间和实际增益生效时间分开。
需要比较多组且每组均要求多个指标时，各指标行使用同一组的相同 conditions。
题目指定干员时，conditions 写出相关干员正式名称，并集 sources 填各辅助正式名称，以便核对实际比较对象。
列出改变结论的输入条件，说明未覆盖的组合。无法准确处理的触发时点给出条件结果，不称为实测。
"""


def _number(value):
    return type(value) in (int, float) and 0 <= value <= 1e100 and math.isfinite(value)


def _event_count(row):
    """A per-battle mean is a count for that experiment, not a rate per second."""
    unit = re.sub(r"\s+", "", str(row.get("unit", ""))).replace("／", "/")
    return (re.fullmatch(r"(?:次|发|个|count)(?:/(?:场|局|场战斗))?(?:[（(][^()（）\d]{1,14}[）)])?", unit)
            and re.search(r"event_count|次数|触发数|发数|开技数", str(row.get("metric", "")).lower()))


def observables(name, result):
    """Yield (objective, input identity). Only executed results can earn credit."""
    if result.get("error"):
        return
    if name == TIMING:
        for actor, support in result.get("support", {}).items():
            coverage = support.get("coverage_seconds_by_round")
            if isinstance(coverage, list) and coverage and all(map(_number, coverage)):
                yield "overlap", actor
            if _number(support.get("first_ready_s")):
                yield "skill_time", actor
    elif name == SP:
        if _number(result.get("nominal_seconds")):
            yield "skill_time", None
        if _number(result.get("qualified_events_needed")):
            yield "event_count", None
    elif name == DURATION and _number(result.get("nominal_duration_seconds")):
        yield "skill_time", None
    elif name == PYTHON:
        body = result.get("result")
        rows = body.get("cases") if isinstance(body, dict) else None
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict) or not _number(row.get("value")):
                continue
            conditions = row.get("conditions")
            if not isinstance(conditions, dict) or not conditions:
                continue
            key = condition_key(conditions)
            label = str(row.get("metric", "")).lower()
            unit = row.get("unit")
            if _event_count(row):
                yield "event_count", key
            is_union = bool(re.search("union|并集|联合覆盖", label))
            is_overlap = bool(re.search("overlap|重叠|覆盖|空窗|交叠", label))
            if unit in ("%", "％", "百分比") and (is_union or is_overlap):
                if row["value"] > 100:
                    continue
                if is_union:
                    sources = row.get("sources")
                    if (not _number(row.get("active_s")) or not row["active_s"]
                            or not isinstance(sources, list)
                            or len({s.strip() for s in sources if isinstance(s, str) and s.strip()}) < 2):
                        continue
                    yield "union", key
                yield "overlap", key
                continue
            if unit not in ("秒", "s", "秒钟", "战斗秒", "seconds"):
                continue
            if not (is_union or is_overlap) and re.search(
                    "skill_time|开技|首开|就绪|回转|持续|周期|启动|结束|初动|暖机|激活|时间", label):
                yield "skill_time", key
            if is_union:
                sources = row.get("sources")
                if (not _number(row.get("active_s")) or not 0 < row["active_s"]
                        or row["value"] > row["active_s"] or not isinstance(sources, list)
                        or len({s.strip() for s in sources if isinstance(s, str) and s.strip()}) < 2):
                    continue
                yield "union", key
                yield "overlap", key
            elif is_overlap:
                yield "overlap", key


class Measurements:
    def __init__(self, objectives, question="", operators=(), aliases=None, skills=None):
        self.cases = {key: set() for key in sorted(objectives) if key != "battle_damage"}
        self.question = question
        self.operators = set(operators)
        self.aliases = aliases
        self.skills = skills or {}
        self.event_counts = set()
        self.correction_pending = False
        self.rejected = set()
        self.python_cases = {key: set() for key in self.cases}
        self.non_python = set()

    def supports_ammo_window(self):
        """The fixed-window calculator only models one carry with one support at a time."""
        if not self.operators:
            return True
        if not self.operators <= {"浊心斯卡蒂", "魔王", "克莱门莎"}:
            return False
        if "克莱门莎" not in self.operators and "弹药" not in self.question:
            return False
        return not re.search(r"魔王\s*(?:S\s*3|三技能|3技能)", self.question, re.I)

    def _expanded(self, text):
        try:
            return self.aliases.expand(text) if self.aliases else text
        except (AttributeError, TypeError, ValueError):
            return text

    def _python_relevant(self, row):
        """Only reject demonstrably unrelated named subjects, never infer game values."""
        conditions = row.get("conditions")
        if not isinstance(conditions, dict) or not conditions:
            return False
        if all(str(key).strip().lower() in {"示例", "假设示例", "无关", "example", "dummy"} for key in conditions):
            return False
        if self._skill_conflict(conditions):
            self.rejected.add("计算所用技能与题设不符")
            return False
        if not self.operators:
            if re.search("union|并集|联合覆盖", str(row.get("metric", "")).lower()):
                requested = re.search(r"([一二两三四五六1-6])\s*(?:个|名|位|人)?辅助", self.question)
                if requested:
                    count = int(requested[1]) if requested[1].isdigit() else {"一":1,"二":2,"两":2,"三":3,"四":4,"五":5,"六":6}[requested[1]]
                    sources = row.get("sources", [])
                    return isinstance(sources, list) and len({s.strip() for s in sources if isinstance(s, str) and s.strip()}) >= count
            return True
        material = self._expanded(json.dumps(
            {"conditions": row.get("conditions"), "sources": row.get("sources")},
            ensure_ascii=False, default=str))
        mentioned = {name for name in self.operators if name in material}
        label = str(row.get("metric", "")).lower()
        if re.search("union|并集|联合覆盖", label) and len(self.operators) >= 2:
            sources = row.get("sources", [])
            source_texts = [self._expanded(s) for s in sources if isinstance(s, str)] if isinstance(sources, list) else []
            leads = self._covered_subjects()
            source_names = {name for name in self.operators - leads if any(name in s for s in source_texts)}
            requested = re.search(r"([一二两三四五六1-6])\s*(?:个|名|位|人)?辅助", self.question)
            minimum = (int(requested[1]) if requested and requested[1].isdigit()
                       else {"一":1, "二":2, "两":2, "三":3, "四":4, "五":5, "六":6}.get(requested[1], 2)
                       if requested else 2)
            distinct = {s.strip() for s in source_texts if s.strip() and not any(name in s for name in leads)}
            all_known = all(any(name in s for name in self.operators - leads) for s in distinct)
            if len(distinct) < minimum or (all_known and len(source_names) < minimum):
                self.rejected.add("辅助来源数量不足")
                return False
            # Only require named sources when the question explicitly lists
            # them as assistants, rather than assuming every mentioned unit
            # is an assistant.
            expanded_question = self._expanded(self.question)
            listing = re.search(r"(?:被|由)(.{1,80}?)(?:[一二两三四五六1-6]\s*(?:个|名|位|人)?辅助)", expanded_question)
            listed = {name for name in self.operators - leads if listing and name in listing[1]}
            if all_known and len(listed) >= minimum and not listed <= source_names:
                self.rejected.add("并集缺少题目指定的辅助")
                return False
            return bool(mentioned)
        return bool(mentioned)

    def _covered_subjects(self):
        question = self._expanded(self.question)
        return {name for name in self.operators if (
            re.search(r"(?:覆盖|拐|作用于)(?:到|住|着)?\s*" + re.escape(name), question)
            or re.search(re.escape(name) + r"(?:的)?(?:技能|技能期).{0,12}(?:被|由|至少)", question)
        )}

    def _skill_conflict(self, conditions):
        """Reject explicitly associated skills only when all stated slots contradict the request."""
        if not self.skills:
            return False
        fragments = []
        def visit(value, key=""):
            if isinstance(value, dict):
                for k, v in value.items():
                    visit(v, str(k))
            elif isinstance(value, (list, tuple)):
                for item in value:
                    visit(item, key)
            elif isinstance(value, (str, int)) and not isinstance(value, bool):
                fragments.append(self._expanded(f"{key} {value}"))
        visit(conditions)
        names = {name for name in self.skills if any(name in fragment for fragment in fragments)}
        assignments = {}
        skill_re = r"(?:(?<![a-z])s\s*([123])(?!\d)|([123一二三])\s*技能|技能\s*([123一二三]))"
        for fragment in fragments:
            actors = [name for name in self.skills if name in fragment]
            if len(actors) != 1:
                continue
            numbers = re.findall(skill_re, fragment, re.I)
            for match in numbers:
                token = next(part for part in match if part)
                slot = int(token) if token.isdigit() else "一二三".index(token) + 1
                assignments.setdefault(actors[0], set()).add(slot)
        # Common structured representation separates operator and skill fields.
        if len(names) == 1:
            actor = next(iter(names))
            for key, value in conditions.items():
                if str(key).lower().strip() not in {"skill", "skill_number", "skill_slot", "技能", "技能编号"}:
                    continue
                token = str(value).strip().lower()
                match = re.fullmatch(r"(?:s\s*)?([123一二三])(?:技能)?", token)
                if match:
                    slot = int(match[1]) if match[1].isdigit() else "一二三".index(match[1]) + 1
                    assignments.setdefault(actor, set()).add(slot)
        return any(stated and not stated.intersection(set(self.skills.get(actor, ())))
                   for actor, stated in assignments.items() if self.skills.get(actor))

    def reportable(self, result):
        """Keep the raw tool response for the model, never print rejected examples as results."""
        body = result.get("result")
        if not isinstance(body, dict) or "cases" not in body:
            return result
        rows = body["cases"]
        accepted = []
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, dict) or not self._python_relevant(row):
                self.rejected.add("计算条件或来源未指向实际比较对象")
                continue
            if any(key in self.cases for key, _ in observables(PYTHON, {"result": {"cases": [row]}})):
                accepted.append(row)
        if isinstance(rows, list) and len(accepted) == len(rows):
            return result
        return {"result": {"cases": accepted}}

    def observe(self, name, result, calculated):
        if result.get("error"):
            return
        if name == TIMING and not self.supports_ammo_window():
            self.rejected.add("固定弹药窗不包含所问干员或技能")
            return
        if name == PYTHON:
            result = self.reportable(result)
        for key, identity in observables(name, result):
            if key in self.cases:
                self.cases[key].update(calculated if identity is None else [identity])
                if name == PYTHON and identity is not None:
                    self.python_cases[key].add(identity)
                elif name != PYTHON:
                    self.non_python.add(key)
        if "event_count" in self.cases:
            if name == SP and _number(result.get("qualified_events_needed")):
                self.event_counts.add(result["qualified_events_needed"])
            elif name == PYTHON:
                body = result.get("result")
                rows = body.get("cases", []) if isinstance(body, dict) else []
                for row in rows if isinstance(rows, list) else ():
                    if isinstance(row, dict) and _number(row.get("value")) and _event_count(row):
                        self.event_counts.add(row["value"])

    def pending(self, minimum):
        missing = {k: len(v) for k, v in self.cases.items() if len(v) < minimum}
        # If every metric was computed as structured Python rows, require the
        # same requested scenarios for each metric. Other tools have distinct
        # identity schemes and must not be compared as if they were the same.
        if (not missing and minimum > 1 and len(self.cases) > 1 and not self.non_python
                and re.search(r"每种|每组|各组|分别|逐个|逐档|每档|各档", self.question)):
            common = set.intersection(*(self.python_cases[k] for k in self.cases))
            if len(common) < minimum:
                missing.update({k: len(common) for k in self.cases})
                self.rejected.add("各指标尚未覆盖同一组条件")
        return missing

    def reminder(self, minimum):
        labels = {"skill_time": "技能时间", "overlap": "重叠或空窗", "union": "多来源并集覆盖", "event_count": "事件次数"}
        pending = self.pending(minimum)
        text = "、".join(f"{labels[k]} {n}/{minimum} 组" for k, n in pending.items())
        if pending and self.rejected:
            text += "（" + "、".join(sorted(self.rejected)) + "）"
        return text

    def answer_gap(self, answer):
        """Check direct event-count assertions when there is one unambiguous result."""
        if len(self.event_counts) != 1 or not isinstance(answer, str):
            return ""
        expected = next(iter(self.event_counts))
        pattern = r"(?:还需要|还需|还要|需要|需|至少|共计|合计|答案是)(?:再)?(?:攻击|打|命中)?\s*(\d+(?:\.\d+)?)\s*(?:次|下|发)(?!仿真|模拟|测试|实验|计算|尝试|试验)(?:有效)?(?:攻击|普攻|命中|触发|事件)?"
        values = [float(v) for v in re.findall(pattern, answer.replace("**", ""))]
        if any(v != expected for v in values):
            self.correction_pending = True
            return f"答复中的次数与已计算的 {expected:g} 次不一致，请核对后重写。"
        if self.correction_pending and not re.search(rf"(?<![\d.]){expected:g}(?:\.0+)?\s*(次|下|发)", answer.replace("**", "")):
            return f"已算出需要 {expected:g} 次有效事件，答复中仍缺少这项结果。"
        self.correction_pending = False
        return ""
