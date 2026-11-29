#!/usr/bin/env python3
"""PSL PPTX: standard-library creation, inspection and structural validation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


# -I deliberately removes the script directory from sys.path. Add only this
# installed skill's two code roots; never add the task directory or PYTHONPATH.
SCRIPTS_ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS_ROOT), str(SCRIPTS_ROOT / "_engine")]

from pptx_core.inspection import DEFAULT_MAX_OUTPUT_BYTES, MAX_MAX_OUTPUT_BYTES, MIN_MAX_OUTPUT_BYTES
from pptx_core.runtime import RESULT_SCHEMA, TaskError, check, create, environment, read_presentation


class CommandParser(argparse.ArgumentParser):
    """Keep argument failures inside the JSON result contract."""

    def error(self, message: str) -> None:
        raise TaskError(message, "invalid_arguments")


def parser() -> argparse.ArgumentParser:
    result = CommandParser(description=__doc__)
    commands = result.add_subparsers(dest="command", required=True, parser_class=CommandParser)
    check_parser = commands.add_parser("check", help="Check isolated runtime and in-memory export")
    check_parser.add_argument("--write-probe", action="store_true", help="Create, read and remove a unique task-directory probe")
    create_parser = commands.add_parser("create", help="Create a new editable PPTX from a JSON deck")
    create_parser.add_argument("config", help="Task-relative JSON filename, or - for stdin")
    create_parser.add_argument("output", help="New bare .pptx filename in the task root; never overwritten")
    create_parser.add_argument("--dry-run", action="store_true",
                               help="Validate config, SVGs, conversion and OOXML in memory without writing or archiving")
    create_parser.add_argument("--verbose", action="store_true", help="Keep full write and archive diagnostics")
    create_parser.add_argument("--readback", action="store_true",
                               help="Inspect the published .pptx from disk, verify SHA-256, and attach a compact readback summary")
    for command in ("inspect", "validate"):
        command_parser = commands.add_parser(command, help=f"{command.title()} a supported PPTX package")
        command_parser.add_argument("input", help="Task-relative .pptx filename")
        if command == "inspect":
            command_parser.add_argument("--summary", action="store_true",
                                        help="Return deck architecture overview (heading preview, object/paragraph counts, diagnostics) without full text")
            command_parser.add_argument("--slides", help="Ascending 1-based ranges, for example 1-3,5")
            command_parser.add_argument("--notes", choices=("include", "omit"), default="include")
            command_parser.add_argument(
                "--max-output-bytes", type=int,
                help=f"Whole JSON UTF-8 budget including newline ({MIN_MAX_OUTPUT_BYTES}..{MAX_MAX_OUTPUT_BYTES}; default {DEFAULT_MAX_OUTPUT_BYTES} unless --full)",
            )
            command_parser.add_argument("--cursor", help="Opaque continuation; repeat all original options")
            command_parser.add_argument(
                "--within-slide", action="store_true",
                help=f"Opt in to lossless JSON-text fragments within a slide (uses --max-output-bytes or default {DEFAULT_MAX_OUTPUT_BYTES})",
            )
            command_parser.add_argument(
                "--full", action="store_true",
                help="Return unbounded full output without default pagination cap; incompatible with --max-output-bytes, --cursor, --within-slide",
            )
            command_parser.add_argument(
                "--view", choices=("compact", "standard"), default="compact",
                help="Output projection: compact (default) deduplicates table text and trims verbose table/chart metadata; standard keeps full machine schema",
            )
            command_parser.add_argument(
                "--search",
                help="Case-insensitive substring filter across slide text, tables, charts and included notes (1..500 chars)",
            )
            command_parser.add_argument("--allow-png-zero-padding", action="store_true",
                                        help="Inspect with bounded non-standard PNG zero padding; report partial")
            command_parser.add_argument(
                "--allow-office-compat", action="store_true",
                help="Inspect Office packages with passive media/fonts/actions or narrowly scoped metadata exceptions as partial (exit 3)",
            )
    return result


def _write_receipt(value: dict) -> dict:
    """Project only verified clean writes and the known missing-host-config case."""
    if (value.get("structural_validation") != "passed" or value.get("temporary_files")
            or value.get("temporary_residuals")):
        return value
    files = value.get("files") or []
    if len(files) != 1 or files[0].get("output") != value["output"]:
        return value
    item = files[0]
    success = (
        value.get("archive_status") == "success" and not value.get("warnings")
        and item.get("archive_verified") is True
        and item.get("archive_status") in ("copied", "already_archived")
    )
    missing_host = (
        value.get("archive_status") == item.get("archive_status") == "failed"
        and value.get("reason_code") == item.get("reason_code") == "current_question_id_unavailable"
        and value.get("warnings") == ["Current host questionId is unavailable or invalid; archive not performed"]
    )
    if not (success or missing_host):
        return value
    fields = (
        "output", "slide_count", "sha256", "structural_validation", "visual_validation",
        "archive_status", "archive_user_notice", "reason_code", "readback",
        "layout_warnings", "sanitized_control_chars", "diagnostics",
    )
    if missing_host:
        fields += ("temporary_files",)
    return {key: value[key] for key in fields if key in value}


def main(argv: list[str] | None = None) -> int:
    command = None
    args = None
    try:
        args = parser().parse_args(argv)
        command = args.command
        environment()
        if command == "check":
            value = check(write_probe=args.write_probe)
        elif command == "create":
            value = create(args.config, args.output, dry_run=args.dry_run, readback=args.readback)
        else:
            options = None
            if command == "inspect":
                if args.full and (args.max_output_bytes is not None or args.cursor is not None or args.within_slide):
                    raise TaskError("--full cannot be combined with --max-output-bytes, --cursor or --within-slide", "invalid_arguments")
                effective_budget = (
                    None if args.full
                    else (args.max_output_bytes if args.max_output_bytes is not None else DEFAULT_MAX_OUTPUT_BYTES)
                )
                options = {
                    "summary": args.summary,
                    "slides": args.slides,
                    "notes": args.notes,
                    "max_output_bytes": effective_budget,
                    "cursor": args.cursor,
                    "within_slide": args.within_slide,
                    "view": args.view,
                    "search": args.search,
                }
            value = read_presentation(args.input, inspect=command == "inspect",
                                      allow_png_zero_padding=getattr(args, 'allow_png_zero_padding', False),
                                      allow_office_compat=getattr(args, 'allow_office_compat', False),
                                      inspection_options=options)
        if command == "create" and not args.verbose and not args.dry_run:
            value = _write_receipt(value)
        print(json.dumps({"schema": RESULT_SCHEMA, "ok": True, "command": command, **value}, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":") if command == "create" else None))
        return 3 if value.get('structural_validation') == 'partial' else 0
    except (ValueError, RuntimeError, OSError, OverflowError, RecursionError, TypeError, KeyError, IndexError) as error:
        if isinstance(error, TaskError):
            code = getattr(error, "code")
            message = str(error)
        elif isinstance(error, FileExistsError):
            code = "output_exists"
            message = "Output already exists; choose a new filename"
        elif isinstance(error, OSError):
            code = "io_error"
            message = "Task file operation failed; verify access and available storage"
        else:
            code = "conversion_or_validation_failed"
            message = str(error)
        # Avoid exposing machine-specific installation paths from lower layers.
        message = message.replace(str(SCRIPTS_ROOT.parent), "<skill-root>")
        raw_budget = getattr(args, "max_output_bytes", None)
        if command == "inspect" and raw_budget is None and not getattr(args, "full", False):
            budget = DEFAULT_MAX_OUTPUT_BYTES
        else:
            budget = raw_budget
        bounded_error = isinstance(budget, int) and MIN_MAX_OUTPUT_BYTES <= budget <= MAX_MAX_OUTPUT_BYTES
        if not bounded_error:
            message = message[:4000]
        failure = {"schema": RESULT_SCHEMA, "ok": False, "command": command, "error": {"code": code, "message": message}}
        if bounded_error:
            while len((json.dumps(failure, ensure_ascii=False) + "\n").encode("utf-8")) > budget:
                failure["error"]["message"] = failure["error"]["message"][:-32]
                failure["error"]["message_truncated"] = True
                failure["error"]["full_diagnostic"] = "stderr"
        print(json.dumps(failure, ensure_ascii=False))
        print(f"pptx: {code}: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
