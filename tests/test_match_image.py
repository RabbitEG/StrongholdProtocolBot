"""A screenshot selects a match only with an explicit request from its sender."""
import asyncio
from unittest.mock import AsyncMock, patch
import unittest

from stronghold.ban_codes import decode
from stronghold.ban_upload import BanUploads
from stronghold.ban_scan import BanImageError
from tests import test_match_selection as harness
from tests.test_ban_codes import CAPTURES, ROOT
from tests.test_qq import MEMBER, command_event, post_event


class InlineMatch(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = harness.MatchSelection.asyncSetUp
    send = harness.MatchSelection.send

    async def picture(self, text="/ban use", user=MEMBER, count=1, quote=False, wait=True):
        self.number += 1
        event = command_event(text, message_id=self.number, user_id=user)
        if quote:
            event["message"].insert(0,dict(type="reply",data=dict(id="801")))
        event["message"].extend(dict(type="image",data=dict(file="screen.png"))
                                for _ in range(count))
        self.assertEqual((await post_event(self.client,event)).status_code,204)
        if wait:
            await self.app.state.queue.join()
            return self.sent[-1]

    async def test_real_screenshot_pins_only_my_next_explicit_question(self):
        name, code = next(iter(CAPTURES.items()))
        image = ROOT/(name+".png")
        if not image.is_file():
            self.skipTest("private captures are not installed")
        self.images["screen.png"] = image
        response = await self.picture()
        for part in ("已选为你",code,"核心禁用","/ask -局"):
            self.assertIn(part,response)
        self.assertIn("还没选局",await self.send("/ban current",MEMBER+1))
        self.assertIn(code,await self.send("/ban use",MEMBER+1,reply=801))
        await self.send("/ask -局 补谁")
        await self.send("/ask 独立题")
        self.assertEqual([q[-1] for q in self.asked],[code,""])

    async def test_lookup_only_failure_and_conflicting_requests_keep_previous_choice(self):
        await self.send("/ban use MATK")
        with patch.object(BanUploads,"_scan",new_callable=AsyncMock,return_value=decode("DMGR")) as scan:
            self.assertIn("DMGR",await self.picture("/ban"))
            self.assertNotIn("已选为你",self.sent[-1])
            self.assertIn("一张图",await self.picture(count=2))
            self.assertIn("别同时",await self.picture(quote=True))
            self.assertIn("别同时",await self.picture("/ban use AAAA"))
            scan.assert_awaited_once()
            scan.side_effect = BanImageError("缺图标")
            self.assertIn("未更改本局",await self.picture())
            self.assertIn("/ban use",self.sent[-1])
        self.assertIn("MATK",await self.send("/ban current"))
        self.assertFalse(self.asked)

    async def test_slow_scan_must_not_overwrite_selection_or_clear(self):
        for cmd, expected in (("/ban use DMGR","DMGR"),("/ban clear","还没选局"),("/ban cancel","MATK"),
                              ("new_image","MNAV")):
            await self.send("/ban use MATK")
            ready, release = asyncio.Event(), asyncio.Event()
            async def slow(image, bridge):
                if ready.is_set():
                    return decode("MNAV")
                ready.set()
                await release.wait()
                return decode("AAAA")
            with self.subTest(cmd=cmd), patch.object(BanUploads,"_scan",side_effect=slow):
                await self.picture(wait=False)
                await asyncio.wait_for(ready.wait(),2)
                if cmd == "new_image":
                    await self.picture(wait=False)
                else:
                    await self.send(cmd,wait=False)
                await asyncio.sleep(0)
                release.set()
                await self.app.state.queue.join()
                self.assertNotIn("AAAA","".join(self.sent))
                self.assertIn(expected,await self.send("/ban current"))

    async def test_two_players_have_independent_scans(self):
        ready, release = asyncio.Event(), asyncio.Event()
        async def scan(image, bridge):
            if ready.is_set():
                return decode("MNAV")
            ready.set()
            await release.wait()
            return decode("GCSF")
        with patch.object(BanUploads,"_scan",side_effect=scan):
            await self.picture(wait=False)
            await asyncio.wait_for(ready.wait(),2)
            await self.picture(user=MEMBER+1,wait=False)
            release.set()
            await self.app.state.queue.join()
        self.assertIn("GCSF",await self.send("/ban current"))
        self.assertIn("MNAV",await self.send("/ban current",MEMBER+1))
