# SPDX-License-Identifier: MIT
"""Interpret saved decimal values using supported Excel display formats."""
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re

MAX_PERCENT_FORMAT_CHARS = 120
FORMAT_SECTION_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|[\\_*].|\[[^\]]*\]|[;"\[\\_*]', re.DOTALL)
PERCENT_FORMAT = re.compile(
    r'(?:\[(?:Black|Blue|Cyan|Green|Magenta|Red|White|Yellow|Color(?:[1-9]|[1-4][0-9]|5[0-6]))\])?'
    r'(?P<prefix>[-+(]?)0(?:\.(?P<decimals>0+#*|#+))?%(?P<suffix>\)?)(?:_.)?',
    re.IGNORECASE,
)


def _number_format_sections(fmt):
    """Split on unescaped section separators and flag conditions or malformed tokens."""
    if len(fmt) > MAX_PERCENT_FORMAT_CHARS:
        return fmt.split(';'), False
    sections = []
    start = 0
    positional = True
    for match in FORMAT_SECTION_TOKENS.finditer(fmt):
        token = match[0]
        if token == ';':
            sections.append(fmt[start:match.start()])
            start = match.end()
        elif len(token) == 1 or (token.startswith('[') and token[1:].lstrip().startswith(('<', '>', '='))):
            positional = False
    sections.append(fmt[start:])
    return sections, positional and len(sections) <= 4


def _number_format_fields(section):
    """Return active format text and elapsed-time units from the selected numeric section."""
    active = []
    elapsed_units = []
    in_quote = False
    i = 0
    while i < len(section):
        char = section[i]
        if char == '\\':
            i += 2
            continue
        if char == '"':
            in_quote = not in_quote
            i += 1
            continue
        if in_quote:
            i += 1
            continue
        if char == '[':
            end = section.find(']', i + 1)
            if end < 0:
                return '', []
            token = section[i + 1:end].strip().lower()
            if re.fullmatch(r'h+|m+|s+', token):
                elapsed_units.append(token[0])
            i = end + 1
            continue
        if char in '_*':
            i += 2
            continue
        active.append(char)
        i += 1
    return ''.join(active), elapsed_units


def _rounded_seconds(day_fraction):
    seconds = day_fraction * Decimal(86400)
    return int(seconds.to_integral_value(rounding=ROUND_HALF_UP))


def _clock_text(total_seconds, *, cumulative=False):
    if cumulative:
        sign = '-' if total_seconds < 0 else ''
        total_seconds = abs(total_seconds)
    else:
        sign = ''
        total_seconds %= 86400
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f'{sign}{hours:02d}:{minutes:02d}:{seconds:02d}'


def _percentage_text(value, section, *, negative_section):
    if not value.is_finite() or value.adjusted() > 308:
        return None
    pattern = PERCENT_FORMAT.fullmatch(section)
    if pattern is None:
        return None
    prefix, suffix = pattern['prefix'], pattern['suffix']
    if (prefix == '(') != (suffix == ')'):
        return None
    if value < 0 and not negative_section:
        prefix = '-' + prefix
    decimals = pattern['decimals'] or ''
    places = len(decimals)
    with localcontext() as context:
        # Round the stored fraction before scaling, with room for a carry.
        context.prec = max(context.prec, value.adjusted() + places + 4)
        quantum = Decimal(1).scaleb(-places - 2)
        percent = value.copy_abs().quantize(quantum, rounding=ROUND_HALF_UP).scaleb(2)
    digits = f'{percent:.{places}f}'
    optional = decimals.count('#')
    if optional:
        digits = digits[:-optional] + digits[-optional:].rstrip('0')
        digits = digits.removesuffix('.')
    return f'{prefix}{digits}%{suffix}'


_PADDED = re.compile(r'(?:"([^";\x00-\x1f]{1,32})")?(0{2,32})')
_UNIT = re.compile(r'(#,##0|0)(?:\.(0{1,12}))?"(元|万元|亿元|人|户|笔|件|台|吨|万元/年)"')
_MONTH = re.compile(r'yyyy(?:(?:"年"|年)(mm?)(?:"月"|月)|([/-])(mm?))', re.IGNORECASE)


def _business_label(value, section):
    """Project only unambiguous literal labels. A unit suffix never scales the saved value."""
    if not value.is_finite() or value.adjusted() > 307:
        return None
    padded = _PADDED.fullmatch(section)
    if padded and value >= 0 and value == value.to_integral_value():
        return (padded[1] or '') + str(int(value)).zfill(len(padded[2]))
    unit = _UNIT.fullmatch(section)
    if unit:
        decimals = len(unit[2] or '')
        with localcontext() as context:
            context.prec = 330
            amount = value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
        return format(amount, (',' if unit[1].startswith('#') else '') + f'.{decimals}f') + unit[3]
    return None


_FINANCIAL = re.compile(r'(?:\[Red\])?(\()?([¥￥$]?)(#,##0|0)(?:\.(0{1,12}))?(?:"(元|万元|亿元)")?(\)?)', re.I)


def _financial_label(value, sections, index):
    """Render a bounded positional money section without changing its unit."""
    section = sections[index]
    for position, part in enumerate(sections[:3]):
        if position == 2 and part in ('"-"', '"—"'):
            continue
        parsed = _FINANCIAL.fullmatch(part)
        if not parsed or bool(parsed[1]) != bool(parsed[6]):
            return None
    if index == 2 and section in ('"-"', '"—"'):
        return section[1:-1]
    match = _FINANCIAL.fullmatch(section)
    if not match or bool(match[1]) != bool(match[6]) or value.adjusted() > 307:
        return None
    digits = len(match[4] or '')
    with localcontext() as context:
        context.prec = 330
        number = value.copy_abs().quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    body = format(number, (',' if match[3] == '#,##0' else '') + f'.{digits}f')
    return (match[1] or '') + match[2] + body + (match[5] or '') + match[6]


_CONDITION = re.compile(r'\[(<=|>=|<>|=|<|>)([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+))\]')


def _conditional_section(value, sections):
    """Match at most two ordered numeric tests. Never guess which conditional branch applies."""
    if len(sections) > 4 or not _CONDITION.match(sections[0]):
        return None
    for index, section in enumerate(sections[:3]):
        test = _CONDITION.match(section)
        if test is None:
            return section if _number_format_sections(section)[1] else None
        if index > 1:
            return None
        bound = Decimal(test[2])
        if {'<': value < bound, '<=': value <= bound, '>': value > bound, '>=': value >= bound,
                '=': value == bound, '<>': value != bound}[test[1]]:
            active = section[test.end():]
            return active if _number_format_sections(active)[1] else None
    return None


def _interpret_number(value, number_format, date1904):
    """Return a bounded, non-rendering numeric interpretation when format is unambiguous."""
    if not isinstance(value, Decimal) or not number_format or number_format == 'General':
        return None
    if not value.is_finite() or len(number_format) > MAX_PERCENT_FORMAT_CHARS:
        return None
    sections, positional = _number_format_sections(number_format)
    if not positional:
        active = _conditional_section(value, sections)
        if not active:
            return None
        sections = [active]
    section_index = 1 if value < 0 and len(sections) > 1 else (
        2 if value == 0 and len(sections) > 2 else 0
    )
    section = sections[section_index]
    if positional:
        label = _business_label(value, section) if len(sections) == 1 else _financial_label(value, sections, section_index)
        if label is not None:
            return {'kind': 'number', 'display_text': label, 'not_excel_rendering': True}
    cleaned, elapsed_units = _number_format_fields(section)
    lower = cleaned.lower()
    if '%' in cleaned:
        display = _percentage_text(value, section, negative_section=section_index == 1)
        if display is None:
            return None
        return {
            'kind': 'percentage',
            'format_code': number_format[:120],
            'interpreted_value': display,
            'not_excel_rendering': True,
        }
    has_date = re.search(r'[yd]', lower) is not None or ('m' in lower and '/' in lower)
    has_time = any(tok in lower for tok in ('h', 's', 'am/pm', 'a/p'))
    if elapsed_units:
        if len(set(elapsed_units)) != 1 or has_date:
            return None
        # Bound the projection to Excel's supported serial-date span. Larger elapsed
        # values remain available as raw cells, without huge JSON integers or Decimal errors.
        if abs(value) > Decimal(2958465):
            return None
        total_seconds = _rounded_seconds(value)
        return {
            'kind': 'duration',
            'format_code': number_format[:120],
            'duration_seconds': total_seconds,
            'display_text': _clock_text(total_seconds, cumulative=True),
            'not_excel_rendering': True,
        }
    if has_date or has_time:
        date_system = '1904' if date1904 else '1900'
        if value < 0:
            return {
                'kind': 'date_or_time',
                'format_code': number_format[:120],
                'date_system': date_system,
                'negative_date': True,
                'not_excel_rendering': True,
            }
        if value >= Decimal(2958466):
            return None
        days = int(value)
        fraction = value - Decimal(days)
        seconds = _rounded_seconds(fraction) if has_time else 0
        if has_date and seconds == 86400:
            days += 1
            seconds = 0
        if days > 2958465:
            return None
        if date1904 and days > (date.max - date(1904, 1, 1)).days:
            return None
        if not has_date:
            total_secs = _rounded_seconds(fraction)
            total_secs %= 86400
            return {
                'kind': 'time',
                'format_code': number_format[:120],
                'time_seconds': total_secs,
                'display_text': _clock_text(total_secs),
                'not_excel_rendering': True,
            }
        if not date1904 and days == 60:
            return {
                'kind': 'datetime' if has_time else 'date',
                'format_code': number_format[:120],
                'date_system': '1900',
                'excel_leap_day': True,
                'valid_gregorian_date': False,
                **({'iso_datetime': '1900-02-29T' + _clock_text(seconds)} if has_time else {'iso_date': '1900-02-29'}),
                'not_excel_rendering': True,
            }
        try:
            if date1904:
                base = date(1904, 1, 1)
                target_date = base + timedelta(days=days)
            else:
                adjusted = days - 1 if days > 60 else days
                base = date(1899, 12, 31)
                target_date = base + timedelta(days=adjusted)
            if has_time:
                dt_val = datetime(target_date.year, target_date.month, target_date.day) + timedelta(
                    seconds=seconds
                )
                return {
                    'kind': 'datetime',
                    'format_code': number_format[:120],
                    'date_system': date_system,
                    'iso_datetime': dt_val.isoformat(),
                    'not_excel_rendering': True,
                }
        except (OverflowError, ValueError):
            return None
        month = _MONTH.fullmatch(section) if positional else None
        if month:
            digits = str(target_date.month).zfill(len(month[1] or month[3]))
            label = f'{target_date.year:04d}' + (f'年{digits}月' if month[1] else month[2]+digits)
            return {'kind': 'date', 'iso_date': target_date.isoformat(), 'date_system': date_system,
                    'display_text': label, 'not_excel_rendering': True}
        return {
            'kind': 'date',
            'format_code': number_format[:120],
            'date_system': date_system,
            'iso_date': target_date.isoformat(),
            'not_excel_rendering': True,
        }
    return None
