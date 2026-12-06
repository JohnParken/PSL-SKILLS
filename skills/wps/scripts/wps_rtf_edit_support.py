#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Prepare preserved RTF table formatting for controlled rebuilds."""

from wps_rtf_builder import DEFAULT_COLOR_TABLE


RTF_ALIGNMENTS = {'ql': 'left', 'qc': 'center', 'qr': 'right', 'qj': 'justify'}


def replace_text_in_runs(runs, find_text, replace_text):
    """Replace text across formatted runs while retaining character styles."""
    if not runs or not find_text:
        return runs
    full = ''.join(run.get('text', '') for run in runs)
    if find_text not in full:
        return runs
    char_styles = []
    for run in runs:
        style = {key: value for key, value in run.items() if key != 'text'}
        char_styles.extend([style] * len(run.get('text', '')))
    output_chars = []
    position = 0
    while position < len(full):
        hit = full.find(find_text, position)
        if hit < 0:
            output_chars.extend((full[index], char_styles[index]) for index in range(position, len(full)))
            break
        output_chars.extend((full[index], char_styles[index]) for index in range(position, hit))
        match_style = char_styles[hit] if hit < len(char_styles) else {}
        output_chars.extend((char, match_style) for char in replace_text)
        position = hit + len(find_text)
    merged = []
    for char, style in output_chars:
        if merged and {key: value for key, value in merged[-1].items() if key != 'text'} == style:
            merged[-1]['text'] += char
        else:
            merged.append({'text': char, **style})
    return merged


def replace_cell_style_text(cell_style, find_text, replace_text, new_value):
    """Carry edited cell text through its run styles when the mapping is unambiguous."""
    paragraphs = cell_style.get('paragraphs', [])
    if find_text is not None and '\n' not in find_text and paragraphs:
        for paragraph in paragraphs:
            paragraph['runs'] = replace_text_in_runs(paragraph.get('runs', []), find_text, replace_text)
        if _styled_cell_text(cell_style) == new_value:
            return
    template = next((run for paragraph in paragraphs for run in paragraph.get('runs', [])), {})
    alignment = paragraphs[0].get('align', 'left') if paragraphs else 'left'
    run_style = {key: value for key, value in template.items() if key != 'text'}
    if new_value == '':
        cell_style['paragraphs'] = []
        return
    cell_style['paragraphs'] = [
        {'align': alignment, 'runs': [{'text': segment, **run_style}]}
        for segment in new_value.split('\n')
    ]


def _styled_cell_text(cell_style):
    return '\n'.join(
        ''.join(run.get('text', '') for run in paragraph.get('runs', []))
        for paragraph in cell_style.get('paragraphs', [])
    )


def prepare_rtf_cell_styles(original):
    """Convert bounded parser style evidence to builder cell styles."""
    result = []
    for table in original.get('tables', []):
        rows = table.get('rows', [])
        source = table.get('cell_formats')
        if source is None:
            result.append(None)
            continue
        if (not isinstance(source, list) or len(source) != len(rows)
                or any(not isinstance(row, list) or len(row) != len(rows[index])
                       for index, row in enumerate(source))):
            raise ValueError('RTF table formatting evidence does not match its physical cells')
        converted = []
        for row in source:
            converted_row = []
            for cell in row:
                if not isinstance(cell, dict) or cell.get('format_status') == 'unresolved':
                    raise ValueError('RTF table cell formatting is unresolved; controlled rebuild stopped')
                style = {}
                if 'bg_color_idx' in cell:
                    style['bg_color_idx'] = cell['bg_color_idx']
                if 'paragraphs' in cell:
                    converted_paragraphs = []
                    for paragraph in cell['paragraphs']:
                        alignment = RTF_ALIGNMENTS.get(paragraph.get('alignment'))
                        if alignment is None:
                            raise ValueError('RTF table paragraph alignment is unresolved')
                        runs = []
                        for run in paragraph.get('runs', []):
                            runs.append({key: run[key] for key in ('text', 'bold', 'size_pt', 'color_idx')
                                         if key in run})
                        converted_paragraphs.append({'align': alignment, 'runs': runs})
                    style['paragraphs'] = converted_paragraphs
                converted_row.append(style)
            converted.append(converted_row)
        result.append(converted)
    return result


def remap_rtf_colors(original, paragraph_runs, cell_styles):
    """Retain builder defaults and map source palette RGBs to safe output indexes."""
    source_palette = original.get('color_table', [])
    references = set()
    for runs in paragraph_runs:
        references.update(run.get('color_idx', 0) for run in runs)
    for table in cell_styles:
        if table is None:
            continue
        for row in table:
            for cell in row:
                if cell.get('bg_color_idx', 0):
                    references.add(cell['bg_color_idx'])
                for paragraph in cell.get('paragraphs', []):
                    references.update(run.get('color_idx', 0) for run in paragraph.get('runs', []))
    references.discard(0)
    colors = list(DEFAULT_COLOR_TABLE)
    color_indexes = {color: index + 1 for index, color in enumerate(colors)}
    source_to_target = {0: 0}
    for source_index in sorted(references):
        if (type(source_index) is not int or source_index < 1
                or source_index > len(source_palette)):
            raise ValueError('RTF color reference is unavailable in the parsed source palette')
        color = source_palette[source_index - 1]
        if (not isinstance(color, (list, tuple)) or len(color) != 3
                or any(type(value) is not int or not 0 <= value <= 255 for value in color)):
            raise ValueError('RTF color reference resolves to an invalid source palette entry')
        color = tuple(color)
        target_index = color_indexes.get(color)
        if target_index is None:
            if len(colors) >= 256:
                raise ValueError('RTF source colors exceed the supported rebuild palette size')
            colors.append(color)
            target_index = len(colors)
            color_indexes[color] = target_index
        source_to_target[source_index] = target_index

    def remap(index):
        return source_to_target.get(index, 0)

    for runs in paragraph_runs:
        for run in runs:
            if run.get('color_idx', 0):
                run['color_idx'] = remap(run['color_idx'])
    for table in cell_styles:
        if table is None:
            continue
        for row in table:
            for cell in row:
                if cell.get('bg_color_idx', 0):
                    cell['bg_color_idx'] = remap(cell['bg_color_idx'])
                for paragraph in cell.get('paragraphs', []):
                    for run in paragraph.get('runs', []):
                        if run.get('color_idx', 0):
                            run['color_idx'] = remap(run['color_idx'])
    return colors if references else None
