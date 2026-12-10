"""Format-independent task paths and atomic archive copies; no DOCX imports."""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import secrets
from .output_location import OutputLocation

ARCHIVE_LEDGER_SCHEMA = "psl-archive-ledger-v1"
_LEDGER_DIGEST_RE = re.compile(r"[0-9a-f]{64}")
_MAX_LEDGER_BYTES = 256 * 1024

class ArchiveConflictError(FileExistsError):
    """An archive name is already occupied; its existing bytes remain untouched."""
    error_code = "archive_conflict"

class ArchiveCleanupError(RuntimeError):
    """The exact task-owned archive temporary path remains unresolved."""
    def __init__(self, message, path, *, error_code=None):
        super().__init__(message)
        self.temporary_residuals = [path]
        self.error_code = error_code


class ArchiveEvidenceError(ValueError):
    """A failure with a fixed, path-safe diagnostic code."""

    def __init__(self, message, diagnostic_code):
        super().__init__(message)
        self.diagnostic_code = diagnostic_code


def _check_delivery_path(task_dir: Path, relative_path: Path, *, directory: bool = False) -> None:
    """Check existing components without following delivery-path symlinks."""
    raw = str(relative_path)
    if (relative_path.is_absolute() or ".." in relative_path.parts
            or PureWindowsPath(raw).drive or "\\" in raw
            or any(ord(char) < 32 or ord(char) == 127 for char in raw)):
        raise ArchiveEvidenceError("delivery paths must stay within the task directory", "archive_path_outside_task")
    current = task_dir
    for index, part in enumerate(relative_path.parts):
        current = current / part
        if current.is_symlink():
            raise ArchiveEvidenceError("symbolic links are unsupported in delivery paths", "archive_path_symlink")
        if current.exists():
            is_directory = directory or index < len(relative_path.parts) - 1
            if is_directory and not current.is_dir():
                raise ArchiveEvidenceError("delivery output directory is blocked by a non-directory", "archive_directory_blocked")
            if not is_directory and not current.is_file():
                raise ArchiveEvidenceError("delivery output must be a regular file", "archive_not_regular_file")

def _prepare_delivery_directory(task_dir: Path, output_dir: Path) -> None:
    _check_delivery_path(task_dir, output_dir, directory=True)
    (task_dir / output_dir).mkdir(parents=True, exist_ok=True)
    _check_delivery_path(task_dir, output_dir, directory=True)

def _paths_alias(left: Path, right: Path) -> bool:
    """Detect both resolved path aliases and existing hard links."""
    try:
        if left.resolve() == right.resolve():
            return True
        return os.path.samefile(left, right)
    except FileNotFoundError:
        return False
    except (OSError, RuntimeError) as exc:
        raise ValueError("could not safely compare output and input paths") from exc

def _archive_output_path(task_dir: Path, location: OutputLocation, file_name: str,
                         input_path: Path, image_paths: list[Path]) -> Path:
    """Validate the optional archive target after the main output is published."""
    archive_path = location.output_dir / file_name
    _check_delivery_path(task_dir, archive_path)
    if _paths_alias(task_dir / archive_path, input_path):
        raise ValueError("archive output must not refer to the input JSON file")
    if any(_paths_alias(task_dir / archive_path, path) for path in image_paths):
        raise ValueError("archive output must not overwrite an input image")
    _prepare_delivery_directory(task_dir, location.output_dir)
    _check_delivery_path(task_dir, archive_path)
    if _paths_alias(task_dir / archive_path, input_path):
        raise ValueError("archive output must not refer to the input JSON file")
    return archive_path

def _question_id_from_location(location: OutputLocation) -> str | None:
    """Return the validated questionId only when archival uses output/<questionId>."""
    if location.used_fallback:
        return None
    parts = location.output_dir.parts
    if len(parts) == 2 and parts[0] == "output" and parts[1]:
        return parts[1]
    return None


def _valid_ledger_entry(entry) -> bool:
    if not isinstance(entry, dict):
        return False
    for digest_key in ("main_sha256", "archive_sha256"):
        value = entry.get(digest_key)
        if not isinstance(value, str) or _LEDGER_DIGEST_RE.fullmatch(value) is None:
            return False
    for int_key in ("main_dev", "main_ino", "archive_dev", "archive_ino"):
        value = entry.get(int_key)
        if type(value) is not int or value < 0:
            return False
    pending = entry.get("pending")
    if pending is not None and not (isinstance(pending, list) and len(pending) == 3
            and isinstance(pending[0], str) and _LEDGER_DIGEST_RE.fullmatch(pending[0])
            and all(type(n) is int and n >= 0 for n in pending[1:])):
        return False
    return True


_LOCKED = ContextVar('archive_directory_locks', default=())


@contextmanager
def directory_lock(directory):
    """Serialize cooperating writers without creating or claiming a lock file."""
    try:
        import fcntl
    except ImportError as exc:
        raise OSError("Safe publication requires directory locking") from exc
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        identity = (os.getpid(), info.st_dev, info.st_ino)
        held = _LOCKED.get()
        if identity in held:
            yield
            return
        fcntl.flock(fd, fcntl.LOCK_EX)
        token = _LOCKED.set((*held, identity))
        try:
            yield
        finally:
            _LOCKED.reset(token)
    finally:
        os.close(fd)


def _ledger_path(task_dir, question_id):
    key = hashlib.sha256(question_id.encode('utf-8')).hexdigest()
    return task_dir / "output" / f".psl-archive-ledger-{key}.json"


def _read_archive_ledger(task_dir: Path, question_id: str) -> dict[str, dict] | None:
    """Read the current-turn archive ledger with O_NOFOLLOW; fail closed on mismatch or corruption."""
    if not question_id or not hasattr(os, "O_NOFOLLOW"):
        return None
    ledger_path = _ledger_path(task_dir, question_id)
    try:
        _check_delivery_path(task_dir, Path('output'), directory=True)
        if ledger_path.is_symlink():
            return None
        descriptor = os.open(ledger_path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_LEDGER_BYTES:
                return None
            raw = stream.read(_MAX_LEDGER_BYTES + 1)
        if len(raw) > _MAX_LEDGER_BYTES:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return None
    if (not isinstance(data, dict) or data.get("schema") != ARCHIVE_LEDGER_SCHEMA
            or data.get("question_id") != question_id):
        return None
    files = data.get("files")
    if not isinstance(files, dict):
        return None
    validated = {}
    for name, entry in files.items():
        if not isinstance(name, str) or not name or not _valid_ledger_entry(entry):
            return None
        validated[name] = dict(entry)
    return validated


def _record_archive_ledger(task_dir, question_id, file_name, **fields):
    directory = Path("output") / question_id
    _check_delivery_path(task_dir, directory, directory=True)
    with directory_lock(task_dir / directory):
        _update_ledger(task_dir, question_id, file_name, **fields)


def _update_ledger(task_dir: Path, question_id: str, file_name: str, *,
                           main_sha256: str, main_dev: int, main_ino: int,
                           archive_sha256: str, archive_dev: int, archive_ino: int, pending=None, staged_archive=None) -> None:
    """Atomically record a verified publication/archive pair for the current questionId."""
    if not question_id or not hasattr(os, "O_NOFOLLOW"):
        return
    ledger_path = _ledger_path(task_dir, question_id)
    if ledger_path.is_symlink():
        raise OSError("archive ledger path is a symlink")
    if ledger_path.exists():
        info = ledger_path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise OSError("archive ledger path is not a regular file")
    existing = _read_archive_ledger(task_dir, question_id)
    if existing is None and os.path.lexists(ledger_path):
        raise ValueError("Unrecognized archive ledger preserved")
    files = dict(existing) if existing is not None else {}
    files[file_name] = {
        "main_sha256": main_sha256,
        "main_dev": main_dev,
        "main_ino": main_ino,
        "archive_sha256": archive_sha256,
        "archive_dev": archive_dev,
        "archive_ino": archive_ino,
    }
    if pending is not None:
        files[file_name]['pending'] = pending
    if staged_archive is not None:
        files[file_name]['staged_archive'] = staged_archive
    payload = json.dumps(
        {"schema": ARCHIVE_LEDGER_SCHEMA, "question_id": question_id, "files": files},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(payload) > _MAX_LEDGER_BYTES:
        raise ValueError("Archive ledger capacity exceeded")
    tmp_path = task_dir / f".psl-archive-ledger-{secrets.token_hex(12)}.tmp"
    descriptor = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    tmp_info = os.fstat(descriptor)
    tmp_identity = (tmp_info.st_dev, tmp_info.st_ino)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = -1
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        current = tmp_path.lstat()
        if (current.st_dev, current.st_ino) != tmp_identity or not stat.S_ISREG(current.st_mode):
            raise OSError("ledger temporary file identity changed")
        if ledger_path.is_symlink():
            raise OSError("archive ledger path became a symlink")
        if existing is None:
            os.link(tmp_path, ledger_path, follow_symlinks=False)
        else:
            current = ledger_path.lstat()
            if (current.st_dev, current.st_ino, current.st_ctime_ns) != (info.st_dev, info.st_ino, info.st_ctime_ns):
                raise ValueError("Archive ledger changed before update")
            os.replace(tmp_path, ledger_path)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        try:
            current = tmp_path.lstat()
            if (current.st_dev, current.st_ino) != tmp_identity:
                raise OSError("ledger temporary file identity changed; retained")
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise ArchiveCleanupError("Ledger temporary cleanup incomplete: " + str(exc),
                                      tmp_path.name) from exc


def _stage_and_publish_archive(task_dir: Path, main_output: Path, location: OutputLocation,
                               file_name: str, input_path: Path, image_paths: list[Path],
                               *, verify_candidate=None, defer_cleanup=None,
                               replace_expected_identity=None) -> Path:
    """Stage a complete copy, verify it, and publish either exclusively or via verified replacement."""
    archive_output = _archive_output_path(task_dir, location, file_name, input_path, image_paths)
    main_path = task_dir / main_output
    archive_path = task_dir / archive_output
    archive_mode = stat.S_IMODE(main_path.stat().st_mode)

    # Declare this invocation's candidate before exclusively creating it.
    temporary_name = str(task_dir / f".archive-{secrets.token_hex(16)}.tmp")
    descriptor = os.open(temporary_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    info = os.fstat(descriptor)
    temporary_identity = (info.st_dev, info.st_ino)

    def remove_owned_temporary():
        current = os.stat(temporary_name, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != temporary_identity:
            raise OSError("temporary file identity changed; retained")
        os.unlink(temporary_name)

    def cleanup():
        errors = []
        try:
            remove_owned_temporary()
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(f"temporary cleanup failed: {exc}")
        finally:
            try:
                os.close(descriptor)
            except OSError as exc:
                errors.append(f"descriptor close failed: {exc}")
        if errors:
            temporary_path = Path(temporary_name).relative_to(task_dir).as_posix()
            raise ArchiveCleanupError("; ".join(errors), temporary_path)

    primary = None
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as archive_file:
            with main_path.open("rb") as main_file:
                shutil.copyfileobj(main_file, archive_file)
            archive_file.flush()
            os.fchmod(archive_file.fileno(), archive_mode)
            os.fsync(archive_file.fileno())
        current = os.stat(temporary_name, follow_symlinks=False)
        if (current.st_dev, current.st_ino) != temporary_identity:
            raise OSError("temporary file identity changed; retained")
        if verify_candidate is not None:
            verify_candidate(Path(temporary_name).relative_to(task_dir))
            verified = os.stat(temporary_name, follow_symlinks=False)
            if ((verified.st_dev, verified.st_ino) != temporary_identity or verified.st_nlink != 1
                    or (verified.st_mode, verified.st_size, verified.st_mtime_ns, verified.st_ctime_ns)
                    != (current.st_mode, current.st_size, current.st_mtime_ns, current.st_ctime_ns)):
                raise OSError("temporary file changed before archive publication")
        if replace_expected_identity is None:
            try:
                # Publication refuses a target appearing after validation. Never replace.
                os.link(temporary_name, archive_path, follow_symlinks=False)
            except FileExistsError as exc:
                raise ArchiveConflictError("Archive target already exists; existing archive preserved") from exc
        else:
            _check_delivery_path(task_dir, archive_output)
            try:
                target_stat = os.stat(archive_path, follow_symlinks=False)
            except FileNotFoundError as exc:
                raise ArchiveConflictError("Archive target disappeared before same-turn replacement") from exc
            if (not stat.S_ISREG(target_stat.st_mode)
                    or (target_stat.st_dev, target_stat.st_ino) != replace_expected_identity):
                raise ArchiveConflictError("Archive target changed before same-turn replacement; existing archive preserved")
            os.replace(temporary_name, archive_path)
    except BaseException as exc:
        primary = exc
        raise
    finally:
        if defer_cleanup is not None:
            # Keep the temporary inode pinned until the batch finishes verifying its archives.
            defer_cleanup(cleanup)
        else:
            try:
                cleanup()
            except ArchiveCleanupError as exc:
                if primary is None:
                    raise
                raise ArchiveCleanupError(f"{primary}; {exc}", exc.temporary_residuals[0],
                                          error_code=getattr(primary, 'error_code', None)) from primary
    return archive_output


def _copy_main_to_archive(task_dir: Path, main_output: Path, location: OutputLocation,
                          file_name: str, input_path: Path, image_paths: list[Path],
                          *, verify_candidate=None, defer_cleanup=None,
                          ) -> Path:
    """Publish a complete copy exclusively; never overwrite an existing archive."""
    return _stage_and_publish_archive(
        task_dir, main_output, location, file_name, input_path, image_paths,
        verify_candidate=verify_candidate, defer_cleanup=defer_cleanup,
        replace_expected_identity=None,
    )


def _replace_main_to_archive(task_dir: Path, main_output: Path, location: OutputLocation,
                             file_name: str, input_path: Path, image_paths: list[Path],
                             *, expected_target_identity: tuple[int, int],
                             verify_candidate=None, defer_cleanup=None,
                             ) -> Path:
    """Atomically replace a same-turn ledger-verified archive target."""
    return _stage_and_publish_archive(
        task_dir, main_output, location, file_name, input_path, image_paths,
        verify_candidate=verify_candidate, defer_cleanup=defer_cleanup,
        replace_expected_identity=expected_target_identity,
    )
