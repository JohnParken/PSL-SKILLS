"""Rebuild the local V9.1.3 evaluation suite from the pinned, unmodified V9.1.2 ZIP."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

BASE_SHA256 = "34b10b9ba391efbb4eeebdbe3381fe34f5099f90dc3619893f8a78a2b5b7c2c0"
PATCH = Path(__file__).resolve().with_name("changes.patch")


def build(base, output):
    if sha256(base.read_bytes()).hexdigest() != BASE_SHA256:
        raise ValueError("Expected the original V9.1.2 release ZIP")
    with TemporaryDirectory() as temp:
        tmp = Path(temp)
        with ZipFile(base) as archive:
            archive.extractall(tmp)  # All entry bytes and names are pinned by BASE_SHA256 above.
        root = tmp / "psl-test-suite-v9.1.2"
        subprocess.run(["git", "apply", "--check", str(PATCH)], cwd=root, check=True)
        subprocess.run(["git", "apply", str(PATCH)], cwd=root, check=True)
        entries = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
        manifest = "".join(f"{sha256((root / n).read_bytes()).hexdigest()}  {n}\n"
                           for n in entries if n != "SHA256SUMS")
        (root / "SHA256SUMS").write_bytes(manifest.encode())
        rebuilt = tmp / "release.zip"
        with ZipFile(rebuilt, "x") as archive:
            for n in entries:
                info = ZipInfo("psl-test-suite-v9.1.3/" + n)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, (root / n).read_bytes(), compress_type=ZIP_DEFLATED)
        with ZipFile(rebuilt) as archive:
            if archive.testzip() is not None:
                raise ValueError("Rebuilt suite failed CRC validation")
        with output.open("xb") as dest, rebuilt.open("rb") as src:
            shutil.copyfileobj(src, dest)
    print(f"{sha256(output.read_bytes()).hexdigest()}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.base, args.output)
