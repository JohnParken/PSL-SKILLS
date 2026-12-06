"""Pure helpers for slicing RTF cell style evidence to retained cell text."""


def build_cell_format(cell_text, paragraphs, definitions, cell_index, character_format):
    """Return style evidence normalized to the visible cell text without mutating inputs."""
    format_item = {}
    if cell_index < len(definitions):
        background = definitions[cell_index].get('bg_color_idx', 0)
        if background:
            format_item['bg_color_idx'] = background

    full_text = '\n'.join(
        ''.join(run.get('text', '') for run in paragraph.get('runs', []))
        for paragraph in paragraphs
    )
    normalized_text = full_text.strip()
    start = len(full_text) - len(full_text.lstrip()) if normalized_text else len(full_text)
    stop = len(full_text.rstrip()) if normalized_text else start
    position = 0
    sliced_paragraphs = []
    for paragraph in paragraphs:
        paragraph_runs = []
        paragraph_text = ''.join(run.get('text', '') for run in paragraph.get('runs', []))
        # Newlines inside a run are soft line breaks, not paragraph boundaries.
        keep_paragraph = start < stop and position <= stop and position + len(paragraph_text) >= start
        for run in paragraph.get('runs', []):
            run_text = run.get('text', '')
            left = max(start - position, 0)
            right = min(stop - position, len(run_text))
            if keep_paragraph and left < right:
                paragraph_runs.append({**run, 'text': run_text[left:right]})
            elif keep_paragraph and not run_text and not paragraph_text:
                paragraph_runs.append(dict(run))
            position += len(run_text)
        if keep_paragraph:
            if not paragraph_runs and not paragraph_text:
                paragraph_runs = [{'text': '', **character_format}]
            sliced_paragraphs.append({**paragraph, 'runs': paragraph_runs})
        position += 1

    if paragraphs and full_text.strip() == cell_text:
        format_item['paragraphs'] = sliced_paragraphs
    elif paragraphs:
        format_item['format_status'] = 'unresolved'
    return format_item
