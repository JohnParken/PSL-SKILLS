"""Read paragraph indentation from the PF runs of a legacy StyleTextPropAtom."""
import struct


def indent_levels(text, style):
    """Return nested levels, an empty list for flat/absent formatting, or None for an unreadable run."""
    if style is None or not text:
        return []
    if text.count("\r") > 8192:
        return None
    paragraphs = text.removesuffix("\r").split("\r")
    starts = []
    units = 0
    for paragraph in paragraphs:
        starts.append(units)
        units += len(paragraph.encode("utf-16le")) // 2 + 1
    text_units = units if text.endswith("\r") else units - 1
    boundaries = set(starts)
    offset = covered = 0
    levels = []
    # TextPFRun supplies a 4-byte count, 2-byte indent level, then PFMasks. In this record
    # the four variable margin/tab fields are forbidden. Character-format runs follow the PF array.
    single_words = (1 << 4) | (1 << 6) | (1 << 7) | (0xF << 11) | (1 << 16) | (1 << 21)
    supported = 0xF | single_words | (1 << 5) | (1 << 9) | (7 << 17)
    for _ in range(8192):
        if covered >= text_units:
            break
        if offset + 10 > len(style):
            return None
        count, level, flags = struct.unpack_from("<IHI", style, offset)
        if not count or level > 4 or flags & ~supported:
            return None
        offset += 10 + 2 * (flags & single_words).bit_count()
        offset += 2 * bool(flags & 0xF) + 4 * bool(flags & (1 << 5)) + 2 * bool(flags & (7 << 17))
        if offset > len(style) or (covered and covered not in boundaries):
            return None
        covered += count
        while len(levels) < len(starts) and starts[len(levels)] < covered:
            levels.append(level)
    # Some writers include the implicit final paragraph mark in their final run length.
    if covered not in (text_units, text_units + 1) or len(levels) != len(starts) or len(style) - offset < 8:
        return None
    return levels if any(levels) else []
