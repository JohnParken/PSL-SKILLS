"""Optional, bounded, offline OCR for one page of a PDF snapshot."""

from __future__ import annotations

import errno
import json
import os
import re
import selectors
import shutil
import struct
import subprocess
import time
import unicodedata

OCR_TIMEOUT_SECONDS = 12
OCR_RENDER_DPI = 220
MAX_OCR_OUTPUT_CHARACTERS = 100_000
MAX_OCR_OUTPUT_BYTES = MAX_OCR_OUTPUT_CHARACTERS * 4 + 3
MAX_OCR_STDERR_BYTES = 32_768
MAX_LANGUAGE_SPEC_LENGTH = 64
_LANGUAGE_SPEC_PATTERN = re.compile(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*\Z")
_LANGUAGE_ERROR_MARKERS = (
    "failed loading language",
    "error opening data file",
    "could not initialize tesseract",
)

__all__ = ["OCR_TIMEOUT_SECONDS", "check_ocr_languages", "read_ocr", "valid_languages"]


def read_ocr(data: bytes, page_number: int, languages: str, *, crop=None) -> tuple[str, str | None]:
    """OCR one selected PDF page and return text plus a stable diagnostic."""
    output, issue, _ = _recognize(data, page_number, languages, crop, layout=False)
    if output is None:
        return "", issue or "ocr_failed"
    text, text_issue = _clean_output(output)
    return text, issue or text_issue


def read_ocr_layout(data, page_number, languages, *, crop=None):
    """Return bounded text lines, page-relative boxes and minimum word confidence."""
    output, issue, size = _recognize(data, page_number, languages, crop, layout=True)
    if output is None:
        return [], issue or "ocr_failed"
    blocks, layout_issue = _parse_layout(output, size, crop)
    return blocks, layout_issue if layout_issue not in (None, "ocr_empty") else issue or layout_issue


def _tesseract_executable():
    search_path = os.pathsep.join(entry for entry in os.get_exec_path() if os.path.isabs(entry))
    executable = shutil.which("tesseract", path=search_path)
    if executable is None:
        return None
    task_root = os.path.realpath(os.getcwd())
    if os.path.commonpath((task_root, os.path.realpath(executable))) == task_root:
        return None
    return executable


def check_ocr_languages(languages):
    """Check availability without opening or rendering a PDF."""
    executable = _tesseract_executable()
    if executable is None:
        return "ocr_unavailable"
    status, output, _, problem = _capture_tesseract([executable, "--list-langs"], b"")
    if problem:
        return problem
    if status != 0:
        return "ocr_failed"
    available = set(output.decode("utf-8", errors="replace").splitlines()[1:])
    if not set(languages.split("+")).issubset(available):
        return "ocr_language_unavailable"
    return None


def _recognize(data, page_number, languages, crop, *, layout):
    executable = _tesseract_executable()
    if executable is None:
        return None, "ocr_unavailable", None
    if not valid_languages(languages):
        return None, "ocr_language_unavailable", None

    try:
        png, dpi, issue = _render_page_png(data, page_number, crop)
    except MemoryError:
        raise
    except Exception:
        return None, "ocr_render_failed", None
    if issue is not None or png is None or dpi is None:
        return None, issue or "ocr_render_failed", None

    try:
        size = struct.unpack_from('>II', png, 16)
        output, issue = _run_tesseract(executable, png, languages, dpi, layout=layout)
    except MemoryError:
        raise
    except Exception:
        return None, "ocr_failed", None
    return output, issue, size


def _parse_layout(output, size, crop):
    expected = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext'
    try:
        lines = output.decode('utf-8').splitlines()
    except UnicodeDecodeError:
        return [], 'ocr_failed'
    if not lines:
        return [], 'ocr_empty'
    if lines[0] != expected:
        return [], 'ocr_failed'
    groups = {}
    issue = None
    for line in lines[1:]:
        parts = line.split('\t', 11)
        if not parts or parts[0] != '5':
            continue
        try:
            key, box, confidence, word = _layout_word(parts, size)
        except (IndexError, ValueError, OverflowError):
            issue = 'ocr_layout_unreadable'
            continue
        if not word:
            continue
        if key not in groups and len(groups) >= 300:
            issue = 'ocr_layout_limit'
            break
        groups.setdefault(key, []).append((box, confidence, word))
    records = []
    for words in groups.values():
        record = _layout_line(words, size, crop)
        if len(json.dumps(record, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) > 1800:
            issue = 'ocr_layout_limit'
        else:
            records.append(record)
    return records, issue or (None if records else 'ocr_empty')


def _layout_word(parts, size):
    key = tuple(int(value) for value in parts[1:5])
    left, top, width, height = (int(value) for value in parts[6:10])
    confidence = float(parts[10])
    clean, issue = _clean_output(parts[11].encode('utf-8'))
    out_of_bounds = min(left, top) < 0 or left + width > size[0] or top + height > size[1]
    if out_of_bounds or min(width, height) <= 0 or not 0 <= confidence <= 100 or issue not in (None, 'ocr_empty'):
        raise ValueError('Invalid OCR word')
    return key, (left, top, left + width, top + height), confidence, clean


def _layout_line(words, size, crop):
    left, top, right, bottom = crop or (0, 0, 1, 1)
    box = (min(word[0][0] for word in words), min(word[0][1] for word in words),
           max(word[0][2] for word in words), max(word[0][3] for word in words))
    region = [left + (right - left) * box[0] / size[0], top + (bottom - top) * box[1] / size[1],
              left + (right - left) * box[2] / size[0], top + (bottom - top) * box[3] / size[1]]
    return {'ocr_line': {'text': ' '.join(word[2] for word in words), 'bbox': [round(value, 6) for value in region],
                         'min_word_confidence': round(min(word[1] for word in words), 1)}}


def valid_languages(languages: str) -> bool:
    """Validate an OCR language specification before process execution."""
    return (
        isinstance(languages, str)
        and 0 < len(languages) <= MAX_LANGUAGE_SPEC_LENGTH
        and _LANGUAGE_SPEC_PATTERN.fullmatch(languages) is not None
    )


def _render_page_png(data, page_number, crop=None):
    from pdf_render import render_page

    rendered, issue = render_page(data, page_number, crop, dpi=OCR_RENDER_DPI, grayscale=True, adaptive=True)
    if rendered is not None:
        return rendered.png, rendered.dpi, None
    diagnostic = {"render_limit": "ocr_limit", "render_invalid_crop": "ocr_invalid_crop"}.get(issue, "ocr_render_failed")
    return None, None, diagnostic


def _run_tesseract(
    executable: str, png: bytes, languages: str, dpi: int, *, layout: bool = False
) -> tuple[bytes | None, str | None]:
    argv = [executable, "stdin", "stdout", "-l", languages, "--dpi", str(dpi)]
    if layout:
        argv.extend(("-c", "tessedit_create_tsv=1"))
    status, output, stderr, problem = _capture_tesseract(argv, png)
    if problem:
        return None, problem
    stderr_text = stderr.decode("utf-8", errors="replace").casefold()
    language_issue = "ocr_language_unavailable" if any(marker in stderr_text for marker in _LANGUAGE_ERROR_MARKERS) else None
    if status != 0:
        return None, language_issue or "ocr_failed"
    return output, language_issue


def _capture_tesseract(argv, stdin):
    environment = dict(os.environ)
    environment["OMP_THREAD_LIMIT"] = "1"
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
        )
    except OSError as exc:
        if isinstance(exc, PermissionError) or exc.errno in (errno.EPERM, errno.EACCES):
            return None, b"", b"", "ocr_subprocess_forbidden"
        return None, b"", b"", "ocr_unavailable"

    if process.stdin is None or process.stdout is None or process.stderr is None:
        process.kill()
        process.wait()
        return None, b"", b"", "ocr_failed"

    output = bytearray()
    stderr = bytearray()
    selector = None
    streams = (process.stdin, process.stdout, process.stderr)
    input_offset = 0
    failure = None
    killed = False
    deadline = time.monotonic() + OCR_TIMEOUT_SECONDS
    cleanup_deadline = None

    def stop_process() -> None:
        nonlocal killed, cleanup_deadline
        if not killed:
            killed = True
            cleanup_deadline = time.monotonic() + 1
            try:
                process.kill()
            except OSError:
                pass

    try:
        selector = selectors.DefaultSelector()
        for stream in streams:
            os.set_blocking(stream.fileno(), False)
        selector.register(process.stdin, selectors.EVENT_WRITE, "stdin")
        selector.register(process.stdout, selectors.EVENT_READ, "stdout")
        selector.register(process.stderr, selectors.EVENT_READ, "stderr")

        while selector.get_map():
            now = time.monotonic()
            if not killed and now >= deadline:
                failure = "ocr_timeout"
                stop_process()
            if killed and cleanup_deadline is not None and now >= cleanup_deadline:
                break

            timeout = 0.05
            if not killed:
                timeout = min(timeout, max(0, deadline - now))
            events = selector.select(timeout)
            for key, _ in events:
                stream = key.fileobj
                kind = key.data
                if kind == "stdin":
                    try:
                        written = os.write(stream.fileno(), stdin[input_offset:input_offset + 8_192])
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        written = 0
                    if written > 0:
                        input_offset += written
                    if written == 0 or input_offset >= len(stdin):
                        selector.unregister(stream)
                        stream.close()
                else:
                    try:
                        chunk = os.read(stream.fileno(), 8_192)
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(stream)
                        stream.close()
                        continue
                    if kind == "stdout":
                        remaining = max(0, MAX_OCR_OUTPUT_BYTES - len(output))
                        output.extend(chunk[:remaining])
                        if len(chunk) > remaining:
                            failure = "ocr_limit"
                            stop_process()
                    else:
                        remaining = max(0, MAX_OCR_STDERR_BYTES - len(stderr))
                        stderr.extend(chunk[:remaining])
        if failure is None:
            # A program can close its stdout and stderr before it exits.
            try:
                process.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                failure = "ocr_timeout"
    except MemoryError:
        raise
    except Exception:
        failure = failure or "ocr_failed"
    finally:
        if process.poll() is None:
            stop_process()
        _close_capture_streams(selector, streams)
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            stop_process()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                failure = failure or "ocr_failed"

    if failure is not None:
        return None, b"", b"", failure
    return process.returncode, bytes(output), bytes(stderr), None


def _close_capture_streams(selector, streams):
    """Release pipes even when the capture loop has already closed some of them."""
    for stream in streams:
        if selector is not None:
            try:
                selector.unregister(stream)
            except (KeyError, ValueError):
                pass
        try:
            stream.close()
        except (OSError, ValueError):
            pass
    if selector is not None:
        selector.close()


def _clean_output(output: bytes) -> tuple[str, str | None]:
    if len(output) > MAX_OCR_OUTPUT_BYTES:
        return "", "ocr_limit"
    try:
        text = output.decode("utf-8")
    except UnicodeDecodeError:
        return "", "ocr_failed"

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFC", text)
    cleaned: list[str] = []
    for character in text:
        if character == "\n":
            cleaned.append(character)
        elif character == "\t":
            cleaned.append(" ")
        elif character in {"\u200c", "\u200d"}:
            cleaned.append(character)
        elif unicodedata.category(character) not in {"Cc", "Cf", "Cs"}:
            cleaned.append(character)
    result = "".join(cleaned).strip(" \n")
    if len(result) > MAX_OCR_OUTPUT_CHARACTERS:
        return "", "ocr_limit"
    if not result:
        return "", "ocr_empty"
    return result, None
