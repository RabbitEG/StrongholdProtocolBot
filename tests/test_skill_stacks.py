"""Offline checks of the Regimen I activation-count model, including independent caps."""

import json
import unittest

from stronghold.assistant import Assistant, run_local_tool
from stronghold.providers import ModelTurn, ToolCall
from stronghold.routing import Topic
from stronghold.store import KnowledgeStore
from tests.test_assistant import FixedRouter, SampleStore, TracingProvider

TOOL = "calculate_skill_stacks"


class Roster(SampleStore):
    def roster(self):
        rows = [
            (
                "霍尔海雅",
                ["奥术", "精准"],
                "<战斗中>每次开启技能时使自身已激活的盟约层数+4（每场战斗至多叠加8层）",
                "<战斗中>每次开启技能时使自身已激活的盟约层数+8（每场战斗至多叠加16层）",
            ),
            (
                "华法琳",
                ["灵巧", "聚合"],
                "<战斗开始时>使身前一格干员获得特质“<开启技能时>使自身已激活的盟约层数+1（每回合至多叠加7层）”",
                "<战斗开始时>使身前一格干员获得特质“<开启技能时>使自身已激活的盟约层数+2（每回合至多叠加14层）”",
            ),
            ("凛御银灰", ["谢拉格", "灵巧"], "", "<战斗中>自身及身前一格【谢拉格】【灵巧】干员每场战斗的叠层上限+150%"),
            ("阿米娅", ["奇迹"], "<战斗中>身前一格干员提升盟约层数时，每次提升的层数额外+1（不受叠层上限影响）",
             "<战斗中>身前一格干员提升盟约层数时，每次提升的层数额外+2（不受叠层上限影响）"),
            ("Mon3tr", ["协防干员"], "", "<战斗中>周围八格干员每场战斗的叠层上限+60%"),
            ("空弦", ["精准", "远见"], "", "<进入休整期时>使自身及身前一格干员已激活的盟约层数+6"),
            (
                "陨星",
                ["迅捷", "灵巧"],
                "",
                "<战斗中>每次开启技能时使已激活的【迅捷】【灵巧】层数+2（每回合至多叠加4层）",
            ),
        ]
        return [
            {"names": [name], "covenants": tags, "initial_trait": initial, "elite_trait": elite, "revision": 456741}
            for name, tags, initial, elite in rows
        ]


def case(target="霍尔海雅", **kwargs):
    return {
        "target": target,
        "elite": True,
        "covenant": "灵巧",
        "conversion": "灵巧",
        "coach": 15,
        "supports": [
            {"name": name, "elite": elite}
            for name, elite in [
                ("华法琳", True),
                ("华法琳", False),
                ("凛御银灰", True),
                ("阿米娅", True),
                ("Mon3tr", True),
            ]
        ],
        **kwargs,
    }


def calculate(*items, store=None):
    return run_local_tool(TOOL, {"cases": list(items)}, store=store or Roster())["cases"]


class StackingTest(unittest.TestCase):
    def test_only_activation_stacks_use_the_required_tool(self):
        from stronghold.skill_stacks import asks_for_skill_stacks

        for text in ["坚雷的+15，分成几次技能", "白华法琳对着转灵巧陨星，叠满要开几次技能"]:
            self.assertTrue(asks_for_skill_stacks(text))
        for text in ["第十五回合空弦的伤害能反超吗", "蓄力天赋开几次技能叠满", "华法琳刷新概率多少"]:
            self.assertFalse(asks_for_skill_stacks(text))

    def test_cap_is_per_trait_and_time_is_simultaneous(self):
        heyak, archet = calculate(case(checkpoints=[1, 7, 8, 9, 30, 37, 38]), case("空弦"))
        self.assertEqual((heyak["max_stacks"], archet["max_stacks"]), (313, 230))
        for result in (heyak, archet):
            self.assertEqual(result["casts_to_cap"], 37)
            self.assertEqual(result["cap_percent"], 210)
            self.assertEqual(result["amiya_per_gain"], 2)
        self.assertEqual(
            sorted((r["base_cap"], r["scaled_cap"], r["cap"], r["casts"], r["extra"]) for r in heyak["sources"]),
            [(7, 22, 37, 37, 74), (14, 44, 59, 30, 60), (16, 50, 65, 9, 18)],
        )
        self.assertEqual(heyak["without_coach"]["max_stacks"], 218)
        self.assertEqual(archet["without_coach"]["max_stacks"], 154)
        curve = {point["casts"]: point["stacks"] for point in heyak["checkpoints"]}
        self.assertEqual([curve[t] for t in [1, 7, 8, 9, 30, 37, 38]], [17, 119, 136, 146, 292, 313, 313])
        self.assertEqual(archet["rest_self"], 6)

    def test_white_heyak_and_one_granted_trait_without_buffs(self):
        two = case()["supports"][:2]
        cases = calculate(
            *(case(elite=False, conversion="", covenant="精准", coach=0, supports=[support]) for support in two)
        )
        self.assertEqual([(c["casts_to_cap"], c["max_stacks"]) for c in cases], [(7, 22), (7, 15)])

    def test_trigger_restriction_placement_and_ambiguous_last_hit(self):
        gold = case()["supports"][0]
        archet, meteor = calculate(
            case("空弦", coach=7, supports=[gold, gold]),
            case("陨星", conversion="奥术", covenant="奥术", coach=0, supports=[gold]),
        )
        self.assertEqual((archet["max_stacks"], archet["casts_to_cap"]), (20, 10))
        self.assertEqual(archet["sources"][0]["cap"], 21)
        self.assertEqual(meteor["max_stacks"], 14)
        self.assertEqual(len(meteor["sources"]), 1)
        with self.assertRaises(ValueError):
            calculate(case(supports=case()["supports"] + [gold]))
        with self.assertRaises(ValueError):
            calculate(case(conversion=""))
        with self.assertRaises(ValueError):
            calculate(case(checkpoints=[-1]))
        with self.assertRaises(ValueError):
            calculate(case(supports=[{"name": "未知", "elite": True}]))

    def test_actual_database_and_unseen_unit(self):
        store = KnowledgeStore()
        if not store.status().get("available"):
            self.skipTest("No local game snapshot")
        a, b, c = calculate(case(), case("空弦"), case("云迹", conversion="", supports=[], coach=0), store=store)
        self.assertEqual([(x["max_stacks"], x["casts_to_cap"]) for x in [a, b, c]], [(313, 37), (230, 37), (12, 2)])


class StackingFlowTest(unittest.IsolatedAsyncioTestCase):
    async def test_replacement_must_recompute_new_target_and_keep_explicit_cap_and_grants(self):
        def batch(identifier, item):
            return ModelTurn("", [ToolCall(TOOL, json.dumps({"cases": [item]}), identifier)], [])

        provider = TracingProvider(
            [
                batch("a", case()),
                ModelTurn("霍尔海雅 313 层。", [], []),
                batch("b", case()),
                ModelTurn("仍按霍尔海雅计算。", [], []),
                batch("c", case("空弦", coach=0)),
                ModelTurn("漏了策略。", [], []),
                batch("d", case("空弦", supports=case()["supports"][1:])),
                ModelTurn("少了精锐。", [], []),
                batch("e", case("空弦")),
                ModelTurn("换人后为 230 层。", [], []),
            ]
        )
        assistant = Assistant(
            provider,
            Roster(),
            router=FixedRouter(Topic.STRONGHOLD),
            public_search=False,
            require_numeric_workflow=True,
            battle_engine=object(),
        )
        await assistant.answer("金白ff0对着转灵巧雅雅，坚雷给15层，银灰阿米娅和m3都在，要开几次技能叠满", "g", "u")
        reply = await assistant.answer("把雅雅换成空弦，其他不变，重新算一次", "g", "u")
        self.assertIn("230", reply)
        self.assertIn(TOOL, provider.requests[2]["instructions"])
        self.assertIn("空弦", provider.requests[4]["instructions"])

    async def test_unrelated_calculation_does_not_unlock_bad_answer(self):
        args = {"cases": [case()]}
        provider = TracingProvider(
            [
                ModelTurn("", [ToolCall("evaluate_covenant", '{"covenant":"灵巧","layers":0}', "a")], []),
                ModelTurn("只看本体，8 次叠满。", [], []),
                ModelTurn("", [ToolCall(TOOL, json.dumps(args), "b")], []),
                ModelTurn("按社区模型，第 37 次开技叠满，新增 313 层。", [], []),
            ]
        )
        assistant = Assistant(
            provider,
            Roster(),
            router=FixedRouter(Topic.STRONGHOLD),
            public_search=False,
            allow_python=True,
            require_numeric_workflow=True,
        )
        reply = await assistant.answer(
            "银灰阿米娅金白ff0对着转灵巧雅雅，还有m3，坚雷策略给15层，除了白ff0所有人都精二，叠满多少层，要开几次技能",
            "g",
            "u",
        )
        self.assertIn("313", reply)
        self.assertIn(TOOL, provider.requests[2]["instructions"])
        self.assertTrue(any(TOOL == tool["name"] for tool in provider.requests[0]["tools"]))
        self.assertIn("313", str(provider.requests[-1]["history"]))
