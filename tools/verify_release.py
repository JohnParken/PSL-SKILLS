"""Verify exact release archives, then run isolated package acceptance (no network).

Requires the same tools, tests and manifests shipped in verification/. Does not
mutate release ZIPs. The runtime manifest filenames define the expected Skill
set. Requires non-root Python >=3.12.11 / Expat >=2.6 for tests.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE_FILES = (
    "test_skill_runtime_packages.py", "runtime_package_support.py", "runtime_package_document_cases.py",
    "runtime_package_general_cases.py", "runtime_package_spreadsheet_cases.py", "runtime_package_wps_cases.py",
)


def _check_release_inventory(packages, manifest_dir):
    """Require one reported package for each shipped runtime manifest."""
    expected = {path.stem for path in manifest_dir.glob("*.json") if path.is_file()}
    if not expected:
        raise ValueError("No Skill runtime manifests found")
    names = [item["skill"] for item in packages]
    actual = set(names)
    if len(names) != len(actual):
        raise ValueError("Duplicate Skill packages in release report")
    if actual != expected:
        missing = sorted(expected - actual)
        unexpected = sorted(actual - expected)
        raise ValueError(f"Release Skill packages do not match runtime manifests (missing={missing}, unexpected={unexpected})")


def main(argv=None):
    """Verify release archive hashes and members before isolated package acceptance."""
    parser = argparse.ArgumentParser(description=__doc__)
    release = parser.add_mutually_exclusive_group(required=True)
    release.add_argument("release_dir", nargs="?", type=Path)
    release.add_argument("--release-dir", type=Path, dest="release_dir_option")
    args = parser.parse_args(argv)
    release_dir = args.release_dir or args.release_dir_option
    packages = json.loads((release_dir / "release.json").read_text(encoding="utf-8"))["packages"]
    manifest_dir = ROOT / "packaging/runtime-manifests"
    _check_release_inventory(packages, manifest_dir)
    with tempfile.TemporaryDirectory(prefix="verify-skill-release-") as directory:
        project = Path(directory)
        (project / "tools").mkdir()
        (project / "tests").mkdir()
        shutil.copy2(ROOT / "tools/package_skills.py", project / "tools/package_skills.py")
        for filename in ACCEPTANCE_FILES:
            shutil.copy2(ROOT / "tests" / filename, project / "tests" / filename)
        shutil.copytree(manifest_dir, project / "packaging/runtime-manifests")
        for item in packages:
            filename = item.get("file") or Path(item["output"]).name
            if Path(filename).name != filename or not filename.endswith(".zip"):
                raise ValueError("Unsafe release filename")
            archive_path = release_dir / filename
            if archive_path.is_symlink():
                raise ValueError("Symlink release archive")
            if hashlib.sha256(archive_path.read_bytes()).hexdigest() != item["sha256"]:
                raise ValueError("Release hash differs: " + filename)
            with zipfile.ZipFile(archive_path) as archive:
                members = archive.infolist()
                if len(members) != item["files"] or len({m.filename for m in members}) != len(members):
                    raise ValueError("Unexpected member count or duplicates")
                for member in members:
                    path = PurePosixPath(member.filename)
                    if (not path.parts or path.parts[0] != item["skill"] or path.is_absolute()
                            or any(part in (".", "..", "") for part in member.filename.split("/"))
                            or "\\" in member.filename or stat.S_ISLNK(member.external_attr >> 16)):
                        raise ValueError("Unsafe release member")
                    target = project / "skills" / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as handle:
                        handle.write(archive.read(member))
            print("Verified archive: " + filename, flush=True)
        # The test driver needs site-packages to construct DOCX and PDF fixtures.
        # The suite still selects the isolation flags for each installed runtime.
        result = subprocess.run([sys.executable, "-I", "-B", "-m", "unittest", "discover",
                                 "-s", str(project / "tests"), "-p", "test_skill_runtime_packages.py", "-v"],
                                cwd=project, check=False,
                                env=dict(os.environ, PSL_FIXTURE_SOURCE_ROOT=str(ROOT)))
        return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
