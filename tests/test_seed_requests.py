"""Explicit seed requests must preserve the sample underlying the reported mean."""
import unittest
from stronghold.battle_inputs import BattleInputs


class SeedRequestTests(unittest.TestCase):
    def test_exact_named_sample_rejects_additional_seeds(self):
        request = BattleInputs.parse("L1，种子42和43，按两种子均值。")
        self.assertFalse(request.gap({"seeds":[43,42]}))
        self.assertTrue(request.gap({"seeds":[42,43,44]}))
        self.assertTrue(request.gap({"seeds":[42]}))

    def test_at_least_requires_only_named_values(self):
        request = BattleInputs.parse("种子至少包含42和43")
        self.assertFalse(request.gap({"seeds":[41,42,43,44]}))
        self.assertTrue(request.gap({"seeds":[42,44]}))

    def test_starting_seed_must_be_first_not_only_included(self):
        for text in ("从种子42开始", "种子42起连续模拟", "起始种子42", "首个种子42"):
            request = BattleInputs.parse(text)
            self.assertFalse(request.gap({"seeds":[42,43,44]}),text)
            self.assertTrue(request.gap({"seeds":[41,42,43]}),text)
        self.assertTrue(BattleInputs.parse("种子42起连续模拟").gap({"seeds":[42,44]}))

    def test_explicit_order_and_duplicate_seeds(self):
        req = BattleInputs.parse("按顺序使用种子42、43")
        self.assertFalse(req.gap({"seeds":[42,43]}))
        self.assertTrue(req.gap({"seeds":[43,42]}))
        self.assertTrue(req.gap({"seeds":[42,43,43]}))
        self.assertTrue(BattleInputs.parse("种子42、42").gap({"seeds":[42]}))

    def test_count_only_does_not_pin_seed(self):
        for text in ("至少2个种子", "至少两个种子", "使用2个种子", "至少2个不同随机种子"):
            self.assertFalse(BattleInputs.parse(text).gap({"seeds":[51,52]}),text)
            self.assertTrue(BattleInputs.parse(text).gap({"seeds":[51]}),text)
        self.assertFalse(BattleInputs.parse("至少2个种子").gap({"seeds":[51,52,53]}))
        self.assertTrue(BattleInputs.parse("使用2个种子").gap({"seeds":[51,52,53]}))

    def test_seed_followup_overrides_mode_and_inherits_others(self):
        first = "60战斗秒，种子42、43"
        changed = BattleInputs.parse("其他不变，从种子51开始", previous_question=first, followup=True)
        self.assertTrue(changed.gap({"window_s":60,"seeds":[50,51]}))
        self.assertFalse(changed.gap({"window_s":60,"seeds":[51,52,53]}))
        inherited = BattleInputs.parse("其他不变", previous_question="从种子42开始", followup=True)
        self.assertTrue(inherited.gap({"seeds":[41,42]}))
        reset = BattleInputs.parse("其他不变，测试不同种子", previous_question=first, followup=True)
        self.assertFalse(reset.gap({"window_s":60,"seeds":[51,52]}))
        inherited_count = BattleInputs.parse("其余不变，种子改成51",
                                              previous_question="种子42，重复模拟100次", followup=True)
        self.assertFalse(inherited_count.gap({"seeds":list(range(51,151))}))
        self.assertTrue(inherited_count.gap({"seeds":[51,52]}))

    def test_specified_first_seed_with_explicit_trials(self):
        req = BattleInputs.parse("种子42，重复模拟100次")
        self.assertFalse(req.gap({"seeds":list(range(42,142))}))
        self.assertTrue(req.gap({"seeds":list(range(41,141))}))
        self.assertTrue(req.gap({"seeds":[42,43]}))


if __name__ == "__main__":
    unittest.main()
