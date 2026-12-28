"""Prompt and tool projection use the same meaning for skill coverage."""

import copy
import unittest

from stronghold import skill_axis
from tests.test_axis_review import sample


class OverlapTermsTests(unittest.TestCase):
    def test_single_support_is_an_intersection_not_union(self):
        result = sample()
        result["rules"]["skill_axis"] = ["C", "A"]
        point = result["plans"][0]["points"][0]
        axis = point["fights"][0]["skill_axis"]
        for section in ("first", "all"):
            axis[section]["multi_s"] = 0
        axis["first_seed"]["rounds"][0].update(multi_s=0, by_support_s=[6])
        before = copy.deepcopy(axis)
        view = skill_axis.view(result)
        self.assertIn("交集", view["note"])
        self.assertIn("不是主力和辅助的并集", view["note"])
        self.assertIn("主辅技能重叠", view["columns"][3])
        self.assertIn("主辅技能重叠", view["columns"][7])
        self.assertEqual(view["rows"][0][3:10], [60, 60, 30, 10, 6, 0, 4])
        self.assertEqual(axis, before)
        summary = skill_axis.summary([result])
        self.assertIn("与辅助甲技能重叠 6 秒", summary)
        self.assertNotIn("并集", summary)

    def test_multiple_supports_union_clipped_to_main(self):
        result = sample()
        view = skill_axis.view(result)
        self.assertIn("先将辅助窗口取并集，再与主力技能窗口求交", view["note"])
        self.assertIn("实际攻击鼓舞", view["columns"][5])
        self.assertIn("至少两名辅助同时开技", view["columns"][8])
        self.assertEqual(view["rows"][0][3:10], [60, 60, 30, 10, 6, 2, 4])
        summary = skill_axis.summary([result])
        self.assertIn("辅助甲、辅助乙至少一人覆盖主力技能 6 秒", summary)
        self.assertNotIn("主力与辅助", summary)

    def test_detail_keeps_raw_fields_and_defines_them(self):
        result = sample()
        axis = result["plans"][0]["points"][0]["fights"][0]["skill_axis"]
        detail = {"skill_axis": axis, "units": {"C": {}}, "panels_first_seed": {}}
        projected = skill_axis.detail_view(detail)
        self.assertIs(projected["skill_axis"], axis)
        self.assertIn("covered_s", projected["detail"])
        self.assertIn("inspired_s", projected["detail"])
        self.assertIn("可能与技能重叠不同", projected["detail"])

    def test_guide_explicitly_defines_each_operation(self):
        guide = skill_axis.GUIDE
        self.assertIn("S 与 A 的交集", guide)
        self.assertIn("S 与辅助窗口并集", guide)
        self.assertIn("不是 S 与 A、B 的全时段并集", guide)
        self.assertIn("鼓舞生效秒数单独统计", guide)


if __name__ == "__main__":
    unittest.main()
