"""Pin and compare the infrastructure shipped in the independent DPS runtime."""
import ast
import hashlib
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
DPS = ROOT / "skills/dps"

DPS_DIRECTORY_POLICY = """
if not self.presentation:
    raise ValueError('Unreachable nonempty directory entries')
self.quirks.append('cfb_unreachable_directory_entries')
"""
DPS_URI_POLICY = r"""
if (not target or any(c in target for c in ('\\', '?', '#', ':', '\x00'))
        or re.search(r'%(?:2f|5c|00)', target, flags=re.IGNORECASE)):
    raise ValueError('unsupported related-part target URI')
if '%' in target:
    try:
        target = unquote(target, encoding='utf-8', errors='strict')
    except UnicodeDecodeError as exc:
        raise ValueError('unsupported related-part target URI') from exc
    if any(c in target for c in ('\\', '?', '#', ':', '\x00')):
        raise ValueError('unsupported related-part target URI')
"""
WPS_URI_POLICY = r"""
if not target or any(c in target for c in ('\\', '%', '?', '#', ':', '\x00')):
    raise ValueError('unsupported related-part target URI')
"""


def normalize_policy(body, start, *, expected, upstream, definition):
    """Replace an exact recorded DPS policy before comparing the rest to WPS."""
    expected_nodes = ast.parse(expected).body
    policy_slice = slice(start, start + len(expected_nodes))
    if list(map(ast.dump, body[policy_slice])) != list(map(ast.dump, expected_nodes)):
        raise AssertionError(f"Recorded DPS adaptation changed: {definition}")
    body[policy_slice] = ast.parse(upstream).body


def definitions(path, *, dps_syntax_error=False, policy_source=None):
    """Compare definitions, allowing only the exact recorded DPS adaptations."""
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
            if policy_source == "wps_ooxml.py" and node.name == "resolve_internal_target":
                normalize_policy(node.body, 1, expected=DPS_URI_POLICY, upstream=WPS_URI_POLICY,
                                 definition=node.name)
            result[node.name] = ast.dump(node)
            if isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef):
                        key = node.name + "." + method.name
                        if policy_source == "wps_cfb.py" and key == "CompoundFile.tree":
                            final_check = method.body[-1]
                            if not isinstance(final_check, ast.If):
                                raise AssertionError(f"Missing unreachable-entry check: {key}")
                            normalize_policy(
                                final_check.body, 0, expected=DPS_DIRECTORY_POLICY,
                                upstream="raise ValueError('Unreachable nonempty directory entries')",
                                definition=key,
                            )
                        result[key] = ast.dump(method)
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
                after = definitions(DPS/entry["target"], policy_source=path.name)
                names = shared[path.name] + [k for k in before.keys() & after.keys() if k.startswith("MAX_") and k != "MAX_STREAM_BYTES"]
                for key in names:
                    self.assertEqual(before[key], after[key], key)
