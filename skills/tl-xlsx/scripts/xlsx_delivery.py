"""Additive CLI delivery metadata; never change primary success or calculation status."""
from collections import defaultdict
from pathlib import Path
from _artifact_runtime.archive_delivery import archive_delivery, archive_user_message, archive_user_notice, validate_input_path, validate_output_path, validate_delivery_output

MAX_DIAGNOSTIC_SAMPLES = 12


def compact_issues(issues, limit=MAX_DIAGNOSTIC_SAMPLES):
    """Group issues by (code, sheet) and return (sampled, summary, omitted_count)."""
    if not issues:
        return [], [], 0
    groups = defaultdict(list)
    for item in issues:
        if isinstance(item, dict):
            key = (item.get('code'), item.get('sheet'))
        else:
            key = (str(item), None)
        groups[key].append(item)
    summary = []
    for (code, sheet), items in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0][0] or '', kv[0][1] or '')):
        entry = {'code': code, 'count': len(items)}
        if sheet is not None:
            entry['sheet'] = sheet
        summary.append(entry)
    if len(issues) <= limit:
        return list(issues), summary, 0
    sampled = []
    seen = set()
    ordered_keys = [(entry['code'], entry.get('sheet')) for entry in summary]
    for key in ordered_keys:
        if len(sampled) >= limit:
            break
        first = groups[key][0]
        sampled.append(first)
        seen.add(id(first))
    for item in issues:
        if len(sampled) >= limit:
            break
        if id(item) not in seen:
            sampled.append(item)
            seen.add(id(item))
    return sampled, summary, len(issues) - len(sampled)


def compact_write_receipt(result):
    """Return a concise write receipt for clean CLI completions."""
    delivery = result.get('delivery') if isinstance(result.get('delivery'), dict) else {}
    receipt = {
        'status': result.get('status'),
        'output': result.get('output'),
        'archive_status': delivery.get('archive_status', 'unknown'),
        'archive_user_notice': delivery.get('archive_user_notice', ''),
    }
    warnings = list(delivery.get('warnings') or [])
    if warnings:
        receipt['warnings'] = warnings
    if result.get('issues_summary'):
        receipt['issues_summary'] = result['issues_summary']
    elif result.get('issues'):
        _, summary, _ = compact_issues(result['issues'])
        receipt['issues_summary'] = summary
    if result.get('omitted_count'):
        receipt['omitted_count'] = result['omitted_count']
    return receipt


def validate_cli_paths(arguments):
    """Validate all file arguments of supported write CLIs before reading or writing."""
    inputs = [getattr(arguments, field, None) for field in
              ('input', 'left', 'right', 'spec', 'appearance', 'query', 'daily')]
    inputs = [validate_input_path(Path(value)) for value in inputs if value is not None]
    for field in ('output', 'xlsx'):
        value = getattr(arguments, field, None)
        if value is not None:
            output = validate_delivery_output(value, protected_inputs=inputs)
            if output.exists():
                raise ValueError('Output already exists; choose a new filename')


def finish_delivery(result, output, protected_inputs=()):
    """Archive only the just-written final file; existing inputs are never owned temps."""
    try:
        delivery = archive_delivery([output], [Path(p) for p in protected_inputs if p is not None])
    except Exception as exc:
        delivery = {'archive_contract': 'archive-delivery-v2', 'archive_status': 'failed',
                    'requested_count': 1, 'completed_count': 0, 'failed_count': 1,
                    'reason_code': 'archive_exception', 'files': [], 'warnings': [str(exc)]}
        delivery['archive_message'] = archive_user_message(delivery)
        delivery['archive_user_notice'] = archive_user_notice(delivery)
    result['delivery'] = delivery
    return result
