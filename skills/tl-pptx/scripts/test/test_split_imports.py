"""Exercise split modules before their public entry points populate sys.modules."""

from pathlib import Path
import subprocess
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
PROBE = """
import importlib
import sys
import typing

sys.path.insert(0, sys.argv[1])
child, parent, shared = map(importlib.import_module, sys.argv[2:])
for name, value in vars(shared).items():
    if isinstance(value, type) and value.__module__ == shared.__name__:
        if getattr(parent, name) is not value:
            raise RuntimeError(name)
        typing.get_type_hints(value)
"""


class SplitImportTests(unittest.TestCase):
    """Every split family must load in a fresh interpreter, child first."""

    def test_child_before_parent(self):
        """Check shared class identities and resolved annotations after a cold import."""
        families = (
            'extract_svg_assets_defaults.py',
            'pptx_to_svg/chart_to_svg_types.py',
            'pptx_to_svg/converter_types.py',
            'pptx_to_svg/normalized_chart_svg_types.py',
            'pptx_to_svg/slide_to_svg_types.py',
            'pptx_to_svg/tbl_to_svg_types.py',
            'pptx_to_svg/txbody_to_svg_types.py',
            'svg_authoring_view_types.py',
            'svg_quality/checker_defaults.py',
            'svg_to_pptx/pptx_package/builder_types.py',
            'svg_to_pptx/pptx_package/template_structure_types.py',
            'svg_to_pptx/pptx_package/template_validation_types.py',
        )
        for relative in families:
            shared = SCRIPTS / relative
            self.assertTrue(shared.is_file(), relative)
            parent = shared.with_stem(shared.stem.rsplit('_', 1)[0])
            tested = []
            for child in sorted(parent.parent.glob(parent.stem + '_*.py')):
                if shared.stem not in child.read_text(encoding='utf-8') and not child.stem.startswith('builder_export'):
                    continue
                names = ['.'.join(path.relative_to(SCRIPTS).with_suffix('').parts) for path in (child, parent, shared)]
                tested.append(names[0])
                with self.subTest(module=names[0]):
                    result = subprocess.run(
                        [sys.executable, '-I', '-B', '-c', PROBE, str(SCRIPTS), *names],
                        capture_output=True, text=True, check=False, timeout=30,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(tested, relative)
