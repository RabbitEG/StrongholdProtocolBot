from base64 import b32encode
from binascii import crc_hqx
from contextlib import closing
from unittest import IsolatedAsyncioTestCase, TestCase

from stronghold import team_codes
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command
from stronghold.saved_teams import _operators
from tests import test_match_selection as harness
from tests.test_qq import MEMBER


class PortableCode(TestCase):
    def test_all_registered_names_lengths_and_order(self):
        allowed = _operators()
        self.assertEqual(len(set(team_codes._V1)),len(team_codes._V1))
        for length in range(1,9):
            for i in range(len(allowed)):
                group = (sorted(allowed)*2)[i:i+length]
                token = team_codes.encode(group)
                self.assertEqual(team_codes.decode(token.lower(),allowed),group)
                self.assertLessEqual(len(token),19)
        self.assertEqual(team_codes.encode(["角峰","锏","耶拉","灵知","野鬃"]),"T1.OKBGKUL7XI2A")
        for scheme in COMMAND_SCHEMES.values():
            cmd=parse_group_command(scheme.prefix+"ask -队 T1.OJSU6NY -对照 T1.B57YESI 能联防吗？",scheme)
            self.assertEqual(team_codes.decode(cmd.team,allowed),["角峰","耶拉"])
            self.assertEqual(team_codes.decode(cmd.second_team,allowed),["初雪","野鬃"])

    def test_reject_bad_indices_duplicate_retired_and_malformed_inputs(self):
        token = team_codes.encode(["角峰","锏"])
        allowed = _operators()
        with self.assertRaises(ValueError):
            team_codes.decode(token,allowed-{"角峰"})
        for raw in (bytes([255]),bytes([1,1]),bytes(range(9))):
            code="T1."+b32encode(raw+crc_hqx(raw,0xffff).to_bytes(2,"big")).decode().rstrip("=")
            with self.assertRaises(ValueError):
                team_codes.decode(code,allowed)
        for code in [token[:-1],token+"A","T1.ADBCD","T1.ZZZZZZ","T1.ÅAAAA",token.replace("T1","T2"),
                     "T1.#####","T1.AAAAAA!","T1.AAAAAA\n"]:
            with self.subTest(code=code), self.assertRaises(ValueError):
                team_codes.decode(code,allowed)


class TeamCodeChat(IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def test_public_roster_not_a_pointer_to_another_player(self):
        other = MEMBER+1
        await self.send("/team save 甲的私名 角峰 耶拉")
        self.assertIn("还没有",await self.send("/team share 甲的私名",other))
        msg=await self.send("/team share 甲的私名")
        self.assertNotIn("甲的私名",msg)
        code=msg.splitlines()[0]
        self.assertEqual(code,"T1.OJSU6NY")
        await self.send("/team set 甲的私名 锏")
        await self.send("/team save 乙 初雪 野鬃",other)
        await self.send("/ask -队 乙 -对照 "+code+" 谁能接信标？",other)
        self.assertEqual(self.asked[-1][0],"谁能接信标？\n甲队干员为初雪、野鬃。\n乙队干员为角峰、耶拉。")
        await self.send("/ban use MATK",other)
        self.assertIn("MATK",await self.send("/team check "+code,other))
        await self.send("/follow -局 -队 "+code+" -换 耶拉=灵知 还差谁？",other)
        self.assertEqual(self.asked[-1],("还差谁？\n本题已上阵干员为角峰、灵知。","follow","MATK"))
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM player_teams").fetchone()[0],2)
        self.assertIn("已经有了",await self.send("/team save 乙 "+code,other))
        await self.send("/team del 甲的私名")
        self.assertIn("角峰、耶拉",await self.send("/team save 试 "+code,other))
        self.assertIn("角峰、耶拉",await self.send("/team show 试",other))
        self.assertIn("还没有",await self.send("/team show 试"))
        self.assertIn("初雪、野鬃",await self.send("/team show 乙",other))

    async def test_typo_cannot_read_write_or_queue(self):
        for command in ("/team save 雪 T1.OJSU6NA","/ask -队 T1.OJSU6NR 谁", "/follow -队 T1.xxx 人数？",
                        "/team save 雪 T1.OJSU6NY 锏","/ask -队 T2.OJSU6NY 谁"):
            self.assertIn("队伍码",await self.send(command))
        self.assertFalse(self.asked)
        self.assertIn("还没有",await self.send("/team show 雪"))
