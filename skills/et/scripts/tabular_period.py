"""Parse explicit Chinese reporting-period labels without guessing dates."""
from datetime import date
import calendar
import re
import unicodedata


MAX_INPUT_LENGTH = 128
YEAR_TOKEN = r'[0-9〇零一二三四五六七八九]{4}'
NUMBER_TOKEN = r'(?:[0-9]{1,2}|[〇零一二三四五六七八九十两]{1,3})'
QUARTER_TOKEN = r'(?:[0-9]{1,2}|[〇零一二三四五六七八九十两]{1,3})'
INVALID_SHAPE = re.compile(
    r'(?:(?:截至|截止))?' + YEAR_TOKEN
    + r'[0-9年月日./~\-至到第季度末底份累计全上下半年Qq〇零一二三四五六七八九十两]*'
)
CHINESE_DIGITS = {
    '〇': 0,
    '零': 0,
    '一': 1,
    '二': 2,
    '三': 3,
    '四': 4,
    '五': 5,
    '六': 6,
    '七': 7,
    '八': 8,
    '九': 9,
    '两': 2,
}
SEPARATOR_TRANSLATION = str.maketrans({
    '—': '-',
    '–': '-',
    '―': '-',
    '−': '-',
    '‑': '-',
    '﹣': '-',
    '～': '~',
    '〜': '~',
})
RELATIVE_LABELS = frozenset((
    '上年同期',
    '去年同期',
    '较年初',
    '較年初',
    '年初至今',
    '同比',
    '环比',
    '環比',
    '前三季度',
    '上半年',
    '下半年',
))


def parse_period(text, *, base=None):
    """Return explicit inclusive dates for a bounded Chinese period label.

    The optional base is a strict ISO date used only to resolve ``本年累计``.
    Unknown text returns None; recognizable but impossible period text returns
    a diagnostic result with ``kind`` set to ``invalid``.
    """
    if not isinstance(text, str) or len(text) > MAX_INPUT_LENGTH:
        return None

    value = _normalize(text)
    if not value:
        return None
    results = (
        _parse_relative_label(value, base),
        _parse_cutoff_label(value),
        _parse_date_point(value),
        _parse_cumulative(value),
        _parse_quarter_range(value),
        _parse_first_three_quarters(value),
        _parse_month_range(value),
        _parse_half_year(value),
        _parse_quarter(value),
        _parse_month(value),
        _parse_year(value),
    )
    result = next((candidate for candidate in results if candidate is not None), None)
    if result is not None:
        return result
    if _looks_period_like(value):
        return _invalid('period label is incomplete or invalid')
    return None


def _parse_relative_label(value, base):
    if value == '本年累计':
        return _year_to_date(base)
    if value in RELATIVE_LABELS:
        return _result(
            'relative',
            review_required=True,
            reason='relative period requires an explicit reference period',
        )
    return None


def _parse_cutoff_label(value):
    cutoff = re.fullmatch(r'(?:截至|截止)(.+)', value)
    if cutoff is None:
        return None
    target = cutoff.group(1)
    result = _parse_cutoff(target)
    if result is None and _looks_period_like(target):
        result = _invalid('cutoff is not a valid calendar date or month')
    return result


def _parse_cumulative(value):
    match = re.fullmatch(
        rf'({YEAR_TOKEN})年({NUMBER_TOKEN})(?:月份|月)累计', value
    )
    if match is None:
        return None
    year = _number(match.group(1))
    month = _number(match.group(2))
    period = _month_period(year, 1, month)
    if period is None:
        return _invalid('cumulative period has an impossible year or month')
    return _result(
        'cumulative',
        *period,
        review_required=True,
        reason='calendar-year start is a candidate and needs confirmation',
    )


def _parse_quarter_range(value):
    match = re.fullmatch(
        rf'({YEAR_TOKEN})年(?:第)?({QUARTER_TOKEN})(?:季度)?[-~至到]'
        rf'(?:第)?({QUARTER_TOKEN})季度',
        value,
    )
    if match is None:
        return None
    year, first_quarter, last_quarter = (_number(part) for part in match.groups())
    if first_quarter > last_quarter:
        return _invalid('quarter range is reversed')
    period = _quarter_period(year, first_quarter, last_quarter)
    if period is None:
        return _invalid('quarter range has an impossible year or quarter')
    return _result('period', *period)


def _parse_first_three_quarters(value):
    match = re.fullmatch(rf'({YEAR_TOKEN})年前三季度|({YEAR_TOKEN})年前3季度', value)
    if match is None:
        return None
    year = _number(match.group(1) or match.group(2))
    period = _quarter_period(year, 1, 3)
    if period is None:
        return _invalid('quarter period has an impossible year')
    return _result('period', *period)


def _parse_half_year(value):
    match = re.fullmatch(
        rf'({YEAR_TOKEN})年?(?:(上|下)半(?:年|年度|期)|半年度)', value
    )
    if match is None:
        return None
    year = _number(match.group(1))
    half = match.group(2) or '上'
    months = (1, 6) if half == '上' else (7, 12)
    period = _month_period(year, *months)
    if period is None:
        return _invalid('half-year period has an impossible year')
    return _result('period', *period)


def _parse_quarter(value):
    match = re.fullmatch(rf'({YEAR_TOKEN})年(?:第)?({QUARTER_TOKEN})季度', value)
    if match is None:
        match = re.fullmatch(rf'({YEAR_TOKEN})(?:年|[-/.]?)?[Qq]([0-9])', value)
    if match is None:
        return None
    year, quarter = (_number(part) for part in match.groups())
    period = _quarter_period(year, quarter, quarter)
    if period is None:
        return _invalid('quarter period has an impossible year or quarter')
    return _result('period', *period)


def _parse_month(value):
    match = re.fullmatch(rf'({YEAR_TOKEN})年({NUMBER_TOKEN})(?:月份|月)', value)
    if match is None:
        match = re.fullmatch(rf'({YEAR_TOKEN})[-/.]({NUMBER_TOKEN})', value)
    if match is None:
        match = re.fullmatch(r'([0-9]{4})([0-9]{2})', value)
    if match is None:
        return None
    year, month = (_number(part) for part in match.groups())
    period = _month_period(year, month, month)
    if period is None:
        return _invalid('month period has an impossible year or month')
    return _result('period', *period)


def _parse_year(value):
    match = re.fullmatch(
        rf'({YEAR_TOKEN})(?:年(?:度|全年|全年度)?|年度|全年|全年度)', value
    )
    if match is None:
        return None
    year = _number(match.group(1))
    period = _month_period(year, 1, 12)
    if period is None:
        return _invalid('year period is outside the supported calendar')
    return _result('period', *period)


def _normalize(text):
    """Normalize common display punctuation and spacing, not the wording."""
    value = unicodedata.normalize('NFKC', text).strip()
    value = value.translate(SEPARATOR_TRANSLATION)
    value = re.sub(r'^(截至|截止)\s+', r'\1', value)
    value = re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', value)
    return re.sub(r'\s*([年月日季度末底份第Qq~\-至到/.])\s*', r'\1', value)


def _number(token):
    """Convert ASCII or common Chinese integer notation to an integer."""
    if token.isascii() and token.isdigit():
        return int(token)
    if '十' not in token:
        if all(character in CHINESE_DIGITS for character in token):
            return int(''.join(str(CHINESE_DIGITS[character]) for character in token))
        return None
    if token.count('十') != 1:
        return None
    tens, ones = token.split('十')
    if tens and tens not in CHINESE_DIGITS:
        return None
    if ones and ones not in CHINESE_DIGITS:
        return None
    return (CHINESE_DIGITS.get(tens, 1) * 10) + CHINESE_DIGITS.get(ones, 0)


def _result(kind, start=None, end=None, *, review_required=False, reason=None):
    """Build the stable result shape used by all recognized labels."""
    result = {
        'kind': kind,
        'start': start.isoformat() if start is not None else None,
        'end': end.isoformat() if end is not None else None,
        'review_required': review_required,
    }
    if reason:
        result['reason'] = reason
    return result


def _invalid(reason):
    return _result('invalid', review_required=True, reason=reason)


def _parse_base(base):
    """Return a valid strict ISO base date, or None when it cannot be used."""
    if not isinstance(base, str) or re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', base) is None:
        return None
    try:
        return date.fromisoformat(base)
    except ValueError:
        return None


def _year_to_date(base):
    if base is None:
        return _result(
            'cumulative',
            review_required=True,
            reason='an explicit ISO base date is required for 本年累计',
        )
    base_date = _parse_base(base)
    if base_date is None:
        return _result(
            'cumulative',
            review_required=True,
            reason='base must be a valid ISO date in YYYY-MM-DD form',
        )
    return _result('cumulative', date(base_date.year, 1, 1), base_date)


def _month_period(year, first_month, last_month):
    if year is None or first_month is None or last_month is None:
        return None
    if not 1 <= year <= 9999 or not 1 <= first_month <= last_month <= 12:
        return None
    return (
        date(year, first_month, 1),
        date(year, last_month, calendar.monthrange(year, last_month)[1]),
    )


def _quarter_period(year, first_quarter, last_quarter):
    if first_quarter is None or last_quarter is None:
        return None
    if not 1 <= first_quarter <= last_quarter <= 4:
        return None
    return _month_period(year, (first_quarter - 1) * 3 + 1, last_quarter * 3)


def _parse_month_range(value):
    month_range = re.fullmatch(
        rf'({YEAR_TOKEN})年({NUMBER_TOKEN})月?[-~至到]'
        rf'(?:({YEAR_TOKEN})年)?({NUMBER_TOKEN})月',
        value,
    )
    if month_range is None:
        month_range = re.fullmatch(
            rf'({YEAR_TOKEN})[-/.]({NUMBER_TOKEN})[-~至到]'
            rf'({YEAR_TOKEN}[-/.])?({NUMBER_TOKEN})',
            value,
        )
    if month_range is None:
        return None

    year = _number(month_range.group(1))
    first_month = _number(month_range.group(2))
    year_suffix = month_range.group(3)
    last_month = _number(month_range.group(4))
    if year_suffix:
        suffix_digits = re.fullmatch(rf'({YEAR_TOKEN})年?', year_suffix)
        if suffix_digits is None:
            suffix_digits = re.fullmatch(rf'({YEAR_TOKEN})[-/.]', year_suffix)
        last_year = _number(suffix_digits.group(1)) if suffix_digits else None
    else:
        last_year = year
    return _month_range_result(year, first_month, last_year, last_month)


def _month_range_result(year, first_month, last_year, last_month):
    if year is None or last_year is None or first_month is None or last_month is None:
        return _invalid('month range contains an invalid year or month')
    if (last_year, last_month) < (year, first_month):
        return _invalid('month range is reversed')
    if year != last_year:
        if not 1 <= year <= last_year <= 9999:
            return _invalid('month range has an impossible year order')
        if not 1 <= first_month <= 12 or not 1 <= last_month <= 12:
            return _invalid('month range has an impossible month')
        return _result(
            'period',
            date(year, first_month, 1),
            date(last_year, last_month, calendar.monthrange(last_year, last_month)[1]),
        )
    period = _month_period(year, first_month, last_month)
    if period is None:
        return _invalid('month range has an impossible year or month')
    return _result('period', *period)


def _parse_date_point(value):
    match = re.fullmatch(
        rf'({YEAR_TOKEN})年({NUMBER_TOKEN})月({NUMBER_TOKEN})日', value
    )
    if match is None:
        match = re.fullmatch(
            rf'({YEAR_TOKEN})[-/.]({NUMBER_TOKEN})[-/.]({NUMBER_TOKEN})', value
        )
    if match is None:
        compact = re.fullmatch(r'([0-9]{4})([0-9]{2})([0-9]{2})', value)
        if compact is None:
            return _parse_period_end_point(value)
        year, month, day = (int(part) for part in compact.groups())
    else:
        year, month, day = (_number(part) for part in match.groups())
    try:
        point = date(year, month, day)
    except (TypeError, ValueError):
        return _invalid('date is not a possible calendar day')
    return _result('point', point, point)


def _parse_period_end_point(value):
    """Resolve an explicit calendar month-end or year-end label."""
    month_end = re.fullmatch(
        rf'({YEAR_TOKEN})年({NUMBER_TOKEN})月(?:末日?|月底|月末日?)', value
    )
    if month_end:
        year = _number(month_end.group(1))
        month = _number(month_end.group(2))
        period = _month_period(year, month, month)
        if period is None:
            return _invalid('month-end label has an impossible year or month')
        return _result('point', period[1], period[1])

    year_end = re.fullmatch(rf'({YEAR_TOKEN})(?:年末|年年底|年底|年年末)', value)
    if year_end:
        year = _number(year_end.group(1))
        period = _month_period(year, 12, 12)
        if period is None:
            return _invalid('year-end label is outside the supported calendar')
        return _result('point', period[1], period[1])
    return None


def _parse_cutoff(value):
    point = _parse_date_point(value)
    if point is not None:
        return point

    month_end = re.fullmatch(
        rf'({YEAR_TOKEN})年({NUMBER_TOKEN})月(?:末日?|月底)?', value
    )
    if month_end is None:
        month_end = re.fullmatch(
            rf'({YEAR_TOKEN})[-/.]({NUMBER_TOKEN})', value
        )
    if month_end:
        year = _number(month_end.group(1))
        month = _number(month_end.group(2))
        period = _month_period(year, month, month)
        if period is None:
            return _invalid('cutoff has an impossible year or month')
        return _result('point', period[1], period[1])
    return None


def _looks_period_like(value):
    return INVALID_SHAPE.fullmatch(value) is not None
