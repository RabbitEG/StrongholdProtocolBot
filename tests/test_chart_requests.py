import unittest

from stronghold.chart_requests import chart_preference
from stronghold.routing import is_chart_followup


class ChartRequests(unittest.TestCase):
    def test_explicit_choice_and_changes_of_mind(self):
        cases = {
            True: ("画个图看看", "把两组画在一张图上", "同一张图里对比", "两条线画到一起",
                   "单价不变，给张图", "不用动画，给一张折线图", "分别画一张图", "给出多档概率曲线",
                   "只要表格，算了，还是画个对比图", "我想要个图", "每个阶段都给一张函数图，不需要再列伤害表格"),
            False: ("图就不用了", "画图就算了，直接报数", "给折线图。算了，还是只看结果，不画了",
                    "只看表，不出图", "只需要表格", "不想看折线图", "不需要再画这条曲线",
                    "别给我画图", "不用给我画折线图", "不画累计概率曲线", "图也不要", "画饼但不要画图"),
            None: ("给我解释上一张折线图", "上一张图画错了，重新算一下", "这张图是什么意思",
                   "按之前的规则重算", "给张图片看看", "给我图鉴", "只看表面数值"),
        }
        for value, sentences in cases.items():
            for sentence in sentences:
                self.assertIs(chart_preference(sentence), value, sentence)

    def test_only_standalone_requests_can_trigger_short_followup(self):
        for q in ("画个图看看", "给张图对比", "再补一张分布图", "给 一 张 折线图 就行", "两条线画到一起"):
            self.assertTrue(is_chart_followup(q), q)
        for q in ("换个干员画张图", "给我解释上一张折线图", "单价改到3点，画个图", "只看数字"):
            self.assertFalse(is_chart_followup(q), q)
