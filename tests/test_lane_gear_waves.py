"""Multi-wave item timing. No model calls or message transport."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes as codes, lane_defense, lane_gear as gear, lane_waves, methods
from stronghold import normal_defense as defense
from stronghold.assistant import _computed_cases, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES
from stronghold.group_help import help_text
from stronghold.report_components import build_components
from stronghold.report_html import report_html_pages
from tests.test_board_loadout import FIRST, TOKEN, text


DAGGER = "金炎国短刀"
WATCH = "金可靠怀表"


def args(**changes):
    return {**dict(code=TOKEN, loose=[DAGGER, WATCH], round_no=5, trials=2,
                   wave_seeds=[1, 2, 4], max_leaks=8), **changes}


class WaveGear(unittest.TestCase):
    def test_validate_waves_and_charge_all_kits_before_fighting(self):
        with patch.object(defense, "simulate") as simulate:
            for case in (dict(wave_count=3), dict(wave_seed=1), dict(kinds=["飞行","隐匿"]),
                         dict(wave_seeds=[2]), dict(wave_seeds=[1,1]), dict(wave_seeds=[1,True]),
                         dict(wave_seeds=[0,2]), dict(wave_seeds=[1,2,3,4,5,6,7])):
                with self.subTest(case=case), self.assertRaises(ValueError):
                    gear.run(None, args(**case))
            with self.assertRaisesRegex(ValueError, "369.*360"):
                gear.run(None, args(trials=3))
            simulate.assert_not_called()

        stage, board, layers = codes.read(TOKEN)
        kits = gear._settings(args(), None, None)[2]
        roster = [dict(wave_seed=i, seconds=100+i) for i in (1,2,4)]
        layout = dict(stage_id="act3autochess_m04", moves=kits, board=board, roster=roster[0])
        with patch.object(lane_waves, "_preview", return_value=(stage, roster, layout)), \
                patch.object(gear, "check_scale", side_effect=ValueError("额度")) as charge:
            with self.assertRaisesRegex(ValueError, "额度"):
                gear.run(None, args())
            charge.assert_called_once_with(246, 104)
            layout["moves"] = kits[::-1]
            with self.assertRaisesRegex(ValueError, "穿戴顺序"):
                gear.run(None, args())
            self.assertEqual(charge.call_count, 1)

    def test_worst_before_total_but_single_wave_stays_unchanged(self):
        stage, board, layers = codes.read(TOKEN)
        rows = [dict(give=[], keep=[WATCH], leaks=[0,4,0,0]),
                dict(give=[["锏",WATCH]], keep=[], leaks=[2,2,2,2])]
        self.assertEqual(gear._rank(rows, 3, board, stage, layers)["best"]["give"], [])
        robust = gear._rank(rows, 4, board, stage, layers, robust=True)
        self.assertEqual(robust["best"]["worst"], 2)
        self.assertEqual(robust["minimum"]["give"], [])
        self.assertEqual(robust["minimum"]["keep"], [WATCH])

    def test_at_most_one_choice_per_wave_not_per_combat_seed(self):
        stage, board, layers = codes.read(TOKEN)
        kits = [dict(give=[], keep=[WATCH]), dict(give=[["锏",WATCH]], keep=[])]
        waves = [dict(wave_seed=i) for i in (1,4)]
        matrix = [[[0,4],[3,0]],[[2,1],[4,0]]]
        r = gear._wave_plans(waves, kits, matrix, board, stage, layers, 2, False)
        self.assertIsNone(r["one_early"])
        self.assertEqual([w["best"]["leaks"] for w in r["waves"]], [[3,0],[2,1]])
        self.assertEqual(r["adaptive_worst"], 3)
        self.assertFalse(r["adaptive_pass"])
        self.assertEqual(r["gap"], 1)
        # Both fixed plans have worst 4 and total 7. Equipping gives two perfect runs.
        self.assertEqual(r["best"]["leaks"], [3,0,4,0])
        self.assertEqual(r["hardest"], [4])
        self.assertIsNone(r["waves"][0]["minimum"])

    def test_same_wearer_order_is_binding_but_other_wearer_is_independent(self):
        first = ["灵知",DAGGER]
        same = ["灵知",WATCH]
        other = ["耶拉",WATCH]
        self.assertIsNone(gear._second_item(first, dict(give=[same,first])))
        self.assertEqual(gear._second_item(first, dict(give=[first,same])), [same])
        self.assertEqual(gear._second_item(first, dict(give=[other,first])), [other])
        self.assertEqual(gear._second_item(first, dict(give=[first,first])), [first])
        self.assertEqual(gear._second_item(first, dict(give=[first])), [])
        self.assertIsNone(gear._second_item(first, dict(give=[])))

    def test_first_item_is_irreversible_and_second_can_stay_unused(self):
        stage, board, layers = codes.read(TOKEN)
        first, other = ["灵知",DAGGER], ["灵知",WATCH]
        kits = [dict(give=[],keep=[DAGGER,WATCH]), dict(give=[first],keep=[WATCH]),
                dict(give=[other],keep=[DAGGER]), dict(give=[first,other],keep=[]),
                dict(give=[other,first],keep=[])]
        waves = [dict(wave_seed=i) for i in (1,4)]
        matrix = [[[5],[1],[4],[1],[4]],[[5],[5],[4],[2],[0]]]
        r = gear._wave_plans(waves, kits, matrix, board, stage, layers, 1, True)
        early = r["one_early"]
        self.assertEqual(early["first"]["give"], [first])
        self.assertEqual([s["extra"] for s in early["steps"]], [[],[other]])
        self.assertEqual((early["worst"],r["adaptive_worst"]), (2,1))
        self.assertFalse(early["passed"])
        self.assertTrue(r["adaptive_pass"])
        self.assertEqual(r["minimum"], None)
        self.assertEqual(r["waves"][1]["best"]["give"], [other,first])

    def test_missing_leaks_and_changed_roster_abort_comparison(self):
        k = dict(give=[],keep=[WATCH])
        waves = [dict(wave_seed=i, seconds=120, template="t") for i in (7,8)]
        layout = dict(stage_id="act3autochess_m04", moves=[k], board=[], tiles=[])
        def trace(w):
            return dict(layout, roster=w, wave="t", seconds=120,
                        cases=[dict(move=k, runs=[dict(seed=3,leaks=2),dict(seed=4,leaks=0)])])
        for change in (dict(roster=waves[1]), dict(cases=[]), dict(moves=[]),
                       dict(cases=[dict(move=k,runs=[dict(seed=4,leaks=0)])]),
                       dict(cases=[dict(move=k,runs=[dict(seed=3,leaks=True),dict(seed=4,leaks=0)])])):
            bad = {**trace(waves[0]),**change}
            with self.subTest(change=change), patch.object(defense,"simulate",
                    return_value=dict(traces=[bad,trace(waves[1])])), self.assertRaises(ValueError):
                lane_waves._measure(None, {}, layout, waves, [3,4])

    def test_supplied_board_and_existing_loadout_are_kept(self):
        a = args()
        del a["code"]
        choices = gear.apply_question(a, text(FIRST), {}, None)
        payload, _, kits, _ = gear._settings(a, None, choices)
        self.assertEqual(payload["layers"], {"谢拉格":190})
        self.assertTrue(all(all(name != "锏" for name,_ in k["give"]) for k in kits))
        cards = methods.recommend("先穿一件，看怪再穿另一件", dict(patch="1.0.1",season="卫戍协议·规程",sequence="Ⅰ"),{gear.NAME})
        self.assertEqual([c.tool for c in cards], [gear.NAME])
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn("先穿一件", help_text(scheme, topic="ask"))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class RealWaveGear(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_multi_wave_assignment_and_board_replay(self):
        request = args(wearers=["锏","耶拉","灵知"])
        r = run_local_tool(gear.NAME, request, battle_engine=self.engine)
        json.dumps(r, allow_nan=False)
        self.assertEqual((r["count"], r["simulations"]), (19,114))
        self.assertEqual((r["best"]["worst"], r["best"]["total"]), (11,57))
        self.assertEqual(r["best"]["give"], [["锏",WATCH]])
        self.assertEqual((r["adaptive_worst"], r["adaptive_pass"], r["gap"]), (8,True,3))
        self.assertEqual((r["passed"], r["minimum"]), (0,None))
        early = r["one_early"]
        self.assertEqual(early["first"]["give"], [["灵知",DAGGER]])
        self.assertEqual([s["extra"] for s in early["steps"]], [[[n,WATCH]] for n in ("耶拉","灵知","锏")])
        self.assertEqual([s["result"]["leaks"] for s in early["steps"]], [[8,8],[8,8],[7,8]])
        self.assertEqual([s["wave_seed"] for s in early["steps"]], [1,2,4])
        self.assertTrue(early["passed"])
        self.assertEqual(early["worst"], 8)
        _,keys = _computed_cases(gear.NAME,json.dumps(request),r,timeline_required=False,window_required=False)
        self.assertEqual(len(keys), 57)
        self.assertEqual(len(gear.case_keys(r)), 57)
        tabs = build_components(gear.NAME, r)
        self.assertEqual(len(tabs), 3)
        html = "".join(report_html_pages("穿装备", "", tabs, "", compact=True))
        for label in ("变异巨岩蛛","弧光锋卫","深池重甲卫士","金可靠怀表","先穿一件","最差一场少漏 3 只"):
            self.assertIn(label,html)
        plan = early["steps"][0]["result"]
        stage, units, layers = codes.read(plan["code"])
        replay = lane_defense.run(self.engine, dict(stage=stage,units=units,layers=layers,round_no=5,
                                                  wave_seed=1,seed=1,trials=2))
        self.assertEqual(replay["original"]["leaks"], plan["leaks"])

    def test_auto_selection_and_no_capacity(self):
        k = args(code=FIRST, wearers=["锏"], trials=1, max_leaks=999)
        del k["wave_seeds"]
        r = gear.run(self.engine, dict(k, wave_count=2))
        self.assertIsNone(r["one_early"])
        self.assertEqual((r["count"],r["passed"],r["simulations"]), (1,1,2))
        self.assertEqual(r["minimum"]["give"], [])
        self.assertEqual(r["minimum"]["keep"], [DAGGER,WATCH])
        self.assertEqual(r["original"]["code"],r["best"]["code"])
        self.assertIn("没有可用空位",str(build_components(gear.NAME,r)))
        self.assertEqual(codes.read(r["best"]["code"])[2],{"谢拉格":190})
