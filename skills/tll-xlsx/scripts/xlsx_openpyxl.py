"""Load openpyxl without importing its optional NumPy scalar adapters."""
from contextlib import closing, contextmanager
import warnings
from importlib import import_module
import sys


def require_openpyxl():
    """Shield the initial openpyxl import and leave existing NumPy state intact."""
    if 'numpy' in sys.modules or 'openpyxl' in sys.modules:
        return import_module('openpyxl')
    sys.modules['numpy'] = None
    try:
        return import_module('openpyxl')
    finally:
        if sys.modules.get('numpy') is None:
            sys.modules.pop('numpy', None)


@contextmanager
def managed_workbook(stream, **options):
    """Close the workbook before the caller releases its backing stream."""
    openpyxl = require_openpyxl()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        try:
            workbook = openpyxl.load_workbook(stream, **options)
        except (KeyError, IndexError, TypeError, OverflowError) as exc:
            # A bad part or style index in one file must not abort an entire batch.
            raise ValueError('Invalid workbook part or metadata reference') from exc
    with closing(workbook):
        yield workbook
