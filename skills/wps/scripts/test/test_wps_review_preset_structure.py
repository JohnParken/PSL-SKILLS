"""Pure projection checks for WPS preset structure evidence."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wps_review_preset_structure import check_structure


def _section():
    return {
        'index': 1, 'cp_start': 0, 'cp_end': 100,
        'properties': {
            'page_width': {'value': {'twips': 10000}},
            'margin_left': {'value': {'twips': 1000}},
            'margin_right': {'value': {'twips': 1000}},
            'gutter': {'value': {'twips': 0}},
        },
    }


def _edge(line_type='single', width=0.5, status='explicit'):
    return {'status': status, 'line_type': line_type, 'width_pt': width}


def _row(edges=(0, 8000), cells=None, row_borders=None):
    return {
        'source': {'cp_start': 1, 'cp_end': 4},
        'format': {
            'column_count': 1, 'edges_twips': list(edges),
            'cells': cells if cells is not None else [{
                'tc80_status': 'stored',
                'borders': {side: _edge() for side in ('top', 'left', 'bottom', 'right')},
            }],
            'table_borders': row_borders,
        },
    }


def _result(rows=None, groups=None, **extra):
    result = {
        'format': 'ms_doc_subset', 'sections': [_section()],
        'tables': {'rows': rows or [], 'groups': groups or []},
        'revision_and_hidden_text': {
            'scope': 'body_or_requested_body_range', 'effective_view_verified': False,
            'inserted_revision': 0, 'deleted_revision': 0, 'hidden': 0,
            'field_hidden': 0, 'web_hidden': 0,
        },
        'headers': {'status': 'stored_header_slots', 'slots': []},
    }
    result.update(extra)
    return result


def _run(result):
    emitted = []

    def emit(rule_id, actual, expected, *, ok, reason=None, severity='error',
             message=None, **location):
        emitted.append({
            'rule_id': rule_id, 'actual': actual, 'expected': expected, 'ok': ok,
            'reason': reason, 'severity': severity, 'message': message,
            'location': location,
        })

    headers = check_structure(result, emit)
    return emitted, headers


class PresetStructureTests(unittest.TestCase):
    def test_no_tables_does_not_invent_table_failures(self):
        emitted, headers = _run(_result())
        self.assertFalse(any(item['rule_id'].startswith('tables.') for item in emitted))
        self.assertEqual(headers, [])

    def test_table_geometry_and_explicit_single_borders_pass(self):
        row = _row()
        group = {
            'table_index': 0, 'first_row_index': 0, 'row_count': 1,
            'grouping_status': 'stored',
            'source': {'stream': 'WordDocument', 'cp_start': 1, 'cp_end': 4},
        }
        emitted, _ = _run(_result([row], [group]))
        checks = {item['rule_id']: item for item in emitted}
        self.assertTrue(checks['tables.geometry_width']['ok'])
        self.assertTrue(checks['tables.border_appearance']['ok'])

    def test_explicit_cell_none_overrides_row_border_and_fails(self):
        cell = {
            'tc80_status': 'stored',
            'borders': {side: _edge() for side in ('top', 'left', 'bottom', 'right')},
        }
        cell['borders']['top'] = _edge('none', 0)
        row_borders = {'edges': {side: _edge('single', 0.5, 'row') for side in (
            'top', 'left', 'bottom', 'right', 'inside_horizontal', 'inside_vertical')}}
        row = _row(cells=[cell], row_borders=row_borders)
        group = {'table_index': 0, 'first_row_index': 0, 'row_count': 1,
                 'grouping_status': 'stored'}
        emitted, _ = _run(_result([row], [group]))
        check = next(item for item in emitted if item['rule_id'] == 'tables.border_appearance')
        self.assertFalse(check['ok'])
        self.assertGreater(check['actual']['failed'], 0)

    def test_row_border_fallback_is_resolved_and_missing_fallback_is_unknown(self):
        fallbacks = {side: {'status': 'table_fallback', 'fallback_edges': [side]}
                     for side in ('top', 'left', 'bottom', 'right')}
        cell = {'tc80_status': 'default_tc80_by_spec', 'borders': fallbacks}
        stored_edges = {side: _edge('single', 0.5, 'row') for side in (
            'top', 'left', 'bottom', 'right', 'inside_horizontal', 'inside_vertical')}
        group = {'table_index': 0, 'first_row_index': 0, 'row_count': 1,
                 'grouping_status': 'stored'}
        stored = _row(cells=[cell], row_borders={'edges': stored_edges})
        emitted, _ = _run(_result([stored], [group]))
        check = next(item for item in emitted if item['rule_id'] == 'tables.border_appearance')
        self.assertTrue(check['ok'])

        unresolved = _row(cells=[{
            'tc80_status': 'default_tc80_by_spec',
            'borders': {side: {'status': 'inherit_unresolved'} for side in
                        ('top', 'left', 'bottom', 'right')},
        }])
        emitted, _ = _run(_result([unresolved], [group]))
        check = next(item for item in emitted if item['rule_id'] == 'tables.border_appearance')
        self.assertIsNone(check['ok'])

    def test_numbering_mix_outline_and_native_list_level_jumps_warn(self):
        result = _result(
            numbering={
                'paragraphs': [
                    {'paragraph': 1, 'kind': 'text_prefix_candidate', 'prefix': '一、'},
                    {'paragraph': 2, 'kind': 'native_list', 'configuration_id': 1},
                    {'paragraph': 3, 'kind': 'native_list', 'configuration_id': 2},
                ],
                'configurations': [
                    {'id': 1, 'ilvl': 0, 'lfo_index': 1, 'list_id': 7},
                    {'id': 2, 'ilvl': 2, 'lfo_index': 1, 'list_id': 7},
                ],
            },
            role_baselines=[
                {'id': 1, 'role': 'heading', 'section_index': 1, 'outline_level': 0,
                 'paragraphs': [[4, 4]]},
                {'id': 2, 'role': 'heading', 'section_index': 1, 'outline_level': 2,
                 'paragraphs': [[5, 5]]},
            ],
            deltas=[],
        )
        emitted, _ = _run(result)
        checks = {item['rule_id']: item for item in emitted}
        self.assertFalse(checks['numbering.mixed_representation']['ok'])
        self.assertFalse(checks['numbering.native_list_level_jump']['ok'])
        self.assertFalse(checks['numbering.outline_level_jump']['ok'])
        self.assertEqual(checks['numbering.outline_level_jump']['actual']['examples'][0]['heading_levels'], [1, 3])
        self.assertTrue(all(checks[key]['severity'] == 'warning' for key in checks
                            if key.startswith('numbering.')))

    def test_revision_and_hidden_counters_are_warnings(self):
        result = _result()
        result['revision_and_hidden_text']['deleted_revision'] = 2
        result['revision_and_hidden_text']['hidden'] = 1
        emitted, _ = _run(result)
        checks = {item['rule_id']: item for item in emitted}
        self.assertFalse(checks['risks.revision_visibility']['ok'])
        self.assertFalse(checks['risks.hidden_content']['ok'])
        self.assertEqual(checks['risks.revision_visibility']['severity'], 'warning')
        self.assertEqual(result['format'], 'ms_doc_subset')

    def test_header_slots_are_summarized_without_header_line_violation(self):
        result = _result()
        result['headers']['slots'] = [{
            'section_index': 1, 'kind': 'default_header', 'stored_empty': False,
            'paragraph_bottom_border_present': True,
            'border_lines': [{
                'border': {'value': {'line_type': 'single', 'width_pt': 0.5}},
            }],
            'undecoded_graphic_object': False,
        }]
        emitted, headers = _run(result)
        self.assertEqual(headers[0]['stored_content'], 'present')
        self.assertEqual(headers[0]['lines'], [{'line_type': 'single', 'width_pt': 0.5, 'count': 1}])
        self.assertTrue(next(item for item in emitted if item['rule_id'] == 'headers.line_state')['ok'])


if __name__ == '__main__':
    unittest.main()
