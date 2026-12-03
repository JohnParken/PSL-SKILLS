"""Independent read-only API for compatible binary and PresentationML presentations."""
from pathlib import Path
import json
import struct
import sys
import zipfile
import zlib

if __name__ == "__main__":
    print("Use dps_cli.py for command-line reading.", file=sys.stderr)
    raise SystemExit(2)

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from dps_access import MAX_INPUT, check_environment, read_input
from dps_binary import read_binary
from dps_cfb import SIGNATURE
from dps_ooxml import read_ooxml
from dps_records import ReadError


def _failure(exc):
    if isinstance(exc, zipfile.BadZipFile):
        return ReadError("invalid_structure", "Invalid ZIP member, directory or checksum")
    if isinstance(exc, zlib.error):
        return ReadError("invalid_structure", "Invalid compressed data stream")
    if isinstance(exc, UnicodeError):
        return ReadError("invalid_structure", "Malformed encoded presentation text")
    reason = str(exc).split(":", 1)[0]
    if reason.startswith("stream ("):
        reason = "Invalid compound stream allocation"
    if "Encrypted ZIP" in reason:
        return ReadError("encrypted_unsupported", "Encrypted ZIP member")
    if any(word in reason.lower() for word in ("budget", "limit", "exceeds", "oversized")):
        return ReadError("resource_limit", reason[:180])
    return ReadError("invalid_structure", reason[:180] or "Invalid presentation structure")


def read_bytes(data, *, notes=True):
    """Read an immutable bounded byte string and return the DPS document schema."""
    check_environment()
    if type(notes) is not bool or not isinstance(data, bytes) or len(data) > MAX_INPUT:
        raise ReadError("invalid_input", "Expected at most 32 MiB of immutable bytes and a boolean notes option")
    output_bytes = 0
    encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"))

    def make_slide(number, blocks, note_blocks, issues):
        nonlocal output_bytes
        # An outline string can be referenced by many shapes. Charge every use before joining titles
        # or materializing a serialized page. The final projection omits duplicate per-title wrappers.
        for chunk in encoder.iterencode([number, blocks, note_blocks, issues]):
            output_bytes += len(chunk.encode("utf-8"))
            if output_bytes > MAX_INPUT:
                raise ReadError("resource_limit", "Decoded presentation content exceeds 32 MiB")
        slide = {"slide_number": number}
        titles = [b["text"] for b in blocks if b["kind"] == "title"]
        if titles:
            slide["title"] = "\n".join(titles)
        body = [b for b in blocks if b["kind"] != "title"]
        if body:
            slide["blocks"] = body
        if note_blocks:
            slide["notes"] = note_blocks
        if issues:
            slide["issues"] = issues
        return slide

    try:
        if data.startswith(SIGNATURE):
            fmt, reader = "ms_ppt", read_binary
        elif data.startswith(b"PK\x03\x04"):
            fmt, reader = "presentationml", read_ooxml
        else:
            raise ReadError("unsupported_format", "Unrecognized presentation container")
        slides, issues = reader(data, notes, make_slide)
    except ReadError:
        raise
    except (ValueError, zipfile.BadZipFile, zlib.error, struct.error, NotImplementedError) as exc:
        raise _failure(exc) from exc
    return {"schema_version": "dps_document_v1", "format": fmt, "slides": slides, "issues": issues,
            "status": "partial" if issues or any(s.get("issues") for s in slides) else "ok"}


def read(path, *, notes=True):
    """Read one validated top-level presentation filename from the current directory."""
    check_environment()
    return read_bytes(read_input(path), notes=notes)
