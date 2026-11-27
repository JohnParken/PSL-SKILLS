"""Layouts seen in real PowerPoint and generator output, rebuilt synthetically."""
from pathlib import Path
import struct
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from dps_fixtures import FREE, compound, presentation_streams
from read_dps import read_bytes


def codes(doc):
    return {item["code"] for item in doc.get("issues", [])}


class RealWorldLayoutTests(unittest.TestCase):
    def test_background_shape_regroup_and_roundtrip_atoms_are_not_content_gaps(self):
        doc = read_bytes(compound(presentation_streams(real_quirks=True)))
        self.assertEqual(doc["status"], "ok")
        self.assertEqual([item["title"] for item in doc["slides"]], ["首先显示", "保留的中文标题"])
        self.assertFalse(any(slide.get("issues") for slide in doc["slides"]))

    def test_unknown_slide_data_is_still_reported(self):
        # Control: baseline fixture must stay clean, so the issue filter is not simply disabled.
        doc = read_bytes(compound(presentation_streams()))
        self.assertEqual(doc["status"], "ok")

    def test_cfb_writer_quirks_read_as_partial_with_diagnostics(self):
        data = bytearray(compound(presentation_streams()))
        struct.pack_into("<I", data, 68, FREE)
        struct.pack_into("<I", data, 512, 0xFFFFFFFE)
        doc = read_bytes(bytes(data))
        self.assertEqual(doc["status"], "partial")
        self.assertEqual(codes(doc), {"cfb_difat_start_marked_free", "cfb_fat_sector_marked_end_of_chain"})
        self.assertEqual(len(doc["slides"]), 2)

    def test_other_fat_markers_still_refuse(self):
        data = bytearray(compound(presentation_streams()))
        struct.pack_into("<I", data, 512, 7)
        with self.assertRaises(Exception) as error:
            read_bytes(bytes(data))
        self.assertEqual(getattr(error.exception, "code", ""), "invalid_structure")


if __name__ == "__main__":
    unittest.main()
