#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Export DOCX documents to WPS-compatible formats (RTF stream or CFB binary) and validate output."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

# Ensure local imports work when script is executed directly or via symlink
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

try:
    from docx_to_wps_rtf import convert_docx_to_rtf_wps
except ImportError:
    convert_docx_to_rtf_wps = None

CFB_SIGNATURE = bytes.fromhex("D0CF11E0A1B11AE1")
ZIP_SIGNATURE = b"PK\x03\x04"
RTF_SIGNATURE = b"{\\rtf1"
WORD_IDENT = 0xA5EC
SUPPORTED_FIB_VERSIONS = {
    0x00C1: "Word 97",
    0x00D9: "Word 2000",
    0x0101: "Word 2002",
    0x010C: "Word 2003",
    0x0112: "Word 2007",
}


def find_soffice(custom_path=None):
    """Locate the soffice / libreoffice executable across explicit override, env, PATH, and system locations."""
    if custom_path:
        if os.path.isfile(custom_path) and os.access(custom_path, os.X_OK):
            return str(Path(custom_path).resolve())
        return None

    env_paths = [os.environ.get("SOFFICE_PATH"), os.environ.get("LIBREOFFICE_PATH")]
    configured_env = [candidate for candidate in env_paths if candidate]
    if configured_env:
        for candidate in configured_env:
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return str(Path(candidate).resolve())
        return None

    which_candidate = shutil.which("soffice") or shutil.which("libreoffice")
    if which_candidate:
        return str(Path(which_candidate).resolve())

    system_candidates = [
        # Linux locations
        "/usr/bin/soffice",
        "/usr/local/bin/soffice",
        "/usr/lib/libreoffice/program/soffice",
        "/opt/libreoffice/program/soffice",
        "/snap/bin/libreoffice",
        # macOS locations
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        str(Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice"),
        # Windows locations
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ]
    for candidate in system_candidates:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return str(Path(candidate).resolve())

    return None


OFFICE_LAUNCH_ERROR = 'Cannot start LibreOffice in this environment. Use --backend rtf with a .wps or .rtf output.'


def check_environment(custom_soffice=None, backend='rtf'):
    """Verify runtime environment, Python version, and backend availability."""
    python_ok = sys.version_info >= (3, 10)
    from wps_task_paths import write_capabilities
    import wps_delivery
    write_capabilities()
    soffice_path = None
    soffice_version = None
    office_ready = False

    if backend == 'libreoffice':
        try:
            soffice_path = find_soffice(custom_soffice)
            if soffice_path:
                proc = subprocess.run([soffice_path, "--headless", "--version"],
                                      capture_output=True, text=True, timeout=15, check=False)
                if proc.returncode == 0:
                    soffice_version = proc.stdout.strip() or "LibreOffice (version text empty)"
                    office_ready = True
                else:
                    soffice_version = f"Error querying version (code {proc.returncode})"
        except OSError:
            soffice_version = OFFICE_LAUNCH_ERROR
        except subprocess.TimeoutExpired:
            soffice_version = "LibreOffice version check timed out"

    backends = ["rtf"]
    if office_ready:
        backends.append("libreoffice")

    # Environment is ok as long as Python is >= 3.10 (RTF backend is always available)
    status = "environment-ok" if python_ok else "unsupported-python"
    return {
        "status": status,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "python_ok": python_ok,
        "backends_available": backends,
        "default_backend": "rtf",
        "soffice_found": bool(soffice_path),
        "soffice_path": soffice_path,
        "soffice_version": soffice_version,
    }


def _inspect_file(path, expected_format=None):
    from wps_access import read_input
    from wps_output_contract import inspect_output_bytes
    try:
        return inspect_output_bytes(read_input(path), path, expected_format)
    except (OSError, ValueError) as exc:
        return {"valid": False, "error": str(exc), "full_format_verified": False}


def inspect_rtf_wps(path: Path, size=None, header=None):
    """Legacy helper; caller-supplied size/header no longer bypass full validation."""
    return _inspect_file(path, 'rtf')


def inspect_cfb_wps(path: Path, size=None, header=None):
    """Legacy helper backed by the bounded CFB and MS-DOC reader."""
    return _inspect_file(path, 'ms_doc_subset')


def inspect_wps_structure(file_path):
    """Inspect a write-side candidate; read_wps remains suffix-independent."""
    return _inspect_file(Path(file_path))


def _prepare_conversion(docx_path, output_path, expected_format):
    from read_wps import read_bytes
    from wps_access import read_input
    from wps_output_contract import require_output_path
    source = Path(docx_path).resolve()
    from wps_task_paths import delivery_filename
    target = delivery_filename(output_path if output_path is not None else source.with_suffix('.wps').name).absolute()
    require_output_path(target, expected_format)
    if source == target or (target.exists() and source.samefile(target)):
        raise ValueError('Output must not overwrite the source document')
    source_bytes = read_input(source)
    payload = read_bytes(source_bytes, reading_mode='standard')
    if payload.get('format') != 'ooxml-word' or payload.get('status') not in ('ok', 'partial'):
        raise ValueError('DOCX conversion requires a readable OOXML Word package, regardless of its suffix')
    return source, target, source_bytes, payload


def _read_marked_binary(data, variants):
    from read_wps import ParseError, read_bytes
    from wps_docx_footer import NOTICE

    options = {'include_related': True, '_footer_notice': (NOTICE, variants)}
    try:
        return read_bytes(data, reading_mode='standard', **options), 'standard'
    except ParseError as exc:
        if str(exc) != 'Inconsistent FIB version/array/extension layout':
            raise
    # LibreOffice can emit a known zero-extension FIB layout. Use the bounded
    # reader's existing compatibility path and keep the partial result.
    payload = read_bytes(data, reading_mode='maximum', **options)
    if not any(item.get('code') == 'fib_extension_absent_compatibility' for item in payload.get('issues', ())):
        raise ValueError('MS-DOC did not match the supported FIB compatibility case')
    return payload, 'maximum'


def _publish_conversion(candidate, target, source, source_bytes, source_payload, expected_format, backend, *,
                        ai_notice=False, footer_variants=()):
    from wps_access import read_input
    from wps_output_contract import inspect_output_bytes, readback_summary
    if candidate.is_symlink() or not candidate.is_file():
        return {'status': 'output-missing', 'error': 'Converter did not create a regular private candidate'}
    data = read_input(candidate)
    payload = None
    readback_mode = 'standard'

    def read_candidate(raw):
        nonlocal payload, readback_mode
        if ai_notice and expected_format == 'ms_doc_subset':
            payload, readback_mode = _read_marked_binary(raw, footer_variants)
        else:
            from read_wps import read_bytes
            payload = read_bytes(raw, reading_mode='standard')
            if ai_notice:
                from wps_ai_notice import clear_verified_footer_omissions
                clear_verified_footer_omissions(payload, raw)
        return payload

    inspection = inspect_output_bytes(data, target, expected_format, reader=read_candidate)
    if not inspection['valid']:
        return {'status': 'structure-invalid', 'error': inspection['error'], 'structure_check': inspection}
    if read_input(source) != source_bytes:
        raise ValueError('Source changed during conversion; publication stopped')
    def main_text(value):
        if value.get('format') == 'rtf':
            parts = []
            for block in value.get('blocks', []):
                if block['type'] == 'paragraph':
                    parts.append(value['paragraphs'][block['index']]['text'])
                else:
                    parts.extend('\t'.join(cell['text'] for cell in row) for row in value['tables'][block['index']]['rows'])
            return '\n'.join(parts)
        return value.get('text', '')
    expected_text = main_text(source_payload)
    if ''.join(expected_text.split()) != ''.join(main_text(payload).split()):
        return {'status': 'content-mismatch', 'error': 'Ordered readable main text differs; target preserved',
                'comparison_scope': 'main-text-with-whitespace-normalized-not-layout'}
    if read_input(source) != source_bytes:
        raise ValueError('Source changed during conversion; publication stopped')
    partial = inspection['partial'] or source_payload['status'] == 'partial'
    from wps_task_paths import output_candidate, write_candidate
    with output_candidate(target, prefix='.tmp_wps_publish_') as (temporary, publish):
        write_candidate(temporary, data)
        publish()
    notice_result = {}
    if ai_notice:
        notice_result['ai_notice_verified'] = True
        if expected_format == 'ms_doc_subset':
            notice_result.update(ai_notice_scope='stored_footer_slots',
                                 ai_notice_layout_verification='not_run', ai_notice_readback_mode=readback_mode)
    return {'status': 'partial' if partial else 'success', **publish.receipt, 'partial': partial, 'backend': backend,
            **notice_result,
            'output_file': str(target), 'file_size': len(data), 'output_format': expected_format,
            'binary_doc': expected_format == 'ms_doc_subset', 'native_wps': False,
            'structure_check': inspection, 'readback': inspection['readback'],
            'source_readback': readback_summary(source_payload), 'layout_verification': 'not_run',
            'source_content_comparison': 'ordered-main-text-matched-whitespace-normalized',
            'full_format_verified': False}


def _conversion_failure(exc, target):
    publication = getattr(exc, 'publication', {})
    if publication and target is not None and publication.get('publication_target') != str(target):
        return {'status': 'error', 'error': str(exc), 'output_written': False,
                'publication_target': str(target), 'publication_outcome': 'not_attempted',
                'cleanup_complete': None, 'cleanup_status': 'unconfirmed_after_staged_failure',
                'intermediate_publication': publication}
    return {'status': 'error', 'error': str(exc), **publication}


def convert_docx_to_wps_libreoffice(docx_path, output_path=None, custom_soffice=None, timeout=120, *, ai_notice=False):
    """Request actual MS-DOC bytes; validate privately before publishing .doc/.wps."""
    from wps_task_paths import delivery_filename
    try:
        delivery_filename(output_path if output_path is not None else Path(docx_path).with_suffix('.wps').name)
    except (ValueError, OSError) as exc:
        return _conversion_failure(exc, None)
    try:
        soffice_path = find_soffice(custom_soffice)
    except OSError:
        return {'status': 'error', 'error': OFFICE_LAUNCH_ERROR, 'returncode': None}
    if not soffice_path:
        return {'status': 'missing-dependency', 'error': 'LibreOffice executable (soffice) not found'}
    try:
        source, target, source_bytes, source_payload = _prepare_conversion(docx_path, output_path, 'ms_doc_subset')
        from wps_task_paths import ACTIVE, TaskTemporaryDirectory
        if ACTIVE.get() is None:
            target.parent.mkdir(parents=True, exist_ok=True)
        with TaskTemporaryDirectory(prefix='.tmp_wps_export_', directory='.' if ACTIVE.get() is not None else target.parent) as workspace:
            private = workspace.path
            candidate = private / (source.stem + '.doc')
            private_source = private / (source.stem + '.docx')
            input_bytes = source_bytes
            footer_variants = ()
            if ai_notice:
                from wps_docx_footer import mark_private_docx, verify_private_docx
                input_bytes = mark_private_docx(source_bytes)
                footer_variants = verify_private_docx(input_bytes)
            private_source.write_bytes(input_bytes)
            command = [soffice_path, '-env:UserInstallation=' + (private / 'profile').as_uri(), '--headless',
                       '--convert-to', 'doc:MS Word 97', '--outdir', str(private), str(private_source)]
            try:
                process = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         text=True, timeout=timeout, check=False)
            except OSError:
                return {'status': 'error', 'error': OFFICE_LAUNCH_ERROR, 'returncode': None}
            execution = {'returncode': process.returncode, 'stdout': process.stdout, 'stderr': process.stderr}
            if process.returncode != 0:
                return {'status': 'conversion-failed', 'error': 'LibreOffice conversion failed', **execution}
            result = _publish_conversion(candidate, target, source, source_bytes, source_payload,
                                         'ms_doc_subset', 'libreoffice', ai_notice=ai_notice,
                                         footer_variants=footer_variants)
            result.update(execution)
            workspace.retain_for_archive(result)
            return result
    except subprocess.TimeoutExpired:
        return {'status': 'timeout', 'error': f'Conversion timed out after {timeout} seconds', 'returncode': None}
    except (OSError, ValueError, RuntimeError) as exc:
        return _conversion_failure(exc, locals().get('target'))


def convert_docx_to_wps_rtf(docx_path, output_path=None, *, ai_notice=False):
    """Create RTF, never publish it with a binary-DOC suffix."""
    if convert_docx_to_rtf_wps is None:
        return {'status': 'error', 'error': 'docx_to_wps_rtf module failed to import'}
    try:
        source, target, source_bytes, source_payload = _prepare_conversion(docx_path, output_path, 'rtf')
        from wps_task_paths import ACTIVE
        options = {'ai_notice': True} if ai_notice else {}
        if ACTIVE.get() is not None:
            # The converter already validates text, raw controls and source
            # identity, then publishes through a confined private candidate.
            result = convert_docx_to_rtf_wps(str(source), target.name, **options)
            result['backend'] = 'rtf'
            return result
        if ACTIVE.get() is None:
            target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.tmp_wps_export_', dir='.' if ACTIVE.get() is not None else target.parent) as directory:
            candidate = Path(directory) / 'candidate.rtf'
            from docx_to_wps_rtf import _convert_docx_to_rtf_candidate
            conversion = _convert_docx_to_rtf_candidate(str(source), str(candidate), **options)
            result = _publish_conversion(candidate, target, source, source_bytes, source_payload,
                                         'rtf', 'rtf', ai_notice=ai_notice)
            if result.get('status') in ('success', 'partial'):
                for key in ('content_validation', 'conversion_issues', 'format_validation', 'source_format_mapping'):
                    if key in conversion:
                        result[key] = conversion[key]
                if conversion.get('partial'):
                    result.update(status='partial', partial=True)
            return result
    except (OSError, ValueError, RuntimeError) as exc:
        return _conversion_failure(exc, locals().get('target'))


def convert_docx_to_wps(docx_path, output_path=None, backend="rtf", custom_soffice=None, timeout=120, *, ai_notice=False):
    """Use suffix-constrained backends; a binary request cannot fall back to RTF."""
    if backend not in ('auto', 'rtf', 'libreoffice'):
        return {'status': 'error', 'error': 'Unknown conversion backend'}
    source = Path(docx_path)
    if not source.is_file():
        return {'status': 'error', 'error': f'Input file not found: {docx_path}'}
    from wps_task_paths import delivery_filename
    try:
        target = delivery_filename(output_path if output_path is not None else source.with_suffix('.wps').name)
    except (ValueError, OSError) as exc:
        return _conversion_failure(exc, None)
    suffix = target.suffix.lower()
    if suffix not in ('.wps', '.rtf', '.doc'):
        return {'status': 'error', 'error': 'Export output must use .wps, .rtf or binary-only .doc'}
    options = {'ai_notice': True} if ai_notice else {}
    if backend == 'libreoffice':
        result = convert_docx_to_wps_libreoffice(source, target, custom_soffice, timeout, **options)
        result.update(backend_requested=backend, fallback_allowed=False)
        return result
    if suffix == '.doc':
        return {'status': 'error', 'error': '.doc requires explicit --backend libreoffice',
                'backend_requested': backend, 'fallback_allowed': False}
    result = convert_docx_to_wps_rtf(source, target, **options)
    if backend == 'auto':
        result.update(backend_requested='auto', fallback_used=False)
    return result


def verify_readback(wps_path, read_wps_script=None, *, publication=None):
    """Run the real reader, using a verified single-link copy when publication pins have a second name."""
    from wps_output_contract import readback_summary
    path = Path(wps_path).resolve()
    if not path.is_file():
        return {'status': 'error', 'error': f'Target file does not exist: {wps_path}'}
    script = Path(__file__).with_name('read_wps.py').resolve()
    if read_wps_script and Path(read_wps_script).resolve() != script:
        return {'status': 'error', 'error': 'Use the bundled read_wps.py for export verification'}
    from read_wps import encode_result, read, read_bytes
    from wps_access import ParseError, read_input
    from wps_task_paths import ACTIVE, TaskPaths, TaskTemporaryDirectory, verify_delivery_output
    access = ACTIVE.get()
    directory = access.root if access is not None else path.parent

    def run_reader(source):
        try:
            details = publication or {}
            mode = details.get('ai_notice_readback_mode', 'standard')
            if details.get('ai_notice_verified') and details.get('output_format') == 'rtf':
                from wps_ai_notice import clear_verified_footer_omissions
                data = read_input(source)
                payload = read_bytes(data, source=str(source), reading_mode=mode)
                clear_verified_footer_omissions(payload, data)
            else:
                payload = read(source, reading_mode=mode)
            encode_result(payload)
        except (ParseError, OSError, ValueError):
            return {'status': 'readback-error', 'error': 'Bundled reader could not verify the output', 'returncode': 1, 'stderr': ''}
        status = payload.get('status') if isinstance(payload, dict) else None
        code = {'ok': 0, 'partial': 3}.get(status, 1)
        result = readback_summary(payload, code)
        result['stderr'] = ''
        return result

    if access is None:
        try:
            scoped = TaskPaths(directory)
        except (OSError, ValueError):
            return {'status': 'readback-error', 'error': 'Cannot safely open the readback directory', 'returncode': None}
        token = ACTIVE.set(scoped)
        try:
            return run_reader(path)
        finally:
            ACTIVE.reset(token)
            os.close(scoped.descriptor)
    try:
        with access.parent(path) as (parent, name):
            original = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except OSError as exc:
        return {'status': 'readback-error', 'error': str(exc)}
    if original.st_nlink == 1:
        return run_reader(path)
    if not isinstance(publication, dict):
        return {'status': 'readback-error', 'error': 'Verified publication evidence is required for linked output'}
    try:
        verify_delivery_output(path, publication)
        expected_digest = publication.get('published_sha256')
        expected_size = publication.get('file_size')
        if not isinstance(expected_digest, str) or type(expected_size) is not int:
            raise ValueError('Verified publication digest is unavailable')
        flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0)
        with access.parent(path) as (parent, name):
            source_fd = os.open(name, flags, dir_fd=parent)
        with os.fdopen(source_fd, 'rb') as stream:
            before = os.fstat(stream.fileno())
            if (before.st_dev, before.st_ino) != tuple(publication.get('published_identity') or ()):
                raise ValueError('Published output identity changed before readback copy')
            data = stream.read(expected_size + 1)
            after = os.fstat(stream.fileno())
            if ((before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                    or len(data) != expected_size or hashlib.sha256(data).hexdigest() != expected_digest):
                raise ValueError('Readback copy differs from verified publication digest')
        verify_delivery_output(path, publication)
        with TaskTemporaryDirectory(prefix='.tmp_wps_readback_', directory='.') as workspace:
            target = workspace.path / path.name
            relative = target.relative_to(directory)
            with access.parent(relative) as (target_parent, target_name):
                descriptor = os.open(target_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o600, dir_fd=target_parent)
                try:
                    with os.fdopen(descriptor, 'wb', closefd=False) as output:
                        output.write(data)
                        output.flush()
                        os.fsync(output.fileno())
                    written = os.fstat(descriptor)
                    named = os.stat(target_name, dir_fd=target_parent, follow_symlinks=False)
                    if (not stat.S_ISREG(written.st_mode) or written.st_nlink != 1
                            or (written.st_dev, written.st_ino) != (named.st_dev, named.st_ino)
                            or written.st_size != expected_size):
                        raise ValueError('Readback copy identity or link count changed')
                    copy_identity = (written.st_dev, written.st_ino)
                finally:
                    try:
                        os.close(descriptor)
                    except OSError:
                        pass
            copied = access.read(relative, expected_size)
            if hashlib.sha256(copied).hexdigest() != expected_digest:
                raise ValueError('Readback copy differs from verified publication digest')
            result = run_reader(target)
            verify_delivery_output(path, publication)
            with access.parent(relative) as (target_parent, target_name):
                current = os.stat(target_name, dir_fd=target_parent, follow_symlinks=False)
            copied_after = access.read(relative, expected_size)
            if ((current.st_dev, current.st_ino) != copy_identity
                    or current.st_nlink != 1 or hashlib.sha256(copied_after).hexdigest() != expected_digest):
                raise ValueError('Readback copy changed while the reader was running')
            if result.get('status') in ('readback-ok', 'readback-partial'):
                workspace.retain_for_archive({'status': 'success', 'output_written': True,
                                              'publication_verification': 'identity_and_bytes_verified'})
            return result
    except (OSError, ValueError, TypeError) as exc:
        return {'status': 'readback-error', 'error': str(exc)}


from wps_task_paths import cli_boundary, validate_argument

MAX_DIAGNOSTIC_SAMPLES = 12


def _compact_conversion_issues(issues, limit=MAX_DIAGNOSTIC_SAMPLES):
    """Group conversion_issues by (code, part, property) and cap representative samples."""
    if not issues:
        return [], [], 0
    upstream_omitted = 0
    real_issues = []
    for item in issues:
        if isinstance(item, dict) and item.get('code') == 'source_format_diagnostics_truncated':
            upstream_omitted += int(item.get('omitted') or 0)
        else:
            real_issues.append(item)
    groups = {}
    for item in real_issues:
        if isinstance(item, dict):
            path = item.get('path') or ''
            part = path.strip('/').split('/')[0] if path.strip('/') else None
            key = (item.get('code'), part, item.get('property'))
        else:
            key = (str(item), None, None)
        groups.setdefault(key, []).append(item)
    summary = []
    for (code, part, prop), items in sorted(
        groups.items(),
        key=lambda kv: (-len(kv[1]), kv[0][0] or '', kv[0][1] or '', kv[0][2] or ''),
    ):
        entry = {'code': code, 'count': len(items)}
        if part is not None:
            entry['part'] = part
        if prop is not None:
            entry['property'] = prop
        summary.append(entry)
    if len(real_issues) <= limit and upstream_omitted == 0:
        return list(real_issues), summary, 0
    sampled = []
    seen = set()
    for entry in summary:
        if len(sampled) >= limit:
            break
        key = (entry['code'], entry.get('part'), entry.get('property'))
        first = groups[key][0]
        sampled.append(first)
        seen.add(id(first))
    for item in real_issues:
        if len(sampled) >= limit:
            break
        if id(item) not in seen:
            sampled.append(item)
            seen.add(id(item))
    omitted_count = (len(real_issues) - len(sampled)) + upstream_omitted
    return sampled, summary, omitted_count


@cli_boundary
def main():
    parser = argparse.ArgumentParser(description="WPS document export and validation tool.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    check_parser = subparsers.add_parser("check", help="Check execution environment and backend availability.")
    check_parser.add_argument("--soffice", help="Path to custom soffice executable.")
    check_parser.add_argument('--backend', choices=('auto', 'rtf', 'libreoffice'), default='rtf',
                              help='rtf checks the standard-library route without probing external software')

    inspect_parser = subparsers.add_parser("inspect", help="Validate an output candidate's signature, supported content and suffix.")
    inspect_parser.add_argument("file", help="RTF .rtf/.wps or MS-DOC .doc/.wps candidate; use read_wps.py for input reading.")

    convert_parser = subparsers.add_parser("convert", help="Convert OOXML Word to RTF or conditional binary MS-DOC.")
    convert_parser.add_argument("input", help="Path to input .docx file.")
    convert_parser.add_argument("--output", "-o", help="Bare filename in task cwd. Default: input basename with .wps; .rtf or binary-only .doc also accepted.")
    convert_parser.add_argument(
        "--backend",
        "-b",
        choices=["auto", "rtf", "libreoffice"],
        default="rtf",
        help="rtf and auto use pure Python; .doc requires explicit libreoffice.",
    )
    convert_parser.add_argument("--soffice", help="Path to custom soffice executable.")
    convert_parser.add_argument("--timeout", type=int, default=120, help="Conversion timeout in seconds.")
    convert_parser.add_argument("--verify-read", action="store_true", help="Perform readback content verification.")
    convert_parser.add_argument("--ai-notice", action="store_true", help="Accepted for compatibility. Formal deliveries always include a verified AI footer")
    convert_parser.add_argument("--read-wps-script", help="Optional path to the bundled read_wps.py.")
    convert_parser.add_argument("--verbose", action="store_true", help="Emit full diagnostics and uncompacted write receipt.")

    args = parser.parse_args()

    if args.command == "check":
        res = check_environment(args.soffice, args.backend)
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        sys.exit(0 if res.get("status") == "environment-ok" else 1)

    if args.command == "inspect":
        validate_argument(args.file)
        res = inspect_wps_structure(args.file)
        print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
        sys.exit((3 if res.get("partial") else 0) if res.get("valid") else 1)

    if args.command == "convert":
        from wps_delivery import apply_deferred_cleanup, finish_delivery, format_write_receipt
        from wps_task_paths import deferred_cleanup_scope
        validate_argument(args.input)
        validate_argument(args.output or Path(args.input).with_suffix(".wps").name, output=True)
        with deferred_cleanup_scope() as cleanup:
            res = convert_docx_to_wps(
                args.input,
                args.output,
                backend=args.backend,
                custom_soffice=args.soffice,
                timeout=args.timeout,
                ai_notice=True,
            )
            if not args.verbose and res.get("conversion_issues"):
                sampled, summary, omitted = _compact_conversion_issues(res["conversion_issues"])
                res["conversion_issues_summary"] = summary
                if omitted > 0:
                    res["conversion_issues"] = sampled
                    res["omitted_count"] = omitted
            if args.verify_read and res.get("status") in ("success", "partial"):
                res["readback"] = verify_readback(res["output_file"], args.read_wps_script, publication=res)
                read_status = res["readback"]["status"]
                if read_status == "readback-partial":
                    res.update(status="partial", partial=True)
                elif read_status != "readback-ok":
                    res.update(status="readback-failed", error="Output exists, but requested readback did not succeed")
            target_out = res.get('output_file') or args.output or Path(args.input).with_suffix('.wps').name
            finish_delivery(res, target_out, [args.input])
        apply_deferred_cleanup(res, cleanup)
        out_payload = format_write_receipt(res, output=target_out, verbose=args.verbose)
        if out_payload is res:
            print(json.dumps(out_payload, ensure_ascii=False, indent=2), flush=True)
        else:
            print(json.dumps(out_payload, ensure_ascii=False, separators=(",", ":")), flush=True)
        sys.exit(1 if res.get('business_cleanup_complete') is False else
                 0 if res.get("status") == "success" else 3 if res.get("status") == "partial" else 1)


if __name__ == "__main__":
    sys.exit(main())
