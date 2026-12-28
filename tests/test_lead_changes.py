import copy
import json
import unittest

from stronghold.lead_changes import lead_changes, point_evidence, repeated_samples


def sample():
    times = [0, 10, 20, 30, 40, 50]
    plans = []
    for label, vals in (
        ("无模组", [0, 2, 3, 6, 8, 10]),
        ("Y模组《某书》", [0, 5, 12, 16, 20, 22]),
        ("Δ模组《某笔》", [0, 4, 9, 18, 19, 24]),
    ):
        fight = {
            "target": "fixed",
            "warnings": [],
            "seed_values": [vals[-1]],
            "timeline": [{"t": t, "leader_damage": v} for t, v in zip(times, vals)],
        }
        point = {"complete": True, "fights": [fight], "target_values": {"fixed": {"timeline": vals}}}
        plans.append(
            {
                "label": label,
                "focus": ["main"],
                "points": [point],
                "effective_output_s": 50,
                "warmup_s": None,
                "output_windows_s": None,
            }
        )
    return {
        "_partial_verified": True,
        "complete": True,
        "warnings": [],
        "metric": "leader_damage",
        "window_s": 50,
        "model": "L1",
        "seeds": [42],
        "sweep": None,
        "targets": {"fixed": {"name": "固定目标"}},
        "plans": plans,
    }


class LeadChangesTest(unittest.TestCase):
    def test_different_seeds_only_identify_an_unambiguous_measured_pair(self):
        dense = sample()
        dense["plans"].pop(0)
        dense["battle_result_id"] = 7
        for plan, name in zip(dense["plans"], ("甲", "乙")):
            plan["label"] = name
        sparse = copy.deepcopy(dense)
        sparse.update(battle_result_id=3, seeds=[77])
        for plan in sparse["plans"]:
            p = plan["points"][0]
            p["fights"][0]["timeline"].pop(3)
            p["target_values"]["fixed"]["timeline"].pop(3)
        claim = "实测显示，30秒时甲更高。"
        for runs in ([sparse, dense], [dense, sparse]):
            checks = point_evidence(runs)
            issue = checks.point_conflict(claim)
            self.assertIn("第 7 次实验", issue)
            self.assertIn("种子 42", issue)
            self.assertNotIn("77", issue)
            self.assertIn("多 2.000 点", issue)
            self.assertIn("2 次实验数值一致", checks.point_conflict("实测，40秒时乙更高。"))
            self.assertFalse(checks.point_conflict("实测，30秒时乙更高。"))
            self.assertIn("都没有记录", checks.point_conflict("实测，33秒时甲更高。"))
            self.assertFalse(checks.point_conflict("假设33秒时甲更高。"))
        other = copy.deepcopy(dense)
        other.update(battle_result_id=5, seeds=[51])
        p = other["plans"][0]["points"][0]
        p["fights"][0]["timeline"][3]["leader_damage"] = 19
        p["target_values"]["fixed"]["timeline"][3] = 19
        self.assertFalse(point_evidence([dense, other]).point_conflict(claim))
        other["targets"]["fixed"]["stats"] = {"def": 900}
        self.assertIsNone(point_evidence([dense, other]))

    def test_resampling_requires_identical_setup_and_consistent_values(self):
        full = sample()
        full["plans"].pop(0)
        for plan, name in zip(full["plans"], ("甲", "乙")):
            plan.update(label=name, roster=[{"uid": "main", "skill": 2}], layers={"A": 40})
        def selected(indices, number):
            data = copy.deepcopy(full)
            data["battle_result_id"] = number
            data["times"] = [10 * i for i in indices]
            for plan in data["plans"]:
                p = plan["points"][0]
                for item in (p["fights"][0], p["target_values"]["fixed"]):
                    item["timeline"] = [item["timeline"][i] for i in indices]
            return data
        first, second = selected([0, 1, 4, 5], 1), selected([0, 2, 3, 5], 2)
        for pair in ([first, second], [second, first]):
            points = repeated_samples(pair)
            self.assertEqual(points, lead_changes([full]))
            self.assertIn("乙」多 2.000 点", points.point_conflict("实测，30秒时甲更高。"))
            self.assertFalse(points.point_conflict("实测，30秒时乙更高。"))
            self.assertIn("30 和 40", points.point_conflict("实测，35秒时乙更高。"))
        for change in (lambda r: r.update(seeds=[1]),
                       lambda r: r.update(_partial_verified=False),
                       lambda r: r["targets"]["fixed"].update(res=55),
                       lambda r: r["plans"][0]["roster"][0].update(skill=3),
                       lambda r: r["plans"][1]["layers"].update(A=50)):
            other = copy.deepcopy(second)
            change(other)
            self.assertIsNone(repeated_samples([first, other]))
        for t, value in ((1, 6), (3, 21)):
            # A shared sample disagrees, or the merged monotone curve would decrease.
            other = copy.deepcopy(full if t == 1 else second)
            point = other["plans"][0]["points"][0]
            i = 1 if t == 1 else 2
            point["fights"][0]["timeline"][i]["leader_damage"] = value
            point["target_values"]["fixed"]["timeline"][i] = value
            self.assertIsNone(repeated_samples([first, other]))

    def test_measurement_at_an_unsampled_instant_is_missing_not_reversed(self):
        r = sample()
        r["plans"].pop(0)
        for plan, label in zip(r["plans"], ("甲", "乙")):
            plan["label"] = label
        item = lead_changes([r])
        for claim in ("实测结果显示，35秒时乙更高。", "按本次仿真，35秒时甲领先。",
                      "实测，30秒时乙更高，35秒时甲的总伤高于乙。"):
            warning = item.point_conflict(claim)
            self.assertIn("35 战斗秒没有采样", warning)
            self.assertIn("30 和 40", warning)
            self.assertNotIn("相反", warning)
        self.assertIn("只测到 50", item.point_conflict("本次模拟，62.5秒时甲更高。"))
        for text in ("按相邻点估算，35秒时甲领先。", "35秒时甲领先。", "实测显示，35现实秒时甲领先。",
                     "假设35秒时甲领先。", "实测显示，30秒时乙领先。", "实测显示，35秒时甲可能更高。"):
            self.assertFalse(item.point_conflict(text), text)

    def test_endpoint_only_checks_the_recorded_total_and_never_claims_a_cadence(self):
        r = sample()
        r["plans"].pop()
        r["times"] = [0, 50]
        for plan, label in zip(r["plans"], ("重击", "连击")):
            plan["label"] = label
            p = plan["points"][0]
            f = p["fights"][0]
            f["timeline"] = [f["timeline"][0], f["timeline"][-1]]
            target = p["target_values"]["fixed"]
            p["value"] = target["value"] = target["timeline"][-1]
            target["timeline"] = [0, p["value"]]
        self.assertIsNone(lead_changes([r]))
        item = lead_changes([r], include_stable=True)
        self.assertFalse(item.changes)
        self.assertIsNone(item.sample_interval)
        self.assertIn("无法判断中途", item.summary)
        self.assertFalse(item.conflict("按60秒采样，末尾截在50秒。"))
        self.assertIn("「连击」多 12.000 点", item.point_conflict("实测显示，50秒时重击更高。"))
        self.assertFalse(item.point_conflict("50秒时连击更高。"))
        self.assertFalse(item.point_conflict("20秒时重击更高。"))
        for change in (lambda p: p.update(value=30),
                       lambda p: p["target_values"]["fixed"].pop("value"),
                       lambda p: p["fights"][0]["timeline"].pop()):
            invalid = copy.deepcopy(r)
            change(invalid["plans"][0]["points"][0])
            self.assertIsNone(lead_changes([invalid], include_stable=True))

    def test_measured_comparatives_and_adjacent_samples_do_not_reverse_the_winner(self):
        r = sample()
        r["plans"] = r["plans"][1:]
        for plan, label in zip(r["plans"], ("先开技", "晚开技")):
            plan["label"] = label
        item = lead_changes([r])
        for claim in ("本次实测结果显示，30秒时先开技累计伤害更高。",
                      "按这次模拟，30战斗秒时，先开技比晚开技的累计伤害高。",
                      "30秒时，晚开技的总伤低于先开技。",
                      "根据仿真数据，40秒时「先开技」领先，30秒时「晚开技」比「先开技」低。"):
            with self.subTest(claim=claim):
                conflict = item.point_conflict(claim)
                self.assertIn("30 战斗秒", conflict)
                self.assertIn("「晚开技」多 2.000 点", conflict)
                self.assertNotIn("40 战斗秒", conflict)
        for claim in ("按本次模拟，30战斗秒时，先开技比晚开技的总伤低。",
                      "实测，30秒时晚开技领先，40秒时先开技累计伤害高于晚开技。",
                      "法抗换成40，30秒时先开技更高。",
                      "30秒时先开技高于先开技。", "30秒时先开技高于第三种方案。",
                      "30秒时先开技比晚开技的攻速更高。", "如果改成另一种靶，30秒时先开技领先。",
                      "按本次实测，30秒时先开技更高？", "按本次模拟，30秒时先开技并非更高。",
                      "按插值估算，31秒时先开技更高。", "30秒时晚开技领先，换成精锐后，40秒时晚开技领先。"):
            self.assertFalse(item.point_conflict(claim), claim)
        missing = item.point_conflict("实测结果显示，31秒时先开技更高。")
        self.assertIn("31 战斗秒没有采样", missing)
        self.assertNotIn("相反", missing)

    def test_point_checks_only_explicit_winners_at_known_instants(self):
        r = sample()
        r["plans"] = r["plans"][1:]
        for p, name in zip(r["plans"], ["冰", "弩"]):
            p["label"] = name
        item = lead_changes([r])
        bad = json.dumps({"conclusion":"30 秒时，冰累计伤害更高。",
                          "blocks":[{"note":"打到40战斗秒，弩总伤更高。"}]}, ensure_ascii=False)
        notice = item.point_conflict(bad)
        self.assertIn("30 战斗秒", notice)
        self.assertIn("「弩」多 2.000 点", notice)
        self.assertIn("「冰」多 1.000 点", notice)
        for claim in ("30秒时弩领先。", "40秒时冰累计伤害更高。", "35秒时冰领先。",
                      "30现实秒时冰领先。", "30秒时冰领先？", "30秒时冰领先，写反了。",
                      "30到40秒时冰领先。", "30秒时冰技能期伤害更高。", "如果30秒时冰领先。"):
            self.assertFalse(item.point_conflict(claim), claim)
        self.assertFalse(item.point_conflict("30秒时冰领先。", explicit_clock=True))
        self.assertTrue(item.point_conflict("30战斗秒时冰领先。", explicit_clock=True))
        r["times"] = [0, 10, 20, 31, 40, 50]
        self.assertIsNone(lead_changes([r]))

    def test_wrong_winner_on_stable_curves_only_when_both_series_are_measured(self):
        r = sample()
        r["plans"].pop()
        self.assertIsNone(lead_changes([r]))
        item = lead_changes([r], include_stable=True)
        self.assertFalse(item.changes)
        self.assertIn("20 战斗秒", item.point_conflict("20秒时无模组领先。"))
        self.assertFalse(item.point_conflict("0秒时无模组领先。"))
        self.assertFalse(lead_changes([sample()]).point_conflict("30秒时无模组领先。"))

    def test_three_sampled_lead_reversals(self):
        item = lead_changes([sample()])
        self.assertIsNotNone(item)
        self.assertEqual(
            [(a, b, c, d) for a, b, c, d in item.changes], [(20, 1, 30, 2), (30, 2, 40, 1), (40, 1, 50, 2)]
        )
        self.assertIn("20 秒采样", item.summary)
        self.assertIn("不能据此确定精确时刻", item.summary)
        for text in (
            "三条线在50秒内始终是Δ最高、Y其次、无模组最低；全程无交点。",
            "整个战斗全程无交点。",
            "全程Δ最高。",
            '{"conclusion":"整个战斗Y和Δ一直没有交点"}',
        ):
            with self.subTest(text=text):
                self.assertTrue(item.conflict(text))
        for text in (
            "前20秒Y最高。",
            "40秒时Y最高。",
            "Y始终领先无模组。",
            "全程Y与无模组没有交点。",
            "如果全程无交点会怎么样？",
            "另一张图全程无交点。",
            "没有观察40到50秒的交点。",
            "整个战斗有交点。",
        ):
            with self.subTest(text=text):
                self.assertFalse(item.conflict(text))

    def test_sampling_interval_is_not_a_sampled_instant(self):
        r = sample()
        r["window_s"] = 5
        for plan in r["plans"]:
            plan["effective_output_s"] = 5
            for index, row in enumerate(plan["points"][0]["fights"][0]["timeline"]):
                row["t"] = index
        item = lead_changes([r])
        self.assertEqual(item.sample_interval, 1)
        self.assertIn("采样间隔 1 战斗秒", item.summary)
        for text in (
            "整场领先在3、4、44、45、80、81、104、105秒的3秒采样点交替出现。",
            "采样间隔为3秒。",
            "采样步长：3战斗秒。",
            "每隔3秒采样。",
            "相邻采样点相隔3秒。",
            "按3秒采样。",
        ):
            with self.subTest(text=text):
                self.assertIn("采样间隔为 1", item.conflict(text))
        for text in (
            "第3秒采样值是12。",
            "在3秒采样点出现反转。",
            "3秒时的采样点领先。",
            "3秒和4秒采样值不同。",
            "采样间隔为1秒。",
            "不是按3秒采样。",
            "没有按3秒采样。",
            "如果按3秒采样，可能会漏掉反转。",
            "另一组采样间隔为3秒。",
        ):
            with self.subTest(text=text):
                self.assertFalse(item.conflict(text))
        irregular = sample()
        irregular["window_s"] = 6
        for plan in irregular["plans"]:
            plan["effective_output_s"] = 6
            for time, row in zip((0, 1, 2, 4, 5, 6), plan["points"][0]["fights"][0]["timeline"]):
                row["t"] = time
        item = lead_changes([irregular])
        self.assertIsNone(item.sample_interval)
        self.assertIn("采样间隔不等", item.summary)
        self.assertFalse(item.conflict("采样间隔为3秒。"))

    def test_unverified_multitarget_and_mixed_scenarios(self):
        for mutate in (
            lambda x: x.update(_partial_verified=False),
            lambda x: x.update(warnings=["bad"]),
            lambda x: x["targets"].update(other={"name": "其他敌人"}),
            lambda x: x.update(sweep={"points": [0, 1]}),
            lambda x: x["plans"][0]["points"].append(copy.deepcopy(x["plans"][0]["points"][0])),
            lambda x: x["plans"][0].update(effective_output_s=40),
            lambda x: x["plans"][0]["points"][0].update(x=400),
            lambda x: x["plans"][0]["points"][0]["fights"][0]["timeline"][2].update(t=21),
            lambda x: x["plans"][0]["points"][0]["fights"][0].update(warnings=["bad"]),
        ):
            r = sample()
            mutate(r)
            self.assertIsNone(lead_changes([r]))
        self.assertIsNone(lead_changes([sample(), sample()]))

    def test_no_reversal_or_non_cumulative_curve(self):
        r = sample()
        r["plans"][2]["points"][0]["fights"][0]["timeline"][3]["leader_damage"] = 3
        self.assertIsNone(lead_changes([r]))
        r = sample()
        p = r["plans"][2]["points"][0]
        p["fights"][0]["timeline"][2]["leader_damage"] = 15
        p["target_values"]["fixed"]["timeline"][2] = 15
        # A reverse exists later, thus an actual reversal remains reportable.
        self.assertIsNotNone(lead_changes([r]))
