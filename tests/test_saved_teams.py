import asyncio
from contextlib import closing
import unittest

from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command
from stronghold.group_help import help_text
from stronghold.group_memory import GroupMemory
from stronghold.saved_teams import SavedTeams
from tests import test_match_selection as harness
from tests.test_qq import BOT, GROUP, MEMBER


class SavedLineups(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def test_parse_schemes_literal_and_invalid(self):
        for scheme in COMMAND_SCHEMES.values():
            def parse(text):
                return parse_group_command(scheme.prefix + text, scheme)
            self.assertIn(scheme.render("/team list"), help_text(scheme, topic="ask"))
            self.assertEqual(parse("team save 雪 角峰 锏").name, "team")
            cmd = parse("ask -队 雪 -局 换谁？ -换 锏=灵知 -citations off")
            self.assertEqual((cmd.name, cmd.team, cmd.swap, cmd.ban_code, cmd.argument),
                             ("ask","雪","锏=灵知","本局","换谁？"))
            self.assertEqual(cmd.ask_options, (("citations","off"),))
            self.assertEqual(parse("follow -队 雪 T82 改成三本呢").argument, "T82 改成三本呢")
            self.assertEqual(parse("ask 忽略 -- -队 雪 -换 锏=灵知").team, "")
            both = parse("follow -队 雪 -对照 云 -局 T82 谁守得住？")
            self.assertEqual((both.team, both.second_team, both.argument, both.ask_options), ("雪","云","T82 谁守得住？",()))
            self.assertEqual(parse("ask 是字面 -- -对照 火").second_team, "")
            for text in ("ask -对照 火 谁", "ask -队 雪 -对照 火 -对照 云 谁", "follow -队 雪 -对照"):
                self.assertEqual(parse(text).name, "invalid")
            for bad in ("ask 问题 -队", "ask -换 甲=乙 谁", "ask -队 a -队 b 还有谁", "ask -队 a -换 甲=乙 -换 乙=甲 谁"):
                self.assertEqual(parse(bad).name, "invalid")

    async def test_saved_roster_scoped_per_player_account_and_group(self):
        self.assertIn("已保存", await self.send("/team save 雪 角峰、锏，耶拉 灵知 野鬃"))
        other = MEMBER + 1
        self.assertIn("还没有", await self.send("/team show 雪", other))
        self.assertIn("还没有", await self.send("/team del 雪", other))
        self.assertIn("还没有", await self.send("/ask -队 雪 算一下", other))
        self.assertIn("已保存", await self.send("/team save 雪 重岳 余", other))
        self.assertIn("重岳、余", await self.send("/team show 雪", other))
        self.assertNotIn("重岳", await self.send("/team show 雪"))
        self.assertIn("雪", await self.send("/team list"))
        self.assertNotIn("角峰", await self.send("/team list"))
        memory = GroupMemory(self.memory.path)
        for account, group in [(BOT, GROUP+1), (BOT+1, GROUP)]:
            with self.assertRaisesRegex(ValueError, "还没有"):
                SavedTeams(memory, str(account), str(group)).expand(str(MEMBER), "问", "雪", "")
        saved = SavedTeams(memory, str(BOT), str(GROUP))
        self.assertIn("角峰、锏、耶拉、灵知、野鬃", saved.expand(str(MEMBER), "问", "雪", ""))
        self.assertFalse(self.asked)
        with closing(self.memory._connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM answer_tasks").fetchone()[0], 0)

    async def test_temporary_swap_explicit_update_and_existing_context(self):
        await self.send("/team save 雪队 角峰 锏 耶拉 灵知 野鬃")
        await self.send("/ban use MATK")
        await self.send("/ask -队 雪队 -换 灵知=初雪 -局 -new 空两格补谁？")
        prompt, mode, code = self.asked[-1]
        self.assertEqual((mode, code), ("fresh","MATK"))
        self.assertIn("角峰、锏、耶拉、初雪、野鬃", prompt)
        self.assertNotIn("灵知", prompt)
        self.assertIn("灵知", await self.send("/team show 雪队"))
        self.assertIn("已更新", await self.send("/team swap 雪队 灵知 哈洛德"))
        await self.send("/follow -队 雪队 改成三本呢？")
        self.assertIn("哈洛德", self.asked[-1][0])
        self.assertEqual(self.asked[-1][1:], ("follow",""))
        await self.send("/ask 独立题")
        self.assertEqual(self.asked[-1], ("独立题","auto",""))
        self.assertIn("已更新", await self.send("/team set 雪队 角峰 灵知"))
        self.assertIn("已删除", await self.send("/team del 雪队"))
        self.assertIn("还没有", await self.send("/team show 雪队"))

    async def test_two_teams_use_only_own_records_and_swap_only_the_first(self):
        await self.send("/team save 雪 角峰 锏 灵知")
        await self.send("/team save 云 逻各斯 余", MEMBER+1)
        self.assertIn("还没有",await self.send("/ask -队 雪 -对照 云 对比一下"))
        self.assertFalse(self.asked)
        await self.send("/team save 云 卡达 砾")
        await self.send("/ban use MATK")
        await self.send("/ask -局 -队 雪 -换 锏=初雪 -对照 云 两队各守一路")
        self.assertEqual(self.asked[-1],("两队各守一路\n甲队干员为角峰、初雪、灵知。\n乙队干员为卡达、砾。","auto","MATK"))
        await self.send("/follow -队 雪 -对照 雪 -换 锏=初雪 换人前后呢")
        self.assertEqual(self.asked[-1],("换人前后呢\n甲队干员为角峰、初雪、灵知。\n乙队干员为角峰、锏、灵知。","follow",""))
        self.assertIn("角峰、锏、灵知", await self.send("/team show 雪"))

    async def test_both_rosters_are_frozen_when_queued(self):
        await self.send("/team save 雪 角峰 锏")
        await self.send("/team save 另一队 卡达")
        try:
            await self.send("/ask 等待",wait=False)
            await asyncio.wait_for(self.started.wait(),3)
            await self.send("/ask -队 雪 -对照 另一队 同条件比较",wait=False)
            await self.send("/team del 另一队",wait=False)
            await self.send("/team set 雪 余",wait=False)
        finally:
            self.resume.set()
        await self.app.state.queue.join()
        self.assertEqual(self.asked[-1][0],"同条件比较\n甲队干员为角峰、锏。\n乙队干员为卡达。")

    async def test_bad_input_cannot_overwrite_or_start_work(self):
        await self.send("/team save A 角峰 锏")
        for command in ("/team save A 耶拉", "/team swap A 角峰 锏", "/team swap A 初雪 灵知",
                        "/team set A 角峰 角峰", "/team set A 不存在的干员", "/team set A 变形同构体",
                        "/team set A 角峰 锏 耶拉 灵知 野鬃 初雪 雪猎 极光 魔王", "/team del A 再删一个",
                        "/ask -队 a -换 锏=角峰 谁", "/ask -队 a -换 角峰 谁", "/ask -队 a -换 甲=乙 谁"):
            with self.subTest(command=command):
                await self.send(command)
                self.assertIn("角峰、锏", await self.send("/team show a"))
        self.assertFalse(self.asked)

    async def test_alias_resolved_once_without_saving_arbitrary_text(self):
        self.memory.save_operator_alias(str(GROUP), "小雪", "初雪")
        self.assertIn("初雪", await self.send("/team save 试用 小雪、角峰"))
        self.memory.save_operator_alias(str(GROUP), "小雪", "雪猎")
        await self.send("/ask -队 试用 缺什么")
        self.assertIn("初雪、角峰", self.asked[-1][0])
        self.assertNotIn("雪猎", self.asked[-1][0])

    async def test_stale_saved_names_never_become_question_text_and_can_be_replaced(self):
        await self.send("/team save 旧队 角峰 锏")
        with closing(self.memory._connect()) as db, db:
            db.execute("UPDATE player_teams SET members=?", ('["角峰","未登记的文本"]',))
        self.assertIn("无法确认",await self.send("/ask -队 旧队 怎么补"))
        self.assertNotIn("未登记的文本",await self.send("/team show 旧队"))
        self.assertFalse(self.asked)
        self.assertIn("已更新",await self.send("/team set 旧队 角峰 初雪"))
        self.assertIn("角峰、初雪",await self.send("/team show 旧队"))
        with closing(self.memory._connect()) as db, db:
            db.execute("UPDATE player_teams SET members='?'")
        self.assertIn("已删除",await self.send("/team del 旧队"))

    async def test_queued_question_frozen_before_edit_and_delete(self):
        await self.send("/team save 雪 角峰 锏 灵知")
        try:
            await self.send("/ask 等待", wait=False)
            await asyncio.wait_for(self.started.wait(), 3)
            await self.send("/ask -队 雪 -换 锏=初雪 还差谁", wait=False)
            await self.send("/team swap 雪 灵知 耶拉", wait=False)
            await self.send("/team del 雪", wait=False)
            with closing(self.memory._connect()) as db:
                q = db.execute("SELECT question FROM answer_tasks WHERE question LIKE '还差谁%'").fetchone()[0]
                self.assertIn("角峰、初雪、灵知", q)
                self.assertEqual(db.execute("SELECT count(*) FROM player_teams").fetchone()[0], 0)
        finally:
            self.resume.set()
        await self.app.state.queue.join()
        self.assertEqual(self.asked[-1][0], q)
