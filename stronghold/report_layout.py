"""Compose server-owned report components with optional model-written prose."""

import json
import logging
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from .case_details import TABLE_ID as CASE_TABLE_ID, case_details
from .chart_requests import chart_preference
from .decision_tree import as_text, from_prose
from .reply_citations import without_citations
from .report_components import build_components
from .report_image import Chart


_LOG = logging.getLogger(__name__)
_LAYER = re.compile(r"^(\d+)\s*层阿戈尔")
_LAYER_ID = re.compile(r"^(comparison|chart)-(\d+)$")
_PATCH = re.compile(r"\d{1,4}(?:\.\d{1,4}){1,3}")
_FENCED_JSON = re.compile(r"\A```(?:json)?\s*\n(.*)\n```\s*\Z", re.I | re.S)
_CITATION_KINDS = {"sources", "references"}
_MODE_LINE = re.compile(r"卫戍协议\s*[·・]\s*规程[^\n。！？]*序列\s*[ⅠI][^\n。！？]*模拟")


@dataclass
class Report:
    components: dict[str, dict] = field(default_factory=dict)
    title: str = ""
    conclusion: str = ""
    conditions: list[str] = field(default_factory=list)
    layout: list[tuple[str, str]] = field(default_factory=list)
    metadata: str = ""
    show_citations: bool = True


_ACTIVE_REPORT: ContextVar[Report | None] = ContextVar("stronghold_report", default=None)
_SHOW_CITATIONS = ContextVar("stronghold_show_citations", default=True)


@contextmanager
def capture_report(active: bool, *, show_citations: bool = True) -> Iterator[Report | None]:
    report = Report(show_citations=show_citations) if active else None
    report_token = _ACTIVE_REPORT.set(report)
    citation_token = _SHOW_CITATIONS.set(show_citations)
    try:
        yield report
    finally:
        _SHOW_CITATIONS.reset(citation_token)
        _ACTIVE_REPORT.reset(report_token)


def citations_visible() -> bool:
    return _SHOW_CITATIONS.get()


def report_enabled() -> bool:
    return _ACTIVE_REPORT.get() is not None


def _visible_components(report: Report) -> dict[str, dict]:
    visible = {key: value for key, value in report.components.items()
            if not value.get("covered_by_verified_tables")
            and (report.show_citations or value["kind"] not in _CITATION_KINDS)}
    chosen = {key for key, _ in report.layout}
    # Each projection restarts from a separate position. Showing all probes in
    # order can make them look like the steps of the selected route.
    probes = {key for key in visible if key.startswith("rust-shop-")}
    mixed_shop = bool(report.conclusion and probes and (
        len(probes) > 1 or any(value.get("plan_group") for value in visible.values())))
    if mixed_shop:
        for key in probes - chosen:
            visible[key] = dict(visible[key], appendix=True)
    pool_key = "working-lookup_ban_pool"
    if pool_key in visible:
        prior = visible[pool_key]
        target = visible.get("working-calculate_shop_odds", {}).get("promotion_target")
        # Pool working is either a retention check or an equipment wait.
        # An incidental wait estimate is not part of a selected operating plan.
        if prior.get("retention_target"):
            supplemental = prior["retention_target"] == target
        else:
            supplemental = pool_key not in chosen and (
                mixed_shop or _primary_tree(report) is not None or any(visible.get(key, {}).get("plan_group") for key in chosen))
        if supplemental:
            visible[pool_key] = dict(prior, appendix=True)
    change = visible.get("finish-change",{})
    if change.get("goal_change") or change.get("summarizes_prior"):
        # The comparison already gives both chances and opening actions.
        # Leave the old ledger available for explicit selection.
        for key, component in visible.items():
            if component.get("prior_goal"):
                visible[key] = dict(component, selection_required=True)
    return visible


def record_components(name: str, result: dict, *, extra_trial=False) -> None:
    report = _ACTIVE_REPORT.get()
    if report is None or result.get("error"):
        return
    try:
        if name in ("run_battle_experiment", "measured_skill_axis"):
            from .report_math import experiment_summary
            try:
                summary = experiment_summary(result)
                if summary:
                    report.components[summary["id"]] = summary
            except (ArithmeticError, AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
                _LOG.info("Skipping incomplete comparison (%s)", type(exc).__name__)
        components = build_components(name, result)
        for component in components:
            if not report.show_citations and component["kind"] in _CITATION_KINDS:
                continue
            component_id = component["id"]
            if name.startswith("plan_") or name in {"run_round_progress", "run_coop_assault"}:
                component = dict(component, plan_group=components[0]["id"])
                if result.get("_prior_goal"):
                    component["prior_goal"] = True
            previous = report.components.get(component_id)
            # Keep the requested calculation under the short ID. Every
            # supplemental table can still be selected for comparison.
            if previous and (trial := component.get("trial_id")):
                if extra_trial:
                    if previous.get("trial_id") != trial:
                        report.components[trial] = dict(component, id=trial, appendix=True,
                                                        title="补充试算 · " + component["title"])
                    continue
                if (old := previous.get("trial_id")) and old != trial:
                    report.components[old] = dict(previous, id=old, appendix=True,
                                                  title="补充试算 · " + previous["title"])
                report.components.pop(trial, None)
            if previous and component_id == "secondary-conversion-sources":
                component["items"].extend(item for item in previous["items"] if item not in component["items"])
            if type(result.get('battle_result_id')) is int:
                component['experiment'] = result['battle_result_id']
            report.components[component_id] = component
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        _LOG.info("Could not compose report component from %s (%s)", name, type(exc).__name__)


def record_finish_change(change):
    """Remove a stale comparison if a later trial makes the baseline ambiguous."""
    report = _ACTIVE_REPORT.get()
    if report is None:
        return
    key = "finish-change"
    if not change:
        report.components.pop(key, None)
        return
    if change.get("income_options"):
        report.components[key] = dict(id=key, kind="table", title=f"第{change['round_no']}轮另给的钱算不算基础收入 · 买齐率",
                                      headers=change["headers"],rows=change["rows"],note=change["note"])
        return
    if change.get("income_split"):
        report.components[key] = dict(id=key, kind="table", title="另给的钱有两种算法",
                                      headers=["理解",f"第{change['round_no']}轮到账","买齐率","变化"],
                                      rows=change["rows"], summarizes_prior=True, note=change["note"])
        return
    rate = "成功率" if change.get("goal_change") else "买齐率"
    title = change["delta"] if change["delta"] == rate+"不变" else rate + "变化 · " + change["delta"]
    report.components[key] = dict(id=key, kind="table", title=title,
                                  headers=["条件", "改动项", "最优首步", rate], rows=change["rows"],
                                  goal_change=bool(change.get("goal_change")), summarizes_prior=bool(change.get("note")),
                                  note=change.get("note","")+"两次都按各自最优走法算。先用未舍入值相减，再把差值保留到小数点后两位。")


def record_working(components, *, packets=False):
    report = _ACTIVE_REPORT.get()
    if report is None:
        return
    if packets:
        for key in ("working-change", "working-hit", "working-totals"):
            report.components.pop(key, None)
    for component in components:
        report.components[component["id"]] = component


def record_wait_tables(group) -> None:
    report = _ACTIVE_REPORT.get()
    if report is not None:
        for table in group.tables():
            report.components[table["id"]] = table


def record_case_details(results):
    """Build once at delivery, after rejected or conflicting runs are known."""
    details = case_details(results)
    if len(details.rows) > 1 or (details.rows and details.dispute):
        return record_trial_table(details.table())


def record_trial_table(table):
    """Store the same paged trial for an image report or the text-only snapshot."""
    report = _ACTIVE_REPORT.get()
    if report is not None and table:
        report.components[CASE_TABLE_ID] = table
    return table


def record_rates(result):
    report = _ACTIVE_REPORT.get()
    from .appendix import rate_tables, weight_checks
    try:
        checks = weight_checks(result)
        if report:
            for component in [*rate_tables(result), *checks]:
                report.components[component['id']] = component
        return checks
    except (ValueError,IndexError,KeyError,TypeError,AttributeError) as exc:
        _LOG.warning("Timing or weight details unavailable (%s)",type(exc).__name__)
        return []


def selected_experiments():
    report = _ACTIVE_REPORT.get()
    if not report:
        return set()
    return {report.components[key]['experiment'] for key, _ in report.layout
            if 'experiment' in report.components.get(key, {})}


def record_measured_tables(measures):
    """Present audited values directly, with unselected raw totals left out."""
    report = _ACTIVE_REPORT.get()
    if report is None:
        return False
    allocation = any(t["id"] == "measured-allocation" for t in measures.tables)
    transfer = any(t["id"].startswith("measured-transfer-") for t in measures.tables)
    has_transfer_grid = any(re.fullmatch(r"measured-transfer-\d+", t["id"]) for t in measures.tables)
    # The producer certifies complete coverage for individual raw component IDs.
    # Keep the underlying component and layout entry so provenance and the
    # model's accompanying prose remain available, while rendering it once.
    covered = getattr(measures, "covered_raw_table_ids", frozenset())
    replaced = set()
    covered_notes = []
    for key, item in report.components.items():
        if (has_transfer_grid and isinstance(covered, (set, frozenset))
                and key in covered and key.startswith("battle-targets-")
                and item.get("kind") == "table" and item.get("experiment") in measures.experiments):
            item["covered_by_verified_tables"] = True
            if item.get("note") and item["note"] not in covered_notes:
                covered_notes.append(item["note"])
        if transfer and key.startswith("battle-targets-") and not item.get("covered_by_verified_tables"):
            item["preserve_uncovered"] = True
        if (key.startswith(("battle-targets-", "battle-peer-states-", "battle-grid-"))
                and item.get("experiment") in measures.experiments):
            # A transfer summary can cover only part of a batch. Preserve
            # unmatched target tables and unique supplemental results.
            if not transfer or item.get("covered_by_verified_tables"):
                item["selection_required"] = True
            if allocation:
                # Raw engine labels can order plans differently from report
                # numbers. Preserve the model's note but only show one key.
                replaced.add(key)
    if replaced:
        report.layout[:] = [("" if key in replaced else key, note) for key,note in report.layout]
    for table in measures.tables:
        if covered_notes and re.fullmatch(r"measured-transfer-\d+", table["id"]):
            table = dict(table)
            table["note"] = " ".join(filter(None, [table.get("note", ""), *covered_notes]))
            covered_notes.clear()
        report.components[table["id"]] = table
    report.layout[:0] = [(t["id"], "") for t in measures.tables]
    return True


def record_report_version(patch: object) -> None:
    report = _ACTIVE_REPORT.get()
    if report is not None and isinstance(patch, str) and _PATCH.fullmatch(patch):
        report.metadata = "规程 " + patch


def record_operator_sheet(sheet: dict, lead: str, body: str) -> None:
    report = _ACTIVE_REPORT.get()
    if report is None:
        return
    report.title = sheet["name"] + " · 干员资料"
    report.conclusion = lead
    report.components["operator-sheet"] = {
        "kind": "paragraph", "title": report.title, "text": body, "sheet": sheet,
    }


def record_local_report(
    title: str, conclusion: str, conditions: list[str], analysis: list[str], appendix: list[str],
    *, pool_result: dict | None = None,
) -> None:
    report = _ACTIVE_REPORT.get()
    if report is None:
        return
    report.title = title
    report.conclusion = conclusion
    report.conditions = conditions
    # Only replace lines that exactly match the calculator's own roster rows.
    # Never mine a model response or arbitrary prose for operator names.
    matches = {}
    roster_headings = set()
    if isinstance(pool_result, dict):
        try:
            roster = pool_result.get("roster")
            rosters = pool_result.get("rosters") or ([roster] if isinstance(roster, dict) and "retained" in roster else [])
            for group in rosters:
                label = f"{group['tier']} 阶常驻 · 留池名单"
                if len(rosters) > 1 and group.get("retained"):
                    roster_headings.add(f"{group['tier']} 阶常驻")
                for entry in group.get("retained", []):
                    name = entry["name"]
                    bonds = "、".join(entry["remaining_determining_covenants"])
                    matches[f"{name}（{bonds}）"] = (label, ["干员", "留池盟约"], [[name, f"（{bonds}）"]])
            if isinstance(roster, dict) and "certain" in roster:
                for key, label in (("certain", "确定留池"), ("possible_only", "仅部分组合留池"), ("absent", "确定出池")):
                    names = [row["name"] for row in roster[key]]
                    if names:
                        matches[label + " · " + "、".join(names)] = (label, ["干员"], [[name] for name in names])
        except (AttributeError, KeyError, TypeError, ValueError):
            # Preserve the full original answer if structured evidence is incomplete.
            matches.clear()
            roster_headings.clear()
    chunks = []
    for line_index, line in enumerate(analysis):
        if line in roster_headings and line_index + 1 < len(analysis) and analysis[line_index + 1] in matches:
            continue
        found = matches.get(line)
        if found:
            label, headers, rows = found
            if chunks and chunks[-1].get("kind") == "table" and chunks[-1]["title"] == label:
                chunks[-1]["rows"].extend(rows)
            else:
                chunks.append({"kind": "table", "title": label, "headers": headers, "rows": rows})
        elif chunks and chunks[-1].get("kind") == "paragraph":
            chunks[-1]["text"] += "\n" + line
        else:
            chunks.append({"kind": "paragraph", "title": "", "text": line})
    for key in list(report.components):
        if key == "local-analysis" or key.startswith("local-analysis-"):
            del report.components[key]
    for index, component in enumerate(chunks):
        key = "local-analysis" if len(chunks) == 1 and component["kind"] == "paragraph" else f"local-analysis-{index}"
        report.components[key] = component
    if appendix:
        report.components["local-appendix"] = {"kind": "paragraph", "title": "", "text": "\n".join(appendix),
                                              "appendix": True}


def _chart_components(charts: Sequence[Chart]) -> dict[str, dict]:
    components = {}
    for index, chart in enumerate(charts, 1):
        layer = _LAYER.match(chart.title)
        component_id = f"chart-{layer[1]}" if layer else f"chart-extra-{index}"
        if chart.title == "吞噬加攻敏感性":
            component_id = "chart-swallow"
        if component_id in components:
            component_id = f"chart-extra-{index}"
        section = {"id": component_id, "kind": "chart", "title": chart.title, "chart": chart}
        if chart.title.startswith("附录｜"):
            section["appendix"] = True
        components[component_id] = section
    return components


def layout_instructions(charts: Sequence[Chart], *, dossier=False) -> str:
    report = _ACTIVE_REPORT.get()
    if report is None:
        return ""
    catalog = {**_visible_components(report), **_chart_components(charts)}
    if dossier and not catalog:
        return (
            '\n本篇干员查询最终答复使用紧凑 JSON：{"title":"所问项目",'
            '"conditions":[],"conclusion":"直接回答问题","blocks":[]}。'
            "只列必要信息，卡片自动排版，勿再复述卡片。消歧时只用 conclusion 请玩家选人。"
            '问具体数据时，conditions 可放共用练度，blocks 可用 {"note":"必要的核对过程"}。'
            "局外面板不扩展到天赋或场内推算，缺少依据的推论不要写。"
        )
    choices = {key: value["title"] for key, value in catalog.items()}
    policy = ""
    if any(c["kind"] == "decision_tree" for c in catalog.values()):
        policy = ("采用模拟的逐轮运营建议时，选对应的 collection-policy- 组件放结论后，"
                  "说明看什么条件、两边各怎么做，不必逐步复述。仅作辅助试算时不选。")
    return (
        '\n\n最终答复使用紧凑 JSON：{"title":"问题的简要概括","conditions":["本题采用的条件"],'
        '"conclusion":"直接回答问题，给出核心结果",'
        '"blocks":[{"id":"已有组件标识","note":"可选解释"},{"note":"其余必要解释"}]}。'
        "完整的装备排名会自动附表。只解释影响选择的条件，勿在 note 逐行抄写已有名次和伤害。"
        "问等待分布时选对应图或表。恰好第几刷看 pmf，多少刷内看 cdf。没有图时在 blocks 选需要展示的分布表。"
        "结论之后优先选直接回答所问指标的图、对照或短表，条件和指标对不上就只写解释。"
        "辅助验算不必放进正文，尤其不要用整场累计曲线解释某一跳的增量。多组固定靶时间线中，请用组件标识选出正文需要的图。"
        "限伤先给临界两侧实际扣血和哪一段消失，追平先给两条曲线的交点区间，技能轴先给起止时刻和重叠时间，"
        "配装先给最优组合与次选差距，概率先讲清事件和分母。复杂阵容先给同条件实测，再说明哪项变化会反转选择。"
        "working- 开头的是程序根据实算生成的计算过程，选与本题相关的即可，不复述算式。"
        "没有现成公式组件时，在 note 每次只解释一个条件，另起一行写一道带数值和单位的等式。"
        "可以直接使用题设、工具结果和注明假设的推导值。仿真只展示实际执行的方法和结果。简单题省略无用步骤。"
        "按阅读顺序选择和排列组件。前后必要解释写在 note 中。表格和图表里的数值由程序填充，"
        "把版本、模式、仿真输入及假设放在 conditions，已有仿真条件组件时只补充遗漏的条件。"
        "若最终采用一个战斗基准，在顶层另填 baseline 对象，含本题 battle_result_id 整数和 plan_label 原名。多方案并列不填。"
        "conclusion 给群友扫一眼就能懂的答案，最多两句，尽量在80字内。先给推荐或门槛，再说最影响选择的条件。"
        "比较两边时先写共同前提，再并列两个结果，点明对象。只取一组代表值，把其余档位、分领袖数字、公式和验算放到正文。"
        "正文需要的轮次试算、合战、换人或多份局面方案表，在 blocks 中明确选出。仅作机制验证的其他轮次留在明细。仅为验证条件而试的升本、付款、战斗方案留在明细。"
        "决定数字是否成立的条件不能省。证据不足就直说还缺什么。核对旧结果但缺原文时，请玩家引用当时的答复并补充所问条件。"
        "标题概括问题，不逐字复述提问。不要输出 HTML 或自造组件。"
        + policy + "本轮已计算的组件标识：" + json.dumps(choices, ensure_ascii=False)
    )


def parse_report_fields(text: str) -> dict:
    """Recover specific delimiter errors at parser boundaries without editing prose."""
    raw = text.strip()
    if len(raw) > 20_000:
        return {}
    fenced = _FENCED_JSON.match(raw)
    raw = fenced[1] if fenced else raw
    try:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            if not raw.startswith("{"):
                return {}
            found = raw[exc.pos:exc.pos + 1]
            if exc.msg == "Expecting ',' delimiter" and found in ("}", "]"):
                data = json.loads(raw[:exc.pos] + raw[exc.pos + 1:])
            elif found == "[" and exc.msg.startswith("Expecting property name"):
                # A second unkeyed list immediately following top-level conditions.
                left = raw[:exc.pos].rstrip()
                if not left.endswith(","):
                    return {}
                left = left[:-1].rstrip()
                prefix = json.loads(left + "}")
                extra, end = json.JSONDecoder().raw_decode(raw, exc.pos)
                if (not prefix or next(reversed(prefix)) != "conditions"
                        or not isinstance(prefix["conditions"], list) or not isinstance(extra, list)
                        or not all(isinstance(x, str) for x in prefix["conditions"] + extra)):
                    return {}
                more = "," if extra and prefix["conditions"] else ""
                data = json.loads(left[:-1] + more + raw[exc.pos+1:end] + raw[end:])
            else:
                return {}
        return data if isinstance(data, dict) else {}
    except (ValueError, RecursionError):
        return {}


def _repeats_ranking(note: str, component: dict) -> bool:
    """Drop a mechanical copy only when each displayed rank, name and rounded value agrees."""
    headers = component.get("headers", ())
    rows = component.get("rows", ())
    if (not note or component.get("kind") != "table" or not rows
            or not all(h in headers for h in ("名次", "组合", "累计伤害"))):
        return False
    prefix = re.fullmatch(r"(?:均值|平均)?累计伤害(?:均值)?前[一二三四五六七八九十0-9]+[：:]\s*(.+?)[。]?", note)
    if not prefix:
        return False
    pairs = re.split(r"[；;]\s*", prefix[1])
    if len(pairs) != len(rows):
        return False
    columns = [headers.index(h) for h in ("名次", "组合", "累计伤害")]
    for text, row in zip(pairs, rows):
        match = re.fullmatch(r"(\d+)[.、]\s*(.+?)\s+([\d,]+(?:\.\d+)?)", text)
        if not match or len(row) <= max(columns):
            return False
        rank, name, number = (str(row[i]) for i in columns)
        if rank != match[1] or name != match[2]:
            return False
        try:
            if f"{float(match[3].replace(',', '')):,.2f}" != number:
                return False
        except ValueError:
            return False
    return True


def _lead(text: str) -> tuple[str, str]:
    """Keep complete sentences together and move extra explanation into the body."""
    if len(text) <= 90:
        return text, ""
    ends = [m.end() for m in re.finditer(r"[。！？；;]+[”」』]?|\n+", text)]
    if not ends:
        return text, ""
    cut = ends[1] if len(ends) > 1 and ends[1] <= 110 else ends[0]
    return text[:cut].strip(), text[cut:].strip()


def _plain_table(component: dict) -> str:
    table = [component["headers"], *component["rows"]]
    return (component["title"] + "\n" + "\n".join(" / ".join(map(str, row)) for row in table)
            + ("\n" + component["note"] if component.get("note") else ""))


def accept_report_answer(text: str, charts: Sequence[Chart], *, partial=False) -> str:
    """Keep only bounded prose and references into the current verified catalog."""
    report = _ACTIVE_REPORT.get()
    if report is None or len(text) > 20_000:
        return text if citations_visible() else without_citations(text)
    clean = str.strip if report.show_citations else without_citations
    data = parse_report_fields(text)
    if not isinstance(data.get("blocks"), list):
        return text if report.show_citations else clean(text)
    title, conclusion = data.get("title"), data.get("conclusion")
    if not isinstance(title, str) or not isinstance(conclusion, str) or not conclusion.strip():
        return text if report.show_citations else clean(text)
    allowed = {*_visible_components(report), *_chart_components(charts)}
    placements = []
    if "decisions" in data and not any(c["kind"] == "decision_tree" for c in report.components.values()):
        tree = from_prose(data["decisions"], clean)
        if tree:
            report.components[tree["id"]] = tree
            placements.append((tree["id"], ""))
    for block in data["blocks"]:
        if not isinstance(block, dict):
            continue
        component_id, note = block.get("id"), block.get("note")
        key = component_id if isinstance(component_id, str) and component_id in allowed else ""
        prose = clean(note) if isinstance(note, str) else ""
        if key and _repeats_ranking(prose, report.components.get(key, {})):
            prose = ""
        if key or prose:
            placements.append((key, prose))
    report.title = clean(title)[:80]
    report.conclusion, detail = _lead(clean(conclusion))
    if detail:
        placements.insert(0, ("", detail))
    if isinstance(conditions := data.get("conditions"), list):
        report.conditions = [value for line in conditions
                             if isinstance(line, str) and (value := clean(line))]
    if isinstance(review := data.get("condition_review"), str):
        review = clean(review)
        if review and all(review not in part for part in (report.conclusion, *report.conditions, *(n for _, n in placements))):
            placements.append(("", "复核说明：" + review))
    report.layout = placements
    lines = [report.conclusion, "\n".join(report.conditions)]
    # Partial replies normally go straight to text. Carry only the explicitly
    # chosen plan tables, never other budgets or incomplete battle results.
    remaining = _visible_components(report) if partial else {}
    for key, note in placements:
        component = remaining.pop(key, None)
        if component and component["kind"] == "decision_tree":
            lines.append(clean(as_text(component)))
        if component and component.get("plan_group") and component["kind"] == "table" and component.get("rows"):
            lines.append(clean(_plain_table(component)))
        lines.append(note)
    return "\n\n".join(filter(None, lines))


def _component_order(component_id: str, component: dict) -> tuple[int, int, int]:
    if component_id == "finish-change":
        return 0, 0, 0
    if layer := _LAYER_ID.fullmatch(component_id):
        return 1, int(layer[2]), int(layer[1] == "chart")
    if "swallow" in component_id:
        return 3, 0, int(component["kind"] == "chart")
    priorities = {"metrics": 0, "conditions": 4, "formula": 4, "sources": 5}
    return priorities.get(component["kind"], 2), 0, 0


def _primary_tree(report):
    trees = [v for v in report.components.values() if v.get("kind") == "decision_tree"]
    if not trees:
        return None
    for key, _ in report.layout:
        if key in report.components and report.components[key]["kind"] == "decision_tree":
            return report.components[key]["id"]
    selected = {report.components[k].get("plan_group") for k, _ in report.layout if k in report.components}
    matching = [v for v in trees if v.get("plan_group") in selected]
    if len(matching) == 1:
        return matching[0]["id"]
    if any(k and k.startswith("collection-") for k in selected):
        return None
    # A lone policy may belong to a probe whose tables are already in the appendix.
    if len(trees) == 1 and trees[0]["id"] not in _supplemental_plans(report):
        return trees[0]["id"]
    return None


def _supplemental_plans(report):
    """Preserve all tables of chosen plans together, including their follow-up steps."""
    if not report.conclusion:
        return set()
    plans = {k: v for k, v in report.components.items() if v.get("plan_group")}
    selected = {plans[k]["plan_group"] for k, _ in report.layout if k in plans}
    # A single round-specific probe may only be checking a trigger in a
    # different phase. Keep it in details unless the author picked it.
    if not selected and (not report.layout or len({v["plan_group"] for v in plans.values()}) <= 1):
        return {k for k, v in plans.items()
                if v["plan_group"].startswith(("hidden-", "round-progress-", "assault-", "bounty-", "income-by-round-"))}
    return {k for k, v in plans.items() if v["plan_group"] not in selected}


def compose_report(report: Report, question: str, answer: str, charts: Sequence[Chart]) -> tuple[str, str, list[dict]]:
    catalog = {**_visible_components(report), **_chart_components(charts)}
    tree_id = _primary_tree(report)
    chosen = {k for k, _ in report.layout}
    for key in _supplemental_plans(report) & catalog.keys():
        catalog[key] = dict(catalog[key], appendix=True)
    for key, value in list(catalog.items()):
        if value["kind"] == "decision_tree":
            if key == tree_id:
                catalog[key] = dict(value, appendix=False, spotlight=True)
            else:
                del catalog[key]
        elif tree_id and key.startswith("collection-"):
            catalog[key] = dict(value, appendix=True)
    # Multiple fixed-target trials may validate a mechanism with unrelated
    # units or time windows. Keep their evidence available in the appendix.
    timelines = [s for s in catalog.values() if s["kind"] == "chart" and s["chart"].fixed_timeline]
    if len(timelines) > 1 and report.conclusion and chart_preference(question) is not True:
        for section in timelines:
            if section["id"] not in chosen:
                section["appendix"] = True
    for key in chosen:
        # A selected distribution can be the only evidence when the author
        # requested a table without a plot. Keep unselected trials in details.
        if key in catalog and (catalog[key].get("trial_id") == key or catalog[key].get("wait_distribution")):
            catalog[key] = dict(catalog[key], appendix=False)
    appendix = {key: component for key, component in catalog.items()
                if (component.get("appendix") or component["kind"] in _CITATION_KINDS)
                and (not component.get("selection_required") or key in chosen)}
    appendix_notes = {}
    clean = str.strip if report.show_citations else without_citations
    title = clean(report.title)
    if not title and "measured-skill-uptime" in catalog:
        title = "技能开关时间与覆盖率"
    if not title and (measured := catalog.get("measured-observations")):
        labels = [s for s in measured["headers"][1:] if not s.startswith("后者减前者")]
        actors = "、".join(labels)
        title = (actors + "｜" if 0 < len(actors) <= 28 else "") + "固定靶累计伤害"
    title = title or clean(question).replace("\n", " ")[:64] or "数值回复"
    conclusion = clean(report.conclusion)
    conditions = list(report.conditions)
    sections = []
    used = set()
    seen_notes = {conclusion}
    for component_id, note in report.layout:
        note = clean(note)
        if component_id in appendix:
            if note and note not in seen_notes:
                appendix_notes.setdefault(component_id, []).append(note)
                seen_notes.add(note)
            continue
        if component_id in catalog and component_id not in used:
            sections.append(catalog[component_id])
            used.add(component_id)
        if note and note not in seen_notes:
            sections.append({"kind": "paragraph", "text": note})
            seen_notes.add(note)

    if not conclusion:
        first, _, rest = clean(answer).partition("\n")
        if _MODE_LINE.fullmatch(first):
            conditions.append(first)
            answer = rest.strip()
        conclusion, *body = re.split(r"\n\s*\n", clean(answer), maxsplit=1)
        if body:
            sections.append({"kind": "paragraph", "text": body[0]})
        conclusion, detail = _lead(conclusion)
        if detail:
            sections.insert(0, {"kind": "paragraph", "text": detail})

    # A rerun with corrected positions can have identical visible labels but
    # different numbers. Only the explicitly cited runs of that table belong
    # in the report. Keep separate windows, levels, targets and explicit pairs.
    def battle_table(key):
        if key.startswith("battle-targets-"):
            component = catalog[key]
            return (component.get("title"), tuple(component.get("headers", ())), component.get("note"),
                    tuple(row[0] for row in component.get("rows", ()) if row))
        return None

    selected = {identity for key in used if (identity := battle_table(key))}
    sections.extend(catalog[key] for key in sorted(catalog, key=lambda key: _component_order(key, catalog[key]))
                    if key not in used and key not in appendix and not catalog[key].get("selection_required")
                    and (catalog[key].get("preserve_uncovered") or battle_table(key) not in selected))
    for key, component in appendix.items():
        sections.append(component)
        sections.extend({"kind": "paragraph", "text": note, "appendix": True}
                        for note in appendix_notes.get(key, ()))
    if conditions:
        sections.insert(0, {"kind": "conditions", "title": "", "lines": conditions})
    # A single high-value exhibit before the assumptions. Never promote raw
    # diagnostics, unrelated trials or appendix tables into the opening.
    visible = [s for s in sections if not s.get("appendix") and s["kind"] != "conditions"]
    proof = next((s for s in visible if s.get("id") == "working-hit"), None)
    if proof and proof["id"] not in chosen:
        sections.remove(proof)
        sections.insert(int(bool(conditions)), proof)
    totals = next((s for s in visible if s.get("id") == "working-totals"), None)
    if totals and proof and totals["id"] not in chosen:
        sections.remove(totals)
        sections.insert(sections.index(proof) + 1, totals)
    primary = next((s for s in visible if s.get("spotlight")), None)
    chart = next((s for s in visible if s["kind"] == "chart" and
                  s["title"].endswith("｜有效部署与实伤")), None)
    if not primary and not chart:
        primary = next((s for s in visible if s.get("id") == "working-rank"), None)
    if not primary and not chart:
        primary = next((s for s in visible if s.get("id") in chosen and
                        (s["kind"] in ("metrics", "chart") or
                         (s["kind"] == "table" and len(s.get("rows", [])) <= 5))), None)
        if not primary:
            primary = next((s for s in visible if s["kind"] == "chart" and s["chart"].connect_points), None)
    for item in (primary, chart):
        if item and len(sections) > 1:
            sections[sections.index(item)] = dict(item, spotlight=True)
    if tree_id and tree_id in catalog:
        sections = [catalog[tree_id]] + [s for s in sections if s.get("id") != tree_id]
    return title, conclusion, sections


def text_report(report: Report | None, answer: str, *, details=False) -> str:
    """Retain the main measured values even if images cannot be delivered."""
    show_citations = report.show_citations if report is not None else citations_visible()
    if not show_citations:
        answer = without_citations(answer)
    if report is None:
        return answer
    lines = []
    selected = {component_id for component_id, _ in report.layout}
    supplemental = _supplemental_plans(report)
    tree_id = _primary_tree(report)
    for component_id, component in _visible_components(report).items():
        # Local roster tables restyle lines already present in the plain answer.
        if component_id.startswith("local-analysis-"):
            continue
        if component["kind"] == "decision_tree":
            if component_id == tree_id and as_text(component) not in answer:
                lines.insert(0, as_text(component))
            continue
        if tree_id and not details and component_id.startswith("collection-"):
            continue
        detail_only = (component_id in supplemental or component_id == CASE_TABLE_ID or component_id.startswith(("rates-", "battle-shares-"))
                       or ((component_id == "working-lookup_ban_pool" or component_id.startswith("rust-shop-"))
                           and component.get("appendix"))
                       or (component.get("trial_id") == component_id and component_id not in selected)
                       or ((component_id.startswith("shop-wait-") or component_id == "measured-shop-window")
                           and component.get("appendix")
                           and not (component.get("wait_distribution") and component_id in selected)))
        if ((detail_only and not details) or (component.get("selection_required") and component_id not in selected)):
            continue
        if component["kind"] == "metrics":
            lines.append(" · ".join(f"{item['label']} {item['value']}" for item in component["items"]))
        elif component["kind"] == "derivation":
            lines.append(component["title"] + "\n" + "\n".join(
                f"{label}\n{expr}" for label, expr, _ in component["steps"]))
        elif component["kind"] == "lane_map":
            lines.append(component["title"] + "。原站位按行、列列出。" + "、".join(
                f"{u['name']}({u['row']},{u['col']})" for u in component["board"]))
        elif component["kind"] == "table":
            lines.append(_plain_table(component))
        elif component["kind"] == "conditions":
            lines.append(component["title"] + "\n" + "\n".join(component["lines"]))
    if not lines:
        return answer
    tables = "\n\n".join(lines)
    if not show_citations:
        tables = without_citations(tables)
    return answer + "\n\n" + tables


def report_memory_text(answer: str) -> str:
    return text_report(_ACTIVE_REPORT.get(), answer)
