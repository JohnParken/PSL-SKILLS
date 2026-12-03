#!/usr/bin/env python3
"""Read current slide content as bounded JSON on stdout."""
import argparse
import hashlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dps_access import check_environment, read_input
from dps_page import DEFAULT_BYTES, MIN_BYTES, UsageError, content_page, line
from dps_records import ReadError


def main(argv=None):
    """Validate CLI options, read the selected deck and emit bounded JSON."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("input", nargs="?", help="top-level .dps, .dpt, .ppt or .pot filename")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify read-only runtime requirements")
    mode.add_argument("--summary", action="store_true")
    mode.add_argument("--search", metavar="TEXT")
    mode.add_argument("--profile", choices=["full"], help="all supported content, with the same page budget")
    parser.add_argument("--slides", metavar="1,3-5")
    parser.add_argument("--notes", choices=["include", "omit"], default="include")
    parser.add_argument("--cursor")
    parser.add_argument("--max-output-bytes", type=int, default=DEFAULT_BYTES)
    parser.add_argument("--within-slide", action="store_true", help="allow within-slide continuation (already the default)")
    args = parser.parse_args(argv)
    if args.check == bool(args.input):
        parser.error("provide one filename or use --check alone")
    try:
        check_environment()
        from read_dps import read_bytes
        if args.check:
            print("environment-ok")
            return 0
        if not MIN_BYTES <= args.max_output_bytes <= DEFAULT_BYTES:
            raise UsageError(f'CLI byte budget must be {MIN_BYTES}..{DEFAULT_BYTES}')
        data = read_input(args.input)
        doc = read_bytes(data, notes=args.notes == "include")
        page = content_page(doc, hashlib.sha256(data).hexdigest(), slides=args.slides, notes=args.notes,
                            query=args.search, overview=args.summary, cursor=args.cursor, max_bytes=args.max_output_bytes)
        wire = line(page)
        if len(wire) > args.max_output_bytes:
            raise UsageError('Response metadata exceeds the CLI byte budget')
        sys.stdout.buffer.write(wire)
        return 3 if page["status"] == "partial" else 0
    except (ReadError, UsageError, OSError, ImportError) as exc:
        if isinstance(exc, UsageError):
            code, message, status = "invalid_arguments", str(exc), 2
        elif isinstance(exc, ImportError):
            code, message, status = "environment_error", "A required runtime module could not be loaded", 1
        elif isinstance(exc, OSError):
            code, message, status = "input_unavailable", "Could not open a regular top-level input file", 1
        else:
            code, message, status = exc.code, str(exc), 1
        budget = args.max_output_bytes if MIN_BYTES <= args.max_output_bytes <= DEFAULT_BYTES else DEFAULT_BYTES
        wire = line({"status": "error", "code": code, "message": message})
        if len(wire) > budget:
            wire = line({"status": "error", "code": code, "message_truncated": True})
        sys.stdout.buffer.write(wire)
        return status


if __name__ == "__main__":
    raise SystemExit(main())
