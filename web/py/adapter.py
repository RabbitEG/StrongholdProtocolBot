"""Browser-side dispatch to the same pure numerical functions used by the bot."""
import base64
import importlib
import json
from dataclasses import asdict, is_dataclass

SCAN_TOOLS = {
    "calculate_combat_attribute", "calculate_damage_packet", "calculate_attack_interval",
    "calculate_effect_stacking", "calculate_buff_duration", "calculate_sp_readiness",
    "compare_skill_timing", "simulate_clementia_s3", "evaluate_covenant", "compare_damage_windows",
    "calculate_draw_probability", "compare_secondary_conversion", "evaluate_equipment",
}

MODULES = {
    "scan_scenarios": ("scenario_scan", "run_scenario_scan", "scan"),
    "calculate_combat_attribute": ("combat_rules", "run_combat_rule", "named"),
    "calculate_damage_packet": ("combat_rules", "run_combat_rule", "named"),
    "calculate_attack_interval": ("combat_rules", "run_combat_rule", "named"),
    "calculate_effect_stacking": ("combat_rules", "run_combat_rule", "named"),
    "calculate_buff_duration": ("combat_rules", "run_combat_rule", "named"),
    "calculate_sp_readiness": ("combat_rules", "run_combat_rule", "named"),
    "compare_skill_timing": ("calculator", "run_calculator", "named"),
    "simulate_clementia_s3": ("calculator", "run_calculator", "named"),
    "evaluate_covenant": ("covenants", "evaluate_covenant", "kwargs"),
    "compare_damage_windows": ("damage_windows", "compare_damage_windows", "kwargs"),
    "calculate_draw_probability": ("probability", "calculate_draw_probability", "kwargs"),
    "calculate_swallow_sensitivity": ("swallow_scan", "calculate_swallow_sensitivity", "kwargs"),
    "compare_round15_clementia_bosses": ("round15_bosses", "compare_round15_clementia_bosses", "kwargs"),
    "lookup_round15_bosses": ("round15_bosses", "lookup_round15_bosses", "kwargs"),
    "compare_secondary_conversion": ("conversion_analysis", "compare_secondary_conversion", "kwargs"),
    "evaluate_equipment": ("equipment_rules", "evaluate_equipment", "kwargs"),
    "lookup_ban_pool": ("ban_pool", "lookup_ban_pool", "store_none"),
    "plan_lineup": ("lineup_search", "plan_lineup", "store_none_pos"),
    "plan_pair_lineups": ("pair_lineups", "plan_pair_lineups", "store_none_pos"),
    "plan_roster_coverage": ("roster_coverage", "plan_roster_coverage", "kwargs"),
    "plan_shop_budget": ("shop_budget", "plan_shop_budget", "store_none_pos"),
    "plan_shop_finish": ("shop_finish", "plan_shop_finish", "store_none_pos"),
    "plan_joint_shops": ("joint_shops", "plan_joint_shops", "store_none_pos"),
    "plan_shop_freeze": ("shop_freeze", "plan_shop_freeze", "store_none_pos"),
    "plan_reward_chain": ("reward_chain", "plan_reward_chain", "store_none_pos"),
    "calculate_shop_odds": ("shop_probability", "calculate_shop_odds", "store"),
}
for _mod, _name in {
    "cash_items": "plan_cash_items", "coupon": "plan_coupon",
    "gear_recovery": "plan_gear_recovery", "hammer_rewards": "plan_hammer_rewards",
    "level_route": "plan_level_route", "pair_promotion": "plan_pair_promotion",
    "refresh_income": "plan_refresh_income", "sale_plan": "plan_sale",
    "smith_upgrades": "plan_smith_upgrades", "round_rewards": "lookup_round_rewards",
    "round_budget": "plan_round_budget", "gear_picks": "plan_equipment_picks",
    "roster_coverage": "plan_roster_coverage", "beacon_gift": "plan_beacon_gift",
    "reward_buys": "plan_reward_buys",
}.items():
    MODULES[_name] = (_mod, _name, "kwargs")
for _mod, _name in {"round_hunt":"plan_round_hunt", "collection":"plan_collection"}.items():
    MODULES[_name] = (_mod, _name, "store_none_pos")

class BrowserStore:
    """Use the published pool snapshot without a private reference database."""
    def status(self):
        from stronghold.pool_state import snapshot
        data = snapshot()
        return {"season": data["season"], "sequence": data["sequence"], "patch": data["version"]}
    def roster(self, *args, **kwargs):
        from pathlib import Path
        import stronghold
        path = Path(stronghold.__file__).parent / "data/reference-regulation-i-1.0.1.json"
        from stronghold.pool_state import snapshot
        by_name = {r["names"][0]: r for r in json.loads(path.read_text(encoding="utf-8"))["roster"]}
        # Keep the in-game order used by the bot when joining trait classifications.
        return [by_name[row["name"]] for row in snapshot()["operators"]]

def _has_traits(value):
    if isinstance(value, dict):
        return any(k == "trait_contains" or _has_traits(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_traits(v) for v in value)
    return False

def dispatch(name, args):
    if not isinstance(args, dict):
        raise ValueError("计算参数应为对象")
    if name == "__ban_scan":
        from stronghold.ban_scan import recognize
        bans = recognize(base64.b64decode(args["base64"], validate=True))
        return {"code": bans.code, "han": bans.han, "number": bans.number,
                "core": list(bans.core), "addon": list(bans.addon)}
    if name not in MODULES:
        raise ValueError("该功能需要独立战斗引擎或服务器环境")
    mod, func, mode = MODULES[name]
    f = getattr(importlib.import_module("stronghold." + mod), func)
    if name == "lookup_ban_pool":
        if _has_traits(args.get("query")):
            raise ValueError("该查询需要尚未安装的干员特质资料，不能在网页离线计算。")
        result = f(BrowserStore(), **args)
        if isinstance(result, dict):
            result["网页资料说明"] = "依据公开卡池与特质分类。检索特质原文需连接本机资料库。"
    elif mode == "scan":
        result = f(args, run_tool=dispatch, allowed_tools=SCAN_TOOLS)
    elif mode == "named":
        result = f(name, args)
    elif mode == "store_none_pos":
        result = f(None, **args)
    elif mode == "store_none":
        result = f(store=None, **args)
    elif mode == "store":
        from stronghold.store import KnowledgeStore
        result = f(KnowledgeStore(), **args)
    else:
        result = f(**args)
    if is_dataclass(result):
        result = asdict(result)
    return result

def dispatch_json(name, args_json):
    return json.dumps(dispatch(name, json.loads(args_json)), ensure_ascii=False, allow_nan=False)
