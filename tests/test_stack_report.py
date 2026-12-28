import copy
import unittest

from stronghold.report_components import build_components
from stronghold.report_html import report_html_pages
from stronghold.report_layout import Report, compose_report


def example_case():
    return {
        "target": "霍尔海雅",
        "elite": True,
        "covenant": "灵巧",
        "coach": 15,
        "cap_percent": 210,
        "amiya_per_gain": 2,
        "max_stacks": 313,
        "casts_to_cap": 37,
        "sources": [
            {
                "name": "霍尔海雅（自身）",
                "per_cast": 8,
                "base_cap": 16,
                "scaled_cap": 50,
                "cap": 65,
                "usable": 65,
                "casts": 9,
                "last_gain": 1,
                "extra": 18,
                "total": 83,
            },
        ],
        "checkpoints": [{"casts": 1, "stacks": 17}, {"casts": 37, "stacks": 313}],
    }


class SkillStackReportTests(unittest.TestCase):
    def test_each_source_and_key_checkpoint_show_actual_calculated_values(self):
        result = {"cases": [example_case()]}
        original = copy.deepcopy(result)
        summary, sources, checkpoints = build_components("calculate_skill_stacks", result)
        self.assertEqual(result, original)
        self.assertEqual(
            summary["rows"],
            [
                [
                    "方案 1",
                    "精锐霍尔海雅",
                    "灵巧 · 教官 15 · 上限加成 210% · 阿米娅每次 +2",
                    "313",
                    "37",
                ]
            ],
        )
        self.assertEqual(
            sources["rows"],
            [
                [
                    "方案 1 · 霍尔海雅（自身）",
                    "8",
                    "16 → 50 → 65 / 65",
                    "9 / 1",
                    "83（额外 18）",
                ]
            ],
        )
        self.assertEqual(checkpoints["rows"], [["方案 1", "1", "17"], ["方案 1", "37", "313"]])
        for component in (summary, sources, checkpoints):
            self.assertEqual(component["kind"], "table")
            self.assertLessEqual(len(component["headers"]), 5)
            self.assertIn("社区模型", component["note"])
            self.assertIn("不含休整", component["note"])
        self.assertIn("末次不含阿米娅", sources["note"])

    def test_multiple_conditions_are_identified_and_do_not_overwrite_each_other(self):
        first, second = example_case(), example_case()
        second.update(elite=False, coach=5, cap_percent=210.5, max_stacks=200, casts_to_cap=20)
        components = build_components("calculate_skill_stacks", {"cases": [first, second]})
        self.assertEqual(len(components), 3)
        self.assertEqual(components[0]["rows"][1][0:2], ["方案 2", "普通霍尔海雅"])
        self.assertIn("210.5%", components[0]["rows"][1][2])
        self.assertEqual(components[1]["rows"][1][0], "方案 2 · 霍尔海雅（自身）")
        self.assertEqual(components[2]["rows"][-1][0], "方案 2")
        alternate = build_components("calculate_skill_stacks", {"cases": [first]})
        self.assertNotEqual({item["id"] for item in components}, {item["id"] for item in alternate})
        self.assertEqual(build_components("calculate_skill_stacks", {"cases": []}), [])

    def test_many_cases_remain_three_components_and_paginate(self):
        cases = []
        for i in range(15):
            case = example_case()
            case["coach"] = i
            cases.append(case)
        components = build_components("calculate_skill_stacks", {"cases": cases})
        self.assertEqual(len(components), 3)
        self.assertEqual([len(item["rows"]) for item in components], [15, 15, 30])
        report = Report(conclusion="列出计算结果", components={item["id"]: item for item in components})
        _, _, sections = compose_report(report, "叠层", report.conclusion, ())
        documents = report_html_pages("叠层", report.conclusion, sections, "费用")
        self.assertGreater(len(documents), 1)
        self.assertIn("方案 15", "".join(documents))
        self.assertIn("关键次数累计", "".join(documents))


if __name__ == "__main__":
    unittest.main()
