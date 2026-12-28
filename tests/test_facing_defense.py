"""Fixed-tile direction search and portable boards in synthetic group questions."""
import json
import os
import unittest
from unittest.mock import patch

from stronghold import board_codes, facing_defense as face, normal_defense as ordinary
from stronghold.assistant import Assistant, run_local_tool
from stronghold.battle_engine import BattleEngine
from stronghold.report_components import build_components
from stronghold.report_html import _blocks
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_codes import TEAM, TOKEN
from tests.test_metric_routing import call, reply
from tests.test_normal_defense import team
from tests.test_route_paths import response


def scenario(**overrides):
    stage, units = board_codes.decode(TOKEN)
    return dict(dict(stage=stage, round_no=5, units=units, max_turns=2, turn=["锏", "灵知"], trials=3,
                     max_leaks=9), **overrides)


class FacingChecks(unittest.TestCase):
    def test_number_of_changes_and_no_move_on_tie(self):
        payload, _, changes, target = face._settings(scenario(turn=TEAM), None, None)
        self.assertEqual(len(changes), 1+5*3+10*9)
        self.assertEqual(len({str(x) for x in changes}), len(changes))
        self.assertEqual(len(face._settings(scenario(turn=TEAM, max_turns=1), None, None)[2]), 16)
        sample = face._rank(payload["units"], [([], [1,0]), ([["灵知","UP"]], [0,1])], target)
        self.assertFalse(sample["best"]["changes"])
        self.assertFalse(sample["minimum"]["changes"])
        self.assertEqual(len(sample["by_count"]), 2)

    def test_bad_requests_fail_before_spending(self):
        with patch("stronghold.normal_defense.simulate") as worker:
            for bad in (dict(turn=["灵知","灵知"]), dict(turn=["初雪"]), dict(turn=None), dict(turn=[]),
                        dict(max_turns=True), dict(max_turns=0), dict(max_leaks=-1), dict(max_leaks=1.1),
                        dict(move=["角峰"]), dict(facing=[]), dict(trials=4,turn=TEAM),
                        dict(units=[dict(name="重岳")]), dict(round_no=14)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    face.run(None, scenario(**bad))
            worker.assert_not_called()

    def test_preflight_charge_and_mismatched_batches(self):
        layout = dict(moves=[None], seconds=110, stage_id="04", wave="w")
        with patch("stronghold.normal_defense.simulate", return_value=dict(layout)), \
                patch("stronghold.facing_defense.check_scale", side_effect=ValueError("余额")) as reserve:
            with self.assertRaisesRegex(ValueError,"余额"):
                face.run(None, scenario(turn=TEAM))
            reserve.assert_called_once_with(318,110)
        with patch("stronghold.normal_defense.simulate", side_effect=[dict(layout),dict(layout, wave="next")]):
            with self.assertRaisesRegex(ValueError,"波次"):
                face.run(None, scenario())

    def test_copy_context_without_overwriting_a_new_direction(self):
        stage, units = board_codes.decode(TOKEN)
        line = board_codes.context(stage, units, "本题")
        data = board_codes.supplied("第四轮\n"+line)
        self.assertFalse(board_codes.supplied(line.replace("精锐锏","精锐不存在")))
        args = dict(units=[dict(name="锏", dir="DOWN"),dict(name="野鬃")])
        explicit = board_codes.fill_defaults(args,[args["units"]], data["本题"], {})
        self.assertEqual(args["stage"],4)
        self.assertEqual(explicit["锏"],(3,))
        self.assertEqual(args["units"][0],dict(units[1],dir="DOWN"))
        self.assertEqual(args["units"][1],units[4])

    def test_same_name_on_two_boards_has_independent_skills(self):
        st,units = board_codes.decode(TOKEN)
        a = board_codes.context(st,units,"甲队")
        for skill in (None,1):
            changes = board_codes.parse(st,["锏"],["C3上S1" if skill else "C3上"])
            b = board_codes.context(st,changes,"乙队")
            sides = board_codes.supplied(a+"\n"+b)
            args = dict(round_no=5,plans=[dict(label="两路",a=team(*TEAM),b=team("锏"))])
            choices = ordinary.apply_boards(args,sides,{"锏":(3,)})
            out = ordinary._payload(args,{"锏":(2,)},choices)
            p = out["plans"][0]
            self.assertEqual(p["a"][1],units[1])
            self.assertEqual(p["b"][0],dict(changes[0],skill=skill or 2))


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class FacingEngine(unittest.TestCase):
    def test_minimum_turn_and_best_mean_are_separate(self):
        result = run_local_tool(face.NAME, scenario(), battle_engine=BattleEngine.configured())
        self.assertEqual((result["count"], result["simulations"], len(face.case_keys(result))), (16,48,16))
        self.assertEqual(result["original"]["leaks"],[10,8,10])
        self.assertEqual(result["minimum"]["leaks"],[9,9,9])
        self.assertEqual(result["minimum"]["changes"],[dict(name="灵知",cell="B2",before="RIGHT",after="UP")])
        self.assertEqual(result["by_count"][1]["best"]["leaks"],[10,8,8])
        self.assertEqual(result["best"]["leaks"],[8,8,8])
        self.assertEqual([c["name"] for c in result["best"]["changes"]],["锏","灵知"])
        table, chart = build_components(face.NAME,result)
        self.assertEqual(table["rows"][-1][:2],["最少改动","B2灵知↑"])
        markup = _blocks([chart])[0].markup
        self.assertIn('class="destination">4↑',markup)
        self.assertIn("<th>B</th>",markup)
        self.assertEqual(markup.count('class="destination"'),1)

    def test_second_map_and_unreachable_goal(self):
        units = board_codes.parse(3,["歌蕾蒂娅","赫拉格","初雪","乌啾"],["C2右*S2","D6上","A4左","B7右"])
        r = face.run(BattleEngine.configured(),dict(stage=3,round_no=4,units=units,turn=["赫拉格"],seed=55,wave_seed=30))
        self.assertEqual(r["count"],4)
        self.assertEqual((r["original"]["leaks"],r["best"]["leaks"]),([3],[2]))
        self.assertIsNone(r["minimum"])
        self.assertEqual(r["best"]["changes"][0]["after"],"RIGHT")
        self.assertIn("未全达标", build_components(face.NAME,r)[1]["title"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class FacingChat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_frozen_board_reaches_the_real_engine(self):
        router = TopicRouter(mode="model", model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(face.NAME,round_no=4,units=team(*TEAM),turn=["锏"],trials=3),
            reply("在图04改 B4 的锏，朝左改成朝下。三场原本漏1、3、3只，转向以后全守住了。只算本路。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team save 雪队 "+" ".join(TEAM))
            await self.post("/team board 04 雪队 C5 B4左*S3 D2 B2 C7")
            self.assertIn(TOKEN,self.last())
            await self.post("/ask -队 "+TOKEN+" 第4轮原格不动，只转锏一人，试三个种子，朝哪能不漏？")
            self.assertIn("全守住",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        first, last = provider.requests
        self.assertIn(face.NAME,{t["name"] for t in first["tools"]})
        data = json.loads(next(row["output"] for row in reversed(last["history"])
                               if row.get("call_id")==face.NAME and "output" in row))
        self.assertFalse(data["auto_stage"])
        self.assertFalse(any(u["auto"] for u in data["board"]))
        self.assertTrue(data["board"][1]["elite"])
        self.assertEqual(data["board"][1]["skill"],3)
        self.assertEqual(data["original"]["leaks"],[1,3,3])
        self.assertEqual(data["minimum"]["leaks"],[0,0,0])
