"""Independent OOXML fixtures for the two public content readers."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import test_compute_phase4 as base
from test_compute_phase10 import workbook

MS = 'http://schemas.microsoft.com/office/2017/10/relationships'
THREAD = 'http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments'
DRAW = 'http://schemas.openxmlformats.org/drawingml/2006'
SHEET = 'xl/worksheets/sheet1.xml'


def linked(key, kind, target, prefix=base.REL):
    """Build an OPC link with an explicit type."""
    return f'<Relationship Id="{key}" Type="{prefix}/{kind}" Target="{target}"/>'


def sample(path, broken=False):
    """Include hidden and orphan text as negative controls."""
    workbook(path, {'预算': ([('部门', '预算金额'), ('机关', 112), ('隐藏', 88)], {}, [3]), '底稿': ([('内部依据',)], {}, [])})
    with ZipFile(path) as archive:
        parts = {name: archive.read(name).decode() for name in archive.namelist()}
    parts['xl/workbook.xml'] = parts['xl/workbook.xml'].replace('name="底稿"', 'name="底稿" state="hidden"').replace(
        '</workbook>', '<definedNames><definedName name="预算区">预算!$A$1:$B$2</definedName></definedNames>'
        '<pivotCaches><pivotCache cacheId="7" r:id="cache"/></pivotCaches></workbook>')
    parts['xl/_rels/workbook.xml.rels'] = parts['xl/_rels/workbook.xml.rels'].replace(
        '</Relationships>', linked('people', 'person', 'persons/p.xml', MS)+linked('cache', 'pivotCacheDefinition', 'pivotCache/c.xml')+'</Relationships>')
    parts[SHEET] = parts[SHEET].replace('</worksheet>', f'<headerFooter><oddHeader>单位：万元</oddHeader></headerFooter><drawing xmlns:r="{base.REL}" r:id="draw"/>'
                                       f'<tableParts count="1"><tablePart xmlns:r="{base.REL}" r:id="table"/></tableParts>'
                                       '<extLst><ext uri="ks"><data xmlns="http://www.wps.cn/office/2022/et">未知原文</data></ext></extLst></worksheet>')
    links = linked('thread', 'threadedComment', '../threadedComments/t.xml', MS)+linked('pivot', 'pivotTable', '../pivotTables/p.xml')
    links += linked('draw', 'drawing', '../drawings/d.xml')+linked('table', 'table', '../tables/t.xml')
    if broken:
        links = links.replace('Id="thread"', 'Id="thread" TargetMode="External"')
        del parts['xl/_rels/workbook.xml.rels']
        parts['xl/_rels/workbook.xml.rels'] = f'<Relationships xmlns="{base.PACKAGE_REL}">'+linked('rId1', 'worksheet', 'worksheets/sheet1.xml')+linked(
            'rId2', 'worksheet', 'worksheets/sheet2.xml')+'</Relationships>'
    parts['xl/worksheets/_rels/sheet1.xml.rels'] = f'<Relationships xmlns="{base.PACKAGE_REL}">{links}</Relationships>'
    parts['xl/persons/p.xml'] = f'<personList xmlns="{THREAD}"><person displayName="李老师" id="p1" userId="私密标识"/></personList>'
    parts['xl/threadedComments/t.xml'] = (f'<ThreadedComments xmlns="{THREAD}"><threadedComment ref="B2" dT="2026-01-03T11:00:00Z" personId="p1" id="n">'
                                         '<text>按年累计</text></threadedComment><threadedComment ref="B2" id="m" parentId="n" personId="p1"><text>已复核</text></threadedComment>'
                                         '<threadedComment ref="B3" id="h" personId="p1"><text>隐藏批注</text></threadedComment></ThreadedComments>')
    parts['xl/tables/t.xml'] = (f'<table xmlns="{base.MAIN}" id="1" name="Budget" displayName="Budget" ref="A1:B3"><tableColumns count="2">'
                                '<tableColumn id="1" name="部门"/><tableColumn id="2" name="预算金额"/></tableColumns></table>')
    parts['xl/pivotTables/p.xml'] = (f'<pivotTableDefinition xmlns="{base.MAIN}" name="汇总" cacheId="7"><location ref="A1:B2"/>'
                                     '<rowFields><field x="0"/></rowFields><dataFields><dataField fld="1" subtotal="sum"/></dataFields>'
                                     '<pageFields><pageField fld="0" item="1"/></pageFields><filters><filter fld="0" type="captionEqual" stringValue1="机关"/></filters></pivotTableDefinition>')
    parts['xl/pivotCache/c.xml'] = (f'<pivotCacheDefinition xmlns="{base.MAIN}" recordCount="25" refreshOnLoad="1"><cacheSource type="worksheet">'
                                    '<worksheetSource sheet="底稿" ref="A1:B26"/></cacheSource><cacheFields>'
                                    '<cacheField name="部门"/><cacheField name="金额"/></cacheFields></pivotCacheDefinition>')
    parts['xl/drawings/d.xml'] = (f'<x:wsDr xmlns:x="{DRAW}/spreadsheetDrawing" xmlns:a="{DRAW}/main" xmlns:c="{DRAW}/chart" xmlns:r="{base.REL}">'
                                  '<x:oneCellAnchor><x:from><x:col>1</x:col><x:row>1</x:row></x:from><x:grpSp><x:nvGrpSpPr><x:cNvPr id="1" name="报表说明"/></x:nvGrpSpPr>'
                                  '<x:grpSp><x:nvGrpSpPr><x:cNvPr id="2" name="单位"/></x:nvGrpSpPr><x:sp><x:txBody><a:p><a:r><a:t>不含税</a:t></a:r></a:p></x:txBody></x:sp>'
                                  '<x:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr><a:tc/><a:tc><a:txBody><a:p><a:r><a:t>台班</a:t></a:r></a:p></a:txBody></a:tc></a:tr>'
                                  '</a:tbl></a:graphicData></a:graphic></x:graphicFrame></x:grpSp><x:grpSp><x:nvGrpSpPr><x:cNvPr hidden="1"/></x:nvGrpSpPr>'
                                  '<x:sp><x:txBody><a:p><a:r><a:t>禁止读取</a:t></a:r></a:p></x:txBody></x:sp></x:grpSp></x:grpSp></x:oneCellAnchor>'
                                  '<x:absoluteAnchor><x:graphicFrame><a:graphic><a:graphicData><c:chart r:id="c"/></a:graphicData></a:graphic></x:graphicFrame></x:absoluteAnchor></x:wsDr>')
    parts['xl/drawings/_rels/d.xml.rels'] = f'<Relationships xmlns="{base.PACKAGE_REL}">'+linked('c', 'chart', '../charts/c.xml')+'</Relationships>'
    parts['xl/charts/c.xml'] = (f'<c:chartSpace xmlns:c="{DRAW}/chart"><c:chart><c:plotArea><c:barChart><c:ser><c:cat><c:multiLvlStrRef><c:f>预算!A1:B2</c:f>'
                                '<c:multiLvlStrCache><c:ptCount val="2"/><c:lvl><c:pt idx="1"><c:v>本期</c:v></c:pt></c:lvl><c:lvl><c:pt idx="0"><c:v>东区</c:v></c:pt>'
                                '</c:lvl></c:multiLvlStrCache></c:multiLvlStrRef></c:cat></c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>')
    with ZipFile(path, 'w') as archive:
        for key, value in parts.items():
            archive.writestr(key, value)


def pages(path, *args):
    """Consume the public continuation exactly as returned."""
    entry = ['et/scripts/et_cli.py', 'run'] if path.suffix == '.et' else ['tll-xlsx/scripts/xlsx_cli.py', 'run', 'read']
    command = [sys.executable, '-I', '-B', str(base.ROOT/'skills'/entry[0]), *entry[1:], path.name]
    original = hashlib.sha256(path.read_bytes()).hexdigest()
    result = []
    for _ in range(50):
        process = subprocess.run([*command, *args], cwd=path.parent, capture_output=True, check=False, timeout=45)
        assert process.returncode in (0, 3), (process.stdout[:500], process.stderr[:500])
        assert len(process.stdout) <= 32768
        page = json.loads(process.stdout)
        assert page['source_sha256'] == original
        result.extend(page['items'])
        args = page.get('next_arguments')
        if not args:
            assert original == hashlib.sha256(path.read_bytes()).hexdigest()
            return result
    raise AssertionError('cursor did not finish')


class ReportTests(unittest.TestCase):
    """The two providers must agree on source, scope and missing data."""

    def test_reports(self):
        """Check bounded pages against literal independent expectations."""
        for suffix in ('et', 'xlsx'):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                path = Path(directory)/('业务.'+suffix)
                sample(path)
                args = ['--content-page'] if suffix == 'et' else []
                items = pages(path, *args, '--page-size', '7')
                serialized = json.dumps(items, ensure_ascii=False)
                comments = [item['data'] for item in items if item['kind'] == 'threaded_comment']
                self.assertEqual([note['text'] for note in comments], ['按年累计', '已复核', '隐藏批注'])
                self.assertEqual((comments[0]['author'], comments[0]['timestamp'], comments[1]['reply_to']), ('李老师', '2026-01-03T11:00:00Z', 1))
                pivot = next(item['data'] for item in items if item['kind'] == 'pivot_table')
                self.assertEqual(pivot['cache']['source'], {'sheet': '底稿', 'ref': 'A1:B26'})
                self.assertFalse(pivot['cache']['records_read'])
                self.assertEqual(pivot['values'][0]['field'], '金额')
                self.assertEqual(pivot['filters'][0]['stringValue1'], '机关')
                self.assertEqual(pivot['page_filters'][0]['item'], '1')
                boxes = [item['data'] for item in items if item['kind'] in ('text_box', 'textbox')]
                self.assertEqual([(box['text'], box['anchor_cell']) for box in boxes], [('不含税', 'B2'), ('\t台班', 'B2')])
                self.assertEqual(boxes[1]['group_path'], ['报表说明', '单位'])
                for expected in ['本期', '东区', '预算!A1:B2', '单位：万元', 'worksheet_extension', '预算区', 'Budget', '内部依据']:
                    self.assertIn(expected, serialized)
                for excluded in ['禁止读取', '私密标识', '未知原文']:
                    self.assertNotIn(excluded, serialized)

    def test_filter(self):
        """Hidden notes and unrelated locations stay outside selected output."""
        for suffix in ('et', 'xlsx'):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                path = Path(directory)/('业务.'+suffix)
                sample(path)
                selected = pages(path, '--sheet', '预算', '--range', 'A1:A2')
                self.assertNotIn('按年累计', str(selected))
                visible = pages(path, '--visible-only')
                self.assertNotIn('隐藏批注', str(visible))
                self.assertNotIn('内部依据', str(visible))
                self.assertIn('按年累计', str(visible))

    def test_missing(self):
        """No external comment fallback or guessing from orphan cache definitions."""
        for suffix in ('et', 'xlsx'):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                path = Path(directory)/('业务.'+suffix)
                sample(path, broken=True)
                items = pages(path)
                self.assertNotIn('按年累计', str(items))
                self.assertIn('112', str(items))
                pivot = next(item['data'] for item in items if item['kind'] == 'pivot_table')
                self.assertEqual(pivot['cache']['status'], 'unavailable')

    def test_long_reply(self):
        """Reconstruct an oversized comment verbatim and reject an unrelated parent."""
        for suffix in ('et', 'xlsx'):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as directory:
                path = Path(directory)/('说明.'+suffix)
                sample(path)
                with ZipFile(path) as original:
                    parts = {name: original.read(name) for name in original.namelist()}
                note = 'xl/threadedComments/t.xml'
                text = '按已核定金额列报' * 2100
                parts[note] = parts[note].replace('已复核'.encode(), text.encode()).replace(b'parentId="n"', b'parentId="h"')
                with ZipFile(path, 'w') as output:
                    for name, raw in parts.items():
                        output.writestr(name, raw)
                items = pages(path)
                fragments = [item for item in items if item.get('record_kind') == 'threaded_comment']
                self.assertGreater(len(fragments), 1)
                self.assertEqual(len({item['record_id'] for item in fragments}), 1)
                joined = ''
                for item in fragments:
                    self.assertEqual(item['offset'], len(joined))
                    joined += item['text']
                data = json.loads(joined)['data']
                self.assertEqual(data['text'], text)
                self.assertTrue(data['reply_unresolved'])
                self.assertNotIn('reply_to', data)
