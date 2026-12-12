# Adapted from PPT Master 5e8856b (MIT); see assets/licenses/ppt_master.txt.
"""Validate preset frame, filter and adjustment values."""

from __future__ import annotations

import math
import re
from typing import Mapping

from pptx_shapes import (OOXML_COORDINATE_MAX, OOXML_COORDINATE_MIN, SUPPORTED_OPERATORS,
                         get_preset_registry, validate_ooxml_xfrm)
from .emu_units import EMU_PER_PX

_INTEGER_RE = re.compile(r"[+-]?\d+")


def _validate_frame(
    frame: tuple[float, float, float, float],
    object_kind: str,
) -> tuple[float, float, float, float]:
    if len(frame) != 4:
        raise ValueError("frame must contain x, y, width, and height")
    values = tuple(float(value) for value in frame)
    if not all(math.isfinite(value) for value in values):
        raise ValueError("frame values must be finite")
    width, height = values[2], values[3]
    if object_kind == "connector":
        if width < 0 or height < 0 or (width == 0 and height == 0):
            raise ValueError(
                "connector frame dimensions must be non-negative and not both zero"
            )
    elif width <= 0 or height <= 0:
        raise ValueError("shape frame width and height must be positive")
    validate_ooxml_xfrm(
        round(values[0] * EMU_PER_PX),
        round(values[1] * EMU_PER_PX),
        round(width * EMU_PER_PX),
        round(height * EMU_PER_PX),
    )
    return values


def _parse_frame(
    raw: str | None,
    object_kind: str,
) -> tuple[float, float, float, float]:
    if raw is None:
        raise ValueError("authored preset requires data-pptx-frame")
    parts = re.split(r"[\s,]+", raw.strip())
    if len(parts) != 4:
        raise ValueError("data-pptx-frame must contain four numbers")
    return _validate_frame(tuple(float(part) for part in parts), object_kind)


def _validate_filter_reference(
    raw_filter: str | None,
    object_kind: str,
) -> str | None:
    """Validate one canonical authored-preset effect reference."""
    if raw_filter is None:
        return None
    if object_kind != "shape":
        raise ValueError("Authored preset filters are supported only for shapes")
    if re.fullmatch(r"url\(#[A-Za-z_][A-Za-z0-9_.:-]*\)", raw_filter) is None:
        raise ValueError(
            'Authored preset filter must use exact local filter="url(#id)" syntax'
        )
    return raw_filter


def _normalize_adjustments(
    adjustments: Mapping[str, str | int | float],
) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for name, value in adjustments.items():
        if isinstance(value, bool):
            raise ValueError(f"Adjustment {name!r} must not be boolean")
        if isinstance(value, int):
            formula = f"val {value}"
        elif isinstance(value, float):
            if not math.isfinite(value) or not value.is_integer():
                raise ValueError(
                    f"Numeric adjustment {name!r} must be a finite integer"
                )
            formula = f"val {int(value)}"
        else:
            formula = str(value).strip()
            if len(formula.split()) == 1:
                formula = f"val {formula}"
        normalized[str(name)] = formula
    return normalized


def _validate_adjustments(
    preset: str,
    adjustments: Mapping[str, str | int | float],
) -> None:
    registry = get_preset_registry()
    if preset not in registry:
        raise ValueError(f"Unknown DrawingML preset shape: {preset!r}")
    for name, formula in adjustments.items():
        if not isinstance(formula, str) or not formula.strip():
            raise ValueError(f"Adjustment {name!r} requires a formula")
        parts = formula.split()
        if parts[0] not in SUPPORTED_OPERATORS:
            raise ValueError(
                f"Adjustment {name!r} must use a DrawingML formula operator"
            )
        if parts[0] == "val" and len(parts) == 2:
            try:
                float(parts[1])
            except ValueError:
                pass
            else:
                if _INTEGER_RE.fullmatch(parts[1]) is None:
                    raise ValueError(
                        f"Adjustment {name!r} val operand must be an integer "
                        "coordinate"
                    )
    if not adjustments:
        return
    evaluated = registry.evaluate(
        preset,
        100000,
        100000,
        adjustments=adjustments,
    )
    for name, value in evaluated.adjustments.items():
        if name not in adjustments:
            continue
        if not OOXML_COORDINATE_MIN <= value <= OOXML_COORDINATE_MAX:
            raise ValueError(
                f"Adjustment {name!r} evaluates outside OOXML coordinate range"
            )
