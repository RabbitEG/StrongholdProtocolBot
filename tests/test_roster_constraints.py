"""Explicit all-team constraints must hold for every measured condition."""
import copy
import unittest

from stronghold.roster_constraints import roster_gap


def result():
    return {"complete": True, "lock_layers": True, "layer_names": {
            "siracusaShip": "叙拉古", "arcaneShip": "奥术", "victoriaShip": "维多利亚"},
        "sweep": {"id": "arcaneShip", "name": "奥术", "points": [0, 125]},
        "plans": [{"label": "A", "layers": {"siracusaShip": 400}, "roster": [
            {"name": "甲", "uid": "a", "potential": 6, "cultivate": 3, "items": []},
            {"name": "乙", "uid": "b", "potential": 6, "cultivate": 3, "items": []}],
            "points": [
                {"x": n, "bonds": {"siracusaShip": {"layers": 400},
                                    "arcaneShip": {"layers": n},
                                    "victoriaShip": {"layers": 0}},
                 "fights": [{"panels_first_seed": {"a": {"elite": True}, "b": {"elite": True}}}]}
                for n in (0,125)]}]}


class RosterConstraintsTest(unittest.TestCase):
    def test_explicit_team_conditions_and_other_layers(self):
        q = "六叙400层，三奥术分别试0、125层，全精锐满潜满练无装备，其余层数锁0。"
        baseline = result()
        self.assertFalse(roster_gap(q, baseline))
        for name, mutate in {
            "elite": lambda r: r["plans"][0]["points"][1]["fights"][0]["panels_first_seed"]["b"].update(elite=False),
            "potential": lambda r: r["plans"][0]["roster"][1].update(potential=1),
            "cultivate": lambda r: r["plans"][0]["roster"][1].update(cultivate=1),
            "gear": lambda r: r["plans"][0]["roster"][1].update(items=["测试装备"]),
            "other_layers": lambda r: r["plans"][0]["points"][1]["bonds"]["victoriaShip"].update(layers=50),
            "other_unowned_layers": lambda r: r["plans"][0]["layers"].update(victoriaShip=50),
            "lock": lambda r: r.update(lock_layers=False),
        }.items():
            with self.subTest(name=name):
                damaged = copy.deepcopy(baseline)
                mutate(damaged)
                self.assertTrue(roster_gap(q, damaged), name)

    def test_incomplete_elite_evidence_cannot_pass_as_verified(self):
        q = "全员精锐，求伤害"
        r = result()
        del r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["a"]["elite"]
        self.assertTrue(roster_gap(q, r))

    def test_local_or_alternative_conditions_are_not_team_requirements(self):
        r = result()
        r["plans"][0]["roster"][0]["potential"] = 1
        r["plans"][0]["roster"][1]["items"] = ["装备"]
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["b"]["elite"] = False
        for q in ("甲满潜，乙普通，比较两人的伤害。",
                  "甲精锐还是普通更好，其他人自行选择。",
                  "所有人满练，甲不带装备，乙按指定装备。",
                  "全队满练，满潜有多少收益？",
                  "全部干员不带其他装备，将两件狙击镜分配给两人。",
                  "不要求所有人满潜，不需要全员精锐。"):
            with self.subTest(q=q):
                self.assertFalse(roster_gap(q, r), q)
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["b"]["elite"] = True
        self.assertFalse(roster_gap("全队精锐，分别比较全员满潜和一潜。", r))

    def test_full_team_cultivation_does_not_mean_potential(self):
        r = result()
        r["plans"][0]["roster"][0]["potential"] = 1
        self.assertFalse(roster_gap("全员满练，比较伤害", r))
        self.assertTrue(roster_gap("全员满潜，比较伤害", r))

    def test_abbreviated_secondary_and_negated_requirements(self):
        r = result()
        r["plans"][0]["roster"][0]["potential"] = 1
        r["plans"][0]["points"][0]["fights"][0]["panels_first_seed"]["a"]["elite"] = False
        q = "六叙400层，三奥0到125层，其余层数锁0，全员不要求精锐或满潜。"
        self.assertFalse(roster_gap(q, r))
        self.assertFalse(roster_gap("六叙400层，两奥125层，其他层数为0，全队未满潜。",r))
        self.assertTrue(roster_gap("六叙400层，其他层数为0。", r))


if __name__ == "__main__":
    unittest.main()
