"""Regression checks for battle evidence, report data and isolated numerical tools."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from stronghold.assistant import Assistant, _NAMED_DAMAGE_TARGET, _REQUESTED_LEADER_STATE
from stronghold.battle_engine import BATTLE_NAME, CATALOG_NAME, BattleEngine, battle_evidence_complete
from stronghold.damage_windows import compare_damage_windows
from stronghold.decision_flow import damage_model, requests_ideal_only, requests_leader_average, requires_event_experiment
from stronghold.group_memory import GroupMemory
from stronghold.local_execution import calculate_python, python_available
from stronghold.operator_aliases import OperatorAliases
from stronghold.providers import ModelTurn, ToolCall
from stronghold.report_data import capture_charts
from stronghold.routing import AnalysisProfile, RouteResult, Topic
from stronghold.settings import load_config
from stronghold.skill_selection import player_skill_choices
from stronghold.store import KnowledgeStore


class EvidenceTests(unittest.TestCase):
    def test_only_test_named_leaders_recognizes_explicit_state_scope(self):
        question = "只测胄在生命≥20%的常态、鳍持盾状态，给出伤害前四。"
        self.assertIsNotNone(_NAMED_DAMAGE_TARGET.search(question))
        self.assertIsNotNone(_REQUESTED_LEADER_STATE.search(question))

    def test_player_skill_intent_uses_names_and_never_reads_previous_bot_answers(self):
        aliases = OperatorAliases(("荒芜拉普兰德", "贝洛内", "浊心斯卡蒂", "克莱门莎"))
        self.assertEqual(player_skill_choices("异拉叠奥术，六叙400层能超过贝贝吗？", aliases), {})
        self.assertEqual(player_skill_choices("红蒂带二还是三对克莱门莎好？", aliases), {"浊心斯卡蒂": (2, 3)})
        self.assertEqual(player_skill_choices("荒芜拉普兰德带2件狙击镜", aliases), {})
        self.assertEqual(player_skill_choices("贝带三呢", aliases, previous_question="异拉用S2，贝洛内用S1"),
                         {"荒芜拉普兰德": (2,), "贝洛内": (3,)})
        self.assertEqual(player_skill_choices("那换成S3呢", aliases, previous_question="异拉打胄的伤害"),
                         {"荒芜拉普兰德": (3,)})

    def test_damage_models_distinguish_conditions_from_map_battles(self):
        question = "六叙400时，荒芜拉普兰德多少奥术层可以反超贝洛内的累计伤害？"
        self.assertEqual(damage_model(question), "L1")
        self.assertEqual(damage_model(question + "不考虑实际地图和站位。"), "L1")
        self.assertEqual(damage_model(question + "有效输出时间取1倍、1.5倍、2倍。"), "L2")
        self.assertEqual(damage_model(question + "用地图 #03，按实际站位、敌人路径和部署顺序模拟。"), "L3")
        self.assertEqual(damage_model("录像里贝洛内站得靠前，我想算拉普兰德的技能期 DPS。"), "L1")
        self.assertEqual(damage_model("请按上次那张图的站位重新算累计伤害。"), "L3")
        self.assertFalse(requests_ideal_only(question + "不用实际地图。"))
        self.assertTrue(requests_ideal_only(question + "只看理论输出。"))
        self.assertFalse(requests_leader_average("六领袖逐个算，不取平均"))
        self.assertTrue(requests_leader_average("额外给六领袖等权均值"))

    def test_l2_segment_coverage_accounts_for_overlap_and_target_uptime(self):
        base = {"start_s": 0, "end_s": 20, "dps": 100, "multiplier": 1}
        variable = dict(base, target_uptime=0.5, support_coverage=0.5, support_multiplier=2,
                        equipment_uptime=0.25, equipment_multiplier=3)
        combatants = [{"name": "基准", "windows": [base]}, {"name": "覆盖情景", "windows": [variable]}]
        with self.assertRaisesRegex(ValueError, "重叠比例"):
            compare_damage_windows(40, combatants)
        variable["overlap_coverage"] = 0.125
        row = compare_damage_windows(40, combatants)["comparison"][1]
        self.assertEqual(row["active_seconds"], 10)
        self.assertEqual(row["damage"], 125 * 6 + 375 * 2 + 125 * 3 + 375)
        variable["overlap_coverage"] = 0.3
        with self.assertRaisesRegex(ValueError, "可行范围"):
            compare_damage_windows(40, combatants)

    def test_open_ended_questions_use_battle_evidence(self):
        questions = (
            "荒芜拉普兰德叠奥术的收益有多高？六叙400层时多少奥术能够使其伤害超过贝洛内？",
            "叙拉古转谢还是转维？比较典型终局主C的实际输出收益。",
            "多件精准狙击镜集中给一个主C还是分散配发更好？",
            "克莱门莎优先追精锐还是40层灵巧？",
            "逻各斯 S1 跟 S3，3 奥术200层时比较100秒累计伤害。",
        )
        for question in questions:
            with self.subTest(question=question):
                self.assertTrue(requires_event_experiment(question))
        self.assertFalse(requires_event_experiment("按单次伤害比较重锤和不融冰"))
        self.assertFalse(requires_event_experiment("卡池剩20张，算五抽至少一张的概率"))

    def test_unexecuted_answer_does_not_qualify(self):
        self.assertFalse(battle_evidence_complete(
            {"result": {"left": 800000, "right": 1000000}}, compare=True, sweep=True, require_six=True,
        ))


@unittest.skipUnless(python_available(), "本机没有 Bubblewrap 和 Python 3.11")
class IsolatedPythonTests(unittest.TestCase):
    def test_python_can_compute_without_host_files_network_or_children(self):
        with tempfile.NamedTemporaryFile() as private:
            private.write(b"unused sentinel")
            private.flush()
            outcome = calculate_python({"inputs": {"file": private.name, "n": 6}, "code": """
from math import comb
import os
import socket

def blocked(action):
    try:
        action()
    except OSError:
        return True
    return False

result = {
    'value': comb(inputs['n'], 2),
    'isolated_file': blocked(lambda: open(inputs['file'])),
    'isolated_net': blocked(socket.socket),
    'isolated_proc': blocked(os.fork),
    'empty_env': not (set(os.environ) - {'LC_CTYPE'}),
}
"""})
        self.assertEqual(outcome["result"], {
            "value": 15, "isolated_file": True, "isolated_net": True, "isolated_proc": True, "empty_env": True,
        })

    def test_requires_object_that_can_be_serialized(self):
        self.assertIn("error", calculate_python({"code": "result = {'value': float('inf')}"}))


def fixed_scope_input(col):
    units = [{"name": "蕾缪安", "row": 10, "col": 3, "skill": 3}]
    return {
        "target": {"kind": "fixed", "row": 10, "col": col, "defense": 0, "resistance": 0},
        "time_s": 60, "trials": 2, "seed": 9,
        "plans": [
            {"label": "无装备", "units": units},
            {"label": "普通镜", "units": [dict(units[0], items=["精准狙击镜"])]},
        ],
    }


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未显式配置独立上游引擎")
class UpstreamEngineTests(unittest.IsolatedAsyncioTestCase):
    def test_catalog_resolves_standalone_equipment_by_display_name(self):
        catalog = self.engine.run(CATALOG_NAME, {
            "items": ["汲取者之镰", "天马之耀", "动能轰击弩", "加速维式重锤", "进阶加速维式重锤"],
        })
        self.assertNotIn("error", catalog)
        rows = catalog["items"]
        self.assertEqual([item["id"] for item in rows],
                         ["chess_item_6_10_e_a", "chess_item_6_12_e_a", "chess_item_6_08_e_a",
                          "chess_item_3_09_e_a", "chess_item_3_09_e_b"])

    def test_attribution_focus_preserves_placement_and_same_team_seed_denominators(self):
        units = [{"name": "荒芜拉普兰德", "skill": 2}, {"name": "贝洛内", "skill": 1}, {"name": "斥罪", "skill": 1}]
        args = {
            "target": {"kind": "fixed", "hp": 1_000_000, "row": 10, "col": 7}, "metric": "damage",
            "time_s": 45, "seed": 42, "trials": 2,
            "plans": [{"label": unit["name"], "units": units, "focus": [unit["name"]]} for unit in units],
        }
        result = self.engine.run(BATTLE_NAME, args)
        self.assertNotIn("error", result)
        baseline = result["plans"][0]
        base_fight = baseline["points"][0]["fights"][0]
        self.assertGreater(base_fight["team"]["damage"], 0)
        for plan in result["plans"]:
            fight = plan["points"][0]["fights"][0]
            self.assertEqual(plan["placements"], baseline["placements"])
            self.assertEqual(fight["team_seed_values"], base_fight["team_seed_values"])
            self.assertEqual(fight["units"], base_fight["units"])
            unit = fight["units"][plan["label"]]
            self.assertEqual(fight["seed_values"], unit["seed_values"])
            self.assertAlmostEqual(unit["team_share"], sum(unit["seed_values"]) / sum(fight["team_seed_values"]), places=6)

    @classmethod
    def setUpClass(cls):
        load_config()
        cls.engine = BattleEngine.configured()
        cls.store = KnowledgeStore()

    async def test_detail_history_allows_a_full_turn_then_rereads_by_scene(self):
        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            turn = 0

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(provider, instructions, history, tools, **kwargs):
                provider.turn += 1
                outputs = {msg["call_id"]: json.loads(msg["output"]) for msg in history if "output" in msg}
                query = {"battle_result_id": 1, "target": "fixed", "point_index": 0}

                def read(label, call_id):
                    return ToolCall("read_battle_result", json.dumps(dict(query, plan_label=label)), call_id)

                if provider.turn == 1:
                    inputs = dict(fixed_scope_input(7), trials=12)
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(inputs), "run")], [])
                if provider.turn == 2:
                    return ModelTurn("", [read("无装备", "bare"), read("普通镜", "lens"), read("不存在", "bad")], [])
                if provider.turn == 3:
                    provider.full = outputs["lens"]
                    for key in ("bare", "lens"):
                        self.assertIn("panels_first_seed", outputs[key])
                    self.assertIn("error", outputs["bad"])
                    return ModelTurn("", [ToolCall(CATALOG_NAME, '{"operators":["蕾缪安"]}', "catalog")], [])
                summary = outputs["lens"]
                for key in ("bare", "lens"):
                    self.assertNotIn("panels_first_seed", outputs[key])
                self.assertIn("error", outputs["bad"])
                self.assertEqual(summary["team"], provider.full["team"])
                focus = provider.full["focus"][0]
                self.assertEqual(summary["units"][focus]["team_share"], provider.full["units"][focus]["team_share"])
                self.assertEqual(summary["seed_count"], 12)
                self.assertEqual(summary["read_battle_result"], dict(query, plan_label="普通镜", point_index=0))
                if provider.turn == 4:
                    return ModelTurn("", [ToolCall("read_battle_result", json.dumps(summary["read_battle_result"]), "again")], [])
                self.assertEqual(provider.turn, 5)
                self.assertEqual(outputs["again"], provider.full)
                return ModelTurn("靶场实测已完成。", [], [])

        provider = Provider()
        assistant = Assistant(provider, self.store, router=Router(), battle_engine=self.engine, require_numeric_workflow=True)
        answer = await assistant.answer("蕾缪安带精准狙击镜还是空装备，打固定靶哪个60秒累计伤害高？只看理想输出。", "irrelevant", "tester")
        self.assertIn("靶场实测", answer)
        self.assertEqual(provider.turn, 5)

    async def test_repeated_detail_only_rounds_finish_with_existing_battle_results(self):
        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            turn = 0

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(provider, instructions, history, tools, **kwargs):
                provider.turn += 1
                if provider.turn == 1:
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(fixed_scope_input(7)), "run")], [])
                if provider.turn <= 5:
                    args = {"battle_result_id": 1, "plan_label": "普通镜", "target": "fixed"}
                    return ModelTurn("", [ToolCall("read_battle_result", json.dumps(args), str(provider.turn))], [])
                self.assertEqual(provider.turn, 6)
                self.assertEqual(tools, [])
                self.assertIn("使用已有实测", instructions)
                return ModelTurn("按实测，正常打到三格外时，带镜的 60 秒固定靶伤害更高。", [], [])

        provider = Provider()
        assistant = Assistant(provider, self.store, router=Router(), battle_engine=self.engine, require_numeric_workflow=True)
        answer = await assistant.answer("蕾缪安能稳定打三格外，带精准狙击镜还是空装备，打固定靶哪个60秒累计伤害高？只看理想输出。",
                                        "irrelevant", "tester")
        self.assertIn("固定靶伤害更高", answer)
        self.assertEqual(provider.turn, 6)

    async def test_unmet_distance_cannot_count_as_a_completed_battle(self):
        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False
            turn = 0

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(provider, instructions, history, tools, **kwargs):
                provider.turn += 1
                if provider.turn > 1:
                    previous = json.loads(history[-1]["output"])
                    self.assertEqual(previous["failure_stage"], "condition_validation")
                    self.assertEqual(previous["distance_mismatches"][0]["distance"], 3.0)
                    self.assertNotIn("battle_result_id", previous)
                if tools:
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(fixed_scope_input(6)), str(provider.turn))], [])
                return ModelTurn("我无法在现有站位提供有效的三格外对照。", [], [])

        provider = Provider()
        assistant = Assistant(provider, self.store, router=Router(), battle_engine=self.engine, require_numeric_workflow=True)
        answer = await assistant.answer("蕾缪安能稳定打三格外，带精准狙击镜还是空装备，打固定靶哪个60秒累计伤害高？只看理想输出。",
                                        "irrelevant", "tester")
        self.assertIn("尚无 3 格外的有效对照", answer)
        self.assertEqual(provider.turn, 4)

    def test_input_enforces_gear_and_actual_activation(self):
        args = fixed_scope_input(6)
        args["plans"][1]["units"][0]["items"] *= 2
        self.assertIn("自动合成", self.engine.run(BATTLE_NAME, args)["error"])
        args = fixed_scope_input(6)
        args["plans"][0]["require_bonds"] = {"叙拉古": 6}
        self.assertIn("实际 0 人", self.engine.run(BATTLE_NAME, args)["error"])

    def test_default_fixed_leaders_and_opt_in_weights(self):
        args = {"time_s": 12, "trials": 1, "plans": [{"label": "徒手", "units": [{"name": "贝洛内", "skill": 3}]}]}
        result = self.engine.run(BATTLE_NAME, args)
        self.assertTrue(result.get("complete"), result.get("error") or result.get("warnings"))
        self.assertEqual((result["model"], result["target_kind"]), ("L1", "round15_profile"))
        self.assertEqual(len({row["boss_id"] for row in result["targets"].values()}), 6)
        self.assertEqual(len(result["targets"]), 15)
        self.assertNotIn("aggregation", result)
        point = result["plans"][0]["points"][0]
        self.assertNotIn("value", point)
        self.assertTrue(all(fight["units"]["贝洛内"]["attempts"] > 0 for fight in point["fights"]))
        fin_base = result["targets"]["boss_16:base"]
        fin_shield = result["targets"]["boss_16:shield"]
        self.assertEqual(fin_base["stats"]["def"], 600)
        self.assertEqual(fin_shield["mechanics"]["phys_arts"], 0.25)
        self.assertIn("frozen", fin_base["immunities"])
        subset = dict(args, target={"kind": "round15_profile", "boss_ids": ["铳"]}, aggregation=True,
                      weights={"boss_9:base": 1, "boss_9:protected": 3})
        weighted = self.engine.run(BATTLE_NAME, subset)
        row = weighted["plans"][0]["points"][0]
        self.assertEqual(weighted["aggregation"]["weights"], {"boss_9:base": 0.25, "boss_9:protected": 0.75})
        self.assertAlmostEqual(row["value"], sum(weighted["aggregation"]["weights"][key] * by_state["value"]
                                                for key, by_state in row["target_values"].items()), places=3)

    def test_l2_exposure_uses_real_timeline_and_l1_rejects_it(self):
        args = {"time_s": 30, "sample_every_s": 5, "trials": 1, "target": {"kind": "fixed"},
                "plans": [{"label": "连续", "units": [{"name": "贝洛内", "skill": 3}], "warmup_s": 5}]}
        args["plans"].append(dict(args["plans"][0], label="截在15秒", effective_output_s=15))
        self.assertIn("L2", self.engine.run(BATTLE_NAME, args)["error"])
        result = self.engine.run(BATTLE_NAME, dict(args, model="L2"))
        full, shorter = (plan["points"][0] for plan in result["plans"])
        self.assertGreater(full["value"], shorter["value"])
        self.assertEqual(shorter["value"], full["timeline"][result["times"].index(15)])
        self.assertEqual(shorter["timeline"][-1], shorter["value"])
        self.assertGreater(full["fights"][0]["units"]["贝洛内"]["warmed_dps"], 0)

    def test_theoretical_wrong_facing_does_not_validate_zero_damage(self):
        args = {
            "time_s": 8, "trials": 1, "target": {"kind": "fixed", "row": 10, "col": 9},
            "plans": [{"label": "站反", "units": [{"name": "贝洛内", "row": 10, "col": 2, "dir": "LEFT"}]}],
        }
        result = self.engine.run(BATTLE_NAME, args)
        self.assertFalse(result["complete"])
        self.assertIn("未观察到命中", result["warnings"][0])
        self.assertFalse(battle_evidence_complete(result, compare=False, sweep=False, require_six=False, model="L1"))

    def test_l3_runs_map_and_deploys_at_the_requested_time(self):
        args = {"model": "L3", "time_s": 30, "trials": 1,
                "target": {"kind": "round15", "boss_ids": ["胄"], "stage": "act3autochess_m03"},
                "plans": [{"label": "七秒部署", "units": [
                    {"name": "荒芜拉普兰德", "row": 5, "col": 6, "dir": "RIGHT", "skill": 3, "deploy_s": 7},
                ]}]}
        self.assertIn("round15_profile", self.engine.run(BATTLE_NAME, dict(args, model="L1"))["error"])
        result = self.engine.run(BATTLE_NAME, args)
        self.assertNotIn("error", result)
        self.assertEqual((result["target_kind"], result["stage"]), ("round15", args["target"]["stage"]))
        fight, = result["plans"][0]["points"][0]["fights"]
        self.assertAlmostEqual(fight["units"]["荒芜拉普兰德"]["first_deploy_s"], 7, delta=1 / 30)

    def test_group_preference_uses_resolved_engine_id_and_preserves_explicit_skill(self):
        preferences = {"贝洛内": (1, 3)}
        catalog = self.engine.run(CATALOG_NAME, {"operators": ["贝洛内"]}, skill_preferences=preferences)
        elite = next(row for row in catalog["operators"] if row["elite"])
        self.assertEqual(elite["group_skill_preference"], {"default": 1, "alternatives": [3]})
        unit = {"name": elite["id"], "row": 10, "col": 3}
        args = {
            "target": {"kind": "fixed", "row": 10, "col": 4}, "time_s": 25,
            "plans": [
                {"label": "本群默认", "units": [unit]},
                {"label": "显式技能", "units": [dict(unit, skill=3)]},
            ],
        }
        result = self.engine.run(BATTLE_NAME, args, skill_preferences=preferences)
        self.assertNotIn("error", result)
        self.assertEqual([plan["roster"][0]["skillIndex"] + 1 for plan in result["plans"]], [1, 3])

    def test_chat_group_skill_ignores_model_override_and_honors_user_skill(self):
        preferences = {"荒芜拉普兰德": (2,)}
        catalog = self.engine.run(CATALOG_NAME, {"operators": ["荒芜拉普兰德"]})
        elite = next(row for row in catalog["operators"] if row["elite"])
        args = {
            "target": {"kind": "fixed", "row": 10, "col": 7},
            "time_s": 15, "trials": 1,
            "plans": [{"label": "跟前次用 S3", "units": [{"name": elite["id"], "skill": 3}]}],
        }
        for message_skills, skill in (({}, 2), ({"荒芜拉普兰德": (3,)}, 3)):
            result = self.engine.run(BATTLE_NAME, args, skill_preferences=preferences, player_skills=message_skills)
            self.assertNotIn("error", result)
            plan = result["plans"][0]
            self.assertEqual(plan["roster"][0]["skillIndex"] + 1, skill)
            panel = plan["points"][0]["fights"][0]["panels_first_seed"]["荒芜拉普兰德"]
            self.assertEqual(panel["skill"]["number"], skill)
            self.assertIn(f"S{skill}", plan["label"])

    async def test_group_answer_does_not_inherit_a_skill_from_the_old_bot_reply(self):
        args = {
            "target": {"kind": "fixed", "hp": 1_000_000, "row": 10, "col": 7},
            "time_s": 25, "trials": 1, "metric": "damage",
            "plans": [{"label": "历史方案", "units": [{"name": "异拉", "skill": 3}]}],
        }

        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, None)

        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self):
                self.skill = None

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(self, instructions, history, tools, **kwargs):
                last = history[-1]
                if last.get("call_id") == "battle":
                    result = json.loads(last["output"])
                    self.skill = result["plans"][0]["roster"][0]["skillIndex"] + 1
                    return ModelTurn(f"荒芜拉普兰德 S{self.skill}，已实算固定靶累计伤害。", [], [])
                if any(tool["name"] == BATTLE_NAME for tool in tools):
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(args), "battle")], [])
                return ModelTurn("", [ToolCall(CATALOG_NAME, '{"operators":["荒芜拉普兰德"]}', "catalog")], [])

        with tempfile.TemporaryDirectory() as directory:
            memory = GroupMemory(Path(directory) / "group.sqlite3")
            memory.save_skill_preference("group", "荒芜拉普兰德", (2,))
            context = memory.context_number("group")
            memory.add_exchange("group", context, "tester", Topic.STRONGHOLD.value,
                                "异拉打固定靶怎么样？", "上一轮模型给她用了 S3。")
            provider = Provider()
            assistant = Assistant(provider, self.store, public_search=False, router=Router(), battle_engine=self.engine,
                                  require_numeric_workflow=True, group_memory=memory)
            reply = await assistant.answer("那算异拉打固定靶的25秒累计伤害，只看理想输出。", "group", "tester")
        self.assertEqual(provider.skill, 2)
        self.assertIn("S2", reply)

    async def test_group_skill_comparison_requires_all_selected_skills_to_be_run(self):
        name = "荒芜拉普兰德"
        args = {
            "target": {"kind": "fixed", "hp": 1_000_000, "row": 10, "col": 7},
            "time_s": 45, "trials": 1, "metric": "damage",
            "plans": [{"label": f"S{slot}", "units": [{"name": "异拉", "skill": slot}]}
                      for slot in (1, 2, 3)],
        }

        class Router:
            skill_intent_enabled = True

            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, None)

            async def classify_skills(self, *args, **kwargs):
                return {name: (1, 2, 3)}

        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self, test, resubmit):
                self.test = test
                self.resubmit = resubmit
                self.calls = 0

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(self, instructions, history, tools, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    self.test.assertIn("需分别实测的技能", history[-1]["content"])
                    self.test.assertIn(BATTLE_NAME, {tool["name"] for tool in tools})
                    partial = dict(args, plans=args["plans"][:2])
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(partial), "two_slots")], [])
                if self.calls == 2 or not self.resubmit:
                    measured = json.loads(history[-1]["output"])
                    self.test.assertEqual(measured["skills_missing_for_comparison"], {name: [3]})
                    return ModelTurn("过早的选技结论", [], [])
                if self.calls == 3:
                    self.test.assertIn("补齐", instructions)
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(args), "all_slots")], [])
                measured = json.loads(history[-1]["output"])
                self.test.assertNotIn("skills_missing_for_comparison", measured)
                self.test.assertEqual([plan["roster"][0]["skillIndex"] + 1 for plan in measured["plans"]], [1, 2, 3])
                amounts = [plan["points"][0]["value"] for plan in measured["plans"]]
                return ModelTurn(f"已实测 S1、S2、S3，固定靶累计伤害分别为 {amounts}。", [], [])

        for resubmit in (True, False):
            with self.subTest(resubmit=resubmit):
                provider = Provider(self, resubmit)
                assistant = Assistant(provider, self.store, public_search=False, router=Router(), battle_engine=self.engine,
                                      require_numeric_workflow=True)
                reply = await assistant.answer("异拉 S1/S2/S3 分别打固定靶，测45秒累计伤害，只看理想输出。", "group", "tester")
                self.assertNotIn("过早的选技结论", reply)
                if resubmit:
                    self.assertIn("已实测 S1、S2、S3", reply)
                else:
                    self.assertIn(f"同条件对照还缺 {name} S3", reply)

    def test_scope_exact_boundary_and_repeatable_hit_timeline(self):
        inside = self.engine.run(BATTLE_NAME, fixed_scope_input(6))
        outside = self.engine.run(BATTLE_NAME, fixed_scope_input(7))
        self.assertTrue(inside["complete"], inside)
        self.assertTrue(outside["complete"], outside)
        a, b = [p["points"][0] for p in inside["plans"]]
        self.assertGreater(a["value"], 0)
        self.assertEqual(a["value"], b["value"])
        self.assertGreater(b["fights"][0]["scope_boundary_corrections"], 0)
        self.assertGreater(outside["plans"][1]["points"][0]["value"], outside["plans"][0]["points"][0]["value"])
        self.assertEqual(outside, self.engine.run(BATTLE_NAME, fixed_scope_input(7)))
        rules = fixed_scope_input(6)
        rules["plans"][1]["units"][0]["items"] = ["chess_item_3_02_e_b"]
        golden = self.engine.run(BATTLE_NAME, rules)
        self.assertEqual(golden["plans"][1]["points"][0]["value"], a["value"])

    async def test_assistant_reads_catalog_runs_experiment_and_plots(self):
        class Router:
            async def route(self, *args, **kwargs):
                return RouteResult(Topic.STRONGHOLD, AnalysisProfile.DECISION)

        class Provider:
            supports_web_search = False
            requires_tool_reasoning_replay = False

            def __init__(self, test):
                self.test = test
                self.calls = 0

            def tool_result(self, call_id, output):
                return {"call_id": call_id, "output": output}

            async def request(self, instructions, history, tools, **kwargs):
                self.calls += 1
                names = {tool["name"] for tool in tools}
                if self.calls == 1:
                    self.test.assertIn(CATALOG_NAME, names)
                    return ModelTurn("", [ToolCall(CATALOG_NAME, '{"operators":["蕾缪安"]}', "catalog")], [])
                if self.calls == 2:
                    self.test.assertIn(BATTLE_NAME, names)
                    self.test.assertIn("蕾缪安", json.loads(history[-1]["output"])["operators"][0]["name"])
                    return ModelTurn("", [ToolCall(BATTLE_NAME, json.dumps(fixed_scope_input(7)), "battle")], [])
                if self.calls == 4:
                    self.test.assertIn("L1 已完成。现在检查最可能改变结论的未定条件", instructions)
                    trial = dict(fixed_scope_input(7), model="L2")
                    far = trial["plans"][1]
                    near = {"label": "狙击镜刚好3格", "units": [dict(far["units"][0], col=4)]}
                    trial["plans"] = [far, near]
                    return ModelTurn("", [
                        ToolCall(BATTLE_NAME, json.dumps(dict(trial, model="L3")), "unrequested_map"),
                        ToolCall(BATTLE_NAME, json.dumps(trial), "sensitivity"),
                    ], [])
                measured = json.loads(history[-1]["output"])
                self.test.assertTrue(measured["complete"])
                if self.calls == 5:
                    rejected = json.loads(history[-2]["output"])
                    self.test.assertIn("主要输出模型为 L1", rejected["error"])
                    self.test.assertEqual(measured["model"], "L2")
                    far, near = measured["plans"]
                    self.test.assertGreater(far["points"][0]["value"], near["points"][0]["value"])
                    return ModelTurn("对照实扣显示，目标离开狙击镜门槛后伤害上升。", [], [])
                self.test.assertEqual(self.calls, 3)
                self.test.assertEqual(measured["model"], "L1")
                damage = measured["plans"][1]["points"][0]["value"]
                return ModelTurn(f"60 秒靶场对照，装镜实扣 {damage:g} 点生命。", [], [])

        provider = Provider(self)
        assistant = Assistant(provider, self.store, router=Router(), battle_engine=self.engine, require_numeric_workflow=True)
        with capture_charts() as charts:
            answer = await assistant.answer("蕾缪安带精准狙击镜还是空装备，打固定靶哪个60秒累计伤害高？", "irrelevant", "tester")
        self.assertIn("实扣", answer)
        self.assertEqual(provider.calls, 5)
        self.assertEqual(len(charts), 2)
        self.assertTrue(charts[1].title.startswith("L2 条件对照"))
        self.assertTrue(charts[0].connect_points)
