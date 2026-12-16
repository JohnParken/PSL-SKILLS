# SPDX-License-Identifier: MIT
"""Resolve a unique ET transfer provider in a trusted, read-only sibling installation."""
import json
from pathlib import Path
import re

from _artifact_runtime.controlled_cleanup import _unique_object

IDENTITY = 'psl.spreadsheet.et'
CAPABILITY = 'spreadsheet.et.transfer'
MAX_SIBLINGS = 256


def public_name(root):
    """Read the single plain deployment name, without interpreting arbitrary YAML."""
    marker = root / 'SKILL.md'
    if marker.is_symlink() or not marker.is_file():
        raise ValueError('Missing or linked Skill entry')
    with marker.open('rb') as stream:
        header = stream.read(8192).replace(b'\r\n', b'\n').split(b'\n---\n', 1)
    if len(header) != 2 or not header[0].startswith(b'---\n'):
        raise ValueError('Invalid Skill header')
    names = re.findall(rb'^name: ([a-z][a-z0-9-]*)$', header[0], re.M)
    if len(names) != 1 or names[0].endswith(b'-') or len(re.findall(rb"""^\s*['"]?name['"]?\s*:""", header[0], re.M)) != 1:
        raise ValueError('Invalid Skill name')
    return names[0].decode('ascii')


def _declared(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Linked or invalid provider declaration')
    with path.open('rb') as stream:
        data = stream.read(4097)
    if len(data) > 4096:
        raise ValueError('Oversized provider declaration')
    info = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_object)
    if not isinstance(info, dict) or info.get('skill_id') != IDENTITY:
        return False
    capabilities = info.get('capabilities')
    version = capabilities.get(CAPABILITY) if isinstance(capabilities, dict) else None
    if info.get('schema_version') != 'skill_identity_v1' or type(version) is not int or version != 1:
        raise ValueError('ET transfer v1 required')
    return True


def resolve_et(installation):
    """Never load candidates during discovery. The entry path is fixed by the public contract."""
    task = Path.cwd().resolve()
    if installation.is_relative_to(task):
        raise ValueError('Unsafe ET installation. Keep task and installed providers separate')
    found = []
    for index, root in enumerate(installation.iterdir()):
        if index >= MAX_SIBLINGS:
            raise ValueError('Too many entries in Skill installation')
        if root.is_symlink() or not root.is_dir() or task.is_relative_to(root):
            continue
        scripts = root / 'scripts'
        if scripts.is_symlink() or not scripts.is_dir():
            continue
        declaration = scripts / 'skill_identity.json'
        if declaration.is_symlink() or declaration.exists():
            if not _declared(declaration):
                continue
        elif root.name != 'et' or not (scripts / 'read_et.py').is_file():
            # Only the original, explicitly named v1 pair predates declarations.
            continue
        if public_name(root) != root.name:
            raise ValueError('Invalid ET provider identity: match the directory and name')
        found.append(scripts)
    if not found:
        raise ValueError('ET provider unavailable. Install the ET reader beside the XLSX writer under one trusted root')
    if len(found) != 1:
        raise ValueError('Ambiguous ET providers. Install one ET transfer provider')
    scripts = found[0]
    if any(child.is_symlink() for child in scripts.iterdir() if child.name != '.venv'):
        raise ValueError('Linked ET runtime is not supported')
    entry = scripts / 'read_et.py'
    if not entry.is_file():
        raise ValueError('ET transfer v1 entry unavailable')
    return entry
