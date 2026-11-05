"""Source-grounded reader for explicit crystallographic numeric records.

This grammar supplements ordinary prose. Invalid or conflicting records remain
visible to the user; a missing number is never replaced by a predicted value.
"""
from __future__ import annotations

import math
import re

LABEL = r"[A-Z][a-z]?\d+"
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
POINT = rf"(?P<site>{LABEL}) at \((?P<xyz>[^()]+)\) translated by \((?P<image>[^()]+)\)"
PREFIX = re.compile(r"^(?:Inequivalent site counts:|Site ordering:|Bond (?:range|distances) for |Shared-vertex (?:inventory:|count for )|Periodic (?:neighbor of |sharing for ))", re.I)


def is_fact_line(text):
    return bool(PREFIX.match(text.strip()))


def _triple(text, integer=False):
    parts = [p.strip() for p in text.split(',')]
    if len(parts) != 3 or any(not re.fullmatch(NUMBER, p) for p in parts):
        raise ValueError('坐标或周期平移必须有三个有限数值')
    values = [float(p) for p in parts]
    if not all(math.isfinite(p) for p in values):
        raise ValueError('非有限数值')
    if integer and any(x != int(x) for x in values):
        raise ValueError('周期平移必须为整数')
    return [int(x) for x in values] if integer else values


def _point(text, labels):
    m = re.fullmatch(POINT, text.strip())
    if not m or m['site'] not in labels:
        raise ValueError('周期记录中的位点未定义或坐标格式不完整')
    return {'site': m['site'], 'frac_coords': _triple(m['xyz']),
            'image': _triple(m['image'], integer=True)}


def read_fact_lines(doc, claims, request):
    sites = {s['label']: s for s in request['sites']}
    lists = {}

    def assign(obj, key, field, value, evidence):
        obj[key] = claims.add(field, value, [evidence], parser='facts-numeric')

    def append(key, value, evidence):
        values = lists.setdefault(key, [])
        field = f'{key}.{len(values)}'
        values.append(claims.add(field, value, [evidence], parser='facts-numeric'))

    # A primitive/input-cell multiplicity is not a conventional multiplicity.
    # Promote the full Wyckoff symbol only for the explicit conventional fact
    # format. Ordinary coordinate tables retain their original cell semantics.
    standard_facts = (request.get('cell', {}).get('basis') == 'conventional'
                      and any(ln['text'].startswith('Inequivalent site counts:') for ln in doc.lines))
    if standard_facts:
        for site in sites.values():
            if site.get('wyckoff_input'):
                site.setdefault('wyckoff', site['wyckoff_input'])
    for line in doc.lines:
        text = line['text'].strip()
        if not is_fact_line(text):
            continue
        ev = doc.line_evidence(line)
        try:
            if text.startswith('Inequivalent site counts:'):
                tail = text.split(':', 1)[1].strip().rstrip('.')
                values = {}
                for part in tail.split(','):
                    m = re.fullmatch(r'\s*([A-Z][a-z]?)\s*=\s*(\d+)\s*', part)
                    if not m or m[1] not in request['elements'] or m[1] in values:
                        raise ValueError('不等价位点数量格式或元素无效')
                    values[m[1]] = int(m[2])
                assign(request, 'inequivalent_site_counts', 'inequivalent_site_counts', values, ev)
            elif text == 'Site ordering: fully ordered.':
                assign(request, 'ordering', 'ordering', 'fully_ordered', ev)
            elif text == 'Shared-vertex inventory: complete.':
                assign(request, 'shared_vertex_counts_complete', 'shared_vertex_counts_complete', True, ev)
                lists.setdefault('shared_vertex_counts', [])
            elif text.startswith('Bond '):
                m = re.fullmatch(rf'Bond (range|distances) for ({LABEL}) to ([A-Z][a-z]?): (.+) (?:Angstrom|Å)\.', text)
                if not m or m[2] not in sites or m[3] not in request['elements']:
                    raise ValueError('键长记录缺少有效位点、元素或单位')
                site, element = sites[m[2]], m[3]
                if m[1] == 'range':
                    bounds = re.fullmatch(rf'({NUMBER})\s*-\s*({NUMBER})', m[4])
                    if not bounds:
                        raise ValueError('键长范围必须有两个正值')
                    value = [float(bounds[1]), float(bounds[2])]
                    if not 0 < value[0] <= value[1] or not all(map(math.isfinite, value)):
                        raise ValueError('键长范围无效')
                    assign(site.setdefault('bond_ranges', {}), element,
                           f'sites.{m[2]}.bond_ranges.{element}', value, ev)
                else:
                    parts = [p.strip() for p in m[4].split(',')]
                    if not parts or any(not re.fullmatch(NUMBER, p) for p in parts):
                        raise ValueError('键长分裂列表不完整')
                    values = [float(p) for p in parts]
                    if any(not math.isfinite(p) or p <= 0 for p in values):
                        raise ValueError('键长必须是有限正值')
                    groups = []
                    for d in sorted(values):
                        if groups and abs(d - groups[-1]['distance']) <= 1.e-5:
                            old = groups[-1]
                            old['distance'] = (old['distance'] * old['count'] + d) / (old['count'] + 1)
                            old['count'] += 1
                        else:
                            groups.append({'distance': d, 'count': 1})
                    assign(site.setdefault('bond_distributions', {}), element,
                           f'sites.{m[2]}.bond_distributions.{element}', groups, ev)
            elif text.startswith('Shared-vertex count for '):
                m = re.fullmatch(rf'Shared-vertex count for ({LABEL}): partner ({LABEL}); ligand ([A-Z][a-z]?); common vertices (\d+); neighboring environments (\d+)\.', text)
                if not m or m[1] not in sites or m[2] not in sites or m[3] not in request['elements']:
                    raise ValueError('共享顶点计数的位点或元素无效')
                if int(m[4]) < 1 or int(m[5]) < 1:
                    raise ValueError('共享顶点数量必须为正整数')
                append('shared_vertex_counts', {'center_site': m[1], 'partner_site': m[2],
                       'ligand': m[3], 'common_vertex_count': int(m[4]), 'count': int(m[5])}, ev)
            elif text.startswith('Periodic neighbor of '):
                m = re.fullmatch(rf'Periodic neighbor of ({LABEL}): (.+); distance ({NUMBER}) (?:Angstrom|Å)\.', text)
                if not m or m[1] not in sites or not math.isfinite(float(m[3])) or float(m[3]) <= 0:
                    raise ValueError('周期邻居记录无效')
                append('periodic_neighbors', {'center_site': m[1], 'neighbor': _point(m[2], sites),
                                              'distance': float(m[3])}, ev)
            elif text.startswith('Periodic sharing for '):
                m = re.fullmatch(rf'Periodic sharing for ({LABEL}): partner (.+); ligand ([A-Z][a-z]?); shared vertices: (.+)\.', text)
                if not m or m[1] not in sites or m[3] not in request['elements']:
                    raise ValueError('周期共享顶点记录无效')
                append('periodic_sharing', {'center_site': m[1], 'ligand': m[3],
                    'partner': _point(m[2], sites),
                    'vertices': [_point(p, sites) for p in re.split(r'\s*;\s*', m[4])]}, ev)
            else:
                raise ValueError('未支持的事实记录格式')
        except (ValueError, TypeError, OverflowError) as exc:
            request['unverified_terms'].append('数值事实未读取: ' + text + '；' + str(exc))
            claims.add('unread_numeric_fact', text, [ev], parser='facts-numeric', status='unknown')
    for key, values in lists.items():
        request[key] = values
