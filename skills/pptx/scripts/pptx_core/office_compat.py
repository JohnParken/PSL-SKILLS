"""Recognize narrow read-only Office exceptions without interpreting metadata."""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

from .images import MAX_IMAGE_BYTES, ImageValidationError, inspect_image


OFFICE_PASSIVE_MEDIA_TYPES = frozenset({
    "image/svg+xml", "image/gif", "image/webp", "image/bmp", "image/tiff",
    "image/x-emf", "image/x-wmf", "image/emf", "image/wmf", "application/x-emf", "application/x-wmf",
})
OFFICE_EMBEDDED_FONT_TYPES = frozenset({
    "application/x-fontdata", "application/vnd.openxmlformats-officedocument.obfuscatedFont",
    "application/x-font-ttf", "font/ttf", "font/otf", "application/font-sfnt", "application/vnd.ms-fontobject",
})
OFFICE_PASSIVE_ACTIONS = frozenset({
    "ppaction://hlinksldjump", "ppaction://hlinkshowjump", "ppaction://hlinkpres",
})
OFFICE_AV_MEDIA_TYPES = frozenset({
    "application/vnd.openxmlformats-officedocument.presentationml.media",
})
EXTERNAL_MEDIA_REL_TYPES = frozenset({"image", "audio", "video", "media"})
ISOLATABLE_XML_PREFIXES = (
    "ppt/slides/", "ppt/notesSlides/", "ppt/charts/", "ppt/diagrams/", "docProps/",
)
CORE_REF_TAGS = frozenset({
    "{http://schemas.openxmlformats.org/presentationml/2006/main}sldId",
    "{http://schemas.openxmlformats.org/presentationml/2006/main}sldMasterId",
    "{http://schemas.openxmlformats.org/presentationml/2006/main}notesMasterId",
})
COMPAT_HINT = "(inspect may opt in with --allow-office-compat)"

PADDING_LIMIT = 1024
THUMBNAIL_ZERO_PADDING_LIMIT = 32 * 1024
PRINTER = "printer_settings_skipped"
THUMBNAIL = "thumbnail_jpeg_padding_skipped"
CUSTOM_XML = "custom_xml_pi_skipped"
PRINTER_PATH = re.compile(r"ppt/printerSettings/printerSettings[1-9][0-9]*\.bin\Z")
CUSTOM_XML_PATH = re.compile(r"customXml/item[1-9][0-9]*\.xml\Z")
PROCESSING_INSTRUCTION = re.compile(r"<\?(?!xml(?:\s|\?>))", re.IGNORECASE)
PI_RESERVED_PREFIX = "xml"


def is_passive_av_media(name: str, content_type: str) -> bool:
    """Recognize passive audio/video payloads under ppt/media/."""
    return name.startswith("ppt/media/") and (
        content_type.startswith(("audio/", "video/")) or content_type in OFFICE_AV_MEDIA_TYPES
    )


def is_external_media_rel(kind: str) -> bool:
    """Recognize external image/audio/video/media relationships."""
    return kind.rsplit("/", 1)[-1] in EXTERNAL_MEDIA_REL_TYPES


def is_isolatable_xml_part(name: str) -> bool:
    """Only individual slides and non-core auxiliary XML parts may isolate ET.ParseError."""
    return (
        not name.endswith(".rels")
        and any(name.startswith(prefix) for prefix in ISOLATABLE_XML_PREFIXES)
    )


def record_compat_diag(diagnostics: list | None, entry: dict) -> None:
    """Append a deduplicated compatibility diagnostic entry."""
    if diagnostics is not None and entry not in diagnostics:
        diagnostics.append(entry)


def _local_attachment_target(target: str) -> bool:
    """Recognize local attachments eligible for omission, never resolution."""
    if re.match(r"file:///[A-Za-z]:\\", target, re.IGNORECASE):
        target = target.replace("\\", "/")
    if not target.isprintable() or any(c.isspace() or c in "\\?#" for c in target):
        return False
    try:
        uri = urlsplit(target)
        path = unquote(uri.path, errors="strict")
    except ValueError:
        return False
    if uri.netloc or not path.isprintable() or any(c in "\\%?#" for c in path):
        return False
    if uri.scheme == "file" and target.lower().startswith("file:///"):
        path = re.sub(r"^/(?:[A-Za-z]:/)?", "", path, count=1)
    elif uri.scheme or path.startswith("/"):
        return False
    return ":" not in path and all(segment not in ("", ".", "..") for segment in path.split("/"))


def passive_office_hyperlink(target, owner, diagnostics, metadata_counts):
    """Return the retained target, an empty marker for omission, or None."""
    if _local_attachment_target(target):
        if metadata_counts is not None:
            metadata_counts[("presentation", "local_hyperlink_target_omitted")] += 1
        return ""
    if target.split("?", 1)[0].casefold() in OFFICE_PASSIVE_ACTIONS:
        if diagnostics is not None:
            diagnostics.append({"code": "office_action_link_skipped", "owner": owner, "target": target})
        return target
    return None


def metadata_role(name: str, content_type: str, *, workbook: bool) -> str | None:
    """Match actual role candidates by path AND declared content type."""
    if name == "docProps/thumbnail.jpeg" and content_type == "image/jpeg":
        return THUMBNAIL
    if not workbook and PRINTER_PATH.fullmatch(name) and content_type == (
        "application/vnd.openxmlformats-officedocument.presentationml.printerSettings"
    ):
        return PRINTER
    if not workbook and CUSTOM_XML_PATH.fullmatch(name) and content_type in ("application/xml", "text/xml"):
        return CUSTOM_XML
    return None


def allowed_metadata_target(role: str, kind: str, owner: str, relationship_base: str) -> bool:
    """An exceptional metadata part may not be a slide image or body part."""
    if role == THUMBNAIL:
        return not owner and kind == "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"
    if role == PRINTER:
        return kind == relationship_base + "printerSettings"
    return kind == relationship_base + "customXml"


def jpeg_thumbnail_has_bounded_padding(payload: bytes) -> bool:
    """Allow legacy short padding or up to 32 KiB of zeros after a valid JPEG."""
    if len(payload) > MAX_IMAGE_BYTES:
        return False
    marker = payload.rfind(
        b"\xff\xd9", max(0, len(payload) - THUMBNAIL_ZERO_PADDING_LIMIT - 2), len(payload) - 1,
    )
    if marker < 0:
        return False
    end = marker + 2
    padding_size = len(payload) - end
    if not 1 <= padding_size <= THUMBNAIL_ZERO_PADDING_LIMIT:
        return False
    if padding_size > PADDING_LIMIT and any(payload[end:]):
        return False
    try:
        inspect_image(payload[:end], "jpg")
    except ImageValidationError:
        return False
    return True


def png_trailing_zero_padding(payload: bytes) -> int | None:
    """Return bounded trailing zero-byte count after a valid PNG IEND, or None."""
    offset = 8
    while offset + 12 <= len(payload):
        size = int.from_bytes(payload[offset:offset + 4], 'big')
        end = offset + 12 + size
        if end > len(payload):
            return None
        if payload[offset + 4:offset + 8] == b'IEND':
            tail = payload[end:]
            if not tail or len(tail) > PADDING_LIMIT or any(tail):
                return None
            try:
                inspect_image(payload[:end], 'png')
            except ImageValidationError:
                return None
            return len(tail)
        offset = end
    return None
