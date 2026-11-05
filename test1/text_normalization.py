"""Shared, conservative cleanup of decorated scientific prose.

Formatting is removed; numbers, chemical punctuation and units stay intact.
In particular a slash between tokens is meaningful (P21/c, g/cm3, O/F).
"""
import re
import unicodedata

NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"

_ORDINALS = dict(zip(
    ('first second third fourth fifth sixth seventh eighth ninth tenth '
     'eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth '
     'eighteenth nineteenth twentieth').split(), range(1, 21)))


def ordinal_site_subject(text):
    """Identify MP's numbered site subject without changing its evidence text.

    ``In the second I site, I is ...`` describes I2, not an element-wide I
    environment. The returned end offset delimits the original local clause.
    An explicit repeated element must agree; otherwise attribution is unknown.
    """
    match = re.match(
        r'^\s*(?:In|At)\s+the\s+(?P<ordinal>\w+)\s+'
        r'(?P<element>[A-Z][a-z]?)\s+site\s*[, :]\s*'
        r'(?P<repeat>[A-Z][a-z]?)\s+(?:is|has|bonds?)\b', text)
    if not match or match['element'] != match['repeat']:
        return None
    ordinal = match['ordinal'].lower()
    number = _ORDINALS.get(ordinal)
    if number is None and re.fullmatch(r'[1-9]\d*(?:st|nd|rd|th)', ordinal):
        number = int(re.match(r'\d+', ordinal)[0])
    if number is None:
        return None
    return {'label': match['element'] + str(number), 'element': match['element'],
            'ordinal': number, 'end': match.end()}


def normalize_symmetry_notation(text):
    """Translate typographic HM overbars without guessing a shorter symbol.

    MP prose sometimes attaches the combining bar to the character *before*
    the rotation number (``Pm̅3m``), instead of the number (``Pm3̅m``).
    Both renderings denote Pm-3m. Other combining marks are deliberately kept:
    the symbol reader must reject them, rather than accept a valid prefix.
    """
    text = unicodedata.normalize('NFKC', str(text))
    text = text.replace('−', '-').replace('–', '-').replace('—', '-')
    text = re.sub(r"\\(?:overline|bar)\s*(?:\{\s*([1346])\s*\}|([1346]))",
                  lambda m: '-' + (m[1] or m[2]), text)
    text = re.sub(r'([1346])[\u0304\u0305\u033f]+', r'-\1', text)
    text = re.sub(r'([PIFRABCmabcden])\s*[\u0304\u0305\u033f]+\s*([1346])',
                  r'\1-\2', text)
    return re.sub(r'--(?=[1346])', '-', text)


def clean_text(text):
    text = str(text)
    changes = []

    def replace(pattern, replacement, reason, flags=0):
        nonlocal text
        updated, count = re.subn(pattern, replacement, text, flags=flags)
        if count and updated != text:
            changes.append({'operation': reason, 'occurrences': count})
        text = updated

    replace(r"([A-Z][a-z]?)[⁰¹²³⁴⁵⁶⁷⁸⁹]*[⁺⁻]", r"\1", '分离上标价态与化学计量')
    normalized = unicodedata.normalize('NFKC', text)
    normalized = normalized.replace('−', '-').replace('–', '-').replace('—', '-')
    normalized = normalized.replace('：', ':').replace('，', ',').replace('（', '(').replace('）', ')')
    if normalized != text:
        changes.append({'operation': '统一全角、下标和标点', 'occurrences': 1})
    text = normalized
    normalized = normalize_symmetry_notation(text)
    if normalized != text:
        changes.append({'operation': '将空间群上划线写法转换为负号', 'occurrences': 1})
    text = normalized
    replace(r"(?m)^\s*#{1,6}\s*", '', '移除 Markdown 标题标记')
    replace(r"(?m)^\s*[-*•]\s+", '', '移除项目符号')
    replace(r"\*{2,}|_{2,}|`+|#+|[￥¥$]+", '', '移除强调标记和装饰字符')
    replace(r"/\*|\*/|/{2,}", ' ', '移除注释边界和重复斜线')
    # A star in a multiplication, reciprocal basis label or wildcard is not
    # automatically decorative. Isolated stars and prose emphasis are.
    replace(r"(?<![\w.])\*(?![\d.])|(?<![\d.])\*(?![\w.])", '', '移除装饰星号')
    replace(r"(?<![\w)])/(?![\w(])", ' ', '移除孤立斜线')
    replace(r"([A-Z][a-z]?)(?:\d+)?[+-](?=\s|[.,;]|$)", r"\1", '分离普通价态标记')
    replace(rf"(?<![A-Za-z0-9_.])({NUM})\s*(?:-|to|至|~)\s*({NUM})\s*(nm|pm)\b",
            lambda m: f"{float(m[1]) * (10 if m[3] == 'nm' else .01):.9g}-{float(m[2]) * (10 if m[3] == 'nm' else .01):.9g} Å",
            '长度范围换算为 Å')
    # P4_2nm is a Hermann--Mauguin symbol, not a 2 nm length. A unit
    # conversion must begin at a standalone number, never inside a symbol.
    replace(rf"(?<![A-Za-z0-9_.])({NUM})\s*(nm|pm)\b",
            lambda m: f"{float(m[1]) * (10 if m[2] == 'nm' else .01):.9g} Å", '长度换算为 Å')
    replace(r"[ \t]+", ' ', '合并多余空白')
    return text.strip(), changes


def normalize_text(text):
    return clean_text(text)[0]
