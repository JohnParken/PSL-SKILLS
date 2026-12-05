"""Archive an explicit list of this turn's completed deliverables, never scan folders."""
from __future__ import annotations
import argparse
from contextvars import ContextVar
from contextlib import ExitStack, contextmanager
import errno
import hashlib
import json
import os
import re
from pathlib import Path
import sys
import stat
import tempfile
import unicodedata

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from .artifact_files import (ArchiveCleanupError, ArchiveConflictError, ArchiveEvidenceError, _check_delivery_path,
                            _copy_main_to_archive, _paths_alias, _question_id_from_location,
                            _read_archive_ledger, _record_archive_ledger, _replace_main_to_archive, _prepare_delivery_directory, directory_lock)
from .output_location import resolve_output_location, read_router_config_from_environment


def validate_input_path(path: Path) -> Path:
    """Check CLI input boundaries before opening task data; preserve legal user names."""
    path = Path(path)
    _check_delivery_path(Path.cwd(), path)
    if not path.name or not path.is_file():
        raise ValueError("input must name a regular task file")
    return path


def validate_output_path(path: Path, protected_inputs=()) -> Path:
    """Enforce task-relative paths before an editing CLI writes its output."""
    path = Path(path)
    _check_delivery_path(Path.cwd(), path)
    if not path.name:
        raise ValueError("output must name a file")
    name = path.name
    if (len(name.encode('utf-8')) > 255 or name.endswith((' ', '.'))
            or any(c in '/\\<>:"|?*' or unicodedata.category(c).startswith('C') for c in name)):
        raise ValueError('invalid deliverable filename')
    if name.casefold().startswith('.psl-archive-ledger'):
        raise ValueError('Archive ledger names are reserved')
    device = name.split('.', 1)[0].upper()
    if device in {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'} or re.fullmatch(r'(?:COM|LPT)[1-9¹²³]', device):
        raise ValueError('reserved deliverable filename')
    if any(_paths_alias(path, Path(item)) for item in protected_inputs):
        raise ValueError('output must not overwrite an input file')
    return path


def validate_delivery_output(path: str | Path, protected_inputs=()) -> Path:
    """Accept a filename only, before Path can normalize user-supplied syntax."""
    raw = os.fspath(path)
    if (not isinstance(raw, str) or not raw or raw in {'.', '..'}
            or '/' in raw or '\\' in raw):
        raise ValueError('output path must be a bare filename in the task directory')
    return validate_output_path(Path(raw), protected_inputs)


def choose_delivery_output(path: Path, protected_inputs=()) -> Path:
    """Choose an unused versioned name using metadata only; do not reserve it."""
    path = validate_delivery_output(path, protected_inputs)
    location = resolve_output_location(read_router_config_from_environment())
    stem, suffix = path.stem, path.suffix
    match = re.fullmatch(r'(.+)_第([1-9][0-9]*)版', stem)
    base = match[1] if match else stem
    first_version = int(match[2]) + 1 if match else 2
    for attempt in range(1000):
        candidate = path
        if attempt:
            ending = f'_第{first_version + attempt - 1}版{suffix}'
            budget = 255 - len(ending.encode('utf-8'))
            shortened = base
            while shortened and len(shortened.encode('utf-8')) > budget:
                shortened = shortened[:-1]
            if not shortened:
                raise ValueError('Filename has no space for a version suffix')
            candidate = path.with_name(shortened + ending)
        validate_output_path(candidate, protected_inputs)
        if os.path.lexists(candidate):
            continue
        if not location.used_fallback:
            try:
                _check_delivery_path(Path.cwd(), location.output_dir, directory=True)
                target = location.output_dir / candidate.name
                if os.path.lexists(target):
                    continue
            except (OSError, ValueError):
                # Optional archive access must not block a usable main output.
                # Actual archival will report its own failure without overwriting.
                pass
        return candidate
    raise ValueError('No free filename found within 1000 version candidates')


ARCHIVE_CONTRACT = 'archive-delivery-v2'
_SUCCESS_ITEMS = frozenset({'copied', 'already_archived'})
_PUBLICATION_SHA256 = re.compile(r'[0-9a-f]{64}')
_ARCHIVE_CAUSES = {
    'missing_router_config': '缺少宿主归档配置',
    'invalid_router_config': '宿主的本轮归档配置类型无效。',
    'invalid_router_config_json': '宿主的本轮归档配置无法解析为有效 JSON。',
    'invalid_router_config_shape': '宿主的本轮归档配置结构无效。',
    'invalid_router_config_entry': '宿主的本轮归档配置含无效条目。',
    'missing_common_param': '宿主的归档配置缺少 commonParam。',
    'duplicate_common_param': '宿主的归档配置含重复的 commonParam。',
    'invalid_common_param_json': '宿主归档配置中的 commonParam 无法解析为有效 JSON。',
    'invalid_common_param_shape': '宿主归档配置中的 commonParam 不是有效的参数列表。',
    'invalid_common_param_entry': '宿主归档配置中的 commonParam 含无效参数条目。',
    'missing_question_id': '宿主归档配置缺少本轮任务标识 questionId。',
    'duplicate_question_id': '宿主归档配置含重复的任务标识 questionId。',
    'invalid_question_id': '宿主提供的本轮任务标识 questionId 格式无效。',
    'current_question_id_unavailable': '无法从宿主配置确认本轮任务标识 questionId。',
    'archive_context_changed': '宿主的本轮任务标识在归档过程中发生变化，归档无法确认。',
    'archive_publication_digest_missing': '缺少原始发布回执中的 SHA-256。',
    'archive_publication_digest_count_mismatch': '归档清单与提供的原始发布 SHA-256 数量不一致。',
    'archive_publication_digest_required': '原始发布 SHA-256 无效，应是 64 位小写十六进制摘要。',
    'archive_invalid_filename': '交付文件名未通过任务目录、裸文件名或普通文件校验。',
    'archive_path_outside_task': '归档路径未通过任务目录范围校验。',
    'archive_path_symlink': '归档涉及的路径包含符号链接，未通过安全校验。',
    'archive_directory_blocked': '归档目录的位置被非目录文件占用。',
    'archive_not_regular_file': '归档涉及的文件不是普通文件。',
    'archive_duplicate_filename': '归档清单含重复文件名。',
    'archive_source_missing': '任务目录中的主文件已不存在。',
    'archive_source_alias': '主文件与受保护输入指向同一文件。',
    'archive_target_alias': '归档目标与主文件或受保护输入指向同一文件。',
    'archive_target_unsafe': '归档目标未通过路径或文件类型校验，工具无法确认更具体的原因。',
    'archive_conflict': '已有同名归档副本，内容与本次交付文件不同，已有副本已保留。',
    'archive_digest_mismatch': '文件内容与原始发布 SHA-256 不一致。',
    'archive_candidate_digest_mismatch': '归档暂存副本的内容与原始发布 SHA-256 不一致。',
    'archive_source_changed': '主文件在归档过程中发生变化，无法确认发布的原始内容。',
    'archive_evidence_changed': '核验期间文件的身份或状态发生变化，归档无法确认。',
    'archive_target_changed': '归档副本在复核时发生变化或与已验收的内容不一致。',
    'archive_cross_device': '任务目录和归档目标位于不同挂载点，无法发布归档副本。',
    'archive_permission_denied': '系统拒绝归档所需的文件读取或写入权限。',
    'archive_read_only_filesystem': '归档所需的文件系统为只读，无法写入。',
    'archive_storage_full': '归档所需的存储空间不足。',
    'archive_quota_exceeded': '归档所需的存储配额已用尽。',
    'archive_source_read_failed': '归档前读取或校验主文件失败，工具无法确认更具体的原因。',
    'archive_copy_failed': '创建或发布归档副本失败，工具无法确认更具体的原因。',
    'archive_verification_failed': '归档复核失败，工具无法确认更具体的原因。',
    'archive_request_invalid': '归档请求未通过校验，工具无法确认更具体的原因。',
    'delivery_verification_failed': '主文件或归档副本未通过交付核验，工具无法确认更具体的原因。',
    'publication_file_verification_failed': '主文件未通过归档前的发布核验，归档未执行。',
    'publication_name_mismatch': '待归档文件名与已核验的发布文件名不一致。',
    'publication_evidence_missing': '缺少主文件身份、大小或发布摘要的核验证据。',
    'publication_type_or_size_changed': '主文件类型、身份或大小与发布时的记录不一致。',
    'archive_document_verification_failed': '主文件未通过 Word 文档结构校验，归档未执行。',
    'archive_document_extension_mismatch': '主文件扩展名与文档包内部记录的格式不一致，归档未执行。',
    'archive_safe_io_unavailable': '当前执行环境缺少归档所需的安全文件操作能力。',
    'delivery_not_ready': '最终交付物尚未通过归档所需的验收。',
    'business_result_not_accepted': '业务结果未通过验收',
    'publication_readback_failed': '用户要求的发布后回读未通过',
    'final_output_not_published': '主文件尚未发布',
    'publication_not_verified': '主文件尚未通过发布核验',
    'archive_receipt_mismatch': '归档回执无法证明本次文件已完整归档，实际归档状态未确认。',
    'archive_exception': '归档执行出现异常，工具无法确认更具体的原因。',
    'archive_cause_unknown': '工具未返回可确认的具体归档原因。',
}


def valid_publication_sha256(value):
    """Accept a lowercase hexadecimal digest from an original publication receipt."""
    return isinstance(value, str) and _PUBLICATION_SHA256.fullmatch(value) is not None


def archive_user_message(result: dict) -> str:
    """Render verified batch state without exposing internal paths or errors."""
    state = result.get('archive_status')
    files = result.get('files')
    if (state == 'success' and isinstance(files, list) and files
            and all(isinstance(item, dict) and item.get('archive_status') in _SUCCESS_ITEMS
                    and item.get('archive_verified') is True for item in files)):
        return '归档完成'
    if state == 'not_required':
        return '无需归档'
    if state == 'not_attempted':
        return '归档尚未执行'
    if state == 'handoff_required':
        return '待交接归档'
    if (state == 'partial' and isinstance(files, list)
            and any(isinstance(item, dict) and item.get('archive_status') in _SUCCESS_ITEMS
                    and item.get('archive_verified') is True for item in files)
            and any(isinstance(item, dict) and item.get('archive_status') == 'failed' for item in files)):
        return '部分归档完成'
    if state == 'failed':
        return '归档未完成'
    return '归档状态未确认'


def archive_user_notice(result: dict) -> str:
    """Preserve the agreed space notice; never assert verified cloud upload."""
    state = archive_user_message(result)
    if state == '归档完成':
        return '🎉 文件归档成功，请到云空间查看。 ☁️✨'
    if state == '部分归档完成':
        return '部分文件归档成功，请到云空间查看已归档文件；其余文件归档未完成。'
    if state == '无需归档':
        return '本次没有需要归档的最终交付文件。'
    if state == '归档未完成':
        return '🥺 本次归档未完成，请先核对文件结果。 📄'
    if result.get('archive_status') in ('not_attempted', 'handoff_required'):
        return '本次归档尚未完成，请先核对文件结果。'
    return '归档结果尚未确认，请先核对文件结果。'


def _archive_diagnostics(result, names, state, receipt_mismatch):
    """Project only verified facts and fixed descriptions, never paths or raw exceptions."""
    if state not in ('failed', 'partial', 'unknown'):
        return []

    def diagnostic(code, name=None):
        if not isinstance(code, str) or code not in _ARCHIVE_CAUSES:
            code = 'archive_cause_unknown'
        message = _ARCHIVE_CAUSES[code]
        blockers = result.get('blocking_reasons')
        if code == 'delivery_not_ready' and isinstance(blockers, (list, tuple)):
            details = [_ARCHIVE_CAUSES[key] for key in
                       ('business_result_not_accepted', 'publication_readback_failed', 'final_output_not_published', 'publication_not_verified')
                       if key in blockers]
            if details:
                message = '归档未执行。' + '；'.join(details) + '。'
        item = {'reason_code': code, 'message': message}
        if (isinstance(name, str) and name in names and name not in ('', '.', '..')
                and not any(c in '/\\:' or unicodedata.category(c).startswith('C') for c in name)):
            item['output'] = name
        return item

    if receipt_mismatch:
        return [diagnostic('archive_receipt_mismatch', names[0] if len(names) == 1 else None)]
    if result.get('diagnostic_code'):
        return [diagnostic(result['diagnostic_code'], result.get('diagnostic_output') or (names[0] if len(names) == 1 else None))]
    reason = result.get('reason_code')
    if reason == 'current_question_id_unavailable':
        return [diagnostic(result.get('fallback_reason') or reason)]
    files = result.get('files')
    failed = [item for item in files if isinstance(item, dict) and item.get('archive_status') == 'failed'] if isinstance(files, list) else []
    return [diagnostic(item.get('diagnostic_code') or item.get('reason_code') or item.get('error_code') or reason,
                       item.get('output')) for item in failed] or [diagnostic(reason, names[0] if len(names) == 1 else None)]


def archive_receipt(result, outputs, *, attempted, sha256=None):
    """Project the verified delivery fields without changing business or cleanup status."""
    names = list(map(str, outputs))
    state = result.get('archive_status', 'unknown')
    files = result.get('files')
    verified = (
        state == 'success' and attempted is True and bool(names)
        and result.get('archive_contract') == ARCHIVE_CONTRACT
        and type(result.get('requested_count')) is int and result['requested_count'] == len(names)
        and type(result.get('completed_count')) is int and result['completed_count'] == len(names)
        and type(result.get('failed_count')) is int and result['failed_count'] == 0
        and isinstance(files, list) and len(files) == len(names)
        and all(isinstance(item, dict) and item.get('output') == name
                and item.get('archive_status') in _SUCCESS_ITEMS and item.get('archive_verified') is True
                and (sha256 is None or item.get('sha256') == sha256)
                for name, item in zip(names, files))
    )
    receipt_mismatch = state == 'success' and not verified
    if receipt_mismatch:
        state = 'unknown'
    notice_result = {'archive_status': state, 'files': files}
    receipt = {'final_deliverables': names, 'archive_attempted': attempted, 'archive_verified': verified,
               'archive_status': state, 'archive_message': archive_user_message(notice_result),
               'archive_user_notice': archive_user_notice(notice_result)}
    # Archive bytes, ownership for another edit and cleanup are independent facts.
    receipt['same_turn_edit_ready'] = bool(verified and all(
        item.get('same_turn_edit_ready') is True for item in files))
    if valid_publication_sha256(sha256):
        receipt['sha256'] = sha256
    diagnostics = _archive_diagnostics(result, names, state, receipt_mismatch)
    if diagnostics:
        receipt['archive_diagnostics'] = diagnostics
    return receipt


def _archive_summary(summary: dict, declared, digests=()) -> dict:
    files = summary['files']
    summary['completed_count'] = sum(item['archive_status'] in _SUCCESS_ITEMS for item in files)
    summary['failed_count'] = sum(item['archive_status'] == 'failed' for item in files)
    for item, digest in zip(files, digests):
        item['published_sha256'] = digest
    summary.update(archive_receipt(summary, declared, attempted=bool(declared),
                                   sha256=digests[0] if len(digests) == 1 else None))
    summary['cleanup_complete'] = not summary.get('temporary_residuals')
    return summary


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _archive_snapshot(path):
    """Hash a stable regular file, refusing final symlinks and changed identities."""
    path = validate_input_path(Path(path))
    if not hasattr(os, 'O_NOFOLLOW'):
        raise ArchiveEvidenceError('Safe archive hashing requires O_NOFOLLOW', 'archive_safe_io_unavailable')
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, 'O_NONBLOCK', 0))
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('Archive evidence must be a regular file')
        digest = hashlib.sha256()
        with os.fdopen(descriptor, 'rb') as stream:
            descriptor = -1
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
            after = os.fstat(stream.fileno())
        validate_input_path(path)
        if _identity(before) != _identity(after) or _identity(after) != _identity(path.stat(follow_symlinks=False)):
            raise ArchiveEvidenceError('Archive evidence changed during verification', 'archive_evidence_changed')
        return before.st_size, digest.hexdigest(), _identity(after)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _archive_digest(path):
    """Return a digest only after stable-file verification."""
    return _archive_snapshot(path)[1]


def _same_turn_ledger_entry(task_dir: Path, location, file_name: str) -> dict | None:
    question_id = _question_id_from_location(location)
    if question_id is None:
        return None
    ledger = _read_archive_ledger(task_dir, question_id)
    if ledger is None:
        return None
    return ledger.get(file_name)


def _matches_ledger_main(path: Path, entry: dict) -> bool:
    try:
        _, digest, identity = _archive_snapshot(path)
    except (OSError, ValueError):
        return False
    return digest == entry['main_sha256'] and identity[:2] == (entry['main_dev'], entry['main_ino'])


def _matches_ledger_archive(target: Path, entry: dict) -> bool:
    try:
        _, digest, identity = _archive_snapshot(target)
    except (OSError, ValueError):
        return False
    return digest == entry['archive_sha256'] and identity[:2] == (entry['archive_dev'], entry['archive_ino'])


def same_turn_owned_main_identity(path: str | Path) -> tuple[int, int] | None:
    """Return (dev, ino) if path is a regular deliverable owned by the current questionId ledger."""
    try:
        candidate = validate_delivery_output(path)
    except ValueError:
        return None
    task_dir = Path.cwd()
    location = resolve_output_location(read_router_config_from_environment())
    if location.used_fallback:
        return None
    entry = _same_turn_ledger_entry(task_dir, location, candidate.name)
    if entry is None or not _matches_ledger_main(candidate, entry):
        return None
    target = location.output_dir / candidate.name
    if not os.path.lexists(target) or candidate.stat().st_nlink != 1 or target.lstat().st_nlink != 1:
        return None
    if os.path.lexists(target):
        try:
            _check_delivery_path(task_dir, target)
        except (OSError, ValueError):
            return None
        if not _matches_ledger_archive(target, entry):
            return None
    return (entry['main_dev'], entry['main_ino'])


def same_turn_owned_output(path: str | Path) -> bool:
    """Return True only when path is verified as owned by the current questionId ledger."""
    return same_turn_owned_main_identity(path) is not None


def edit_base(source):
    """Capture a published edit base before reading the document; reject pending copies."""
    path = validate_delivery_output(source)
    location = resolve_output_location(read_router_config_from_environment())
    entry = _same_turn_ledger_entry(Path.cwd(), location, path.name)
    if entry is None:
        return None
    identity = same_turn_owned_main_identity(path)
    if identity is None:
        raise ValueError("Edit conflict: published file or archive changed; check archive receipt")
    return (path.name, entry['main_sha256'], identity, location.output_dir)


def refresh_edit_readiness(result):
    """After a producer releases its temporary links, recheck only the original verified pair."""
    location = resolve_output_location(read_router_config_from_environment())
    files = result.get('files', ())
    if location.used_fallback or not isinstance(files, list) or not files:
        return
    for item in files:
        if (not isinstance(item, dict) or item.get('archive_verified') is not True
                or item.get('same_turn_edit_ready') is not False):
            continue
        try:
            name = validate_delivery_output(item['output']).name
            if item['archive_output'] != (location.output_dir / name).as_posix():
                continue
            base = edit_base(name)
            item['same_turn_edit_ready'] = bool(base and base[1] == item['sha256']
                                                and base[3] == location.output_dir)
        except (OSError, ValueError, KeyError):
            continue
    result['same_turn_edit_ready'] = (result.get('archive_verified') is True and
        all(isinstance(x, dict) and x.get('same_turn_edit_ready') is True for x in files))


def edit_destination(source, requested):
    """Keep an owned edit name, or select a free derivative for a protected input."""
    if source != requested:
        return requested
    validate_delivery_output(requested)
    if edit_base(source) is not None:
        return requested
    location = resolve_output_location(read_router_config_from_environment())
    if location.used_fallback:
        raise ValueError("Input is protected; choose a new output filename")
    return str(choose_delivery_output(Path(requested)))


def verify_edit(base):
    if base is None or edit_base(base[0]) != base:
        raise ValueError("Edit conflict: the source version changed before publication")
    return base[2]


def authorize_stage(base, stage_identity, digest):
    """Bind the archive retry to the exact upcoming publication, before renaming."""
    verify_edit(base)
    location = resolve_output_location(read_router_config_from_environment())
    entry = dict(_same_turn_ledger_entry(Path.cwd(), location, base[0]))
    entry.pop('pending', None)
    entry.pop('staged_archive', None)
    _record_archive_ledger(Path.cwd(), _question_id_from_location(location), base[0],
                           **entry, pending=[digest, *stage_identity])


_ACTIVE_EDIT = ContextVar('active_document_edit', default=None)


@contextmanager
def editing(source, output, expected_input_sha256=None):
    """Bind a CLI edit to its input, optionally pinning a preceding publication receipt."""
    if source != output and expected_input_sha256 is None:
        yield
        return
    base = edit_base(source) if source == output else None
    with directory_lock(Path.cwd()):
        if source == output:
            verify_edit(base)
        if expected_input_sha256 is not None:
            if not valid_publication_sha256(expected_input_sha256) or expected_input_sha256 != (
                    base[1] if base else _archive_digest(Path(source))):
                raise ValueError("Edit conflict: input changed; read the latest workspace file")
        token = _ACTIVE_EDIT.set(base)
        try:
            yield
        finally:
            _ACTIVE_EDIT.reset(token)


def active_edit(path):
    base = _ACTIVE_EDIT.get()
    return base if base and str(path) == base[0] else None


def _check_current_location(location):
    """Re-read the current host context, without falling back to a historical ID."""
    current = resolve_output_location(read_router_config_from_environment())
    if current.used_fallback or current.output_dir != location.output_dir:
        raise ArchiveEvidenceError('Current archive task context is missing or changed',
                                   current.fallback_reason or 'archive_context_changed')


def _verify_pair(source, target, expected):
    if _paths_alias(source, target):
        raise ArchiveEvidenceError('Archive target must not alias the main deliverable', 'archive_target_alias')
    actual = _archive_snapshot(target)
    if actual[:2] != expected[:2]:
        raise ArchiveConflictError('Archive target has different content; existing archive preserved')
    if _archive_snapshot(source) != expected:
        raise ArchiveEvidenceError('Source changed during archive verification', 'archive_source_changed')
    if _identity(target.stat(follow_symlinks=False)) != actual[2]:
        raise ArchiveEvidenceError('Archive target changed during verification', 'archive_target_changed')
    return actual


def _error_code(exc):
    return getattr(exc, 'error_code', None) or {
        errno.EXDEV: 'archive_cross_device', errno.EACCES: 'archive_permission_denied',
        errno.EPERM: 'archive_permission_denied', errno.ENOSPC: 'archive_storage_full',
    }.get(getattr(exc, 'errno', None), 'archive_copy_or_verification_failed')


def archive_failure_code(exc, fallback):
    """Translate observed errors without exposing a raw exception in the model diagnosis."""
    if getattr(exc, 'diagnostic_code', None):
        return exc.diagnostic_code
    if isinstance(exc.__cause__, OSError):
        exc = exc.__cause__
    if isinstance(exc, PermissionError):
        return 'archive_permission_denied'
    if getattr(exc, 'errno', None) == errno.EROFS:
        return 'archive_read_only_filesystem'
    if getattr(exc, 'errno', None) == getattr(errno, 'EDQUOT', -1):
        return 'archive_quota_exceeded'
    reason = _error_code(exc)
    return fallback if reason == 'archive_copy_or_verification_failed' else reason


class ArchiveDigestMismatch(ArchiveEvidenceError):
    """The archive must contain the exact bytes accepted for delivery."""
    error_code = 'archive_digest_mismatch'

    def __init__(self, message, diagnostic_code='archive_digest_mismatch'):
        super().__init__(message, diagnostic_code)


def archive_delivery(outputs, protected_inputs=(), *, expected_sha256=None) -> dict:
    """Archive an explicit final list under this call's current host questionId.

    The host must supply the current request's ROUTER_CONFIG_VARIABLES. This
    function cannot establish freshness of a stale value supplied by the host.
    Require the original publication SHA-256 of each declared file, in order.
    No directory discovery or overwrite option is accepted.
    """
    summary = {'status': 'completed', 'archive_contract': ARCHIVE_CONTRACT,
               'archive_status': 'failed', 'used_fallback': True,
               'fallback_reason': None, 'files': [], 'warnings': []}
    declared = list(outputs)
    digests = ()
    diagnostic_code = 'archive_invalid_filename'
    diagnostic_output = None
    try:
        sources = []
        for path in declared:
            diagnostic_output = str(path)
            sources.append(validate_delivery_output(path))
        diagnostic_output = None
        summary['requested_count'] = len(sources)
        expected = ([expected_sha256] if isinstance(expected_sha256, str) else expected_sha256)
        if sources and (not isinstance(expected, (list, tuple)) or len(expected) != len(sources)
                        or not all(valid_publication_sha256(digest) for digest in expected)):
            reason = 'archive_publication_digest_required'
            if expected is None:
                diagnostic_code = 'archive_publication_digest_missing'
            elif isinstance(expected, (list, tuple)) and len(expected) != len(sources):
                diagnostic_code = 'archive_publication_digest_count_mismatch'
            else:
                diagnostic_code = reason
            summary.update(reason_code=reason, diagnostic_code=diagnostic_code,
                           diagnostic_output=sources[0].as_posix() if len(sources) == 1 else None, files=[
                {'output': source.as_posix(), 'archive_output': None, 'archive_status': 'failed',
                 'archive_verified': False, 'reason_code': reason, 'error_code': reason} for source in sources])
            return _archive_summary(summary, declared)
        if not sources:
            if expected:
                diagnostic_code = 'archive_publication_digest_count_mismatch'
                raise ValueError('Publication digests require final deliverable filenames')
            summary.update(archive_status='not_required', reason_code='no_final_deliverables')
            return _archive_summary(summary, declared)
        digests = tuple(expected)
        if len({path.name.casefold() for path in sources}) != len(sources):
            diagnostic_code = 'archive_duplicate_filename'
            raise ValueError('Deliverables must have distinct archive filenames')
        diagnostic_code = 'archive_request_invalid'
        task_dir = Path.cwd()
        protected_inputs = [Path(item) for item in protected_inputs]
        for source in sources:
            diagnostic_output = source.as_posix()
            diagnostic_code = 'archive_source_read_failed'
            try:
                source.stat(follow_symlinks=False)
            except FileNotFoundError as exc:
                raise ArchiveEvidenceError('Final file does not exist', 'archive_source_missing') from exc
            validate_input_path(source)
            if any(_paths_alias(source, item) for item in protected_inputs):
                raise ArchiveEvidenceError('Deliverable must not alias a protected input', 'archive_source_alias')
        diagnostic_output = None
        diagnostic_code = 'archive_request_invalid'
        location = resolve_output_location(read_router_config_from_environment())
        summary.update(used_fallback=location.used_fallback, fallback_reason=location.fallback_reason)
        if location.used_fallback:
            summary.update(reason_code='current_question_id_unavailable')
            summary['warnings'].append('Current host questionId is unavailable or invalid; archive not performed')
            summary['files'] = [dict(output=source.as_posix(), archive_output=None, archive_verified=False,
                                     archive_status='failed', reason_code='current_question_id_unavailable',
                                     error_code='current_question_id_unavailable') for source in sources]
            return _archive_summary(summary, declared, digests)
        # Validate the complete declared set before any copy or directory creation.
        for source in sources:
            diagnostic_output = source.as_posix()
            diagnostic_code = 'archive_target_unsafe'
            target = location.output_dir / source.name
            _check_delivery_path(task_dir, target)
            if any(_paths_alias(target, item) for item in protected_inputs + sources):
                raise ArchiveEvidenceError('Archive target aliases an input or deliverable', 'archive_target_alias')
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        summary.update(reason_code='archive_request_invalid', requested_count=len(declared), warnings=[str(exc)],
                       diagnostic_code=archive_failure_code(exc, diagnostic_code), diagnostic_output=diagnostic_output)
        summary['files'] = [dict(output=str(path), archive_output=None, archive_status='failed', archive_verified=False,
                                 reason_code='archive_request_invalid', error_code='archive_request_invalid',
                                 error=str(exc)) for path in declared]
        return _archive_summary(summary, declared, digests)

    def collect_cleanup(remove):
        try:
            remove()
        except ArchiveCleanupError as exc:
            summary.setdefault('temporary_residuals', []).extend(exc.temporary_residuals)
            summary['warnings'].append(str(exc))

    checked_pairs = []

    def finish_readiness():
        # Called after candidate cleanup, while the cooperating publishers still hold the lock.
        # Reuse the verified digests; a future edit independently verifies both files again.
        ledger = _read_archive_ledger(task_dir, _question_id_from_location(location)) or {}
        for item, source, target, main_snapshot, archive_snapshot in checked_pairs:
            entry = ledger.get(source.name)
            if not entry or entry.get('pending') is not None:
                continue
            try:
                main_info = source.lstat()
                archive_info = target.lstat()
                # Exclusive copy publication drops its temporary hard link during cleanup,
                # which changes archive ctime without changing its bytes or file identity.
                item['same_turn_edit_ready'] = (
                    main_info.st_nlink == archive_info.st_nlink == 1
                    and _identity(main_info) == main_snapshot[2]
                    and _identity(archive_info)[:5] == archive_snapshot[2][:5]
                    and (entry['main_dev'], entry['main_ino']) == main_snapshot[2][:2]
                    and (entry['archive_dev'], entry['archive_ino']) == archive_snapshot[2][:2]
                    and entry['main_sha256'] == entry['archive_sha256'] == main_snapshot[1])
            except OSError:
                continue

    archive_locked = False
    with ExitStack() as pending_cleanup:
        def defer_cleanup(remove):
            pending_cleanup.callback(collect_cleanup, remove)

        for source, published_sha256 in zip(sources, digests):
            target = location.output_dir / source.name
            item = dict(output=source.as_posix(), archive_output=target.as_posix(), archive_status='failed', archive_verified=False)
            summary['files'].append(item)
            diagnostic_code = 'archive_source_read_failed'
            action = None
            try:
                _check_current_location(location)
                expected = _archive_snapshot(source)
                if expected[1] != published_sha256:
                    raise ArchiveDigestMismatch('Final file differs from verified publication')
                if not archive_locked:
                    diagnostic_code = 'archive_copy_failed'
                    _prepare_delivery_directory(task_dir, location.output_dir)
                    pending_cleanup.enter_context(directory_lock(task_dir / location.output_dir))
                    pending_cleanup.callback(finish_readiness)
                    archive_locked = True
                if os.path.lexists(target):
                    diagnostic_code = 'archive_verification_failed'
                    try:
                        target_snapshot = _verify_pair(source, target, expected)
                        action = 'already_archived'
                        item_reason_code = 'existing_copy_verified'
                    except ArchiveConflictError:
                        entry = _same_turn_ledger_entry(task_dir, location, source.name)
                        if (entry is None or entry.get('pending') != [expected[1], *expected[2][:2]]
                                or not _matches_ledger_archive(target, entry)):
                            raise
                        diagnostic_code = 'archive_copy_failed'
                        protected = protected_inputs + [path for path in sources if path != source]
                        _check_delivery_path(task_dir, location.output_dir / source.name)
                        if _paths_alias(source, target) or any(_paths_alias(target, item) for item in protected):
                            raise ArchiveEvidenceError('Archive target aliases an input or deliverable', 'archive_target_alias')

                        def verify_candidate(candidate, *, source=source, expected=expected, entry=entry, target=target):
                            candidate_size, candidate_hash, candidate_id = _archive_snapshot(candidate)
                            if (candidate_size, candidate_hash) != expected[:2]:
                                raise ArchiveDigestMismatch('Staged archive differs from verified publication', 'archive_candidate_digest_mismatch')
                            if _identity(source.stat(follow_symlinks=False)) != expected[2]:
                                raise ArchiveDigestMismatch('Final file changed before archive publication', 'archive_source_changed')
                            if not _matches_ledger_archive(target, entry):
                                raise ArchiveConflictError('Archive changed during staging')
                            fields = dict(entry, staged_archive=list(candidate_id[:2]))
                            _record_archive_ledger(task_dir, _question_id_from_location(location), source.name, **fields)

                        _replace_main_to_archive(
                            task_dir, source, location, source.name, source, protected,
                            expected_target_identity=(entry['archive_dev'], entry['archive_ino']),
                            verify_candidate=verify_candidate, defer_cleanup=defer_cleanup,
                        )
                        diagnostic_code = 'archive_verification_failed'
                        target_snapshot = _verify_pair(source, target, expected)
                        action = 'copied'
                        item_reason_code = 'replaced_same_turn_verified'
                else:
                    diagnostic_code = 'archive_copy_failed'
                    protected = protected_inputs + [path for path in sources if path != source]
                    try:
                        def verify_candidate(candidate, *, source=source, expected=expected):
                            if _archive_snapshot(candidate)[:2] != expected[:2]:
                                raise ArchiveDigestMismatch('Staged archive differs from verified publication', 'archive_candidate_digest_mismatch')
                            if _identity(source.stat(follow_symlinks=False)) != expected[2]:
                                raise ArchiveDigestMismatch('Final file changed before archive publication', 'archive_source_changed')

                        _copy_main_to_archive(task_dir, source, location, source.name, source, protected,
                                              verify_candidate=verify_candidate, defer_cleanup=defer_cleanup)
                        action = 'copied'
                        item_reason_code = 'copy_verified'
                    except ArchiveConflictError:
                        # A concurrent publisher won. Verify rather than overwrite.
                        action = 'already_archived'
                        item_reason_code = 'existing_copy_verified'
                    diagnostic_code = 'archive_verification_failed'
                    target_snapshot = _verify_pair(source, target, expected)
                _check_current_location(location)
                should_record_ledger = action == 'copied'
                if not should_record_ledger:
                    existing_entry = _same_turn_ledger_entry(task_dir, location, source.name)
                    # Repeating the old receipt must never retire a newer pending edit.
                    should_record_ledger = (existing_entry is not None
                        and existing_entry.get('pending') == [expected[1], *expected[2][:2]]
                        and (_matches_ledger_archive(target, existing_entry)
                             or existing_entry.get('staged_archive') == list(_archive_snapshot(target)[2][:2])))
                if should_record_ledger:
                    question_id = _question_id_from_location(location)
                    if question_id is not None:
                        try:
                            _record_archive_ledger(
                                task_dir, question_id, source.name,
                                main_sha256=expected[1],
                                main_dev=expected[2][0],
                                main_ino=expected[2][1],
                                archive_sha256=target_snapshot[1],
                                archive_dev=target_snapshot[2][0],
                                archive_ino=target_snapshot[2][1],
                            )
                        except ArchiveCleanupError as ledger_exc:
                            summary.setdefault('temporary_residuals', []).extend(ledger_exc.temporary_residuals)
                            summary['warnings'].append(f'{source}: {ledger_exc}')
                        except (OSError, ValueError) as ledger_exc:
                            summary['warnings'].append(f'{source}: archive ledger update skipped: {ledger_exc}')
                checked_pairs.append((item, source, target, expected, target_snapshot))
                item.update(archive_status=action, archive_verified=True, same_turn_edit_ready=False,
                            reason_code=item_reason_code,
                            bytes=expected[0], sha256=expected[1])
            except (OSError, ValueError, RuntimeError) as exc:
                reason = _error_code(exc)
                specific = archive_failure_code(exc, diagnostic_code)
                if action == 'copied' and isinstance(exc, ArchiveConflictError):
                    specific = 'archive_target_changed'
                elif diagnostic_code == 'archive_source_read_failed' and isinstance(exc, FileNotFoundError):
                    specific = 'archive_source_missing'
                item.update(error=str(exc), error_code=reason, reason_code=reason, diagnostic_code=specific)
                if getattr(exc, 'temporary_residuals', None):
                    summary.setdefault('temporary_residuals', []).extend(exc.temporary_residuals)
                summary['warnings'].append(f'{source}: {exc}')
    successes = sum(item['archive_status'] in _SUCCESS_ITEMS for item in summary['files'])
    summary['archive_status'] = 'success' if successes == len(sources) else 'partial' if successes else 'failed'
    return _archive_summary(summary, declared, digests)


def archive_exit_code(result):
    """New archive CLI contract; independent from primary business status."""
    return {'success': 0, 'not_required': 0, 'partial': 3, 'failed': 1}.get(result.get('archive_status'), 1)


def finalize_delivery(output, protected_inputs, *, status, result=None, expected_sha256=None) -> dict:
    """Archive a published file without changing the primary business outcome."""
    try:
        archive_result = archive_delivery([output], protected_inputs, expected_sha256=expected_sha256)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        archive_result = _archive_summary({'archive_contract': ARCHIVE_CONTRACT,
            'archive_status': 'failed', 'used_fallback': True, 'fallback_reason': 'archive_error',
            'reason_code': archive_failure_code(exc, 'archive_exception'),
            'requested_count': 1, 'files': [], 'warnings': [str(exc)]}, [output],
            [expected_sha256] if valid_publication_sha256(expected_sha256) else [])
        archive_result['cleanup_complete'] = None
    payload = {**archive_result, 'status': status, 'output': Path(output).as_posix()}
    if result is not None:
        payload['result'] = result if isinstance(result, dict) else str(result)
    return payload


def environment_check():
    """Exercise task-root reads, writes and exclusive hardlink publication only."""
    if sys.version_info < (3, 10) or not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'link'):
        raise RuntimeError('Python >=3.10 with O_NOFOLLOW and hardlinks is required')
    descriptor, name = tempfile.mkstemp(prefix='.archive-check-', dir='.')
    source = Path(name).relative_to(Path.cwd()) if Path(name).is_absolute() else Path(name)
    target = source.with_name(source.name + '.link')
    info = os.fstat(descriptor)
    identity = (info.st_dev, info.st_ino)
    linked = False
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            descriptor = -1
            stream.write(b'archive-capability-probe')
        os.link(source, target, follow_symlinks=False)
        linked = True
        if _archive_digest(source) != _archive_digest(target):
            raise RuntimeError('Archive capability probe readback failed')
        try:
            os.link(source, target, follow_symlinks=False)
        except FileExistsError:
            pass
        else:
            raise RuntimeError('Exclusive archive publication is unavailable')
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        cleanup_errors = []
        for path in ([target] if linked else []) + [source]:
            try:
                current = path.lstat()
                if (current.st_dev, current.st_ino) != identity:
                    raise OSError('archive probe identity changed; retained')
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                cleanup_errors.append(str(exc))
        if cleanup_errors:
            raise RuntimeError('archive probe cleanup incomplete: ' + '; '.join(cleanup_errors))
    return {'status': 'environment-ok', 'task_writable': True,
            'exclusive_publish': True, 'check_kind': 'environment',
            'artifact_validation': 'not_run', 'archive_contract': ARCHIVE_CONTRACT}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('outputs', nargs='*', help='explicit completed delivery files only')
    parser.add_argument('--protect-input', type=Path, action='append', default=[])
    parser.add_argument('--sha256', action='append', help='Original publication SHA-256, one per file in order')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    if args.check:
        if args.outputs or args.protect_input or args.sha256 is not None:
            parser.error('--check takes no file arguments')
        try:
            result = environment_check()
            code = 0
        except (OSError, ValueError, RuntimeError) as exc:
            result = {'status': 'environment-unavailable', 'message': str(exc),
                      'check_kind': 'environment', 'artifact_validation': 'not_run',
                      'archive_contract': ARCHIVE_CONTRACT}
            code = 1
        print(json.dumps(result, ensure_ascii=True), flush=True)
        return code
    result = archive_delivery(args.outputs, args.protect_input, expected_sha256=args.sha256)
    print(json.dumps(result, ensure_ascii=True), flush=True)
    for warning in result['warnings']:
        print('archive-warning: ' + warning, file=sys.stderr)
    return archive_exit_code(result)


if __name__ == '__main__':
    raise SystemExit(main())
