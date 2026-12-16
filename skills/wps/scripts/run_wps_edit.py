#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Controlled in-place and derivative editing for WPS (.wps) documents."""

from typing import Dict, Any, List, Optional
import argparse
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from wps_rtf_builder import build_document_from_spec
from wps_rtf_doc_builder import table_cell_text
from wps_rtf_edit_support import (
    RTF_ALIGNMENTS as _RTF_ALIGNMENTS,
    prepare_rtf_cell_styles as _rtf_cell_styles,
    remap_rtf_colors as _remap_rtf_colors,
    replace_cell_style_text as _replace_cell_style_text,
    replace_text_in_runs as _replace_text_in_runs,
)
from read_wps import read_bytes, ParseError
from wps_selective import detect_heading
from wps_access import read_input
from wps_table_fill import edit_cell_coordinates, edit_operation_type, keyed_result_files, prepare_edit_operations
from wps_table_view import ooxml_reflow_body


MAX_EDIT_SPEC_BYTES = 2 * 1024 * 1024  # 2 MiB

_SOURCE_TEXT_CONTROL_REPLACEMENTS = {
    "\x07": "\t",
    "\x0b": "\n",
    "\x0c": "\n",
}
_SOURCE_TEXT_CONTROL_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _normalize_recovered_text_controls(text: str, counts: Optional[Dict[str, int]] = None) -> str:
    """Make recovered source text safe for RTF while retaining visible control boundaries."""
    def replace(match):
        char = match.group(0)
        code = ord(char)
        if counts is not None:
            key = f"U+{code:04X}"
            counts[key] = counts.get(key, 0) + 1
        return _SOURCE_TEXT_CONTROL_REPLACEMENTS.get(char, "\ufffc")

    return _SOURCE_TEXT_CONTROL_PATTERN.sub(replace, text)


def _normalize_source_text_controls(paragraphs, tables) -> Dict[str, int]:
    """Normalize recovered paragraphs and cells once, counting only source evidence."""
    counts: Dict[str, int] = {}
    for index, paragraph in enumerate(paragraphs):
        paragraphs[index] = _normalize_recovered_text_controls(paragraph, counts)
    for table in tables:
        for row in table:
            for index, cell in enumerate(row):
                row[index] = _normalize_recovered_text_controls(cell, counts)
    return dict(sorted(counts.items()))


def load_wps_to_blocks(input_path: Path, parsed=None, *, body_paragraphs=None) -> Any:
    """Parse existing WPS document into structured blocks and tables."""
    try:
        if parsed is None:
            parsed = read_bytes(read_input(input_path), source=str(input_path), reading_mode='standard', include_body_order=True)
    except ParseError as exc:
        raise RuntimeError(f"Failed to read input WPS document: {exc}") from exc

    if parsed.get("status") not in ("ok", "partial"):
        raise RuntimeError(f"Document parse status rejected: {parsed.get('status')}")

    if body_paragraphs is None and parsed.get('format') == 'ooxml-word' and parsed.get('tables'):
        body_paragraphs, _ = ooxml_reflow_body(parsed)
    raw_paragraphs = parsed.get("paragraphs", []) if body_paragraphs is None else body_paragraphs
    paragraphs = []
    for p in raw_paragraphs:
        if isinstance(p, dict):
            paragraphs.append(str(p.get("text", "")))
        else:
            paragraphs.append(str(p))

    tables = []
    for tbl in parsed.get("tables", []):
        rows = []
        for r in tbl.get("rows", []):
            cells = r.get('cells') if isinstance(r, dict) else r
            if not isinstance(cells, list) or any(not isinstance(cell, (str, dict)) for cell in cells):
                raise ValueError('Cannot map source row to physical cells for reflow')
            row_vals = [c.get("text", "") if isinstance(c, dict) else c for c in cells]
            rows.append(row_vals)
        tables.append(rows)

    return paragraphs, tables


def apply_edit_operations(
    paragraphs: List[str],
    tables: List[List[List[str]]],
    operations: List[Dict[str, Any]],
    table_cell_styles=None,
) -> Dict[str, Any]:
    """Apply an ordered list of edit operations to paragraphs and tables."""
    stats = {
        "text_replacements": 0,
        "paragraphs_modified": 0,
        "paragraphs_deleted": 0,
        "cells_updated": 0,
        "appended_blocks": [],
    }

    for op in operations:
        op_type = edit_operation_type(op)
        if op_type == "replace_text":
            find_str = op.get("find", "")
            replace_str = op.get("replace", "")
            if not find_str:
                continue

            for idx, p in enumerate(paragraphs):
                if find_str in p:
                    count = p.count(find_str)
                    paragraphs[idx] = p.replace(find_str, replace_str)
                    stats["text_replacements"] += count

            for t_idx, tbl in enumerate(tables):
                for r_idx, row in enumerate(tbl):
                    for c_idx, val in enumerate(row):
                        if find_str in val:
                            count = val.count(find_str)
                            updated = val.replace(find_str, replace_str)
                            tables[t_idx][r_idx][c_idx] = updated
                            if table_cell_styles is not None:
                                _replace_cell_style_text(
                                    table_cell_styles[t_idx][r_idx][c_idx],
                                    find_str, replace_str, updated,
                                )
                            stats["text_replacements"] += count

        elif op_type == "replace_paragraph":
            p_idx = int(op.get("index", 1)) - 1
            new_text = str(op.get("text", ""))
            if 0 <= p_idx < len(paragraphs):
                paragraphs[p_idx] = new_text
                stats["paragraphs_modified"] += 1
            else:
                raise IndexError(f"Paragraph index {p_idx + 1} out of range (1..{len(paragraphs)})")

        elif op_type == "delete_paragraph":
            p_idx = int(op.get("index", 1)) - 1
            if 0 <= p_idx < len(paragraphs):
                paragraphs.pop(p_idx)
                stats["paragraphs_deleted"] += 1
            else:
                raise IndexError(f"Paragraph index {p_idx + 1} out of range (1..{len(paragraphs)})")

        elif op_type == "update_cell":
            t_idx = int(op.get("table_index", 0))
            r_idx, c_idx = edit_cell_coordinates(op)
            new_val = table_cell_text(op.get("text", ""), f"update_cell[{t_idx}][{r_idx}][{c_idx}].text")
            if not 0 <= t_idx < len(tables):
                raise IndexError(f"Table index {t_idx} out of range (0..{len(tables) - 1})")
            tbl = tables[t_idx]
            if not 0 <= r_idx < len(tbl):
                raise IndexError(f"Row index {r_idx} out of range (0..{len(tbl) - 1})")
            row = tbl[r_idx]
            if not 0 <= c_idx < len(row):
                raise IndexError(f"Column index {c_idx} out of range (0..{len(row) - 1})")
            if 'expected_text' in op and row[c_idx] != op['expected_text']:
                raise ValueError('update_cell expected_text mismatch. Read the original table again before editing.')
            row[c_idx] = new_val
            if table_cell_styles is not None:
                _replace_cell_style_text(table_cell_styles[t_idx][r_idx][c_idx], None, None, new_val)
            stats["cells_updated"] += 1

        elif op_type == "append_blocks":
            extra_blocks = op.get("blocks", [])
            if isinstance(extra_blocks, list):
                stats["appended_blocks"].extend(extra_blocks)
        else:
            raise ValueError(f"Unsupported edit operation: {op_type}")

    return stats


_SKIP_DESTINATIONS = frozenset({
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object",
    "header", "footer", "headerl", "headerr", "headerf", "footerl", "footerr", "footerf",
    "footnote", "annotation", "themedata", "xmlnstbl", "rsidtbl",
})


def _extract_rtf_fidelity(source_bytes: bytes) -> Dict[str, Any]:
    """Extract top-level page breaks, table border modes, and paragraph runs from RTF bytes."""
    if not source_bytes.lstrip().startswith(b"{\\rtf"):
        return {"page_breaks_after": set(), "table_borders": {}, "para_runs": []}
    text = source_bytes.decode("latin1", errors="ignore")
    n = len(text)
    i = 0
    depth = 0
    skip_depth = None
    in_table = False
    in_row = False
    row_cells: List[set] = []
    cur_cell_borders: set = set()
    pending_edge: Optional[str] = None
    table_rows_borders: List[List[set]] = []
    block_idx = -1
    para_has_text = False
    page_breaks_after: set = set()
    table_borders: Dict[int, str] = {}
    table_idx = 0
    para_runs: List[List[Dict[str, Any]]] = []
    cur_runs: List[Dict[str, Any]] = []
    style_stack: List[Dict[str, Any]] = [{
        "bold": False, "italic": False, "underline": False, "color_idx": 0, "uc": 1,
    }]
    uc_skip = 0

    def _append_run_text(s: str) -> None:
        nonlocal para_has_text
        if not s:
            return
        para_has_text = True
        if in_table or in_row or skip_depth is not None:
            return
        st = style_stack[-1]
        run_spec: Dict[str, Any] = {"text": s}
        if st["bold"]:
            run_spec["bold"] = True
        if st["italic"]:
            run_spec["italic"] = True
        if st["underline"]:
            run_spec["underline"] = True
        if st["color_idx"] > 0:
            run_spec["color_idx"] = st["color_idx"]
        if cur_runs and {k: v for k, v in cur_runs[-1].items() if k != "text"} == {k: v for k, v in run_spec.items() if k != "text"}:
            cur_runs[-1]["text"] += s
        else:
            cur_runs.append(run_spec)

    def _finish_table():
        nonlocal in_table, table_idx
        if table_rows_borders:
            bordered_cells = sum(1 for r in table_rows_borders for c in r if c)
            if bordered_cells == 0:
                table_borders[table_idx] = "none"
            else:
                # Check if interior edges are unbordered while outer edges exist.
                rows_n = len(table_rows_borders)
                is_outer = True
                for r_i, r_cells in enumerate(table_rows_borders):
                    cols_n = len(r_cells)
                    for c_i, edges in enumerate(r_cells):
                        if r_i > 0 and "t" in edges:
                            is_outer = False
                        if r_i < rows_n - 1 and "b" in edges:
                            is_outer = False
                        if c_i > 0 and "l" in edges:
                            is_outer = False
                        if c_i < cols_n - 1 and "r" in edges:
                            is_outer = False
                if is_outer:
                    table_borders[table_idx] = "outer"
            table_idx += 1
            table_rows_borders.clear()
        in_table = False

    while i < n:
        ch = text[i]
        if uc_skip > 0 and ch not in "{}\\\r\n":
            uc_skip -= 1
            i += 1
            continue
        if ch == "{":
            depth += 1
            style_stack.append(dict(style_stack[-1]))
            i += 1
            continue
        if ch == "}":
            if skip_depth is not None and depth == skip_depth:
                skip_depth = None
            if len(style_stack) > 1:
                style_stack.pop()
            depth -= 1
            i += 1
            continue
        if skip_depth is not None:
            i += 1
            continue
        if ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = text[i]
            if not nxt.isalpha():
                if nxt == "*" and i + 1 < n:
                    skip_depth = depth
                elif nxt in "\\{}":
                    _append_run_text(nxt)
                elif nxt == "~":
                    _append_run_text("\u00a0")
                elif nxt not in "\r\n":
                    para_has_text = True
                i += 1
                continue
            j = i
            while j < n and text[j].isalpha():
                j += 1
            word = text[i:j]
            param: Optional[int] = None
            k = j
            if k < n and (text[k] == "-" or text[k].isdigit()):
                k += 1
                while k < n and text[k].isdigit():
                    k += 1
                try:
                    param = int(text[j:k])
                except ValueError:
                    param = None
            if k < n and text[k] == " ":
                k += 1
            i = k
            st = style_stack[-1]
            if word in _SKIP_DESTINATIONS:
                skip_depth = depth
            elif word == "plain":
                st.update({"bold": False, "italic": False, "underline": False, "color_idx": 0})
            elif word == "b":
                st["bold"] = param != 0
            elif word == "i":
                st["italic"] = param != 0
            elif word == "ul":
                st["underline"] = param != 0
            elif word == "ulnone":
                st["underline"] = False
            elif word == "cf":
                st["color_idx"] = param if isinstance(param, int) and param >= 0 else 0
            elif word == "uc":
                if isinstance(param, int) and param >= 0:
                    st["uc"] = param
            elif word == "u" and isinstance(param, int):
                codepoint = param if param >= 0 else param + 65536
                if 0 <= codepoint <= 0x10FFFF:
                    _append_run_text(chr(codepoint))
                uc_skip = st["uc"]
            elif word == "line":
                _append_run_text("\n")
            elif word == "tab":
                _append_run_text("\t")
            elif word == "trowd":
                if not in_table:
                    in_table = True
                    block_idx += 1
                in_row = True
                row_cells = []
                cur_cell_borders = set()
                pending_edge = None
                cur_runs = []
            elif word in ("clbrdrt", "clbrdrb", "clbrdrl", "clbrdrr") and in_row:
                pending_edge = word[-1]
            elif word.startswith("brdr") and in_row and pending_edge is not None:
                if word != "brdrnil":
                    cur_cell_borders.add(pending_edge)
                pending_edge = None
            elif word == "cellx" and in_row:
                row_cells.append(cur_cell_borders)
                cur_cell_borders = set()
                pending_edge = None
            elif word == "row" and in_row:
                table_rows_borders.append(row_cells)
                in_row = False
            elif word == "pard":
                if in_table and not in_row:
                    _finish_table()
                para_has_text = False
                cur_runs = []
            elif word == "par" and not in_table and not in_row:
                if para_has_text:
                    block_idx += 1
                    para_runs.append(cur_runs)
                para_has_text = False
                cur_runs = []
            elif word == "page":
                if in_table and not in_row:
                    _finish_table()
                if block_idx >= 0:
                    page_breaks_after.add(block_idx)
            continue
        if ch not in "\r\n":
            _append_run_text(ch)
        i += 1
    if in_table:
        _finish_table()
    return {"page_breaks_after": page_breaks_after, "table_borders": table_borders, "para_runs": para_runs}


def _paragraph_block_from_format(
    text: str,
    fmt: Dict[str, Any],
    outline_level: Any,
    index: int,
    prev_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a declarative block while preserving parsed RTF paragraph alignment and spacing."""
    if isinstance(outline_level, int) and 0 <= outline_level <= 8:
        block: Dict[str, Any] = {"type": "heading", "level": outline_level + 1, "text": text}
    elif index == 0 and fmt.get("alignment") == "qc" and fmt.get("keepn"):
        block = {"type": "title", "text": text}
    elif index == 1 and prev_type == "title" and fmt.get("alignment") == "qc" and fmt.get("keepn"):
        block = {"type": "subtitle", "text": text}
    elif fmt.get("li") == 280 and fmt.get("ri") == 280 and "fi" not in fmt and fmt.get("alignment") == "ql":
        return {"type": "callout", "text": text}
    else:
        block = {"type": "paragraph", "text": text}
    if not fmt:
        return block
    align = _RTF_ALIGNMENTS.get(fmt.get("alignment"))
    if align is not None:
        block["align"] = align
    for src_key, dst_key in (
        ("sb", "space_before_pt"),
        ("sa", "space_after_pt"),
        ("li", "left_indent_pt"),
        ("ri", "right_indent_pt"),
    ):
        val = fmt.get(src_key)
        if isinstance(val, (int, float)) and val >= 0:
            block[dst_key] = val / 20
    sl = fmt.get("sl")
    if isinstance(sl, (int, float)):
        if sl < 0 and fmt.get("slmult", 0) == 0:
            block["line_spacing_exact_pt"] = abs(sl) / 20
        elif sl > 0 and fmt.get("slmult") == 1:
            block["line_spacing_mult"] = round(sl / 240, 4)
    if block["type"] == "paragraph":
        fi = fmt.get("fi")
        if isinstance(fi, (int, float)):
            if abs(fi) <= 20000:
                block["first_line_indent_pt"] = fi / 20
        else:
            block["indent_chars"] = 0
    if fmt.get("keepn"):
        block["keep_with_next"] = True
    if fmt.get("keep"):
        block["keep_together"] = True
    if fmt.get("pagebb"):
        block["page_break_before"] = True
    return block


def rebuild_spec_from_edited(
    paragraphs: List[str],
    tables: List[List[List[str]]],
    appended_blocks: List[Dict[str, Any]],
    theme: str = "official",
    para_meta: Optional[List[tuple]] = None,
) -> Dict[str, Any]:
    """Rebuild a declarative document spec from edited paragraphs and tables."""
    blocks = []

    for idx, p in enumerate(paragraphs):
        if para_meta and idx < len(para_meta) and (para_meta[idx][0] or para_meta[idx][1] is not None):
            prev_type = blocks[-1].get("type") if blocks else None
            blocks.append(_paragraph_block_from_format(p, para_meta[idx][0], para_meta[idx][1], idx, prev_type=prev_type))
            continue
        lvl, title = detect_heading(p)
        if lvl is not None:
            blocks.append({"type": "heading", "level": lvl, "text": p})
        elif idx == 0 and len(paragraphs) > 1 and len(p) <= 40:
            # First short paragraph is commonly the document title
            blocks.append({"type": "title", "text": p})
        else:
            blocks.append({"type": "paragraph", "text": p})

    for tbl_rows in tables:
        blocks.append({"type": "table", "rows": tbl_rows})

    blocks.extend(appended_blocks)

    return {
        "theme": theme,
        "blocks": blocks,
    }


def execute_edit_task(
    input_path: Path,
    output_path: Path,
    operations: List[Dict[str, Any]],
    theme: str = "official",
    allow_lossy_reflow: bool = False,
    *, ai_notice: bool = False,
) -> Dict[str, Any]:
    """Run full edit pipeline: read -> modify -> rebuild -> write atomic -> readback verify."""
    if not isinstance(operations, list):
        raise ValueError('Edit operations must be a list')
    from wps_task_paths import delivery_filename
    output_path = delivery_filename(output_path)
    input_path = Path(input_path)
    if output_path.resolve() in {Path(name).resolve() for name in keyed_result_files(operations)}:
        raise ValueError('Calculation result is protected; choose a new output filename')
    from wps_output_contract import require_output_path
    require_output_path(output_path, 'rtf')
    if not input_path.is_file():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    from _wps_artifact_runtime.archive_delivery import active_edit
    rel_out = (output_path.relative_to(Path.cwd())
               if output_path.is_absolute() and output_path.is_relative_to(Path.cwd())
               else output_path)
    owned_output = active_edit(rel_out) is not None
    if input_path.resolve() == output_path.resolve() and not owned_output:
        raise ValueError("Reflow editing requires a new output file; original is protected")
    source_bytes = read_input(input_path)
    original = read_bytes(source_bytes, reading_mode='standard', include_body_order=True)
    if original.get("status") not in ("ok", "partial"):
        raise ValueError("No reliable content available for reflow")
    ordered_paragraphs = None
    is_rtf = original.get('format') == 'rtf'
    preserved_footer_groups = None
    has_footer_omission = any(
        issue.get('code') == 'rtf_destination_skipped'
        and issue.get('destination') in ('footer', 'footerf', 'footerl', 'footerr')
        for issue in original.get('issues', [])
    )
    if is_rtf and has_footer_omission:
        from wps_ai_notice import clear_verified_footer_omissions
        try:
            preserved_footer_groups = clear_verified_footer_omissions(original, source_bytes)
        except ValueError:
            # Unmarked or noncanonical footers retain the existing partial/lossy boundary.
            pass
    if original.get('format') == 'ooxml-word' and original.get('tables'):
        ordered_paragraphs, order = ooxml_reflow_body(original)
    else:
        order = [dict(item) for item in original.get("blocks", [])]
    order_unknown = bool(original.get("tables") and not order)
    if allow_lossy_reflow and output_path.exists() and not owned_output:
        raise ValueError("Explicit lossy reflow requires an unused output name")
    if original.get("status") == "partial" and not allow_lossy_reflow:
        raise ValueError("Partial input cannot be safely reflow-edited; inspect omissions and prepare an explicit new specification")
    if order_unknown and not allow_lossy_reflow:
        raise ValueError("Input table/paragraph order is unavailable; automatic reconstruction refused")
    raw_paragraphs = original.get("paragraphs", []) if ordered_paragraphs is None else ordered_paragraphs
    para_meta = [
        (p.get("format", {}) if isinstance(p, dict) else {}, p.get("outline_level") if isinstance(p, dict) else None)
        for p in raw_paragraphs
    ]
    paragraph_tokens = [item for item in order if item["type"] == "paragraph"]
    fidelity = _extract_rtf_fidelity(source_bytes) if is_rtf else {"page_breaks_after": set(), "table_borders": {}, "para_runs": []}
    para_runs = [list(r) for r in fidelity.get("para_runs", [])]
    paragraphs, tables = load_wps_to_blocks(input_path, parsed=original, body_paragraphs=ordered_paragraphs)
    table_cell_styles = _rtf_cell_styles(original) if is_rtf else None
    if is_rtf:
        color_table = _remap_rtf_colors(original, para_runs, table_cell_styles)
        if color_table is not None:
            # The controlled builder keeps its established theme indexes and
            # appends only referenced source RGBs at remapped indexes.
            original['_rebuild_color_table'] = color_table
    source_control_counts = _normalize_source_text_controls(paragraphs, tables) if allow_lossy_reflow else {}
    if allow_lossy_reflow:
        # These runs mirror parsed paragraph evidence; normalize them for replacement
        # without counting the same source characters a second time.
        para_runs = [
            [
                {**run, "text": _normalize_recovered_text_controls(run.get("text", ""))}
                for run in runs
            ]
            for runs in para_runs
        ]
        if table_cell_styles is not None:
            for table in table_cell_styles:
                if table is None:
                    continue
                for row in table:
                    for cell in row:
                        for paragraph in cell.get('paragraphs', []):
                            for run in paragraph.get('runs', []):
                                run['text'] = _normalize_recovered_text_controls(run.get('text', ''))
    for operation in operations:
        op_type = edit_operation_type(operation)
        if op_type == "replace_text":
            find_str = operation.get("find", "")
            replace_str = operation.get("replace", "")
            if find_str:
                para_runs = [_replace_text_in_runs(r, find_str, replace_str) for r in para_runs]
        elif op_type == "replace_paragraph":
            index = int(operation.get("index", 1)) - 1
            if 0 <= index < len(para_runs):
                para_runs[index] = []
        elif op_type == "delete_paragraph":
            index = int(operation.get("index", 1)) - 1
            if paragraph_tokens:
                if not 0 <= index < len(paragraph_tokens):
                    raise IndexError("Paragraph index out of range")
                paragraph_tokens.pop(index)["deleted"] = True
            if 0 <= index < len(para_meta):
                para_meta.pop(index)
            if 0 <= index < len(para_runs):
                para_runs.pop(index)
    operations = prepare_edit_operations(original, tables, operations)
    stats = apply_edit_operations(paragraphs, tables, operations, table_cell_styles)
    spec = rebuild_spec_from_edited(paragraphs, tables, stats["appended_blocks"], theme=theme, para_meta=para_meta)
    table_reflow_diagnostics = []
    if is_rtf:
        page_map = {
            'paperw': 'width_pt', 'paperh': 'height_pt', 'margl': 'margin_left_pt',
            'margr': 'margin_right_pt', 'margt': 'margin_top_pt', 'margb': 'margin_bottom_pt',
        }
        source_page = original.get('page_properties', {})
        page = {target: source_page[key] / 20 for key, target in page_map.items() if key in source_page}
        if page:
            spec['page'] = page
        if original.get('_rebuild_color_table') is not None:
            spec['color_table'] = original['_rebuild_color_table']
        for table_index, source_table in enumerate(original.get('tables', [])):
            if source_table.get('merge_geometry_status') != 'explicit_grid_recovered':
                table_reflow_diagnostics.append({
                    'code': 'rtf_table_grid_not_rebuilt', 'table_index': table_index,
                    'message': 'Source table has no certified grid; output uses builder column widths and no inferred merges.',
                })

    if order:
        ordered = []
        paragraph_index = 0
        for order_idx, item in enumerate(order):
            if item.get("deleted"):
                continue
            if item["type"] == "paragraph":
                if paragraph_index < len(para_meta) and (para_meta[paragraph_index][0] or para_meta[paragraph_index][1] is not None):
                    prev_type = ordered[-1].get("type") if ordered else None
                    block = _paragraph_block_from_format(
                        paragraphs[paragraph_index], para_meta[paragraph_index][0],
                        para_meta[paragraph_index][1], paragraph_index, prev_type=prev_type,
                    )
                else:
                    block = {"type": "paragraph", "text": paragraphs[paragraph_index]}
                if (
                    block.get("type") == "paragraph"
                    and paragraph_index < len(para_runs)
                    and para_runs[paragraph_index]
                    and "".join(r["text"] for r in para_runs[paragraph_index]).strip() == paragraphs[paragraph_index].strip()
                    and any(r.get("bold") or r.get("italic") or r.get("underline") or r.get("color_idx", 0) > 0 for r in para_runs[paragraph_index])
                ):
                    block.pop("text", None)
                    block["runs"] = para_runs[paragraph_index]
                ordered.append(block)
                paragraph_index += 1
            else:
                table_spec = {"type": "table", "rows": tables[item["index"]]}
                if item["index"] in fidelity["table_borders"]:
                    table_spec["borders"] = fidelity["table_borders"][item["index"]]
                source_table = original['tables'][item['index']]
                if source_table.get('merge_geometry_status') == 'explicit_grid_recovered':
                    table_spec['merges'] = source_table.get('merges', [])
                    table_spec['repeat_header'] = False
                    bounds = source_table['cell_boundaries_twips']
                    table_spec['col_widths'] = [(right - left) / 20 for left, right in zip([0] + bounds[:-1], bounds)]
                if table_cell_styles is not None and table_cell_styles[item['index']] is not None:
                    table_spec['cell_styles'] = table_cell_styles[item['index']]
                if is_rtf or ordered_paragraphs is not None:
                    table_spec['header_rows'] = source_table.get('header_rows', [])
                ordered.append(table_spec)
            if order_idx in fidelity["page_breaks_after"]:
                ordered.append({"type": "page_break"})
        spec["blocks"] = ordered + stats["appended_blocks"]
    if allow_lossy_reflow and (original.get("status") == "partial" or order_unknown or source_control_counts):
        spec["blocks"].insert(0, {"type": "paragraph", "text": "[部分内容重排副本：仅含可读取内容；原格式及未读取内容不保留，表格相对位置可能未知。]"})
    doc = build_document_from_spec(spec, normalize_quotes=False, named_roles=False)
    notice_verified = bool(ai_notice or preserved_footer_groups)
    if preserved_footer_groups:
        from wps_ai_notice import preserve_verified_footer_groups
        preserve_verified_footer_groups(doc, preserved_footer_groups)
    elif ai_notice:
        from wps_ai_notice import ensure_rtf_notice
        ensure_rtf_notice(doc)
    raw_bytes = doc.render().encode("ascii")
    from wps_task_paths import output_candidate, write_candidate
    with output_candidate(output_path, prefix='.tmp_wps_edit_', exclusive=allow_lossy_reflow) as (temp_path, publish):
        write_candidate(temp_path, raw_bytes)
        candidate_bytes = read_input(temp_path)
        candidate = read_bytes(candidate_bytes, reading_mode='standard')
        if notice_verified:
            from wps_ai_notice import clear_verified_footer_omissions
            output_footer_groups = clear_verified_footer_omissions(candidate, candidate_bytes)
            if preserved_footer_groups:
                expected = [(group['destination'], group['raw']) for group in preserved_footer_groups]
                actual = [(group['destination'], group['raw']) for group in output_footer_groups]
                if actual != expected:
                    raise RuntimeError('Verified footer payload changed during reflow; publication stopped')
        from wps_rtf_read import require_publishable_candidate
        require_publishable_candidate(candidate)
        from wps_content_validation import validate_content, validate_format
        content_validation = validate_content(doc, candidate)
        format_validation = validate_format(doc, candidate)
        if read_input(input_path) != source_bytes:
            raise RuntimeError("Source changed during reflow; publication stopped")
        publish()

    # Readback verification
    read_res = candidate
    if read_res.get("status") not in ("ok", "partial"):
        raise RuntimeError(f"Readback status rejected after edit: {read_res.get('status')}")

    return {
        "status": "success",
        **({'ai_notice_verified': True} if notice_verified else {}),
        **publish.receipt,
        "content_validation": content_validation,
        "format_validation": format_validation,
        "target": str(output_path),
        "source": str(input_path),
        "file_size": len(raw_bytes),
        "edit_stats": stats,
        "readback_status": read_res.get("status"),
        "edit_mode": "content_reflow_not_lossless",
        "layout_verification": "not_run",
        "native_wps": False,
        "output_format": "rtf",
        "binary_doc": False,
        "partial": original.get("status") == "partial" or read_res.get("status") == "partial" or order_unknown or bool(source_control_counts) or bool(doc.spec_warning_count),
        "spec_warnings": doc.spec_warnings,
        "spec_warning_count": doc.spec_warning_count,
        "reflow_diagnostics": table_reflow_diagnostics,
        "lossy_reflow_authorized": allow_lossy_reflow,
        "order_status": "unknown_paragraphs_then_tables" if order_unknown else "available_source_order",
        "losses": ["Original body formatting, fields, objects and pagination are not preserved"
                   if preserved_footer_groups else "Original formatting, fields, objects and pagination are not preserved"]
                  + (["Relative paragraph/table order unknown; paragraphs followed by tables"] if order_unknown else [])
                  + (["Only recovered source content included; omitted regions remain omitted"] if original.get("status") == "partial" else [])
                  + (["Verified active footer payloads, including footer text and PAGE fields, were preserved verbatim"]
                     if preserved_footer_groups else [])
                  + (["Unsupported recovered source text controls were normalized for RTF output"] if source_control_counts else []),
        **({"source_text_controls_normalized": source_control_counts} if source_control_counts else {}),
        "source_omitted_regions": original.get("omitted_regions", []),
        "source_issues": original.get("issues", []),
        "source_diagnostics": original.get("diagnostics", []),
        "source_reading_assessment": original.get("reading_assessment", {}),
        "paragraphs_count": len(paragraphs),
        "tables_count": len(tables),
    }


from wps_task_paths import cli_boundary, validate_argument


@cli_boundary
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command")

    # text subcommand
    text_parser = subparsers.add_parser("text", help="replace text occurrences in wps document")
    text_parser.add_argument("input", help="source .wps file")
    text_parser.add_argument("output", help="bare .wps filename in task cwd")
    text_parser.add_argument("--find", required=True, help="text string to find")
    text_parser.add_argument("--replace", required=True, help="replacement text string")
    text_parser.add_argument("--theme", choices=("official", "business", "general"), default="official")

    # structure subcommand
    struct_parser = subparsers.add_parser("structure", help="modify or append paragraphs/blocks")
    struct_parser.add_argument("input", help="source .wps file")
    struct_parser.add_argument("output", help="bare .wps filename in task cwd")
    struct_parser.add_argument("--replace-paragraph", type=int, help="1-based paragraph index to replace")
    struct_parser.add_argument("--delete-paragraph", type=int, help="1-based paragraph index to delete")
    struct_parser.add_argument("--text", help="text for replacement or appending")
    struct_parser.add_argument("--append-block", help="inline JSON block to append")
    struct_parser.add_argument("--theme", choices=("official", "business", "general"), default="official")

    # table subcommand
    tbl_parser = subparsers.add_parser("table", help="update table cell value")
    tbl_parser.add_argument("input", help="source .wps file")
    tbl_parser.add_argument("output", help="bare .wps filename in task cwd")
    tbl_parser.add_argument("--table-index", type=int, default=0, help="0-based table index")
    tbl_parser.add_argument("--row", type=int, required=True, help="0-based row index")
    tbl_parser.add_argument("--col", type=int, required=True, help="0-based column index")
    tbl_parser.add_argument("--text", required=True, help="new cell text")
    tbl_parser.add_argument("--theme", choices=("official", "business", "general"), default="official")

    # batch subcommand
    batch_parser = subparsers.add_parser("batch", help="run JSON operations including copy_cell (source, target, expected_text) and update_cell")
    batch_parser.add_argument("input", help="source .wps file")
    batch_parser.add_argument("output", help="bare .wps filename in task cwd")
    batch_parser.add_argument("--spec", help="inline JSON specification or file path")
    batch_parser.add_argument("--theme", choices=("official", "business", "general"), default="official")

    for command_parser in (text_parser, struct_parser, tbl_parser, batch_parser):
        command_parser.add_argument("--allow-lossy-reflow", action="store_true", help="explicitly reflow recovered content to a new unused file")
        command_parser.add_argument("--compact-receipt", action="store_true", help="output concise JSON receipt (default)")
        command_parser.add_argument("--verbose", action="store_true", help="output full JSON receipt and diagnostics")
        command_parser.add_argument("--expected-input-sha256", help="Require the input digest from the previous write receipt")
        command_parser.add_argument("--ai-notice", action="store_true", help="Accepted for compatibility. Formal deliveries always include a verified AI footer")
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help(sys.stderr)
        return 2

    validate_argument(args.input)
    from _wps_artifact_runtime.archive_delivery import edit_destination, editing
    from wps_task_paths import delivery_filename
    delivery_filename(args.output)
    if args.allow_lossy_reflow and args.input == args.output:
        raise ValueError('Lossy reflow requires a distinct output')
    args.output = edit_destination(args.input, args.output)
    with editing(args.input, args.output, args.expected_input_sha256):
        return _run_edit(args, parser)


def _run_edit(args, parser):
    validate_argument(args.output, output=True)
    input_file = Path(args.input)
    output_file = Path(args.output)
    theme = getattr(args, "theme", "official")
    operations = []

    if args.command == "text":
        operations.append({
            "operation": "replace_text",
            "find": args.find,
            "replace": args.replace,
        })
    elif args.command == "structure":
        if args.replace_paragraph is not None:
            if args.text is None:
                parser.error("--replace-paragraph requires --text")
            operations.append({
                "operation": "replace_paragraph",
                "index": args.replace_paragraph,
                "text": args.text,
            })
        elif args.delete_paragraph is not None:
            operations.append({
                "operation": "delete_paragraph",
                "index": args.delete_paragraph,
            })
        elif args.append_block:
            try:
                block_obj = json.loads(args.append_block)
            except json.JSONDecodeError as exc:
                parser.error(f"Invalid JSON in --append-block: {exc}")
            operations.append({
                "operation": "append_blocks",
                "blocks": [block_obj],
            })
        elif args.text:
            operations.append({
                "operation": "append_blocks",
                "blocks": [{"type": "paragraph", "text": args.text}],
            })
        else:
            parser.error("No structure modification specified")
    elif args.command == "table":
        operations.append({
            "operation": "update_cell",
            "table_index": args.table_index,
            "row": args.row,
            "col": args.col,
            "text": args.text,
        })
    elif args.command == "batch":
        if args.spec:
            spec_path = Path(args.spec)
            if spec_path.is_file():
                validate_argument(args.spec)
            raw = read_input(spec_path).decode("utf-8") if spec_path.is_file() else args.spec
        else:
            if sys.stdin.isatty():
                parser.error("Specification required via --spec or stdin for batch mode")
            raw = sys.stdin.read(MAX_EDIT_SPEC_BYTES)
        try:
            batch_spec = json.loads(raw)
        except json.JSONDecodeError as exc:
            parser.error(f"Invalid JSON in batch spec: {exc}")
        if isinstance(batch_spec, list):
            operations = batch_spec
        elif isinstance(batch_spec, dict) and "operations" in batch_spec:
            operations = batch_spec["operations"]
        else:
            parser.error("Batch spec must be a list of operations or a dict containing 'operations'")

    try:
        from wps_delivery import apply_deferred_cleanup, finish_delivery, format_write_receipt
        from wps_task_paths import deferred_cleanup_scope
        with deferred_cleanup_scope() as cleanup:
            res = execute_edit_task(input_file, output_file, operations, theme=theme,
                                    allow_lossy_reflow=args.allow_lossy_reflow, ai_notice=True)
            inputs = [input_file, *keyed_result_files(operations)]
            if args.command == 'batch' and args.spec and Path(args.spec).is_file():
                inputs.append(args.spec)
            finish_delivery(res, output_file, inputs)
        apply_deferred_cleanup(res, cleanup)
        out_payload = format_write_receipt(res, output=output_file, verbose=args.verbose)
        if out_payload is res:
            print(json.dumps(out_payload, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(out_payload, ensure_ascii=False, separators=(",", ":")))
        if res.get('business_cleanup_complete') is False:
            return 1
        return 3 if args.allow_lossy_reflow and res["partial"] else 0
    except Exception as exc:
        print(json.dumps({
            "status": "failed",
            "error": str(exc),
            **getattr(exc, "publication", {}),
        }, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
