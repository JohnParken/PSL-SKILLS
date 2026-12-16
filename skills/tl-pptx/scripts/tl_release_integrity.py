"""Verify the independent tl-pptx release, not the upstream official distribution.

The hash pins the canonical manifest. The verifier's own manifest entry hashes
its source with only this pin normalized to avoid a circular digest. Authenticity
of a whole replacement release requires checking its separately trusted ZIP hash.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat

PIN = "cea1e7b2c7d7b31c4580586854512b3053b65abbb3112010bf5d3b7774dbf9d3"
INDEX = "references/tl-release-integrity.json"
SELF = "scripts/tl_release_integrity.py"

def digest(data):
    """Return a lowercase SHA-256 fingerprint."""
    return hashlib.sha256(data).hexdigest()

def verify(root):
    """Fail on wrong identity, missing, added, changed or linked runtime files."""
    inventory = set()
    for parent, dirs, files in os.walk(root, followlinks=False, onerror=_raise):
        base = Path(parent)
        for name in dirs[:]:
            path = base / name
            rel = path.relative_to(root).as_posix()
            if rel in {"scripts/test", "scripts/.venv"}:
                dirs.remove(name)
            elif path.is_symlink():
                return False
            elif name == "__pycache__":
                return False
        for name in files:
            path = base / name
            if not stat.S_ISREG(path.lstat().st_mode):
                return False
            if name != ".DS_Store":
                inventory.add(path.relative_to(root).as_posix())
    if INDEX not in inventory:
        return False
    index = (root / INDEX).read_bytes()
    if digest(index) != PIN:
        return False
    expected = json.loads(index)
    if expected["distribution"] != "tl-pptx (unofficial MIT derivative)":
        return False
    hashes = expected["sha256"]
    if set(hashes) != inventory - {INDEX}:
        return False
    for name in sorted(inventory - {INDEX}):
        data = (root / name).read_bytes()
        if name == "SKILL.md":
            # Only the plain deployment name is variable. Pin every other byte,
            # including delimiters, whitespace, line endings and the full body.
            header = re.match(rb"---\nname: ([a-z][a-z0-9-]*)\n", data)
            if not header or header[1].endswith(b"-") or header[1].decode("ascii") != root.name:
                return False
            data = data[:header.start(1)] + b"tl-pptx" + data[header.end(1):]
        if name == SELF:
            marker = ('PIN = "' + PIN + '"').encode()
            if data.count(marker) != 1:
                return False
            data = data.replace(marker, ('PIN = "' + '0' * 64 + '"').encode())
        if digest(data) != hashes[name]:
            return False
    return True

def _raise(error):
    """Do not mistake unreadable directories for empty ones."""
    raise error
