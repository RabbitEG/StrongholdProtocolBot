import sqlite3
import tempfile
import unittest
from pathlib import Path

import httpx

from stronghold.live_reference import LiveReferenceStore


class LiveReferenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "live.sqlite3"
        self.revision = 11
        self.description = "马特奥的近卫攻击产生爆破。"
        self.unavailable = False
        self.calls = []
        self.store = LiveReferenceStore(self.path, transport=httpx.MockTransport(self.reply))

    def reply(self, request):
        self.assertEqual(request.url.host, "prts.wiki")
        self.assertEqual(request.url.path, "/api.php")
        parameters = request.url.params
        self.calls.append(parameters["action"])
        if self.unavailable:
            return httpx.Response(503)
        if parameters["action"] == "query":
            return httpx.Response(200, json={"query": {
                "pages": [{"ns": 0, "title": "马特奥的近卫", "pageid": 101}],
                "search": [{"ns": 0, "title": "马特奥的近卫/spine", "pageid": 102}],
            }})
        self.assertEqual(parameters["pageid"], "101")
        return httpx.Response(200, json={"parse": {
            "title": "马特奥的近卫", "pageid": 101, "revid": self.revision,
            "text": (
                '<div class="mw-parser-output"><h2><span id="级别0">级别0</span></h2>'
                f"<p>{self.description}</p></div>"
            ),
        }})

    async def test_online_result_is_a_fetched_section_and_persists_with_revision(self):
        result = await self.store.search_web("马特奥的近卫")

        self.assertEqual(self.calls, ["query", "parse"])
        self.assertEqual(result["pages_cached"], 1)
        first = result["matches"][0]
        self.assertEqual(first["section"], "级别0")
        self.assertEqual(first["revision"], 11)
        self.assertIn("oldid=11#", first["url"])
        self.assertIn(self.description, first["text"])
        self.assertEqual(first["provenance"], "prts_web_live")

        cached = LiveReferenceStore(self.path).search_cached("马特奥的近卫")[0]
        self.assertEqual(cached["provenance"], "prts_web_cache")
        self.assertEqual(cached["fetched_at"], first["fetched_at"])

    async def test_missing_revision_never_enters_cache(self):
        self.revision = None
        result = await self.store.search_web("马特奥的近卫")

        self.assertEqual(result["pages_cached"], 0)
        self.assertTrue(result["warnings"])
        self.assertEqual(result["matches"], [])
        self.assertFalse(self.path.exists())

    async def test_same_revision_refreshes_rendered_text_and_latest_saved_revision_is_preferred(self):
        await self.store.search_web("马特奥的近卫")
        self.description = "马特奥的近卫在模板更新后使用直击爆破弹。"
        await self.store.search_web("马特奥的近卫")
        self.assertEqual(self.store.status()["article_revisions"], 1)
        self.assertEqual(self.store.status()["passages"], 1)
        self.assertIn("模板更新", self.store.search_cached("马特奥的近卫")[0]["text"])

        self.revision = 12
        self.description = "马特奥的近卫有独立的爆破伤害。"
        await self.store.search_web("马特奥的近卫")
        self.assertEqual(self.store.status()["article_revisions"], 2)
        self.assertEqual({hit["revision"] for hit in self.store.search_cached("马特奥的近卫")}, {12})
        with sqlite3.connect(self.path) as connection:
            self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    async def test_network_failure_uses_separately_labelled_cached_evidence(self):
        await self.store.search_web("马特奥的近卫")
        self.unavailable = True

        result = await self.store.search_web("马特奥的近卫")

        self.assertEqual(result["pages_cached"], 0)
        self.assertTrue(result["warnings"])
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["cached_matches"][0]["provenance"], "prts_web_cache")

    async def test_urls_credentials_and_qq_ids_do_not_leave_the_app(self):
        for query in ("https://example.test/a", "sk-proj-not-a-real-secret-value", "QQ号 123456789"):
            with self.subTest(query=query), self.assertRaises(ValueError):
                await self.store.search_web(query)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.status()["article_revisions"], 0)
