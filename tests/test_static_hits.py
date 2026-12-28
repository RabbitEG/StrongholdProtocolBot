"""Per-hit decisions must not depend on a successful battle run."""
import json
from pathlib import Path
import unittest

from stronghold import static_hits as hits
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.combat_rules import calculate_damage_packet
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import AnalysisIntent, AnalysisProfile, RouteResult, Topic, Work
from tests.test_assistant import SampleStore, TracingProvider


class HitTests(unittest.TestCase):
    def test_transfer_loadout_counts_worn_slots_once(self):
        spec = dict(wearer="大丑", transfer_covenants=["维多利亚", "奥术", "莱塔尼亚", "谢拉格"])
        frame = dict(label="转维奥莱谢", kind="panel", attack=2059.42, bonus_pct=372)
        results = hits.calculate(cases=[dict(frame, transfer_loadout=dict(spec, victoria_members=m)) for m in (3,6)])
        small, full = results["cases"]
        self.assertEqual([c["转职装备合计加攻百分比"] for c in (small, full)], [15, 215])
        self.assertAlmostEqual(full["panel"], 2059.42 * 6.87)
        mixed = dict(spec, victoria_members=6, equipped=[{"name":n, "quality":"进阶"} for n in ("维式重锤", "奥术法阵")])
        self.assertEqual(hits.calculate(cases=[dict(frame, label="大丑转维双金", transfer_loadout=mixed)])["cases"][0]
                         ["转职装备合计加攻百分比"], 305)
        with self.assertRaisesRegex(ValueError, "不可再填"):
            hits.calculate(cases=[dict(frame, transfer_loadout=mixed, victoria_transfer="6基础")])
        self.assertFalse(hits.transfer_review("大丑同时转维奥，搭档双金。"))
        self.assertTrue(hits.transfer_review("大丑转职球进阶。"))
        self.assertFalse(hits.packet_review({"干员":[{"干员":"大丑","装备格":6}]}, "携带五件装备"))
        self.assertTrue(hits.packet_review({"干员":[{"干员":"锏","装备格":2}]}, "携带五件装备"))

    def test_covenant_thresholds_are_not_always_six(self):
        from types import SimpleNamespace
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            version = root / "data/versions/act3autochess-v3_1_1"
            version.mkdir(parents=True)
            for name in ("chess.json", "bonds.json"):
                (version/name).write_text("{}")
            info = hits.facts(SimpleNamespace(root=root, commit=hits.ENGINE_COMMIT), [], "精准和谢拉格", {}, {})
        self.assertNotIn("仅六人", info["档位说明"])
        for name, base, threshold in (("精准",2,3), ("谢拉格",3,6)):
            rule = info["盟约"][name]
            self.assertEqual((rule["minimum_members"], rule["threshold"]["minimum_members"]), (base,threshold))


    def test_victoria_transfer_bonus_and_impossible_variants(self):
        skill = dict(kind="physical", attack=727.1, bonus_pct=680, scale=3.325,
                     amp=1.1, factor=1.25, factor_step=.008, kjerag_layers=300, cold=True)
        legal = [dict(skill, label="转维"+rank, victoria_transfer=rank)
                 for rank in ("3基础", "3进阶", "6基础", "6进阶")]
        bad = dict(skill, label="转维｜卡西米尔满350｜两件进阶｜触发天赋", bonus_pct=865)
        r = hits.calculate(cases=[*legal, bad], max_x=999, defense=600)
        self.assertEqual([c["转职装备合计加攻百分比"] for c in r["cases"]], [15,25,95,145])
        self.assertEqual([c["rows"][0][1] for c in r["cases"][-2:]], [226,204])
        self.assertEqual(r["已排除的非法转职"], [bad["label"]])
        with self.assertRaisesRegex(ValueError, "只有基础件"):
            hits.calculate(cases=[bad], max_x=999)
        self.assertTrue(hits.calculate(cases=[dict(skill, label="普通配装双金")], max_x=999))

    def test_transfer_text_verification(self):
        for s in ("转维·两件基础。触发时226层；两件进阶时189层起。",
                  "转谢双金能打多少", "转维多利亚六人档+维式重锤两件进阶（+145%攻击）"):
            self.assertTrue(hits.transfer_review(s))
        for s in ("转维的基础转职器和进阶重锤", "转职不能双金", "转维只用一件进阶；原生干员可双金"):
            self.assertFalse(hits.transfer_review(s))

    def test_fixed_layers_with_cap_constraint(self):
        for question in ("锏自身层数各300时转维或叙都300层的时候，考虑限伤，两者打boss伤害对比如何",
                         "锏自身层数各300，转职甲乙各300层，考虑限伤，比较领袖伤害"):
            with self.subTest(question=question):
                self.assertIsNone(hits.metric(question, actor=True))

    def test_legacy_fixed_packet_and_threshold(self):
        self.assertEqual(hits.metric("各300层时，单段伤害会触发限伤吗"), "hit")
        self.assertEqual(hits.metric("自身层数300，多少层触发限伤"), "cap")

    def test_metric(self):
        for q in ["开技能后攻击力能到多少", "300层炎最终攻击力", "扫层数对应的技能和普攻的攻击力", "面板攻击是多少"]:
            self.assertEqual(hits.metric(q), "panel", q)
        for q in ["单刀伤害多少", "普通攻击一下打多少", "100层普攻触发限伤吗"]:
            self.assertEqual(hits.metric(q, actor=True), "hit", q)
        for q in ["锏自身层数各300时转维和叙分别在多少层的时候达到限伤", "不用模拟，多少层一刀达到30w？"]:
            self.assertEqual(hits.metric(q), "cap", q)
        for q in ["攻击力3000能打几轮", "给多少攻击速度", "一刀伤害和160秒累计伤害", "限伤多少层，整场损失多少",
                  "哪种转职更强", "多少层限伤，跑仿真看看", "单段伤害和DPS", "500层面板攻击力和全场输出", "算一下两人的伤害", "锏的限伤机制是什么"]:
            self.assertIsNone(hits.metric(q, actor=True), q)

    def test_panel_samples(self):
        row = hits.calculate(points=[0, 100, 300], cases=[dict(
            label="开技能", kind="panel", attack=727.1, bonus_pct=30, bonus_step_pct=1, scale=2)])["cases"][0]
        self.assertEqual(row["samples_x_panel_raw"][-1], [300, 3126.53, 6253.06])
        self.assertNotIn("rows", row)

    def test_exact_boundary_and_miss(self):
        hit = dict(kind="true", attack=299999.99, attack_step=.01)
        result = hits.calculate(cases=[dict(hit, label="甲"), dict(hit, label="乙", attack=300000),
                                      dict(hit, label="丙", attack=299999.97)], max_x=2, defense=0)
        self.assertEqual([r["rows"][0][1:] for r in result["cases"]],
                         [[1, 299999.99, 300000], [0, None, 300000], [None, 299999.99, None]])

    def test_true_proc_is_a_separate_hit(self):
        args = dict(kind="true", attack=5000, attack_step=50, kjerag_layers=300, cold=True)
        a, b, c = hits.calculate(cases=[dict(args, label="普通"), dict(args, label="天赋", scale=1.75),
                                        dict(args, label="常态", cold=False)], max_x=999)["cases"]
        self.assertEqual(a["rows"][0][1:], [None, 239032.5, None])
        self.assertEqual(b["rows"][0][1:], [689, 299932.5, 300313.125])
        self.assertEqual(b["rows"][1][0:2], ["械外甲", None])
        self.assertEqual(c["kjerag_multiplier"], 1.25)

    def test_physical_versus_brute_force(self):
        for bonus, pen in [(635, 0), (635, 30), (825, 30)]:
            row = hits.calculate(max_x=999, defense=600, cases=[dict(
                label="S1", kind="physical", attack=727.1, bonus_pct=bonus, scale=3.325, amp=1.1,
                factor=1.25, factor_step=.008, ignore_pct=pen, kjerag_layers=300, cold=True)])["cases"][0]
            brute = next(x for x in range(1000) if
                         (727.1 * (1 + bonus/100) * 1.9 * 1.75 - 600 * (1-pen/100)) * 1.1 * 4.35 * (1.25 + .008*x) >= 300000)
            self.assertEqual(row["rows"][0][1], brute)

    def test_mitigation_floor_and_penetration(self):
        for kind, stat in [("arts", 60), ("arts", 300), ("physical", 1200), ("physical", 4000)]:
            result = hits.calculate(cases=[dict(label=kind, kind=kind, attack=1000, ignore_flat=10, ignore_pct=30)],
                                    defense=stat, resistance=stat)
            direct = calculate_damage_packet(damage_type=kind, attack=1000, mitigation_stat=stat,
                                             flat_penetration=10, penetration_percent=30)
            self.assertAlmostEqual(result["cases"][0]["rows"][0][2], direct["after_mitigation"])

    def test_guard(self):
        case = dict(kind="arts", label="a", attack=500)
        for kw in [{"factor_step": -.01}, {"ignore_pct": 120}, {"amp": float("nan")}, {"cold": True}, {"attack": True}]:
            with self.assertRaises(ValueError):
                hits.calculate(cases=[dict(case, **kw)], max_x=999)
        self.assertFalse(hits.checked_cases("cap", hits.NAME, hits.calculate(cases=[case]), set()))
        self.assertFalse(hits.checked_cases("cap", hits.NAME, hits.calculate(cases=[dict(case,kind="panel")], max_x=500), set()))
        self.assertFalse(hits.checked_cases("cap", "evaluate_covenant", {}, {"unrelated"}))
        self.assertFalse(hits._bracket(dict(before=299999, at=299999)))
        self.assertTrue(hits._bracket(dict(before=299999, at=300000)))


class ProposeBattle:
    def __init__(self, work=Work.BATTLE, compare=True):
        self.work, self.compare = work, compare

    async def route(self, *args, **kwargs):
        return RouteResult(Topic.STRONGHOLD, AnalysisProfile.MECHANICS,
                           AnalysisIntent(self.work, "L1", False, self.compare, False, False, False,
                                          self.work is Work.BATTLE, False, False, None))


class RoutingTest(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_comparison_keeps_model_battle_and_no_boundary_requirement(self):
        question = "锏自身层数各300时转维或叙都300层的时候，考虑限伤，两者打boss伤害对比如何"
        provider = TracingProvider([ModelTurn("尚未计算", [], []) for _ in range(4)])
        assistant = Assistant(provider, SampleStore(), router=ProposeBattle(), public_search=False,
                              require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        with capture_answer_receipt() as receipt:
            result = await assistant.answer(question, "g", "u")
        plan = next(e for e in receipt.trace if e["stage"] == "plan")
        self.assertEqual(plan["damage_model"], "L1")
        self.assertIn(BATTLE_NAME, plan["required_calculators"])
        self.assertNotIn("临界两侧", result)
        self.assertNotIn(hits.NAME, plan["required_calculators"])
        self.assertTrue(plan["all_leaders"])
        self.assertFalse(plan["require_sweep"])

    async def test_threshold_workflow_uses_static_tool(self):
        args = dict(max_x=999, cases=[dict(kind="true", label=str(x), attack=5000, attack_step=50, scale=x)
                                     for x in [1, 6]])
        answer = "普通段999层仍未限伤，六倍段900层达到300000。"
        provider = TracingProvider([ModelTurn("", [ToolCall(hits.NAME, json.dumps(args), "calc")], []),
                                    ModelTurn(answer, [], [])])
        assistant = Assistant(provider, SampleStore(), router=ProposeBattle(Work.HIT_THRESHOLD), public_search=False,
                              require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        with capture_answer_receipt() as receipt:
            result = await assistant.answer("普通段和六倍段分别多少层达到限伤？", "g", "u")
        tools = {t["name"] for t in provider.requests[0]["tools"]}
        self.assertIn(hits.NAME, tools)
        self.assertNotIn(BATTLE_NAME, tools)
        self.assertIn(answer, result)
        self.assertIn("verified_answer", {r["stage"] for r in receipt.trace})

    async def test_repair_illegal_claim_before_delivery(self):
        args = dict(max_x=999, cases=[dict(kind="physical", label="转维", attack=727.1, bonus_pct=680,
                                        victoria_transfer="6进阶", factor_step=.008)])
        answer = "基础变形同构体和进阶维式重锤合计加攻145%，此段在区间内未触及限伤。"
        provider = TracingProvider([ModelTurn("", [ToolCall(hits.NAME, json.dumps(args), "scan")], []),
                                    ModelTurn("转维两件进阶，区间内未限伤。", [], []), ModelTurn(answer, [], [])])
        assistant = Assistant(provider, SampleStore(), router=ProposeBattle(Work.HIT_THRESHOLD, compare=False), public_search=False,
                              require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        with capture_answer_receipt() as receipt:
            result = await assistant.answer("转维多少层限伤？", "g", "u")
        self.assertIn(answer, result)
        self.assertIn("transfer_review", {r["stage"] for r in receipt.trace})

    async def test_repeat_static_question_skips_battle_manual_and_old_turn(self):
        question = "贝洛内S1转维多少层达到限伤？"
        args = dict(max_x=999, cases=[dict(kind="physical", label="test", attack=1000, factor_step=.008)])
        provider = TracingProvider([ModelTurn("", [ToolCall(hits.NAME, json.dumps(args), "calc")], []),
                                    ModelTurn("测试条件下未触发限伤。", [], [])])
        assistant = Assistant(provider, SampleStore(), router=ProposeBattle(Work.HIT_THRESHOLD, compare=False), public_search=False,
                              require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        from stronghold.assistant import Conversation
        from dataclasses import replace
        route = await ProposeBattle(Work.HIT_THRESHOLD, compare=False).route()
        intent = replace(route.intent, followup=True, compare=False)
        prev = (route.topic, question, "上一轮的错误数字")
        await assistant._answer_topic(question, Conversation(), route.topic, route.profile,
                                      assistant._operator_aliases(None), provider, intent=intent, preceding=prev)
        first = provider.requests[0]
        self.assertNotIn("上一轮的错误数字", str(first["history"]))
        self.assertNotIn("批量战斗与统计", first["instructions"])
        self.assertNotIn("拿到资料后成批计算", first["instructions"])
        self.assertIn("calculate_hit_scan", first["instructions"])
        self.assertIn("已取得", provider.requests[1]["instructions"])

    async def test_preloaded_data_still_allows_missing_field_lookup(self):
        from unittest.mock import patch
        store = SampleStore()
        store.operator_names = lambda: ("斥罪",)
        args = dict(max_x=999, cases=[dict(kind="arts", label="技能", attack=1000, factor_step=.008)])
        provider = TracingProvider([
            ModelTurn("", [ToolCall("search_reference", '{"query":"斥罪"}', "read")], []),
            ModelTurn("", [ToolCall(hits.NAME, json.dumps(args), "calc")], []),
            ModelTurn("未限伤", [], []),
        ])
        assistant = Assistant(provider, store, router=ProposeBattle(Work.HIT_THRESHOLD, compare=False), public_search=False,
                              require_numeric_workflow=True, battle_engine=BattleEngine(Path("."), Path("node")))
        bundle = {"干员": [{"干员": "斥罪"}], "盟约": {}}
        with patch("stronghold.assistant.methods.compatible", return_value=True), patch.object(hits, "facts", return_value=bundle):
            await assistant.answer("斥罪S1转维多少层限伤", "g", "a")
        tools = [{t["name"] for t in req["tools"]} for req in provider.requests]
        self.assertEqual(tools[0], {"search_reference", hits.NAME})
        self.assertIn("evaluate_covenant", tools[1])
        self.assertNotIn(BATTLE_NAME, tools[1])


class ScanView(unittest.TestCase):
    def test_keeps_all_thresholds_and_earliest_proof(self):
        result = hits.calculate(max_x=999, cases=[
            dict(kind="physical", label="刀", attack=40000, factor_step=.008),
            dict(kind="true", label="附伤", attack=5000, attack_step=50, scale=1.75, kjerag_layers=300, cold=True),
            dict(kind="panel", label="面板", attack=727.1),
        ])
        view = hits.result_view(result)
        for raw, shown in zip(result["cases"][:2],view["cases"][:2]):
            for label, x, before, at in raw["rows"]:
                if x is None:
                    self.assertEqual(shown["未达标时末档伤害"][label], before)
                else:
                    self.assertEqual(shown["首次取消层"][label], x)
            self.assertEqual(shown["最早触发验证"][1], min(shown["首次取消层"].values()))
        self.assertEqual(view["cases"][1]["最早触发验证"][1], 689)
        self.assertEqual(view["cases"][2], result["cases"][2])
