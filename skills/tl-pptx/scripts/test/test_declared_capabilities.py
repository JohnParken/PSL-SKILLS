"""Explicit dependency-boundary behavior, not a claim that unavailable features work."""
import importlib.metadata
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tl_capabilities import capability_status, DECLARED
from svg_to_pptx.pptx_package import media
from pptx_to_svg.pic_to_svg import _convert_office_vector_to_png


class DeclaredCapabilitiesTests(unittest.TestCase):
    """Excluded optional libraries must not become implicit runtime dependencies."""

    def test_inventory_does_not_probe_excluded_distributions(self):
        def metadata(name):
            self.assertIn(name, DECLARED)
            raise importlib.metadata.PackageNotFoundError(name)
        with patch("tl_capabilities.importlib.metadata.version", side_effect=metadata):
            result = capability_status()
        self.assertEqual(result["optional_executables"], {})
        self.assertEqual(result["optional_python_distributions"], {})
        self.assertEqual(result["speaker_notes"], "retained")

    def test_public_cli_capability_stays_native_only(self):
        self.assertEqual(
            capability_status()["svg_png_compatibility"],
            "unavailable_no_equivalent_renderer_verified",
        )
        self.assertEqual(media.PNG_RENDERER, "pymupdf")
        self.assertIn("subset only", media.get_png_renderer_info()[1])

    def test_office_vector_keeps_source_without_external_conversion(self):
        self.assertIsNone(_convert_office_vector_to_png("drawing.emf", b"source"))
