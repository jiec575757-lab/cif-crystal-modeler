"""Local scope and qualifiers for factual crystal descriptions.

These rules classify what a sentence asserts. They never consult a target
structure, and a comparison motif cannot supply a coordination number.
"""
import re

from modeling_catalog import GEOMETRIES


def is_negated(text, start, end):
    """Limit negation to the current clause, resetting at a contrast.

    Keep 'neither A nor B' in one scope; 'not A but B' resets before B.
    A negative mention alone does not assert the opposite value.
    """
    prefix = re.split(r'[。;；.!?]', text[:start])[-1]
    prefix = re.split(r'\b(?:but|whereas|instead)\b|而是|但是|但|不过', prefix,
                      flags=re.I)[-1]
    prefix = re.sub(r'\bnot\s+only\b|不仅(?:仅)?|不但', '', prefix, flags=re.I)
    negative = re.search(r"\b(?:not|no(?!\.)|neither|never|without)\b|"
                         r"\b\w+n['’]t\b|rather\s+than|instead\s+of|"
                         r'不是|并非|而非|非(?=原胞|常规胞|惯用胞)|不形成|不呈|'
                         r'不采用|不用|未使用|未采用|不能视为|不能当作', prefix[-100:], re.I)
    # A list-ending comma followed by a fresh affirmative predicate starts a
    # new assertion, even when the writer omitted 'but'.
    if negative:
        remainder = prefix[negative.end() + max(0, len(prefix)-100):]
        if not re.search(r'[,，]\s*(?:(?:it|this|the\s+cell)\s+)?(?:is|uses?|采用|使用|为)\s+', remainder, re.I):
            return True
    suffix = text[end:]
    return bool(re.match(r"\s*(?:cell\s+)?(?:is|was|are|were)\s+not\s+(?:used|selected)|"
                         r'\s*(?:不采用|不使用|未使用|不适用)', suffix, re.I))


def cell_mentions(text):
    pattern = (r'\bprimitive\s+(?:cell|setting)\b|原胞|'
               r'\bconventional\s+(?:cell|setting)\b|常规胞|惯用胞')
    result = []
    for match in re.finditer(pattern, text, re.I):
        basis = 'primitive' if re.search('primitive|原胞', match[0], re.I) else 'conventional'
        result.append({'basis': basis, 'negative': is_negated(text, *match.span()),
                       'start': match.start(), 'end': match.end(), 'text': match[0]})
    return result


def geometry_mentions(text):
    """Longest overlapping aliases win, while disjoint alternatives survive."""
    hits = []
    for key, (zh, _, aliases) in GEOMETRIES.items():
        for alias in [zh, key, *aliases]:
            escaped = re.escape(alias).replace(r'\ ', r'[-\s]+')
            pattern = rf'(?<![A-Za-z]){escaped}(?![A-Za-z])' if alias.isascii() else escaped
            for match in re.finditer(pattern, text, re.I):
                hits.append({'shape': key, 'start': match.start(), 'end': match.end(), 'text': match[0]})
    selected = []
    for hit in sorted(hits, key=lambda q: (-(q['end']-q['start']), q['start'], q['shape'])):
        if not any(hit['start'] < q['end'] and hit['end'] > q['start'] for q in selected):
            selected.append(hit)
    return sorted(selected, key=lambda q: q['start'])


COMPARISON = (r'与最接近的|最接近的.*?(?:参考|理想)|相对于.*?(?:参考|理想)|'
              r'相比(?:于)?|比较(?:对象|参考|构型)|参考(?:构型|形状|多面体)|'
              r'with\s+respect\s+to|compared\s+(?:with|to)|comparison\s+(?:with|to)|'
              r'closest\s+(?:reference\s+)?(?:motif|geometry)|reference\s+(?:motif|geometry)')


def qualified_geometry(text):
    # A sharing partner's geometry is not the subject's geometry.
    text = re.split(r'\b(?:that|which)\s+shares?\b|\bshares?\s+(?:corners?|edges?|faces?)\b|'
                    r'\band (?:its|their)\b', text, flags=re.I)[0]
    comparison = re.search(COMPARISON, text, re.I)
    cutoff = comparison.start() if comparison else len(text)
    actual, reference, excluded = [], [], []
    for hit in geometry_mentions(text):
        if hit['start'] >= cutoff:
            target = reference
        elif is_negated(text, hit['start'], hit['end']):
            target = excluded
        else:
            target = actual
        if hit['shape'] not in target:
            target.append(hit['shape'])
    qualifiers = []
    if re.search(r'畸变|不规则|distort|irregular', text, re.I):
        qualifiers.append('distorted')
    if re.search(r'仅?按.*?配位数.*?(?:推|判|定)|由配位数.*?(?:推|判|定)|'
                 r'(?:assigned|inferred|estimated).*?(?:coordination number|CN)', text, re.I):
        qualifiers.append('inferred_from_coordination')
    if re.search(r'可能|或许|近似|大致|不确定|待确定|\b(?:possibly|possible|perhaps|may|might|uncertain|approximately)\b', text, re.I):
        qualifiers.append('uncertain')
    if len(actual) > 1:
        qualifiers.append('alternatives')
    irregular = bool(re.search(r'不形成(?:规则)?(?:多面体|配位多面体)|'
                               r'(?:does?\s+not|no)\s+(?:form\s+)?(?:a\s+)?regular\s+polyhedr', text, re.I))
    return {'candidates': actual, 'comparison_references': reference, 'excluded_shapes': excluded,
            'qualifiers': qualifiers, 'irregular': irregular,
            'hard_shape': actual[0] if len(actual) == 1 and not qualifiers and not irregular else None}


GRAPH_BASIS = ('CrystalNN geometric neighbours (no assigned oxidation states); '
               'maximum translation rank among periodic graph components; fallback noted in features')


def qualified_network(text, center_site=None):
    """Separate an overall dimension from a subnetwork or a label explanation."""
    mentions = []
    for dimension, pattern in [
        (3, r'三维|three[- ]dimensional|\b3D\b'),
        (2, r'二维|two[- ]dimensional|\b2D\b'),
        (1, r'一维|one[- ]dimensional|\b1D\b'),
        (0, r'零维|zero[- ]dimensional|\b0D\b|孤立单元'),
    ]:
        for match in re.finditer(pattern, text, re.I):
            mentions.append((match.start(), dimension, is_negated(text, *match.span())))
    if not mentions:
        return None
    mentions.sort()
    positive = list(dict.fromkeys(d for _, d, negative in mentions if not negative))
    excluded = list(dict.fromkeys(d for _, d, negative in mentions if negative))
    global_marker = bool(re.search(r'整体|overall|完整网络|whole\s+(?:network|structure|graph)|'
                                   r'(?:bonding|network)\s+dimensionality|化学键连通维度|整体网络', text, re.I))
    explanatory = bool(re.search(r'intercalated\s+ion|插层离子|可迁移离子.*?(?:释义|说明)|'
                                 r'术语|词义|泛指|means\b|defined\s+as|classification|分类标签|'
                                 r'不等同于|not\s+equivalent\s+to', text, re.I))
    uncertain = bool(re.search(r'可能|不确定|推测|\b(?:possibly|may|might|uncertain)\b', text, re.I))
    scope = ('annotation' if explanatory or uncertain or len(positive) != 1 else
             'local polyhedral subnetwork' if center_site and not global_marker else 'whole periodic graph')
    return {'dimensions': positive, 'excluded_dimensions': excluded, 'scope': scope,
            'center_site': center_site, 'text': text, 'validation_basis': GRAPH_BASIS,
            'reason': ('网络术语或分类说明没有指定实际邻居图，不转为整体维度硬约束' if explanatory else
                       '维度不确定或存在备选/否定，保留供核验' if uncertain or len(positive) != 1 else
                       '仅声明局部子网络，不能替代整体邻居图维度' if scope.startswith('local') else
                       '按所选邻居算法的周期图核对；不同键判据的维度可能不同')}
