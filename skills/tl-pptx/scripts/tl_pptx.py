"""Standalone, bounded SVG-to-native-PPTX entry point."""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import hashlib
import importlib.metadata
import io
import json
import math
import os
from pathlib import Path
import sys
import secrets
from xml.parsers import expat

SCRIPT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_ROOT))

from tl_guard import (ContractError, MAX_SLIDES, MAX_TOTAL_BYTES, bare_name,
                      publish_exclusive, read_local, validate_svg)
from pptx_ai_notice import AiNoticeError, add_ai_notice

API_VERSION = '1.0'
CLI_INSPECT_OUTPUT_LIMIT = 32 * 1024
COMPACT_WRITE_COMMANDS = ('convert', 'build', 'rebuild', 'quick')


class ArgumentError(ValueError):
    """A machine-readable command argument error."""


class JsonArgumentParser(argparse.ArgumentParser):
    """Keep usage errors in the single-JSON output contract."""

    def error(self, message):
        raise ArgumentError(message)


def deployment_versions():
    """Verify the seven approved direct distributions against their exact pins."""
    pins = {
        'Pillow': '12.2.0', 'XlsxWriter': '3.2.9', 'typing-extensions': '4.14.0',
        'lxml': '6.0.4', 'PyYAML': '6.0.2', 'PyMuPDF': '1.24.2', 'python-pptx': '1.0.2',
    }
    actual = {}
    for name, expected in pins.items():
        try:
            actual[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            raise ContractError(f'{name}=={expected} is required but not installed') from None
        if actual[name] != expected:
            raise ContractError(f'{name}=={expected} is required; installed {actual[name]}')
    return actual


def environment_check(write=False, require_deployment=True):
    """Check only actual dependencies and optionally task-root write access."""
    from tl_workspace import check_task_root
    check_task_root()
    if sys.version_info < (3, 10):
        raise ContractError('Python >=3.10 is required')
    expected = SCRIPT_ROOT / '.venv' / 'bin' / 'python'
    if require_deployment and (not os.access(expected, os.X_OK)
                               or Path(sys.executable).parent.resolve() != expected.parent.resolve()):
        raise ContractError('Use the deployment-provided scripts/.venv/bin/python; no fallback is permitted')
    if expat.version_info < (2, 6, 0):
        raise ContractError('Bundled Expat >=2.6.0 is required')
    versions = deployment_versions()
    if not hasattr(os, 'O_NOFOLLOW'):
        raise ContractError('No-follow file operations are required')
    from tl_capabilities import capability_status
    result = {'status': 'environment-ok', 'api_version': API_VERSION,
              'optional_capabilities': capability_status(),
              'dependencies': versions, 'task_write_check': 'not_requested',
              'artifact_validation': 'not_run'}
    if write:
        name = f'tl-pptx-probe-{secrets.token_hex(16)}.tmp'
        descriptor = os.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        identity = os.fstat(descriptor)
        try:
            os.write(descriptor, b'tl-pptx-check')
            os.lseek(descriptor, 0, os.SEEK_SET)
            if os.read(descriptor, 64) != b'tl-pptx-check':
                raise ContractError('Task write/read probe failed')
        finally:
            os.close(descriptor)
            current = os.stat(name, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino):
                raise ContractError('Probe identity changed; cleanup incomplete')
            os.unlink(name)
        result['task_write_check'] = 'passed'
    return result


def _write_inspect_stdout(response):
    """Write inspect JSON as exact UTF-8 bytes when stdout exposes a binary stream."""
    binary = getattr(sys.stdout, 'buffer', None)
    if binary is not None:
        binary.write(response.encode('utf-8'))
        binary.flush()
    else:
        sys.stdout.write(response)


def workspace_read(workspace, member, offset, workspace_sha256, budget):
    """Return a lossless slice whose complete JSON fits the requested byte budget."""
    from tl_roundtrip import authoring_member
    if not 512 <= budget <= CLI_INSPECT_OUTPUT_LIMIT or offset < 0:
        raise ArgumentError('Use a nonnegative offset and a 512..32768 byte budget')
    if offset and not workspace_sha256:
        raise ArgumentError('Continuation requires the workspace SHA-256 from the first response')
    digest, _, payload = authoring_member(workspace, member)
    if workspace_sha256 is not None and workspace_sha256 != digest:
        raise ContractError('Workspace changed; restart authoring inspection from offset zero')
    content = payload.decode('utf-8')
    if offset > len(content):
        raise ArgumentError('Offset exceeds the authoring SVG character count')

    def page(end):
        return {'status': 'ok', 'api_version': API_VERSION, 'workspace_sha256': digest,
                'member': member, 'offset': offset, 'content': content[offset:end],
                'next_offset': end if end < len(content) else None}

    def fits(result):
        return len(json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) + 1 <= budget

    low, high = offset, min(len(content), offset + budget)
    # Test the finite endpoint separately: a null cursor can be shorter than a
    # numeric one and therefore need not satisfy the search's monotonicity.
    last = page(high)
    if fits(last):
        return last
    while low < high:
        mid = (low + high + 1) // 2
        if fits(page(mid)):
            low = mid
        else:
            high = mid - 1
    result = page(low)
    if low == offset:
        raise ContractError('Authoring SVG response does not fit the requested budget')
    return result


def _delivery_complete(result, output):
    archive = result['archive']
    cleanup = result['cleanup']
    if archive.get('temporary_residuals'):
        cleanup.update(status='incomplete', cleanup_complete=False)
    return (cleanup['cleanup_complete'] and result.get('archive_attempted') is True
            and result.get('final_deliverables') == [output]
            and result.get('archive_verified') is True)


def _validate_conversion_sources(sources):
    if sum(map(len, sources)) > MAX_TOTAL_BYTES:
        raise ContractError('Combined SVG byte budget exceeded')
    checks = [validate_svg(data) for data in sources]
    if sum(item['resource_bytes'] for item in checks) > MAX_TOTAL_BYTES:
        raise ContractError('Combined decoded resource budget exceeded')


def _assemble_conversion_sources(sources, notes=None):
    from tl_assemble import assemble_pptx
    from tl_workspace import private_workspace

    with private_workspace(prefix='tl-pptx-convert-') as workspace:
        root = workspace.resolve()
        staged = []
        for index, data in enumerate(sources, 1):
            target = root / f'slide_{index:02d}.svg'
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(data)
            staged.append(target)
        payload, verification = assemble_pptx(staged, resource_root=Path.cwd(), notes=notes)
    verification.pop('conversion_trace', None)
    return payload, verification


def convert(inputs, output, notes=None, *, ai_notice=False):
    """Validate inputs, snapshot privately, assemble, publish and archive without overwrites."""
    if not isinstance(ai_notice, bool):
        raise ArgumentError('ai_notice must be a boolean')
    from tl_workspace import check_task_root
    check_task_root()
    bare_name(output, '.pptx')
    if not 1 <= len(inputs) <= MAX_SLIDES or len(set(inputs)) != len(inputs):
        raise ContractError('Provide one to fifty distinct SVG files in slide order')
    if os.path.lexists(output):
        raise ContractError("Output already exists; choose a new filename")
    sources = [read_local(name, '.svg') for name in inputs]
    _validate_conversion_sources(sources)
    result, code = _produce_artifact(output, '.pptx', inputs,
                                     lambda: _assemble_conversion_sources(sources, notes),
                                     ai_notice=ai_notice)
    if result['status'] == 'verified':
        result['source_count'] = len(inputs)
    return result, code


def run_artifact(output, suffix, protected, producer, *, cleanup_manifest=None, ai_notice=False):
    """Publish one fully validated artifact, preserving archive failure state."""
    if not isinstance(ai_notice, bool):
        raise ArgumentError('ai_notice must be a boolean')
    if ai_notice and suffix.lower() != '.pptx':
        raise ArgumentError('--ai-notice is only supported for PPTX outputs')
    bare_name(output, suffix)
    if os.path.lexists(output):
        raise ContractError("Output already exists; choose a new filename")
    if cleanup_manifest is not None:
        from tl_roundtrip import require_planned_output
        require_planned_output(output, suffix, cleanup_manifest)
    from tl_workspace import check_task_root
    check_task_root()
    return _produce_artifact(output, suffix, protected, producer,
                             is_intermediate=cleanup_manifest is not None, ai_notice=ai_notice)


def _produce_artifact(output, suffix, protected, producer, *, is_intermediate=False, ai_notice=False):
    """Publish, archive final outputs, and report the cleanup after retiring the workspaces."""
    from archive_delivery import archive_delivery, archive_failure_code, archive_receipt
    from tl_workspace import lifecycle, receipt
    with lifecycle(defer_cleanup=not is_intermediate) as journal:
        try:
            diagnostic_stream = io.StringIO()
            with redirect_stdout(diagnostic_stream):
                payload, verification = producer()
            if ai_notice:
                if suffix.lower() != '.pptx':
                    raise ArgumentError('--ai-notice is only supported for PPTX outputs')
                try:
                    payload, notice_result = add_ai_notice(payload)
                except AiNoticeError as exc:
                    raise ContractError(f'AI notice insertion or verification failed: {exc}') from exc
                verification = dict(verification)
                verification['ai_notice'] = notice_result
            publication = publish_exclusive(output, payload, suffix=suffix)
            result = {'status': 'verified', 'api_version': API_VERSION,
                      'publication': publication, 'validation': verification,
                      'sha256': hashlib.sha256(payload).hexdigest(),
                      'upstream_diagnostics_present': bool(diagnostic_stream.getvalue())}
            if is_intermediate:
                result['archive_status'] = 'not_required'
            else:
                try:
                    result['archive'] = archive_delivery([output], protected_inputs=protected,
                                                         expected_sha256=result['sha256'])
                except Exception as exc:  # Archive errors preserve the verified publication.
                    result['archive'] = {'archive_status': 'failed', 'files': [], 'reason_code': 'archive_exception',
                                         'diagnostic_code': archive_failure_code(exc, 'archive_exception'),
                                         'error_type': type(exc).__name__}
                result.update(archive_receipt(result['archive'], [output], attempted=True,
                                              sha256=result['sha256']))
        except Exception as exc:
            result = {'status': 'error', 'error_type': type(exc).__name__,
                      'message': str(exc)[:1000], 'api_version': API_VERSION}

    result['cleanup'] = receipt(journal)
    if result['status'] == 'error':
        return result, 1
    complete = result['cleanup']['cleanup_complete'] if is_intermediate else _delivery_complete(result, output)
    result['cleanup_complete'] = result['cleanup']['cleanup_complete']
    return result, 0 if complete else 3


def build(manifest_name, output, *, ai_notice=False):
    """Build through complete upstream core using explicit frozen inputs."""
    if not isinstance(ai_notice, bool):
        raise ArgumentError('ai_notice must be a boolean')
    from tl_build import build_package, load_manifest, prepare_build
    prepared = prepare_build(load_manifest(manifest_name))
    return run_artifact(output, '.pptx', [manifest_name, *prepared['snapshots']],
                        lambda: build_package(prepared), ai_notice=ai_notice)


def quick(output, stream, *, ai_notice=False):
    """Compose a small deck from stdin and use the normal native artifact pipeline."""
    if not isinstance(ai_notice, bool):
        raise ArgumentError('ai_notice must be a boolean')
    from tl_quick import LayoutOverflow, compose, read_spec
    bare_name(output, '.pptx')
    if os.path.lexists(output):
        raise ContractError("Output already exists; choose a new filename")
    try:
        sources = compose(read_spec(stream))
    except LayoutOverflow as exc:
        return {'status': 'error', 'error_type': type(exc).__name__, 'message': str(exc),
                'layout_warnings': [exc.warning], 'api_version': API_VERSION}, 1
    _validate_conversion_sources(sources)
    return run_artifact(output, '.pptx', (), lambda: _assemble_conversion_sources(sources),
                        ai_notice=ai_notice)


def rebuild(manifest_name, output, *, ai_notice=False):
    """Restore a native workspace with explicit edits and page plan."""
    if not isinstance(ai_notice, bool):
        raise ArgumentError('ai_notice must be a boolean')
    from tl_build import load_manifest
    from tl_roundtrip import rebuild_workspace
    manifest = load_manifest(manifest_name)
    if set(manifest) - {'workspace', 'edits', 'page_plan', 'notes', 'animation_config'}:
        raise ContractError('Unknown rebuild manifest field')
    workspace = manifest.get('workspace')
    bare_name(workspace, '.zip')
    edits = manifest.get('edits', {})
    if not isinstance(edits, dict):
        raise ContractError('Edits must be an authoring-name to task-filename mapping')
    protected = [manifest_name, workspace, *edits.values()]
    if manifest.get('page_plan'):
        protected.append(manifest['page_plan'])
    return run_artifact(output, '.pptx', protected,
                        lambda: rebuild_workspace(workspace, edits=edits, page_plan=manifest.get('page_plan'),
                                                  notes=manifest.get('notes'),
                                                  animation_config=manifest.get('animation_config')),
                        ai_notice=ai_notice)


def template_operation(args):
    """Route template bundles without bypassing their retained integrity gate."""
    from tl_templates import (apply_template_bundles, create_template, import_template,
                              preview_template, register_template_bundle)
    if args.command == 'template-import':
        return run_artifact(args.output, '.zip', [args.input], lambda: import_template(args.input))
    if args.command == 'template-preview':
        return run_artifact(args.output, '.pptx', [args.input], lambda: preview_template(args.input))
    if args.command == 'template-apply':
        return run_artifact(args.output, '.zip', [args.project, *args.templates],
                            lambda: apply_template_bundles(args.project, args.templates))
    operation = create_template if args.command == 'template-create' else register_template_bundle
    return run_artifact(args.output, '.zip', [args.input],
                        lambda: operation(args.input, kind=args.kind, template_id=args.template_id))


def select_assets(manifest_name, output):
    """Materialize only explicitly selected IDs from known offline packs."""
    from tl_assetpacks import select_asset_packs
    from tl_build import load_manifest
    manifest = load_manifest(manifest_name)
    if set(manifest) != {'requests'} or not isinstance(manifest['requests'], list):
        raise ContractError('Asset manifest requires only a requests list')
    requests = manifest['requests']
    if any(not isinstance(item, dict) or not isinstance(item.get('pack'), str) for item in requests):
        raise ContractError('Each asset selection requires a pack filename')
    return run_artifact(output, '.zip', [manifest_name, *[item['pack'] for item in requests]],
                        lambda: select_asset_packs(requests))


def text_outline_operation(manifest_name, output):
    """Turn explicitly requested, authorized simple text into native shape paths."""
    from tl_build import load_manifest
    from tl_text_outline import outline_text
    spec = load_manifest(manifest_name)
    if not isinstance(spec, dict) or not isinstance(spec.get('font'), str):
        raise ContractError('text-outline requires a JSON object and explicit authorized font')
    def produce():
        payload = outline_text(spec)
        validate_svg(payload)
        return payload, {'representation': 'editable_shape_paths_not_text',
                         'typography': 'simple_per_glyph_no_shaping',
                         'font_license_verification': 'operator_attestation'}
    return run_artifact(output, '.svg', [manifest_name, spec['font']], produce)


def boolean_operation(svg_name, manifest_name, output):
    """Publish standalone root-coordinate Boolean paths, never replace source."""
    from tl_build import load_manifest
    from tl_geometry import boolean_document
    manifest = load_manifest(manifest_name)
    fonts = manifest.get('fonts', [])
    if not isinstance(fonts, list) or any(not isinstance(name, str) for name in fonts):
        raise ContractError('Fonts must be explicit task-root filenames')
    return run_artifact(output, '.svg', [svg_name, manifest_name, *fonts],
                        lambda: boolean_document(svg_name, manifest))


def _finite_number(value, flag, *, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ArgumentError(f'{flag} must be a finite number')
    if (low is not None and value < low) or (high is not None and value > high):
        raise ArgumentError(f'{flag} must be between {low} and {high}')
    return float(value)


def summarize_svg_issues(validation):
    """Retain severity and page locators; group legacy prose into bounded diagnostic codes."""
    from collections import Counter
    from collections import defaultdict
    groups = Counter()
    sampled = Counter()
    samples = defaultdict(list)

    def take(severity, message, page=None):
        code = 'cross_page_viewbox' if page is None else 'svg_' + severity
        for marker, family in (
            ('root viewBox is required', 'missing_viewbox'),
            ('Quick roster declares no deck language', 'missing_deck_language'),
            ('Invalid native payload reference', 'invalid_native_payload'),
            ('Failed to read file', 'read_error'),
        ):
            if marker in message:
                code = severity + '_' + family
                break
        key = (severity, code)
        groups[key] += 1
        if sampled[key] < 2 and sum(sampled.values()) < 12:
            sampled[key] += 1
            samples[key].append({'page': page, 'message': str(message)[:180]})
            return True
        return False

    for page_number, page in enumerate(validation['pages'], start=1):
        if len(validation['pages']) > 1:
            page.pop('info', None)
        for severity in ('error', 'warning'):
            field = severity + 's'
            page[field] = [message[:180] for message in page[field] if take(severity, message, page_number)]
    for message in validation['cross_page_errors']:
        take('error', message)
    validation['issues_summary'] = {
        'count': sum(groups.values()), 'omitted_count': sum(groups.values()) - sum(sampled.values()),
        'groups': {code: {'severity': severity, 'count': count, 'samples': samples[(severity, code)],
                          'omitted_count': count - sampled[(severity, code)]}
                   for (severity, code), count in groups.items()},
    }
    if len(validation['pages']) == 1:
        validation.update(validation['pages'][0])


def svg_check_operation(inputs, *, quick=False, verbose=False):
    """Run bounded read-only SVG quality inspection for 1..50 pages inside one private workspace."""
    from xml.etree import ElementTree as ET
    from svg_quality.checker import SVGQualityChecker
    from tl_workspace import check_task_root, lifecycle, private_workspace, receipt
    if isinstance(inputs, str):
        inputs = [inputs]
    if not 1 <= len(inputs) <= MAX_SLIDES or len(set(inputs)) != len(inputs):
        raise ContractError('Provide one to fifty distinct SVG files in slide order')
    check_task_root()
    sources = [read_local(name, '.svg') for name in inputs]
    if sum(map(len, sources)) > MAX_TOTAL_BYTES:
        raise ContractError('Combined SVG byte budget exceeded')
    checks = [validate_svg(data) for data in sources]
    if sum(item['resource_bytes'] for item in checks) > MAX_TOTAL_BYTES:
        raise ContractError('Combined decoded resource budget exceeded')
    viewboxes = [' '.join((ET.fromstring(data).get('viewBox') or '').split()) for data in sources]
    cross_errors = []
    if len(inputs) > 1 and any(vb != viewboxes[0] for vb in viewboxes[1:]):
        cross_errors.append(f'SVG viewBox mismatch across pages: expected {viewboxes[0]!r}')
    pages = []
    with lifecycle() as journal:
        with private_workspace(prefix='tl-pptx-svgcheck-') as workspace:
            root = workspace.resolve()
            staged = []
            for name, data in zip(inputs, sources):
                target = root / name
                descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(descriptor, 'wb') as handle:
                    handle.write(data)
                staged.append((name, target))
            with redirect_stdout(io.StringIO()):
                checker = SVGQualityChecker(quick_generate=quick)
                for name, target in staged:
                    report = checker.check_file(str(target))
                    report.pop('path', None)
                    report['file'] = name
                    pages.append(report)
    validation = {
        'passed': all(page['passed'] for page in pages) and not cross_errors,
        'page_count': len(pages),
        'cross_page_viewbox_consistent': not cross_errors,
        'cross_page_errors': cross_errors,
        'pages': pages,
    }
    if not verbose:
        summarize_svg_issues(validation)
    elif len(pages) == 1:
        validation.update(pages[0])
    return {'status': 'verified', 'api_version': API_VERSION,
            'validation': validation, 'cleanup': receipt(journal)}, 0


_MEASURE_FIELDS = frozenset({
    'id', 'text', 'size', 'max_width', 'family', 'weight',
    'letter_spacing', 'include_headroom', 'x', 'y', 'dy', 'anchor',
})
_MEASURE_WEIGHTS = frozenset({
    'normal', 'bold', '100', '200', '300', '400', '500', '600', '700', '800', '900',
})


def _measure_one(spec, *, measure_text, text_box, wrap_text):
    unknown = set(spec) - _MEASURE_FIELDS
    if unknown:
        raise ArgumentError(f'Unknown text-measure field: {", ".join(sorted(unknown))}')
    text = spec.get('text')
    if not isinstance(text, str) or not text or len(text) > 100000:
        raise ArgumentError('TEXT must contain 1 to 100000 characters')
    size = _finite_number(spec.get('size'), 'size', low=1, high=512)
    family = spec.get('family', 'Calibri')
    if not isinstance(family, str) or not family or len(family) > 256:
        raise ArgumentError('family must be a non-empty bounded string')
    weight = spec.get('weight', 'normal')
    if not isinstance(weight, str) or weight not in _MEASURE_WEIGHTS:
        raise ArgumentError('Unsupported font weight')
    spacing = _finite_number(spec.get('letter_spacing', 0.0), 'letter_spacing', low=-100, high=500)
    include_headroom = spec.get('include_headroom', True)
    if type(include_headroom) is not bool:
        raise ArgumentError('include_headroom must be a boolean')
    x_raw, y_raw = spec.get('x'), spec.get('y')
    if (x_raw is None) != (y_raw is None):
        raise ArgumentError('x and y must be supplied together')
    anchor = spec.get('anchor', 'start')
    if anchor not in {'start', 'middle', 'end'}:
        raise ArgumentError('anchor must be start, middle or end')
    style = dict(size=size, family=family, weight=weight,
                 letter_spacing=spacing, include_headroom=include_headroom)
    single_width = round(measure_text(text, **style), 2)
    measurement = {'single_line_width': single_width, 'size': size, 'family': family,
                   'weight': weight, 'include_headroom': include_headroom}
    if 'id' in spec:
        ident = spec['id']
        if not isinstance(ident, str) or not ident or len(ident) > 128:
            raise ArgumentError('id must be bounded non-empty text')
        measurement['id'] = ident
    dy_raw = spec.get('dy')
    dy_value = _finite_number(dy_raw, 'dy', low=1, high=2000) if dy_raw is not None else round(size * 1.35, 2)
    max_width_raw = spec.get('max_width')
    if max_width_raw is not None:
        max_width = _finite_number(max_width_raw, 'max_width', low=1, high=100000)
        lines, widths, oversized = wrap_text(text, max_width=max_width, **style)
        measurement.update({
            'max_width': max_width, 'dy': dy_value, 'lines': lines,
            'line_widths': [round(value, 2) for value in widths],
            'line_count': len(lines),
            'estimated_height': round((len(lines) - 1) * dy_value + 1.2 * size, 2),
            'oversized_tokens': [{'token': token, 'width': round(width, 2)} for token, width in oversized],
        })
        box_width = max(widths) if widths else 0.0
        line_count = len(lines)
    else:
        box_width = single_width
        line_count = 1
    if x_raw is not None:
        x_val = _finite_number(x_raw, 'x', low=-100000, high=100000)
        y_val = _finite_number(y_raw, 'y', low=-100000, high=100000)
        bounds = text_box(x=x_val, baseline_y=y_val, size=size, lines=line_count,
                          dy=dy_value, width=box_width, anchor=anchor)
        measurement['bounds'] = {key: round(value, 2) for key, value in bounds.items()}
    return measurement


def text_measure_operation(args):
    """Estimate offline text width, greedy wrapping and bounds for one string or batch manifest."""
    from text_measure import measure_text, text_box, wrap_text
    helpers = dict(measure_text=measure_text, text_box=text_box, wrap_text=wrap_text)
    if args.manifest is not None:
        if args.text is not None or args.size is not None:
            raise ArgumentError('--manifest cannot be combined with positional TEXT or --size')
        from tl_build import load_manifest
        manifest = load_manifest(args.manifest)
        if set(manifest) - {'defaults', 'items'} or not isinstance(manifest.get('items'), list):
            raise ArgumentError('text-measure manifest requires an items list and optional defaults')
        defaults = manifest.get('defaults', {})
        if not isinstance(defaults, dict) or 'id' in defaults or 'text' in defaults:
            raise ArgumentError('text-measure defaults must be an object without id/text')
        items = manifest['items']
        if not 1 <= len(items) <= 500 or any(not isinstance(item, dict) for item in items):
            raise ArgumentError('text-measure manifest requires 1 to 500 item objects')
        results = [_measure_one({**defaults, **item}, **helpers) for item in items]
        return {'status': 'verified', 'api_version': API_VERSION,
                'count': len(results), 'measurements': results}, 0
    if args.text is None or args.size is None:
        raise ArgumentError('Provide TEXT with --size, or pass --manifest MANIFEST.json')
    spec = {
        'text': args.text, 'size': args.size, 'family': args.family, 'weight': args.weight,
        'letter_spacing': args.letter_spacing, 'include_headroom': not args.no_headroom,
        'max_width': args.max_width, 'x': args.x, 'y': args.y, 'dy': args.dy, 'anchor': args.anchor,
    }
    return {'status': 'verified', 'api_version': API_VERSION,
            'measurement': _measure_one(spec, **helpers)}, 0


def main(argv=None):
    """Return one JSON result for success, controlled failure and argument errors."""
    parser = JsonArgumentParser(description='Create editable PPTX from validated SVG pages')
    sub = parser.add_subparsers(dest='command', required=True)
    check_parser = sub.add_parser('check')
    check_parser.add_argument('--write', action='store_true')
    conversion = sub.add_parser('convert')
    conversion.add_argument('output')
    conversion.add_argument('inputs', nargs='+')
    advanced = sub.add_parser('build')
    advanced.add_argument('output')
    advanced.add_argument('manifest')
    quick_deck = sub.add_parser('quick', help='create cover and native-table slides from stdin JSON')
    quick_deck.add_argument('output')
    for command in ('analyze', 'import'):
        operation = sub.add_parser(command)
        operation.add_argument('output')
        operation.add_argument('input')
        operation.add_argument('--cleanup-manifest', help='publish a registered temporary file without archiving')
    restoration = sub.add_parser('rebuild')
    restoration.add_argument('output')
    restoration.add_argument('manifest')
    workspace_reader = sub.add_parser('workspace-read', help='read one flat authoring SVG as bounded UTF-8 JSON')
    workspace_reader.add_argument('workspace')
    workspace_reader.add_argument('member')
    workspace_reader.add_argument('--offset', type=int, default=0)
    workspace_reader.add_argument('--workspace-sha256')
    workspace_reader.add_argument('--max-output-bytes', type=int, default=16 * 1024)
    workspace_copy = sub.add_parser('workspace-copy', help='copy one flat authoring SVG to a registered draft')
    workspace_copy.add_argument('workspace')
    workspace_copy.add_argument('member')
    workspace_copy.add_argument('output')
    workspace_copy.add_argument('--cleanup-manifest', required=True)
    for command in ('template-import', 'template-preview', 'template-create', 'template-register'):
        operation = sub.add_parser(command)
        operation.add_argument('output')
        operation.add_argument('input')
        if command in ('template-create', 'template-register'):
            operation.add_argument('--kind', choices=('brand', 'style', 'layout', 'deck'), required=True)
            operation.add_argument('--template-id', required=True)
    applying = sub.add_parser('template-apply')
    applying.add_argument('output')
    applying.add_argument('project')
    applying.add_argument('templates', nargs='+')
    catalog = sub.add_parser('asset-query')
    catalog.add_argument('input')
    catalog.add_argument('--query', default='')
    catalog.add_argument('--limit', type=int, default=50)
    catalog.add_argument('--offset', type=int, default=0)
    selection = sub.add_parser('asset-select')
    selection.add_argument('output')
    selection.add_argument('manifest')
    letters = sub.add_parser('text-outline')
    letters.add_argument('output')
    letters.add_argument('manifest')
    geometry = sub.add_parser('boolean')
    geometry.add_argument('output')
    geometry.add_argument('input')
    geometry.add_argument('manifest')
    svg_check = sub.add_parser('svg-check')
    svg_check.add_argument('inputs', nargs='+')
    svg_check.add_argument('--quick', action='store_true')
    for name in (*COMPACT_WRITE_COMMANDS, 'svg-check'):
        sub.choices[name].add_argument('--verbose', action='store_true')
    for name in ('convert', 'build', 'quick', 'rebuild'):
        sub.choices[name].add_argument(
            '--ai-notice', action='store_true',
            help='Add and verify one visible AI notice text shape on every slide before publication',
        )
    inspector = sub.add_parser('inspect')
    inspector.add_argument('input')
    inspector.add_argument('--summary', action='store_true')
    inspector.add_argument('--slides', default=None)
    inspector.add_argument('--notes', choices=('include', 'omit'), default='include')
    inspector.add_argument('--max-output-bytes', type=int, default=None)
    inspector.add_argument('--cursor', default=None)
    inspector.add_argument('--within-slide', action='store_true')
    inspector.add_argument('--allow-office-compat', action='store_true',
                           help='Explicitly enable read-only Office compatibility relaxations (now default for inspect)')
    inspector.add_argument('--strict', action='store_true',
                           help='Disable default Office compatibility relaxations during read-only inspection')
    measure = sub.add_parser('text-measure')
    measure.add_argument('text', nargs='?', default=None)
    measure.add_argument('--manifest', default=None)
    measure.add_argument('--size', type=float, default=None)
    measure.add_argument('--max-width', type=float, default=None)
    measure.add_argument('--family', default='Calibri')
    measure.add_argument('--weight', default='normal',
                         choices=('normal', 'bold', '100', '200', '300', '400', '500', '600', '700', '800', '900'))
    measure.add_argument('--letter-spacing', type=float, default=0.0)
    measure.add_argument('--no-headroom', action='store_true')
    measure.add_argument('--x', type=float, default=None)
    measure.add_argument('--y', type=float, default=None)
    measure.add_argument('--dy', type=float, default=None)
    measure.add_argument('--anchor', choices=('start', 'middle', 'end'), default='start')
    args = None
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    command_hint = 'inspect' if raw_argv[:1] == ['inspect'] else None
    try:
        args = parser.parse_args(raw_argv)
        command_hint = args.command
        if (args.command == 'inspect' and args.max_output_bytes is not None
                and args.max_output_bytes > CLI_INSPECT_OUTPUT_LIMIT):
            raise ArgumentError(
                f'--max-output-bytes must not exceed {CLI_INSPECT_OUTPUT_LIMIT}; larger CLI budgets are rejected'
            )
        if args.command == 'check':
            result, code = environment_check(args.write), 0
        elif args.command == 'text-measure':
            environment_check(write=False)
            result, code = text_measure_operation(args)
        elif args.command == 'asset-query':
            from tl_assetpacks import query_asset_pack
            environment_check(write=False)
            result = {'status': 'verified', 'api_version': API_VERSION,
                      'catalog': query_asset_pack(args.input, query=args.query, limit=args.limit, offset=args.offset)}
            code = 0
        elif args.command == 'inspect':
            from tl_inspect import inspect_pptx
            environment_check(write=False)
            result = inspect_pptx(
                args.input,
                api_version=API_VERSION,
                summary=args.summary,
                slides=args.slides,
                notes=args.notes,
                max_output_bytes=args.max_output_bytes,
                cursor=args.cursor,
                within_slide=args.within_slide,
                auto_fragment=not args.within_slide,
                allow_office_compat=not args.strict,
            )
            code = 3 if result['status'] == 'partial' else 0
        elif args.command == 'workspace-read':
            environment_check(write=False)
            result = workspace_read(args.workspace, args.member, args.offset, args.workspace_sha256,
                                    args.max_output_bytes)
            code = 0
        elif args.command == 'svg-check':
            environment_check(write=False)
            result, code = svg_check_operation(args.inputs, quick=args.quick, verbose=args.verbose)
        else:
            environment_check(write=True)
            if args.command == 'text-outline':
                result, code = text_outline_operation(args.manifest, args.output)
            elif args.command == 'boolean':
                result, code = boolean_operation(args.input, args.manifest, args.output)
            elif args.command == 'asset-select':
                result, code = select_assets(args.manifest, args.output)
            elif args.command == 'build':
                result, code = build(args.manifest, args.output, ai_notice=args.ai_notice)
            elif args.command == 'quick':
                result, code = quick(args.output, sys.stdin.buffer, ai_notice=args.ai_notice)
            elif args.command == 'rebuild':
                result, code = rebuild(args.manifest, args.output, ai_notice=args.ai_notice)
            elif args.command == 'workspace-copy':
                from tl_roundtrip import copy_authoring_member
                result, code = copy_authoring_member(args.workspace, args.member, args.output, args.cleanup_manifest)
                result['api_version'] = API_VERSION
            elif args.command.startswith('template-'):
                result, code = template_operation(args)
            elif args.command in ('analyze', 'import'):
                from tl_roundtrip import analyze_pptx, import_workspace
                operation = analyze_pptx if args.command == 'analyze' else import_workspace
                suffix = '.json' if args.command == 'analyze' else '.zip'
                result, code = run_artifact(args.output, suffix, [args.input], lambda: operation(args.input),
                                            cleanup_manifest=args.cleanup_manifest)
            else:
                result, code = convert(args.inputs, args.output, ai_notice=args.ai_notice)
    except ArgumentError as exc:
        result, code = {'status': 'error', 'error_type': 'ArgumentError',
                        'message': str(exc)[:1000], 'api_version': API_VERSION}, 2
    except Exception as exc:  # Keep unexpected library failures in the structured CLI contract.
        result, code = {'status': 'error', 'error_type': type(exc).__name__,
                        'message': str(exc)[:1000], 'api_version': API_VERSION}, 1
    if (code == 0 and getattr(args, 'command', None) in COMPACT_WRITE_COMMANDS
            and not args.verbose and result.get('status') == 'verified'):
        result.pop('archive')
        cleanup = result.pop('cleanup')
        checks = result['validation']
        result['validation'] = {key: checks[key] for key in
                                ('structural_validation', 'visual_validation', 'ai_notice')
                                if key in checks and not (key == 'visual_validation' and checks[key] == 'not_run')}
        if args.command == 'quick':
            result['validation']['slide_count'] = checks['slide_count']
        result['validation'].setdefault('structural_validation', 'passed')
        result.pop('source_count', None)
        result.pop('upstream_diagnostics_present', None)
        result['publication'].pop('bytes', None)
        result['cleanup_complete'] = cleanup['cleanup_complete']
    output_command = getattr(args, 'command', None) or command_hint
    compact = output_command in (*COMPACT_WRITE_COMMANDS, 'inspect', 'workspace-read')
    response = json.dumps(result, ensure_ascii=False, separators=(',', ':') if compact else None) + '\n'
    if output_command == 'inspect' and len(response.encode('utf-8')) > CLI_INSPECT_OUTPUT_LIMIT:
        result = {
            'status': 'error',
            'error_type': 'ContractError',
            'message': (
                f'Inspection JSON exceeded the {CLI_INSPECT_OUTPUT_LIMIT}-byte CLI limit; '
                'narrow the selection or use a smaller page budget'
            ),
            'api_version': API_VERSION,
        }
        code = 1
        response = json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n'
    if output_command in ('inspect', 'workspace-read'):
        _write_inspect_stdout(response)
    else:
        sys.stdout.write(response)
        sys.stdout.flush()
    return code


if __name__ == '__main__':
    raise SystemExit(main())
