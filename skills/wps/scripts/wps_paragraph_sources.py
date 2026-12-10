"""Bounded logical MS-DOC paragraph CP ranges, independent of rendering.

Ranges use UTF-16 code units within the stored story, NOT physical WordDocument
byte offsets, effective visual layout, or an offset into rendered/filtered text.
"""

MAX_PARAGRAPHS = 100000
MAX_UNITS = 8 * 1024 * 1024


def paragraph_cp_ranges(text, cp_start, *, max_paragraphs=MAX_PARAGRAPHS, delimiters='\r'):
    if not isinstance(text, str) or type(cp_start) is not int or cp_start < 0:
        raise ValueError('Expected stored story text and nonnegative CP start')
    if type(max_paragraphs) is not int or not 0 <= max_paragraphs <= MAX_PARAGRAPHS:
        raise ValueError('Invalid paragraph range budget')
    results = []
    start = cursor = cp_start
    for char in text:
        cursor += 2 if ord(char) > 0xFFFF else 1
        if cursor - cp_start > MAX_UNITS:
            raise ValueError('Stored story CP budget exceeded')
        if char in delimiters:
            if len(results) >= max_paragraphs:
                raise ValueError('Paragraph CP range budget exceeded')
            results.append({'index': len(results), 'cp_start': start,
                            'cp_end': cursor, 'text_cp_end': cursor - 1})
            start = cursor
    if start < cursor:
        if len(results) >= max_paragraphs:
            raise ValueError('Paragraph CP range budget exceeded')
        results.append({'index': len(results), 'cp_start': start,
                        'cp_end': cursor, 'text_cp_end': cursor})
    return results


def table_paragraph_indexes(text, rows):
    """Return zero-based paragraph indexes wholly inside verified binary rows."""
    spans = iter(sorted((row['source']['cp_start'], row['source']['cp_end']) for row in rows))
    span = next(spans, None)
    indexes = set()
    for paragraph in paragraph_cp_ranges(text, 0):
        start = paragraph['cp_start']
        while span is not None and span[1] <= start:
            span = next(spans, None)
        if span is None:
            break
        if span[0] <= start and paragraph['text_cp_end'] <= span[1]:
            indexes.add(paragraph['index'])
    return indexes
