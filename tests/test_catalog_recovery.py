"""Cold catalog reads may time out on busy machines. Do not retry invalid inputs."""
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from stronghold.battle_engine import BattleEngine, CATALOG_NAME


class CatalogRecovery(unittest.TestCase):
    def test_retry_only_an_isolated_timeout(self):
        engine = BattleEngine(Path("."), Path("node"))
        timeout = ValueError("本地计算超过 12 秒，请分批运行")
        timeout.__cause__ = subprocess.TimeoutExpired("node", 12)
        with patch.object(BattleEngine, "_invoke", side_effect=[timeout, {"round15": []}]) as invoke:
            self.assertEqual(engine.run(CATALOG_NAME, {"round15": True})["round15"], [])
            self.assertEqual(invoke.call_count, 2)
            self.assertEqual(invoke.call_args_list[0], invoke.call_args_list[1])
        for exc, count in [(ValueError("无效参数"), 1), (timeout, 2)]:
            with patch.object(BattleEngine, "_invoke", side_effect=exc) as invoke:
                with self.assertRaises(ValueError):
                    engine.run(CATALOG_NAME, {})
                self.assertEqual(invoke.call_count, count)
