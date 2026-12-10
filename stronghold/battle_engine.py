"""Versioned entry points for the separately installed event simulator."""

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .local_execution import isolation_available, run_isolated
from .simulation_pool import run_simulation_batches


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
_UNIT = {
    "type": "object", "required": ["name"], "additionalProperties": False,
    "properties": {
        "name": _TEXT, "slot": _TEXT, "row": _INT, "col": _INT, "elite": _BOOL,
        "dir": {"enum": ["UP", "RIGHT", "DOWN", "LEFT"], "type": "string"}, "skill": _INT,
        "module": _TEXT, "potential": _INT, "cultivate": _INT, "items": _NAMES, "deploy_s": _NUMBER,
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
        "kind": {"type": "string", "enum": ["round15_profile", "round15", "fixed"]}, "boss_ids": _NAMES,
        "state_ids": _NAMES,
        "stage": _TEXT, "team_size": _INT, "row": _NUMBER, "col": _NUMBER, "hp": _INT,
        "defense": _NUMBER, "resistance": _NUMBER, "attack": _NUMBER, "attack_interval_s": _NUMBER,
        "attack_range": _NUMBER, "immunities": _NAMES, "hit_area": _array(_NUMBER),
        "element_resistance": _NUMBER, "element_damage_resistance": _NUMBER, "leader_threshold": _BOOL,
    },
}
CATALOG_TOOL = _tool(
    "lookup_battle_catalog",
    "查询规程 1.0.1 战斗数据。支持干员实名/ID、所有技能/模组/普攻范围，盟约所需人数与成员、装备 ID/合成、"
    "15 回合领袖和地图。未指定主C时用 candidates 从本玩法名册筛选。"
    "group_skill_preference 是本群的技能选择，default_skill 是引擎原始配置。"
    "round15=true 时列出六领袖和固定状态 ID。stage 用于 L3，列出所选地图的可部署格。",
    {
        "operators": _NAMES, "bonds": _NAMES, "items": _NAMES, "round15": _BOOL, "stage": _TEXT,
        "candidates": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "position": {"type": "string", "enum": ["MELEE", "RANGED"]}, "bond": _TEXT,
                "min_forward_range": _INT, "limit": _INT,
            },
        },
    },
)
BATTLE_TOOL = _tool(
    "run_battle_experiment",
    "规程 1.0.1 数值实验。L1 默认 round15_profile，六领袖各固定状态分别计算。"
    "L1/L2 省略站位时按各自射程自动找训练格；fixed 可提交题设面板，手填训练场站位行9–12、列2–10。"
    "L2 可按方案提交有效输出时长、分段取伤窗口、暖机时间。L3 仅适用于实际地图和波次，须提交行2–5、列2–10和朝向。"
    "默认精锐、满潜、满练度和默认模组。skill填1–3，群聊按玩家明确指定的编号或本群默认校验。"
    "slot是唯一名称；focus是需要归因的出战slot，空缺表示全队。layers指定已激活盟约的层数，"
    "require_bonds强制校验实际成员数。装备提交已合成的成品，精锐装备用ID。"
    "compare填方案名对；sweep对所有方案设定同一盟约的2–16个层数，计算差距、过零区间和累计曲线。"
    "不同领袖和阶段始终分开返回。仅当玩家明确要求时启用 aggregation，weights 按目标状态 ID 填权重。"
    "同组共用目标条件及种子，最多32个方案。超过每批192场或18000仿真秒时，程序自动分批、汇总后返回。"
    "可先做2–4个种子小样本。metric选leader_damage（默认）或所有敌人damage。"
    "检查complete、领袖伤害、方案激活和面板，确认选定指标与题意一致。",
    {
        "plans": {**_array(_PLAN), "minItems": 1, "maxItems": 32}, "target": _TARGET,
        "time_s": {**_NUMBER, "minimum": 5, "maximum": 180},
        "seed": {**_INT, "minimum": 1, "maximum": 4_294_967_000},
        "trials": {**_INT, "minimum": 1, "maximum": 128},
        "model": {"type": "string", "enum": ["L1", "L2", "L3"]},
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


def _actual_plan(plan: dict) -> tuple:
    roster = sorted(
        ({**{key: value for key, value in unit.items() if key != "uid"},
          "credited": unit["uid"] in plan["focus"]} for unit in plan["roster"]),
        key=lambda unit: (unit["row"] is not None, unit["row"] or 0, unit["col"] or 0, unit["chessId"]),
    )
    return roster, plan["layers"], plan.get("effective_output_s"), plan.get("output_windows_s")


def battle_evidence_complete(
    result: dict, *, compare: bool, sweep: bool, require_six: bool, model: str | None = None,
) -> bool:
    """Accept only performed, comparable scenarios with the requested axes."""
    if not result.get("complete") or not result.get("engine_commit") or len(result.get("times", ())) < 2:
        return False
    if model is not None and result.get("model") != model:
        return False
    if require_six and len({target.get("boss_id", key) for key, target in result["targets"].items()}) != 6:
        return False
    if sweep and not result.get("sweep"):
        return False
    plans = {plan["label"]: plan for plan in result["plans"]}
    if not any(
        (point.get("value") or 0) > 0
        or any(row["value"] > 0 for row in point.get("target_values", {}).values())
        or any(fight.get("targets_first_seed") for fight in point.get("fights", ()))
        for plan in plans.values() for point in plan["points"]
    ):
        return False
    if not compare:
        return bool(plans)
    for pair in result["comparisons"]:
        left, right = plans[pair["left"]], plans[pair["right"]]
        if _actual_plan(left) != _actual_plan(right):
            return True
    return False


def missing_battle_skills(
    result: dict, required: Mapping[str, tuple[int, ...]],
) -> dict[str, tuple[int, ...]]:
    """Report requested slots that were not run in their own deployed scenarios."""
    covered: dict[str, set[int]] = {name: set() for name in required}
    if required and result.get("complete") and result.get("engine_commit") == ENGINE_COMMIT:
        for plan in result["plans"]:
            fights = [
                fight for point in plan["points"] if point.get("complete")
                for fight in point["fights"] if fight.get("seed_values") and len(fight.get("timeline", ())) >= 2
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
                   "player_skills": player_skills}
        try:
            result = self._invoke(payload)
        except ValueError as exc:
            if operation != "experiment" or not _resource_failure(exc):
                raise
            result = self._invoke(dict(payload, batch={"mode": "plan"}))
        if "batch_plan" in result:
            result = self._run_batches(payload, result["batch_plan"])
        if "error" not in result:
            result["engine_commit"] = ENGINE_COMMIT
        return result

    def _invoke(self, payload: dict, parts: Path | None = None) -> dict:
        mounts = {"/node": self.node, "/adapter.mjs": ADAPTER, "/engine": self.root}
        if parts is not None:
            mounts["/batches"] = parts
        experiment = payload["operation"] == "experiment"
        return run_isolated(
            ["/node", f"--max-old-space-size={1536 if parts else 352}", "/adapter.mjs"], payload,
            mounts=mounts, cpu=75 if experiment else 5, wall=100 if experiment else 12,
            memory=(5 if parts else 3) * 1024**3, output_limit=160_000_000 if parts else 32_000_000,
        )

    def _run_batches(self, payload: dict, manifest: dict) -> dict:
        with tempfile.TemporaryDirectory(prefix="stronghold-battle-") as directory:
            spool = Path(directory)
            groups = run_simulation_batches(_run_battle_part, (
                (self, payload, spool, start, end) for start, end in manifest["ranges"]
            ))
            parts = [part for group in groups for part in group]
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
