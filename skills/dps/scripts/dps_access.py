"""Read user-selected, top-level files without following links or writing."""
import os
from pathlib import Path
import stat
import sys
from xml.parsers import expat

from dps_records import ReadError


MAX_INPUT = 32 * 1024 * 1024
SUFFIXES = {".dps", ".dpt", ".ppt", ".pot"}


def check_environment():
    """Check interpreter, Expat and no-follow file APIs required by the reader."""
    if sys.version_info < (3, 10) or expat.version_info < (2, 6, 0):
        raise ReadError("environment_error", "Python >=3.10 and Expat >=2.6.0 are required")
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise ReadError("environment_error", "Start the standard-library reader with -I -S -B")
    if (not all(hasattr(os, flag) for flag in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK"))
            or os.open not in os.supports_dir_fd or os.stat not in os.supports_dir_fd
            or os.stat not in os.supports_follow_symlinks):
        raise ReadError("environment_error", "Directory-relative no-follow file access is required")


def read_input(name):
    """Read one bounded top-level presentation file without following links."""
    name = os.fspath(name)
    if isinstance(name, str) and name.startswith("./"):
        name = name[2:]
    if (not isinstance(name, str) or not name or any(ch in name for ch in "/\\:\x00")
            or any(ord(ch) < 32 for ch in name) or Path(name).suffix.lower() not in SUFFIXES):
        raise ReadError("invalid_input", "Use a top-level .dps, .dpt, .ppt or .pot filename")
    root = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=root)
        with os.fdopen(fd, "rb") as handle:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_INPUT:
                raise ReadError("invalid_input", "Input must be a regular file of at most 32 MiB")
            data = handle.read(before.st_size + 1)
            after = os.stat(name, dir_fd=root, follow_symlinks=False)
            attrs = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
            if len(data) != before.st_size or any(getattr(before, key) != getattr(after, key) for key in attrs):
                raise ReadError("input_changed", "Input identity or contents changed during read")
            return data
    finally:
        os.close(root)
