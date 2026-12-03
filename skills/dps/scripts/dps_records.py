"""Bounded framing and current persist-directory lookup for an MS-PPT stream."""
from dataclasses import dataclass
import struct


class ReadError(ValueError):
    """Stable public error code with a bounded human-readable explanation."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class RecordBudget:
    """Count parsed PowerPoint records and enforce global depth and count bounds."""

    def __init__(self):
        self.count = 0

    def frame(self, data, pos, limit, depth=0):
        """Frame one record at an offset and return it with the next position."""
        self.count += 1
        if self.count > 250_000 or depth > 32:
            raise ReadError("resource_limit", "Presentation record count or depth exceeds the limit")
        if pos < 0 or pos + 8 > limit:
            raise ValueError("Incomplete PowerPoint record header")
        options, kind, length = struct.unpack_from("<HHI", data, pos)
        end = pos + 8 + length
        if end > limit:
            raise ValueError("PowerPoint record extends outside its container")
        return Record(kind, options & 15, options >> 4, data[pos + 8:end], self, depth), end


@dataclass
class Record:
    """A bounded PowerPoint record header and memoryview into its payload."""

    kind: int
    version: int
    instance: int
    data: memoryview
    budget: RecordBudget
    depth: int

    def children(self):
        """Yield this container's child records using the shared parse budget."""
        pos = 0
        while pos < len(self.data):
            child, pos = self.budget.frame(self.data, pos, len(self.data), self.depth + 1)
            yield child


def current_edit(user, budget):
    """Validate CurrentUserAtom and return the latest UserEditAtom offset."""
    atom, _ = budget.frame(memoryview(user), 0, len(user))
    if (atom.kind, atom.version, atom.instance) != (4086, 0, 0) or len(atom.data) < 20:
        raise ValueError("Invalid CurrentUserAtom")
    size, token, offset = struct.unpack_from("<III", atom.data)
    if token == 0xF3D1C4DF:
        raise ReadError("encrypted_unsupported", "Encrypted PowerPoint presentation")
    if token != 0xE391C05F or size != 20:
        raise ValueError("Unknown CurrentUserAtom token or size")
    name_size = struct.unpack_from("<H", atom.data, 12)[0]
    if name_size > 255 or len(atom.data) < 24 + name_size:
        raise ValueError("Truncated CurrentUserAtom")
    return offset


class PersistView:
    """Resolve offsets only to top-level record boundaries, newest definition first."""

    def __init__(self, user, document):
        budget = RecordBudget()
        latest = current_edit(user, budget)
        data = memoryview(document)
        if latest + 8 > len(data):
            raise ValueError("Current edit offset is outside the document")
        self.top = {}
        self.quirks = []
        pos = 0
        while pos <= latest:
            start = pos
            try:
                record, pos = budget.frame(data, start, len(data))
            except ReadError:
                raise
            except ValueError:
                if data[start] != 0:
                    raise
                while pos <= latest and data[pos] == 0:
                    pos += 1
                if pos > latest:
                    raise
                if "ppt_zero_padding_skipped" not in self.quirks:
                    self.quirks.append("ppt_zero_padding_skipped")
                continue
            self.top[start] = record
        self.persist = {}
        edit = latest
        edit_count = 0
        while True:
            edit_count += 1
            if edit_count > 4096:
                raise ReadError("resource_limit", "Too many incremental edits")
            atom = self.at(edit, 4085)
            if atom.version or atom.instance or len(atom.data) not in (28, 32):
                raise ValueError("Invalid UserEditAtom")
            previous, directory, doc_id, seed = struct.unpack_from("<4I", atom.data, 8)
            if len(atom.data) == 32 and struct.unpack_from("<I", atom.data, 28)[0]:
                raise ReadError("encrypted_unsupported", "An edit references a cryptographic session")
            if doc_id != 1 or not previous < directory < edit or seed > 0x100000:
                raise ValueError("Invalid edit chain or document persist ID")
            table = self.at(directory, 6002)
            if table.version or table.instance:
                raise ValueError("Invalid persist directory header")
            self._merge(table.data, directory, seed)
            if previous == 0:
                break
            edit = previous

    def at(self, offset, kind):
        """Resolve an offset only when it names a top-level record of the kind."""
        record = self.top.get(offset)
        if record is None or record.kind != kind:
            raise ValueError("Persist or edit pointer does not reference the required top-level record")
        return record

    def _merge(self, data, directory, seed):
        pos = 0
        seen = set()
        while pos < len(data):
            if pos + 4 > len(data):
                raise ValueError("Truncated persist directory entry")
            field = struct.unpack_from("<I", data, pos)[0]
            first, count = field & 0xFFFFF, field >> 20
            pos += 4
            if not first or not count or first + count - 1 > min(seed, 0xFFFFF) or pos + count * 4 > len(data):
                raise ValueError("Invalid persist directory range")
            for identifier in range(first, first + count):
                offset = struct.unpack_from("<I", data, pos)[0]
                pos += 4
                if identifier in seen or offset >= directory or offset not in self.top:
                    raise ValueError("Invalid or overlapping persist directory entries")
                seen.add(identifier)
                self.persist.setdefault(identifier, offset)
                if len(self.persist) > 65_536:
                    raise ReadError("resource_limit", "Too many persist objects")

    def get(self, identifier, kind):
        """Look up a persist ID and validate its referenced top-level record kind."""
        return self.at(self.persist.get(identifier), kind)
