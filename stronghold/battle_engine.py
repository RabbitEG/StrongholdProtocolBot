"""Versioned entry points for the separately installed event simulator."""

import json
import logging
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .battle_workers import resident_battles
from .battle_clock import clock_for, MAX_WINDOW
from .experiment_matrix import MATRIX_SCHEMA, run_matrix
from .local_execution import isolation_available, run_isolated
from .regulation_rules import RULE_REVISION, regulation_mounts
from .simulation_pool import run_simulation_batches
from .skill_selection import LINEUP_SKILLS


ENGINE_COMMIT = "8c3c6696019b86a3c2340ff0382a557762913ea2"
ENGINE_PATCH = "1.0.1"
ADAPTER = Path(__file__).resolve().parent.parent / "tools" / "stronghold_engine.mjs"


def _tool(name, description, properties, required=()):
    return {
        "type": "function", "name": name, "description": description, "strict": False,
        "parameters": {
            "type": "object", "properties": properties, "required": list(required), "additionalProperties": False,
        },
    }


def _array(items):
    return {"type": "array", "items": items}


_TEXT = {"type": "string"}
_INT = {"type": "integer"}
_NUMBER = {"type": "number"}
_BOOL = {"type": "boolean"}
_NAMES = _array(_TEXT)
_BOND_MAP = {"type": "object", "additionalProperties": _INT}
_SELF_TIER = {"type": "integer", "enum": [5, 6], "description": "仅自选外援使用，默认五本，可指定六本。"}
_UNIT = {
    "type": "object", "required": ["name"], "additionalProperties": False,
    "properties": {
        "name": _TEXT, "self_tier": _SELF_TIER, "slot": _TEXT, "elite": _BOOL,
        "row": dict(_INT, minimum=9, maximum=12), "col": dict(_INT, minimum=2, maximum=10),
        "dir": {"enum": ["UP", "RIGHT", "DOWN", "LEFT"], "type": "string"},
        "skill": dict(_INT, minimum=1, maximum=3),
        "module": dict(_TEXT, description="不带模组填 none；省略或 null 按默认。可用目录 ID、名称或唯一类型如 Y、Δ。"),
        "potential": dict(_INT, minimum=1, maximum=6),
        "cultivate": dict(_INT, minimum=0, maximum=3, description="持有练度档位，满练省略或填3。"),
        "items": _NAMES,
    },
}
_PLAN = {
    "type": "object", "required": ["label", "units"], "additionalProperties": False,
    "properties": {
        "label": _TEXT, "units": _array(_UNIT), "focus": _NAMES, "layers": _BOND_MAP, "require_bonds": _BOND_MAP,
        "agility_recipients": dict(_NAMES, description="要求吃到灵巧光环的出战编号或干员全名，自动站位会优先安排相邻格。"),
        "effective_output_s": _NUMBER, "output_windows_s": _array(_array(_NUMBER)), "warmup_s": _NUMBER,
    },
}
_TARGET = {
    "type": "object", "required": ["kind"], "additionalProperties": False,
    "properties": {
        "kind": {"type": "string", "enum": ["round15_profile", "fixed"]}, "boss_ids": _NAMES,
        "state_ids": _NAMES,
        "row": dict(_NUMBER, minimum=9, maximum=12), "col": dict(_NUMBER, minimum=0, maximum=10.49),
        "hp": dict(_INT, minimum=1, maximum=1_000_000_000, description="无限血靶可填上限并检查未提前击杀。"),
        "defense": dict(_NUMBER, minimum=0, maximum=100_000),
        "resistance": dict(_NUMBER, minimum=-100, maximum=100),
        "attack": dict(_NUMBER, minimum=0, maximum=100_000),
        "attack_interval_s": dict(_NUMBER, minimum=0.1, maximum=30),
        "attack_range": _NUMBER, "immunities": _NAMES, "hit_area": _array(_NUMBER),
        "element_resistance": _NUMBER, "element_damage_resistance": _NUMBER,
        "leader_threshold": dict(_BOOL, description="固定靶默认领袖等级，元素条2000。false为普通敌人，元素条1000。也影响对精英或领袖触发的技能和模组。"),
        "hit_limit": dict(_BOOL, description="仅固定训练靶可设置是否应用30万限伤，默认关闭。第15回合始终启用。"),
        "fin_shield_percent": {"type": "integer", "enum": [70, 75], "description": "鳍盾物法减伤，默认按解包表70，仅明确指定时用75作对照。"},
    },
}
CATALOG_TOOL = _tool(
    "lookup_battle_catalog",
    "查询规程 1.0.1 战斗数据。支持干员实名/ID、所有技能/模组/普攻范围，盟约所需人数与成员、装备 ID/合成、"
    "15 回合领袖和固定状态。外援用实名查自选槽，未指定按五本。未指定主C时用 candidates 从本玩法名册筛选。"
    "group_skill_preference 是本群的技能选择，default_skill 是引擎原始配置。"
    "round15=true 时列出六领袖和固定状态 ID。",
    {
        "operators": _NAMES, "self_tier": _SELF_TIER, "bonds": _NAMES, "items": _NAMES, "round15": _BOOL,
        "candidates": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "position": {"type": "string", "enum": ["MELEE", "RANGED"]}, "bond": _TEXT,
                "min_forward_range": _INT, "limit": _INT,
                "offset": dict(_INT, description="按 next_offset 翻页，每页最多12名。"),
                "activation": {"type": "string", "enum": ["MANUAL", "AUTO", "PASSIVE"]},
                "min_sp": _INT, "max_sp": _INT, "elite": _BOOL,
                "include_self": dict(_BOOL, description="含自选干员，按 self_tier 筛选。"),
            },
        },
    },
)
BATTLE_TOOL = _tool(
    "run_battle_experiment",
    "规程 1.0.1 数值实验。L1 默认 round15_profile，六领袖各固定状态分别计算。"
    "L1 理想单目标。L2 用相同 round15_profile 加入波次、召唤和转火，按每侧估计，分别看领袖和全敌人。"
    "默认省略坐标和朝向，不模拟地图或手动部署。固定靶用model=L1、target.kind=fixed，可指定面板和相对距离。"
    "默认领袖轮每战斗秒20帧，1.5倍，40点加时生命，主结果240战斗秒，附180/210/240/270检查点。"
    "只在题设指定时填 time_s（战斗秒）、real_time_s（现实秒）、remaining_lp（加时生命）之一。"
    "其他时长均为战斗秒。effective_output_s、output_windows_s仅限制计伤，warmup_s统计暖机后。"
    "默认精锐、满潜、满练度和默认模组。skill填1–3，群聊按玩家明确指定的编号或全局默认校验。"
    "slot是唯一名称。focus、layers、require_bonds 均填在 plans 的各方案内。"
    "focus是需要归因的出战slot，空缺表示全队。layers指定已激活盟约的层数，"
    "require_bonds仅在题设要求激活时校验人数，未激活时省略。装备提交已合成的成品，进阶装备用对应ID。"
    "compare填方案名对；sweep对所有方案设定同一盟约的2–16个层数，计算差距、过零区间和累计曲线。"
    "不同领袖和阶段始终分开返回。仅当玩家明确要求时启用 aggregation，weights 按目标状态 ID 填权重。"
    "独立实验同轮提交。plans 最多32个模板，matrix.elite_slots对每个模板交叉干员普通和精锐，matrix.layers交叉层数，matrix.equipment单人选装，matrix.allocation按固定库存分给多人。程序按32方案拆分。超过每批96场或9000仿真秒时，自动分批汇总。"
    "从现有穿法调整时在 allocation 加 owners，按 items 顺序列原持有人 slot，再选 max_moves、keep_pct、team_min。"
    "seed为起始种子，trials为连续种子数，连续多种子合并一次提交。"
    "boss_round和lock_layers只放在顶层，与plans、target并列。metric选leader_damage（默认）或所有敌人damage。"
    "检查complete、领袖伤害、方案激活和面板。scope_hits与scope_eligible_hits分别是每场平均命中与满足镜子距离的次数，勿再除以样本数。",
    {
        "matrix": MATRIX_SCHEMA, "plans": {**_array(_PLAN), "minItems": 1, "maxItems": 32}, "target": _TARGET,
        "skill_axis": dict(_NAMES, minItems=2, maxItems=12, description=(
            "同场技能对轴，按[主力slot,辅助slot,...]。逐帧统计主力技能期辅助技能并集、重叠、空窗和实际攻击鼓舞。"
            "另给分来源扣血和炮击锁定。仅持续技能，统计整个战斗时窗，不按伤害筛选窗口裁剪。")),
        "support_range": dict(_BOOL, description="主力在 skill_axis 各辅助的初始攻击范围内。可省略坐标，实际鼓舞另行观测。"),
        "time_s": {**_NUMBER, "minimum": 5, "maximum": MAX_WINDOW, "description": "指定战斗秒，默认省略"},
        "damage_goal": dict(_INT, minimum=1, maximum=10**12, description=(
            "问多久打够、限时成功率或击杀时传剩余血量或伤害目标（点）。逐种子按主目标实际扣血，"
            "分别统计 focus 和全队首次达标战斗秒及成功数。固定状态不能据此断言真实转阶段击杀时间。")),
        "real_time_s": dict(_NUMBER, description="指定倒计时经过的现实秒数"),
        "remaining_lp": dict(_INT, minimum=0, description="倒计时归零时可用的目标生命"),
        "boss_round": dict(_BOOL, description="fixed 默认随领袖阈值，可显式指定非领袖轮30帧2倍"),
        "disable_bonds": dict(_BOOL, description="仅用户明确要求无盟约的假设对照时设 true，禁用全部盟约效果，保留干员技能、特质和装备。不得同时填 layers、require_bonds、sweep 或 agility_recipients。"),
        "record_skill_times": dict(_BOOL, description="按种子记录技能开始、结束时刻和额外到账技力。做开技次数或时序统计时启用。"),
        "wave_side": {"enum":["paired","solo"], "description":"L2 默认双人模板单侧，solo 为单人模板"},
        "add_duration_s": dict(_NUMBER, minimum=0.05, maximum=60, description="L2 杂兵在领袖附近可被攻击的战斗秒数，默认5，情景假设"),
        "seed": {**_INT, "minimum": 1, "maximum": 4_294_967_000},
        "trials": {**_INT, "minimum": 1, "maximum": 128},
        "manual_cooldown_s": {"type": "integer", "enum": [2, 3], "description": "自动操作冷却按规程机制草稿暂取2秒，敏感时另测3秒。"},
        "tocka_respects_cooldown": dict(_BOOL, description="仅作敏感性对照。true 时冻河S2尝试开技也受普通操作冷却限制。默认false，不能当成已确认的实机规则。"),
        "model": {"type": "string", "enum": ["L1", "L2"]},
        "aggregation": _BOOL, "weights": {"type": "object", "additionalProperties": _NUMBER},
        "sample_every_s": _NUMBER, "metric": {"type": "string", "enum": ["damage", "leader_damage"]}, "lock_layers": _BOOL,
        "sweep": {
            "type": "object", "required": ["bond", "values"], "additionalProperties": False,
            "properties": {"bond": _TEXT, "values": {**_array({**_INT, "minimum": 0, "maximum": 999}),
                                                      "minItems": 2, "maxItems": 16}},
        },
        "compare": _array(_NAMES),
    },
    ("plans",),
)
PYTHON_TOOL = _tool(
    "calculate_python",
    "在隔离 Python 中执行纯数值补充计算、概率或参数处理。用 inputs 接收 JSON 条件并将结果写入非空字典 result。"
    "只算已给定或已核实的参数，注明公式与单位。此工具的自定义结果不能替代可信战斗引擎的实测事件。",
    {"code": _TEXT, "inputs": {"type": "object", "additionalProperties": True}},
    ("code",),
)

BATTLE_NAME = BATTLE_TOOL["name"]
CATALOG_NAME = CATALOG_TOOL["name"]
PYTHON_NAME = PYTHON_TOOL["name"]


def normalize_plan_fields(arguments):
    """A single experiment template has only one possible owner for plan fields."""
    target = arguments.get("target")
    if isinstance(target, dict) and target.get("kind") == "fixed" and "boss_round" in target:
        target = dict(target)
        boss = target.pop("boss_round")
        if type(boss) is not bool or ("boss_round" in arguments and arguments["boss_round"] is not boss):
            raise ValueError("回合字段冲突或无效，请在顶层填写布尔值 boss_round。")
        arguments = dict(arguments, target=target, boss_round=boss)
    misplaced = ("focus", "layers", "require_bonds")
    fields = [key for key in misplaced if key in arguments]
    if not fields:
        return arguments
    plans = arguments.get("plans")
    if not isinstance(plans, list) or len(plans) != 1 or not isinstance(plans[0], dict):
        raise ValueError("多个方案时请把 " + "、".join(fields) + " 分别填在 plans 的各方案中。")
    plan = dict(plans[0])
    normalized = dict(arguments, plans=[plan])
    for key in fields:
        value = normalized.pop(key)
        if key in plan and plan[key] != value:
            raise ValueError(f"顶层和 plans[0] 的 {key} 冲突，请只在方案内保留正确值。")
        plan[key] = value
    return normalized


def _actual_plan(plan: dict) -> tuple:
    roster = sorted(
        ({**{key: value for key, value in unit.items() if key != "uid"},
          "credited": unit["uid"] in plan["focus"]} for unit in plan["roster"]),
        key=lambda unit: (unit["row"] is not None, unit["row"] or 0, unit["col"] or 0, unit["chessId"]),
    )
    return roster, plan["layers"], plan.get("effective_output_s"), plan.get("output_windows_s")


def battle_evidence_gap(
    result: dict, *, compare: bool, sweep: bool, require_six: bool, model: str | None = None,
) -> str:
    """One check for both acceptance and actionable feedback on a missing measurement."""
    if not result.get("complete") or not result.get("engine_commit") or len(result.get("times", ())) < 2:
        return "战斗没有完成或缺少有效的时间窗。"
    if model is not None and result.get("model") != model:
        return f"需要 {model} 基准结果。"
    if require_six and len({target.get("boss_id", key) for key, target in result["targets"].items()}) != 6:
        return "需要终极第 15 回合全部六种领袖的实测结果。"
    layer_grid = (result.get("matrix") or {}).get("layers")
    if sweep and (layer_grid or len(set((result.get("sweep") or {}).get("points", ()))) < 2):
        from .battle_scope import observed_scan
        view, problem = observed_scan(result)
        if problem:
            return problem
        if len(set((view.get("sweep") or {}).get("points", ()))) < 2:
            return "需要改变输入并实测至少两个不同的扫描点。"
    plans = {plan["label"]: plan for plan in result["plans"]}
    if not any(
        (point.get("value") or 0) > 0
        or any(row["value"] > 0 for row in point.get("target_values", {}).values())
        or any(fight.get("targets_first_seed") for fight in point.get("fights", ()))
        for plan in plans.values() for point in plan["points"]
    ):
        return "没有可核实的目标受击记录。"
    if not compare:
        return ""
    if sweep and layer_grid:
        # matrix.layers cannot take compare. After validating full coverage,
        # compare different templates at the same levels, never adjacent levels.
        matched = {}
        for plan in plans.values():
            cell = tuple(sorted(plan["layers"].items()))
            previous = matched.setdefault(cell, plan)
            if previous is not plan and _actual_plan(previous) != _actual_plan(plan):
                return ""
    for pair in result.get("comparisons", ()):
        left, right = plans.get(pair.get("left")), plans.get(pair.get("right"))
        if left is None or right is None:
            continue
        if _actual_plan(left) != _actual_plan(right):
            return ""
    return "须在同一次实验中提交可比较的不同方案，只改名称不计。"


def battle_evidence_complete(
    result: dict, *, compare: bool, sweep: bool, require_six: bool, model: str | None = None,
) -> bool:
    return not battle_evidence_gap(result, compare=compare, sweep=sweep, require_six=require_six, model=model)


def missing_battle_skills(
    result: dict, required: Mapping[str, tuple[int, ...]],
) -> dict[str, tuple[int, ...]]:
    """Report requested slots that were not run in their own deployed scenarios."""
    covered: dict[str, set[int]] = {name: set() for name in required}
    if required and result.get("complete") and result.get("engine_commit") == ENGINE_COMMIT:
        for plan in result["plans"]:
            fights = [
                fight for point in plan["points"] if point.get("complete")
                for fight in point["fights"] if fight.get("seed_values") and fight.get("timeline_length", len(fight.get("timeline", ()))) >= 2
            ]
            for name, skills in required.items():
                units = [unit for unit in plan["roster"] if unit["name"] == name]
                configured = {unit["skillIndex"] for unit in units}
                if len(configured) != 1 or None in configured:
                    continue
                number = configured.pop() + 1
                if number in skills and any(
                    _deployed_with_skill(fight, unit["uid"], number) for fight in fights for unit in units
                ):
                    covered[name].add(number)
    return {
        name: missing for name, skills in required.items()
        if (missing := tuple(number for number in skills if number not in covered[name]))
    }


def _deployed_with_skill(fight: dict, slot: str, number: int) -> bool:
    combat = fight["units"].get(slot)
    if not combat or combat.get("first_deploy_s") is None:
        return False
    panel = fight.get("panels_first_seed", {}).get(slot)
    return panel is None or (panel.get("skill") or {}).get("number") == number


def _resolve_default_skills(result):
    """Record the simulator's actual choices after combat, without changing inputs."""
    if not result.get("complete"):
        return result
    for plan in result.get("plans", ()):
        points = plan.get("points", ())
        if not points or not all(p.get("complete") and p.get("fights") for p in points):
            continue
        for unit in plan["roster"]:
            if unit.get("skillIndex") is not None:
                continue
            slot = unit["uid"]
            # Every target and sweep point must show the same deployed skill.
            # A catalog default alone does not prove which skill was in use.
            numbers = [
                ((fight.get("panels_first_seed", {}).get(slot) or {}).get("skill") or {}).get("number")
                if fight.get("units", {}).get(slot, {}).get("first_deploy_s") is not None else None
                for point in points for fight in point["fights"]
            ]
            if all(type(n) is int and 1 <= n <= 3 and n == numbers[0] for n in numbers):
                unit["skillIndex"] = numbers[0] - 1
    return result


@dataclass(frozen=True)
class BattleEngine:
    root: Path
    node: Path
    commit = ENGINE_COMMIT

    @classmethod
    def configured(cls, values: Mapping[str, str] | None = None) -> "BattleEngine | None":
        values = values if values is not None else os.environ
        root_value = values.get("STRONGHOLD_ENGINE_ROOT", "").strip()
        if not root_value:
            return None
        node_value = values.get("STRONGHOLD_ENGINE_NODE", "").strip() or values.get("LUCKYLILLIA_NODE", "").strip()
        root = Path(root_value).expanduser().resolve()
        node = Path(node_value or shutil.which("node") or "/usr/bin/node").expanduser().resolve()
        if not isolation_available() or not node.is_file() or not os.access(node, os.X_OK):
            raise ValueError("战斗引擎需要可执行的 Node.js 及 Bubblewrap")
        if not (root / "server/sim/Battle.js").is_file() or not (root / "package.json").is_file():
            raise ValueError("STRONGHOLD_ENGINE_ROOT 不指向完整的 Stronghold-Protocol 签出")
        git = shutil.which("git")
        if not git:
            raise ValueError("需要 git 核对 Stronghold-Protocol 签出的版本")
        try:
            env = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}
            git_cmd = [git, "-C", str(root)]
            commit = subprocess.check_output(
                [*git_cmd, "rev-parse", "HEAD"], env=env, stderr=subprocess.DEVNULL, timeout=5, text=True,
            ).strip()
            clean = subprocess.run(
                [*git_cmd, "diff", "--quiet", "HEAD", "--", "server", "shared", "data", "package.json"],
                env=env, stderr=subprocess.DEVNULL, timeout=10, check=False,
            ).returncode == 0
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("无法核对 Stronghold-Protocol 的 Git 版本") from exc
        if commit != ENGINE_COMMIT or not clean:
            raise ValueError(f"战斗引擎需要干净的签出 {ENGINE_COMMIT}")
        return cls(root, node)

    def run(
        self, name: str, arguments: dict, *, skill_preferences: Mapping[str, tuple[int, ...]] | None = None,
        player_skills: Mapping[str, tuple[int, ...]] | None = None,
    ) -> dict:
        operation = "lookup" if name == CATALOG_NAME else "experiment"
        if name not in {CATALOG_NAME, BATTLE_NAME}:
            raise ValueError("未知战斗工具")
        payload = {"operation": operation, "input": arguments, "skill_preferences": dict(skill_preferences or {}),
                   "player_skills": player_skills, "lineup_skills": LINEUP_SKILLS}
        if operation == "experiment":
            try:
                payload["clock"] = clock_for(arguments)
            except ValueError as exc:
                return {"error": str(exc), "failure_stage": "preflight", "simulations": 0}
        if operation == "experiment" and "matrix" in arguments:
            try:
                return _resolve_default_skills(run_matrix(self, payload))
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
                return {"error": f"批量实验参数错误，{exc}", "failure_stage": "preflight", "simulations": 0}
        result = self._execute(payload)
        return _resolve_default_skills(result) if operation == "experiment" else result

    def _execute(self, payload: dict, *, resident=None) -> dict:
        if resident is not None:
            try:
                result = resident.run(payload)
            except (ValueError, OSError) as exc:
                logging.getLogger(__name__).warning("Memory simulation retry through isolated batches: %s", exc)
                return self._execute(payload)
        else:
            result = self._cold_execute(payload)
        if "error" not in result:
            result["engine_commit"] = ENGINE_COMMIT
            result["rules_revision"] = RULE_REVISION
        return result

    def _cold_execute(self, payload: dict) -> dict:
        from .research import check_scale, remaining_seconds
        operation = payload["operation"]
        account = operation == "experiment" and not payload.get("_scale_checked")
        remaining = remaining_seconds() if account else None
        # The adapter knows the exact number of states only after validating the
        # lineup. Ask for a plan instead of sampling if even a single batch is too big.
        request = dict(payload, direct_budget_s=remaining) if remaining is not None else payload
        try:
            result = self._invoke(request)
        except ValueError as exc:
            if operation == "lookup" and isinstance(exc.__cause__, subprocess.TimeoutExpired):
                # The isolated process has been killed and reaped. Keep the same
                # limits, payload and cancellation checks for one fresh read.
                logging.getLogger(__name__).warning("Isolated catalog read timed out, retrying once")
                return self._invoke(payload)
            if operation != "experiment" or not _resource_failure(exc):
                raise
            result = self._invoke(dict(payload, batch={"mode": "plan"}))
        if account:
            check_scale(result.get("batch_plan", result).get("simulations"),
                        payload["clock"]["run_s"], payload["input"].get("target"))
        if "batch_plan" in result:
            manifest = result["batch_plan"]
            with resident_battles(self, payload, enabled=len(manifest["ranges"]) >= 2) as workers:
                if workers:
                    try:
                        return workers.run(payload, manifest)
                    except (OSError, ValueError) as exc:
                        logging.getLogger(__name__).warning("Retrying with file-based assembly: %s", exc)
            return self._run_batches(payload, manifest)
        return result

    def _invoke(self, payload: dict, parts: Path | None = None) -> dict:
        mounts = {"/node": self.node, "/adapter.mjs": ADAPTER, "/engine": self.root}
        if parts is not None:
            mounts["/batches"] = parts
        experiment = payload["operation"] == "experiment"
        with regulation_mounts(self.root, boss_round=payload.get("clock", {}).get("boss_round", False)) as overlay:
            return run_isolated(
                ["/node", f"--max-old-space-size={1536 if parts else 352}", "/adapter.mjs"],
                dict(payload, rules_revision=RULE_REVISION), mounts={**mounts, **overlay},
                cpu=75 if experiment else 5, wall=100 if experiment else 12,
                memory=(5 if parts else 3) * 1024**3, output_limit=160_000_000 if parts else 32_000_000,
            )

    def _run_batches(self, payload: dict, manifest: dict) -> dict:
        with tempfile.TemporaryDirectory(prefix="stronghold-battle-") as directory:
            spool = Path(directory)
            groups = run_simulation_batches(_run_battle_part, (
                (self, payload, spool, start, end) for start, end in manifest["ranges"]
            ))
            parts = [part for group in groups for part in group]
            return self._assemble_batches(payload, manifest, spool, parts)

    def _assemble_batches(self, payload, manifest, spool, parts):
        successful = [(start, end) for start, end, error in parts if not error]
        failed = [{"start": start, "end": end, "reason": error} for start, end, error in parts if error]
        progress = {"total": len(parts), "completed": len(successful), "planned_simulations": manifest["simulations"],
                    "completed_simulations": sum(end - start for start, end in successful)}
        if failed:
            progress.update(failed=failed, completed_ranges=successful, axes=manifest["axes"])
            result = {"error": f"分批仿真未完成。{failed[0]['reason']}", "failure_stage": "simulation"}
        else:
            (spool / "index.json").write_text(json.dumps(successful), encoding="utf8")
            try:
                result = self._invoke(dict(payload, batch={"mode": "assemble"}), parts=spool)
            except ValueError as exc:
                result = {"error": str(exc), "failure_stage": "assembly"}
        if "error" in result:
            progress["axes"] = manifest["axes"]
            result["complete"] = False
            result["partial_blocks"] = [
                block for start, _ in successful
                for block in json.loads((spool / f"{start}.json").read_text(encoding="utf8"))["blocks"]
            ]
            result["simulations"] = progress["completed_simulations"]
        result["batch_progress"] = progress
        return result


def _resource_failure(exc: Exception) -> bool:
    return any(fragment in str(exc) for fragment in ("秒，请分批运行", "CPU、内存及输出限制", "输出超过限制"))


def _run_battle_part(job: tuple) -> list[tuple[int, int, str | None]]:
    engine, payload, spool, start, end = job
    try:
        result = engine._invoke(dict(payload, batch={"mode": "sample", "start": start, "end": end}))
    except ValueError as exc:
        if end - start > 1 and _resource_failure(exc):
            middle = (start + end) // 2
            return (_run_battle_part((engine, payload, spool, start, middle)) +
                    _run_battle_part((engine, payload, spool, middle, end)))
        return [(start, end, str(exc))]
    if "error" in result:
        return [(start, end, result["error"])]
    with (spool / f"{start}.json").open("w", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return [(start, end, None)]
