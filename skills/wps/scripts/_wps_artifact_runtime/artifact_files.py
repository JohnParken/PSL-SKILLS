"""Format-independent task paths and atomic archive copies; no DOCX imports."""
from __future__ import annotations
import os
from pathlib import Path, PureWindowsPath
import shutil
import stat
import secrets
from .output_location import OutputLocation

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

def _copy_main_to_archive(task_dir: Path, main_output: Path, location: OutputLocation,
                          file_name: str, input_path: Path, image_paths: list[Path],
                          *, verify_candidate=None, defer_cleanup=None,
                          ) -> Path:
    """Publish a complete copy exclusively; never overwrite an existing archive."""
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
        try:
            # Publication refuses a target appearing after validation. Never replace.
            os.link(temporary_name, archive_path, follow_symlinks=False)
        except FileExistsError as exc:
            raise ArchiveConflictError("Archive target already exists; existing archive preserved") from exc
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
