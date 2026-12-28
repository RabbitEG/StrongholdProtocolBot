import unittest

from stronghold.operator_aliases import OperatorAliases
from stronghold.roster_identity import match


class Store:
    def roster(self):
        return [
            {"names": ["复奏"], "tier": 2, "covenants": ["莱塔尼亚", "叙拉古", "奇迹"]},
            {"names": ["波登可"], "tier": 2, "covenants": ["迅捷", "聚合"]},
            {"names": ["真理"], "tier": 2, "covenants": ["乌萨斯", "奥术"]},
            {"names": ["塔露拉"], "tier": 6, "covenants": ["乌萨斯", "奥术", "协防干员"]},
        ]


class RosterIdentityTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.aliases = OperatorAliases(["复奏", "波登可", "真理", "塔露拉"], covenant_aliases={
            "莱塔尼亚叙拉古": ("复奏",), "迅捷聚合": ("波登可",),
            "奥术乌萨斯": ("真理", "塔露拉")})

    def test_two_short_names_and_intersections(self):
        for q in ("莱叙是谁", "请问叙莱是谁？", "莱塔尼亚和叙拉古是谁", "莱塔尼亚叙有哪些干员"):
            with self.subTest(q=q):
                self.assertEqual(match(q, self.aliases, self.store).names, ("复奏",))
        self.assertEqual(match("奥术乌萨斯是谁", self.aliases, self.store).names, ("真理", "塔露拉"))
        self.assertEqual(match("炎莱是谁", self.aliases, self.store).names, ())
        self.assertEqual(match("迅捷和聚合有谁", self.aliases, self.store).names, ("波登可",))

    def test_explicit_operator_tier(self):
        self.assertEqual(match("三阶迅捷聚合是谁", self.aliases, self.store).names, ())
        self.assertEqual(match("二阶迅捷聚合是谁", self.aliases, self.store).names, ("波登可",))
        self.assertEqual(match("哪些六阶干员同时拥有乌萨斯和奥术", self.aliases, self.store).names, ("塔露拉",))
        self.assertIsNone(match("三本迅捷聚合是谁", self.aliases, self.store))

    def test_other_intents_remain_with_model(self):
        for q in ("迅捷聚合是谁，打领袖伤害多少？", "凑迅捷聚合是谁", "莱叙叙是谁", "迅捷是谁", "本体迅捷聚合是谁", "莱叙有多高伤害", "莱叙策略是谁"):
            with self.subTest(q=q):
                self.assertIsNone(match(q, self.aliases, self.store))

    def test_overrides_and_missing_roster(self):
        aliases = OperatorAliases(["复奏"], overrides={"莱叙": "别的干员"})
        self.assertIsNone(match("莱叙是谁", aliases, self.store))
        self.assertIsNone(match("莱叙是谁", self.aliases, type("Empty", (), {"roster": lambda self: []})()))


if __name__ == "__main__":
    unittest.main()
