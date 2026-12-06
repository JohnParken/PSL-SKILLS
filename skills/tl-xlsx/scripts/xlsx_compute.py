"""Native XLSX/XLSM typed input adapter for the shared calculation interface."""
from _artifact_runtime import controlled_cleanup
from stdlib_xlsx import MAX_BYTES, NS, Workbook, xml
from tabular_compute_query import prepare_frame, require
from tabular_compute_result import main as run_compute, snapshot
from tl_pandas_tabular import check_tl_dependencies
from xlsx_analysis import region_from_book


def zero_masks(book):
    """Expose explicit style number-format codes without value coercion."""
    if 'xl/styles.xml' not in book.parts:
        return {}
    styles = xml(book.parts['xl/styles.xml'])
    formats = {item.get('numFmtId'): item.get('formatCode') for item in styles.findall(f'{NS}numFmts/{NS}numFmt')}
    return {str(index): formats.get(item.get('numFmtId'))
            for index, item in enumerate(styles.findall(f'{NS}cellXfs/{NS}xf'))
            if item.get('applyNumberFormat') != '0'}


class XlsxSources:
    """Reuse the last parsed immutable workbook for neighboring sheet specifications."""

    def __init__(self):
        self.cached = None
        self.fingerprints = {}

    def load(self, spec, _recovery):
        """Read a bounded rectangle without opening a writable workbook."""
        name = spec['file']
        if self.cached is None or self.cached[0] != name:
            raw, digest = snapshot(name, limit=MAX_BYTES)
            require(self.fingerprints.setdefault(name, digest) == digest, 'Workbook changed between source regions')
            book = Workbook.from_bytes(raw, name)
            self.cached = name, digest, book, zero_masks(book)
        _, digest, book, masks = self.cached
        require(spec.get('sha256', digest) == digest, 'XLSX source SHA-256 mismatch')
        columns, _, typed, meta = region_from_book(book, spec['sheet'], spec['range'],
                                                  header_rows=str(spec['header_rows']), formulas=spec.get('formulas', 'cached'),
                                                  allow_unavailable=True)
        sheet = book.cells[spec['sheet']]
        rows = [(index, [(value, masks.get(sheet.get(column + str(index), {}).get('style')))
                         for column, (_, value) in zip(columns, values)]) for index, values in typed]
        evidence = {'status': 'partial' if meta['unavailable_cells'] else 'ok', 'file': name,
                    'sha256': digest, 'sheet': spec['sheet'], 'range': spec['range'],
                    'date_system': meta['date_system'], 'formula_caches_used': meta['unverified_formula_caches'],
                    'formula_cache_basis': 'stored; freshness unverified', 'unavailable': meta['unavailable_cells']}
        return prepare_frame(meta['header_schema'], rows, spec, meta['date_system']), evidence


def main(argv):
    """Expose the shared query command using the installed XLSX profile."""
    return run_compute(XlsxSources().load, check_tl_dependencies, controlled_cleanup, argv)
