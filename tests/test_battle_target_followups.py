import unittest

from stronghold.battle_inputs import BattleInputs
from tests.test_explicit_battle_clock import result


class TargetFollowupTests(unittest.TestCase):
    def test_multiturn_rank_stats_time_seed_preserve_round(self):
        chain = ["普通轮，普通固定靶，防御1000法抗30，打100战斗秒，种子42。"]
        checks = [
            ("靶子改成领袖级", "BOSS", 1000, 30, (100, False), (42,)),
            ("只改防御1500", "BOSS", 1500, 30, (100, False), (42,)),
            ("法抗改50", "BOSS", 1500, 50, (100, False), (42,)),
            ("时间换成120秒", "BOSS", 1500, 50, (120, False), (42,)),
            ("种子改43", "BOSS", 1500, 50, (120, False), (43,)),
            ("靶子换回普通级", "NORMAL", 1500, 50, (120, False), (43,)),
        ]
        for question, rank, defense, resistance, time, seeds in checks:
            with self.subTest(question=question):
                p = BattleInputs.parse(question, previous_questions=tuple(chain), followup=True)
                self.assertTrue(p.fixed)
                self.assertFalse(p.boss_round)
                self.assertEqual(
                    (p.rank, p.defense, p.resistance, p.time, p.seeds),
                    (rank, defense, resistance, time, seeds),
                )
                r = result({"boss_round": False, "time_s": time[0]}, rank)
                r["targets"]["fixed"]["stats"].update(
                    defense_unused=0, defense=defense, **{"def": defense, "res": resistance}
                )
                r["seeds"] = list(seeds)
                self.assertFalse(p.gap(r))
                chain.append(question)

    def test_target_rank_does_not_override_boss_round_or_overtime(self):
        original = "领袖轮，普通固定靶，防御1000法抗30，加时生命40点，种子42。"
        for q in ("固定靶改成领袖级", "只改靶子等级为领袖", "改成领袖级固定靶"):
            with self.subTest(q=q):
                p = BattleInputs.parse(q, previous_question=original, followup=True)
                self.assertEqual((p.fixed, p.rank, p.boss_round, p.remaining_lp), (True, "BOSS", True, 40))
                r = result({"boss_round": True, "remaining_lp": 40}, "BOSS")
                self.assertFalse(p.gap(r))

    def test_clear_or_compare_target_ranks_without_forcing_the_old_rank(self):
        original = "普通轮，领袖固定靶，防御1000，打100战斗秒。"
        for q in (
            "取消靶子等级限制",
            "固定靶等级不限",
            "靶子改为普通和领袖级分别测",
            "比较普通固定靶和领袖固定靶",
        ):
            with self.subTest(q=q):
                p = BattleInputs.parse(q, previous_question=original, followup=True)
                self.assertTrue(p.fixed)
                self.assertIsNone(p.rank)
                self.assertFalse(p.boss_round)
                for rank in ("NORMAL", "BOSS"):
                    self.assertFalse(p.gap(result({"boss_round": False, "time_s": 100}, rank)))

    def test_negated_old_target_does_not_conflict_with_new_target_rank(self):
        original = "普通轮，普通固定靶，防御1000，打100战斗秒。"
        p = BattleInputs.parse("不用普通固定靶，换成领袖固定靶", previous_question=original, followup=True)
        self.assertEqual((p.fixed, p.rank, p.boss_round), (True, "BOSS", False))

    def test_keep_and_cancel_overtime_explicitly(self):
        original = "领袖轮固定靶，加时生命40点，防御1000。"
        for q in ("加时生命不变，防御改1500", "不改加时生命，防御改1500"):
            with self.subTest(q=q):
                p = BattleInputs.parse(q, previous_question=original, followup=True)
                self.assertEqual((p.remaining_lp, p.defense, p.boss_round), (40, 1500, True))
        p = BattleInputs.parse("取消加时生命，防御改1500", previous_question=original, followup=True)
        self.assertIsNone(p.remaining_lp)
        self.assertEqual((p.defense, p.boss_round), (1500, True))

    def test_switch_to_actual_boss_clears_target_specific_stats(self):
        original = "普通轮，普通固定靶，防御1000法抗30，打100战斗秒，种子42。"
        p = BattleInputs.parse("目标改打胄", previous_question=original, followup=True)
        self.assertFalse(p.fixed)
        self.assertIsNone(p.defense)
        self.assertIsNone(p.resistance)
        self.assertIsNone(p.rank)
        self.assertEqual((p.time, p.seeds), ((100, False), (42,)))

    def test_different_target_stats_clear_only_the_requested_axis(self):
        original = "普通轮，普通固定靶，防御1000法抗30，打100战斗秒，种子42。"
        p = BattleInputs.parse("不限定防御，其他不变", previous_question=original, followup=True)
        self.assertIsNone(p.defense)
        self.assertEqual((p.fixed, p.rank, p.resistance, p.boss_round), (True, "NORMAL", 30, False))


if __name__ == "__main__":
    unittest.main()
