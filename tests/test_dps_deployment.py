"""Stage the production interpreter slot and exercise the read-only DPS ZIP on POSIX."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from xml.parsers import expat
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def module_at(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DpsDeployment(unittest.TestCase):
    @unittest.skipUnless(sys.version_info >= (3, 10) and expat.version_info >= (2, 6) and
                         hasattr(os, "getuid") and os.getuid() != 0, "requires eligible non-root POSIX environment")
    def test_production_slot_reads_without_write_permission(self):
        builder = module_at("package_dps", ROOT/"tools/package_skills.py")
        fixture = module_at("dps_fixture", ROOT/"skills/dps/scripts/test/dps_fixtures.py")
        print(platform.system(), platform.machine(), sys.version.split()[0], expat.EXPAT_VERSION, "uid", os.getuid())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root/"runtime.zip"
            builder.build_package(ROOT/"skills/dps", package)
            with zipfile.ZipFile(package) as archive:
                archive.extractall(root/"installation")
            skill = root/"installation/dps"
            bin_dir = skill/"scripts/.venv/bin"
            bin_dir.mkdir(parents=True)
            python = bin_dir/"python"
            python.symlink_to(sys.executable)
            task = root/"task"
            task.mkdir()
            source = task/"work.dps"
            source.write_bytes(fixture.compound(fixture.presentation_streams()))
            original = hashlib.sha256(source.read_bytes()).digest()
            dirs = [skill, task]
            for path in skill.rglob("*"):
                if path.is_dir():
                    dirs.append(path)
                elif not path.is_symlink():
                    path.chmod(0o444)
            both = [str(python), "-I", "-S", "-B", str(skill/"scripts/dps_cli.py")]
            try:
                for path in dirs:
                    path.chmod(0o555)
                source.chmod(0o444)
                self.assertFalse(os.access(task, os.W_OK))
                for args, code in ((["--check"],0), (["work.dps"],0), (["work.dps","--slides","1"],0),
                                   (["work.dps","--search","已删除"],0), (["../work.dps"],1)):
                    result = subprocess.run(both+args, cwd=task, env={"PATH":"","LC_ALL":"C"}, capture_output=True,
                                            text=True, encoding="utf-8", check=False, timeout=20)
                    self.assertEqual(result.returncode, code, result)
                    if args == ["--check"]:
                        self.assertEqual(result.stdout.strip(), "environment-ok")
                    elif args == ["work.dps"]:
                        self.assertEqual([s["title"] for s in json.loads(result.stdout)["slides"]], ["首先显示","保留的中文标题"])
                    elif "--search" in args:
                        self.assertEqual(json.loads(result.stdout)["slides"], [])
                self.assertEqual(hashlib.sha256(source.read_bytes()).digest(), original)
                self.assertEqual(list(task.iterdir()), [source])
            finally:
                for path in dirs:
                    path.chmod(0o755)
