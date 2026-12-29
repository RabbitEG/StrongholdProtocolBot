"""Subprocess entry point for local, model-free web calculations."""
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stronghold.assistant import CLI_TOOLS, ROUND_TOOLS, run_local_tool
from stronghold.battle_engine import BattleEngine, BATTLE_NAME, CATALOG_NAME
from stronghold import peer_tools
from stronghold.operator_book import lookup as operator_lookup
from stronghold.operator_index import PATH as OPERATORS
from stronghold.operator_aliases import BUILTIN_ALIASES
from stronghold.store import KnowledgeStore
from stronghold.local_execution import python_available

TOOLS = {item["name"] for item in CLI_TOOLS}
TOOLS.update({"search_local", "lookup_cn_operator"})
ENGINE_TOOLS = set(ROUND_TOOLS) | {BATTLE_NAME, CATALOG_NAME}
KNOWLEDGE_TOOLS = {
    "lookup_ban_pool", "calculate_skill_stacks", "plan_layer_deadline",
    "plan_lineup", "plan_pair_lineups", "plan_collection", "plan_round_hunt",
    "plan_shop_budget", "plan_shop_finish", "plan_joint_shops", "plan_shop_freeze",
    "plan_reward_chain", "calculate_shop_odds", "search_local",
}


def data_status(root=ROOT):
    """Inspect data read-only. A file with an invalid schema does not count."""
    def tables(path, names, populated):
        if not path.is_file():
            return False
        try:
            with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
                found = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not names <= found:
                    return False
                return all(db.execute(f'SELECT 1 FROM "{name}" LIMIT 1').fetchone() is not None
                           for name in populated)
        except sqlite3.Error:
            return False
    knowledge = tables(root / "data/knowledge.sqlite3",
                       {"metadata", "sources", "passages", "passage_search", "roster_entries"},
                       {"metadata", "sources", "passages", "roster_entries"})
    operators = tables(root / "data/operators.sqlite3",
                       {"operators", "snapshot", "forms", "skills", "modules", "attack_ranges"},
                       {"operators", "snapshot", "forms"})
    if knowledge:
        try:
            status = KnowledgeStore(root / "data/knowledge.sqlite3").status()
            knowledge = status.get("patch") == "1.0.1" and status.get("sequence") == "Ⅰ"
        except (sqlite3.Error, ValueError, KeyError, TypeError):
            knowledge = False
    return {"knowledge": knowledge, "operators": operators}


def capabilities(engine=False, *, data=None, sandbox=False):
    state = data if data is not None else data_status()
    unavailable = {}
    for name in sorted(TOOLS):
        missing = []
        if name == "calculate_python":
            if not sandbox:
                missing.append("需由本机服务使用 --sandbox 显式启用隔离计算")
            elif sys.platform != "linux" or not python_available():
                missing.append("当前系统没有可用的隔离 Python")
        if name in ENGINE_TOOLS and not engine:
            missing.append("需配置本机战斗引擎")
        # The existing dispatcher validates the data patch for these tools too.
        if (name in KNOWLEDGE_TOOLS or name in ENGINE_TOOLS or name in peer_tools.TOOLS) and not state["knowledge"]:
            missing.append("需建立规程序列Ⅰ 1.0.1 本地资料库")
        if name == "lookup_cn_operator" and not state["operators"]:
            missing.append("需建立本地干员目录")
        if name in peer_tools.TOOLS and not peer_tools.available(name):
            missing.append("需安装独立计算器")
        if missing:
            unavailable[name] = "；".join(missing)
    return {"tools": sorted(TOOLS - unavailable.keys()), "unavailable": unavailable,
            **state, "engine": engine, "sandbox": sandbox and "calculate_python" not in unavailable}


def available_tools(engine=False, *, data=None):
    return capabilities(engine, data=data)["tools"]


def run(name, args, *, sandbox=False):
    if name not in TOOLS or not isinstance(args, dict):
        raise ValueError("不支持的计算工具")
    if name == "calculate_python" and (not sandbox or sys.platform != "linux" or not python_available()):
        raise ValueError("未启用可用的隔离 Python")
    if name == "search_local":
        if set(args) - {"query", "limit"} or not isinstance(args.get("query"), str):
            raise ValueError("请填写查询内容")
        limit = args.get("limit", 5)
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("结果数量应为 1 到 20")
        return {"matches": KnowledgeStore(ROOT / "data/knowledge.sqlite3").search(args["query"][:250], limit)}
    if name == "lookup_cn_operator":
        allowed = {"name", "elite", "level", "trust", "potential", "skill", "rank", "module", "module_level"}
        if set(args) - allowed or not isinstance(args.get("name"), str):
            raise ValueError("请填写干员名称")
        return operator_lookup(OPERATORS, BUILTIN_ALIASES, **args)
    engine = None
    if name in ENGINE_TOOLS and os.environ.get("STRONGHOLD_ENGINE_ROOT"):
        engine = BattleEngine.configured()
    return run_local_tool(name, args, store=KnowledgeStore(ROOT / "data/knowledge.sqlite3"), battle_engine=engine)


if __name__ == "__main__":
    try:
        payload = json.load(sys.stdin)
        result = run(payload["name"], payload.get("args", {}),
                     sandbox=os.environ.get("STRONGHOLD_WEB_SANDBOX") == "1")
        print(json.dumps({"result": result}, ensure_ascii=False, allow_nan=False))
    except (ValueError, TypeError, KeyError) as error:
        print(json.dumps({"error": str(error)[:300]}, ensure_ascii=False))
