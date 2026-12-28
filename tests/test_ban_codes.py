import asyncio
import base64
from contextlib import closing
from io import BytesIO
from itertools import combinations
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import httpx
from PIL import Image, ImageDraw

from stronghold.assistant import Assistant
from stronghold.ban_codes import ADDON, CORE, MODE, VERSION, current_bans, decode, encode, match_scope, random_bans
from stronghold.ban_pool import ADDON_BAN_CANDIDATES, CORE_BAN_CANDIDATES, lookup_ban_pool
from stronghold.ban_scan import BanImageError, recognize, _patterns
from stronghold.ban_upload import _cdn, BanUploads
from stronghold.direct_reasoning import reasoning_request
from stronghold.group_commands import COMMAND_SCHEMES, parse_group_command, usage_for
from stronghold.group_memory import GroupMemory
from stronghold.pool_state import resolve_mode
from stronghold.providers import ModelTurn, ToolCall
from stronghold.qq import create_app
from stronghold.routing import Topic, TopicRouter
from stronghold.shop_probability import calculate_shop_odds
from stronghold.store import KnowledgeStore
from stronghold.tasks import TaskStore
from tests.test_assistant import FixedRouter, SampleStore, TracingProvider
from tests.test_qq import BOT, GROUP, MEMBER, SECRET, TOKEN, command_event, group_event, post_event


class MatchTests(unittest.TestCase):
    def test_draws_sample_each_legal_half_once_without_alias_bias(self):
        rules = resolve_mode(MODE, VERSION)[2]
        self.assertFalse(rules.fixed_off)
        with patch("stronghold.ban_codes.choice", side_effect=lambda options: options[-1]) as choose:
            match = random_bans()
        self.assertEqual(choose.call_count, 2)
        for call, core, draws in zip(choose.call_args_list, (True, False), (rules.core_draws, rules.addon_draws)):
            candidates = rules.candidates(core)
            self.assertEqual(len({weight for _, weight in candidates}), 1)
            names = rules.names(sum(bit for bit, _ in candidates))
            expected = {frozenset(group) for group in combinations(names, draws)}
            keys, = call.args
            self.assertEqual(len(keys), len(expected))
            actual = {frozenset(decode(k+"AA").core if core else decode("AA"+k).addon) for k in keys}
            self.assertEqual(actual, expected)
        self.assertEqual(match, encode(CORE[-5:], ADDON[-5:]))
        for scheme in COMMAND_SCHEMES.values():
            self.assertIn(scheme.render("/ban random"), usage_for("/ban", scheme))
            brief = BanUploads._report(match, scheme.render, drawn=True)
            self.assertEqual(brief.splitlines()[-1], f"例：{scheme.prefix}ask -ban {match.han} 你的问题")

    def test_brief_and_record_without_private_names(self):
        match = decode("GCSF")
        bans = ("▸ 核心禁用\n萨尔贡、维多利亚、谢拉格、叙拉古、莱塔尼亚\n"
                "▸ 附加禁用\n迅捷、助力、奇迹、突袭、奥术")
        header = "「灯万」· GCSF · #062222\n水灯心（维多利亚，出池） × 万顷（明日方舟，借字）"
        self.assertEqual(BanUploads._report(match), "作战记录" + header + "\n" + bans + "\n出池示例　大盟约·水灯心 / 小盟约·淬羽赫默")
        for scheme in COMMAND_SCHEMES.values():
            self.assertEqual(BanUploads._report(match, scheme.render),
                             "卫戍协议 · 作战简报\n本局代号" + header + "\n" + bans + "\n出池示例　大盟约·水灯心 / 小盟约·淬羽赫默\n"
                             + f"例：{scheme.prefix}ask -ban 灯万 你的问题")

    def test_origins_show_only_effective_covenants_or_work(self):
        for code, expected in (
            ("GCSF", "水灯心（维多利亚，出池） × 万顷（明日方舟，借字）"),
            ("ADTK", "左乐（炎，阵营借字） × 淬羽赫默（助力，出池）"),
            ("EYTK", "锏（卡西米尔、谢拉格、莱塔尼亚，出池） × 淬羽赫默（助力，出池）"),
            ("MVAT", "棘刺（伊比利亚，出池） × 空弦（精准、远见，出池）"),
            ("FSTK", "安洁莉娜（叙拉古，出池） × 淬羽赫默（助力，出池）"),
        ):
            for render, drawn in ((None, False), (str, False), (str, True)):
                report = BanUploads._report(decode(code), render, drawn=drawn)
                self.assertIn(f"\n{expected}\n▸ 核心禁用", report)
                self.assertEqual("借字" in report, "借字" in expected)

    def test_han_positions_and_sources(self):
        for name, short in (("莱淬", "MATK"), ("燧淬", "BTTK"), ("灯万", "GCSF"), ("耀寻", "MNAV"), ("凛大", "DGNK")):
            self.assertEqual(decode(name), decode(short))
            self.assertEqual(decode(short).han, name)
        match = decode("莱淬")
        self.assertIn("克莱门莎（阿戈尔，出池） × 淬羽赫默（助力，出池）", BanUploads._report(match))
        self.assertNotIn("借字", BanUploads._report(match))
        self.assertNotIn("/ask", BanUploads._report(match))
        self.assertEqual(decode("燧淬").addon, match.addon)
        self.assertNotEqual(decode("燧淬").core, match.core)
        for invalid in ("取消", "列表", "棘", "棘A", "A弦", "棘 弦"):
            with self.assertRaises(ValueError):
                decode(invalid)

    def test_only_current_codes_are_accepted(self):
        for retired in ("史泉", "银雪", "棘聚", "引金"):
            with self.assertRaises(ValueError):
                decode(retired)
        self.assertEqual(decode("棘弦").code, "MVAT")
        self.assertEqual(decode("引进").code, "MEGN")
        self.assertEqual(decode("MATK").han, "莱淬")

    def test_private_role_names_are_display_only(self):
        with patch("stronghold.ban_codes._role_names", return_value={"未": ("初音未来", "VOCALOID")}):
            self.assertIn("克莱门莎（阿戈尔，出池） × 初音未来（VOCALOID，借字）", BanUploads._report(decode("莱未")))
        with patch("stronghold.ban_codes._role_names", return_value={}):
            self.assertEqual(decode("莱未").code, "MAAB")
            self.assertTrue(BanUploads._report(decode("MAAB")).startswith("作战记录「莱未」· MAAB · #101642\n▸ 核心禁用"))

    def test_retired_english_names_stay_invalid(self):
        for text in ("牧野蕾伊", "MAKINO-RAYE", "MAKINORAYE", "hutao", "HANAZONOAMY", "YAZAWAMINE", "ＧＣＳＦ"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "两字代号或四字母短码"):
                decode(text)
        self.assertEqual(decode("gCsF"), decode("灯万"))

    def test_v1_history_migrates_without_changing_codes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "memory.db"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE match_bans (account TEXT,group_id TEXT,code TEXT,seen REAL,"
                           "PRIMARY KEY(account,group_id,code))")
                db.execute("INSERT INTO match_bans VALUES ('bot','group','GCSF',1)")
            memory = GroupMemory(path)
            history = BanUploads(memory, "bot", "group")
            self.assertEqual(history._history("MNAV"), ["MNAV", "GCSF"])
            with closing(memory._connect()) as db:
                self.assertEqual(dict(db.execute("SELECT code,mapping_version FROM match_bans")),
                                 {"GCSF": "1.0", "MNAV": "5.0"})
            self.assertEqual(history._history("GCSF"), ["GCSF", "MNAV"])

    def test_all_codes_unique_reversible_and_versioned(self):
        self.assertEqual(set(CORE), set(CORE_BAN_CANDIDATES))
        self.assertEqual(set(ADDON), set(ADDON_BAN_CANDIDATES))
        self.assertEqual(set(_patterns()[0]), set(CORE+ADDON))
        codes = set()
        for core in combinations(CORE, 5):
            for addon in combinations(ADDON, 5):
                match = encode(reversed(core), reversed(addon))
                self.assertEqual((match.core, match.addon), (core, addon))
                self.assertEqual(match.number, len(codes) + 1)
                self.assertEqual(decode(f"#{match.number:06d}"), match)
                codes.add(match.code)
        self.assertEqual(len(codes), 116424)
        with self.assertRaises(ValueError):
            encode(CORE[:5], [ADDON[0]]*5)
        with self.assertRaises(ValueError):
            decode("ZZZZ")

    def test_fixed_ban_numbers(self):
        self.assertEqual(decode("1").code, "AAAA")
        self.assertEqual(decode("116424").code, "NKYZ")
        self.assertEqual(decode("贝帝").number, 5598)
        self.assertEqual(decode("101980"), decode("莱淬"))
        self.assertEqual(decode("062222"), decode("灯万"))
        for value in ("0", "#000000", "#116425", "9"*5000, "##1", "#-1", "1.0"):
            with self.assertRaises(ValueError):
                decode(value)

    def test_parser_and_literal_options(self):
        cmd = parse_group_command("/follow -model sol 四本呢 --ban=gcsf")
        self.assertEqual((cmd.argument, cmd.ban_code, cmd.context_mode, cmd.ask_options),
                         ("四本呢", "GCSF", "follow", (("model", "sol"),)))
        self.assertEqual(parse_group_command("/ask -ban GCSF -ban MNAV 四本呢").name, "invalid")
        self.assertEqual(parse_group_command("/ask 看看 -- -ban ABCD").ban_code, "")
        self.assertEqual(parse_group_command("/ask -ban GCSF").name, "invalid")
        self.assertEqual(parse_group_command("/help ban").argument, "ask")

    def test_per_match_pool_shop_and_conflicting_claims(self):
        store = KnowledgeStore("/nonexistent/stronghold-test.sqlite3")
        query = {"metric": {"operators": {"names": ["幽灵鲨"]}}}
        for code, remains in (("GCSF", True), ("MNAV", False)):
            with match_scope(code):
                result = lookup_ban_pool(store, query=query)
                self.assertEqual(result["denominator"], 1)
                self.assertEqual(set(result["known_banned"]), set(decode(code).names))
                self.assertEqual(result["metric"]["min"], int(remains))
                odds = calculate_shop_odds(store, operator="幽灵鲨", level=5, banned_covenants=[])
                self.assertEqual(odds["states"], 1)
                self.assertEqual(set(odds["inputs"]["banned_covenants"]), set(decode(code).names))
                self.assertIn(code, reasoning_request("四本呢")[0])
                with self.assertRaises(ValueError):
                    lookup_ban_pool(store, query=dict(query, known_banned=["炎"]))
                with self.assertRaises(ValueError):
                    lookup_ban_pool(store, query=dict(query, mode="标准模拟"))
        self.assertEqual(lookup_ban_pool(store, query=query)["denominator"], 116424)
        self.assertNotIn("代号", reasoning_request("四本呢")[0])

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            recognize(b"not an image")
        buffer = BytesIO()
        Image.new("RGB", (1000, 500), "cyan").save(buffer, "PNG")
        with self.assertRaises(ValueError):
            recognize(buffer.getvalue())

    def test_reordered_unseen_combinations_cover_every_candidate(self):
        # Exercise the grid and the grey-glyph matcher even without private captures.
        names, patterns = _patterns()
        for offset in (0, 5, 9):
            core = (CORE * 2)[offset:offset+5]
            addon = (ADDON * 2)[offset:offset+5]
            panel = Image.new("RGB", (1000, 600), "#141414")
            draw = ImageDraw.Draw(panel)
            for y, active, banned in ((90, 5, core), (310, 10, ()), (462, 1, addon)):
                for i in range(active):
                    x = 60 + 90*i
                    draw.ellipse((x-29, y-29, x+28, y+28), fill="#00eeab")
                for i, name in enumerate(reversed(banned), active):
                    x = 60 + 90*i
                    glyph = Image.fromarray((45 + 155*patterns[names.index(name)]).astype("uint8"))
                    panel.paste(glyph.resize((48, 48)), (x-24, y-24))
            buf = BytesIO()
            panel.save(buf, "PNG")
            self.assertEqual(recognize(buf.getvalue()), encode(core, addon))


# User-provided captures stay outside public releases.
ROOT = Path(__file__).resolve().parents[1] / "private/uploads/ban"
CAPTURES = {"5117ce081b78e287d55c1d9b14e8a4c9": "GCSF",
            "853734BEE74F1706DD652577FD65E608": "MNAV",
            "D3809709DD17E3600D6CCEEC6A59E3AF": "DGNK"}


class Screenshots(unittest.TestCase):
    def test_full_cropped_and_qq_compression(self):
        if not all((ROOT/(name+".png")).is_file() for name in CAPTURES):
            self.skipTest("private captures are not installed")
        for name, expected in CAPTURES.items():
            path = ROOT/(name+".png")
            self.assertEqual(recognize(path.read_bytes()).code, expected)
            with Image.open(path) as original:
                for size in (640, 1024, 1280):
                    with self.subTest(name=name, width=size):
                        thumb = original.convert("RGB")
                        thumb.thumbnail((size, 2000))
                        buf = BytesIO()
                        thumb.save(buf, "JPEG", quality=50)
                        self.assertEqual(recognize(buf.getvalue()).code, expected)
                partial = BytesIO()
                original.crop((0,0,original.width,original.height//2)).save(partial, "PNG")
                with self.assertRaises(ValueError):
                    recognize(partial.getvalue())


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_planner_main_model_and_isolation(self):
        primary = TracingProvider([ModelTurn(json.dumps({
            "topic": "stronghold", "profile": "mechanics", "work": "pool", "followup": False,
            "reference_id": None, "damage_model": "L1", "compare": False, "compare_targets": False,
            "sweep": False, "equal_damage": False, "all_leaders": False, "aggregate_leaders": False,
            "review_conditions": False,
        }), [], [])])
        router = TopicRouter(mode="model", model_primary=primary)
        with match_scope("MNAV"):
            await router.route("卡池里有谁")
        await router.aclose()
        state = json.loads(primary.requests[0]["history"][0]["content"])
        self.assertEqual(state["match_bans"]["code"], "MNAV")

        async def check(code):
            with match_scope(code):
                await asyncio.sleep(0)
                args = {"query": {"events":{"留池":{"count":{"operators":{"names":["空弦"]}}, "relation":"all"}}}}
                model = TracingProvider([ModelTurn("", [ToolCall("lookup_ban_pool", json.dumps(args), "pool")], []),
                                         ModelTurn("核算空弦留池。", [], [])])
                bot = Assistant(model, SampleStore(), router=FixedRouter(Topic.OFF_TOPIC), public_search=False)
                await bot.answer("空弦留在常驻池的概率？", "group", "member")
                self.assertIn(decode(code).description(), model.requests[0]["instructions"])
                self.assertIn(decode(code).description(), bot.conversations["group", "member"].exchanges[-1][2])
                self.assertEqual((await asyncio.to_thread(current_bans)).code, code)
        await asyncio.gather(check("MNAV"), check("GCSF"))
        self.assertIsNone(current_bans())

    async def test_image_safety(self):
        for url in ("http://127.0.0.1/a", "https://gchat.qpic.cn@localhost/", "file:///etc/passwd",
                    "https://gchat.qpic.cn.invalid/", "https://gchat.qpic.cn:1443/"):
            self.assertIsNone(await _cdn(url))

    async def test_originals_through_onebot_and_real_recognizer(self):
        if not all((ROOT/(name+".png")).is_file() for name in CAPTURES):
            self.skipTest("private captures are not installed")
        sent = []

        def bridge(request):
            body = json.loads(request.content)
            if request.url.path == "/get_image":
                data = {"file": str(ROOT / body["file"])}
            else:
                sent.append(body["message"][0]["data"]["text"])
                data = {"message_id": 1000 + len(sent)}
            return httpx.Response(200, json={"retcode": 0, "data": data})

        async def no_model(*args):
            self.fail("unexpected model request")

        app = create_app(no_model, bot_qq=str(BOT), onebot_api_token=TOKEN, onebot_post_secret=SECRET,
                         allowed_groups=[str(GROUP)], transport=httpx.MockTransport(bridge))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for n, (name, expected) in enumerate(CAPTURES.items()):
                image = group_event(message=[{"type": "image", "data": {"file": name+".png"}}])
                for i, event in enumerate((command_event("/ban"), image)):
                    await post_event(client, dict(event, message_id=2000+n*2+i))
                    await app.state.queue.join()
                match = decode(expected)
                self.assertIn("▸ 核心禁用\n" + "、".join(match.core), sent[-1])
                self.assertIn("▸ 附加禁用\n" + "、".join(match.addon), sent[-1])
                self.assertIn("-ban " + match.han, sent[-1])
        self.assertEqual(len(sent), 6)

    async def test_history_warning_keeps_example_last(self):
        uploads = BanUploads(None, "bot", "group")
        with patch.object(uploads, "_history", side_effect=sqlite3.OperationalError()):
            brief = await uploads._record(decode("JJGB"), COMMAND_SCHEMES["slash_mention"].render)
        self.assertEqual(brief.splitlines()[-2:], ["最近记录保存失败，代号仍然有效。", "例：/ask -ban 奥木 你的问题"])

    async def test_random_bans_local_history_and_pending_prompt(self):
        sent = []

        def bridge(request):
            sent.append(json.loads(request.content)["message"][0]["data"]["text"])
            return httpx.Response(200, json={"retcode": 0, "data": {"message_id": 900+len(sent)}})

        async def answer(*args, **kwargs):
            self.fail("random draw must not call the model")

        with tempfile.TemporaryDirectory() as folder:
            memory = GroupMemory(Path(folder)/"history.db")
            app = create_app(answer, bot_qq=str(BOT), onebot_api_token=TOKEN, onebot_post_secret=SECRET,
                             allowed_groups=[str(GROUP)], task_memory=memory, transport=httpx.MockTransport(bridge))
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                commands = ["/ban", "/ban 随机", "/ban random", "/ban list", "/ban cancel"]
                with patch("stronghold.ban_upload.random_bans", side_effect=[decode("MATK"), decode("MAAB")]) as draw:
                    for i, command in enumerate(commands, 1):
                        await post_event(client, dict(command_event(command), message_id=i))
                        await app.state.queue.join()
                    self.assertEqual(draw.call_count, 2)
                with patch("stronghold.ban_upload.random_bans", return_value=decode("GCSF")) as draw:
                    for i, (cmd, count) in enumerate((("抽卡", 10), ("抽卡 1", 1), ("随机 3", 3), ("random 30", 30)), 6):
                        await post_event(client, dict(command_event("/ban " + cmd), message_id=i))
                        await app.state.queue.join()
                        lines = sent[-1].splitlines()
                        self.assertEqual(lines[1:], ["#062222 灯万 · GCSF　水灯心（维多利亚，出池） × 万顷（明日方舟，借字）　出池示例：水灯心 / 淬羽赫默"] * count)
                        self.assertNotIn("禁用", sent[-1])
                    for i, value in enumerate(("0", "31", "-1", "3 4", "abc", "9"*500), 10):
                        await post_event(client, dict(command_event("/ban random " + value), message_id=i))
                        await app.state.queue.join()
                        self.assertIn("一次可抽", sent[-1])
                    self.assertEqual(draw.call_count, 44)
                await post_event(client, dict(command_event("/ban #062222"), message_id=16))
                await app.state.queue.join()
                self.assertIn("作战记录「灯万」· GCSF · #062222", sent[-1])
                self.assertIn("核心禁用", sent[-1])
            self.assertEqual(len(sent), 16)
            self.assertIn("随机 Ban 位", sent[1])
            self.assertIn("「莱淬」· MATK · #101980", sent[1])
            self.assertIn("莱淬 · MATK · #101980", sent[3])
            self.assertEqual(sent[2].splitlines()[-1], "例：/ask -ban 莱未 你的问题")
            self.assertLess(sent[3].index("MAAB"), sent[3].index("MATK"))
            self.assertIn("已取消等图", sent[4])
            self.assertEqual(BanUploads(memory, str(BOT), str(GROUP))._history(), ["MAAB", "MATK"])
            with closing(memory._connect()) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM answer_tasks").fetchone()[0], 0)

    async def test_signed_webhook_dialog_codes_and_task(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        memory = GroupMemory(Path(directory.name)/"memory.db")
        sent, reads, asks = [], [], []
        def bridge(request):
            body = json.loads(request.content)
            if request.url.path == "/get_image":
                reads.append(body["file"])
                data = {"base64": base64.b64encode(b"capture").decode()}
            else:
                sent.append(body["message"][0]["data"]["text"])
                data = {"message_id": 800+len(sent)}
            return httpx.Response(200, json={"retcode": 0, "data": data})

        async def answer(question, group, user, *, context_mode="auto"):
            asks.append((question, current_bans()))
            return "已核对"

        app = create_app(answer, bot_qq=str(BOT), onebot_api_token=TOKEN, onebot_post_secret=SECRET,
                         allowed_groups=[str(GROUP)], task_memory=memory, transport=httpx.MockTransport(bridge))
        async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            async def send(number, text="", user=MEMBER, count=1):
                pic = {"type":"image", "data":{"file":"pic.jpg"}}
                event = command_event(text) if text else group_event(message=[pic]*count)
                result = await post_event(client, dict(event, message_id=number, user_id=user))
                self.assertEqual(result.status_code, 204)
                await app.state.queue.join()

            with patch("stronghold.ban_upload.recognize", side_effect=[BanImageError("图标不清楚。"), decode("GCSF")]):
                await send(1)
                await send(2, "/ban")
                self.assertTrue(sent[-1].startswith("正在等待作战简报……\n"))
                self.assertIn("左侧三排盟约图标", sent[-1])
                self.assertIn("/ban cancel", sent[-1])
                await send(3, user=MEMBER+1)
                await send(4, count=2)
                self.assertIn("作战简报读取失败\n一次只能识别一张图", sent[-1])
                self.assertEqual(reads, [])
                await send(5)
                self.assertIn("作战简报读取失败\n图标不清楚。", sent[-1])
                self.assertIn("2 分钟内直接重发即可，无需重新发起指令。", sent[-1])
                await send(6)
                await send(6)
                await send(7)
                self.assertEqual(reads, ["pic.jpg", "pic.jpg"])
                self.assertTrue(sent[-1].startswith("卫戍协议 · 作战简报\n"))
                self.assertEqual(sent[-1].splitlines()[-1], "例：/ask -ban 灯万 你的问题")
                await send(8, "/ban list")
                self.assertIn("GCSF", sent[-1])
                await send(9, "/ban")
                await send(10, "/ban cancel")
                await send(11)
                self.assertEqual(len(reads), 2)
                await send(12, "/ask -ban ZZZZ 四本呢")
                self.assertIn("无效", sent[-1])
                self.assertFalse(asks)
                with closing(memory._connect()) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM answer_tasks").fetchone()[0], 0)
                await send(13, "/ask -ban 灯万 四本呢")
                await send(14, "/ask 没指定")
                self.assertEqual(asks, [("四本呢",decode("GCSF")), ("没指定",None)])
                await send(150, "/ban makinoraye")
                self.assertIn("无效", sent[-1])
                await send(151, "/ask -ban MakinoRaye 还有谁")
                self.assertIn("无效", sent[-1])
                await send(152, "/follow 五本呢 --ban=hanazonoamy")
                self.assertIn("无效", sent[-1])
                self.assertEqual(len(asks), 2)
                await send(15, "/ban gcsf")
                self.assertIn("作战记录「灯万」· GCSF", sent[-1])
                self.assertNotIn("/ask", sent[-1])
                named_reply = sent[-1]
                await send(16, "/ban 灯万")
                self.assertEqual(named_reply, sent[-1])
                await send(17, "/ban list")
                self.assertIn("灯万 · GCSF", sent[-1])
                await send(18, "/ask -ban gCsF 还有谁")
                await send(19, "/follow 五本呢 --ban=耀寻")
                self.assertEqual(asks[-2:], [("还有谁", decode("GCSF")), ("五本呢", decode("MNAV"))])
                tasks = TaskStore(memory, str(BOT), str(GROUP))
                self.assertEqual((tasks.get(3).ban_code, tasks.get(4).ban_code), ("GCSF", "MNAV"))
                await send(20, "/ban 贝帝")
                self.assertIn("作战记录「贝帝」· APCK", sent[-1])
                await send(21, "/ask -ban 贝帝 四本呢")
                await send(22, "/follow -ban 贝帝 五本呢")
                self.assertEqual((tasks.get(5).ban_code, tasks.get(6).ban_code), ("APCK", "APCK"))
                self.assertEqual(asks[-2:], [("四本呢", decode("APCK")), ("五本呢", decode("APCK"))])
                await send(23, "/ask -ban #062222 四本呢")
                await send(24, "/follow -ban 101980 五本呢")
                self.assertEqual((tasks.get(7).ban_code, tasks.get(8).ban_code), ("GCSF", "MATK"))
                self.assertEqual(asks[-2:], [("四本呢", decode("GCSF")), ("五本呢", decode("MATK"))])
        self.assertEqual(TaskStore(memory, str(BOT), str(GROUP)).get(1).ban_code, "GCSF")
        self.assertEqual(BanUploads(memory, str(BOT), str(GROUP))._history(), ["GCSF"])
        self.assertEqual(BanUploads(memory, str(BOT), "other")._history(), [])
