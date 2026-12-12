"""Text, layout and receipt projections for the DOCX command."""


def plain_report(result):
    """Project selected records to readable UTF-8 text."""
    lines = []
    for item in result['records']:
        if item['type'] == 'table_row':
            lines.append('\t'.join(cell.get('text', '').replace('\n', ' ') for cell in item['cells']))
        elif item['type'] == 'textbox' and item.get('text'):
            lines.append(item['text'])
        elif item['type'] == 'paragraph' and item.get('text') and 'table_index' not in item:
            lines.append(item['text'])
    return ('\n'.join(lines) + '\n').encode('utf-8')


def layout_report(body, part):
    """Report page geometry errors and local risks visible in saved OOXML."""
    from docx.oxml.ns import qn  # pylint: disable=import-outside-toplevel

    issues = []
    warnings = []
    breaks = [node for node in body.iter(qn('w:br')) if node.get(qn('w:type')) == 'page']
    sections = list(body.iter(qn('w:sectPr')))

    def enabled(node):
        return node is not None and node.get(qn('w:val'), '1') not in ('0', 'false', 'off')

    paragraph_breaks = [node for node in body.iter(qn('w:pageBreakBefore')) if enabled(node)]
    for position, para in enumerate(body.findall(qn('w:p')), 1):
        props = para.find(qn('w:pPr'))
        if props is not None and enabled(props.find(qn('w:pageBreakBefore'))) and any(
            child.get(qn('w:type')) == 'page' for child in para.iter(qn('w:br'))
        ):
            warnings.append({'code': 'paragraph_has_two_page_break_mechanisms', 'paragraph': position})
    for position, table in enumerate(body.findall(qn('w:tbl')), 1):
        rows = table.findall(qn('w:tr'))
        headers = [enabled(row.find(f'./{qn("w:trPr")}/{qn("w:tblHeader")}')) for row in rows]
        if len(rows) > 1 and all(headers):
            warnings.append({'code': 'all_rows_marked_repeat_header', 'table': position})
        elif any(headers) and headers != sorted(headers, reverse=True):
            warnings.append({'code': 'noncontiguous_repeat_headers', 'table': position})
    return issues, {'sections': len(sections), 'explicit_page_breaks': len(breaks),
                    'page_break_before': len(paragraph_breaks), 'warnings': warnings}


def _compact_validation_result(validation):
    """Group and cap audit/validation/pagination issues in place for stdout responses."""
    from tl_layout_audit import compact_audit_issues  # pylint: disable=import-outside-toplevel

    layout = validation.get('layout')
    if isinstance(layout, dict):
        audit = layout.get('audit')
        if isinstance(audit, dict) and audit.get('issues'):
            sampled, summary, omitted = compact_audit_issues(audit['issues'])
            audit['issues_summary'] = summary
            if omitted > 0:
                audit['issues'] = sampled
                audit['omitted_count'] = omitted
        if layout.get('pagination_warnings'):
            sampled, summary, omitted = compact_audit_issues(layout['pagination_warnings'], limit=5)
            layout['pagination_warnings_summary'] = summary
            if omitted > 0:
                layout['pagination_warnings'] = sampled
                layout['omitted_pagination_warnings'] = omitted
    if validation.get('issues'):
        sampled, summary, omitted = compact_audit_issues(validation['issues'])
        validation['issues_summary'] = summary
        if omitted > 0:
            validation['issues'] = sampled
            validation['omitted_count'] = omitted


def compact_write_receipt(receipt):
    """Return a concise write receipt on clean completion."""
    from archive_delivery import archive_receipt  # pylint: disable=import-outside-toplevel
    out = {'status': receipt.get('status'), 'output': receipt.get('output')}
    if (receipt.get('result') or {}).get('ai_notice_verified') is True:
        out['ai_notice_verified'] = True
    if 'cleanup_complete' in receipt:
        out['cleanup_complete'] = receipt['cleanup_complete']
    out.update(archive_receipt(receipt, receipt.get('final_deliverables', []),
                               attempted=receipt.get('archive_attempted'), sha256=receipt.get('sha256')))
    for field in ('reason_code', 'fallback_reason'):
        if receipt.get(field):
            out[field] = receipt[field]
    files = receipt.get('files')
    if isinstance(files, list):
        failures = [
            {'output': item.get('output') or receipt.get('output'),
             'reason_code': item.get('reason_code') or item.get('error_code')}
            for item in files
            if isinstance(item, dict)
            and not (item.get('archive_status') in ('copied', 'already_archived')
                     and item.get('archive_verified') is True)
        ]
        if failures:
            out['archive_failures'] = failures
    warnings = list(receipt.get('warnings') or [])
    if warnings:
        layout_warn = [w for w in warnings if isinstance(w, str) and w.startswith('layout-warning:')]
        if len(layout_warn) > 5:
            other_warn = [w for w in warnings if not (isinstance(w, str) and w.startswith('layout-warning:'))]
            extra = len(layout_warn) - 5
            warnings = other_warn + layout_warn[:5] + [
                f'layout-warning: {extra} further entries; use validate --verbose for full diagnostics'
            ]
        out['warnings'] = warnings
    audit_summary = ((receipt.get('result') or {}).get('layout') or {}).get('audit', {}).get('issues_summary')
    if audit_summary:
        out['issues_summary'] = audit_summary
    return out
