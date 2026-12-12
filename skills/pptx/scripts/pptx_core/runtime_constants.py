"""Static SVG and input field contracts for the PPTX runtime."""

import re


SVG_TAGS = frozenset({
    "svg", "g", "defs", "rect", "circle", "ellipse", "line", "path", "polyline", "polygon",
    "text", "tspan", "a", "image", "use", "symbol", "linearGradient", "radialGradient", "stop",
    "clipPath", "title", "desc", "metadata", "marker",
})

PRESENTATION_ATTRIBUTES = frozenset({
    "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-opacity", "stroke-linecap",
    "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray", "stroke-dashoffset", "opacity",
    "display", "visibility", "clip-path", "clip-rule", "font-family", "font-size", "font-weight", "font-style",
    "font-variant", "font-stretch", "letter-spacing", "word-spacing", "text-anchor", "dominant-baseline",
    "alignment-baseline", "baseline-shift", "text-decoration", "direction", "unicode-bidi", "writing-mode",
    "stop-color", "stop-opacity", "marker-start", "marker-mid", "marker-end",
})

SVG_ATTRIBUTES = PRESENTATION_ATTRIBUTES | frozenset({
    "id", "style", "transform", "x", "y", "width", "height", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "d", "points", "viewBox", "preserveAspectRatio", "version", "href", "offset", "gradientUnits", "gradientTransform",
    "spreadMethod", "fx", "fy", "fr", "clipPathUnits", "markerWidth", "markerHeight", "refX", "refY", "orient",
    "markerUnits", "dx", "dy", "rotate", "textLength", "lengthAdjust", "type",
})

NATIVE_ATTRIBUTES = frozenset({
    "data-pptx-replace-with", "data-pptx-native-authority", "data-pptx-json", "data-pptx-data",
    "data-pptx-bounds", "data-pptx-x", "data-pptx-y", "data-pptx-width", "data-pptx-height",
    "data-pptx-kind", "data-pptx-inline-formula", "data-pptx-role", "data-pptx-page-role",
    "data-pptx-shape-hyperlink",
})

DATA_IMAGE_RE = re.compile(r"data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)\Z", re.IGNORECASE)

LOCAL_URL_RE = re.compile(r"url\(\s*['\"]?#[A-Za-z_][A-Za-z0-9_.:-]*['\"]?\s*\)", re.IGNORECASE)

URL_START_RE = re.compile(r"url\s*\(", re.IGNORECASE)

JSON_FIELDS = frozenset({"schema", "title", "theme", "width", "height", "text_flow", "native_objects", "sanitize_control_chars", "slides"})

SLIDE_FIELDS = frozenset({"svg", "svg_path", "notes"})
