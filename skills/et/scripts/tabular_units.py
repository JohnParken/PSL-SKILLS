# SPDX-License-Identifier: MIT
"""Conservative unit evidence, amount lexemes and loss-aware identifier policies."""
from datetime import date
from decimal import Decimal
import re

from tabular_compute_query import blank, decimal_value, fields, require

POWERS = {'元': 0, '千元': 3, '万元': 4, '百万元': 6, '亿元': 8, '万亿元': 12}
KINDS = ('amount', 'identifier', 'period')
ALIASES = {'％': '%', '百分比': '%', '千分比': '‰', 'BP': '基点', 'bp': '基点'}
UNITS = (*POWERS, *ALIASES, '%', '‰', '基点', '户', '笔', '人', '辆', '万元/户', '元/户', '元/台班', '亿美元', '万美元', '美元', '欧元', '日元')
UNIT = '(?:' + '|'.join(map(re.escape, sorted(UNITS, key=len, reverse=True))) + ')'
ANNOTATION = re.compile(r'[(（]\s*(?:单位\s*[:：]\s*)?(?:人民币)?(' + UNIT + r')(?:人民币)?\s*[）)]')
NOTE = re.compile(r'(?:单位\s*[:：]|金额均以)\s*(?:人民币)?(' + UNIT + r')(?:人民币|计)?(?=$|[\s,，。；;）)])')
MONEY = re.compile(r'([+-]?)\s*(￥|¥|人民币)?\s*((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)\s*(' + UNIT + r')?')
KEY = re.compile('账号|帐号|卡号|编号|代码|编码|证件号|身份证|信用代码|借据号|合同号|流水号|单号|客户号|机构号|区划码')
INVISIBLE = '\u200b\u200c\u200d\u2060\ufeff'
HALF = str.maketrans({chr(i): chr(i-65248) for i in range(65281, 65375)} | {'\u3000': ' '})


def is_business(spec):
    """Opt in only on a declared column or a dedicated inspection."""
    types = spec.get('types')
    return spec.get('_business') or (isinstance(types, dict) and any(isinstance(kind, dict) and kind.get('type') in KINDS for kind in types.values()))


def validate_base(value):
    """Accept one physical calendar date without guessing a reporting year."""
    require(isinstance(value, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value), 'Expected YYYY-MM-DD base date')
    date.fromisoformat(value)


def validate_kind(kind):
    """Validate each policy before opening a workbook."""
    if kind['type'] == 'amount':
        fields(kind, ('type', 'target_unit'), ('default_unit',))
        require(all(isinstance(unit, str) and unit in POWERS for unit in (kind['target_unit'], kind.get('default_unit', '元'))), 'Expected a supported RMB unit')
    elif kind['type'] == 'identifier':
        fields(kind, ('type',), ('trim', 'halfwidth', 'zero_pad'))
        require(all(type(kind.get(key, False)) is bool for key in ('trim', 'halfwidth')), 'Identifier flags must be boolean')
        if 'zero_pad' in kind:
            width = kind['zero_pad']
            require(type(width) is int and 1 <= width <= 64, 'Identifier zero_pad must be 1..64')
    else:
        fields(kind, ('type', 'boundary'), ('base',))
        require(kind['boundary'] in ('start', 'end'), 'Choose start or end of period')
        if 'base' in kind:
            validate_base(kind['base'])


def canonical(token):
    """Normalize only known equivalent spellings."""
    return ALIASES.get(token, token)


def row_unit(text):
    """Read a dedicated unit field without interpreting arbitrary trailing text."""
    token = str(text).strip().removeprefix('人民币').removesuffix('人民币')
    return canonical(token) if token in UNITS else 'unknown'


def format_units(code):
    """Ignore display precision, reject scaling and ambiguous sections."""
    if code is None:
        return {'unknown'}
    if not code:
        return set()
    if ';' in code and re.search('元|币|%|‰|户|人|笔|基点', code):
        return {'unknown'}
    if re.search(r'[0#?],+(?![0#?,])', code):
        return {'scaled_format'}
    units = {canonical(match) for match in re.findall(r'"(' + UNIT + r')"', code)}
    unquoted = re.sub(r'"[^"]*"', '', code)
    units.update(canonical(match) for match in re.findall(r'[0#?]\s*(' + UNIT + r')(?=;|$)', unquoted))
    for literal in re.findall(r'"([^"]+)"', code):
        if literal not in UNITS and re.search(r'元|币|英镑|USD|EUR|HKD|CNY|￥|¥', literal, re.I):
            units.add('unknown_currency')
    if '%' in code:
        units.add('%')
    if '￥' in code or '¥' in code:
        units.add('元')
    if re.search(r'[$€£]|港元|USD|EUR|HKD|CNY', code, re.I):
        units.add('unknown_currency')
    pattern = re.sub(r'"[^"]*"|\[(?![hms]+\])[^\]]*\]|\\.', '', code, flags=re.I)
    if re.search(r'[ymdhs]', pattern, re.I) and code.lower() != 'general':
        units.add('date_or_time')
    return units


def amount(value):
    """Return exact saved magnitude, unit evidence, classification and gap reason."""
    if blank(value) or isinstance(value, str) and not value.strip():
        return None, set(), 'blank', 'blank_amount'
    if type(value) in (int, Decimal):
        return decimal_value(value), set(), 'number' if value else 'zero', None
    text = str(value).strip()
    if text in ('未核定', '待核定', '待确认', '待定'):
        return None, set(), 'pending', 'pending_amount'
    if text in ('—', '-', '–', '―', '--', '暂无', '无', '不适用', 'N/A', '缺失'):
        return None, set(), 'missing_marker', 'missing_amount'
    negative = (text[0], text[-1]) in (('(', ')'), ('（', '）'))
    match = MONEY.fullmatch(text[1:-1].strip() if negative else text)
    if not match or negative and match[1]:
        return None, set(), 'unrecognized', 'invalid_amount'
    number = decimal_value(match[3].replace(',', ''))
    if negative or match[1] == '-':
        number = number.copy_negate()
    units = {canonical(match[4])} if match[4] else set()
    if match[2] == '人民币' and units and not units.issubset(POWERS):
        units.add('unknown_currency')
    if match[2] in ('￥', '¥') or match[2] and not units:
        units.add('元')
    category = 'accounting_negative' if negative else 'text_amount' if number else 'zero'
    return number, units, category, None


def scale(number, source, target):
    """Shift exponents once without rounding through a Decimal context."""
    sign, digits, exponent = number.as_tuple()
    return decimal_value(Decimal((sign, digits, exponent + POWERS[source] - POWERS[target])))


def identifier(value, code, policy):
    """Keep exact strings by default. Reject ambiguous numeric keys and unsafe repairs."""
    if blank(value):
        return None, [], 'missing_identifier'
    flags = []
    width = policy.get('zero_pad')
    if type(value) in (int, Decimal):
        flags.append('numeric_leading_zero_risk')
        if re.search(r'[Ee][+-]0', code or '') or 'E' in str(value):
            flags.append('scientific_display')
        if not 0 <= value < 10**15 or int(value) != value:
            return None, flags, 'identifier_precision_risk'
        mask = len(code) if code and re.fullmatch('0{2,64}', code) else None
        if not (width or mask) or mask and width and width != mask or code is None or format_units(code):
            return None, flags, 'identifier_width_uncertain'
        width = width or mask
        text = str(int(value))
    elif isinstance(value, str):
        text = value
        if text != text.translate(HALF):
            flags.append('fullwidth')
            if policy.get('halfwidth'):
                text = text.translate(HALF)
        start, stop = 0, len(text)
        while start < stop and (text[start].isspace() or text[start] in INVISIBLE):
            start += 1
        while start < stop and (text[stop-1].isspace() or text[stop-1] in INVISIBLE):
            stop -= 1
        stripped = text[start:stop]
        if stripped != text:
            flags.append('invisible_edges')
            if policy.get('trim'):
                text = stripped
        if re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?[Ee][+-]?[0-9]+', stripped.translate(HALF)):
            return None, flags, 'scientific_identifier'
        if not stripped:
            return None, flags, 'missing_identifier'
        if any(char in text for char in INVISIBLE):
            flags.append('invisible_character')
    else:
        return None, flags, 'invalid_identifier'
    if width:
        if not re.fullmatch(r'[0-9]+', text) or len(text) > width:
            return None, flags, 'identifier_width_mismatch'
        text = text.zfill(width)
    return text, flags, None


def format_code(index, custom):
    """Retain only explicit formats and relevant built-in display classes."""
    if custom is not None:
        return custom if isinstance(custom, str) and len(custom) <= 512 else None
    if index in (9, 10):
        return '%'
    if index in (11, 48):
        return '0E+00'
    if index in range(14, 37) or index in range(45, 48) or index in range(50, 59):
        return 'ymd'
    if index in (5, 6, 7, 8, 41, 42, 43, 44):
        return None
    return '' if index in range(50) else None


def read_styles(package, links, parse, namespace, relation, resolve):
    """Use only internal styles from the checked package. Unknown references stay uncertain."""
    refs = [link for link in links if link.get('Type') == relation+'/styles']
    require(len(refs) <= 1, 'Ambiguous workbook styles')
    if not refs:
        return {'0': ''}
    styles = parse(package.read(resolve(refs[0])))
    require(styles.tag == namespace+'styleSheet' and len(styles.findall(namespace+'cellXfs')) == 1, 'Invalid workbook styles')
    custom = {}
    for item in styles.findall(namespace+'numFmts/'+namespace+'numFmt'):
        index = item.get('numFmtId')
        require(index and index not in custom, 'Duplicate or missing number format')
        custom[index] = item.get('formatCode')
    result = {}
    for position, item in enumerate(styles.find(namespace+'cellXfs')):
        index = item.get('numFmtId', '0')
        require(item.tag == namespace+'xf' and re.fullmatch('[0-9]{1,6}', index), 'Invalid cell style')
        result[str(position)] = format_code(int(index), custom.get(index))
    return result
