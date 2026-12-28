"""Party commands in a temporary account. No live QQ connections."""
import asyncio
import json
import unittest

from stronghold import board_codes, team_codes, sale_plan
from stronghold.assistant import Assistant
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command, usage_for
from stronghold.routing import TopicRouter
from stronghold.saved_teams import SavedTeams
from stronghold.store import KnowledgeStore
from tests import test_match_selection as harness, test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_codes import TOKEN
from tests.test_metric_routing import call, reply
from tests.test_qq import BOT, GROUP, MEMBER
from tests.test_route_paths import response


class PartyCommands(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def test_party_command_and_ordinary_comparison(self):
        for scheme in COMMAND_SCHEMES.values():
            def parse(s):
                return parse_group_command(scheme.prefix+s, scheme)
            party = parse("follow T82 -联防=雪、火,雷，风 -局 -换 锏=初雪 剩几血？")
            self.assertEqual((party.team, party.second_team, party.swap, party.ban_code), ("雪","火,雷,风","锏=初雪","本局"))
            self.assertTrue(party.argument.startswith("T82 剩几血？"))
            self.assertIn("各守一路", party.argument)
            self.assertEqual(parse("ask -队 雪 -对照 火,雷,风 对比").argument, "对比")
            self.assertIn("-联防", usage_for("/ask",scheme))
            self.assertEqual(parse("ask 字面 -- -联防 雪,火").team, "")
            for cmd in ("-联防 雪", "-联防 雪,火,雷,风,土", "-联防 雪,,火", "-联防 雪,火，",
                        "-联防 雪,火 -对照 火", "-联防 雪,火 -队 雷", "-对照 雪,火",
                        "-队 雷 -对照 雪,火,甲,乙", "-联防 雪,火 -联防 风,雷", "-联防 雪,"+"a"*101):
                self.assertEqual(parse("ask "+cmd+" 对比").name, "invalid")
            self.assertEqual(parse("ask -联防 雪,火").name, "invalid")
            big = ",".join([TOKEN]*4)
            self.assertEqual(parse("ask -联防 "+big+" 试打").second_team, ",".join([TOKEN.lower()]*3))

    async def test_third_and_fourth_seat_scope_and_same_map(self):
        await self.send("/team save 雪 角峰 锏")
        await self.send("/team save 私队 初雪", MEMBER+1)
        t = team_codes.encode(["灵知","初雪"])
        deck = board_codes.encode(3,board_codes.parse(3,["灵知"],["C2"]))
        for cmd, word in [(f"-联防 雪,{t},私队", "还没有"), (f"-联防 雪,{t},雪,私队", "还没有"),
                          (f"-联防 雪,{t},{TOKEN},{deck}", "图号不同"), (f"-队 雪 -对照 雪,{deck},{TOKEN}", "图号不同"),
                          (f"-联防 雪,雪,{TOKEN[:-1]}", "棋盘码")]:
            self.assertIn(word,await self.send("/ask "+cmd+" 试打"))
        self.assertFalse(self.asked)
        for acct, group in [(BOT+1,GROUP),(BOT,GROUP+1)]:
            with self.assertRaisesRegex(ValueError,"还没有"):
                SavedTeams(self.memory,str(acct),str(group)).expand(str(MEMBER),"试打",t,"",t+","+t+",雪")
        await self.send(f"/ask -联防 雪,{t},{TOKEN},雪 -换 锏=初雪 第4轮呢")
        q = self.asked[-1][0]
        for line in ("甲队干员为角峰、初雪。","乙队干员为灵知、初雪。","丙队普通轮战场04","丁队干员为角峰、锏。"):
            self.assertIn(line,q)
        self.assertNotIn("B1.",q)
        self.assertNotIn("T1.",q)
        self.assertEqual(board_codes.supplied(q)["丙队"][1]["锏"]["skill"],3)

    async def test_queue_keeps_all_four_without_permanent_overrides(self):
        await self.send("/team save 雪 角峰")
        await self.send("/team save 火 余")
        try:
            await self.send("/ask 等待",wait=False)
            await asyncio.wait_for(self.started.wait(),3)
            await self.send("/ask -联防 雪,火,火,雪 -换 角峰=初雪 第四轮呢",wait=False)
            await self.send("/team set 火 乌啾",wait=False)
            await self.send("/team del 雪",wait=False)
        finally:
            self.resume.set()
        await self.app.state.queue.join()
        self.assertEqual(self.asked[-1][0].splitlines()[-4:],
                         ["甲队干员为初雪。","乙队干员为余。","丙队干员为余。","丁队干员为角峰。"])


class BoardSale(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_omitted_elite_is_recovered_from_question_before_sale(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["shop"])]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([call(sale_plan.NAME,owned=["温蒂"],hand=[],offer="锏",budget=0,reserve=2),
                                    reply("卖精锐温蒂回收6块，买锏后还剩2块。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/ask -队 B1.ARHAUBHH2I 空手牌没钱，卖温蒂买锏能留两块吗？")
            self.assertIn("还剩2块",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        data = json.loads(next(r["output"] for r in provider.requests[-1]["history"]
                               if r.get("call_id")==sale_plan.NAME and "output" in r))
        self.assertEqual((data["best"]["sold_elite"],data["best"]["gain"]),(["温蒂"],6))
