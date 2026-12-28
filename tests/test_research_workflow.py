"""Protocol invariants independent of operators, the game adapter and network."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from stronghold.appendix import rate_tables, weight_checks
from stronghold.battle_scope import sweep_view
from stronghold.discussions import intent
from stronghold.live_reference import public_query
from stronghold.research import Research, check_scale, initial_value, public_note
from stronghold.task_context import _CURRENT


def experiment():
    def plan(x):
        fights = [dict(target=k,units={"a":{"leader_damage":v+x},"b":{"leader_damage":60}})
                  for k,v in [("1:a",90),("1:b",90),("2:a",10)]]
        point = dict(fights=fights,complete=True,bonds={"axis":dict(active=True,layers=x)})
        return dict(label=str(x),layers={"axis":x},focus=["a","b"],points=[point],
                    roster=[{"uid":s,"name":s,"skillIndex":0} for s in "ab"])
    return dict(_partial_verified=True,complete=True,plans=[plan(0),plan(20)],window_s=100,seeds=[7,8],
                metric="leader_damage",targets=dict.fromkeys(("1:a","1:b","2:a")),layer_names={"axis":"测试"})


class RateTables(unittest.TestCase):
    def setUp(self):
        unit = dict(rate_metric="damage", damage=42, first_deploy_s=0, first_start_s=2,
                    starts_seen=2, skill_dps=0, cycle_dps=None)
        point = dict(complete=True, fights=[dict(target="fixed", units={"a":unit})])
        a = dict(label="短弓", focus=["a"], roster=[dict(uid="a",name="甲",skillIndex=1)], points=[point])
        b = deepcopy(a)
        b["label"] = "长弓"
        self.batch = dict(_partial_verified=True, complete=True, window_s=20, seeds=[7,8],
                          metric="damage", targets={"fixed":{"name":"木桩"}}, plans=[a,b])
        self.plan = b
        self.fight = b["points"][0]["fights"][0]
        self.unit = self.fight["units"]["a"]

    def test_no_cast_missing_and_zero_are_three_different_measurements(self):
        self.unit.update(starts_seen=0, first_start_s=None, skill_dps=None, damage=37)
        original = deepcopy(self.batch)
        table, = rate_tables(self.batch)
        self.assertEqual(self.batch, original)
        self.assertIn("甲 S2", table["title"])
        self.assertEqual(table["rows"], [["短弓","2.00","0.00","—","42.00"], ["长弓","未开技","—","—","37.00"]])
        self.assertIn("扣血时刻", table["note"])
        self.assertFalse(table["note"].startswith(" ·"))
        self.unit.update(first_deploy_s=None)
        self.assertEqual(next(rate_tables(self.batch))["rows"][1][1], "—")
        self.unit.update(first_start_s=4, starts_seen=1, cycle_dps=31.25)
        self.assertEqual(next(rate_tables(self.batch))["rows"][1][1:4], ["4.00（1/2）","—","31.25"])

    def test_do_not_combine_different_conditions_or_ambiguous_plan_names(self):
        for changes in (dict(label="短弓"), dict(layers={"unknown":5}), dict(warmup_s=2),
                        dict(roster=[dict(uid="a",name="甲",skillIndex=2)]),
                        dict(output_windows_s=[[2,8]]), dict(effective_output_s=12)):
            batch = deepcopy(self.batch)
            batch["plans"][1].update(changes)
            tables = list(rate_tables(batch))
            self.assertEqual(len(tables),2,changes)
            if "output_windows_s" in changes or "effective_output_s" in changes:
                self.assertIn("有效输出",tables[1]["note"])
                self.assertNotIn("全窗",tables[1]["headers"][-1])
        self.batch["targets"]["other"] = {"name":"另一状态"}
        self.assertEqual(len(list(rate_tables(self.batch))),2)

    def test_unverified_fights_and_different_denominators_are_excluded(self):
        self.fight["warnings"] = ["样本不足"]
        self.assertEqual(len(next(rate_tables(self.batch))["rows"]),1)
        self.fight.clear()
        self.fight.update(target="fixed", units={"a":dict(self.unit,rate_metric="leader_damage")})
        self.assertEqual(len(next(rate_tables(self.batch))["rows"]),1)
        self.batch["_partial_verified"] = False
        self.assertFalse(list(rate_tables(self.batch)))


class EvidenceTests(unittest.TestCase):
    def test_means_match_states_and_do_not_replace_observations(self):
        raw = experiment()
        copy = deepcopy(raw)
        table, = weight_checks(sweep_view(raw,"axis"))
        self.assertEqual(table["rows"][:2],[["0","按状态","63","60"],["0","按领袖","50","60"]])
        self.assertEqual(raw,copy)
        raw["plans"][1]["points"][0]["fights"].pop()
        self.assertFalse(weight_checks(sweep_view(raw,"axis")))

    def test_scan_needs_only_one_changing_variable_and_active_points(self):
        for case in ("inactive","duplicate","other","single"):
            batch = experiment()
            plan = batch["plans"][0]
            if case == "inactive":
                plan["points"][0]["bonds"]["axis"]["active"]=False
            if case == "duplicate":
                plan["points"][0]["bonds"]["axis"]["layers"]=20
            if case == "other":
                plan["roster"][0]["skillIndex"]=2
            if case == "single":
                batch["plans"].pop()
            self.assertIs(sweep_view(batch,"axis"),batch)

    def test_early_calculated_conditions_require_known_numbers(self):
        from stronghold.research import opening_parameters
        def row(layers):
            return "evaluate_covenant",dict(covenant="样本",layers=layers,base={"attack_speed_bonus":layers*2})
        self.assertFalse(opening_parameters([]))
        self.assertFalse(opening_parameters([("other",row(1)[1])]))
        preview = opening_parameters([row(2),row(3),row(7)])
        self.assertIn("攻速增加 14",preview)
        self.assertIn("以基础效果已激活为前提",preview)

    def test_separating_tables_preserves_their_explanations(self):
        from stronghold.appendix import report_sections
        parts = [dict(kind="table",appendix=True,rows=[[str(i)] for i in range(15)]),
                 dict(kind="paragraph",appendix=True,text="初算难以代表其他状态。")]
        main = report_sections(parts,False)
        self.assertEqual([item["text"] for item in main],["初算难以代表其他状态。"])
        self.assertFalse(main[0]["appendix"])
        self.assertEqual(parts,report_sections(parts,True))

    def test_preview_requires_execution(self):
        row = dict(conditions="3人",metric="攻击",unit="点",value=10,omitted="装备",next="对照")
        result = {"result":{"initial":row}}
        self.assertFalse(initial_value(result))
        result["execution"]="isolated_python"
        self.assertIn("10点",initial_value(result))
        row["value"]=float('nan')
        self.assertFalse(initial_value(result))
        self.assertFalse(public_note('[CQ:at,qq=123]'))
        self.assertFalse(public_note('Traceback /data/secret'))

    def test_preview_matches_one_sanitized_row_and_respects_previous_disputes(self):
        entry = dict(conditions="旧条件", metric="增量", value=7, unit="点", omitted="加成", next="复核装备")
        row = dict(conditions={"单价": 5, "数量": 4}, metric="增量", value=7, unit="点")
        result = dict(execution="isolated_python", result=dict(initial=entry, cases=[row]))
        checked = initial_value(result)
        self.assertIn("单价 5，数量 4", checked)
        self.assertNotIn("旧条件", checked)
        self.assertEqual(initial_value(result, previous=[("calculate_python", result)]), checked)
        for other in (dict(row, value=1), dict(row, unit="%"), dict(row, metric="其他"),
                      dict(row, conditions={"群号": 5})):
            self.assertFalse(initial_value(dict(result, result=dict(initial=entry, cases=[other]))))
        prior = dict(result, result={"cases": [dict(row, value=1)]})
        self.assertFalse(initial_value(result, previous=[("calculate_python", prior)]))
        for extra in (dict(row, value=6), dict(row, conditions={"数量": 9})):
            self.assertFalse(initial_value(dict(result, result=dict(initial=entry, cases=[row, extra]))))
        for flags in (dict(partial_sources=[{"usable": ["甲"]}]), dict(complete=False)):
            self.assertFalse(initial_value(dict(result, **flags)))
            self.assertFalse(initial_value(dict(result, result=dict(initial=entry), **flags)))

    def test_query_and_control_boundaries(self):
        for value in ["@某某 干员","群里的 123456789","一共多少？"]:
            with self.assertRaises(ValueError):
                public_query(value)
        for value in ["换成另一个提升多少","换成别的会更强吗","把三人改成六人的收益","假设换到下一波"]:
            self.assertEqual(intent(value),"ask")
        self.assertEqual(intent("T3 原来那档不算了，改成另一档"),"edit")

    def test_progress_preferences_distinguish_a_decision_rule_from_an_opt_out(self):
        from stronghold.research import progress_choices
        for q in ("只要结果比基准高就换", "不要只发终稿", "不想只看结果，先给初算", "先算个初值"):
            self.assertEqual(progress_choices(q), (True, True), q)
        for q in ("只发终稿", "只看最后的结果", "只给我最终答案", "先给初算，改成只发最终报告"):
            self.assertEqual(progress_choices(q), (False, False), q)
        for q in ("别先发初算", "初算也不用发", "不要提前发初步结果", "不用发中间结果"):
            self.assertEqual(progress_choices(q), (False, True), q)
        self.assertEqual(progress_choices("只发终稿，还是先给个初算"), (True, False))
        self.assertEqual(progress_choices("不必再报进度"), (True, False))


class ResearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_displayed_levels_require_calculator_data_and_do_not_survive_resume(self):
        from stronghold.conversion_analysis import compare_secondary_conversion, boundary_text
        result = compare_secondary_conversion(primary_layers=400, kjerag_layers=90, victoria_layers=80)
        text = boundary_text(result)
        await self.study.announce(text, measurement=result)
        self.assertEqual(self.study.preview_layers, {"叙拉古": 400, "谢拉格": 90, "维多利亚": 80})
        restored = Research(self.run, AsyncMock(), self.confirm)
        restored.restore(self.study.snapshot(), same_version=True)
        self.assertEqual(restored.preview, text)
        self.assertFalse(restored.preview_layers)
        free = Research(self.run, AsyncMock(), self.confirm)
        await free.announce(text)
        self.assertFalse(free.preview_layers)
        battle = Research(self.run, AsyncMock(), self.confirm)
        point = dict(complete=True, bonds={"s": dict(layers=500, active=True), "v": dict(layers=99, active=True)})
        await battle.announce("初算 · 叙拉古500层，固定靶。", measurement=dict(
            _partial_verified=True, layer_names={"s": "叙拉古", "v": "维多利亚"}, plans=[dict(points=[point])]))
        self.assertEqual(battle.preview_layers, {"叙拉古": 500})

    async def test_comparison_timer_stops_with_turn_or_cancellation(self):
        from stronghold.research import while_waiting
        start = asyncio.Event()

        async def hold():
            async with while_waiting(self.study, "初算 · 条件 A"):
                start.set()
                await asyncio.Event().wait()

        with patch("stronghold.research._COMPARISON_WAIT_S", .03):
            async with while_waiting(self.study, "初算 · 条件 B"):
                pass
            task = asyncio.create_task(hold())
            await start.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.sleep(.05)
        self.study.send.assert_not_awaited()
        self.assertFalse(self.study.preview)

    async def asyncSetUp(self):
        self.run = NS(plan={}, ticket=NS(id=2,question="有几个目标"),store=Mock())
        self.run.store.get.return_value.usage={}
        self.confirm = AsyncMock(return_value=False)
        self.study = Research(self.run,AsyncMock(),self.confirm)
        self.run.research = self.study

    async def test_offer_only_missing_states_before_expansion_once(self):
        token = _CURRENT.set(self.run)
        target = {"kind":"round15_profile", "boss_ids":["a","b"]}
        retry = {"kind":"round15_profile", "boss_ids":["b"]}
        repair = dict(battle_result_id=4, retry_simulations=2, retry_target=retry)
        try:
            with patch.dict("os.environ", STRONGHOLD_CONFIRM_SIM_SECONDS="1200"):
                await asyncio.to_thread(check_scale, 3, 240, target)
                self.study.pending_repair = (3, target, repair)
                with self.assertRaisesRegex(ValueError, "补测 2 场"):
                    await asyncio.to_thread(check_scale, 3, 240, target)
                self.confirm.assert_not_awaited()
                self.assertEqual(self.study.samples, 3)
                await asyncio.to_thread(check_scale, 2, 240, retry)
                self.assertEqual(self.study.samples, 5)
                with self.assertRaisesRegex(ValueError, "未授权"):
                    await asyncio.to_thread(check_scale, 3, 240, target)
                self.confirm.assert_awaited_once()
        finally:
            _CURRENT.reset(token)

    async def test_decline_does_not_retry_or_lose_completed_count(self):
        token = _CURRENT.set(self.run)
        try:
            with patch.dict("os.environ",STRONGHOLD_CONFIRM_SIM_SECONDS="240"):
                await asyncio.to_thread(check_scale,1)
                for _ in range(2):
                    with self.assertRaisesRegex(ValueError,"未授权"):
                        await asyncio.to_thread(check_scale,2)
                self.confirm.assert_awaited_once()
                self.assertEqual(self.study.samples,1)
                self.assertTrue(self.run.plan["research"]["declined"])
        finally:
            _CURRENT.reset(token)

    async def test_review_uses_same_provider_only_once_and_has_no_tools(self):
        provider=NS(request=AsyncMock(return_value=NS(text="核对样本")))
        wait=NS(run=lambda job: job())
        args=json.dumps(dict(action="review",depth="深入研究",text="审阅计数"))
        for _ in range(2):
            await self.study.note(args,provider,wait,[("counter",dict(total=3))])
        provider.request.assert_awaited_once()
        self.assertFalse(provider.request.await_args.args[2])
        self.assertFalse(self.study.approved)
