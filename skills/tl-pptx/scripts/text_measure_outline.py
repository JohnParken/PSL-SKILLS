# Adapted from PPT Master 7e0df67 (MIT); see references/ for licensing.
"""Outline and typography helpers for text measurement."""

from __future__ import annotations

import argparse
import math
import re
import unicodedata
from functools import partial
from pathlib import Path

from project_specs import parse_markdown_artifact, parse_spec_lock
from svg_to_pptx.drawingml.utils import split_project_text_clusters


_CORE_CALIBRATION_ROLES = ('body', 'title', 'subtitle', 'annotation')


_SCRIPT_RATE_LABELS = {
    'THAI': 'Thai', 'LAO': 'Lao', 'KHMER': 'Khmer', 'MYANMAR': 'Myanmar',
    'TIBETAN': 'Tibetan', 'DEVANAGARI': 'Devanagari', 'BENGALI': 'Bengali',
    'GURMUKHI': 'Gurmukhi', 'GUJARATI': 'Gujarati', 'TAMIL': 'Tamil',
    'TELUGU': 'Telugu', 'KANNADA': 'Kannada', 'MALAYALAM': 'Malayalam',
    'SINHALA': 'Sinhala', 'ARABIC': 'Arabic', 'HEBREW': 'Hebrew',
    'CYRILLIC': 'Cyrillic', 'GREEK': 'Greek', 'ARMENIAN': 'Armenian',
    'GEORGIAN': 'Georgian', 'ETHIOPIC': 'Ethiopic',
}


_SCRIPT_SAMPLE_MIN_CLUSTERS = 12


_SCRIPT_SAMPLE_MAX_CLUSTERS = 40


def _cluster_script(cluster: str) -> str | None:
    """Return the rate label of a grapheme cluster's base letter, if any."""
    for ch in cluster:
        if unicodedata.category(ch)[0] not in {'L', 'N'}:
            continue
        prefix = unicodedata.name(ch, '').split(' ', 1)[0]
        return _SCRIPT_RATE_LABELS.get(prefix)
    return None


def _script_rate_samples(texts: list[str]) -> dict[str, str]:
    """Collect one measurement sample per script used by the planned text."""
    clusters_by_script: dict[str, list[str]] = {}
    for text in texts:
        for cluster in split_project_text_clusters(text):
            label = _cluster_script(cluster)
            if label is not None:
                clusters_by_script.setdefault(label, []).append(cluster)
    return {
        label: ''.join(clusters[:_SCRIPT_SAMPLE_MAX_CLUSTERS])
        for label, clusters in clusters_by_script.items()
        if len(clusters) >= _SCRIPT_SAMPLE_MIN_CLUSTERS
    }


_SLIDE_HEADING_RE = re.compile(
    r'^#{3,6}[ \t]+Slide[ \t]+([0-9]+|NN)\b.*$',
    flags=re.IGNORECASE | re.MULTILINE,
)


_OUTLINE_FIELD_RE = re.compile(
    r'^(?P<indent>[ \t]*)-[ \t]+(?:\*\*)?'
    r'(?P<label>Title|Core message|Content)(?:\*\*)?[ \t]*:[ \t]*(?P<value>.*)$',
    flags=re.IGNORECASE,
)


_OUTLINE_DATA_LINE_RE = re.compile(
    r'^(?P<indent>[ \t]*)-[ \t]+(?:\*\*)?[^:\n*]+?(?:\*\*)?[ \t]*:',
)


def _bounded_float(value: str, *, minimum: float | None = None, strict: bool = False) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise argparse.ArgumentTypeError('must be a finite number')
    if minimum is not None and (number < minimum or strict and number == minimum):
        relation = 'greater than' if strict else 'at least'
        raise argparse.ArgumentTypeError(f'must be {relation} {minimum:g}')
    return number


_positive_float = partial(_bounded_float, minimum=0.0, strict=True)


_nonnegative_float = partial(_bounded_float, minimum=0.0)


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError('must be at least 1')
    return number


def _format_number(value: float) -> str:
    rounded = round(value, 2)
    return '0' if rounded == 0 else f'{rounded:.2f}'.rstrip('0').rstrip('.')


def _role_argument(value: str) -> tuple[str, str, float, str]:
    weight = 'normal'
    parts = value.rsplit(':', 1)
    if len(parts) == 2 and parts[1].strip().casefold() in _ROLE_WEIGHTS:
        value, weight = parts[0], parts[1].strip().casefold()
    try:
        name_and_family, raw_size = value.rsplit(':', 1)
        name, family = name_and_family.split(':', 1)
    except ValueError as exc:
        raise argparse.ArgumentTypeError('expected NAME:FAMILY:SIZE[:bold]') from exc
    name, family = name.strip().casefold(), family.strip()
    if not name or not family:
        raise argparse.ArgumentTypeError('expected non-empty NAME and FAMILY')
    try:
        size = _positive_float(raw_size)
    except (argparse.ArgumentTypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError('SIZE must be a positive finite number') from exc
    return name, family, size, weight


_ROLE_WEIGHTS = frozenset({'normal', 'bold'})


def _ordered_roles(roles: dict[str, tuple[str, float]]) -> list[tuple[str, str, float]]:
    names = [name for name in _CORE_CALIBRATION_ROLES if name in roles]
    names.extend(sorted(set(roles) - set(names)))
    return [(name, *roles[name]) for name in names]


def _roles_from_spec_lock(
    lock_path: Path,
    fallbacks: dict[str, str] | None = None,
    weights: dict[str, str] | None = None,
) -> dict[str, tuple[str, float]]:
    lock = parse_spec_lock(lock_path, report_duplicate_fields=True)
    typography = next(
        (
            fields
            for heading, fields in lock.items()
            if heading.strip().casefold() == 'typography'
        ),
        {},
    )
    rows = {
        str(key).strip().casefold(): str(value).strip()
        for key, value in typography.items()
    }
    roles: dict[str, tuple[str, float]] = {}
    for role, raw_size in rows.items():
        if role == 'font_family' or role.endswith('_family'):
            continue
        try:
            size = _positive_float(raw_size)
        except (argparse.ArgumentTypeError, ValueError) as exc:
            raise ValueError(
                f'spec_lock.md typography role {role!r} has invalid size {raw_size!r}'
            ) from exc
        family = rows.get(f'{role}_family', '')
        if not family:
            display_role = 'title' in role or 'numeral' in role
            fallback = 'title_family' if display_role else 'body_family'
            family = rows.get(fallback, '') or rows.get('font_family', '')
            if fallbacks is not None:
                fallbacks[role] = fallback
        if not family:
            raise ValueError(
                f'spec_lock.md typography role {role!r} has no resolvable font family'
            )
        roles[role] = (family, size)
    return roles


def _clean_planned_line(raw: str) -> str:
    text = re.sub(r'^(?:[-*+]|\d+[.)])[ \t]+', '', raw.strip())
    if not text or re.fullmatch(r'[|:\- \t]+', text):
        return ''
    text = re.sub(r'!\[([^]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'\[([^]]+)\]\([^)]*\)', r'\1', text)
    text = text.replace('**', '').replace('__', '').replace('`', '')
    return ' '.join(text.split())


_JOINED_BLOCK_SEPARATOR_RE = re.compile(r'\s+[·•|/]\s+|；|;(?=\s|[^\x00-\x7f])')


def _split_joined_blocks(text: str) -> list[str]:
    """Split one outline value joined by spaced separators into planned lines.

    A brief-depth Content field lists a page's blocks as ``A · B · C`` or
    ``A；B；C`` on one line; each block is a planned line, not the whole list.
    Unspaced ``·`` inside a name (``让·努维尔``) is left alone.
    """
    parts = [part.strip() for part in _JOINED_BLOCK_SEPARATOR_RE.split(text)]
    return [part for part in parts if part]


def _slide_id(token: str) -> str:
    return 'PNN' if token.upper() == 'NN' else f'P{int(token):02d}'


def _outline_candidates(
    design_path: Path,
    role_names: set[str],
) -> dict[str, list[tuple[str, str]]]:
    candidates = {name: [] for name in role_names}
    if not design_path.is_file():
        return candidates
    sections = parse_markdown_artifact(design_path)
    outline = next(
        (
            str(section.get('body', ''))
            for section in sections
            if re.match(
                r'^IX\.[ \t]+Content Outline\b',
                str(section.get('heading', '')),
                flags=re.IGNORECASE,
            )
        ),
        '',
    )
    slide_matches = list(_SLIDE_HEADING_RE.finditer(outline))
    for slide_index, slide_match in enumerate(slide_matches):
        block_end = (
            slide_matches[slide_index + 1].start()
            if slide_index + 1 < len(slide_matches)
            else len(outline)
        )
        slide = _slide_id(slide_match.group(1))
        lines = outline[slide_match.end():block_end].splitlines()
        field_matches = [match for line in lines if (match := _OUTLINE_FIELD_RE.match(line))]
        if not field_matches:
            continue
        base_indent = min(len(match.group('indent').expandtabs()) for match in field_matches)
        line_index = 0
        while line_index < len(lines):
            field_match = _OUTLINE_FIELD_RE.match(lines[line_index])
            if (
                field_match is None
                or len(field_match.group('indent').expandtabs()) != base_indent
            ):
                line_index += 1
                continue
            label = field_match.group('label').casefold()
            value = _clean_planned_line(field_match.group('value'))
            if label == 'title':
                if value and 'title' in candidates:
                    candidates['title'].extend(
                        (slide, part) for part in _split_joined_blocks(value)
                    )
                line_index += 1
                continue
            if label == 'core message':
                role = 'subtitle' if 'subtitle' in candidates else 'body'
                if value and role in candidates:
                    candidates[role].extend(
                        (slide, part) for part in _split_joined_blocks(value)
                    )
                line_index += 1
                continue

            content_lines = _split_joined_blocks(value) if value else []
            next_index = line_index + 1
            while next_index < len(lines):
                next_field = _OUTLINE_DATA_LINE_RE.match(lines[next_index])
                if (
                    next_field is not None
                    and len(next_field.group('indent').expandtabs()) <= base_indent
                ):
                    break
                planned_line = _clean_planned_line(lines[next_index])
                if planned_line:
                    content_lines.extend(_split_joined_blocks(planned_line))
                next_index += 1
            if 'body' in candidates:
                candidates['body'].extend((slide, text) for text in content_lines)
            line_index = next_index
    return candidates
