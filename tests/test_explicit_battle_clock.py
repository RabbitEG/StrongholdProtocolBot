import unittest

from stronghold.battle_inputs import BattleInputs
from stronghold.battle_clock import clock_for


def result(args, rank="BOSS"):
    clock = clock_for({"target": {"kind": "fixed"}, **args})
    return {
        "target_kind": "fixed",
        "targets": {"fixed": {"rank": rank, "stats": {"def": 1000, "res": 30}}},
        "clock": clock,
        "window_s": clock["battle_s"],
        "seeds": [42],
        "plans": [],
    }


class ExplicitBattleClock(unittest.TestCase):
    def test_round_and_fixed_target_rank_are_independent(self):
        for q, args, rank in (
            ("普通回合，领袖固定靶，打100战斗秒", {"boss_round": False, "time_s": 100}, "BOSS"),
            ("非Boss轮，领袖固定靶，打100战斗秒", {"boss_round": False, "time_s": 100}, "BOSS"),
            ("领袖轮，普通固定靶，打100战斗秒", {"boss_round": True, "time_s": 100}, "NORMAL"),
        ):
            with self.subTest(q=q):
                parsed = BattleInputs.parse(q)
                self.assertEqual(parsed.boss_round, args["boss_round"])
                self.assertFalse(parsed.gap(result(args, rank)))
                wrong = result({**args, "boss_round": not args["boss_round"]}, rank)
                self.assertTrue(parsed.gap(wrong))
                wrong = result(args, "NORMAL" if rank == "BOSS" else "BOSS")
                self.assertIn("靶子等级", parsed.gap(wrong))

    def test_target_rank_does_not_silently_select_a_round(self):
        for q, rank in [("普通固定靶", "NORMAL"), ("领袖固定靶", "BOSS")]:
            parsed = BattleInputs.parse(q)
            self.assertIsNone(parsed.boss_round)
            self.assertFalse(parsed.gap(result({"boss_round": False, "time_s": 100}, rank)))
            self.assertFalse(parsed.gap(result({"boss_round": True, "time_s": 100}, rank)))

    def test_overtime_life_uses_same_timeline_for_damage_and_timing(self):
        for action in ("算累计伤害", "算S3首次启动和持续覆盖"):
            q = f"领袖轮，固定靶，加时生命40点，{action}"
            parsed = BattleInputs.parse(q)
            self.assertEqual(parsed.remaining_lp, 40)
            for args in (
                {"boss_round": True, "remaining_lp": 40},
                {"boss_round": True, "time_s": 240},
                {"boss_round": True, "real_time_s": 160},
            ):
                with self.subTest(args=args, action=action):
                    self.assertFalse(parsed.gap(result(args)))
            self.assertIn("加时生命", parsed.gap(result({"boss_round": True, "time_s": 160})))
            self.assertIn("领袖轮", parsed.gap(result({"boss_round": False, "time_s": 240})))

    def test_followup_switches_round_and_window_without_stale_constraints(self):
        prev = "领袖轮，固定靶，加时生命40点，算伤害"
        parsed = BattleInputs.parse("改成普通轮，打100战斗秒", previous_question=prev, followup=True)
        self.assertFalse(parsed.boss_round)
        self.assertIsNone(parsed.remaining_lp)
        self.assertFalse(parsed.gap(result({"boss_round": False, "time_s": 100})))
        parsed = BattleInputs.parse(
            "普通轮改成领袖轮", previous_question="普通轮，固定靶打100战斗秒", followup=True
        )
        self.assertTrue(parsed.boss_round)
        self.assertFalse(parsed.gap(result({"boss_round": True, "time_s": 100})))
        parsed = BattleInputs.parse("加时生命改成50点", previous_question=prev, followup=True)
        self.assertEqual(parsed.remaining_lp, 50)
        self.assertFalse(parsed.gap(result({"boss_round": True, "remaining_lp": 50})))
        parsed = BattleInputs.parse("换成加时生命40点", previous_question="普通轮固定靶", followup=True)
        self.assertTrue(parsed.boss_round)
        self.assertEqual(parsed.remaining_lp, 40)
        self.assertFalse(parsed.gap(result({"boss_round": True, "remaining_lp": 40})))
        parsed = BattleInputs.parse("取消加时，打100战斗秒", previous_question=prev, followup=True)
        self.assertIsNone(parsed.remaining_lp)

    def test_ambiguous_or_enemy_life_is_not_a_requirement(self):
        for q in (
            "普通轮还是领袖轮，固定靶伤害比较",
            "普通或领袖回合分别计算",
            "固定靶目标剩余生命40点",
            "领袖剩余生命40点，受到攻击后加时",
            "加时生命40/60点分别比较",
            "加时生命40点或60点分别比较",
            "加时生命40，60分别计算",
        ):
            with self.subTest(q=q):
                parsed = BattleInputs.parse(q)
                if "还是" in q or "普通或领袖" in q:
                    self.assertIsNone(parsed.boss_round)
                self.assertIsNone(parsed.remaining_lp)
        parsed = BattleInputs.parse("分别比较普通轮和领袖轮", previous_question="普通轮固定靶", followup=True)
        self.assertIsNone(parsed.boss_round)

    def test_inconsistent_clock_metadata_is_not_accepted(self):
        parsed = BattleInputs.parse("领袖轮，固定靶，加时生命40点")
        for key, bad in [("fps", 30), ("speed", 2), ("battle_s", 160), ("real_s", 100), ("remaining_lp", 41)]:
            r = result({"boss_round": True, "remaining_lp": 40})
            r["clock"][key] = bad
            self.assertTrue(parsed.gap(r), key)

    def test_overtime_with_an_explicit_prefix(self):
        q = "领袖轮，固定靶，加时生命40点，只算前100战斗秒的伤害。"
        parsed = BattleInputs.parse(q)
        self.assertEqual(parsed.remaining_lp, 40)
        self.assertEqual(parsed.time, (100, False))
        self.assertFalse(parsed.gap(result({"boss_round": True, "time_s": 100})))
        bad = BattleInputs.parse("领袖轮，固定靶，加时生命40点，只算前300战斗秒的伤害。")
        self.assertTrue(bad.gap(result({"boss_round": True, "time_s": 300})))
        follow = BattleInputs.parse(
            "改看前100战斗秒", previous_question="领袖轮固定靶，加时生命40点", followup=True
        )
        self.assertEqual(follow.remaining_lp, 40)
        self.assertFalse(follow.gap(result({"boss_round": True, "time_s": 100})))


if __name__ == "__main__":
    unittest.main()
