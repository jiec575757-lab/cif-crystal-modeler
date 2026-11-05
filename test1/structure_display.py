"""Read final CIFs, report their parameters and draw the same saved geometry.

Rendering never standardizes, relaxes or edits the input structure. Lines in
the scene are a distance/radius illustration, not verified chemical bonds.
The Matplotlib functions avoid pyplot so they also work in headless workers.
"""
from __future__ import annotations

import colorsys
import csv
from html import escape
import itertools
import json
from pathlib import Path

import numpy as np
from pymatgen.analysis.molecule_structure_comparator import CovalentRadius
from pymatgen.core import Element
from pymatgen.io.cif import CifParser
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from scipy.spatial import ConvexHull, QhullError, cKDTree


COLORS = {
    'H': '#d8d8d8', 'C': '#555555', 'N': '#3058e8', 'O': '#ee3838',
    'F': '#69bc39', 'P': '#e79223', 'S': '#dcc626', 'Cl': '#35b54a',
    'Br': '#ad3932', 'I': '#923ca6', 'Li': '#ab62d9', 'Na': '#8861da',
    'K': '#7051c6', 'Mg': '#69b774', 'Ca': '#45ac84', 'Sr': '#2ca997',
    'Ba': '#299d80', 'Ti': '#82949d', 'Mn': '#a265b4', 'Fe': '#b87042',
    'Co': '#477bcc', 'Ni': '#45a75d', 'Cu': '#b57c45', 'Zn': '#668ec7',
    'Al': '#a0abb8', 'Si': '#c6a575', 'Sb': '#9980ae', 'Pb': '#646d8f',
}
STATUS_TEXT = {
    'success': '已通过已支持的几何约束检查；未证明实验晶相或物理稳定性。',
    'preliminary': '初步模型：含补全假设、未满足或未验证条件，请结合建模报告。',
    'unverified': '从已有 CIF 读取；未进行建模约束或物理稳定性验证。',
}
BOND_NOTE = '连线按距离与共价半径估计，仅作近邻示意，不代表已核验化学键。'
BOUNDARY_NOTE = '晶胞边界上的重复球表示周期副本；参数表的位点数按原 CIF 统计。'
OCCUPANCY_NOTE = '混合占据位点使用按比例混合的颜色，图例与参数表保留各元素占据。'
POLYHEDRON_NOTE = '多面体按所选元素的周期近邻构造凸包，保留实际畸变；跨晶胞顶点会显示周期副本。'
ANION_ELEMENTS = {'O', 'F', 'Cl', 'Br', 'I', 'S', 'Se', 'Te', 'N', 'H'}


def element_color(symbol):
    if symbol in COLORS:
        return COLORS[symbol]
    rgb = colorsys.hsv_to_rgb((Element(symbol).Z * .61803398875) % 1, .52, .82)
    return '#' + ''.join(f'{round(v * 255):02x}' for v in rgb)


def site_species(site):
    return [{'element': species.symbol, 'species': str(species), 'occupancy': float(amount)}
            for species, amount in site.species.items()]


def species_display(species, element_styles=None):
    """Label and blended color for a site, including disorder/partial occupancy."""
    ordered = sorted(species, key=lambda q: q['species'])
    label = ordered[0]['element'] if len(ordered) == 1 and abs(ordered[0]['occupancy'] - 1) < 1e-9 else ' / '.join(
        f"{s['species']}:{s['occupancy']:g}" for s in ordered)
    total = sum(s['occupancy'] for s in ordered)
    rgb = np.zeros(3)
    for s in ordered:
        color = (element_styles or {}).get(s['element'], {}).get('color', element_color(s['element']))
        rgb += np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)]) * s['occupancy'] / total
    return label, '#' + ''.join(f'{int(round(c)):02x}' for c in rgb)


def default_polyhedra_elements(structure):
    """Choose initial UI filters; users can include any element explicitly."""
    symbols = sorted(structure.composition.get_el_amt_dict())
    centers = [s for s in symbols if s not in ANION_ELEMENTS and
               not (Element(s).is_alkali or Element(s).is_alkaline)]
    if not centers:
        centers = [s for s in symbols if s not in ANION_ELEMENTS] or symbols
    neighbors = [s for s in symbols if s in ANION_ELEMENTS]
    return centers, neighbors or symbols


def normalize_view_options(structure, *, element_styles=None, bond_width=1.55,
                           show_polyhedra=False, polyhedra_centers=None, polyhedra_neighbors=None,
                           polyhedra_cutoff=None, polyhedra_opacity=.25):
    """Validate presentation choices without using them to change any geometry."""
    from matplotlib.colors import to_hex, to_rgb
    symbols = set(structure.composition.get_el_amt_dict())
    styles = {}
    for symbol, value in (element_styles or {}).items():
        if symbol not in symbols:
            raise ValueError(f'结构中没有元素 {symbol}。')
        size = float(value.get('size', 1.))
        if not np.isfinite(size) or not .1 <= size <= 5:
            raise ValueError('原子大小倍率必须在 0.1–5 之间。')
        try:
            color = to_hex(to_rgb(value.get('color', element_color(symbol))))
        except (ValueError, TypeError) as exc:
            raise ValueError(f'{symbol} 的颜色无效，请使用 #RRGGBB 或标准颜色名。') from exc
        styles[symbol] = {'size': size, 'color': color}
    width, opacity = float(bond_width), float(polyhedra_opacity)
    if not np.isfinite(width) or not .1 <= width <= 12:
        raise ValueError('键线宽度必须在 0.1–12 之间。')
    if not np.isfinite(opacity) or not 0 <= opacity <= 1:
        raise ValueError('多面体不透明度必须在 0–1 之间。')
    if polyhedra_cutoff is not None:
        polyhedra_cutoff = float(polyhedra_cutoff)
        if not np.isfinite(polyhedra_cutoff) or not .4 <= polyhedra_cutoff <= 8:
            raise ValueError('多面体距离截断必须在 0.4–8 Å 之间，或选择自动。')
    defaults = default_polyhedra_elements(structure)
    filters = []
    for value, default in zip((polyhedra_centers, polyhedra_neighbors), defaults):
        if isinstance(value, str):
            value = [value]
        values = sorted(set(default if value is None else value))
        if set(values) - symbols:
            raise ValueError('多面体元素选择包含结构中不存在的元素。')
        filters.append(values)
    return {'element_styles': styles, 'bond_width': width, 'show_polyhedra': bool(show_polyhedra),
            'polyhedra_centers': filters[0], 'polyhedra_neighbors': filters[1],
            'polyhedra_cutoff': polyhedra_cutoff, 'polyhedra_opacity': opacity}


def read_cif_text(cif_path):
    """Read the original file text, including comments, loops and line endings."""
    with Path(cif_path).expanduser().open('r', encoding='utf-8-sig', newline='') as stream:
        return stream.read()


def load_structure(cif_path):
    """Read the first data block with coordinates expanded, preserving its cell."""
    parser = CifParser(str(Path(cif_path).expanduser().resolve()), frac_tolerance=0)
    blocks = parser.as_dict()
    structures = parser.parse_structures(primitive=False)
    if not structures:
        raise ValueError('CIF 中没有可读取的晶体结构。')
    if len(structures) != 1:
        raise ValueError('CIF 包含多个结构，请先选择一个 data block。')
    return structures[0], next(iter(blocks.values()))


def structure_parameters(structure, *, declared=None, status='unverified', symprec=.01, angle_tolerance=1.):
    """JSON-safe values for the unmodified cell and every expanded atomic site."""
    if not np.isfinite(structure.frac_coords).all() or not np.isfinite(structure.lattice.matrix).all():
        raise ValueError('晶格与原子坐标必须是有限数值。')
    if not np.isfinite(symprec) or symprec <= 0 or not np.isfinite(angle_tolerance):
        raise ValueError('对称性容差必须是有限数值，symprec 必须大于 0。')
    result = {
        'formula': structure.composition.reduced_formula,
        'cell_formula': structure.composition.formula,
        'composition': {e: float(n) for e, n in structure.composition.get_el_amt_dict().items()},
        'num_sites': len(structure), 'num_atoms': float(structure.composition.num_atoms),
        'ordered': bool(structure.is_ordered),
        'lattice': dict(zip(['a', 'b', 'c', 'alpha', 'beta', 'gamma'], map(float, structure.lattice.parameters))),
        'lattice_vectors': structure.lattice.matrix.tolist(),
        'volume_A3': float(structure.volume), 'density_g_cm3': float(structure.density),
        'units': {'length': 'Å', 'angle': '°', 'volume': 'Å³', 'density': 'g/cm³'},
        'model_status': status, 'status_note': STATUS_TEXT.get(status, STATUS_TEXT['unverified']),
        'symmetry_tolerance': {'symprec_A': float(symprec), 'angle_tolerance_deg': float(angle_tolerance)},
        'declared_space_group': None, 'inferred_space_group': None,
        'sites': [], 'warnings': [], 'bond_note': BOND_NOTE, 'boundary_note': BOUNDARY_NOTE,
        'occupancy_note': OCCUPANCY_NOTE,
    }
    if declared:
        number = declared.get('_space_group_IT_number', declared.get('_symmetry_Int_Tables_number'))
        symbol = declared.get('_space_group_name_H-M_alt', declared.get('_symmetry_space_group_name_H-M'))
        try: number = int(str(number).strip())
        except (TypeError, ValueError): number = None
        result['declared_space_group'] = {'number': number, 'symbol': symbol}
    wyckoffs, groups = [None] * len(structure), [None] * len(structure)
    try:
        analyzer = SpacegroupAnalyzer(structure, symprec=symprec, angle_tolerance=angle_tolerance)
        dataset = analyzer.get_symmetry_dataset()
        result['inferred_space_group'] = {
            'number': int(analyzer.get_space_group_number()), 'symbol': analyzer.get_space_group_symbol(),
            'crystal_system': analyzer.get_crystal_system(),
        }
        wyckoffs = list(dataset.wyckoffs)
        groups = list(map(int, dataset.equivalent_atoms))
        result['num_inequivalent_sites'] = len(set(groups))
    except Exception as exc:
        result['num_inequivalent_sites'] = None
        result['warnings'].append(f'坐标对称性识别未完成: {exc}')
    for index, site in enumerate(structure):
        result['sites'].append({
            'index': index + 1, 'label': site.label, 'species': site_species(site),
            'occupancy_sum': float(sum(site.species.values())),
            'fractional': list(map(float, site.frac_coords)),
            'cartesian_A': list(map(float, site.coords)),
            'inferred_wyckoff_letter': wyckoffs[index],
            'equivalent_site_index': groups[index] + 1 if groups[index] is not None else None,
        })
    return result


def format_parameters(parameters, *, include_sites=True):
    p = parameters; lattice = p['lattice']; inferred = p['inferred_space_group']; declared = p['declared_space_group']
    lines = [f"化学式: {p['formula']}；晶胞组成: {p['cell_formula']}",
             f"状态: {p['model_status']} · {p['status_note']}",
             f"晶胞位点数: {p['num_sites']}；占据加权原子数: {p['num_atoms']:g}；有序占据: {'是' if p['ordered'] else '否'}",
             '晶格长度 (Å): ' + ', '.join(f'{key}={lattice[key]:.6f}' for key in ('a', 'b', 'c')),
             '晶格角度 (°): ' + ', '.join(f'{key}={lattice[key]:.6f}' for key in ('alpha', 'beta', 'gamma')),
             f"体积: {p['volume_A3']:.6f} Å³；密度: {p['density_g_cm3']:.6f} g/cm³",
             f"文件声明空间群: {declared['symbol']} (No. {declared['number']})" if declared else '文件声明空间群: 未提供',
             f"坐标识别空间群: {inferred['symbol']} (No. {inferred['number']})；晶系: {inferred['crystal_system']}" if inferred else '坐标识别空间群: 未完成',
             f"对称性容差: {p['symmetry_tolerance']['symprec_A']:g} Å / {p['symmetry_tolerance']['angle_tolerance_deg']:g}°",
             'Wyckoff 字母以当前晶胞/原点约定下的坐标识别结果为准。']
    if include_sites:
        lines += ['', '原子位点（最终 CIF 的展开分数坐标）:',
                  '序号  标签       元素/占据                     x           y           z      Wyckoff']
        for site in p['sites']:
            x, y, z = site['fractional']
            species = ', '.join(f"{s['species']}:{s['occupancy']:g}" for s in site['species'])
            lines.append(f"{site['index']:4d}  {site['label']:<10} {species:<26} {x:11.6f} {y:11.6f} {z:11.6f}  {site['inferred_wyckoff_letter'] or '?'}")
    lines += ['', BOND_NOTE, BOUNDARY_NOTE, OCCUPANCY_NOTE, *p['warnings']]
    return '\n'.join(lines)


def _polyhedra_scene(view, atoms, options, *, max_atoms, max_polyhedra=500):
    """Periodic coordination shells, with no imposed ideal polyhedron shape."""
    if not options['show_polyhedra']:
        return [], []
    centers, ligands = set(options['polyhedra_centers']), set(options['polyhedra_neighbors'])
    indices = [i for i, site in enumerate(view) if centers & {s['element'] for s in site_species(site)}]
    if not indices or not ligands:
        return [], ['未选择可用的多面体中心或配位元素。']
    radius = options['polyhedra_cutoff']
    if radius is None:
        radius = max(4., 1.18 * (max(CovalentRadius.radius.get(s, 1.5) for s in centers) +
                                 max(CovalentRadius.radius.get(s, 1.5) for s in ligands)))
    estimated = len(indices) * len(view) / view.volume * 4 * np.pi * radius ** 3 / 3
    if estimated > 2_000_000:
        raise ValueError('多面体近邻搜索过密，请缩小距离截断或减少中心元素。')
    shells = view.get_all_neighbors(radius, sites=[view[i] for i in indices])
    source_atoms = {}
    for atom in atoms:
        source_atoms.setdefault(atom['index'] - 1, []).append(atom)
    positions = {tuple(np.round(a['position'], 8)): i for i, a in enumerate(atoms)}
    polyhedra, warnings = [], []
    skipped, rejected, capped = 0, 0, False
    for source_index, candidates in zip(indices, shells):
        center_species = site_species(view[source_index])
        center_radius = max(CovalentRadius.radius.get(s['element'], 1.5) for s in center_species)
        selected = []
        for neighbor in sorted(candidates, key=lambda q: q.nn_distance):
            eligible = [s for s in site_species(neighbor) if s['element'] in ligands]
            if not eligible or neighbor.nn_distance < .35:
                continue
            if options['polyhedra_cutoff'] is None:
                cutoff = 1.18 * (center_radius + max(CovalentRadius.radius.get(s['element'], 1.5) for s in eligible))
                if neighbor.nn_distance > cutoff:
                    continue
            selected.append(neighbor)
        if selected and options['polyhedra_cutoff'] is None:
            # A gap-limited first shell prevents remote second shells being drawn
            # as extra vertices, while allowing a split/distorted first shell.
            selected = [n for n in selected if n.nn_distance <= selected[0].nn_distance * 1.30 + .08]
        offsets = np.array([n.coords - view[source_index].coords for n in selected])
        if len(selected) < 4 or (len(selected) and np.linalg.matrix_rank(offsets - offsets.mean(axis=0), tol=1e-7) < 3):
            skipped += 1
            continue
        if len(selected) > 32:
            raise ValueError('单个中心的近邻超过 32 个，请减小多面体距离截断。')
        try:
            hull = ConvexHull(offsets)
        except QhullError:
            skipped += 1
            continue
        if hull.volume < 1e-6 or np.any(hull.equations[:, -1] > 1e-6):
            rejected += 1
            continue
        label, color = species_display(center_species, options['element_styles'])
        for center in source_atoms[source_index]:
            if len(polyhedra) >= max_polyhedra:
                capped = True
                break
            center_position = np.array(center['position'])
            vertices = center_position + offsets
            vertex_atoms = []
            for neighbor, position in zip(selected, vertices):
                key = tuple(np.round(position, 8))
                if key not in positions:
                    if len(atoms) >= max_atoms:
                        raise ValueError('完整多面体的周期副本超出显示限额，请减少扩胞或中心元素。')
                    species = site_species(neighbor)
                    display_label, atom_color = species_display(species, options['element_styles'])
                    total = sum(s['occupancy'] for s in species)
                    atoms.append({'index': int(neighbor.index) + 1, 'label': view[int(neighbor.index)].label,
                                  'element': max(species, key=lambda q: q['occupancy'])['element'],
                                  'species': species, 'occupancy_sum': total,
                                  'position': position.tolist(), 'fractional': view.lattice.get_fractional_coords(position).tolist(),
                                  'boundary_copy': True, 'polyhedron_vertex_copy': True,
                                  'display_species': display_label, 'color': atom_color,
                                  'size_scale': sum(options['element_styles'].get(s['element'], {}).get('size', 1.) * s['occupancy'] for s in species) / total,
                                  'radius_A': sum(CovalentRadius.radius.get(s['element'], 1.5) * s['occupancy'] for s in species) / total})
                    positions[key] = len(atoms) - 1
                vertex_atoms.append(positions[key])
            polyhedra.append({'center_index': source_index + 1, 'center_label': center['label'],
                              'center_species': label, 'center_position': center_position.tolist(),
                              'center_atom': positions[tuple(np.round(center_position, 8))],
                              'coordination': len(selected), 'color': color,
                              'vertices': vertices.tolist(), 'vertex_atoms': vertex_atoms,
                              'triangles': hull.simplices.tolist(), 'volume_A3': float(hull.volume),
                              'neighbor_elements': sorted({s['element'] for n in selected for s in site_species(n) if s['element'] in ligands}),
                              'bond_lengths_A': [float(n.nn_distance) for n in selected]})
        if capped:
            break
    if skipped:
        warnings.append(f'{skipped} 个中心的近邻少于 4 个或共面，未绘制三维多面体。')
    if rejected:
        warnings.append(f'{rejected} 个中心不在近邻凸包内，未绘制多面体。')
    if capped:
        warnings.append(f'多面体显示已限制为 {max_polyhedra} 个，请减少扩胞或中心元素以完整显示。')
    if not polyhedra:
        warnings.append('当前元素与距离设置未形成三维配位多面体。')
    return polyhedra, warnings


def build_scene(structure, *, repeat=(1, 1, 1), show_bonds=True, max_atoms=3000, max_bonds=15000,
                element_styles=None, bond_width=1.55, show_polyhedra=False,
                polyhedra_centers=None, polyhedra_neighbors=None, polyhedra_cutoff=None, polyhedra_opacity=.25):
    """Cartesian scene with cell edges and explicitly marked boundary copies."""
    if len(repeat) != 3 or any(isinstance(v, bool) or not isinstance(v, (int, np.integer)) or not 1 <= v <= 6 for v in repeat):
        raise ValueError('repeat 必须是 1–6 之间的三个整数，例如 (2, 2, 2)。')
    if len(structure) * int(np.prod(repeat)) > max_atoms:
        raise ValueError(f'示意图超出 {max_atoms} 个原子的显示限额，请减少扩胞数。')
    options = normalize_view_options(structure, element_styles=element_styles, bond_width=bond_width,
        show_polyhedra=show_polyhedra, polyhedra_centers=polyhedra_centers, polyhedra_neighbors=polyhedra_neighbors,
        polyhedra_cutoff=polyhedra_cutoff, polyhedra_opacity=polyhedra_opacity)
    view = structure.copy()
    if tuple(repeat) != (1, 1, 1): view.make_supercell(list(repeat))
    atoms = []
    for index, site in enumerate(view):
        fraction = np.mod(site.frac_coords, 1.)
        fraction[np.isclose(fraction, 1., atol=1e-8, rtol=0)] = 0.
        species = site_species(site)
        main = max(species, key=lambda q: q['occupancy'])['element']
        display_label, color = species_display(species, options['element_styles'])
        total = sum(s['occupancy'] for s in species)
        for shift in itertools.product(*[(0, 1) if abs(x) < 1e-8 else (0,) for x in fraction]):
            position = fraction + np.array(shift)
            atoms.append({'index': index + 1, 'label': site.label, 'element': main, 'species': species,
                          'occupancy_sum': sum(s['occupancy'] for s in species),
                          'position': view.lattice.get_cartesian_coords(position).tolist(),
                          'fractional': position.tolist(), 'boundary_copy': any(shift),
                          'display_species': display_label, 'color': color,
                          'size_scale': sum(options['element_styles'].get(s['element'], {}).get('size', 1.) * s['occupancy'] for s in species) / total,
                          'radius_A': sum(CovalentRadius.radius.get(s['element'], 1.5) * s['occupancy'] for s in species) / total})
            if len(atoms) > max_atoms:
                raise ValueError(f'含周期边界副本后超出 {max_atoms} 个球的显示限额，请减少扩胞数。')
    corners = list(itertools.product((0, 1), repeat=3))
    edges = [[view.lattice.get_cartesian_coords(a).tolist(), view.lattice.get_cartesian_coords(b).tolist()]
             for a, b in itertools.combinations(corners, 2) if sum(x != y for x, y in zip(a, b)) == 1]
    bonds = []
    if show_bonds and atoms:
        radii = {s['element']: float(CovalentRadius.radius.get(s['element'], 1.5))
                 for atom in atoms for s in atom['species']}
        points = np.array([a['position'] for a in atoms]); tree = cKDTree(points)
        radius = max(radii.values()) * 2 * 1.18
        # Count first so a dense or oversized cell cannot allocate millions of pairs.
        if (tree.count_neighbors(tree, radius) - len(atoms)) // 2 > max_bonds * 30:
            raise ValueError('近邻连线过密，请关闭近邻连线后显示。')
        for a, b in sorted(tree.query_pairs(radius)):
            distance = float(np.linalg.norm(points[a] - points[b]))
            cutoff = max(1.18 * (radii[sa['element']] + radii[sb['element']])
                         for sa in atoms[a]['species'] for sb in atoms[b]['species'])
            if .35 <= distance <= cutoff:
                bonds.append({'a': a, 'b': b, 'distance_A': distance})
                if len(bonds) > max_bonds:
                    raise ValueError('近邻连线过多，请关闭近邻连线或减少扩胞数。')
    polyhedra, warnings = _polyhedra_scene(view, atoms, options, max_atoms=max_atoms)
    if show_bonds and polyhedra:
        existing = {tuple(sorted((q['a'], q['b']))) for q in bonds}
        for polyhedron in polyhedra:
            for vertex, distance in zip(polyhedron['vertex_atoms'], polyhedron['bond_lengths_A']):
                pair = tuple(sorted((polyhedron['center_atom'], vertex)))
                if pair not in existing:
                    bonds.append({'a': pair[0], 'b': pair[1], 'distance_A': distance, 'polyhedron_neighbor': True})
                    existing.add(pair)
                    if len(bonds) > max_bonds:
                        raise ValueError('多面体近邻连线超出限额，请关闭连线或减少扩胞。')
    return {'atoms': atoms, 'bonds': bonds, 'cell_edges': edges, 'repeat': list(map(int, repeat)),
            'original_num_sites': len(structure), 'display_num_sites': len(view),
            'boundary_copies': sum(a['boundary_copy'] for a in atoms),
            'bond_method': '0.35 Å <= distance <= 1.18*(covalent_radius_i+covalent_radius_j)',
            'bond_note': BOND_NOTE, 'boundary_note': BOUNDARY_NOTE, 'polyhedra': polyhedra,
            'polyhedron_note': POLYHEDRON_NOTE,
            'polyhedron_method': 'periodic selected-element shell; automatic: covalent cutoff and d<=1.30*d_min+0.08 Å; manual: distance cutoff; convex hull',
            'view_options': options, 'warnings': warnings}


def make_figure(structure, *, repeat=(1, 1, 1), show_bonds=True, labels=False, status='unverified', show_notes=True, **view_options):
    from matplotlib.figure import Figure
    from mpl_toolkits.mplot3d.art3d import Line3DCollection, Poly3DCollection
    scene = build_scene(structure, repeat=repeat, show_bonds=show_bonds, **view_options)
    fig = Figure(figsize=(7.8, 6.2), dpi=120, facecolor='white')
    ax = fig.add_subplot(111, projection='3d')
    ax.add_collection3d(Line3DCollection(scene['cell_edges'], colors='#64748b', linewidths=1.25))
    for polyhedron in scene['polyhedra']:
        faces = np.array(polyhedron['vertices'])[polyhedron['triangles']]
        ax.add_collection3d(Poly3DCollection(faces, facecolors=polyhedron['color'], edgecolors=polyhedron['color'],
                           linewidths=.5, alpha=scene['view_options']['polyhedra_opacity']))
    if scene['bonds']:
        segments = [[scene['atoms'][q['a']]['position'], scene['atoms'][q['b']]['position']] for q in scene['bonds']]
        ax.add_collection3d(Line3DCollection(segments, colors='#94a3b8', linewidths=scene['view_options']['bond_width'], alpha=.65))
    for symbol in sorted({a['display_species'] for a in scene['atoms']}):
        atoms = [a for a in scene['atoms'] if a['display_species'] == symbol]; xyz = np.array([a['position'] for a in atoms])
        ax.scatter(*xyz.T, s=[95 * (a['radius_A'] ** .6) * max(a['occupancy_sum'], .12) * a['size_scale'] ** 2 for a in atoms],
                   c=atoms[0]['color'], label=symbol, edgecolors='#555555', linewidths=.4, depthshade=True)
        if labels:
            for a in atoms: ax.text(*a['position'], a['label'], fontsize=7)
    xyz = np.array([a['position'] for a in scene['atoms']] + [p for edge in scene['cell_edges'] for p in edge])
    minimum = xyz.min(axis=0); maximum = xyz.max(axis=0); span = np.maximum(maximum - minimum, .1)
    for setlim, low, high, extent in zip((ax.set_xlim, ax.set_ylim, ax.set_zlim), minimum, maximum, span):
        setlim(low - .10 * extent, high + .10 * extent)
    ax.set_box_aspect(span); ax.view_init(elev=23, azim=35)
    ax.set_xlabel('X (Å)'); ax.set_ylabel('Y (Å)'); ax.set_zlabel('Z (Å)')
    ax.set_title(f"{structure.composition.reduced_formula}  |  {status}  |  {' × '.join(map(str, repeat))}", pad=12)
    ax.legend(loc='upper left', bbox_to_anchor=(-.26, 1.), fontsize=9, framealpha=.9)
    ax.grid(False)
    fig.subplots_adjust(left=0, right=.94, bottom=.20 if show_notes else .06, top=.86 if show_notes else .88)
    if show_notes:
        note = 'Distance-based lines are illustrative. Boundary atoms include periodic copies.\nGeometry is read from the saved CIF; stability is not established.'
        if scene['view_options']['show_polyhedra']:
            note += f"\nPolyhedra: {len(scene['polyhedra'])}; periodic neighbor convex hulls, including actual distortions."
        fig.text(.03, .035, note, fontsize=8, color='#475569')
    fig.cif_scene = scene
    return fig


def save_png(structure, path, **options):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    path = Path(path).expanduser().resolve(); path.parent.mkdir(parents=True, exist_ok=True)
    fig = make_figure(structure, **options)
    try:
        FigureCanvasAgg(fig)
        fig.savefig(path, dpi=170, facecolor='white')
    finally: fig.clear()
    return path


def save_html(structure, parameters, path, *, repeat=(1, 1, 1), show_bonds=True, labels=False,
              cif_text=None, **view_options):
    """Self-contained Plotly page; no server, API key or CDN is needed."""
    import plotly.graph_objects as go
    scene = build_scene(structure, repeat=repeat, show_bonds=show_bonds, **view_options)
    fig = go.Figure()
    def add_lines(segments, color, width, name):
        coordinates = [[], [], []]
        for a, b in segments:
            for i in range(3): coordinates[i] += [a[i], b[i], None]
        fig.add_trace(go.Scatter3d(x=coordinates[0], y=coordinates[1], z=coordinates[2], mode='lines',
                                 line={'color': color, 'width': width}, hoverinfo='skip', name=name, showlegend=False))
    add_lines(scene['cell_edges'], '#64748b', 4, '晶胞')
    for polyhedron in scene['polyhedra']:
        xyz = np.array(polyhedron['vertices']); triangles = np.array(polyhedron['triangles'])
        fig.add_trace(go.Mesh3d(x=xyz[:, 0], y=xyz[:, 1], z=xyz[:, 2],
            i=triangles[:, 0], j=triangles[:, 1], k=triangles[:, 2],
            color=polyhedron['color'], opacity=scene['view_options']['polyhedra_opacity'],
            name=f"{polyhedron['center_label']} · {polyhedron['coordination']} 配位",
            hoverinfo='name', showlegend=False, flatshading=True))
    if scene['bonds']:
        add_lines([[scene['atoms'][q['a']]['position'], scene['atoms'][q['b']]['position']] for q in scene['bonds']],
                  '#94a3b8', scene['view_options']['bond_width'] * 4 / 1.55, '近邻示意')
    for symbol in sorted({a['display_species'] for a in scene['atoms']}):
        atoms = [a for a in scene['atoms'] if a['display_species'] == symbol]; xyz = np.array([a['position'] for a in atoms])
        hover = [escape(a['label']) + (' · 周期边界副本' if a['boundary_copy'] else '') + '<br>' +
                 escape(', '.join(f"{s['species']} 占据 {s['occupancy']:g}" for s in a['species'])) +
                 '<br>分数坐标: ' + ', '.join(f'{v:.6f}' for v in a['fractional']) for a in atoms]
        fig.add_trace(go.Scatter3d(x=xyz[:, 0], y=xyz[:, 1], z=xyz[:, 2],
            mode='markers+text' if labels else 'markers', name=symbol,
            marker={'size': [8 * a['radius_A'] ** .3 * max(a['occupancy_sum'], .12) ** .5 * a['size_scale'] for a in atoms],
                    'color': atoms[0]['color'], 'line': {'color': '#475569', 'width': .6}},
            text=[escape(a['label']) for a in atoms] if labels else None,
            textposition='top center', hovertext=hover, hoverinfo='text'))
    fig.update_layout(height=660, margin={'l': 0, 'r': 0, 't': 25, 'b': 0}, paper_bgcolor='#ffffff',
        scene={'aspectmode': 'data', 'xaxis_title': 'X (Å)', 'yaxis_title': 'Y (Å)', 'zaxis_title': 'Z (Å)'})
    plot = fig.to_html(full_html=False, include_plotlyjs=True, config={'displaylogo': False}, div_id='crystal-view')
    rows = ''.join('<tr>' + ''.join(f'<td>{escape(str(v))}</td>' for v in (
        s['index'], s['label'], ', '.join(f"{q['species']}:{q['occupancy']:g}" for q in s['species']),
        *(f'{x:.7f}' for x in s['fractional']), s['inferred_wyckoff_letter'] or '?')) + '</tr>' for s in parameters['sites'])
    parameter_text = format_parameters(parameters, include_sites=False)
    options = scene['view_options']
    view_summary = f"多面体显示: {'开启' if options['show_polyhedra'] else '关闭'}；绘制 {len(scene['polyhedra'])} 个（含周期副本）。"
    if options['show_polyhedra']:
        cutoff = '自动首壳估计' if options['polyhedra_cutoff'] is None else f"{options['polyhedra_cutoff']:g} Å"
        view_summary += f" 中心: {', '.join(options['polyhedra_centers']) or '未选择'}；配位元素: {', '.join(options['polyhedra_neighbors']) or '未选择'}；截断: {cutoff}。"
    metadata = {'view_options': options, 'repeat': scene['repeat'], 'show_bonds': show_bonds, 'labels': labels,
                'polyhedra_count': len(scene['polyhedra']), 'warnings': scene['warnings'],
                'polyhedron_method': scene['polyhedron_method']}
    metadata_json = json.dumps(metadata, ensure_ascii=False, allow_nan=False).replace('<', '\\u003c')
    full_cif = ''
    if cif_text is not None:
        full_cif = ('<h2>完整 CIF 原文</h2><details><summary>展开完整文件（可选择复制）</summary>'
            '<button type="button" id="copy-cif">复制完整 CIF</button><span id="copy-status" role="status"></span>'
            f'<pre id="full-cif">{escape(cif_text)}</pre></details>'
            '<script>document.getElementById("copy-cif").addEventListener("click",async()=>{'
            'const value=document.getElementById("full-cif").textContent;'
            'try{if(!navigator.clipboard)throw new Error();await navigator.clipboard.writeText(value);}'
            'catch(e){const field=document.createElement("textarea");field.value=value;document.body.appendChild(field);'
            'field.select();const ok=document.execCommand("copy");field.remove();'
            'if(!ok){document.getElementById("copy-status").textContent=" 请在原文中全选复制。";return;}}'
            'document.getElementById("copy-status").textContent=" 已复制";});</script>')
    page = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(parameters["formula"])} 晶体结构</title>'
            '<style>body{font-family:system-ui,sans-serif;max-width:1160px;margin:24px auto;padding:0 20px;color:#172033}'
            'pre{white-space:pre-wrap;background:#f3f6fa;padding:18px;border-radius:8px;line-height:1.6}'
            'table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{border:1px solid #d8dee8;padding:7px;text-align:left}'
            'th{background:#f3f6fa}.sites{overflow:auto;max-height:520px}'
            '#full-cif{white-space:pre;overflow:auto;max-height:620px}summary,button{cursor:pointer}'
            'button{margin:12px 12px 0 0;padding:8px}#copy-status{font-size:14px}</style>'
            f'<h1>{escape(parameters["formula"])} 晶体结构与 CIF 参数</h1>'
            f'<pre>{escape(parameter_text)}</pre><p>拖动旋转，滚轮缩放；鼠标指向原子查看元素、占据及坐标。</p>' + plot +
            f'<p>{escape(view_summary)}</p><p>{escape(POLYHEDRON_NOTE)}</p>' +
            ''.join(f'<p>{escape(warning)}</p>' for warning in scene['warnings']) +
            f'<script id="cif-view-settings" type="application/json">{metadata_json}</script>' + full_cif +
            '<h2>原子位点</h2><div class="sites"><table><thead><tr><th>序号</th><th>标签</th><th>元素/占据</th>'
            '<th>x</th><th>y</th><th>z</th><th>Wyckoff 字母</th></tr></thead><tbody>' + rows + '</tbody></table></div></html>')
    path = Path(path).expanduser().resolve(); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding='utf-8')
    return path


def export_display(cif_path, output_dir=None, *, status='unverified', symprec=.01, angle_tolerance=1.,
                   repeat=(1, 1, 1), show_bonds=True, labels=False, **view_options):
    """Export all displays from a round trip of the final CIF, without rewriting it."""
    cif_path = Path(cif_path).expanduser().resolve()
    folder = Path(output_dir or cif_path.parent).expanduser().resolve(); folder.mkdir(parents=True, exist_ok=True)
    structure, declared = load_structure(cif_path)
    options = normalize_view_options(structure, **view_options)
    parameters = structure_parameters(structure, declared=declared, status=status, symprec=symprec, angle_tolerance=angle_tolerance)
    paths = {'parameters_json': folder / 'cif_parameters.json', 'parameters_text': folder / 'cif_parameters.txt',
             'sites_csv': folder / 'atom_sites.csv', 'png': folder / 'structure.png', 'html': folder / 'structure.html'}
    paths['parameters_json'].write_text(json.dumps(parameters, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    paths['parameters_text'].write_text(format_parameters(parameters) + '\n', encoding='utf-8')
    with paths['sites_csv'].open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.writer(stream); writer.writerow(['index', 'label', 'species', 'occupancy_sum', 'x', 'y', 'z', 'inferred_wyckoff_letter', 'equivalent_site_index'])
        for s in parameters['sites']:
            writer.writerow([s['index'], s['label'], ', '.join(f"{q['species']}:{q['occupancy']:g}" for q in s['species']),
                             s['occupancy_sum'], *s['fractional'], s['inferred_wyckoff_letter'], s['equivalent_site_index']])
    errors = []
    for kind, render in [('png', lambda: save_png(structure, paths['png'], status=status, repeat=repeat,
                                                show_bonds=show_bonds, labels=labels, **options)),
                         ('html', lambda: save_html(structure, parameters, paths['html'], repeat=repeat,
                                                   show_bonds=show_bonds, labels=labels,
                                                   cif_text=read_cif_text(cif_path), **options))]:
        try: render()
        except Exception as exc:
            errors.append(f'{kind} 示意图导出失败: {type(exc).__name__}: {exc}'); paths.pop(kind)
    return {'status': 'complete' if not errors else 'partial', 'cif': str(cif_path),
            'symmetry_tolerance': parameters['symmetry_tolerance'],
            'view_options': options, 'repeat': list(repeat), 'show_bonds': show_bonds, 'labels': labels,
            'files': {key: str(path) for key, path in paths.items()}, 'errors': errors,
            'scope': '从最终 CIF 回读参数与几何；不新增物理稳定性结论。'}
