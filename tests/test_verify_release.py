"""Exercise release inventory validation and archive preflight without dependencies."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import importlib.util
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

REPO = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("release_verifier", REPO / "tools/verify_release.py")
VERIFIER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFIER)


class ReleaseVerifierTests(unittest.TestCase):
    """Verify reports against a temporary verification tree and synthetic ZIPs."""

    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        work = Path(contexts.enter_context(tempfile.TemporaryDirectory(prefix="verify-release-tests-")))
        verification = work / "verification"
        self.release = work / "release"
        self.release.mkdir()
        self.manifests = verification / "packaging/runtime-manifests"
        self.manifests.mkdir(parents=True)
        for name in ("alpha", "beta"):
            (self.manifests / f"{name}.json").write_text('{"files": ["SKILL.md"]}', encoding="utf-8")
        for relative in ("tools/package_skills.py", *("tests/" + name for name in VERIFIER.ACCEPTANCE_FILES)):
            entry = verification / relative
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_bytes(f"fixture:{relative}\n".encode("utf-8"))
        contexts.enter_context(patch.object(VERIFIER, "ROOT", verification))
        self.acceptance = contexts.enter_context(patch.object(VERIFIER.subprocess, "run", autospec=True))

    def make_package(self, skill, member=None):
        """Create a synthetic archive and its matching report row."""
        archive_path = self.release / f"{skill}-runtime.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr(member or f"{skill}/SKILL.md", f"# {skill}\n")
        return {
            "skill": skill,
            "file": archive_path.name,
            "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
            "files": 1,
        }

    def verify(self, *packages):
        """Run the public CLI entry point with this report."""
        (self.release / "release.json").write_text(json.dumps({"packages": packages}), encoding="utf-8")
        with redirect_stdout(StringIO()):
            return VERIFIER.main(["--release-dir", str(self.release)])

    def verify_positional(self, *packages):
        """Run the public CLI entry point with a positional release directory."""
        (self.release / "release.json").write_text(json.dumps({"packages": packages}), encoding="utf-8")
        with redirect_stdout(StringIO()):
            return VERIFIER.main([str(self.release)])

    def test_matches_manifest_inventory_in_any_order(self):
        """Accept a two-package release and pass its isolated source to acceptance."""
        (self.manifests / "README.md").touch()
        (self.manifests / "not-a-manifest.json").mkdir()

        def run_acceptance(command, *, cwd, check, env):
            self.assertEqual(command[1:5], ["-I", "-B", "-m", "unittest"])
            self.assertFalse(check)
            self.assertEqual(env["PSL_FIXTURE_SOURCE_ROOT"], str(VERIFIER.ROOT))
            for name in VERIFIER.ACCEPTANCE_FILES:
                copied = cwd / "tests" / name
                self.assertTrue(copied.is_file())
                self.assertEqual(copied.read_bytes(), (VERIFIER.ROOT / "tests" / name).read_bytes())
            for skill in ("alpha", "beta"):
                self.assertEqual((cwd / f"skills/{skill}/SKILL.md").read_text(encoding="utf-8"), f"# {skill}\n")
                self.assertTrue((cwd / f"packaging/runtime-manifests/{skill}.json").is_file())
            return subprocess.CompletedProcess(command, 0)

        self.acceptance.side_effect = run_acceptance
        self.assertEqual(self.verify(self.make_package("beta"), self.make_package("alpha")), 0)
        self.acceptance.assert_called_once()

    def test_accepts_packager_output_fallback_and_positional_release_dir(self):
        """Resolve the archive basename from packager output and accept positional CLI input."""
        alpha = self.make_package("alpha")
        alpha["output"] = str(self.release / alpha.pop("file"))
        beta = self.make_package("beta")
        self.acceptance.return_value = subprocess.CompletedProcess([], 0)

        self.assertEqual(self.verify_positional(alpha, beta), 0)
        self.acceptance.assert_called_once()
        _, kwargs = self.acceptance.call_args
        self.assertEqual(kwargs["env"]["PSL_FIXTURE_SOURCE_ROOT"], str(VERIFIER.ROOT))

    def test_cli_requires_exactly_one_release_directory_form(self):
        """Reject missing and conflicting release directory arguments as usage errors."""
        for arguments in ([], [str(self.release), "--release-dir", str(self.release)]):
            with self.subTest(arguments=arguments):
                stderr = StringIO()
                with redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
                    VERIFIER.main(arguments)
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("usage:", stderr.getvalue())
        self.acceptance.assert_not_called()

    def test_rejects_missing_and_unexpected_packages(self):
        """A report with the right count can still contain the wrong Skill."""
        for names, detail in ((["alpha"], "missing=['beta'], unexpected=[]"),
                              (["alpha", "gamma"], "missing=['beta'], unexpected=['gamma']"),
                              (["alpha", "beta", "gamma"], "missing=[], unexpected=['gamma']")):
            with self.subTest(names=names):
                with self.assertRaises(ValueError) as raised:
                    self.verify(*({"skill": name} for name in names))
                self.assertIn(detail, str(raised.exception))
        self.acceptance.assert_not_called()

    def test_rejects_duplicate_package_names(self):
        """Compare the original name count as well as the unique name set."""
        with self.assertRaisesRegex(ValueError, "Duplicate Skill packages"):
            self.verify({"skill": "alpha"}, {"skill": "beta"}, {"skill": "alpha"})
        self.acceptance.assert_not_called()

    def test_rejects_empty_manifest_inventory(self):
        """An empty verification tree cannot validate an empty release."""
        for manifest in self.manifests.glob("*.json"):
            manifest.unlink()
        with self.assertRaisesRegex(ValueError, "No Skill runtime manifests"):
            self.verify()
        self.acceptance.assert_not_called()

    def test_retains_archive_metadata_and_filename_checks(self):
        """Reject incorrect metadata and unsafe report filenames before acceptance."""
        alpha = self.make_package("alpha")
        beta = self.make_package("beta")
        for invalid, error in (({"sha256": "0" * 64}, "Release hash differs"),
                               ({"files": 2}, "Unexpected member count or duplicates"),
                               ({"file": "../alpha-runtime.zip"}, "Unsafe release filename")):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, error):
                    self.verify({**alpha, **invalid}, beta)
        self.acceptance.assert_not_called()

    def test_retains_archive_member_path_checks(self):
        """Reject an unsafe member even when the report hash and count match."""
        with self.assertRaisesRegex(ValueError, "Unsafe release member"):
            self.verify(self.make_package("alpha", "alpha/../outside.md"), self.make_package("beta"))
        self.acceptance.assert_not_called()
