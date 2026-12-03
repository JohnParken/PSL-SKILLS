"""Known BIFF8 chart cache, reached through the slide's typed OLE reference."""
from pathlib import Path
import struct
import sys
import unittest
import zlib

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from dps_charts import ChartObjects, workbook_chart
from dps_fixtures import compound, container, rec
from dps_records import ReadError, RecordBudget
from read_dps import read_bytes


def biff(kind, content=b""):
    """Encode one BIFF record with its kind and byte length."""
    return struct.pack("<HH", kind, len(content)) + content


def chart_workbook():
    """Build a cached single-series chart workbook for BIFF reader tests."""
    def bof(category):
        return biff(0x0809, struct.pack("<HHHHII", 0x0600, category, 1, 1998, 0, 0))

    eof = biff(0x000A)
    sheet_name = bytes([1, 0, ord("C")])
    def globals_at(offset):
        return bof(5) + biff(0x0085, struct.pack("<IBB", offset, 0, 2)+sheet_name) + eof
    globals_part = globals_at(len(globals_at(0)))
    title, label = "收入", "一月"
    series_name = struct.pack("<HBB", 0, len(title), 1) + title.encode("utf-16le")
    cell = struct.pack("<HHH", 2, 0, 0)
    encoded = cell + struct.pack("<HB", len(label), 1) + label.encode("utf-16le")
    chart_sheet = (bof(0x20) + biff(0x1002, bytes(16)) + biff(0x1033) + biff(0x1003, bytes(12)) + biff(0x1033)
                   + biff(0x1051, bytes(8)) + biff(0x100D, series_name) + biff(0x1034) + biff(0x1034)
                   + biff(0x0200, bytes(14)) + biff(0x1065, b"\x01\0") + biff(0x0203, cell+struct.pack("<d",12.5))
                   + biff(0x1065, b"\x02\0") + biff(0x0204, encoded) + biff(0x1065, b"\x03\0") + eof)
    return globals_part + chart_sheet


def resolver(blob, instance=1):
    """Create a chart resolver whose view exposes only the selected chart record."""
    def frame(raw):
        return RecordBudget().frame(memoryview(raw), 0, len(raw))[0]
    ole = rec(4035, struct.pack("<6I", 1, 0, 11, 14, 7, 0), version=1)
    catalog = frame(container(1033, container(4044, ole)))
    class SelectedView:
        """Expose exactly the requested embedded chart storage record."""

        def get(self, pid, kind):
            """Return the chart record only for its expected persist ID and type."""
            if (pid, kind) != (7, 4113):
                raise AssertionError("Read unreferenced chart")
            return frame(rec(kind, blob, instance=instance))
    return ChartObjects([catalog], SelectedView())


class ChartTests(unittest.TestCase):
    """Exercise embedded BIFF chart cache decoding and owner checks."""

    def test_whole_document_joins_saved_chart_and_reciprocal_notes(self):
        """Join a saved chart to its live slide and reject cross-linked notes."""
        def build(note_owner):
            def persist(pid, page_id):
                return rec(1011, struct.pack("<5I", pid, 0, 0, page_id, 0))

            def drawing(shape):
                root_shape = container(0xF004, rec(0xF009, bytes(16), version=1), rec(0xF00A, struct.pack("<II", 1024, 5), version=2))
                return container(1036, container(0xF002, rec(0xF008, struct.pack("<II", 2, 1026), instance=1),
                                                 container(0xF003, root_shape, shape)))

            book = compound({"Workbook": chart_workbook()})
            storage = rec(4113, struct.pack("<I", len(book)) + zlib.compress(book), instance=1)
            descriptor = rec(4035, struct.pack("<6I", 1, 0, 11, 14, 4, 0), version=1)
            document = container(1000, rec(1001, bytes(40)), container(4080, persist(2, 256)), container(4080, persist(3, 700), instance=2),
                                 container(1033, container(4044, descriptor)))
            shape = rec(0xF00A, struct.pack("<II", 1026, 0xA10), version=2, instance=75)
            chart = container(0xF004, shape, rec(0xF011, rec(3009, struct.pack("<I", 11))))
            slide = container(1006, rec(1007, bytes(16) + struct.pack("<I", 700) + bytes(4), version=2), drawing(chart))
            body = container(0xF004, shape, rec(0xF011, rec(3011, struct.pack("<IBBH", 0, 12, 0, 0))),
                             rec(0xF00D, rec(3999, struct.pack("<I", 2)) + rec(4000, "只给讲者".encode("utf-16le"))))
            note = container(1008, rec(1009, struct.pack("<II", note_owner, 0)), drawing(body))
            chunks = [document, slide, note, storage]
            offsets = [sum(map(len, chunks[:i])) for i in range(4)]
            directory_pos = sum(map(len, chunks))
            directory = rec(6002, struct.pack("<5I", (4 << 20) | 1, *offsets))
            edit_pos = directory_pos + len(directory)
            edit = rec(4085, struct.pack("<6IHH", 256, 0x03000000, 0, directory_pos, 1, 5, 1, 0))
            current = rec(4086, struct.pack("<IIIHHBBHI", 20, 0xE391C05F, edit_pos, 0, 0x03F4, 3, 0, 0, 8))
            return compound({"Current User": current, "PowerPoint Document": b"".join([*chunks, directory, edit])})

        data = build(256)
        doc = read_bytes(data)
        self.assertEqual(doc["status"], "ok")
        slide = doc["slides"][0]
        self.assertEqual(slide["blocks"][0]["series"][0]["categories"], [{"index": 2, "value": "一月"}])
        self.assertEqual(slide["notes"], [{"kind": "paragraph", "text": "只给讲者"}])
        wrong_owner = build(257)
        with self.assertRaises(ReadError) as error:
            read_bytes(wrong_owner)
        self.assertEqual(error.exception.code, "invalid_structure")
        self.assertNotIn("notes", read_bytes(wrong_owner, notes=False)["slides"][0])

    def test_saved_sparse_points_and_exact_owner(self):
        """Preserve sparse saved chart points and resolve only the exact object ID."""
        cfb = compound({"Workbook": chart_workbook()})
        for compression, blob in [(0,cfb), (1,struct.pack("<I",len(cfb))+zlib.compress(cfb))]:
            objects = resolver(blob, compression)
            self.assertIsNone(objects.resolve(17))
            chart = objects.resolve(11)
            self.assertEqual(chart["series"], [{"index":0,"name":"收入","values":[{"index":2,"value":"12.5"}],
                                              "categories":[{"index":2,"value":"一月"}]}])
            self.assertEqual((chart["source"], objects.take_issues()), ("saved_cache", []))

    def test_storage_and_budget_fail_closed(self):
        """Reject malformed, encrypted and over-budget embedded chart storage."""
        for blob in (struct.pack("<I", 17)+zlib.compress(b"X"*1000), struct.pack("<I", 8)+b"bad compressed data"):
            with self.assertRaises((ValueError,zlib.error)):
                resolver(blob).resolve(11)
        with self.assertRaises(ReadError) as error:
            resolver(struct.pack("<I",2**28)).resolve(11)
        self.assertEqual(error.exception.code, "resource_limit")
        book = compound({"EncryptedPackage":b"protected"})
        with self.assertRaises(ReadError) as error:
            resolver(book, 0).resolve(11)
        self.assertEqual(error.exception.code, "encrypted_unsupported")

    def test_chart_with_no_readable_cache_reports_gap(self):
        """Return a cache-unavailable issue for an unrecognized workbook."""
        chart, gaps = workbook_chart(b"unknown workbook format", 14)
        self.assertNotIn("series", chart)
        self.assertEqual(gaps, {"chart_cache_unavailable"})
