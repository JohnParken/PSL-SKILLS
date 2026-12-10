"""Load openpyxl without importing its optional NumPy scalar adapters."""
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
