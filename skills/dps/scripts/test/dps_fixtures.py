"""Independent, synthetic records for regression, including a two-save presentation."""
from io import BytesIO
import struct
from xml.sax.saxutils import escape
import zipfile


FREE = 0xFFFFFFFF
END = 0xFFFFFFFE


def compound(streams):
    """Small v3 CFB fixture with a regular FAT, directory and mini streams."""
    sector = 512
    sectors = [bytes(sector)]
    fat = [0xFFFFFFFD] + [FREE] * 127
    mini, mini_fat, starts = bytearray(), [FREE] * 128, {}

    def allocate(data):
        start = len(sectors)
        for pos in range(0, len(data), sector):
            idx = len(sectors)
            sectors.append(data[pos:pos+sector].ljust(sector, b"\0"))
            fat[idx] = END if pos + sector >= len(data) else idx + 1
        return start if data else END

    for name, value in streams.items():
        if 0 < len(value) < 4096:
            start = len(mini) // 64
            count = (len(value) + 63) // 64
            for idx in range(start, start+count):
                mini_fat[idx] = END if idx == start+count-1 else idx+1
            starts[name] = start
            mini.extend(value.ljust(64 * count, b"\0"))
        else:
            starts[name] = allocate(value)
    minifat_sector = allocate(struct.pack("<128I", *mini_fat)) if mini else END
    mini_sector = allocate(mini)

    def entry(name, kind, start, size, right=FREE, child=FREE):
        buf = bytearray(128)
        label = (name + "\0").encode("utf-16le")
        buf[:len(label)] = label
        struct.pack_into("<HBB3I", buf, 64, len(label), kind, 1, FREE, right, child)
        struct.pack_into("<IQ", buf, 116, start, size)
        return buf

    directory = entry("Root Entry", 5, mini_sector, len(mini), child=1 if streams else FREE)
    for n, (name, value) in enumerate(streams.items(), 1):
        directory.extend(entry(name, 2, starts[name], len(value), n+1 if n < len(streams) else FREE))
    dir_sector = allocate(directory)
    header = bytearray(sector)
    header[:8] = bytes.fromhex("d0cf11e0a1b11ae1")
    struct.pack_into("<5H", header, 24, 62, 3, 0xFFFE, 9, 6)
    struct.pack_into("<9I", header, 40, 0, 1, dir_sector, 0, 4096, minifat_sector, int(bool(mini)), END, 0)
    struct.pack_into("<109I", header, 76, 0, *([FREE]*108))
    sectors[0] = struct.pack("<128I", *fat)
    return bytes(header) + b"".join(sectors)


def rec(kind, data=b"", version=0, instance=0):
    """Pack one synthetic MS-PPT record with the requested header fields."""
    return struct.pack("<HHI", version | (instance << 4), kind, len(data)) + data


def container(kind, *children, instance=0):
    """Pack a container record from its encoded child records."""
    return rec(kind, b"".join(children), 15, instance)


def presentation_streams(real_quirks=False, visual_shapes=0):
    """Build CurrentUser and PowerPoint Document streams for reader tests."""
    body = bytearray()

    def put(item):
        pos = len(body)
        body.extend(item)
        return pos

    def doc(entries):
        listing = []
        for pid, page_id, title in entries:
            listing.append(rec(1011, struct.pack("<5I", pid, 4, 1, page_id, 0)))
            listing.append(rec(3999, struct.pack("<I", 0)))
            listing.append(rec(4000, title.encode("utf-16le")))
        return container(1000, rec(1001, bytes(40), version=1), container(4080, *listing), rec(1002))

    def page():
        shape = container(0xF004, rec(0xF00A, struct.pack("<II", 0x402, 0xA00), version=2, instance=202),
                          rec(0xF011, rec(3011, struct.pack("<IBBH", 0, 13, 0, 0))),
                          rec(0xF00D, rec(3998, struct.pack("<I", 0))))
        patriarch = container(0xF004, rec(0xF009, bytes(16), version=1),
                              rec(0xF00A, struct.pack("<II", 0x400, 5), version=2))
        extras = []
        if real_quirks:
            background = container(0xF004, rec(0xF00A, struct.pack("<II", 0x402, 0xC00), version=2, instance=1),
                                   rec(0xF00B, bytes(6), version=3, instance=1))
            extras = [rec(0xF118, bytes(8)), background]
        visuals = [container(0xF004, rec(0xF00A, struct.pack("<II", 0x500 + index, 0xA00),
                                         version=2, instance=1)) for index in range(visual_shapes)]
        drawing = container(1036, container(0xF002, rec(0xF008, struct.pack("<II", 2, 0x402), instance=1),
                                            container(0xF003, patriarch, shape, *visuals), *extras))
        tail = [rec(0x0422, struct.pack("<II", 1, 1))] if real_quirks else []
        return container(1006, rec(1007, bytes(24), version=2), drawing, *tail)

    def edit(previous, first, offsets):
        directory = put(rec(6002, struct.pack("<I", (len(offsets) << 20) | first)
                            + struct.pack("<" + "I" * len(offsets), *offsets)))
        return put(rec(4085, struct.pack("<IIIIIIHH", 0, 0x03000000, previous, directory, 1, 5, 1, 0)))

    old_doc = put(doc([(2, 256, "已删除旧页"), (3, 257, "旧标题")]))
    old_page, kept = put(page()), put(page())
    old_edit = edit(0, 1, [old_doc, old_page, kept])
    latest_doc = put(doc([(4, 258, "首先显示"), (3, 257, "保留的中文标题")]))
    new_page = put(page())
    directory = put(rec(6002, struct.pack("<4I", 1 << 20 | 1, latest_doc, 1 << 20 | 4, new_page)))
    latest = put(rec(4085, struct.pack("<IIIIIIHH", 257, 0x03000000, old_edit, directory, 1, 5, 1, 0)))
    current = rec(4086, struct.pack("<IIIHHBBHI", 20, 0xE391C05F, latest, 0, 0x03F4, 3, 0, 0, 8))
    return {"Current User": current, "PowerPoint Document": bytes(body)}


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
P_TYPE = "application/vnd.openxmlformats-officedocument.presentationml."


def rels(*items):
    """Encode synthetic OPC relationships with the package namespace."""
    return (f'<Relationships xmlns="{PKG}">' + "".join(
        f'<Relationship Id="{rid}" Type="{R}/{kind}" Target="{target}" {mode}/>'
        for rid, kind, target, mode in items) + '</Relationships>')


def xml_parts(text="中文内容"):
    """Build minimal PresentationML parts containing one slide and text."""
    def slide(value):
        return (f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree><p:sp><p:nvSpPr>'
                '<p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr>'
                '</p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>'
                + escape(value) + '</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
    overrides = [("deck/main.xml", "presentation.main"), ("slides/back.xml", "slide"), ("slides/front.xml", "slide")]
    return {
        "[Content_Types].xml": f'<Types xmlns="{CT}">' + "".join(
            f'<Override PartName="/{p}" ContentType="{P_TYPE}{typ}+xml"/>' for p, typ in overrides) + "</Types>",
        "_rels/.rels": rels(("rMain", "officeDocument", "deck/main.xml", "")),
        "deck/main.xml": (f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>'
                          '<p:sldId id="259" r:id="b"/><p:sldId id="256" r:id="a"/>'
                          '</p:sldIdLst></p:presentation>'),
        "deck/_rels/main.xml.rels": rels(("a", "slide", "../slides/back.xml", ""), ("b", "slide", "../slides/front.xml", "")),
        "slides/back.xml": slide("末页"),
        "slides/front.xml": slide(text),
        "slides/orphan.xml": slide("已删除旧页"),
    }


def packed(parts):
    """Write named PresentationML parts to an in-memory ZIP package."""
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for key, value in parts.items():
            archive.writestr(key, value)
    return buf.getvalue()
