"""Saved data for explicitly referenced embedded charts. No OLE activation."""
import math
import struct
import zlib

from dps_cfb import CompoundFile, SIGNATURE
from dps_records import ReadError


class ChartObjects:
    """Resolve explicitly referenced embedded chart caches without activation."""

    def __init__(self, children, view):
        self.view = view
        self.objects = {}
        self.issues = []
        self.remaining = 32 * 1024 * 1024
        self.count = 0
        for catalog in (item for item in children if item.kind == 1033):
            for embed in (item for item in catalog.children() if item.kind == 4044):
                atoms = [item for item in embed.children() if item.kind == 4035]
                if len(atoms) != 1 or len(atoms[0].data) != 24:
                    raise ValueError("Invalid embedded object descriptor")
                _, mode, oid, subtype, pid, _ = struct.unpack("<6I", atoms[0].data)
                if oid in self.objects:
                    raise ValueError("Ambiguous embedded object identifier")
                self.objects[oid] = (mode, subtype, pid)

    def take_issues(self):
        """Return accumulated chart gaps and clear the issue collector."""
        issues, self.issues = self.issues, []
        return issues

    def resolve(self, oid):
        """Read saved cache values for a supported embedded chart reference."""
        mode, subtype, pid = self.objects.get(oid, (None, None, None))
        if mode != 0 or subtype not in (4, 14):
            return None
        self.count += 1
        if self.count > 256:
            raise ReadError("resource_limit", "Too many embedded chart references")
        record = self.view.get(pid, 4113)
        data = record.data
        if record.version or record.instance not in (0, 1):
            raise ValueError("Invalid embedded chart storage record")
        if record.instance and len(data) < 4:
            raise ValueError("Missing compressed chart length")
        size = struct.unpack_from("<I", data)[0] if record.instance else len(data)
        if size > min(self.remaining, 8 * 1024 * 1024):
            raise ReadError("resource_limit", "Embedded chart storage exceeds its byte budget")
        self.remaining -= size
        if record.instance:
            decoder = zlib.decompressobj()
            data = decoder.decompress(data[4:], size + 1)
            if len(data) != size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
                raise ValueError("Compressed chart length or termination mismatch")
        else:
            data = bytes(data)
        chart, gaps = {"kind": "chart", "source": "missing_cache"}, {"chart_cache_unavailable"}
        if data.startswith(SIGNATURE):
            book = CompoundFile(data)
            if book.encrypted:
                raise ReadError("encrypted_unsupported", "Encrypted embedded chart")
            workbooks = [v for p, v in book.streams.items() if len(p) == 1 and p[0].casefold() == "workbook"]
            if len(workbooks) == 1:
                chart, gaps = workbook_chart(workbooks[0], subtype)
        self.issues.extend({"code": code, "object": "chart"} for code in sorted(gaps))
        return chart


def records(data, start):
    """Yield bounded BIFF records from an offset through the first EOF record."""
    pos = start
    for _ in range(100_000):
        if pos + 4 > len(data):
            raise ValueError("Truncated BIFF chart record")
        kind, size = struct.unpack_from("<HH", data, pos)
        end = pos + size + 4
        if size > 8224 or end > len(data):
            raise ValueError("Invalid BIFF chart record size")
        yield kind, memoryview(data)[pos + 4:end], end
        if kind == 0x000A:
            return
        pos = end
    raise ReadError("resource_limit", "Embedded chart record count exceeds the limit")


def chart_start(data, subtype):
    """Locate a supported chart-sheet substream inside a BIFF workbook."""
    if len(data) < 8 or struct.unpack_from("<H", data)[0] != 0x0809:
        return None
    version, substream = struct.unpack_from("<HH", data, 4)
    if version != 0x0600 or substream != 0x0005:
        return None
    sheets = []
    end = 0
    for kind, payload, end in records(data, 0):
        if kind == 0x002F:
            raise ReadError("encrypted_unsupported", "Encrypted embedded workbook")
        if kind == 0x0085 and len(payload) >= 8 and payload[5] == 2:
            sheets.append(struct.unpack_from("<I", payload)[0])
    if subtype == 4:
        start = end
    elif len(sheets) == 1:
        start = sheets[0]
    else:
        return None
    if not end <= start <= len(data) - 8:
        raise ValueError("Embedded chart sheet offset outside its workbook")
    kind, size, version, stream = struct.unpack_from("<4H", data, start)
    return start if (kind, version, stream) == (0x0809, 0x0600, 0x0020) and size >= 4 else None


def biff_string(payload, pos, short=False):
    """Decode a bounded BIFF byte or Unicode string field, or return None."""
    width = 1 if short else 2
    if len(payload) < pos + width + 1:
        return None
    count = int.from_bytes(payload[pos:pos + width], "little")
    flags = payload[pos + width]
    if flags not in (0, 1) or len(payload) != pos + width + 1 + count * (1 + flags):
        return None
    return bytes(payload[pos + width + 1:]).decode("utf-16le" if flags else "latin1")


def cell_value(kind, data):
    """Decode a supported scalar BIFF cell record, leaving unknown values unavailable."""
    if kind == 0x0203 and len(data) == 14:
        value = struct.unpack_from("<d", data, 6)[0]
        if math.isfinite(value):
            return repr(value)
    if kind == 0x0204:
        return biff_string(data, 6)
    if kind == 0x0205 and len(data) == 8:
        if data[7] == 0 and data[6] in (0, 1):
            return bool(data[6])
    return None


def workbook_chart(data, subtype):
    """Extract saved BIFF chart series and report any missing cache coverage."""
    chart = {"kind": "chart", "source": "missing_cache"}
    start = chart_start(data, subtype)
    if start is None:
        return chart, {"chart_cache_unavailable"}
    series, groups, gaps = [], [], set()
    last_kind = role = cache = None
    point_count = 0
    chart_seen = False
    seen_points = set()
    for kind, payload, _ in records(data, start):
        if kind == 0x002F:
            raise ReadError("encrypted_unsupported", "Encrypted embedded chart")
        if kind == 0x1002:
            chart_seen = True
        elif kind == 0x1033:
            groups.append({"kind": last_kind})
            if len(groups) > 64:
                raise ReadError("resource_limit", "Chart nesting limit exceeded")
        elif kind == 0x1034:
            if not groups:
                raise ValueError("Unexpected chart group end")
            group = groups.pop()
            if group.get("link") == 1 and group.get("text"):
                chart["title"] = group["text"]
        elif kind == 0x1003 and chart_seen:
            if len(series) >= 256:
                raise ReadError("resource_limit", "Too many embedded chart series")
            series.append({"index": len(series)})
            role = None
        elif kind == 0x1051 and payload:
            role = payload[0]
        elif kind == 0x100D and groups:
            value = biff_string(payload, 2, short=True)
            if value is None:
                gaps.add("chart_text_unreadable")
            elif groups[-1]["kind"] == 0x1003 and role == 0 and series:
                series[-1]["name"] = value
            elif groups[-1]["kind"] == 0x1025:
                groups[-1]["text"] = value
        elif kind == 0x1027 and groups and len(payload) == 6:
            groups[-1]["link"] = struct.unpack_from("<H", payload)[0]
        elif kind == 0x1065:
            cache = struct.unpack("<H", payload)[0] if len(payload) == 2 else None
            if cache not in (1, 2, 3):
                raise ValueError("Invalid chart cache sequence")
        elif cache and kind in (0x0201, 0x0203, 0x0204, 0x0205):
            if len(payload) < 6:
                raise ValueError("Truncated chart cache point")
            idx, col = struct.unpack_from("<HH", payload)
            key = (cache, col, idx)
            if col >= len(series) or key in seen_points:
                raise ValueError("Ambiguous chart cache point or series")
            seen_points.add(key)
            point_count += 1
            if point_count > 25_000:
                raise ReadError("resource_limit", "Chart cache exceeds 25000 points")
            field = {1: "values", 2: "categories", 3: "bubble_sizes"}[cache]
            value = cell_value(kind, payload)
            point = {"index": idx}
            if value is not None:
                point["value"] = value
            else:
                point["state"] = "blank" if kind == 0x0201 else "unreadable"
                if kind != 0x0201:
                    gaps.add("chart_value_unreadable")
            series[col].setdefault(field, []).append(point)
        last_kind = kind
    if groups:
        raise ValueError("Unclosed chart group")
    if series:
        chart["series"] = series
        if any(any(field in item for field in ("values", "categories", "bubble_sizes")) for item in series):
            chart["source"] = "saved_cache"
    if not series or any("values" not in item or "categories" not in item for item in series):
        gaps.add("chart_cache_unavailable")
    return chart, gaps
