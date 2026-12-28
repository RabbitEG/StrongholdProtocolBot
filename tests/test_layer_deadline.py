"""Opening deadlines, discrete thresholds and alternatives. No model or delivery calls."""
import json
import unittest

from stronghold.assistant import _computed_cases, run_local_tool
from stronghold.layer_deadline import NAME, relevant
from stronghold.report_components import build_components
from stronghold.store import KnowledgeStore


def source(event, role="上阵", **fields):
    return dict(event=event, role=role, **fields)


def cast(elite=False, **fields):
    return source("开技", target="霍尔海雅", elite=elite, **fields)


class LayerDeadline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = KnowledgeStore()
        if not cls.store.status().get("available"):
            raise unittest.SkipTest("No local game snapshot")

    def run_plan(self, *sources, **options):
        args = dict(round_no=10, deadline=14, covenant="奥术", layers=40, sources=list(sources))
        r = run_local_tool(NAME, {**args, **options}, store=self.store)
        json.dumps(r, allow_nan=False)
        return r

    def test_excludes_final_fight_includes_final_prep(self):
        fixed = source("休整结束", "常驻", target="卡达", elite=True)
        v = self.run_plan(fixed, cast(count=1), layers=60, goal=80)
        self.assertEqual((v["possible"], v["unchanged"]["final"]), ([10, 11], 70))
        self.assertEqual([p["final"] for p in v["options"]], [86, 82, 78, 74, 70, 70])
        steps = next(p["rounds"] for p in v["paths"] if p["arrival"] == 11)
        self.assertEqual([t["opening"] for t in steps], [62, 64, 70, 76, 82])
        self.assertIsNone(steps[-1]["battle"])
        self.assertEqual(len(_computed_cases(NAME, "{}", v, timeline_required=False, window_required=False)[1]), 6)
        summary, ledger = build_components(NAME, v)
        self.assertIn("最晚第 11 轮", summary["title"])
        self.assertIn("差2层", str(summary))
        self.assertEqual(ledger["rows"][-1][-2:], ["82", "—"])

    def test_whole_and_incremental_gear(self):
        opts = dict(gear="伊比利亚骨刺刀", advanced=True, round_no=9)
        v = self.run_plan(cast(count=3), **opts)
        self.assertEqual((v["target"]["required"], v["latest_switch"]), (75, 9))
        self.assertEqual((v["now"]["final"], v["options"][1]["gap"]), (80, 3))
        self.assertEqual(self.run_plan(cast(True, count=3), **dict(opts, round_no=11))["now"]["final"], 88)
        for quality, extra, required in [(False, False, 13), (True, True, 165), (False, True, 103)]:
            x = self.run_plan(cast(count=1), **dict(opts, advanced=quality, increment_only=extra))
            self.assertEqual(x["target"]["required"], required)

    def test_weighted_boundary_and_growth(self):
        def compare(weight, **changes):
            args = dict(covenant="谢拉格", opponent_layers=60, opponent_gain=[2, 7, 1, 10], cold_share=weight, strict=True)
            return self.run_plan(source("战后", amount=12), **{**args, **changes})
        x = compare(.8)
        self.assertEqual((x["target"]["required"], x["latest_switch"], x["options"][2]["gap"]), (71, 11, 7))
        self.assertEqual(compare(.8, strict=False)["target"]["required"], 70)
        x = compare(.5)
        self.assertEqual((x["target"]["required"], x["latest_switch"], x["now"]["required_per_fight"]), (119, None, 20))
        self.assertIn("至少要加 20 层", build_components(NAME, x)[0]["note"])
        self.assertIn("伤害权重为 50%", build_components(NAME, x)[0]["note"])
        self.assertEqual(compare(.5, covenant="维多利亚")["target"]["required"], 57)
        self.assertEqual(compare(.5, opponent_layers=990)["target"]["opponent_final"], 999)
        self.assertIsNone(compare(0)["target"]["required"])
        self.assertEqual(compare(0, opponent_layers=0, opponent_gain=0, strict=False)["target"]["required"], 0)
        self.assertEqual(compare(.01)["possible"], [])

    def test_first_lead_can_be_lost_and_regained(self):
        # Turn 10 starts ahead. The other side overtakes, then falls behind.
        changes = dict(covenant="谢拉格", layers=40, opponent_layers=60,
                       opponent_gain=[20, 0, 0, 0], cold_share=1, strict=True)
        v = self.run_plan(source("战后", amount=6), **changes)
        self.assertEqual((v["now"]["first_opening"], v["now"]["held_from"]), (10, 13))
        self.assertEqual([r["reached"] for r in v["paths"][0]["rounds"]], [True, False, False, True, True])
        self.assertIsNone(v["unchanged"]["held_from"])
        self.assertEqual(v["unchanged"]["first_opening"], 10)
        self.assertFalse(v["no_switch_needed"])
        self.assertIn("第13轮起达标", str(build_components(NAME, v)))
        self.assertIn("对方层数", str(build_components(NAME, v)))

    def test_opening_missed_and_no_double_acquisition(self):
        trigger = source("进入休整", target="忍冬", elite=True, copy_by="铃兰")
        args = dict(covenant="叙拉古", layers=52, goal=100)
        v = self.run_plan(trigger, **args)
        self.assertEqual([p["final"] for p in v["options"]], [100, 88, 76, 64, 52, 52])
        first = self.run_plan(source("获得", target="忍冬", elite=True), trigger, **args)
        self.assertEqual((first["latest_switch"], first["now"]["final"]), (11, 112))
        self.assertEqual(self.run_plan(trigger, **dict(args, deadline=10))["now"]["final"], 52)

    def test_copied_trait_unnecessary_for_cap(self):
        fixed = source("休整结束", "常驻", target="涤火杰西卡", elite=True, count=8)
        copy = dict(fixed, copy_by="塞雷娅", role="上阵")
        v = self.run_plan(fixed, copy, round_no=13, deadline=15, covenant="坚守", layers=920, goal=999)
        self.assertTrue(v["no_switch_needed"])
        self.assertEqual([r["first_opening"] for r in v["options"]], [14, 14, 15, 15])
        self.assertEqual([r["lost"] for r in v["paths"][0]["rounds"]], [0, 49, 64])
        main, ledger = build_components(NAME, v)
        self.assertIn("保持原阵容", main["title"])
        self.assertIn("第14轮起达标", str(main["rows"]))
        self.assertIn("17 层溢出", ledger["note"])
        self.assertNotIn("复制", ledger["note"])

    def test_uniform_count_is_not_the_cap(self):
        v = self.run_plan(cast(True, supports=[dict(name="华法琳", elite=False)]),
                          round_no=11, deadline=15, layers=30, goal=100)
        self.assertEqual(v["sources"][0]["gains"], [23] * 4)
        self.assertTrue(v["upper_bound"])
        self.assertEqual((v["latest_switch"], v["now"]["min_casts_each"], v["options"][1]["gap"]), (11, 2, 1))
        self.assertEqual([v["now"][k] for k in ("final", "at_minimum", "one_fewer")], [122, 102, 66])
        self.assertIn("2次到102层", str(build_components(NAME, v)))
        self.assertEqual(self.run_plan(cast(), goal=40)["now"]["min_casts_each"], 0)
        self.assertNotIn("min_casts_each", self.run_plan(cast(), goal=1000)["now"])

    def test_dynamic_caps_and_parallel_grants(self):
        v = self.run_plan(cast(coach=True, count=[4, 16, 2, 7]), goal=70)
        self.assertEqual(v["sources"][0]["gains"], [16, 19, 8, 21])
        v = self.run_plan(cast(True, count=2, supports=[dict(name="华法琳", elite=True),
                                                       dict(name="阿米娅", elite=False)]), goal=136)
        self.assertEqual(v["now"]["final"], 136)
        self.assertEqual(v["possible"], [10])

    def test_total_casts_with_missing_fight_and_latest_arrival(self):
        args = dict(round_no=9, deadline=14, layers=48, goal=68, cast_budget=5, cast_limits=[2,0,1,2,2])
        v = self.run_plan(cast(), **args)
        self.assertEqual(v["latest_switch"],11)
        now, late, missed = v["now"],v["options"][2],v["options"][3]
        self.assertEqual((late["final"],late["fewest_schedule"],late["one_total_fewer"]),(68,[0,0,1,2,2],64))
        self.assertEqual((missed["final"],missed["gap"]),(64,4))
        self.assertNotIn("min_casts_total",missed)
        self.assertNotIn("min_casts_each",now)
        self.assertEqual([row["opening"] for row in next(
            p["rounds"] for p in v["paths"] if p["arrival"] == 11)], [48,48,48,52,60,68])
        table, path, distribution = build_components(NAME,v)
        self.assertIn("合计最低",table["headers"])
        self.assertIn("开战最多",table["headers"])
        self.assertEqual([r[1] for r in distribution["rows"]],["0","0","1","2","2"])
        self.assertIn("少开一次最多64层",distribution["note"])
        self.assertIn("第 11 轮",path["title"])
        short = self.run_plan(cast(),**dict(args,cast_budget=4))
        self.assertIsNone(short["latest_switch"])
        self.assertEqual((short["now"]["min_casts_total"],short["now"]["final"]),(5,64))
        self.assertIn("超出总次数限制",build_components(NAME,short)[-1]["note"])

    def test_aggregate_differs_from_same_number_each_fight(self):
        v = self.run_plan(cast(),goal=60)
        self.assertEqual((v["now"]["min_casts_each"],v["now"]["min_casts_total"]),(2,5))
        self.assertEqual((v["now"]["at_min_total"],v["now"]["one_total_fewer"]),(60,56))
        budget = self.run_plan(cast(),goal=60,cast_budget=5)
        self.assertNotIn("min_casts_each",budget["now"])
        self.assertEqual(budget["now"]["final"],60)
        limited = self.run_plan(cast(),cast_budget=7,cast_limits=[0,0,1,0])
        self.assertTrue(limited["forecast_only"])
        self.assertEqual((limited["now"]["final"],limited["now"]["cast_allocation"]),(44,[0,0,1,0]))
        self.assertNotIn("达标",str(build_components(NAME,limited)))

    def test_cannot_shift_unknown_casts_before_arrival_or_after_replacement(self):
        v = self.run_plan(dict(cast(),role="换下"), cast_budget=8,cast_limits=[1,1,1,1],goal=51)
        self.assertEqual([p["final"] for p in v["options"]],[40,44,48,52,56,56])
        self.assertTrue(v["no_switch_needed"])
        self.assertEqual(v["unchanged"]["fewest_schedule"],[1,1,1,0])
        forecast = self.run_plan(cast(),cast_budget=0)
        self.assertEqual(forecast["now"]["final"],40)
        self.assertEqual(forecast["now"]["cast_allocation"],[0,0,0,0])
        enough = self.run_plan(cast(),goal=40,cast_budget=0)
        self.assertEqual(enough["now"]["min_casts_total"],0)
        self.assertIsNone(enough["now"]["one_total_fewer"])

    def test_optimizer_replays_threshold_changes(self):
        trigger = source("进入休整","常驻",target="锡人",elite=False,copy_by="铃兰")
        v = self.run_plan(trigger,cast(conversion="投资人"),covenant="投资人",layers=95,
                          goal=119,round_no=12,cast_budget=2)
        # Front-loading both casts turns the following two payments into triples.
        self.assertEqual(v["now"]["cast_allocation"],[2,0])
        self.assertEqual(v["now"]["final"],127)
        self.assertEqual(v["now"]["min_casts_total"],1)
        self.assertEqual(v["now"]["one_total_fewer"],115)
        self.assertEqual(v["options"][1]["final"],123)
        self.assertIn("最多能到123层",build_components(NAME,v)[-1]["note"])

    def test_total_across_several_fights_keeps_single_fights_separate(self):
        self.assertTrue(relevant("三场总共开五次够叠20层吗？"))
        self.assertFalse(relevant("这一场合计要开几次才到8层？"))

    def test_reject_conflicting_cast_limits(self):
        for args in [dict(cast_limits=[1,2]),dict(cast_limits=[1,2,True,1]),dict(cast_limits=-1),
                     dict(cast_budget=-1),dict(cast_budget=True),dict(cast_budget=1.5),
                     dict(cast_budget=1,deadline=10)]:
            with self.subTest(args=args),self.assertRaises(ValueError):
                self.run_plan(cast(),**args)
        for s in (cast(count=2),source("战后",amount=8)):
            with self.assertRaises(ValueError):
                self.run_plan(s,cast_budget=3)

    def test_switch_round_receives_old_entry_not_old_end(self):
        v = self.run_plan(source("进入休整", "换下", amount=6), source("休整结束", "换下", amount=1),
                          source("进入休整", amount=2), source("战后", amount=1), goal=65)
        self.assertEqual([p["final"] for p in v["options"]], [52, 56, 60, 64, 68, 69])
        self.assertEqual(v["possible"], [14])
        self.assertTrue(v["no_switch_needed"])

    def test_earlier_is_not_always_better(self):
        v = self.run_plan(source("战后", "换下", amount=[0, 9, 0, 9]),
                          source("战后", amount=[9, 0, 9, 0]), goal=58)
        self.assertEqual(v["possible"], [10, 12, 14])
        self.assertEqual(v["options"][1]["required_per_fight"], 6)
        self.assertNotIn("required_per_fight", v["options"][-2])

    def test_counted_events_consume_local_units_not_a_total(self):
        v = self.run_plan(source("休整结束", target="安洁莉娜", elite=False, count=[0, 1, 5, 7, 2]),
                          covenant="奇迹", goal=51)
        self.assertEqual(v["now"]["final"], 51)
        v = self.run_plan(source("休整结束", target="溯光星源", elite=True, count=[1, 2, 3, 8, 50]), goal=88)
        self.assertEqual(v["sources"][0]["gains"], [0, 0, 4, 8, 36])
        self.assertEqual(v["latest_switch"], 12)
        v = self.run_plan(source("获得", target="黍", elite=False), covenant="远见", goal=44)
        self.assertEqual(v["latest_switch"], 14)

    def test_refuse_ambiguous_or_wrong_inputs(self):
        for s in [source("休整结束", target="涤火杰西卡", elite=True, count=9),
                  cast(count=True), cast(count=[2]*5), cast(count=-1), cast(conversion=[]),
                  source("战后", target="卡达", elite=True), source("战后", amount=1, count=1),
                  source("休整结束", target="涤火杰西卡", elite=False), source("进入休整", amount=-1),
                  source("获得", "常驻", amount=1), source("获得", target="角峰", elite=True),
                  source("开技", amount=6), source("进入休整", target="忍冬", elite=False),
                  source("休整结束", target="卡达", elite=False, count=2)]:
            with self.subTest(s=s), self.assertRaises(ValueError):
                self.run_plan(s, goal=70)
        for opts in [dict(goal=32, gear="未知"), dict(goal=32, deadline=8), dict(goal=50, covenant="独行"),
                     dict(goal=10, layers=1000), dict(gear="未收录", advanced=True), dict(opponent_layers=10),
                     dict(opponent_layers=50, cold_share=1.1, covenant="谢拉格", opponent_gain=0),
                     dict(goal=10, opponent_gain=1), dict(goal=True), dict(goal=50, strict=1)]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.run_plan(cast(), **opts)
        with self.assertRaises(ValueError):
            self.run_plan(cast(), cast(True), goal=75)

    def test_keep_single_battle_and_deadline_separate(self):
        self.assertFalse(relevant("金白华法琳对着开技一次叠多少层"))
        self.assertFalse(relevant("第12轮教官加上限，霍尔海雅开技几次能叠满层"))
        self.assertTrue(relevant("想在第十轮开战前凑够八十层，什么时候换？"))

    def test_investor_tier_applies_on_entry_not_placement(self):
        trigger = source("进入休整", target="忍冬", elite=True, copy_by="铃兰")
        opts = dict(covenant="叙拉古", layers=52, goal=100)
        for tier, values in [(None, [100, 88, 76, 64, 52]), (0, [148, 124, 100, 76, 52]),
                             (100, [196, 160, 124, 88, 52]),
                             ([None, None, 0, 99, 100], [148, 136, 112, 88, 52])]:
            v = self.run_plan(trigger, **opts, investor=tier)
            self.assertEqual([o["final"] for o in v["options"][:-1]], values)
        v = self.run_plan(trigger, **opts, investor=80)
        self.assertEqual(v["latest_switch"], 12)
        detail = build_components(NAME, v)[-1]
        self.assertEqual([r[-2] for r in detail["rows"]], ["12＋12", "12＋12"])

    def test_investor_uses_distinct_acquisition_and_prep_snapshots(self):
        buy = source("获得", target="忍冬", elite=False)
        repeat = source("进入休整", target="忍冬", elite=False, copy_by="铃兰")
        fixed = source("休整结束", "常驻", amount=3)
        v = self.run_plan(buy, repeat, fixed, covenant="叙拉古", layers=50, goal=80,
                          round_no=13, investor=99, investor_buy=[99, 100])
        self.assertEqual([s["final"] for s in v["options"]], [80, 74, 56])
        self.assertEqual(v["paths"][0]["rounds"][-1]["enter"], 12)
        self.assertEqual(v["paths"][1]["rounds"][-1]["acquire"], 18)

    def test_crossing_100_does_not_change_the_current_repeat(self):
        trigger = source("进入休整", target="锡人", elite=False, copy_by="铃兰")
        opts = dict(covenant="投资人", layers=96, goal=116, round_no=12)
        v = self.run_plan(trigger, **opts)
        self.assertEqual([s["final"] for s in v["options"]], [116, 104, 96, 96])
        trace = [t for r in v["paths"][0]["rounds"] for t in r.get("triggers", [])]
        self.assertEqual([(t["investor"], t["gains"]) for t in trace], [(96, [4, 4]), (104, [4, 4, 4])])
        self.assertEqual(build_components(NAME, v)[2]["rows"][1][-2:], ["4＋4＋4", "+12"])

    def test_order_and_new_acquisition_before_end_of_prep(self):
        start = source("进入休整", "常驻", target="锡人", elite=False, copy_by="铃兰")
        strong = dict(start, elite=True)
        opts = dict(covenant="投资人", layers=96, goal=128, round_no=13)
        self.assertEqual(self.run_plan(start, strong, **opts)["now"]["final"], 128)
        self.assertEqual(self.run_plan(strong, start, **opts)["now"]["final"], 124)
        # A late purchase follows the entry gains even if listed first.
        buy = source("获得", target="锡人", elite=True)
        v = self.run_plan(buy, start, **opts)
        self.assertEqual(v["options"][1]["final"], 128)
        v = self.run_plan(source("休整结束", amount=4), buy, **dict(opts, round_no=14))
        self.assertEqual(v["now"]["final"], 116)

    def test_search_replays_tiers_when_battle_rate_changes(self):
        trigger = source("进入休整", "常驻", target="锡人", elite=False, copy_by="铃兰")
        opts = dict(covenant="投资人", layers=95, goal=112, round_no=13)
        v = self.run_plan(trigger, source("战后", amount=3), **opts)
        self.assertEqual(v["now"]["final"], 106)
        self.assertEqual(v["now"]["required_per_fight"], 5)
        # Giving 4 more stacks stays below the trigger threshold. Giving 5 reaches it.
        for rate, want in [(4, 107), (5, 112), (6, 113)]:
            self.assertEqual(self.run_plan(trigger, source("战后", amount=rate), **opts)["now"]["final"], want)
        cast_source = cast(conversion="投资人")
        v = self.run_plan(trigger, cast_source, **opts)
        self.assertEqual((v["now"]["min_casts_each"], v["now"]["at_minimum"], v["now"]["one_fewer"]),
                         (2, 115, 107))

    def test_progressive_acquisition_uses_shared_counter_per_individual_trigger(self):
        a = source("进入休整", target="角峰", elite=False, copy_by="铃兰", prior_triggers=4)
        opts = dict(covenant="谢拉格", layers=61, goal=100, investor=99, round_no=11)
        v = self.run_plan(a, **opts)
        self.assertEqual([s["final"] for s in v["options"]], [103, 87, 72, 61, 61])
        self.assertEqual([row[-2] for row in build_components(NAME, v)[2]["rows"]], ["5＋6", "7＋8", "8＋8"])
        b = dict(a, elite=True)
        v = self.run_plan(a, b, **opts)
        self.assertEqual(v["paths"][0]["rounds"][1]["enter"], 26)
        self.assertEqual(v["paths"][0]["rounds"][2]["enter"], 32)
        self.assertEqual(v["options"][2]["final"], 87)
        with self.assertRaises(ValueError):
            self.run_plan(a, dict(b, prior_triggers=6), **opts)

    def test_schedules_reject_unknown_or_inconsistent_fields(self):
        a = source("获得", target="忍冬", elite=False)
        for opts in [dict(investor=-1), dict(investor=[99, 100]), dict(investor=True), dict(investor_buy=1000)]:
            with self.assertRaises(ValueError):
                self.run_plan(a, covenant="叙拉古", goal=100, **opts)
        for bad in [dict(a, prior_triggers=0), dict(a, copy_by="铃兰")]:
            with self.assertRaises(ValueError):
                self.run_plan(bad, covenant="叙拉古", goal=100)
        with self.assertRaises(ValueError):
            self.run_plan(source("战后", amount=2), goal=110, investor=99)
        with self.assertRaises(ValueError):
            self.run_plan(source("获得", target="锡人", elite=False), covenant="投资人", goal=100, investor=30)

    def test_only_known_investor_tiers_appear_in_the_table(self):
        s = source("进入休整", target="忍冬", elite=False, copy_by="铃兰")
        v = self.run_plan(s, covenant="叙拉古", layers=40, round_no=12, investor=[None, "未满百", "已满百"])
        self.assertEqual(v["now"]["final"], 70)
        self.assertEqual([row[2] for row in build_components(NAME, v)[2]["rows"]], ["未满百", "已满百"])
        with self.assertRaises(ValueError):
            self.run_plan(s, covenant="叙拉古", investor="还不确定")

    def test_plain_forecast_has_no_invented_deadline_threshold(self):
        trigger = source("进入休整", target="锡人", elite=False, copy_by="铃兰")
        v = self.run_plan(trigger, covenant="投资人", layers=96, round_no=12)
        self.assertIsNone(v["now"]["reached"])
        self.assertIsNone(v["possible"])
        self.assertIsNone(v["no_switch_needed"])
        self.assertEqual(v["now"]["final"], 116)
        table, path, detail = build_components(NAME, v)
        self.assertEqual(table["rows"][0], ["第12轮", "116", "+20层"])
        self.assertIn("相比不换", table["headers"])
        self.assertNotIn("达标", str(table))
        self.assertEqual(path["rows"][-1][-2], "116")
        self.assertEqual(len(detail["rows"]), 2)

    def test_plain_forecast_of_unknown_casts_only_gives_a_ceiling(self):
        v = self.run_plan(cast())
        self.assertTrue(v["upper_bound"])
        self.assertEqual(v["now"]["final"], 72)
        self.assertNotIn("min_casts_each", v["now"])
        self.assertNotIn("每战最低", str(build_components(NAME, v)))
        for bad in (dict(strict=True), dict(opponent_gain=1), dict(cold_share=.9), dict(increment_only=True)):
            with self.assertRaises(ValueError):
                self.run_plan(cast(), **bad)
