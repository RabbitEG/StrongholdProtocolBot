"""Identity and thumbnail tests require neither the game database nor third-party artwork."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from stronghold import avatars
from stronghold.operator_data import PROFESSIONS
from stronghold.pool_state import snapshot
from tools import operator_avatars as maintenance


def square(rgb="orange", size=180):
    stream = BytesIO()
    Image.new("RGB", (size, size), rgb).save(stream, "PNG")
    return stream.getvalue()


class IdentityTests(unittest.TestCase):
    def test_pool_and_self_selected_have_verified_forms(self):
        pool = snapshot()["operators"]
        self.assertEqual(len(pool), 144)
        self.assertEqual(len({row["prototype_id"] for row in pool}), 90)
        self.assertEqual(len(maintenance.targets()), 148)
        for row in pool:
            op = avatars.resolve(row["name"])
            self.assertEqual(op.profession, PROFESSIONS[row["profession"]], row["name"])
        self.assertEqual(len({op.char_id for op in maintenance.targets()}), 148)
        self.assertTrue(all(op.char_id in avatars.checksums() for op in maintenance.targets()))
        self.assertTrue(all(maintenance.targets(True)))
        self.assertEqual(len(set(avatars.checksums().values())), len(avatars.checksums()))
        self.assertEqual([avatars.resolve(n).char_id for n in ("空弦", "远牙", "W")],
                         ["char_332_archet", "char_430_fartth", "char_113_cqbw"])

    def test_alternates_aliases_and_templates(self):
        for a, b in [("鲨鲨", "幽灵鲨"), ("归鲨", "归溟幽灵鲨"), ("异拉", "荒芜拉普兰德"),
                     ("拉狗", "拉普兰德"), ("ew", "维什戴尔"), ("奶兔", "阿米娅"), ("剑兔", "阿米娅（近卫）")]:
            self.assertEqual(avatars.resolve(a).name, avatars.resolve(b).name)
        self.assertNotEqual(avatars.resolve("归鲨"), avatars.resolve("幽灵鲨"))
        self.assertNotEqual(avatars.resolve("拉狗"), avatars.resolve("异拉"))
        self.assertEqual(avatars.resolve("阿米娅", pool=False).profession, "术师")
        self.assertEqual(avatars.resolve("阿米娅", "char_1001_amiya2").profession, "近卫")
        self.assertEqual(avatars.resolve("阿米娅").profession, "医疗")
        self.assertEqual(avatars.resolve("术兔").profession, "术师")

    def test_ambiguous_and_untrusted_fields(self):
        for field in ("Sharp", "暮落", "空弦转近卫", "拿空弦还是W", "未收录", "<img src=x>", [], None):
            self.assertIsNone(avatars.resolve(field))
        self.assertEqual(avatars.resolve("Sharp", "char_508_aguard").char_id, "char_508_aguard")
        self.assertIsNone(avatars.resolve("W", "../char_113_cqbw"))
        self.assertIsNone(avatars.avatar_bytes(avatars.Identity("../avatar", "W", "狙击")))


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.op = avatars.resolve("空弦")
        self.data = square()
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "pack"
        self.folder.mkdir()
        self.dest = self.folder / (self.op.char_id + ".png")
        self.enterContext(patch.object(avatars, "PACK", self.folder))
        self.enterContext(patch.object(avatars, "checksums", return_value={
            self.op.char_id: sha256(self.data).hexdigest(),
        }))

    def test_reload_after_wrong_role_corruption_oversize_and_symlink(self):
        self.assertIsNone(avatars.avatar_bytes(self.op))
        self.dest.write_bytes(self.data)
        self.assertEqual(avatars.avatar_bytes(self.op), self.data)
        for invalid in (square("purple"), b"bad PNG", b"X" * (avatars.MAX_BYTES + 1)):
            self.dest.write_bytes(invalid)
            self.assertIsNone(avatars.avatar_bytes(self.op))
        other = self.folder / "other.png"
        other.write_bytes(self.data)
        self.dest.unlink()
        self.dest.symlink_to(other)
        self.assertIsNone(avatars.avatar_bytes(self.op))
        self.dest.unlink()
        self.dest.write_bytes(self.data)
        self.assertEqual(avatars.avatar_bytes(self.op), self.data)

    def test_decode_validation_is_independent_of_digest(self):
        for bad in (square(size=1024), b"<svg></svg>", self.data[:80]):
            self.assertFalse(avatars.validate(bad, sha256(bad).hexdigest()))

    def test_wrong_origin_and_oversize_response_never_install(self):
        info = dict(mime="image/png", width=180, height=180, size=len(self.data), url="https://invalid.test/x")
        with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=self.data+b"x"))) as client:
            with self.assertRaisesRegex(ValueError, "来源"):
                maintenance.download(client, self.op, info)
            info["url"] = "https://media.prts.wiki/a/aa/头像_空弦.png"
            with self.assertRaisesRegex(ValueError, "过大"):
                maintenance.download(client, self.op, info)
        self.assertFalse(self.dest.exists())

    def test_offline_refresh_preserves_valid_cache(self):
        maintenance.install(self.op, self.data)
        def offline(request):
            raise httpx.ConnectError("offline")
        with httpx.Client(transport=httpx.MockTransport(offline)) as client:
            with self.assertRaises(httpx.ConnectError):
                maintenance.refresh(client, [self.op], True)
        self.assertEqual(avatars.avatar_bytes(self.op), self.data)
