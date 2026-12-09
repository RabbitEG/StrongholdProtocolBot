import unittest

from lxml import html

from stronghold.ingest import _roster_passages


class RosterExtractionTests(unittest.TestCase):
    def test_multiline_stage_traits_use_the_source_separator(self):
        table = html.fromstring("""
            <table><tbody><tr>
                <td><a href="/w/锏" title="锏">锏</a>
                    <a href="/w/Sharp" title="Sharp(卫戍协议)">Sharp</a></td>
                <td>卡西米尔<br>谢拉格<br>莱塔尼亚</td>
                <td><div>持续叠加</div>&lt;获得时&gt;层数+8<br>&lt;部署时&gt;层数+8
                    <span class="mdi mdi-arrow-right"></span>
                    <p>&lt;获得时&gt;层数+16<br>&lt;部署时&gt;层数+16</p></td>
            </tr></tbody></table>
        """)
        row, = _roster_passages(table, "干员数据库 / Ⅵ阶干员", "Ⅵ阶干员")
        self.assertEqual(row.roster, {
            "tier": 6,
            "names": ["锏", "Sharp(卫戍协议)"],
            "covenants": ["卡西米尔", "谢拉格", "莱塔尼亚"],
            "trait_category": "持续叠加",
            "initial_trait": "<获得时>层数+8\n<部署时>层数+8",
            "elite_trait": "<获得时>层数+16\n<部署时>层数+16",
            "trait_status": "split",
        })
        self.assertIn("精锐特质：<获得时>层数+16", row.text)

    def test_unlisted_elite_variant_stays_unknown(self):
        table = html.fromstring("""
            <table><tr>
                <td><a href="/w/角峰" title="角峰">角峰</a></td>
                <td>谢拉格<br>坚守</td>
                <td><div>单次叠加</div>&lt;获得时&gt;层数+1</td>
            </tr></table>
        """)
        row, = _roster_passages(table, "干员数据库 / Ⅰ阶干员", "Ⅰ阶干员")
        self.assertEqual(row.roster["initial_trait"], "<获得时>层数+1")
        self.assertIsNone(row.roster["elite_trait"])
        self.assertEqual(row.roster["trait_status"], "unsplit")
        self.assertIn("精锐特质：PRTS 未单列", row.text)
