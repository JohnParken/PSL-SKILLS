"""Pin and compare the infrastructure shipped in the independent DPS runtime."""
import ast
import hashlib
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
DPS = ROOT / "skills/dps"


def definitions(path, *, dps_syntax_error=False):
    """Compare definitions, allowing only the recorded DPS syntax-error adaptation."""
    result = {}
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            if dps_syntax_error and node.name == "_checked":
                expected, = ast.parse(
                    'try:\n    pass\nexcept expat.ExpatError as exc:\n'
                    '    raise ValueError(f"Invalid XML: {exc}") from exc\n'
                ).body[0].handlers
                handler, = (candidate for candidate in ast.walk(node)
                            if isinstance(candidate, ast.ExceptHandler) and ast.dump(candidate) == ast.dump(expected))
                handler.body[0].exc.func.id = "MalformedXmlError"
            result[node.name] = ast.dump(node)
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef):
                        result[node.name + "." + method.name] = ast.dump(method)
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            result[node.targets[0].id] = ast.dump(node.value)
    return result


class RuntimeSources(unittest.TestCase):
    def test_tracked_sources_and_shared_allocation_primitives(self):
        provenance = json.loads((DPS/"references/runtime-sources.json").read_text(encoding="utf-8"))
        shared = {
            "wps_cfb.py": ["CompoundFile." + name for name in ("u16", "u32", "sector", "claim", "regular", "mini", "tree")],
            "wps_ooxml.py": ["check_archive", "_check_entries", "read_part", "_read_exact", "preflight_archive",
                             "XmlBudgetExceeded", "XmlBudget", "_checked", "resolve_internal_target"],
            "wps_ooxml_objects.py": ["ChoiceElement", "CompatibilityTreeBuilder"],
        }
        for source, entry in provenance["sources"].items():
            with self.subTest(source=source):
                path = ROOT/source
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), entry["sha256"])
                before = definitions(path, dps_syntax_error=path.name == "wps_ooxml.py")
                after = definitions(DPS/entry["target"])
                names = shared[path.name] + [k for k in before.keys() & after.keys() if k.startswith("MAX_") and k != "MAX_STREAM_BYTES"]
                for key in names:
                    self.assertEqual(before[key], after[key], key)
