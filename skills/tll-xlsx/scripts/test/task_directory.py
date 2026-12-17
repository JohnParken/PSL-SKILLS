"""Isolated fixture task cwd for tests of filename-only public write APIs."""
from io import BytesIO
import os
import tempfile
from pathlib import Path

class TaskDirectory:
    def __init__(self, *args, **kwargs):
        self.previous = Path.cwd()
        self.directory = tempfile.TemporaryDirectory(*args, **kwargs)
        os.chdir(self.directory.name)
        self.name = '.'
        self.closed = False

    def __enter__(self):
        return self.name

    def cleanup(self):
        if not self.closed:
            os.chdir(self.previous)
            self.directory.cleanup()
            self.closed = True

    def __exit__(self, *args):
        self.cleanup()


def read_fixture(case, path, **options):
    """Keep lazy openpyxl readers off disk and close them before fixture teardown."""
    from openpyxl import load_workbook

    stream = BytesIO(Path(path).read_bytes())
    case.addCleanup(stream.close)
    workbook = load_workbook(stream, **options)
    case.addCleanup(workbook.close)
    return workbook
