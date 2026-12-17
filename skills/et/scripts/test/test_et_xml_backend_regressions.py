"""Regression coverage for optional OOXML streaming and recovery failures."""
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from xml.parsers import expat
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import wps_ooxml
import wps_ooxml_lxml
import wps_ooxml_worksheet as worksheet_module
from wps_ooxml import XmlBudget
from wps_ooxml_lxml import RECOVERY, optional_etree
from wps_ooxml_sheet import read_bytes
from wps_ooxml_stream import prepare_worksheet, worksheet_rows


T = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/package/2006/relationships'
C = 'http://schemas.openxmlformats.org/package/2006/content-types'
BOOK_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'
SHEET_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'


def _worksheet_xml(cells='<c r="A1"><v>7</v></c>'):
    return (f'<worksheet xmlns="{T}"><sheetData><row r="1">{cells}</row>'
            '</sheetData></worksheet>')


def _package(sheet_xml):
    parts = {
        '[Content_Types].xml': (
            f'<Types xmlns="{C}"><Override PartName="/xl/workbook.xml" '
            f'ContentType="{BOOK_TYPE}"/><Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{SHEET_TYPE}"/></Types>'),
        '_rels/.rels': (
            f'<Relationships xmlns="{P}"><Relationship Id="root" '
            f'Type="{R}/officeDocument" Target="xl/workbook.xml"/></Relationships>'),
        'xl/workbook.xml': (
            f'<workbook xmlns="{T}" xmlns:r="{R}"><sheets><sheet name="Data" '
            'sheetId="1" r:id="s1"/></sheets></workbook>'),
        'xl/_rels/workbook.xml.rels': (
            f'<Relationships xmlns="{P}"><Relationship Id="s1" '
            f'Type="{R}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'),
        'xl/worksheets/sheet1.xml': sheet_xml,
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value.encode('utf-8'))
    return output.getvalue()


def _events(root):
    yield 'start', root
    for child in list(root):
        yield from _events(child)
    yield 'end', root


class _BackendParserError(Exception):
    pass


class _SinglePassParser:
    """Count one streaming pass and optionally fail after delivering a row."""

    XMLSyntaxError = _BackendParserError

    def __init__(self, *, fail_after_row=False, fail_before_events=False):
        self.calls = 0
        self.fail_after_row = fail_after_row
        self.fail_before_events = fail_before_events

    def iterparse(self, source, **options):
        self.calls += 1
        self.assert_secure_options(options)
        root = ET.fromstring(source.read())
        events = list(_events(root))

        def stream():
            if self.fail_before_events:
                raise _BackendParserError('private parser details')
            for event, element in events:
                yield event, element
                if (self.fail_after_row and event == 'end'
                        and element.tag.rsplit('}', 1)[-1] == 'row'):
                    raise _BackendParserError('private parser details')
        return stream()

    @staticmethod
    def assert_secure_options(options):
        assert options['recover'] is False
        assert options['resolve_entities'] is False
        assert options['no_network'] is True
        assert options['load_dtd'] is False
        assert options['huge_tree'] is False


def _invalid_xml_error():
    try:
        expat.ParserCreate().Parse(b'<worksheet>', True)
    except expat.ExpatError as cause:
        error = ValueError(f'Invalid XML: {cause}')
        error.__cause__ = cause
        return error
    raise AssertionError('the malformed fixture unexpectedly parsed')


@unittest.skipIf(expat.version_info < (2, 6, 0), 'OOXML requires Expat >=2.6')
class XmlBackendRegressions(unittest.TestCase):
    @unittest.skipUnless(optional_etree(), 'optional lxml backend is unavailable')
    def test_whitespace_namespace_uses_expat_compatible_fallback_before_callbacks(self):
        threshold = wps_ooxml_lxml.STREAM_THRESHOLD
        start = (f'<worksheet xmlns="{T}" '
                 'xmlns:unused="urn:example&#x20;invalid">'
                 '<sheetData><row r="1"/></sheetData><!--').encode('utf-8')
        end = b'--></worksheet>'
        data = start + b'x' * (threshold + 1 - len(start) - len(end)) + end
        etree = optional_etree()
        parser = etree.XMLParser(recover=False, **wps_ooxml_lxml.XML_OPTIONS)
        with self.assertRaises(etree.XMLSyntaxError):
            etree.fromstring(data, parser)

        with patch('wps_ooxml_lxml.optional_etree', wraps=optional_etree) as loader:
            callbacks = []
            root = worksheet_rows(data, lambda row, output=callbacks: output.append(row.get('r')))
            self.assertEqual(root.tag, '{' + T + '}worksheet')
            self.assertIsInstance(root, ET.Element)
            self.assertEqual(callbacks, ['1'])
            self.assertEqual(loader.call_count, 0)

            valid_start = (f'<worksheet xmlns="{T}"><sheetData><row r="1"/>'
                           '</sheetData><!--').encode('utf-8')
            data = valid_start + b'x' * (threshold - len(valid_start) - len(end)) + end
            accelerated = worksheet_rows(data, lambda _row: None)
            self.assertTrue(type(accelerated).__module__.startswith('lxml'))
            self.assertEqual(loader.call_count, 1)

    @unittest.skipUnless(optional_etree(), 'optional lxml backend is unavailable')
    def test_libxml_rejects_unused_bracket_namespace_before_any_row_callback(self):
        threshold = wps_ooxml_lxml.STREAM_THRESHOLD
        start = (f'<worksheet xmlns="{T}" '
                 'xmlns:unused="urn:example[invalid"><sheetData/></worksheet><!--').encode()
        end = b'-->'
        data = start + b'x' * (threshold + 1 - len(start) - len(end)) + end
        expat.ParserCreate().Parse(data, True)
        etree = optional_etree()
        parser = etree.XMLParser(recover=False, **wps_ooxml_lxml.XML_OPTIONS)
        with self.assertRaises(etree.XMLSyntaxError):
            etree.fromstring(data, parser)

        with patch('wps_ooxml_lxml.optional_etree', wraps=optional_etree) as loader:
            budget = XmlBudget()
            parse_rows = prepare_worksheet(data, budget=budget)
            checked_elements = budget.elements
            callbacks = []
            root = parse_rows(lambda row: callbacks.append(row.get('r')))

        self.assertEqual(root.tag, '{' + T + '}worksheet')
        self.assertIsInstance(root, ET.Element)
        self.assertIsNotNone(root.find('{' + T + '}sheetData'))
        self.assertEqual(callbacks, [])
        self.assertEqual(budget.elements, checked_elements)
        self.assertEqual(loader.call_count, 1)

    def test_normal_tables_select_lxml_at_threshold_and_stream_once(self):
        threshold = wps_ooxml_lxml.STREAM_THRESHOLD
        start = (f'<worksheet xmlns="{T}"><sheetData><row r="1"/>'
                 '</sheetData><!--').encode('utf-8')
        end = b'--></worksheet>'
        parser = _SinglePassParser()
        with patch('wps_ooxml_lxml.optional_etree', return_value=parser), \
                patch('wps_ooxml_lxml.STREAM_THRESHOLD', threshold):
            for size, expected_calls in ((threshold - 1, 0),
                                         (threshold, 1),
                                         (threshold + 1, 2)):
                data = start + b'x' * (size - len(start) - len(end)) + end
                self.assertEqual(len(data), size)
                callbacks = []
                root = worksheet_rows(data, lambda row, output=callbacks: output.append(row.get('r')))
                self.assertEqual(root.tag, '{' + T + '}worksheet')
                self.assertEqual(callbacks, ['1'])
                self.assertEqual(parser.calls, expected_calls)

    def test_unexpected_backend_syntax_error_is_bounded_and_does_not_retry_callbacks(self):
        parser = _SinglePassParser(fail_after_row=True)
        original_parse_row = worksheet_module.parse_row
        parsed_rows = []

        def track_row(context, row, seen_rows):
            parsed_rows.append(row.get('r'))
            return original_parse_row(context, row, seen_rows)

        with patch('wps_ooxml_lxml.optional_etree', return_value=parser), \
                patch('wps_ooxml_lxml.STREAM_THRESHOLD', 0), \
                patch.object(worksheet_module, 'parse_row', side_effect=track_row):
            result = read_bytes(_package(_worksheet_xml()))

        self.assertEqual(parser.calls, 1)
        self.assertEqual(parsed_rows, ['1'])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['cell_count'], 0)
        issue = next(item for item in result['issues']
                     if item['code'] == 'worksheet_part_not_read')
        self.assertEqual(issue['reason'],
                         'Validated worksheet XML was rejected by the optional streaming parser')
        self.assertNotIn('private parser details', issue['reason'])

    def test_consumer_backend_syntax_error_is_not_replayed(self):
        parser = _SinglePassParser()
        callbacks = []

        def consume(row):
            callbacks.append(row.get('r'))
            raise wps_ooxml_lxml.BackendSyntaxError('consumer failure')

        with patch('wps_ooxml_lxml.optional_etree', return_value=parser), \
                patch('wps_ooxml_lxml.STREAM_THRESHOLD', 0):
            with self.assertRaisesRegex(wps_ooxml_lxml.BackendSyntaxError,
                                        'consumer failure'):
                worksheet_rows(_worksheet_xml(), consume)

        self.assertEqual(parser.calls, 1)
        self.assertEqual(callbacks, ['1'])

    def test_pre_event_backend_error_retries_checked_bytes_once(self):
        parser = _SinglePassParser(fail_before_events=True)
        budget = XmlBudget()
        callbacks = []

        with patch('wps_ooxml_lxml.optional_etree', return_value=parser), \
                patch('wps_ooxml_lxml.STREAM_THRESHOLD', 0):
            parse_rows = prepare_worksheet(_worksheet_xml(), budget=budget)
            checked_elements = budget.elements
            root = parse_rows(lambda row: callbacks.append(row.get('r')))

        self.assertEqual(parser.calls, 1)
        self.assertEqual(root.tag, '{' + T + '}worksheet')
        self.assertEqual(callbacks, ['1'])
        self.assertEqual(budget.elements, checked_elements)

    def test_repaired_syntax_failure_is_reported_on_the_worksheet(self):
        with patch.object(worksheet_module, 'prepare_worksheet',
                          side_effect=[_invalid_xml_error(),
                                       ValueError('Invalid XML: repaired syntax')]), \
                patch.object(worksheet_module, 'recovery_bytes',
                             return_value=_worksheet_xml().encode('utf-8')):
            result = read_bytes(_package(_worksheet_xml()))

        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['cell_count'], 0)
        issue = next(item for item in result['issues']
                     if item['code'] == 'worksheet_part_not_read')
        self.assertEqual(issue['reason'], 'Invalid XML: repaired syntax')
        self.assertNotIn('worksheet_xml_recovered_partial',
                         {item['code'] for item in result['issues']})

    @unittest.skipUnless(optional_etree(), 'optional lxml backend is unavailable')
    def test_actual_recovery_keeps_values_and_marks_coverage_uncertain(self):
        damaged = _worksheet_xml().removesuffix('</worksheet>')
        token = RECOVERY.set(True)
        try:
            result = read_bytes(_package(damaged))
        finally:
            RECOVERY.reset(token)

        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['cell_count'], 1)
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertIn('worksheet_xml_recovered_partial',
                      {item['code'] for item in result['issues']})

    def test_repaired_budget_failure_preserves_resource_limit_status(self):
        with patch.object(worksheet_module, 'prepare_worksheet',
                          side_effect=[_invalid_xml_error(),
                                       ValueError('XML shared elements limit exceeded')]), \
                patch.object(worksheet_module, 'recovery_bytes',
                             return_value=_worksheet_xml().encode('utf-8')):
            result = read_bytes(_package(_worksheet_xml()))

        self.assertEqual(result['status'], 'resource_limit')
        self.assertFalse(result['partial'])
        self.assertNotIn('issues', result)

    def test_failed_validation_attempt_remains_charged_to_shared_budget(self):
        budget = XmlBudget()
        malformed = b'<worksheet><sheetData><row></sheetData>'
        repaired = b'<worksheet><sheetData><row/></sheetData></worksheet>'
        with patch.object(wps_ooxml, 'MAX_XML_ELEMENTS', 3):
            with self.assertRaisesRegex(ValueError, 'Invalid XML'):
                prepare_worksheet(malformed, budget=budget)
            self.assertEqual(budget.elements, 3)
            with self.assertRaisesRegex(ValueError, 'shared elements limit exceeded'):
                prepare_worksheet(repaired, budget=budget)
        self.assertEqual(budget.elements, 4)
