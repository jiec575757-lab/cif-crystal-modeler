"""Conservative global crystal-system extraction and template compatibility.

Local coordination words are not crystal-system declarations.  A prototype
family may have a supported distorted variant; its fixed template must not
silently override an explicit space group or crystal system.
"""
import re
from functools import lru_cache

from pymatgen.symmetry.groups import SpaceGroup


SYSTEM_NAMES = {
    'triclinic': '三斜', 'monoclinic': '单斜', 'orthorhombic': '正交',
    'tetragonal': '四方', 'trigonal': '三方', 'hexagonal': '六方', 'cubic': '立方',
}
_ALIASES = {**{key: key for key in SYSTEM_NAMES},
            **{value: key for key, value in SYSTEM_NAMES.items()},
            '斜方': 'orthorhombic', 'rhombohedral': 'trigonal', '菱方': 'trigonal'}
_ENGLISH = '|'.join(key for key in _ALIASES if key.isascii())
_CHINESE = '|'.join(key for key in _ALIASES if not key.isascii())
_SYSTEM = rf'(?:\b(?:{_ENGLISH})\b|{_CHINESE})'
WARNING_PREFIX = 'INCONSISTENT: 晶体学一致性: '


def normalize_crystal_system(value):
    if value is None or str(value).lower().strip() in {'', 'unknown', '未知', '?'}:
        return None
    value = re.sub(r'\s*(?:crystal\s+system|晶系)\s*', '', str(value), flags=re.I).strip().lower()
    if value not in _ALIASES:
        raise ValueError('无法识别晶系: ' + value)
    return _ALIASES[value]


def extract_crystal_systems(text):
    """Return only grounded global declarations, with normalized-text spans."""
    patterns = [
        rf'(?:crystal\s+system|晶系)\s*(?:[:=]|is\b|为|是|属于)?\s*(?P<system>{_SYSTEM})',
        rf'(?P<system>{_SYSTEM})\s*(?:crystal\s+system|晶系)',
        rf'(?P<system>{_SYSTEM})(?P<bridge>[^.;。；\n]{{0,65}}?)(?:space\s*group|空间群)',
    ]
    records = []
    for pattern in patterns:
        for match in re.finditer(rf'(?=(?P<declaration>{pattern}))', text, re.I):
            # "cubic coordination ... space group" and "hexagonal setting"
            # describe a local environment/basis, not the global system.
            bridge = match.groupdict().get('bridge') or ''
            if re.search(r'coordina|polyhedr|pyramid|prism|planar|setting|axes|配位|面体|棱柱|设置|轴系', bridge, re.I):
                continue
            prefix = text[max(0, match.start()-28):match.start()]
            if re.search(r'(?:\bnot|\bunlike|rather\s+than|instead\s+of|非|不是|并非|而非)\s*(?:the\s+)?$', prefix, re.I):
                continue
            start, end = match.span('system')
            if any(q['start'] == start and q['end'] == end for q in records):
                continue
            records.append({'value': normalize_crystal_system(match['system']),
                            'text': match['system'], 'start': start, 'end': end,
                            'context': match['declaration']})
    return sorted(records, key=lambda q: (q['start'], q['end']))


@lru_cache(maxsize=230)
def group_system(number):
    return SpaceGroup.from_int_number(int(number)).crystal_system


def _template_group(prototype):
    # Lazy import keeps the builder independent of the higher-level reader.
    import cif_builder
    if prototype in cif_builder.PROTOTYPES:
        return cif_builder.space_group_number(cif_builder.normalize_space_group(
            cif_builder.PROTOTYPES[prototype]['space_group']))
    if prototype and prototype.startswith('aflow:'):
        match = re.search(r'_[a-z][A-Z]\d+_(\d+)(?:_|$)', prototype[6:])
        return int(match[1]) if match else None
    return None


def update_crystallographic_consistency(request):
    """Refresh diagnostics idempotently; explicit user values are retained."""
    r = request
    r['warnings'] = [w for w in r['warnings'] if not w.startswith(WARNING_PREFIX)]
    records = extract_crystal_systems(r.get('normalized_text') or r.get('original_text') or '')
    system = normalize_crystal_system(r.get('crystal_system'))
    if records:
        system = records[0]['value']
    r['crystal_system'] = system
    r['crystal_system_evidence'] = records
    checks = []

    def check(name, expected, actual, message, match=None):
        match = expected == actual if match is None else bool(match)
        checks.append({'constraint': name, 'match': match,
                       'expected': expected, 'actual': actual,
                       'message': '条件一致。' if match else message})
        if not match:
            r['warnings'].append(WARNING_PREFIX + message)

    for record in records[1:]:
        check('multiple_crystal_systems', system, record['value'],
              '原文声明了不同晶系，保留第一个并记录冲突。')
    sg = r.get('space_group')
    # Repeated descriptions can declare more than one group. Preserve the
    # selected first value, but do not silently accept the later contradiction.
    import cif_builder
    try:
        _, declarations = cif_builder.extract_space_group(
            r.get('normalized_text') or r.get('original_text') or '', check_consistency=False)
    except ValueError:
        declarations = []
    for declaration in declarations:
        values = []
        if declaration.get('symbol'):
            values.append(cif_builder.space_group_number(declaration['symbol']))
        if declaration.get('number') is not None:
            values.append(declaration['number'])
        for number in dict.fromkeys(values):
            if sg and number != sg:
                check('multiple_space_group_declarations', sg, number,
                      f'空间群声明存在冲突：保留 {sg}，原文另有 {number}；需核对原文。')
    r['space_group_declarations'] = declarations
    if system and sg:
        actual = group_system(sg)
        check('space_group_crystal_system', system, actual,
              f'明示{SYSTEM_NAMES[system]}晶系与空间群 {sg} 的{SYSTEM_NAMES[actual]}晶系不一致。')

    prototype = r.get('prototype')
    prototype_source = r.get('prototype_source')
    if prototype_source is None and prototype:
        inferred_warning = any('was inferred as a candidate from formula/space group'
                               in warning for warning in r.get('base_spec', {}).get('warnings', []))
        prototype_source = 'inferred_candidate' if inferred_warning else 'explicit'
    construction = prototype
    template = _template_group(prototype)
    variant = None
    text = r.get('normalized_text') or r.get('original_text') or ''
    # The text word "perovskite" can name a family. The keyword catalogue's
    # "perovskite" choice explicitly names the cubic template.
    generic_perovskite = (prototype == 'perovskite' and r.get('input_mode') == 'text'
                          and not re.search(r'(?:cubic|立方)\s*[)）-]?\s*(?:perovskite|钙钛矿)', text, re.I))
    if generic_perovskite and (sg == 62 or sg is None and system == 'orthorhombic'):
        construction = 'orthorhombic_perovskite'
        template = 62
        variant = '正交钙钛矿族变体；采用 Pnma 模板作为待检验候选，未改写输入空间群。'
    elif prototype == 'zincblende' and sg == 160:
        # Existing analytic polar distortion along [111], tested by CuCl.
        template = 160
        variant = '采用沿 [111] 极性位移的 R3m 闪锌矿畸变构造。'

    if template and prototype_source != 'inferred_candidate':
        if sg:
            check('prototype_space_group', template, sg,
                  f'原型 {prototype} 的当前构造模板为空间群 {template}，与输入空间群 {sg} 不兼容；不能只凭同计量验收。')
        if system:
            expected_system = group_system(template)
            check('prototype_crystal_system', system, expected_system,
                  f'明示{SYSTEM_NAMES[system]}晶系与原型 {prototype} 当前模板的{SYSTEM_NAMES[expected_system]}晶系不一致。')
    r['crystallographic_consistency'] = {
        'passed': all(q['match'] for q in checks), 'checks': checks,
        'construction_prototype': construction, 'template_space_group': template,
        'prototype_source': prototype_source,
        'template_crystal_system': group_system(template) if template else None,
        'supported_variant': variant,
        'scope': '核对明示晶系、空间群和原文明示的原型模板；推测原型只作为构造候选，不作硬约束。',
    }
    return r['crystallographic_consistency']
