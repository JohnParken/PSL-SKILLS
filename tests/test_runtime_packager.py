"""Common packager safety, explicit membership and reproducibility regressions."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
from io import StringIO
import json
from pathlib import Path
import pyexpat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("all_skill_packager", REPO / "tools/package_skills.py")
PACKAGER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PACKAGER)


class RuntimePackagerTests(unittest.TestCase):
    """Check deterministic installation bytes and path rejection with temporary fixtures."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="runtime-packager-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.source = self.work / "source"
        self.source.mkdir()
        (self.source / "SKILL.md").write_text('---\nname: sample\nversion: "20261109.1200.0000"\n---\nBody\n', encoding="utf-8")
        (self.source / "scripts").mkdir()
        (self.source / "scripts/main.py").write_text('print("ok")\n', encoding="utf-8")
        self.manifest = self.work / "manifest.json"
        self.data = {"schema_version": 1, "files": ["SKILL.md", "scripts/main.py"],
                     "exclude_prefixes": ["scripts/test/", "assets/user_fonts/"], "exclude_files": {}}
        self.write_manifest()

    def write_manifest(self):
        """Write the current explicit runtime-manifest fixture."""
        self.manifest.write_text(json.dumps(self.data), encoding="utf-8")

    def build(self, name="package.zip"):
        """Invoke the packager on the fixture and return its output path and report."""
        return PACKAGER.build_package(self.source, self.work / name, self.manifest)

    @unittest.skipUnless(sys.version_info >= (3, 10) and pyexpat.version_info >= (2, 6, 0),
                         'fixture requires a supported shared interpreter')
    def test_shared_interpreter_provisioning_refuses_an_existing_other_slot(self):
        """Preserve an occupied deployment slot when it points away from the supplied interpreter."""
        install = self.work / 'installed'
        environment = self.work / 'shared'
        (environment / 'bin').mkdir(parents=True)
        (environment / 'bin/python').symlink_to(sys.executable)
        for skill in ('wps', 'et'):
            (install / skill / 'scripts').mkdir(parents=True)
            (install / skill / 'SKILL.md').touch()
        wps_slot = install / 'wps/scripts/.venv'
        et_slot = install / 'et/scripts/.venv'
        et_slot.mkdir()
        command = [sys.executable, '-I', '-S', '-B', str(REPO / 'tools/provision_skill_python.py'),
                   '--skills-root', str(install), '--python-env', str(environment), 'wps', 'et']
        rejected = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(rejected.returncode, 1, rejected.stderr)
        self.assertFalse(wps_slot.is_symlink())
        self.assertTrue(et_slot.is_dir())
        et_slot.rmdir()
        for expected in ('linked', 'already_provisioned'):
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout)['skills'], {'wps': expected, 'et': expected})
            self.assertEqual(wps_slot.resolve(), environment.resolve())
            self.assertEqual(et_slot.resolve(), environment.resolve())

    def test_deterministic_exact_members_and_source_bytes(self):
        """Compare repeated archives and each stored member against the fixture source."""
        first = self.build()
        second = self.build("second.zip")
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertEqual(first["skill"], "sample")
        with zipfile.ZipFile(self.work / "package.zip") as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {"sample/" + name for name in self.data["files"]})
            for name in self.data["files"]:
                self.assertEqual(archive.read("sample/" + name), (self.source / name).read_bytes())

    def test_new_unknown_runtime_file_is_not_silently_dropped(self):
        """Require explicit classification when a new source file appears."""
        (self.source / "scripts/new.py").write_text("pass\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unclassified"):
            self.build()
        self.assertFalse((self.work / "package.zip").exists())

    def test_missing_required_file_refuses_publication(self):
        """Fail before creating a ZIP when the manifest names an absent file."""
        (self.source / "scripts/main.py").unlink()
        with self.assertRaisesRegex(ValueError, "Missing runtime"):
            self.build()
        self.assertFalse((self.work / "package.zip").exists())

    def test_test_and_cache_files_are_excluded(self):
        """Exclude source-only tests and caches from the built runtime."""
        for name in ("scripts/test/test_sample.py", "scripts/__pycache__/main.pyc", ".DS_Store"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"not runtime")
        result = self.build()
        self.assertEqual(result["files"], 2)
        self.assertEqual(len(result["excluded_files"]), 3)

    def test_private_font_bytes_and_symlinks_are_never_read(self):
        """Keep private-font content and links outside the package inventory."""
        fonts = self.source / "assets/user_fonts"
        fonts.mkdir(parents=True)
        (fonts / "NOTICE.txt").write_text("Private fonts are excluded.\n", encoding="utf-8")
        (fonts / "private.ttf").write_bytes(b"private font sentinel")
        (fonts / "linked.ttf").symlink_to(self.work / "nonexistent-private-target")
        self.data["files"].append("assets/user_fonts/NOTICE.txt")
        self.write_manifest()
        self.build()
        with zipfile.ZipFile(self.work / "package.zip") as archive:
            self.assertEqual([n for n in archive.namelist() if "user_fonts" in n], ["sample/assets/user_fonts/NOTICE.txt"])
            self.assertNotIn(b"private font sentinel", b"".join(archive.read(n) for n in archive.namelist()))

    def test_manifest_cannot_include_private_font(self):
        """Reject explicit manifest entries inside a private-font directory."""
        self.data["files"].append("assets/user_fonts/private.ttf")
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "Private installation"):
            self.build()

    def test_symlink_source_and_runtime_file_are_rejected(self):
        """Reject both a linked Skill directory and linked runtime members."""
        target = self.source / "scripts/main.py"
        target.unlink()
        target.symlink_to(self.work / "outside.py")
        with self.assertRaisesRegex(ValueError, "Symlink"):
            self.build()
        link = self.work / "linked-source"
        link.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(ValueError):
            PACKAGER.build_package(link, self.work / "out.zip", self.manifest)

    def test_existing_output_and_link_are_unchanged(self):
        """Preserve a previously occupied ZIP path, including a symlink."""
        target = self.work / "package.zip"
        target.write_bytes(b"existing user package")
        before = hashlib.sha256(target.read_bytes()).hexdigest()
        with self.assertRaises(FileExistsError):
            self.build()
        link = self.work / "link.zip"
        link.symlink_to(target)
        with self.assertRaises(FileExistsError):
            self.build("link.zip")
        self.assertEqual(hashlib.sha256(target.read_bytes()).hexdigest(), before)
        self.assertTrue(link.is_symlink())

    def test_output_inside_source_is_rejected(self):
        """Reject a build destination within the runtime inputs."""
        with self.assertRaises(ValueError):
            PACKAGER.build_package(self.source, self.source / "bad.zip", self.manifest)
        self.assertFalse((self.source / "bad.zip").exists())

    def test_partial_build_protects_all_skill_directories_before_creating_outputs(self):
        """Reject direct, nested and aliased output paths even for an unselected Skill."""
        skills = self.work / "skills"
        other = skills / "other"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("other", encoding="utf-8")
        self.source.rename(skills / "sample")
        alias = self.work / "alias"
        alias.symlink_to(other, target_is_directory=True)
        before = set(skills.rglob("*"))
        with patch.object(PACKAGER, "REPO", self.work), patch.object(PACKAGER, "MANIFESTS", self.work):
            self.manifest.rename(self.work / "sample.json")
            for directory in (skills, other, other / "nested", alias, alias / "nested", skills / "sample"):
                for flags in ([], ["--write-release-json"]):
                    with self.subTest(directory=directory, flags=flags), redirect_stderr(StringIO()) as errors:
                        self.assertEqual(PACKAGER.main(["sample", "--output-dir", str(directory), *flags]), 1)
                        self.assertIn("outside the skills source tree", errors.getvalue())
                        self.assertEqual(set(skills.rglob("*")), before)
            with self.assertRaisesRegex(ValueError, "outside the skills source tree"):
                PACKAGER.build_package(skills / "sample", alias / "bad.zip")
            self.assertEqual(set(skills.rglob("*")), before)
            with redirect_stdout(StringIO()):
                self.assertEqual(PACKAGER.main(["sample", "--output-dir", str(self.work / "release")]), 0)

    def test_unsafe_duplicate_and_conflicting_members_are_rejected(self):
        """Reject traversal, repeated names and overlapping manifest declarations."""
        for member in ("../outside.py", "/absolute.py", "scripts/../main.py", "scripts\\bad.py", "SKILL.md", "scripts/test/test_sample.py"):
            with self.subTest(member=member):
                self.data["files"] = ["SKILL.md", "scripts/main.py", member]
                self.write_manifest()
                with self.assertRaises(ValueError):
                    self.build()

    def test_unknown_manifest_schema_is_rejected(self):
        """Reject a newer or unavailable manifest schema version."""
        self.data["unexpected"] = True
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.build()

    def test_shared_runtime_must_come_from_a_reviewed_standalone_manifest(self):
        """Accept only shared files listed by their standalone provider."""
        provider = self.work / 'skills' / 'shared'
        provider.mkdir(parents=True)
        (provider / 'SKILL.md').write_text('---\nname: shared\nversion: "20261109.1200.0000"\n---\n', encoding='utf-8')
        (provider / 'public.py').write_bytes(b'print("shared")\n')
        (provider / 'private.py').write_bytes(b'print("excluded")\n')
        provider_manifest = self.work / 'shared.json'
        provider_data = {"schema_version": 1, "files": ["SKILL.md", "public.py"],
                         "exclude_prefixes": [], "exclude_files": {"private.py": "not distributed"}}
        provider_manifest.write_text(json.dumps(provider_data), encoding='utf-8')
        self.data.update(schema_version=2, shared_runtime={"skill": "shared", "files": ["public.py"]})
        self.write_manifest()
        with patch.object(PACKAGER, 'REPO', self.work), patch.object(PACKAGER, 'MANIFESTS', self.work):
            result = self.build()
            self.assertEqual(result['shared_runtime'], {'skill': 'shared', 'version': '20261109.1200.0000', 'files': 1})
            with zipfile.ZipFile(self.work / 'package.zip') as archive:
                self.assertEqual(archive.read('sample/public.py'), (provider / 'public.py').read_bytes())
                self.assertNotIn('sample/private.py', archive.namelist())
            for members in (['private.py'], ['../public.py'], ['SKILL.md'], ['public.py', 'public.py']):
                with self.subTest(members=members):
                    self.data['shared_runtime']['files'] = members
                    self.write_manifest()
                    with self.assertRaises(ValueError):
                        self.build('rejected.zip')
                    self.assertFalse((self.work / 'rejected.zip').exists())
            self.data['shared_runtime']['files'] = ['public.py']
            self.write_manifest()
            provider_data.update(schema_version=2, shared_runtime={"skill": "sample", "files": ["scripts/main.py"]})
            provider_manifest.write_text(json.dumps(provider_data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'standalone manifest'):
                self.build('rejected.zip')

    def test_write_release_json_publishes_and_refuses_overwrite(self):
        """Write release.json alongside ZIPs and refuse overwriting an existing file or symlink."""
        repo = self.work / 'repo'
        skill = repo / 'skills' / 'sample'
        (skill / 'scripts').mkdir(parents=True)
        (skill / 'SKILL.md').write_text('---\nname: sample\nversion: "20261109.1200.0000"\n---\nBody\n', encoding='utf-8')
        (skill / 'scripts/main.py').write_text('print("ok")\n', encoding='utf-8')
        manifests = repo / 'packaging' / 'runtime-manifests'
        manifests.mkdir(parents=True)
        (manifests / 'sample.json').write_text(json.dumps(self.data), encoding='utf-8')
        out_dir = self.work / 'release'

        with patch.object(PACKAGER, 'REPO', repo), patch.object(PACKAGER, 'MANIFESTS', manifests):
            stdout = StringIO()
            with redirect_stdout(stdout):
                code = PACKAGER.main(['--output-dir', str(out_dir), '--write-release-json'])
            self.assertEqual(code, 0)
            release_json = out_dir / 'release.json'
            self.assertTrue(release_json.is_file())
            self.assertEqual(json.loads(release_json.read_text(encoding='utf-8')), json.loads(stdout.getvalue()))

            # Existing release.json must stop preflight before creating any ZIP in a new directory.
            occupied = self.work / 'occupied'
            occupied.mkdir()
            (occupied / 'release.json').write_text('existing\n', encoding='utf-8')
            stderr = StringIO()
            with redirect_stderr(stderr):
                code = PACKAGER.main(['--output-dir', str(occupied), '--write-release-json'])
            self.assertEqual(code, 1)
            self.assertIn('Refusing to overwrite', stderr.getvalue())
            self.assertEqual(list(occupied.glob('*.zip')), [])

            # Broken symlink release.json must also be rejected before creating any ZIP.
            linked = self.work / 'linked-release'
            linked.mkdir()
            (linked / 'release.json').symlink_to(self.work / 'missing-target.json')
            stderr = StringIO()
            with redirect_stderr(stderr):
                code = PACKAGER.main(['--output-dir', str(linked), '--write-release-json'])
            self.assertEqual(code, 1)
            self.assertIn('Refusing to overwrite', stderr.getvalue())
            self.assertEqual(list(linked.glob('*.zip')), [])


if __name__ == "__main__":
    unittest.main()
