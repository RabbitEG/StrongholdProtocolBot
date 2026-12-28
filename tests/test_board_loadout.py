"""Portable kits through synthetic tickets and isolated pinned Match runs."""
import json
import os
import unittest

from stronghold import board_codes as board, board_loadout as kit
from stronghold import lane_defense as lane, normal_defense as normal, round_progress, facing_defense, coop_assault
from stronghold.assistant import Assistant
from stronghold.battle_engine import BattleEngine
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command
from stronghold.report_components import build_components
from stronghold.routing import TopicRouter
from stronghold.store import KnowledgeStore
from tests import test_match_selection as harness, test_task_qq as durable
from tests.test_assistant import TracingProvider
from tests.test_board_codes import TEAM, TOKEN
from tests.test_metric_routing import call, reply
from tests.test_normal_defense import team
from tests.test_qq import MEMBER
from tests.test_route_paths import response

FIRST = "B2.AQCXEFQAAAAIEDA6JQJWKHAAAAAFCCQAAAAH6GAAAAAAZPXEEM"
SECOND = "B2.AQCXEFQAAAAIEDA6EQJWKHAAAAAFCCQAAAAH6GAAAAAAZPWV2M"
OTHER = "B2.BIBVECYGAAAHOFICK4JQGDATAAABYHVNK4"
LEAD = "B2.AQEBUFQUIFGAYDI4AAAF6FI4AAAC4DAUAAACAHIUAAAHOFAUAAAHWCY4AAAGUHA4AAAAHBA5UVIFA363"
MATE = "B2.AQEFGFQ4JBDB4DIUAAAJAFI4AAAASDA4AAAAMHI4AAADAFAMAAAFYCY4AAAA6HAUAAAAE3BMKBGV2"


def change(token, values):
    stage, units, layers = board.read(token)
    kit.edit(units, layers, values.split(), board.cell)
    return board.encode(stage, units, layers)


def text(token, which="本题"):
    stage, units, layers = board.read(token)
    return board.context(stage, units, which, layers)


class Format(unittest.TestCase):
    def test_legacy_and_each_catalog_entry_across_the_wire(self):
        self.assertEqual(len(set(kit.ITEMS)),92)
        self.assertEqual(len(set(kit.BONDS)),22)
        self.assertEqual(board.read(TOKEN),(*board.decode(TOKEN),{}))
        for i, name in enumerate(kit.ITEMS[1:]):
            bond = kit.BONDS[i%len(kit.BONDS)]
            code = change(TOKEN, f"锏={name} {bond}=999")
            self.assertLessEqual(len(code),99)
            self.assertEqual(board.read(code.lower())[1][1]["items"],[name])
            st, members, layers = board.supplied(text(code))["本题"]
            self.assertEqual((st, members["锏"]["items"], layers),(4,[name],{bond:999}))

    def test_edit_order_remove_fields_and_canonical_form(self):
        self.assertEqual(change(TOKEN,"锏=金精准狙击镜+可靠怀表 谢拉格=190"),FIRST)
        self.assertEqual(change(FIRST,"b4.1=炎国短刀"),SECOND)
        self.assertEqual(change(SECOND,"锏.1=金精准狙击镜"),FIRST)
        self.assertEqual(change(SECOND,"B4=无 谢拉格=0"), TOKEN)
        self.assertEqual(board.read(change(SECOND,'锏.1=无'))[1][1]["items"],["可靠怀表"])
        self.assertEqual(change(FIRST,"乌萨斯=100 炎=9"), change(FIRST,"炎=009 乌萨斯=100"))
        self.assertFalse(board.supplied(text(FIRST).replace("金精准狙击镜","未知装备")))
        self.assertFalse(board.supplied(text(FIRST).replace("190","1000")))
        self.assertEqual(board.read(FIRST)[1][1]["items"],["金精准狙击镜","可靠怀表"])

    def test_check_bad_or_conflicting_inputs(self):
        for x in ["锏=博士投影","锏=信标","锏=未知","灵知=可靠怀表","B4=炎国短刀 B4=无",
                  "B4=天马之盔 野鬃=天马之枪","锏=变形同构体+变形同构体","D2=金变形同构体",
                  "B4=金精准狙击镜+奥术法阵+可靠怀表","B4.3=无","D2.1=无","B4.1=天马之耀+可靠怀表",
                  "炎=5 炎=6","绝技=10","B9=天马之耀","谢拉格=1000","谢拉格=-1","B4=+"]:
            with self.subTest(x=x), self.assertRaises(ValueError):
                change(FIRST,x)
        for bad in (FIRST[:-1], FIRST+"A", "B1."+FIRST[3:], "B2."+TOKEN[3:], "B3."+FIRST[3:],
                    "B2."+"A"*96, "B2."+"7"*98, FIRST+"\n", FIRST.replace("QC","QD")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                board.read(bad)

    def test_largest_team_with_eight_layers_and_four_party_slots(self):
        stage, units, _ = board.read(LEAD)
        layers = dict.fromkeys(kit.BONDS[:8],999)
        code = board.encode(stage, units, layers)
        self.assertEqual(len(code),99)
        self.assertEqual(board.read(code),(stage,units,layers))
        with self.assertRaisesRegex(ValueError,"最多带"):
            board.encode(stage, units, dict.fromkeys(kit.BONDS[:9],1))
        for scheme in COMMAND_SCHEMES.values():
            parsed = parse_group_command(scheme.prefix+f"ask -合战 {code},{code}/{code},{code} 打矩兽", scheme)
            self.assertEqual(parsed.team,code.lower())
            self.assertEqual(parsed.second_team.split(","), [code.lower()]*3)
        self.assertEqual(board.read(MATE)[2],{"炎":620,"迅捷":80})

    def test_plain_roster_inherits_only_map_and_does_not_copy_its_rival(self):
        question = text(FIRST,"甲队")+"\n乙队干员为锏。"
        boards = board.supplied(question)
        skills = normal.board_skills(boards, {"锏":(3,)}, question, None)
        self.assertNotIn("锏",skills["b"])
        args = dict(board_from="b", units=team("锏"))
        selected = board.select_source(args, boards, question)
        board.fill_defaults(args,[args["units"]],selected,skills["b"])
        self.assertEqual(args, {"stage":4,"units":[{"name":"锏"}]})
        override = dict(units=team("锏"))
        forced = board.fill_defaults(override, [override["units"]], boards["甲队"], {"锏":(2,)})
        self.assertNotIn("skill",override["units"][0])
        self.assertEqual(forced["锏"],(2,))
        self.assertEqual(override["units"][0]["items"],["金精准狙击镜","可靠怀表"])

    def test_per_seat_scope_distinct_overrides_and_faults(self):
        boards = board.supplied(text(FIRST,"甲队")+"\n"+text(change(SECOND,"谢拉格=80"),"乙队"))
        args = dict(round_no=4,plans=[dict(label="双人",a=team(*TEAM),b=team(*TEAM))],layers={"a":{"谢拉格":0}})
        sides = normal.apply_boards(args,boards,{})
        out = normal._payload(args, None, sides)
        self.assertEqual(out["layers"],{"a":{"谢拉格":0},"b":{"谢拉格":80}})
        p = out["plans"][0]
        self.assertEqual([p[k][1]["items"][0] for k in "ab"], ["金精准狙击镜","炎国短刀"])
        self.assertEqual(board.select_source({"board_from":"a"},boards),boards["甲队"])
        for bad in [{},{"board_from":"c"},{"board_from":0},{"board_from":"aa"}]:
            with self.assertRaises(ValueError):
                board.select_source(bad,boards)
        with self.assertRaisesRegex(ValueError,"座次"):
            normal._payload(dict(args,layers={"c":{"炎":100}}),None,sides)
        for layer in [{"炎":False},{"炎":-1},{"炎":1000},{"绝技":3},{"任意文字":2}]:
            with self.assertRaises(ValueError):
                lane._payload(dict(round_no=4,units=team("锏"),layers=layer),None,None)
        single = dict(units=[dict(name="锏",items=[])],layers={"谢拉格":100})
        board.fill_defaults(single,[single["units"]],boards["甲队"],{})
        self.assertEqual(single["units"][0]["items"],[])
        self.assertEqual(single["layers"]["谢拉格"],100)


class Share(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def test_private_label_not_in_code_edits_are_portable_and_do_not_change_origin(self):
        await self.send("/team save 私人队 "+" ".join(TEAM))
        response_one = await self.send("/team board 04 私人队 C5 B4左*S3 D2 B2 C7 锏=金精准狙击镜+可靠怀表 谢拉格=190")
        self.assertEqual(response_one.splitlines()[0],FIRST)
        self.assertNotIn("私人队",response_one)
        self.assertEqual(response_one, await self.send("/team board "+FIRST, MEMBER+1))
        self.assertEqual((await self.send("/team board "+FIRST+" B4.1=炎国短刀",MEMBER+1)).splitlines()[0], SECOND)
        self.assertFalse(self.asked)
        await self.send("/ask -队 "+FIRST+" -对照 "+SECOND+" 第五轮哪套漏得少？",MEMBER+1)
        question = self.asked[-1][0]
        self.assertEqual(question.splitlines()[1:],[text(FIRST,"甲队"),text(SECOND,"乙队")])
        self.assertNotIn("B2.", question)
        await self.send("/follow -队 "+FIRST+" -换 锏=初雪 这套呢？",MEMBER+1)
        swapped = board.supplied(self.asked[-1][0])["本题"][1]["初雪"]
        self.assertNotIn("skill",swapped)
        self.assertEqual(swapped["items"],["金精准狙击镜","可靠怀表"])
        self.assertIn("锏",await self.send("/team show 私人队"))
        self.assertEqual(await self.send("/team board "+FIRST), response_one)
        self.assertIn("棋盘码",await self.send("/ask -队 "+FIRST[:-1]+" 这套呢？"))
        self.assertEqual(len(self.asked),2)


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class RealBoard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = BattleEngine.configured()

    def test_lane_progress_turn_and_regular_match_agree_before_rescue(self):
        stage, units, layers = board.read(OTHER)
        args = dict(stage=stage, round_no=3, wave_seed=2, seed=3)
        single = dict(args,units=units,layers=layers)
        solo = lane.run(self.engine,single)
        facing = facing_defense.run(self.engine,dict(single,turn=["赫拉格"]))
        growth = round_progress.run(self.engine,dict(args,plans=[dict(label="甲",units=units)],layers=layers,bond="乌萨斯"))
        second = board.read(change(OTHER, "赫拉格=金奥术法阵 乌萨斯=80"))
        pair = normal.run(self.engine,dict(args,plans=[dict(label="实装",a=units,b=second[1])],layers=dict(a=layers,b=second[2])))
        progress = growth["plans"][0]["samples"][0]
        first = pair["plans"][0]["samples"][0]["a"]
        self.assertEqual((progress["initial"], progress["next"]), (30,37))
        self.assertEqual([solo["original"]["leaks"][0],facing["cases"][0][1][0],progress["leaks"],first["leaks"]],[7]*4)
        self.assertEqual(facing["best"]["leaks"],[4])
        actual = pair["plans"][0]["boards"]
        self.assertEqual(actual["a"][1]["items"],["阿戈尔重刃","可靠怀表"])
        self.assertEqual(actual["b"][1]["items"],["金奥术法阵"])
        for tool, result in [(lane,solo),(facing_defense,facing),(round_progress,growth),(normal,pair)]:
            note = build_components(tool.NAME,result)[0]["note"]
            self.assertIn("可靠怀表", note)
            self.assertNotIn("空装",note)
            self.assertNotIn("itemIds",json.dumps(result))
        self.assertNotEqual(lane.case_keys(solo),lane.case_keys(dict(solo,layers={})))
        self.assertNotEqual(facing_defense.case_keys(facing),facing_defense.case_keys(dict(facing,layers={})))

    def test_two_shared_boards_enter_the_same_hidden_gate(self):
        q = board.ASSAULT_CONTEXT[2]+"\n"+text(LEAD,"甲队")+"\n"+text(MATE,"乙队")
        sides = board.supplied(q)
        args = dict(round_no=14,boss="矩兽",team_lp=2,plans=[dict(label="带入",a=team(*sides["甲队"][1]),b=team(*sides["乙队"][1]))])
        coop_assault.apply_question(args,q,None)
        choices = normal.apply_boards(args,sides,None,question=q)
        result = coop_assault.run(self.engine,args,player_skills=choices)
        plan = result["encounters"][0]["plans"][0]
        self.assertEqual((plan["eligible_layers"],plan["unlocks"],plan["samples"][0]["life"]),(1201,1,2))
        self.assertEqual(plan["boards"]["a"][0]["items"],["金奥术法阵","金精准狙击镜"])
        self.assertIn("金炎国短刀", build_components(coop_assault.NAME,result)[0]["note"])


@unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "未配置独立引擎")
class Chat(unittest.IsolatedAsyncioTestCase):
    setUp = durable.DurableQQTest.setUp
    service = durable.DurableQQTest.service
    post = durable.DurableQQTest.post
    bridge = durable.DurableQQTest.bridge
    last = durable.DurableQQTest.last

    async def test_compare_two_distinct_codes_with_the_same_roster_and_one_item_changed(self):
        router = TopicRouter(mode="model",model_primary=TracingProvider([response(paths=["calculation"],compare=True)]))
        self.addAsyncCleanup(router.aclose)
        provider = TracingProvider([
            call(lane.NAME, round_no=5,units=team(*TEAM),trials=3,board_from="a"),
            call(lane.NAME, round_no=5,units=team(*TEAM),trials=3,board_from="b"),
            reply("同一波次三个种子，甲漏8、13、12只。乙换炎国短刀后漏8、6、8只。只算本路。")])
        bot = Assistant(provider,KnowledgeStore(),group_memory=self.db,router=router,public_search=False,
                        battle_engine=BattleEngine.configured(),allow_python=True,require_numeric_workflow=True)
        async with self.service(bot.answer,research=True,memory=bot):
            await self.post("/team board "+TOKEN+" B4=金精准狙击镜+可靠怀表 谢拉格=190")
            self.assertIn(FIRST,self.last())
            await self.post("/team board "+FIRST+" 锏.1=炎国短刀")
            self.assertIn(SECOND,self.last())
            await self.post("/ask -队 "+FIRST+" -对照 "+SECOND+" 第五轮各守同一路，波次1，种子1到3，换装前后哪套少漏？不算联防。")
            self.assertIn("8、6、8",self.last())
        self.assertEqual(self.store.get(1).stage,"complete")
        self.assertNotIn("B2.",self.store.get(1).question)
        self.assertEqual(len(provider.requests),3)
        for i,(item,leaks) in enumerate([("金精准狙击镜",[8,13,12]),("炎国短刀",[8,6,8])],1):
            r = json.loads(next(t["output"] for t in reversed(provider.requests[i]["history"])
                                if t.get("call_id")==lane.NAME and "output" in t))
            self.assertEqual(r["layers"],{"谢拉格":190})
            self.assertEqual(r["board"][1]["items"],[item,"可靠怀表"])
            self.assertEqual(r["original"]["leaks"],leaks)
