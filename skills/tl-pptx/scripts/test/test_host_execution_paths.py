"""Host-ban regressions for local PPTX build and template-validation paths."""
from __future__ import annotations

from contextlib import ExitStack, redirect_stdout
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[1]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import svg_to_pptx.pptx_package.builder_sounds as builder_sounds
from apply_template import (
    ApplyTemplateError,
    RootRecord,
    _validate_root,
    main as apply_template_main,
)
from svg_to_pptx.pptx_package.builder import create_pptx_with_native_svg
from svg_to_pptx.pptx_package.builder_export import NativeBuildOptions
from svg_to_pptx.pptx_package.builder_flat_package import _relax_output_permissions
from svg_to_pptx.pptx_package.media import convert_svg_to_png
from tl_guard import ContractError, MAX_INPUT_BYTES


def _install_host_bans(stack: ExitStack) -> dict[str, object]:
    """Make process creation, pools, and uname probes fail inside a test."""
    denied = PermissionError("Forbidden by host policy")
    return {
        "Popen": stack.enter_context(
            patch.object(subprocess, "Popen", side_effect=denied)
        ),
        "run": stack.enter_context(
            patch.object(subprocess, "run", side_effect=denied)
        ),
        "ProcessPoolExecutor": stack.enter_context(patch(
            "concurrent.futures.ProcessPoolExecutor", side_effect=denied,
        )),
        "os.uname": stack.enter_context(
            patch.object(os, "uname", side_effect=denied, create=True)
        ),
    }


def _assert_no_host_ban_called(test: unittest.TestCase, bans: dict[str, object]) -> None:
    for ban in bans.values():
        ban.assert_not_called()


class HostExecutionPathTests(unittest.TestCase):
    """Keep supported local workflows in-process and ordered."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="tl-host-paths-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def _svg(self, name: str, text: str = "Fixture page") -> Path:
        path = self.root / name
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
            '<rect width="1280" height="720" fill="#ffffff"/>'
            f'<text x="40" y="80" font-size="28">{text}</text></svg>',
            encoding="utf-8",
        )
        return path

    def _quadrants_svg(self, name: str) -> Path:
        path = self.root / name
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'viewBox="0 0 1280 720" width="1280" height="720">'
            '<g>'
            '<rect x="0" y="0" width="640" height="360" fill="#ff0000"/>'
            '<rect x="640" y="0" width="640" height="360" fill="#00ff00"/>'
            '<rect x="0" y="360" width="640" height="360" fill="#0000ff"/>'
            '<rect x="640" y="360" width="640" height="360" fill="#ffff00"/>'
            '</g></svg>',
            encoding="utf-8",
        )
        return path

    def _style(self, name: str = "style") -> Path:
        root = self.root / name
        templates = root / "templates"
        templates.mkdir(parents=True)
        shutil.copyfile(
            Path(__file__).with_name("template_style_fixture.txt"),
            templates / "design_spec.md",
        )
        return root

    def test_one_page_direct_renderer_preserves_four_color_regions(self):
        """One real SVG renders in-process at the exact requested size."""
        from PIL import Image

        svg = self._quadrants_svg("direct.svg")
        output = self.root / "direct.png"
        with ExitStack() as stack:
            bans = _install_host_bans(stack)
            self.assertTrue(convert_svg_to_png(svg, output, width=256, height=144))
            _assert_no_host_ban_called(self, bans)
        with Image.open(output) as image:
            self.assertEqual(image.size, (256, 144))
            self.assertEqual(image.getpixel((32, 32))[:3], (255, 0, 0))
            self.assertEqual(image.getpixel((224, 32))[:3], (0, 255, 0))
            self.assertEqual(image.getpixel((32, 112))[:3], (0, 0, 255))
            self.assertEqual(image.getpixel((224, 112))[:3], (255, 255, 0))

    def test_renderer_rejects_unsupported_svg_features_before_output(self):
        """Text, CSS, references, foreign namespaces, DTDs, and unitful viewBox fail."""
        cases = {
            "text": (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                '<text x="1" y="5">no</text></svg>'
            ),
            "css": (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                '<style>rect { fill: red; }</style><rect width="10" height="10" fill="#fff"/>'
                '</svg>'
            ),
            "external": (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                '<image href="https://example.invalid/x.png" width="10" height="10"/>'
                '</svg>'
            ),
            "foreign-namespace": (
                '<svg xmlns="http://www.w3.org/2000/svg" xmlns:x="urn:fixture" '
                'viewBox="0 0 10 10"><x:rect width="10" height="10" fill="#fff"/>'
                '</svg>'
            ),
            "unitful-viewBox": (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0px 0 10 10">'
                '<rect width="10" height="10" fill="#fff"/></svg>'
            ),
            "doctype": (
                '<!DOCTYPE svg [<!ENTITY x "unsafe">]>'
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                '<rect width="10" height="10" fill="#fff"/></svg>'
            ),
        }
        for name, content in cases.items():
            with self.subTest(name=name):
                source = self.root / f"unsupported_{name}.svg"
                output = self.root / f"unsupported_{name}.png"
                source.write_text(content, encoding="utf-8")
                with self.assertRaises(ContractError):
                    convert_svg_to_png(source, output, width=64, height=64)
                self.assertFalse(output.exists())

    def test_renderer_enforces_source_node_and_pixel_limits(self):
        """The legacy renderer bounds input bytes, tree size, and output pixels."""
        valid_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
            '<rect width="10" height="10" fill="#fff"/></svg>'
        )
        source = self.root / "bounded.svg"
        output = self.root / "bounded.png"

        source.write_text(valid_svg, encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "pixel limit"):
            convert_svg_to_png(source, output, width=8193, height=1)
        self.assertFalse(output.exists())

        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
            + "<g></g>" * 2_048
            + "</svg>",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ContractError, "node limit"):
            convert_svg_to_png(source, output, width=64, height=64)
        self.assertFalse(output.exists())

        source.write_bytes(b" " * (MAX_INPUT_BYTES + 1))
        with self.assertRaisesRegex(ContractError, "bounded regular file"):
            convert_svg_to_png(source, output, width=64, height=64)
        self.assertFalse(output.exists())

    def test_three_page_compatibility_build_and_template_cli_under_host_bans(self):
        """Build real PNG+SVG pages and validate a real template without hosts."""
        from PIL import Image

        svg_files = [
            self._quadrants_svg(f"page_{index}.svg")
            for index in range(1, 4)
        ]
        output = self.root / "three-pages.pptx"
        source = self._style()
        project = self.root / "project"
        (project / "templates").mkdir(parents=True)
        options = NativeBuildOptions(
            verbose=False,
            use_compat_mode=True,
            use_native_shapes=False,
            workers=4,
            image_optimize=False,
            pptx_structure="flat",
        )
        with ExitStack() as stack:
            bans = _install_host_bans(stack)
            stack.enter_context(patch("attribution_guard.require_skill_integrity"))
            self.assertTrue(
                create_pptx_with_native_svg(
                    svg_files,
                    output,
                    resource_root=self.root,
                    options=options,
                )
            )
            self.assertEqual(
                apply_template_main([
                    str(project), "--root", str(source), "--dry-run",
                ]),
                0,
            )
            _assert_no_host_ban_called(self, bans)
        with ZipFile(output) as archive:
            slides = sorted(
                name for name in archive.namelist()
                if name.startswith("ppt/slides/slide") and name.endswith(".xml")
            )
            pngs = sorted(
                name for name in archive.namelist()
                if name.startswith("ppt/media/image") and name.endswith(".png")
            )
            svgs = sorted(
                name for name in archive.namelist()
                if name.startswith("ppt/media/image") and name.endswith(".svg")
            )
            self.assertEqual(len(slides), 3)
            self.assertEqual(len(pngs), 3)
            self.assertEqual(len(svgs), 3)
            slide_rels = archive.read("ppt/slides/_rels/slide1.xml.rels")
            self.assertIn(b"../media/image1.png", slide_rels)
            self.assertIn(b"../media/image1.svg", slide_rels)
            rendered = archive.read(pngs[0])
        with Image.open(io.BytesIO(rendered)) as image:
            self.assertEqual(image.size, (1280, 720))
            self.assertEqual(image.getpixel((160, 180))[:3], (255, 0, 0))
            self.assertEqual(image.getpixel((960, 180))[:3], (0, 255, 0))
            self.assertEqual(image.getpixel((160, 540))[:3], (0, 0, 255))
            self.assertEqual(image.getpixel((960, 540))[:3], (255, 255, 0))

    def test_legacy_prerender_calls_are_synchronous_and_ordered(self):
        """The multi-slide pre-render path preserves result and log order."""
        svg_files = [
            self._svg(f"render_{index}.svg") for index in range(1, 4)
        ]
        media_dir = self.root / "media"
        output = io.StringIO()
        with ExitStack() as stack:
            bans = _install_host_bans(stack)
            process_pool = stack.enter_context(patch(
                "svg_to_pptx.pptx_package.builder_sounds.ProcessPoolExecutor",
                side_effect=PermissionError("Forbidden by host policy"),
                create=True,
            ))
            render = stack.enter_context(patch.object(
                builder_sounds,
                "convert_svg_to_png_cached",
                side_effect=[True, RuntimeError("render failed"), True],
            ))
            with redirect_stdout(output):
                results = builder_sounds._prerender_legacy_pngs(
                    svg_files,
                    media_dir,
                    1280,
                    720,
                    None,
                    4,
                    True,
                )
            _assert_no_host_ban_called(self, bans)
            process_pool.assert_not_called()

        self.assertEqual(results, {1: True, 2: False, 3: True})
        self.assertEqual(
            [call.args[0] for call in render.call_args_list], svg_files,
        )
        progress = [line for line in output.getvalue().splitlines() if "[PNG" in line]
        self.assertEqual(len(progress), 4)
        self.assertIn("[PNG 1/3] render_1.svg", progress[0])
        self.assertIn("render error: render failed", progress[1])
        self.assertIn("[PNG 2/3] render_2.svg", progress[2])
        self.assertIn("[PNG 3/3] render_3.svg", progress[3])

    def test_template_validation_imports_checker_without_spawning(self):
        """Template-mode validation calls the checker directly in-process."""
        source = self._style()
        project = self.root / "project"
        (project / "templates").mkdir(parents=True)
        with ExitStack() as stack:
            bans = _install_host_bans(stack)
            stack.enter_context(patch("attribution_guard.require_skill_integrity"))
            self.assertEqual(
                apply_template_main([
                    str(project), "--root", str(source), "--dry-run",
                ]),
                0,
            )
            _assert_no_host_ban_called(self, bans)

    def test_template_validation_keeps_error_receipt_tail(self):
        """Direct checker failures keep the CLI-derived exception shape."""
        source = self._style("bad-style")
        record = RootRecord(
            supplied=str(source),
            root=source,
            source="explicit",
            specs=[],
        )

        class FailingChecker:
            def __init__(self, **_options):
                self.summary = {"errors": 1}

            def check_directory(self, _directory):
                for index in range(26):
                    print(f"checker-line-{index:02d}")

            def print_summary(self):
                print("checker-summary-end")

        with ExitStack() as stack:
            bans = _install_host_bans(stack)
            stack.enter_context(patch("attribution_guard.require_skill_integrity"))
            stack.enter_context(patch(
                "svg_quality_checker.SVGQualityChecker", FailingChecker,
            ))
            with self.assertRaises(ApplyTemplateError) as caught:
                _validate_root(record)
            _assert_no_host_ban_called(self, bans)

        lines = caught.exception.args[0].splitlines()
        self.assertEqual(
            lines[0],
            f"template validation failed for {record.display} (exit 1):",
        )
        self.assertEqual(len(lines[1:]), 25)
        self.assertEqual(lines[1], "checker-line-02")
        self.assertEqual(lines[-1], "checker-summary-end")

    def test_template_unexpected_failure_has_no_traceback_or_paths(self):
        """Unexpected checker errors use a bounded path-free diagnostic."""
        source = self._style("raising-style")
        record = RootRecord(
            supplied=str(source),
            root=source,
            source="explicit",
            specs=[],
        )

        class RaisingChecker:
            def __init__(self, **_options):
                self.summary = {"errors": 0}

            def check_directory(self, _directory):
                raise ValueError("path-sensitive error detail")

            def print_summary(self):
                pass

        with ExitStack() as stack:
            bans = _install_host_bans(stack)
            stack.enter_context(patch("attribution_guard.require_skill_integrity"))
            stack.enter_context(patch(
                "svg_quality_checker.SVGQualityChecker", RaisingChecker,
            ))
            with self.assertRaises(ApplyTemplateError) as caught:
                _validate_root(record)
            _assert_no_host_ban_called(self, bans)

        message = caught.exception.args[0]
        self.assertIn("template checker failed unexpectedly: ValueError", message)
        self.assertNotIn("Traceback", message)
        self.assertNotIn("path-sensitive", message)

    def test_relax_permissions_skips_icacls_off_windows(self):
        """The Windows ACL command is not attempted on other platforms."""
        output = self.root / "artifact.pptx"
        output.write_bytes(b"pptx")
        with patch.object(os, "name", "posix"), patch.object(
            subprocess, "run", side_effect=PermissionError("Forbidden by host policy"),
        ) as run:
            warnings = _relax_output_permissions(output)
        run.assert_not_called()
        self.assertEqual(warnings, [])

    def test_relax_permissions_reports_icacls_permission_denial(self):
        """An ACL denial is returned as a warning instead of escaping."""
        output = self.root / "artifact.pptx"
        output.write_bytes(b"pptx")
        with patch.object(os, "name", "nt"), patch.object(
            subprocess, "run", side_effect=PermissionError("Forbidden by host policy"),
        ) as run:
            warnings = _relax_output_permissions(output)
        run.assert_called_once()
        self.assertTrue(any("icacls skipped" in warning for warning in warnings))
        self.assertTrue(any("Forbidden by host policy" in warning for warning in warnings))


if __name__ == "__main__":
    unittest.main()
