"""Public positions on regular maps. Synthetic QQ events and a temporary database."""
from contextlib import closing
import unittest

from stronghold import board_codes as board, team_codes
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command, usage_for
from stronghold.normal_defense import STAGES
from stronghold.saved_teams import _operators
from stronghold.reinforcements import REINFORCEMENTS
from tests import test_match_selection as harness
from tests.test_qq import MEMBER


TEAM = "角峰 锏 耶拉 灵知 野鬃".split()
CELLS = "C5 B4左*S3 D2 B2 C7".split()
TOKEN = "B1.ARZBMAECBQPGKHAAKEFAA7YYADHXK"


class Placement(unittest.TestCase):
    def test_round_trip_for_all_members_and_lengths(self):
        self.assertEqual(set(board.TILES), set(STAGES))
        choices = sorted(_operators() - REINFORCEMENTS.keys())
        for k in range(len(choices)):
            for size in range(1, 9):
                names = (choices*2)[k:k+size]
                cells = "B2右 B3↓ B4左精s1 B5上*S2 B6 B7* C2 C3".split()[:size]
                units = board.parse(4, names, cells)
                t = board.encode(4, units)
                self.assertEqual(board.decode(t.lower()), (4,units))
                self.assertLessEqual(len(t), 47)
        self.assertEqual(board.encode(4, board.parse(4, TEAM, CELLS)), TOKEN)
        self.assertEqual(board.decode(TOKEN)[1][1], dict(name="锏", elite=True, dir="LEFT", skill=3, row=11, col=5))
        for scheme in COMMAND_SCHEMES.values():
            cmd = parse_group_command(scheme.prefix + "ask -队 " + TOKEN + " 第5轮呢", scheme)
            self.assertEqual(board.decode(cmd.team), board.decode(TOKEN))
            self.assertIn("board 04", usage_for("/team", scheme))

    def test_validate_geometry_overrides_and_skills(self):
        self.assertEqual(board.parse(3, ["歌蕾蒂娅"], ["C2"])[0]["row"], 10)
        for stage, names, cells in [(3, ["角峰"], ["C2"]), (4, ["灵知"], ["A5"]), (8, ["锏"], ["B4"]),
                (4, ["灵知","锏"], ["C4","C4左"]), (4, ["野鬃"], ["B4*S3"]), (4, ["重岳"], ["B4"]),
                (4, ["锏"], ["B4*2"]), (4, ["锏"], ["B4","B3"]), (4, ["锏"], ["B0"]),
                (4, ["灵知","灵知"], ["B2","B3"]), (4, ["初雪"], ["C2(2)"])]:
            with self.subTest(stage=stage, names=names, cells=cells), self.assertRaises(ValueError):
                board.parse(stage,names,cells)
        for token in (TOKEN[:-1], TOKEN+"A", TOKEN.lower()+"\n", "B2."+TOKEN[3:], "B1."+"A"*45,
                      "B1.AAAAAAAAAA", TOKEN[:-1]+"A", "B1.ABCDEFGHI0", "B1.测试", "B1.//////////"):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, "棋盘码"):
                board.decode(token)


class Share(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def test_two_players_and_two_formations(self):
        other = MEMBER+1
        await self.send("/team save 私名 " + " ".join(TEAM))
        self.assertIn("没有可用格", await self.send("/team board 04"))
        cmd = "/team board 04 私名 " + " ".join(CELLS)
        self.assertIn("还没有", await self.send(cmd,other))
        msg = await self.send(cmd)
        self.assertNotIn("私名", msg)
        self.assertEqual(msg.splitlines()[0], TOKEN)
        self.assertEqual(msg, await self.send("/team board "+TOKEN,other))
        await self.send("/team set 私名 角峰")
        code = team_codes.encode(["耶拉","锏"])
        second = (await self.send("/team board 4 "+code+" C7 D2上",other)).splitlines()[0]
        await self.send("/ask -队 "+TOKEN+" -对照 "+second+" 第五轮联防",other)
        text = self.asked[-1][0]
        self.assertIn("精锐锏 S3在第11行第5列朝左", text)
        self.assertIn("乙队普通轮战场04", text)
        self.assertIn("初始锏在第9行第3列朝上", text)
        self.assertNotIn("B1.", text)
        await self.send("/follow -队 "+TOKEN+" -换 锏=初雪 只转一人",other)
        self.assertIn("精锐初雪在第11行第5列朝左", self.asked[-1][0])
        self.assertNotIn("S3", self.asked[-1][0])
        self.assertEqual(self.asked[-1][1],"follow")
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM player_teams").fetchone()[0],1)
        self.assertIn("精锐锏 S3",await self.send("/team board "+TOKEN))

    async def test_errors_cannot_create_a_ticket(self):
        await self.send("/team save 冰 灵知")
        b = (await self.send("/team board 03 冰 C2")).splitlines()[0]
        for question, word in [("/ask -队 "+b+" -换 灵知=角峰 试试", "高台"),
                               ("/ask -队 "+TOKEN+" -对照 "+b+" 联防", "图号不同"),
                               ("/ask -队 "+TOKEN[:-1]+" 试一试", "棋盘码"),
                               ("/team board 03 冰 D3 D2", "名单"),
                               ("/team board 07", "图号"), ("/team board 04 冰 A2", "不能站人")]:
            self.assertIn(word, await self.send(question))
        self.assertFalse(self.asked)
