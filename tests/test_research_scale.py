"""Exercise direct, batched and resumed simulation budgets without production changes."""
import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from stronghold.battle_engine import BATTLE_NAME, BattleEngine
from stronghold.battle_workers import matrix_batches
from stronghold.research import Research, check_scale
from stronghold.task_context import _CURRENT
from tests.test_battle_engine import fixed_scope_input
from tests import test_high_stability


class SimulationScale(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        store = Mock()
        store.get.return_value.usage = {}
        self.run = SimpleNamespace(store=store, plan={}, ticket=SimpleNamespace(id=10))
        self.confirm = AsyncMock(return_value=False)
        self.study = self.run.research = Research(self.run, AsyncMock(), self.confirm)
        token = _CURRENT.set(self.run)
        self.addCleanup(_CURRENT.reset, token)

    @unittest.skipUnless(os.getenv("STRONGHOLD_ENGINE_ROOT"), "需要本地战斗引擎")
    async def test_direct_batch_accounts_once_and_preflights_before_crossing_limit(self):
        engine = BattleEngine.configured()
        args = dict(fixed_scope_input(7), time_s=10)
        original = BattleEngine._invoke
        receipts = []

        def invoke(engine, payload, *rest, **kwargs):
            result = original(engine, payload, *rest, **kwargs)
            receipts.append((result.get("simulations"), "batch_plan" in result))
            return result

        with patch.dict(os.environ, STRONGHOLD_CONFIRM_SIM_SECONDS="40"), patch.object(BattleEngine, "_invoke", invoke):
            first = await asyncio.to_thread(engine.run, BATTLE_NAME, args)
            self.assertTrue(first["complete"])
            self.assertEqual(receipts, [(4, False)])
            self.confirm.assert_not_awaited()
            self.assertEqual((self.study.samples, self.study.spent), (4, 40))
            with self.assertRaisesRegex(ValueError, "未授权"):
                await asyncio.to_thread(engine.run, BATTLE_NAME, args)
            self.assertEqual(receipts[-1], (None, True))
            self.confirm.assert_awaited_once()
            self.assertEqual((self.study.samples, self.study.spent), (4, 40))
            self.assertEqual(self.run.plan["research"]["spent"], 40)

    async def test_only_missing_matrix_parts_reserve_more_time(self):
        matrix = test_high_stability.MatrixReliabilityTests()
        matrix.setUp()
        self.addCleanup(matrix.doCleanups)
        self.run.evidence = matrix.store
        matrix.run = self.run
        with patch.dict(os.environ, STRONGHOLD_CONFIRM_SIM_SECONDS=str(2880 * 240)):
            matrix.engine.fail = True
            partial = await asyncio.to_thread(matrix.experiment, 64)
            self.assertFalse(partial["complete"])
            self.assertEqual(self.study.samples, 1920)
            matrix.engine.fail = False
            for count in (1, 2):
                matrix.engine.executed.clear()
                result = await asyncio.to_thread(matrix.experiment, 64)
                self.assertTrue(result["complete"])
                self.assertEqual(result["simulations"], 1920)
                self.assertEqual(result["batch_progress"]["restored"], count)
                self.assertEqual(len(matrix.engine.executed), 2-count)
                self.assertEqual(self.study.samples, 2880)
            self.confirm.assert_not_awaited()

    async def test_programming_permission_covers_only_this_attempts_programs(self):
        self.study.programs = 12
        self.confirm.side_effect = [True, False]
        self.assertTrue(await self.study.before("calculate_python"))
        self.assertTrue(await self.study.before("calculate_python"))
        self.confirm.assert_awaited_once()
        with patch.dict(os.environ, STRONGHOLD_CONFIRM_SIM_SECONDS="10"):
            with self.assertRaisesRegex(ValueError, "未授权"):
                await asyncio.to_thread(check_scale, 2, 10)
        self.assertEqual(self.confirm.await_count, 2)
        self.assertEqual((self.study.programs, self.study.samples), (14, 0))

    async def test_one_accepted_batch_cannot_approve_another_or_a_new_proposal(self):
        self.confirm.side_effect = [True, True, True, False]
        self.assertTrue(await self.study.expand("只比较两个代表点的公式"))
        self.assertTrue(await self.study.expand("只比较两个代表点的公式"))
        with patch.dict(os.environ, STRONGHOLD_CONFIRM_SIM_SECONDS="10"):
            await asyncio.to_thread(check_scale, 4, 10)
            await asyncio.to_thread(check_scale, 4, 10)
            with self.assertRaisesRegex(ValueError, "未授权"):
                await asyncio.to_thread(check_scale, 500, 10)
        self.assertEqual(self.confirm.await_count, 4)
        self.assertEqual((self.study.samples, self.study.spent), (8, 80))

    def test_no_unreserved_replay_if_a_saved_part_disappears(self):
        engine, store = Mock(), Mock()
        store.lookup.return_value = None
        with matrix_batches(engine, {}, [{}], store, enabled=False, reuse={0}) as batches:
            _, _, result, cached = next(batches)
        self.assertFalse(cached)
        self.assertIn("补测", result["error"])
        engine._execute.assert_not_called()
