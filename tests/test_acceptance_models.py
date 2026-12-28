"""Acceptance names must match the actual experiment model and conditions."""
import unittest
from tests.run_engine_acceptance import EXPERIMENTS, R15


class ModelVariants(unittest.TestCase):
    def test_l2_keeps_comparison_conditions_and_changes_model(self):
        for name in ('conversion', 'scopes', 'clementia', 'held_out_leader'):
            base = EXPERIMENTS[name]()
            wave = EXPERIMENTS['held_out_l2' if name == 'held_out_leader' else name + '_l2']()
            self.assertEqual(wave['model'], 'L2', name)
            self.assertEqual(wave['target'], R15, name)
            self.assertEqual({k:v for k,v in wave.items() if k != 'model'},
                             {k:v for k,v in base.items() if k != 'model'}, name)

    def test_half_windows_are_l1_and_keep_other_conditions(self):
        for name in ('conversion', 'scopes', 'clementia', 'held_out', 'held_out_default'):
            base = EXPERIMENTS[name]()
            half = EXPERIMENTS[name + '_half']()
            self.assertEqual(half['model'], 'L1', name)
            for plan, original in zip(half['plans'], base['plans'], strict=True):
                self.assertEqual(plan.pop('effective_output_s'), base['time_s'] / 2)
                self.assertEqual(plan, original, name)
            self.assertEqual(half, base, name)

    def test_fixed_target_default_does_not_replace_explicit_defenses(self):
        explicit = EXPERIMENTS["held_out"]()
        default = EXPERIMENTS["held_out_default"]()
        self.assertEqual((explicit["target"]["defense"], explicit["target"]["resistance"]), (1000, 45))
        self.assertEqual((default["target"]["defense"], default["target"]["resistance"]), (800, 30))
        default["target"].update(defense=1000, resistance=45)
        self.assertEqual(default, explicit)

if __name__ == '__main__':
    unittest.main()
