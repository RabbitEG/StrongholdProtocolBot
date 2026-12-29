"""Offline report portraits use structured identities and keep data readable."""
from io import BytesIO
import base64
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from PIL import Image
from stronghold.avatars import Identity
from stronghold import operator_card, qq
from stronghold.report_browser import ReportBrowserError, render_report_pages, render_report_pdf
from stronghold.report_components import _peer_dps, build_components
from stronghold.equipment_rules import evaluate_equipment
from stronghold.report_html import _operator_mark, build_report_html, report_html_pages
from stronghold.report_layout import capture_report, compose_report, record_local_report, text_report


def png(color=(80, 160, 190)):
    out = BytesIO()
    Image.new('RGB', (180, 180), color).save(out, 'PNG')
    return out.getvalue()


class ReportPortraitTests(unittest.TestCase):
    def test_exact_fields_escape_unknown_and_profession_fallback(self):
        def lookup(name, char_id=None, *, pool=True):
            return {'空弦': Identity('char_332_archet', '空弦', '狙击')}.get(name)
        table = {'kind': 'table', 'headers': ['干员', '职业', '累计伤害'],
                 'rows': [['空弦', '狙击', '1,234 点'], ['空弦', '近卫', '1,235 点'],
                          ['<script>空弦</script>', '狙击', '0']]}
        with patch('stronghold.report_html.resolve', side_effect=lookup), patch('stronghold.report_html.avatar_bytes', return_value=None):
            document = build_report_html('比较', '空弦有较高伤害', [table], '费用')
            self.assertEqual(document.count('<svg class="operator-job"'), 1)
            self.assertIn('role="img" aria-label="狙击"', document)
            self.assertIn('</svg>空弦', document)
            self.assertIn('&lt;script&gt;空弦&lt;/script&gt;', document)
            self.assertNotIn('<script>', document)
            self.assertIn('1,234 点', document)
            other = build_report_html('比较', '空弦', [{'kind':'table', 'headers':['方案','伤害'],
                                                    'rows':[['空弦','2']]}], '')
            self.assertNotIn('<svg class="operator-job"', other)
            team = build_report_html('比较', '队友', [{'kind':'table', 'headers':['队友','分数'],
                                                     'rows':[['空弦','2']]}], '')
            self.assertNotIn('<svg class="operator-job"', team)

    def test_explicit_dps_operator_does_not_parse_prose(self):
        result = {'source':'本地模拟', 'scope':'同口径', 'rows':[{'case':{'operator':'空弦',
                  'skill':3, 'boss':'目标', 'seconds':60}, 'metric':'技能期', 'dps':123.45}]}
        table, = _peer_dps(result)
        identity = Identity('char_332_archet', '空弦', '狙击')
        with patch('stronghold.report_html.resolve', return_value=identity) as resolve, \
             patch('stronghold.report_html.avatar_bytes', return_value=png()):
            html = build_report_html('比较', '结果', [table], '')
        resolve.assert_called_once_with('空弦', None)
        self.assertIn('class="operator-mark"', html)
        self.assertIn('空弦 S3 精锐', html)
        self.assertIn('123.45', html)
        self.assertIn("img-src data:", html)

    def test_pool_structured_rows_and_text_fallback(self):
        result = {'rosters': [{'tier': 3, 'retained': [
            {'name':'空弦', 'remaining_determining_covenants':['精准']},
            {'name':'远牙', 'remaining_determining_covenants':['远见']}]},
            {'tier': 4, 'retained':[{'name':'W', 'remaining_determining_covenants':['乌萨斯']}]}]}
        analysis = ['括号内是使干员留在池中的盟约。', '3 阶常驻', '空弦（精准）', '远牙（远见）',
                    '4 阶常驻', 'W（乌萨斯）', '这句提到空弦与远牙。']
        with capture_report(True) as report:
            record_local_report('留池', '各阶人数', [], analysis, ['附录'], pool_result=result)
            title, conclusion, sections = compose_report(report, '问题', '答案', [])
            answer = '\n'.join(analysis)
            self.assertEqual(text_report(report, answer), answer)
        tables = [s for s in sections if s['kind']=='table']
        self.assertEqual([t['title'] for t in tables], ['3 阶常驻 · 留池名单', '4 阶常驻 · 留池名单'])
        self.assertEqual(tables[0]['rows'], [['空弦','（精准）'],['远牙','（远见）']])
        self.assertIn('这句提到空弦与远牙。', str(sections))
        self.assertNotIn("'text': '3 阶常驻'", str(sections))
        with patch('stronghold.report_html.avatar_bytes', return_value=png()):
            html = build_report_html(title, conclusion, sections, '费用')
        self.assertEqual(html.count('class="operator-mark"'), 3)
        self.assertIn("default-src 'none'", html)

    def test_incomplete_pool_evidence_leaves_the_answer_unchanged(self):
        with capture_report(True) as report:
            record_local_report('留池', '结果', [], ['原始名单'], [],
                                pool_result={'rosters':[{'tier':3, 'retained':[{}]}]})
            _, _, sections = compose_report(report, '问题', '答案', [])
        self.assertEqual(sections, [{'kind':'paragraph', 'title':'', 'text':'原始名单'}])

    def long_roster_pages(self):
        names = ['空弦','远牙','W','幽灵鲨','归溟幽灵鲨','拉普兰德','荒芜拉普兰德'] * 6
        table = {'kind':'table', 'title':'3 阶常驻 · 留池名单', 'headers':['干员','盟约'],
                 'rows':[[name,'精准'] for name in names]}
        with patch('stronghold.report_html.avatar_bytes', return_value=png()):
            pages = report_html_pages('长名单', '示例', [table], '费用 US$0')
        self.assertGreater(len(pages), 1)
        self.assertEqual(sum(page.count('class="operator-mark"') for page in pages), len(names))
        self.assertTrue(all('3 阶常驻 · 留池名单' in page for page in pages if '<table>' in page))
        self.assertTrue(all('费用 US$0' not in page for page in pages[:-1]))
        self.assertIn('费用 US$0', pages[-1])
        return pages

    def test_long_roster_structure_and_pagination(self):
        self.long_roster_pages()

    def test_long_roster_screenshot_remains_within_limits(self):
        pages = self.long_roster_pages()
        try:
            screenshots = render_report_pages(pages)
        except ReportBrowserError as exc:
            if isinstance(exc.__cause__, ImportError) or "Executable doesn't exist" in str(exc.__cause__):
                self.skipTest('Playwright Chromium is unavailable')
            raise
        self.assertEqual(len(screenshots), len(pages))
        self.assertTrue(all(data.startswith(b'\x89PNG') for data in screenshots))

    def test_long_roster_pdf_remains_within_limits(self):
        if not Path('/usr/bin/pdfunite').is_file():
            self.skipTest('pdfunite is unavailable')
        pages = self.long_roster_pages()
        try:
            result = render_report_pdf(pages)
        except ReportBrowserError as exc:
            if isinstance(exc.__cause__, ImportError) or "Executable doesn't exist" in str(exc.__cause__):
                self.skipTest('Playwright Chromium is unavailable')
            raise
        self.assertTrue(result.startswith(b'%PDF-'))

    def test_operator_card_passes_explicit_form_id(self):
        x = {'id':'char_1001_amiya2', 'name':'阿米娅(近卫)', 'kind':'template', 'stars':5,
             'profession':'近卫', 'branch':'术战者', 'position':'近战位', 'range':[],
             'en':'Amiya', 'aliases':[], 'elite':2, 'level':80, 'potential_steps':[],
             'potential':1, 'trust':100, 'module':None}
        identity = Identity('char_1001_amiya2', '阿米娅(近卫)', '近卫')
        with patch('stronghold.report_html.resolve', return_value=identity) as resolve, \
             patch('stronghold.report_html.avatar_bytes', return_value=png()):
            heading = operator_card._heading(x, 0)
        resolve.assert_called_once_with('阿米娅(近卫)', 'char_1001_amiya2')
        self.assertIn('class="operator-mark"', heading)
        self.assertIn('<h1>阿米娅(近卫)</h1>', heading)
        self.assertNotIn('class="operator-mark"', operator_card._heading(x, 1))

    def test_team_map_and_equipment_owner_stay_structured(self):
        board = [{'name':'空弦','row':12,'col':2,'dir':'RIGHT'},
                 {'name':'远牙','row':11,'col':2,'dir':'UP'}]
        lane = {'kind':'lane_map', 'title':'站位', 'board':board, 'tiles':['12,2','11,2']}
        gear = evaluate_equipment(wearer='空弦', check_slots=True, equipped=[{'name':'精准狙击镜'}])
        component, = build_components('evaluate_equipment', gear)
        with patch('stronghold.report_html.avatar_bytes', return_value=png()):
            html = build_report_html('队伍', '已计算', [lane, component], '费用')
        self.assertEqual(html.count('class="operator-mark"'), 3)
        self.assertIn('1 空弦', html)
        self.assertIn('2 远牙', html)
        self.assertIn('精准狙击镜', html)
        self.assertIn('空弦', component['title'])

    def test_wide_duplicate_rows_keep_the_same_identity_after_numbering(self):
        row = ['空弦', '相同', '相同', '1', '2', '3', '4']
        table = {'kind':'table', 'title':'比较', 'headers':['干员','条件','状态','甲','乙','丙','丁'],
                 'rows':[row, row.copy()]}
        with patch('stronghold.report_html.avatar_bytes', return_value=png()):
            html = build_report_html('比较', '示例', [table], '')
        self.assertEqual(html.count('<table>'), 2)
        self.assertEqual(html.count('class="operator-mark"'), 4)
        self.assertEqual(html.count('第1行 · 空弦'), 2)
        self.assertEqual(html.count('第2行 · 空弦'), 2)

    def test_transfer_context_survives_each_wide_table_panel(self):
        table = {'kind':'table', 'title':'比较', 'headers':['干员','转职','甲','乙','丙','丁'],
                 'rows':[['空弦','医疗','甲项','乙项','丙项','丁项'],
                         ['远牙','无','甲项','乙项','丙项','丁项']]}
        with patch('stronghold.report_html.avatar_bytes', return_value=None):
            html = build_report_html('比较', '示例', [table], '')
        tables = re.findall(r'<table>(.*?)</table>', html, re.S)
        self.assertEqual(len(tables), 2)
        for panel in tables:
            first, second = re.findall(r'<tr>(.*?)</tr>', panel, re.S)[1:]
            self.assertIn('空弦', first)
            self.assertNotIn('operator-job', first)
            self.assertIn('aria-label="狙击"', second)
        # Transfer does not change the character's portrait.
        with patch('stronghold.report_html.avatar_bytes', return_value=png()):
            html = build_report_html('比较', '示例', [table], '')
        self.assertEqual(html.count('class="operator-mark"'), 4)

    def test_native_profession_selects_amiya_form_and_transfer_is_distinct(self):
        portraits = {
            'char_002_amiya': png((10, 20, 30)),
            'char_1001_amiya2': png((40, 50, 60)),
            'char_1037_amiya3': png((70, 80, 90)),
        }
        table = {'kind':'table', 'headers':['干员','职业','转职','甲','乙','丙'],
                 'rows':[['阿米娅','术师','医疗','甲项','乙项','丙项'],
                         ['阿米娅','近卫','无','甲项','乙项','丙项'],
                         ['阿米娅','医疗','无','甲项','乙项','丙项']]}
        with patch('stronghold.report_html.avatar_bytes', side_effect=lambda identity: portraits.get(identity.char_id)):
            html = build_report_html('比较', '示例', [table], '')
        tables = re.findall(r'<table>(.*?)</table>', html, re.S)
        self.assertEqual(len(tables), 2)
        for panel in tables:
            rows = re.findall(r'<tr>(.*?)</tr>', panel, re.S)[1:]
            self.assertEqual(len(rows), 3)
            for row, portrait in zip(rows, portraits.values(), strict=True):
                self.assertIn(base64.b64encode(portrait).decode('ascii'), row)
        # Without an image, a transfer suppresses the original profession icon.
        with patch('stronghold.report_html.avatar_bytes', return_value=None):
            html = build_report_html('比较', '示例', [table], '')
        for panel in re.findall(r'<table>(.*?)</table>', html, re.S):
            rows = re.findall(r'<tr>(.*?)</tr>', panel, re.S)[1:]
            self.assertNotIn('operator-job', rows[0])
            self.assertIn('aria-label="近卫"', rows[1])
            self.assertIn('aria-label="医疗"', rows[2])

    def test_explicit_form_id_is_authoritative_and_conflicts_have_no_fallback_icon(self):
        caster, guard = png((10, 20, 30)), png((40, 50, 60))
        def data(identity):
            return {'char_002_amiya':caster, 'char_1001_amiya2':guard}.get(identity.char_id)
        with patch('stronghold.report_html.avatar_bytes', side_effect=data):
            mark = _operator_mark('阿米娅', 'char_1001_amiya2', native_profession='术师')
        self.assertIn(base64.b64encode(guard).decode('ascii'), mark)
        self.assertNotIn(base64.b64encode(caster).decode('ascii'), mark)
        with patch('stronghold.report_html.avatar_bytes', return_value=None):
            self.assertEqual(_operator_mark('阿米娅', 'char_1001_amiya2', native_profession='术师'), '')
            self.assertEqual(_operator_mark('空弦', native_profession='术师'), '')

    def test_structured_failure_falls_back_to_pillow_with_text_and_cost(self):
        with capture_report(True) as report:
            record_local_report('伤害', '空弦累计 12 万', [], ['固定目标'], [])
        with patch('stronghold.qq.report_html_pages', side_effect=RuntimeError('test')), \
             patch('stronghold.qq.render_report', wraps=qq.render_report) as render:
            result = qq._render_reply(report, '伤害', '空弦累计 12 万', [], '本次费用 US$0')
        self.assertEqual(len(result.pages), 1)
        self.assertTrue(result.pages[0].startswith(b'\x89PNG'))
        self.assertIn('空弦累计 12 万', render.call_args.args[0])
        self.assertEqual(render.call_args.args[2], '本次费用 US$0')


if __name__ == '__main__':
    unittest.main()
