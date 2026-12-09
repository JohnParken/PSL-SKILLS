"""Declarative business diagrams built from editable SVG geometry and text."""

from __future__ import annotations

import math

from .slide_composer import _bounded_card_text, _fmt, _render_bullets, _str_field, _str_list
from .slide_icons import draw_icon, icon_name


def _object(value, label, allowed):
    if not isinstance(value, dict) or value.keys() - allowed:
        raise ValueError(f"{label} must be an object with fields: {', '.join(sorted(allowed))}")
    return value


def _list(value, label, low, high):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise ValueError(f"{label} must contain {low} to {high} items")
    return value


def _blend(base, accent, amount):
    channels = (
        round(int(base[i:i + 2], 16) * (1 - amount) + int(accent[i:i + 2], 16) * amount)
        for i in (1, 3, 5)
    )
    return "#" + "".join(f"{value:02X}" for value in channels)


def _gradient(out, name, start, end):
    out.append(f'<defs><linearGradient id="{name}" x1="0%" y1="0%" x2="100%" y2="0%">'
               f'<stop offset="0%" stop-color="{start}"/><stop offset="100%" stop-color="{end}"/>'
               '</linearGradient></defs>')
    return f"url(#{name})"


def _polygon(out, points, fill):
    coords = " ".join(f"{_fmt(x)},{_fmt(y)}" for x, y in points)
    out.append(f'<polygon points="{coords}" fill="{fill}"/>')


def decorate(out, sx, sy, palette, background, bottom, *, closing=False):
    """Keep bookend decoration clear of the footer and behind text."""
    accent = palette["accent"]
    depth_scale = min(sy, bottom / 565)
    for index, (x, inset, depth) in enumerate(((1110, 350, 565), (1200, 220, 450), (1264, 136, 308))):
        start = _blend(background, accent, 0.02 + index * 0.03)
        end = _blend(background, accent, (0.14 if closing else 0.10) + index * 0.035)
        fill = _gradient(out, f"bookend{index}", start, end)
        _polygon(out, [(x * sx, 0), (1280 * sx, 0), (1280 * sx, depth * depth_scale),
                       ((x - inset) * sx, depth * depth_scale)], fill)


class _Diagram:
    def __init__(self, out, palette, sx, sy, top, bottom, slide_index, validator, warnings):
        self.out = out
        self.p = palette
        self.sx = sx
        self.top = top
        self.height = max(0, bottom - top)
        self.sy = min(sy, self.height / 300)
        self.scale = min(sx, self.sy)
        self.index = slide_index
        self.validator = validator
        self.warnings = warnings

    def label(self, field):
        return f"Slide {self.index} {field}"

    def field(self, obj, key, prefix="", *, required=True, maximum=1000):
        field = prefix + "." + key if prefix else key
        value = _str_field(obj.get(key), self.label(field), self.validator, maximum=maximum, required=required)
        if required and not value.strip():
            raise ValueError(f"{self.label(field)} must not be blank")
        return value

    def entries(self, slide, key, low, high, fields):
        for index, raw in enumerate(_list(slide.get(key), self.label(key), low, high), 1):
            prefix = f"{key}[{index}]"
            yield prefix, _object(raw, self.label(prefix), fields)

    def rect(self, x, y, w, h, fill, *, border=False, radius=10):
        stroke = f' stroke="{self.p["border"]}" stroke-width="{_fmt(self.scale)}"' if border else ""
        self.out.append(f'<rect x="{_fmt(x * self.sx)}" y="{_fmt(y)}" width="{_fmt(w * self.sx)}" '
                        f'height="{_fmt(h)}" rx="{_fmt(radius * self.scale)}" fill="{fill}"{stroke}/>')

    def poly(self, points, fill):
        _polygon(self.out, [(x * self.sx, y) for x, y in points], fill)

    def line(self, x1, y1, x2, y2, color):
        self.out.append(f'<line x1="{_fmt(x1 * self.sx)}" y1="{_fmt(y1)}" x2="{_fmt(x2 * self.sx)}" '
                        f'y2="{_fmt(y2)}" stroke="{color}" stroke-width="{_fmt(2 * self.scale)}"/>')

    def text(self, x, y, w, bottom, text, field, *, size=18, color="text", weight="normal", lines=3):
        return _bounded_card_text(self.out, x * self.sx, y, w * self.sx, bottom, text,
                                  size=size * self.scale, fill=self.p[color], spacing=1.25,
                                  maximum=lines, field=field, warnings_out=self.warnings,
                                  slide_index=self.index, weight=weight)

    def body(self, cap):
        height = min(self.height, cap * self.sy)
        return self.top + (self.height - height) / 2, height

    def process(self, slide):
        steps = list(self.entries(slide, "steps", 2, 5, {"step", "title", "detail", "icon"}))
        y, h = self.body(328)
        sy = self.sy
        gap = 14
        width = (1152 - gap * (len(steps) - 1)) / len(steps)
        head = min(118 * sy, h * 0.54)
        for index, (key, item) in enumerate(steps):
            title = self.field(item, "title", key, maximum=256)
            step = self.field(item, "step", key, required=False, maximum=32) or f"{index + 1:02d}"
            detail = self.field(item, "detail", key, required=False)
            x = 64 + index * (width + gap)
            tail = y + head
            end = x + width
            point = end + (8 if index + 1 < len(steps) else 0)
            self.poly([(x, y), (end - 14, y), (point, y + head / 2),
                       (end - 14, tail), (x, tail)], self.p["primary"])
            self.rect(x + 14, y + 10 * sy, 65, 26 * sy, self.p["band"])
            self.text(x + 21, y + 28 * sy, 51, y + 36 * sy, step, key + ".step",
                      size=13, color="primary", weight="bold", lines=1)
            if "icon" in item:
                icon = icon_name(item["icon"], self.label(key + ".icon"))
                draw_icon(self.out, icon, (end - 52) * self.sx, y + 10 * sy,
                          24 * self.scale, self.p["header_text"])
            self.text(x + 15, y + 58 * sy, width - 40, tail - 10 * sy, title, key + ".title",
                      size=20, color="header_text", weight="bold", lines=2)
            self.rect(x, tail + 10 * sy, width, max(0, h - head - 10 * sy), self.p["card"], border=True)
            self.text(x + 15, tail + 35 * sy, width - 30, y + h - 12 * sy, detail, key + ".detail",
                      size=16, color="muted", lines=7)

    def layers(self, slide):
        layers = list(self.entries(slide, "layers", 2, 4, {"name", "items", "note"}))
        top, h = self.body(436)
        sy = self.sy
        gap = 16 * sy
        row = (h - gap * (len(layers) - 1)) / len(layers)
        fill = _gradient(self.out, "layerBand", self.p["band"], _blend(self.p["band"], self.p["accent"], 0.18))
        for index, (key, item) in enumerate(layers):
            name = self.field(item, "name", key, maximum=256)
            note = self.field(item, "note", key, required=False)
            items = _list(item.get("items"), self.label(key + ".items"), 1, 6)
            y = top + index * (row + gap)
            self.rect(64, y, 1152, row, fill)
            self.rect(64, y, 188, row, self.p["primary"])
            self.text(80, y + 26 * sy, 156, y + row - 8 * sy, name, key + ".name",
                      size=18, color="header_text", weight="bold", lines=3)
            cards_h = row - (38 if note else 16) * sy
            width = (932 - 10 * (len(items) - 1)) / len(items)
            for j, raw in enumerate(items, 1):
                field = f"{key}.items[{j}]"
                text = self.validator(raw, self.label(field), 4000)
                if not text.strip():
                    raise ValueError(f"{self.label(field)} must not be blank")
                x = 268 + (j - 1) * (width + 10)
                self.rect(x, y + 8 * sy, width, max(0, cards_h), self.p["card"], border=True)
                self.text(x + 10, y + 28 * sy, width - 20, y + cards_h + 3 * sy, text, field, size=15)
            self.text(270, y + row - 10 * sy, 926, y + row - 4 * sy, note, key + ".note",
                      size=13, color="muted", lines=1)
            if index + 1 < len(layers):
                tip = y + row + gap
                self.poly([(634, tip - gap), (646, tip - gap), (646, tip - 8 * sy),
                           (652, tip - 8 * sy), (640, tip), (628, tip - 8 * sy), (634, tip - 8 * sy)],
                          self.p["accent"])

    def quadrant(self, slide):
        cells = list(self.entries(slide, "quadrants", 4, 4, {"title", "detail"}))
        x_axis = self.field(slide, "x_axis", maximum=256)
        y_axis = self.field(slide, "y_axis", maximum=256)
        top, h = self.body(450)
        sy = self.sy
        row = max(0, (h - 106 * sy) / 2)
        middle = top + 47 * sy + row
        axis_bottom = top + h - 38 * sy
        self.line(82, middle, 1202, middle, self.p["accent"])
        self.poly([(1216, middle), (1202, middle - 7 * sy), (1202, middle + 7 * sy)], self.p["accent"])
        self.line(640, top + 34 * sy, 640, axis_bottom, self.p["accent"])
        self.poly([(640, top + 23 * sy), (632, top + 35 * sy), (648, top + 35 * sy)], self.p["accent"])
        self.text(658, top + 17 * sy, 530, top + 38 * sy, y_axis, "y_axis", size=16, color="primary", lines=1)
        self.text(654, top + h - 12 * sy, 546, top + h, x_axis, "x_axis", size=16, color="primary", lines=1)
        for index, (key, item) in enumerate(cells):
            title = self.field(item, "title", key, maximum=256)
            detail = self.field(item, "detail", key, required=False)
            x = (90, 657)[index % 2]
            y = top + 36 * sy if index < 2 else middle + 11 * sy
            fill = _blend(self.p["card"], self.p["accent"], (0.08, 0.23, 0.03, 0.15)[index])
            self.rect(x, y, 533, row, fill, border=True)
            next_y = self.text(x + 22, y + 34 * sy, 489, y + row - 12 * sy, title, key + ".title",
                               size=20, color="primary", weight="bold", lines=2)
            self.text(x + 22, next_y + 5 * sy, 489, y + row - 12 * sy, detail, key + ".detail",
                      size=16, color="muted", lines=5)

    def funnel(self, slide):
        stages = list(self.entries(slide, "stages", 3, 5, {"label", "value", "detail"}))
        top, h = self.body(432)
        sy = self.sy
        gap = 8 * sy
        row = (h - gap * (len(stages) - 1)) / len(stages)
        for index, (key, item) in enumerate(stages):
            label = self.field(item, "label", key, maximum=256)
            detail = self.field(item, "detail", key, required=False)
            value = item.get("value", "")
            if isinstance(value, (float, int)) and not isinstance(value, bool):
                if isinstance(value, int) or math.isfinite(value):
                    value = str(value)
            value = self.field({"value": value}, "value", key, maximum=128) if "value" in item else ""
            y = top + index * (row + gap)
            upper = 268 - index * 36
            lower = upper - 30
            center = 446
            color = _blend(self.p["primary"], self.p["accent"], index * 0.09)
            fill = _gradient(self.out, f"funnel{index}", color, _blend(color, self.p["cover_bg"], 0.11))
            self.poly([(center - upper, y), (center + upper, y), (center + lower, y + row),
                       (center - lower, y + row)], fill)
            mid = y + row / 2
            self.line(center + (upper + lower) / 2, mid, 760, mid, self.p["accent"])
            self.rect(760, y, 456, row, self.p["card"], border=True)
            next_y = self.text(778, y + 25 * sy, 420, y + row - 7 * sy, label, key + ".label",
                               size=17, color="primary", weight="bold", lines=2)
            self.text(778, next_y + 3 * sy, 420, y + row - 8 * sy, detail, key + ".detail", size=15, lines=3)
            self.text(center - lower + 12, mid + 6 * sy, 2 * lower - 24, y + row - 7 * sy,
                      value, key + ".value", size=18, color="header_text", weight="bold", lines=1)

    def comparison(self, slide):
        highlight = slide.get("highlight")
        if "highlight" in slide and highlight not in ("left", "right"):
            raise ValueError(f"{self.label('highlight')} must be 'left' or 'right'")
        y, h = self.body(406)
        sy = self.sy
        for key, x in (("left", 64), ("right", 677)):
            item = _object(slide.get(key), self.label(key), {"heading", "bullets"})
            heading = self.field(item, "heading", key, maximum=256)
            bullets = _str_list(_list(item.get("bullets"), self.label(key + ".bullets"), 1, 12),
                                self.label(key + ".bullets"), self.validator, max_items=12)
            fill = _blend(self.p["card"], self.p["accent"], 0.12) if highlight == key else self.p["card"]
            self.rect(x, y, 539, h, fill, border=True)
            self.rect(x, y, 539, 7 * sy, self.p["primary"] if highlight == key else self.p["accent"])
            next_y = self.text(x + 26, y + 50 * sy, 487, y + h - 18 * sy, heading, key + ".heading",
                               size=24, color="primary", weight="bold", lines=2)
            _render_bullets(self.out, bullets, (x + 26) * self.sx, next_y + 20 * sy, 487 * self.sx,
                            y + h - 18 * sy, base_size=19 * self.scale, palette=self.p,
                            scale_min=self.scale, warnings_out=self.warnings,
                            slide_index=self.index, field=key + ".bullets")
        middle = y + h / 2
        self.line(603, middle, 677, middle, self.p["accent"])
        self.rect(615, middle - 25 * sy, 50, 50 * sy, self.p["primary"], radius=18)
        self.poly([(625, middle), (634, middle - 7 * sy), (634, middle - 2 * sy),
                   (646, middle - 2 * sy), (646, middle - 7 * sy), (655, middle),
                   (646, middle + 7 * sy), (646, middle + 2 * sy), (634, middle + 2 * sy),
                   (634, middle + 7 * sy)], self.p["header_text"])


def draw_diagram(layout, slide, out, palette, sx, sy, top, bottom, slide_index, validator, warnings):
    diagram = _Diagram(out, palette, sx, sy, top, bottom, slide_index, validator, warnings)
    getattr(diagram, layout)(slide)
