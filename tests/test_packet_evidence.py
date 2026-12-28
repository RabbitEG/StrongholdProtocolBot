"""A request for separate packets and layer values needs separate measurements."""

from pathlib import Path
import unittest
from stronghold import static_hits as hits
from stronghold.answer_receipt import capture_answer_receipt
from stronghold.assistant import Assistant
from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.case_conditions import condition_key
from stronghold.packet_evidence import PacketGrid, measured_tables, paired_scans, stated_limit
from stronghold.providers import ModelTurn
from stronghold.report_layout import capture_report
from stronghold.routing import Topic, TopicRouter, Work
from stronghold.skill_modifiers import repeated_hit_issue
from tests.test_assistant import TracingProvider, SampleStore
from tests.test_damage_goal import route, scan

SCAN = "一段物理，面板50000、防御1000、倍率2，开三维，0、100、200、300层时分别实际扣血多少？从多少层起被30万限伤取消？"
TWO = "单次分两段，第一段物理、第二段法术，都吃三维，分别看0、100、300层实伤和合计，每一段多少层达到限伤？"


def sample_args():
    return dict(
        cases=[
            dict(kind="physical", attack=220000, label="第1段物理", factor=1.25, factor_step=0.008),
            dict(kind="arts", attack=90000, label="第2段法术", factor=1.25, factor_step=0.008),
        ],
        max_x=999,
        defense=0,
        resistance=0,
        points=[0, 100, 300],
    )


class PacketEvidenceTest(unittest.TestCase):
    def test_sampled_boss_switches_keep_the_pre_limit_value_in_the_same_row(self):
        from copy import deepcopy
        from stronghold.report_math import packet_working
        original = "打胄的单段真伤，0、1、2层实际扣血多少？按领袖规则有没有限伤？"
        followup = "保持这三档，开关限伤各算一次，同时列判定伤害和实扣"
        args = dict(cases=[dict(label="真伤", kind="true", attack=299999, attack_step=1)], points=[0,1,2])
        both = [hits.calculate(**args, hit_limit=enabled) for enabled in (True, False)]
        untouched = deepcopy(both)
        for trials in (both, both[::-1]):
            scope = hits.ComparisonScope.requested(followup, set(), {}, previous=(original,))
            for r in trials:
                scope.observe(hits.NAME, r, "hit", set())
            self.assertFalse(scope.missing_text())
            reports = paired_scans(trials, list(scope.grids.values()))
            table, = measured_tables(reports, scope.grid, "hit").tables
            self.assertEqual(table["headers"][-3:], ["判定伤害", "关闭实扣", "开启实扣"])
            self.assertEqual(table["rows"], [
                ["真伤 · 胄","0","299,999","299,999","299,999"],
                ["真伤 · 胄","1","300,000","300,000","0"],
                ["真伤 · 胄","2","300,001","300,001","0"]])
            components, chart = packet_working(reports)
            self.assertIn("本段达到阈值", str(components))
            self.assertIn("开启限伤", chart.note)
            self.assertNotIn("械", str(reports[0]["cases"][0]["samples_by_target"]))
            self.assertEqual(both, untouched)

    def test_named_hit_scans_keep_relevant_states_but_never_relabel_custom_targets(self):
        args = dict(cases=[dict(label="命中", kind="physical", attack=310000, attack_step=100)], points=[1,2,3])
        def names(text, **opts):
            r = hits.calculate(**args, **opts)
            selected = paired_scans([r], [PacketGrid.requested(text + "，1、2、3层各扣多少血？")])
            data = selected[0]["cases"][0]
            return {n for g in data["samples_by_target"] for n in g["target"].split("/")}
        self.assertEqual(names("单段物理打胄"), {"胄", "胄残血"})
        self.assertEqual(names("单段物理打械"), {"械", "械外甲"})
        self.assertEqual(names("单段物理打胄", defense=2000), {"指定目标"})
        for q in ("打胄和铳", "打管和胄分别算", "不打胄", "打六个领袖，包括胄", "每段独立结算，不管限伤"):
            self.assertEqual(len(names(q)), 10, q)

    def test_switch_continuations_accept_table_requests_without_reusing_an_unrelated_attack(self):
        prior = ("按领袖规则，单段物理打胄，3、7、9层实际扣血各是多少？",)
        for q in ("沿用同一目标，限伤开和关分别给我实扣", "开关限伤各算一次，判定伤害和实扣放同一张表",
                  "开关限伤都算，判定值和扣血分栏给", "限伤开关各测一次", "开关限伤都列一下",
                  "保持三档，只改限伤开关，两边都算"):
            scope = hits.ComparisonScope.requested(q, set(), {}, previous=prior)
            self.assertEqual(scope.grid.layers, (3,7,9), q)
            self.assertEqual(scope.grid.limits, (False,True), q)
        for q in ("开关限伤都测，这次换成打鳍", "上次限伤开关都测了吗？", "限伤开关怎么看",
                  "开关限伤都算，改成80层", "开关限伤都算，换成真伤", "开关限伤各算，攻击翻倍"):
            self.assertFalse(hits.repeat_packet(q, prior), q)

    def test_only_switch_annotations_can_differ_on_matching_samples(self):
        q = "一段真伤打胄，0、1、2层开关限伤各测一次，表里列判定值和实扣。"
        def trial(label, limit, step=1):
            return hits.calculate(cases=[dict(label=label, kind="true", attack=299999, attack_step=step)],
                                  points=[0,1,2], hit_limit=limit)
        def compare(a, b):
            scope = hits.ComparisonScope.requested(q, set(), {})
            for r in (a, b):
                scope.observe(hits.NAME, r, "hit", set())
            scans = paired_scans([a,b], list(scope.grids.values()))
            return measured_tables(scans, scope.grid, "hit").tables[0]
        on = trial("追加真伤（开启限伤）", True)
        off = trial("追加真伤 · 限伤关", False)
        pair = compare(on,off)
        self.assertEqual(pair["rows"][1], ["追加真伤 · 胄", "1", "300,000", "300,000", "0"])
        for other in (trial("另一段 · 限伤关",False), trial("追加真伤 · 限伤关",False,2),
                      trial("追加真伤",True)):
            self.assertNotIn("关闭实扣", compare(on,other)["headers"])

    def test_named_switch_replay_accepts_a_single_explicit_correction(self):
        prior = ("打胄的一段真伤，按领袖规则有没有限伤？0、1、2层实际扣血多少？",)
        for q, state in (("这次只算关闭限伤的实伤",False), ("打开限伤再算一次。",True),
                         ("原样关掉限伤重算",False)):
            self.assertTrue(hits.repeat_packet(q, prior), q)
            scope = hits.ComparisonScope.requested(q, set(), {}, previous=prior)
            self.assertEqual(scope.grid.layers,(0,1,2))
            self.assertEqual(scope.grid.limits, ())
            self.assertIs(hits.requested_limit(q), state)
        for q in ("上回关了限伤吗？","关掉限伤，改成200层","关掉限伤重算另一段","没有限伤的木桩是多少？",
                  "算不算限伤？","有没有关闭限伤？","限伤开关两种情况都算，打铳"):
            self.assertFalse(hits.repeat_packet(q, prior), q)
        self.assertTrue(hits.repeat_packet("限伤开关两种情况都算", prior))
        earlier = (prior[0] + "开启和关闭限伤各算一次。",)
        scope = hits.ComparisonScope.requested("这次只算关闭限伤的实伤", set(), {}, previous=earlier)
        self.assertEqual(scope.grid.layers, (0,1,2))
        self.assertFalse(scope.grid.limits)

    def test_printing_close_to_a_limit_preserves_which_side(self):
        grid = PacketGrid.requested("单段真伤打胄，0、1、2层实扣多少？")
        r = hits.calculate(cases=[dict(label="真伤",kind="true", attack=299999.9999, attack_step=.0001)],
                           points=[0,1,2])
        rows = measured_tables(paired_scans([r], [grid]), grid, "hit").tables[0]["rows"]
        self.assertEqual([row[2:] for row in rows], [
            ["<300,000","<300,000"], ["300,000","0"], [">300,000","0"]])

    def test_limit_questions_do_not_state_a_switch_setting(self):
        for question in ("这套转职有没有限伤", "打领袖有没单段限伤？", "有无 30W 限伤",
                         "有没有开启领袖的30万限伤", "有没有关闭限伤", "开不开限伤",
                         "限伤关没关", "算不算单段限伤"):
            with self.subTest(question=question):
                self.assertIsNone(stated_limit(question))
                self.assertFalse(PacketGrid.requested(question).limits)
                self.assertIs(hits.requested_limit(question), True)

        for question in ("没有限伤的固定靶", "无30万限伤", "没开限伤", "不算单段限伤",
                         "有没有限伤？这次只算关闭限伤的实伤"):
            self.assertIs(hits.requested_limit(question), False, question)
        self.assertEqual(PacketGrid.requested("有没有限伤？开启和关闭限伤各算一次").limits, (False, True))

    def test_switch_scope_and_negations_do_not_change_a_single_setting(self):
        for text in ("分别开限伤和关限伤", "分别开和关限伤", "开关限伤各算一次", "有限伤和没限伤",
                     "开了限伤和没开限伤", "开限伤、不限伤", "不计限伤和计入限伤", "限伤分别开和关"):
            self.assertEqual(PacketGrid.requested(text).limits, (False, True), text)
            self.assertIsNone(hits.requested_limit(text), text)
        for text in ("关限伤，技能开和关都测", "关掉限伤", "不开启限伤和关闭限伤", "没开限伤",
                     "没有开限伤", "不开和关限伤", "限伤关了", "未开启限伤", "不要开启限伤",
                     "别算开限伤和关限伤两种，只关限伤"):
            self.assertFalse(PacketGrid.requested(text).limits, text)
            self.assertIs(hits.requested_limit(text), False, text)
        for text in ("分别开启30万限伤", "不关限伤", "不要关限伤", "限伤开着", "会不会触发限伤",
                     "领袖限伤关系", "不触发限伤", "开限伤，技能开关分别算"):
            self.assertFalse(PacketGrid.requested(text).limits, text)
            self.assertIs(hits.requested_limit(text), True, text)

    def test_python_switches_check_hp_per_hit_and_accept_a_repair(self):
        question = "单段实伤，分别算开启和关闭限伤"

        def submit(scope, limit, value, unit="伤害", attack=320000):
            inputs = dict(attack=attack, defense=20000, hit_limit=limit)
            row = dict(conditions=inputs, value=value, unit=unit, metric="hit")
            scope.observe("calculate_python", {"result": {"cases": [row]}}, "hit", {condition_key(inputs)})

        for off, on, expected in [(299999, 0, 299999), (300000, 300000, 0), (0, 300001, 0),
                                  (300001, 300000, 0), (299999.999999, 300000, 299999.999999)]:
            scope = hits.ComparisonScope.requested(question, set(), {})
            submit(scope, False, off)
            submit(scope, True, on)
            self.assertIn("单段实伤不符", scope.missing_text())
            submit(scope, True, expected)
            self.assertFalse(scope.missing_text())

        scope = hits.ComparisonScope.requested(question, set(), {})
        submit(scope, False, 30, "万伤害")
        submit(scope, True, 0, attack=319999)
        self.assertIn("相同输入", scope.missing_text())
        submit(scope, True, 0, "%")
        self.assertIn("单段实伤不符", scope.missing_text())
        submit(scope, True, 0, "点")
        self.assertFalse(scope.missing_text())

    def test_limit_comparison_needs_the_same_inputs_on_both_sides(self):
        for q in ("分别算关闭限伤和开启30万限伤的单段实伤", "限伤开关两种情况都算",
                  "打开、关闭单段限伤各测一次", "同一击，限伤开和关都测"):
            self.assertIsNone(hits.requested_limit(q), q)
            scope = hits.ComparisonScope.requested(q, set(), {})
            attack = dict(kind="physical", label="物理", attack=320000)
            def observe(enabled, defense):
                result = hits.calculate(cases=[attack], hit_limit=enabled, defense=defense)
                scope.observe(hits.NAME, result, "hit", set())
                return result
            off = observe(False, 20000)
            observe(False, 20000)
            self.assertEqual(scope.missing_text(), "开启限伤")
            observe(True, 19999)
            self.assertIn("相同输入", scope.missing_text())
            on = observe(True, 20000)
            self.assertFalse(scope.missing_text())
            table = measured_tables([off, on], scope.grid, "hit")
            self.assertEqual([r[-2:] for r in table.tables[0]["rows"]],
                             [["300,000", "300,000"], ["300,000", "0"]])
        for q in ("普通固定靶，不开限伤", "关闭单段限伤，技能开启和关闭各测一次",
                  "普通靶忽略30万限伤，分别算三维开启和关闭的实伤"):
            self.assertIs(hits.requested_limit(q), False, q)
            self.assertFalse(PacketGrid.requested(q).limits, q)

    def test_limit_modes_do_not_borrow_segments_or_layers(self):
        q = "单次分两段，第一段物理、第二段法术，0、100、300层分别算开启和关闭限伤的实伤和合计"
        scope = hits.ComparisonScope.requested(q, set(), {})
        args = sample_args()
        off = hits.calculate(**args, hit_limit=False)
        on = hits.calculate(**args)
        scope.observe(hits.NAME, off, "hit", set())
        scope.observe(hits.NAME, hits.calculate(**dict(args, points=[0, 300])), "hit", set())
        self.assertIn("开启限伤第2段100层", scope.missing_text())
        self.assertFalse(scope.grid.totals())
        scope.observe(hits.NAME, on, "hit", set())
        self.assertFalse(scope.missing_text())
        sums = scope.grid.totals()
        self.assertIn(["关闭限伤", "100", "635,500"], sums)
        self.assertIn(["开启限伤", "100", "184,500"], sums)
        self.assertEqual(len(sums), 6)

    def test_claims_use_the_observed_layer_order_and_amended_totals(self):
        from stronghold.hit_claims import sampled_conflict
        q = "第一段物理、第二段法术，0、100、300层分别算开启和关闭限伤的实伤和合计"
        scope = hits.ComparisonScope.requested(q, set(), {})
        for mode in (True, False):
            scope.observe(hits.NAME, hits.calculate(**sample_args(), hit_limit=mode), "hit", set())
        for claim in ("100层，开启限伤合计扣血635,500。", "关闭限伤，300层合计为0。",
                      "开启限伤，三档合计都为0。", "开启限伤时100层第一段实伤45.1万。",
                      "开启限伤，300、100、0层合计依次为0、63.55万、38.75万。"):
            self.assertTrue(sampled_conflict(scope.grid, claim), claim)
        for claim in ("100层，开启限伤合计扣血184500，关闭限伤合计63.55万。",
                      "开启限伤，300、100、0层合计依次为0、18.45万、38.75万。",
                      "开启限伤时100层第2段实伤18.45万。", "300层合计1131500。", "开启限伤，100层合计少45.1万。",
                      "若开启限伤，300层合计45.1万。", "开启限伤，100层判定伤害合计63.55万。",
                      "开启限伤，100层以下合计38.75万。", "开启限伤，100层合计约18万。"):
            self.assertFalse(sampled_conflict(scope.grid, claim), claim)

    def test_fixed_two_hit_totals_require_all_rows_and_ignore_submission_order(self):
        from stronghold.hit_claims import sampled_conflict

        q = "第一段物理31万、第二段真伤9万，固定靶防9000，有限伤和没限伤的实伤合计各多少？"
        expected = [["关闭限伤", "391,000"], ["开启限伤", "90,000"]]
        args = [dict(kind="physical", label="第1段", attack=310000), dict(kind="true", label="第2段", attack=90000)]
        scope = hits.ComparisonScope.requested(q, set(), {})
        for enabled in (False, True):
            result = hits.calculate(cases=args, defense=9000, hit_limit=enabled)
            scope.observe(hits.NAME, result, "hit", set())
        self.assertEqual(scope.grid.totals(), expected)
        self.assertTrue(sampled_conflict(scope.grid, "开启限伤合计39.1万。"))
        self.assertFalse(sampled_conflict(scope.grid, "开启限伤合计9万。"))

        def row(i, enabled, hp):
            return dict(conditions=dict(args[i], hit_limit=enabled), metric="hit", value=hp, unit="点")

        def submit(rows):
            scope.observe("calculate_python", dict(result=dict(cases=rows)), "hit",
                          {condition_key(r["conditions"]) for r in rows})

        for bad in (0, 301000):
            scope = hits.ComparisonScope.requested(q, set(), {})
            submit([row(0, False, 301000), row(1, False, 90000), row(1, True, 90000)])
            self.assertFalse(scope.grid.totals())
            submit([row(0, True, bad), row(0, True, 301000 - bad)])
            self.assertIn("单段实伤不符", scope.missing_text())
            self.assertFalse(scope.grid.totals())
            submit([row(0, True, 0)])
            self.assertEqual(scope.grid.totals(), expected)
            self.assertEqual(measured_tables([], scope.grid, "hit").tables[-1]["headers"], ["限伤条件", "合计扣血"])

    def test_repaired_scan_uses_only_matched_targets_without_mutating_the_trials(self):
        q = "第一段物理、第二段法术，0、100、300层分别算开启和关闭限伤的实伤和合计"
        scope = hits.ComparisonScope.requested(q, set(), {})
        args = sample_args()
        wrong = hits.calculate(**dict(args, defense=30000))
        off = hits.calculate(**dict(args, defense=20000, hit_limit=False, points=[0, 50, 100, 300]))
        on = hits.calculate(**dict(args, defense=20000, max_x=300))
        for r in (wrong, off, on):
            scope.observe(hits.NAME, r, "hit", set())
        self.assertFalse(scope.missing_text())
        results = paired_scans([wrong, off, on], list(scope.grids.values()))
        table = measured_tables(results, scope.grid, "hit")
        self.assertIn("362,500", table.summary)
        self.assertEqual(table.tables[0]["headers"][-3:], ["层数", "关闭限伤", "开启限伤"])
        self.assertEqual(len(table.tables[0]["rows"]), 6)
        self.assertIn(["第1段物理 · 指定目标", "100", "410,000", "0"], table.tables[0]["rows"])
        self.assertNotIn("237,500", table.summary)
        self.assertNotIn("｜50｜", table.summary)
        self.assertEqual(len(off["cases"][0]["samples_by_target"][0]["x_before_cap_actual"]), 4)
        self.assertEqual(len(wrong["cases"]), 2)

    def test_only_reconcile_standalone_packets(self):
        for q in (SCAN, TWO):
            result = TopicRouter._parse_primary(
                dict(current_question=q), route("battle", objectives=["battle_damage"])
            )
            self.assertEqual(result.intent.work, Work.HIT_THRESHOLD)
            self.assertFalse(result.intent.objectives)
        self.assertEqual(hits.explicit_packet("第一段物理，第二段法术，各自打多少伤害？"), "hit")
        for extra in ("还要算整场伤害", "我想看前60秒输出", "如何追平", "这套装备是否更强", "顺便跑模拟"):
            self.assertIsNone(hits.explicit_packet(SCAN + extra))
        self.assertIsNone(hits.explicit_packet("技能每段物理倍率是多少？"))

    def test_default_skill_scope_preserves_explicit_other_modes_and_replies(self):
        for operator in ("斥罪", "克莱门莎", "逻各斯"):
            q = operator + "三技能攻击力加多少"
            raw = route("lookup", topic="arknights_numeric", profile=None)

            def choose(text, raw=raw, **kw):
                return TopicRouter._parse_primary(
                    dict(current_question=text, stronghold_operator=True, **kw), raw
                )

            self.assertEqual(choose(q).topic, Topic.STRONGHOLD)
            for prefix in ("方舟本体", "普通关卡", "专三", "不考虑卫戍协议", "主线"):
                self.assertEqual(choose(prefix + q).topic, Topic.ARKNIGHTS_NUMERIC)
            follow = route("lookup", topic="arknights_numeric", profile=None, followup=True)
            self.assertEqual(
                choose(q, follow, previous_topic="arknights_numeric", previous_question="普通关卡技能").topic,
                Topic.ARKNIGHTS_NUMERIC,
            )
            self.assertEqual(
                choose(q, route("lookup", topic="off_topic", profile=None)).topic, Topic.OFF_TOPIC
            )

    def test_samples_and_crossings_are_both_available(self):
        r = hits.calculate(
            defense=1000,
            max_x=999,
            points=[0, 100, 200, 300],
            cases=[dict(label="甲", kind="physical", attack=50000, scale=2, factor=1.25, factor_step=0.008)],
        )
        c = r["cases"][0]
        self.assertEqual(
            c["samples_by_target"][0]["x_before_cap_actual"],
            [[0, 123750, 123750], [100, 202950, 202950], [200, 282150, 282150], [300, 361350, 0]],
        )
        self.assertEqual(c["rows"][0][1:], [223, 299574, 300366])
        self.assertTrue(hits.checked_cases("hit", hits.NAME, r, set()))
        self.assertTrue(hits.checked_cases("cap", hits.NAME, r, set()))

    def test_elemental_uses_its_own_resistance_and_target_states(self):
        args = dict(cases=[dict(kind="elemental", label="元素", attack=1000)])
        self.assertEqual(hits.calculate(resistance=77, **args)["cases"][0]["rows"][0][2], 1000)
        self.assertEqual(hits.calculate(elemental_resistance=70, **args)["cases"][0]["rows"][0][2], 300)
        self.assertEqual(hits.calculate(elemental_resistance=100, **args)["cases"][0]["rows"][0][2], 50)
        rows = hits.calculate(**args)["cases"][0]["rows"]
        self.assertEqual(len(rows), 2)
        self.assertIn(["械外甲", None, 500, None], rows)
        with self.assertRaises(ValueError):
            hits.calculate(elemental_resistance=101, **args)
        with self.assertRaises(ValueError):
            hits.calculate(cases=[dict(args["cases"][0], ignore_pct=50)])
        direct = dict(args["cases"][0], kjerag_layers=100, cold=True)
        self.assertEqual(hits.calculate(defense=0, cases=[direct])["cases"][0]["rows"][0][2], 2350)
        with self.assertRaises(ValueError):
            hits.calculate(cases=[dict(direct, sourceless=True)])

    def test_hit_limit_is_separate_from_target_defense(self):
        from stronghold.hit_claims import conflict

        fixed = hits.calculate(
            cases=[dict(kind="physical", label="甲", attack=400000)], defense=0, hit_limit=False
        )
        self.assertFalse(
            conflict(
                [fixed],
                '{"conclusion":"实伤400000","blocks":[{"note":"若换成领袖并开启限伤，该段实伤为0。"}]}',
                "hit",
            )
        )
        self.assertFalse(conflict([fixed], "实际扣血=200000×2=400000。", "hit"))
        self.assertTrue(conflict([fixed], "实伤0。若换成领袖则取消。", "hit"))
        self.assertFalse(hits.requested_limit("固定靶不设30万限伤"))
        for kind in ("true", "physical", "arts", "elemental"):
            r = hits.calculate(
                cases=[dict(kind=kind, label="测试", attack=400000, attack_step=1)],
                points=[0, 1],
                defense=0,
                resistance=0,
                hit_limit=False,
            )
            self.assertEqual(r["cases"][0]["rows"], [["指定目标", None, 400001, None]])
            self.assertEqual(
                r["cases"][0]["samples_by_target"][0]["x_before_cap_actual"][-1], [1, 400001, 400001]
            )
            self.assertFalse(hits.checked_cases("cap", hits.NAME, r, set()))
            table = measured_tables([r], PacketGrid(), "hit")
            self.assertIn("未开启单段限伤", table.summary)
        self.assertFalse(hits.requested_limit("普通固定靶打多少？"))
        self.assertFalse(hits.requested_limit("领袖，关闭限伤。"))
        self.assertTrue(hits.requested_limit("固定靶，考虑30万限伤"))

    def test_single_call_returns_the_actual_sums_of_uncancelled_hits(self):
        scope = hits.ComparisonScope.requested(TWO, set(), {})
        r = hits.calculate(**sample_args())
        scope.observe(hits.NAME, r, "cap", set())
        self.assertFalse(scope.missing_text())
        self.assertEqual(scope.grid.totals(), [["0", "387,500"], ["100", "184,500"], ["300", "0"]])
        self.assertEqual([c["rows"][0][1] for c in r["cases"]], [15, 261])
        tables = measured_tables([r], scope.grid, "cap")
        self.assertEqual(len(tables.tables), 3)
        self.assertIn("184,500", tables.summary)

    def test_one_condition_cannot_borrow_another_packet_or_skill(self):
        args = sample_args()
        scope = hits.ComparisonScope.requested(TWO, set(), {})
        for i, points in enumerate([[0, 100, 300], [0, 300]]):
            r = hits.calculate(**dict(args, cases=[args["cases"][i]], points=points))
            scope.observe(hits.NAME, r, "cap", set())
        self.assertEqual(scope.missing_text(), "第2段100层")
        self.assertFalse(scope.grid.totals())
        scope = hits.ComparisonScope(
            operators={"甲"}, skills={"甲": (1, 2)}, question="0、100、300层分别打多少"
        )
        for i, points in enumerate([[0, 100, 300], [0, 300]], 1):
            r = hits.calculate(**dict(args, cases=[dict(args["cases"][0], label=f"甲S{i}")], points=points))
            scope.observe(hits.NAME, r, "hit", set())
        self.assertEqual(scope.missing_text(), "甲 S2 100层")

    def test_distinct_multipliers_and_form_specific_packets(self):
        scope = hits.ComparisonScope.requested("普通段、两倍段和六倍段分别多少层达到限伤？", set(), {})

        def batch(values):
            return hits.calculate(
                max_x=999,
                cases=[dict(kind="true", label=str(i), attack=5000, attack_step=50, scale=i) for i in values],
            )

        scope.observe(hits.NAME, batch([1, 2]), "cap", set())
        self.assertEqual(scope.missing_text(), "6倍段")
        scope.observe(hits.NAME, batch([6]), "cap", set())
        self.assertFalse(scope.missing_text())
        q = "普通和精锐各自的普攻、轰炸物理与元素单段伤害是多少？"
        grid = PacketGrid.requested(q)
        self.assertEqual(len(grid.expected()), 6)
        for form in ("普通", "精锐"):
            for label, kind in [("普攻", "physical"), ("炮击", "physical"), ("炮击", "elemental")]:
                if form == "精锐" and kind == "elemental":
                    continue
                grid.observe(
                    hits.calculate(defense=0, cases=[dict(kind=kind, label=form + label, attack=1000)])[
                        "cases"
                    ][0]
                )
        self.assertEqual(grid.missing(), "精锐轰炸元素")

    def test_repeated_combined_hits_and_loadout_claims(self):
        desc = "造成3次相当于攻击力270%的物理伤害与相当于攻击力200%的元素伤害"
        self.assertTrue(repeated_hit_issue([desc], "3段物理和1段元素"))
        self.assertTrue(repeated_hit_issue([desc], "物理3段加元素1段"))
        self.assertFalse(repeated_hit_issue([desc], "每轮各1段物理和1段元素"))
        self.assertTrue(hits.packet_review({}, "装备已穿3件维式重锤"))
        self.assertFalse(hits.packet_review({}, "全队穿3件装备"))
        self.assertFalse(hits.packet_review({}, "单人不能穿3件装备"))


class AssistantPacketTest(unittest.IsolatedAsyncioTestCase):
    async def ask(self, q, *answers):
        classifier = TracingProvider([route("battle", compare="分别" in q, objectives=["battle_damage"])])
        self.provider = TracingProvider([*answers] + [ModelTurn("暂时不知道。", [], [])] * 5)
        router = TopicRouter(mode="model", model_primary=classifier)
        self.addAsyncCleanup(router.aclose)
        assistant = Assistant(
            self.provider,
            SampleStore(),
            router=router,
            require_numeric_workflow=True,
            public_search=False,
            battle_engine=BattleEngine(Path("."), Path("node")),
        )
        with capture_answer_receipt() as receipt, capture_report(True) as report:
            self.answer = await assistant.answer(q, "g", "u")
        self.trace = [e["stage"] for e in receipt.trace]
        self.report = report

    async def test_limit_question_keeps_cancellation_and_rejects_disabled_scan(self):
        cases = [dict(label="第一段物理", kind="physical", attack=310000),
                 dict(label="第二段物理", kind="physical", attack=290000)]
        await self.ask(
            "领袖0防，第一段物理31万，第二段物理29万，有没有限伤，单段实际扣血多少？",
            scan(cases=cases, defense=0, hit_limit=False),
            scan(cases=cases, defense=0, hit_limit=True),
            ModelTurn("第一段物理触发限伤，实际扣血0。第二段物理实际扣血29万。", [], []),
        )
        self.assertIn("请将 hit_limit 设为 true", self.provider.requests[1]["history"][-1]["output"])
        self.assertIn("verified_answer", self.trace)
        rows = self.report.components["measured-packet-hit-0"]["rows"]
        self.assertEqual([r[-2:] for r in rows], [["310,000", "0"], ["290,000", "290,000"]])

    async def test_claim_and_table_agree_on_which_defense_was_paired(self):
        cases = [dict(label="单段物理", kind="physical", attack=320000)]
        await self.ask(
            "固定靶2万防，32万面板，分别开启和关闭限伤，单段物理实伤多少？",
            scan(cases=cases, defense=20000, hit_limit=False),
            scan(cases=cases, defense=30000, hit_limit=True),
            scan(cases=cases, defense=20000, hit_limit=True),
            ModelTurn("开启限伤时单段物理实伤0，关闭限伤时实伤30万。", [], []),
        )
        self.assertNotIn("damage_conflict", self.trace)
        self.assertIn("verified_answer", self.trace)
        rows = self.report.components["measured-packet-hit-0"]["rows"]
        self.assertEqual([r[-1] for r in rows], ["300,000", "0"])

    async def test_incomplete_rows_are_not_accepted(self):
        args = sample_args()
        args["points"] = [0, 300]
        await self.ask(TWO, scan(**args), ModelTurn("完整结果。", [], []))
        self.assertNotIn("verified_answer", self.trace)
        self.assertEqual(self.answer,"完整结果。")

    async def test_one_scan_can_fulfil_all_points_without_battle(self):
        args = sample_args()
        args.update(
            points=[0, 100, 200, 300],
            defense=1000,
            cases=[
                dict(label="物理", kind="physical", attack=50000, scale=2, factor=1.25, factor_step=0.008)
            ],
        )
        await self.ask(
            SCAN,
            scan(**args),
            ModelTurn("物理223层首次触发限伤。", [], []),
        )
        self.assertNotIn("damage_conflict", self.trace)
        self.assertIn("verified_answer", self.trace)
        self.assertIn("223", self.answer)
        self.assertNotIn(BATTLE_NAME, {t["name"] for t in self.provider.requests[0]["tools"]})
        self.assertIn("measured-packet-sample-0", self.report.components)
        self.assertIn("measured-packet-limit-0", self.report.components)

    async def test_fixed_dummy_has_no_implicit_leader_limit(self):
        args = dict(cases=[dict(label="单段", kind="physical", attack=400000)], defense=0)
        await self.ask(
            "普通固定靶0防，每段物理400000，单段实际扣血多少？",
            scan(**args),
            ModelTurn("单段实际扣血400000。", [], []),
        )
        self.assertIn("verified_answer", self.trace)
        self.assertNotIn("damage_conflict", self.trace)
        self.assertIn("400000", self.answer)
