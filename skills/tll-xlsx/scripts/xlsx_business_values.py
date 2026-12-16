"""Strict conversion helpers for common Chinese spreadsheet business values."""

from datetime import date, datetime
from decimal import Decimal
import re


SUPPORTED_MODES = frozenset({'yuan', 'percent', 'date_cn', 'period_cn', 'identifier'})
PLACEHOLDERS = frozenset({
    '-', '—', '–', '－', 'n/a', 'n.a.', 'na', 'null', 'none',
    '未填', '未填写', '无', '无数据', '未知', '不详', '暂无', '待定', '占位',
})
DECIMAL_TEXT = re.compile(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?')
DATE_ISO = re.compile(r'([0-9]{4})-([0-9]{2})-([0-9]{2})')
DATE_COMPACT = re.compile(r'([0-9]{4})([0-9]{2})([0-9]{2})')
DATE_CHINESE = re.compile(r'([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日')
ZERO_MASK = re.compile(r'0{1,64}')


def convert_business(value, mode, mask=None):
    """Convert a raw scalar under an explicit business-value interpretation."""
    if not isinstance(mode, str) or mode not in SUPPORTED_MODES:
        raise ValueError('Unsupported business conversion mode')
    if mode == 'identifier':
        width = _mask_width(mask)
    elif mask is not None:
        raise ValueError('A zero mask is supported only for identifiers')
    if value is None or isinstance(value, str) and not value.strip():
        return value
    if _is_placeholder(value):
        raise ValueError('Placeholder values cannot be converted')
    if mode == 'identifier':
        return _identifier(value, width)
    return BUSINESS_CONVERTERS[mode](value)


def _mask_width(mask):
    if mask is None:
        return 0
    if not isinstance(mask, str) or ZERO_MASK.fullmatch(mask) is None:
        raise ValueError('Identifier mask must contain only 1..64 zero characters')
    return len(mask)


def _is_placeholder(value):
    return isinstance(value, str) and value.strip().casefold() in PLACEHOLDERS


def _decimal_value(value):
    if isinstance(value, bool):
        raise ValueError('Expected a decimal number or numeric text')
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, str):
        text = value.strip()
        if DECIMAL_TEXT.fullmatch(text) is None:
            raise ValueError('Invalid decimal value or thousands grouping')
        try:
            number = Decimal(text.replace(',', ''))
        except ArithmeticError as exc:
            raise ValueError('Invalid decimal value') from exc
    else:
        raise ValueError('Expected a decimal number or numeric text')
    if not number.is_finite():
        raise ValueError('Decimal value must be finite')
    return number


def _shift_decimal(number, places, negative=False):
    sign, digits, exponent = number.as_tuple()
    if negative:
        sign = 1 - sign
    return Decimal((sign, digits, exponent + places))


def _unwrap_parentheses(text):
    pairs = (('(', ')'), ('（', '）'))
    for left, right in pairs:
        if text.startswith(left) and text.endswith(right):
            return text[1:-1], True
    return text, False


def _currency_prefix(text):
    for prefix in ('人民币', '￥', '¥'):
        if text.startswith(prefix):
            return text[len(prefix):].strip(), True
    return text, False


def _yuan_unit(text):
    for unit, scale in (('亿元', 8), ('万元', 4), ('元', 0)):
        if text.endswith(unit):
            return text[:-len(unit)].strip(), scale, True
    return text, 0, False


def _yuan(value):
    if not isinstance(value, bool) and isinstance(value, (int, Decimal)):
        return _decimal_value(value)
    if not isinstance(value, str):
        raise ValueError('Expected an amount or amount text')
    text, negative = _unwrap_parentheses(value.strip())
    text, prefix_seen = _currency_prefix(text)
    text, places, unit_seen = _yuan_unit(text)
    text, inner_negative = _unwrap_parentheses(text)
    if negative and inner_negative:
        raise ValueError('Nested amount parentheses are ambiguous')
    negative = negative or inner_negative
    text, prefix_added = _currency_prefix(text)
    if prefix_seen and prefix_added:
        raise ValueError('Duplicate currency prefixes are ambiguous')
    text, inner_places, unit_added = _yuan_unit(text)
    if unit_seen and unit_added:
        raise ValueError('Duplicate amount units are ambiguous')
    if unit_added:
        places = inner_places
    text, nested_negative = _unwrap_parentheses(text)
    if nested_negative:
        raise ValueError('Nested amount parentheses are ambiguous')
    if any(mark in text for mark in ('(', ')', '（', '）')):
        raise ValueError('Unbalanced or unsupported amount parentheses')
    if negative and text.startswith(('+', '-')):
        raise ValueError('Parenthesized amounts cannot also contain a sign')
    number = _decimal_value(text)
    return _shift_decimal(number, places, negative)


def _percent(value):
    if not isinstance(value, bool) and isinstance(value, (int, Decimal)):
        return _decimal_value(value)
    if not isinstance(value, str):
        raise ValueError('Expected a ratio or percentage text')
    text = value.strip()
    has_percent = text.endswith(('%', '％'))
    if has_percent:
        text = text[:-1].strip()
    number = _decimal_value(text)
    return _shift_decimal(number, -2) if has_percent else number


def _make_date(year_text, month_text, day_text):
    try:
        return date(int(year_text), int(month_text), int(day_text))
    except ValueError:
        raise ValueError('Invalid calendar date') from None


def _date(value):
    if isinstance(value, datetime):
        if any((value.hour, value.minute, value.second, value.microsecond)):
            raise ValueError('Date value cannot contain a time component')
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError('Expected an ISO, compact or Chinese calendar date')
    text = value.strip()
    for pattern in (DATE_ISO, DATE_COMPACT, DATE_CHINESE):
        match = pattern.fullmatch(text)
        if match is not None:
            return _make_date(*match.groups())
    raise ValueError('Expected YYYY-MM-DD, YYYYMMDD or YYYY年M月D日')


def _period(value):
    if isinstance(value, datetime):
        return value.year, value.month, False
    if isinstance(value, date):
        return value.year, value.month, False
    if not isinstance(value, str):
        raise ValueError('Expected a calendar date, month or quarter')
    text = value.strip()
    if DATE_ISO.fullmatch(text) or DATE_COMPACT.fullmatch(text) or DATE_CHINESE.fullmatch(text):
        parsed = _date(text)
        return parsed.year, parsed.month, False
    quarter_match = re.fullmatch(r'([0-9]{4})(?:-Q|Q)([0-9]+)', text)
    if quarter_match is None:
        quarter_match = re.fullmatch(r'([0-9]{4})年(?:第)?([0-9]+|[一二三四])季度', text)
    if quarter_match is not None:
        year = int(quarter_match.group(1))
        quarter_text = quarter_match.group(2)
        quarter = {'一': 1, '二': 2, '三': 3, '四': 4}.get(quarter_text)
        if quarter is None:
            quarter = int(quarter_text)
        _check_period(year, quarter, quarter=True)
        return year, quarter, True
    month_match = re.fullmatch(r'([0-9]{4})-([0-9]{1,2})', text)
    if month_match is None:
        month_match = re.fullmatch(r'([0-9]{4})/([0-9]{1,2})', text)
    if month_match is None:
        month_match = re.fullmatch(r'([0-9]{4})([0-9]{2})', text)
    if month_match is None:
        month_match = re.fullmatch(r'([0-9]{4})年([0-9]{1,2})月', text)
    if month_match is not None:
        year, month = (int(part) for part in month_match.groups())
        _check_period(year, month, quarter=False)
        return year, month, False
    raise ValueError('Expected YYYY-MM, YYYYMM, a Chinese month or quarter')


def _check_period(year, period, quarter):
    maximum = 4 if quarter else 12
    if not 1 <= year <= 9999 or not 1 <= period <= maximum:
        raise ValueError('Invalid calendar year, month or quarter')


def _date_text(value):
    return _date(value).isoformat()


def _period_text(value):
    year, period, quarter = _period(value)
    return f'{year:04d}-Q{period}' if quarter else f'{year:04d}-{period:02d}'


def _identifier(value, width):
    if isinstance(value, str):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError('Expected a text or numeric identifier')
    number = _decimal_value(value)
    sign, digits, exponent = number.as_tuple()
    if sign or number < 0:
        raise ValueError('Numeric identifiers must be nonnegative integers')
    if exponent >= 0:
        digit_count = len(digits) + exponent
    else:
        split = len(digits) + exponent
        if split <= 0:
            if any(digits):
                raise ValueError('Numeric identifiers must be integers')
            digit_count = 1
        else:
            if any(digits[split:]):
                raise ValueError('Numeric identifiers must be integers')
            integer_digits = digits[:split]
            first_nonzero = next((index for index, digit in enumerate(integer_digits) if digit), len(integer_digits))
            digit_count = len(integer_digits) - first_nonzero or 1
    if digit_count > 15:
        raise ValueError('Numeric identifiers over 15 digits are unsafe')
    text = str(int(number))
    return text.zfill(max(width, len(text)))


BUSINESS_CONVERTERS = {
    'yuan': _yuan,
    'percent': _percent,
    'date_cn': _date_text,
    'period_cn': _period_text,
}
