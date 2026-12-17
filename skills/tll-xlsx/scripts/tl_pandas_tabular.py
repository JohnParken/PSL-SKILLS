#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Dependency self-check and bounded pandas/openpyxl table profiling for tll-xlsx."""
from contextlib import closing
import io
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
import re
import sys
import warnings
from xml.parsers import expat

from stdlib_xlsx import MAX_CSV_BYTES, Workbook
from tl_content import validate_openpyxl_input
from xlsx_openpyxl import managed_workbook, require_openpyxl
from xlsx_runtime_profile import OPENPYXL_REQUIRED, PANDAS_REQUIRED, USES_LEGACY_OPENPYXL

MIN_PYTHON = (3, 10)
MIN_EXPAT = (2, 6, 0)
MAX_PREVIEW_ROWS = 20


class PandasProfileUnavailable(ValueError):
    """The optional pandas profile engine cannot be loaded."""


def _version_tuple(version_str):
    parts = [int(token) for token in re.findall(r'\d+', str(version_str))[:3]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def _require_version(name, version, requirement):
    operand, expected = requirement[:2], requirement[2:]
    if operand == '==':
        if version != expected:
            raise ValueError(f'{name} == {expected} required; got {version}')
    elif _version_tuple(version) < _version_tuple(expected):
        raise ValueError(f'{name} >= {expected} required; got {version}')


def check_tl_dependencies():
    """Verify Python, Expat and the installed XLSX dependency profile."""
    if sys.version_info < MIN_PYTHON:
        raise ValueError(f'Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]} required')
    if expat.version_info < MIN_EXPAT:
        raise ValueError(f'Expat >= {MIN_EXPAT[0]}.{MIN_EXPAT[1]}.{MIN_EXPAT[2]} required; got {expat.EXPAT_VERSION}')
    try:
        openpyxl = require_openpyxl()
    except ImportError as exc:
        raise ValueError('Missing required dependency: openpyxl') from exc
    try:
        pandas_ver = package_version('pandas')
    except PackageNotFoundError:
        pandas_ver = None

    openpyxl_ver = getattr(openpyxl, '__version__', '0.0.0')
    _require_version('openpyxl', openpyxl_ver, OPENPYXL_REQUIRED)

    # In-memory round-trip smoke check (zero filesystem writes).
    with io.BytesIO() as buf:
        with closing(openpyxl.Workbook()) as wb:
            ws = wb.active
            ws.title = 'Check'
            ws['A1'] = 'id'
            ws['B1'] = 'amount'
            ws['A2'] = '001'
            ws['B2'] = 12.5
            wb.save(buf)
        buf.seek(0)
        with managed_workbook(buf, data_only=False) as loaded:
            val = loaded['Check']['A2'].value
    if val != '001':
        raise ValueError('openpyxl in-memory round-trip verification failed')

    return {
        'python': sys.version.split()[0],
        'expat': expat.EXPAT_VERSION,
        'dependencies': {
            'openpyxl': openpyxl_ver,
            'pandas': pandas_ver,
        },
        'minimum_compatible': {
            'openpyxl': OPENPYXL_REQUIRED,
            'pandas': PANDAS_REQUIRED,
        },
    }


def _load_validated_frames(pd, path_str, *, sheet=None, encoding='utf-8-sig'):
    path = Path(path_str)
    suffix = path.suffix.lower()
    if suffix in ('.xlsx', '.xlsm'):
        from xlsx_read_view import WorksheetSelectionError, snapshot
        data = snapshot(path)
        book = Workbook.from_bytes(data, path_str)
        validate_openpyxl_input(book)
        if sheet is not None and sheet not in book.sheets:
            raise WorksheetSelectionError(sheet, book.sheets)
        if USES_LEGACY_OPENPYXL:
            from legacy_pandas_frames import load_excel_frames

            return load_excel_frames(data, book, sheet=sheet)
        target = sheet if sheet is not None else None
        with io.BytesIO(data) as stream, warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            loaded = pd.read_excel(stream, sheet_name=target, engine='openpyxl')
        return {sheet: loaded} if sheet is not None else loaded
    if suffix in ('.csv', '.tsv'):
        with open(path, 'rb') as handle:
            raw = handle.read(MAX_CSV_BYTES + 1)
        if len(raw) > MAX_CSV_BYTES:
            raise ValueError('CSV/TSV exceeds byte limit: ' + str(MAX_CSV_BYTES))
        sep = '\t' if suffix == '.tsv' else ','
        with io.BytesIO(raw) as stream:
            df = pd.read_csv(stream, sep=sep, encoding=encoding)
        return {path.stem or 'Sheet1': df}
    raise ValueError('pandas-profile supports only .xlsx, .xlsm, .csv and .tsv')


def profile_table(path_str, *, sheet=None, encoding='utf-8-sig', preview_rows=5):
    """Build a bounded pandas/openpyxl structure & data-quality profile."""
    if not 0 <= preview_rows <= MAX_PREVIEW_ROWS:
        raise ValueError(f'preview-rows must be 0..{MAX_PREVIEW_ROWS}')
    try:
        require_openpyxl()
        import pandas as pd
        _require_version('pandas', pd.__version__, PANDAS_REQUIRED)
    except (ImportError, OSError, ValueError) as exc:
        raise PandasProfileUnavailable(
            'The optional pandas-profile runtime is unavailable in this environment. Use compute or workflow inspect.'
        ) from exc
    frames = _load_validated_frames(pd, path_str, sheet=sheet, encoding=encoding)
    sheets_report = {}
    for name, df in frames.items():
        null_counts = df.isnull().sum()
        null_columns = {
            str(col): {
                'count': int(cnt),
                'pct': round(int(cnt) / max(len(df), 1) * 100, 1),
            }
            for col, cnt in null_counts.items()
            if int(cnt) > 0
        }
        quality = []
        for col, info in null_columns.items():
            quality.append({
                'type': 'null_values',
                'column': col,
                'count': info['count'],
                'pct': info['pct'],
            })
        dup_count = int(df.duplicated().sum())
        if dup_count > 0:
            quality.append({'type': 'duplicate_rows', 'count': dup_count})
        for col in df.select_dtypes(include='object').columns:
            converted = pd.to_numeric(df[col], errors='coerce')
            convertible = int(converted.notna().sum())
            non_null = int(df[col].notna().sum())
            if 0 < convertible < non_null:
                quality.append({
                    'type': 'mixed_type',
                    'column': str(col),
                    'convertible_to_numeric': convertible,
                    'non_convertible': non_null - convertible,
                })
        numeric_df = df.select_dtypes(include='number')
        stats = {}
        if not numeric_df.empty:
            desc = numeric_df.describe().round(4)
            for col in desc.columns:
                stats[str(col)] = {
                    str(stat_name): (None if pd.isna(val) else float(val))
                    for stat_name, val in desc[col].items()
                }
        preview = []
        if preview_rows > 0 and not df.empty:
            for record in df.head(preview_rows).to_dict(orient='records'):
                preview.append({
                    str(k): (None if pd.isna(v) else str(v) if not isinstance(v, (int, float, bool)) else v)
                    for k, v in record.items()
                })
        sheets_report[str(name)] = {
            'shape': {'rows': int(df.shape[0]), 'cols': int(df.shape[1])},
            'columns': [str(c) for c in df.columns],
            'dtypes': {str(col): str(dtype) for col, dtype in df.dtypes.items()},
            'null_columns': null_columns,
            'numeric_stats': stats,
            'quality_findings': quality,
            'preview': preview,
        }
    return {
        'schema_version': 'tl_xlsx_pandas_profile_v1',
        'status': 'ok',
        'formula_cache_warning': 'openpyxl/pandas reads stored cached values only; unverified and not recalculated; use xlsx_analysis.py for exact Decimal arithmetic.',
        'sheets': sheets_report,
    }
