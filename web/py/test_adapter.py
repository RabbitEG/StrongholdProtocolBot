"""Check browser adapters against the original functions and public bundle boundary."""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(ROOT))
from adapter import dispatch
from build import build
from stronghold.ban_pool import lookup_ban_pool
from stronghold.pool_query import query_pool
from stronghold.probability import calculate_draw_probability
from stronghold.round_rewards import lookup_round_rewards
from stronghold.store import KnowledgeStore

class AdapterTests(unittest.TestCase):
    def test_draw_matches_original(self):
        args = dict(population=10, targets=2, draws=3)
        self.assertEqual(dispatch("calculate_draw_probability", args), calculate_draw_probability(**args))

    def test_round_matches_original(self):
        self.assertEqual(dispatch("lookup_round_rewards", {}), lookup_round_rewards())

    def test_pool_matches_database(self):
        store = KnowledgeStore()
        if not store.path.exists():
            self.skipTest("本机没有额外的干员资料库")
        args = dict(tier=4, banned_covenants=["炎", "乌萨斯", "精准", "奥术"])
        original = lookup_ban_pool(store, **args)
        web = dispatch("lookup_ban_pool", args)
        self.assertEqual(web["roster"], original["roster"])

    def test_category_and_stacking(self):
        result = dispatch("lookup_ban_pool", {"query": {"catalog": {"stacking": True}}})
        self.assertIn("卡达", {r["name"] for r in result["catalog"]})
        self.assertTrue(all(r["trait_category"] in {"持续叠加", "单次叠加"} for r in result["catalog"]))

    def test_trait_text_filters_rejected(self):
        with self.assertRaisesRegex(ValueError, "特质资料"):
            dispatch("lookup_ban_pool", {"query": {"catalog": {"trait_contains": "召唤"}}})

    def test_artifact_contains_only_approved_source(self):
        with tempfile.TemporaryDirectory() as d:
            catalog = build(d)
            self.assertTrue(any(x["name"] == "lookup_ban_pool" and x["available"] for x in catalog))
            self.assertFalse(any(x["name"] == "calculate_python" and x["available"] for x in catalog))
            with zipfile.ZipFile(Path(d) / "engine.zip") as z:
                names = z.namelist()
                self.assertTrue(any(x.startswith("pypinyin-licenses/") for x in names))
                self.assertTrue(all(n.startswith(("stronghold/", "pypinyin/", "pypinyin-licenses/")) or n == "web_adapter.py" for n in names))
                self.assertFalse(any(n.endswith((".sqlite", ".sqlite3", ".png", ".pyc")) for n in names))
                self.assertFalse(any("/private/" in n or n.endswith(".env") for n in names))
                self.assertTrue({"stronghold/ban_scan.py", "stronghold/ban_pool.py"} <= set(names))
                self.assertFalse(set(names) & {
                    "stronghold/_personal_auth.py", "stronghold/personal.py", "stronghold/qq.py",
                    "stronghold/providers.py", "stronghold/billing.py", "stronghold/group_memory.py",
                    "stronghold/assistant.py", "stronghold/settings.py", "stronghold/tasks.py",
                })

if __name__ == "__main__":
    unittest.main()
