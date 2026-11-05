"""Local Crystal Toolkit WebGL viewer of the saved, unchanged CIF geometry.

CrystalNN constructs a periodic neighbour graph. Crystal Toolkit Scene objects
and its dash-mp-components renderer draw it. No MP account, HTTP API, structure
standardization, relaxation or regeneration is involved. Existing Matplotlib /
offline Plotly exporters remain independent of these optional dependencies.
"""
from __future__ import annotations

import atexit
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import itertools
import threading
import uuid
import warnings

import numpy as np

from structure_display import (build_scene, element_color, format_parameters,
    normalize_view_options, site_species, species_display, STATUS_TEXT)


INSTALL_HELP = ('Crystal Toolkit 查看器尚未安装。请在运行本程序的 Python 环境执行：\n'
                'python -m pip install -r requirements-viewer.txt\n'
                '或在源码目录执行：python -m pip install ".[viewer]"\n'
                'PNG 和离线 HTML 导出仍可使用。')
_handles = []


def _dependencies():
    try:
        from crystal_toolkit.core.scene import Scene, Spheres, Cylinders, Surface, Lines, Label
        import dash
        from dash_mp_components import CrystalToolkitScene
    except ImportError as exc:
        raise RuntimeError(INSTALL_HELP) from exc
    return Scene, Spheres, Cylinders, Surface, Lines, Label, dash, CrystalToolkitScene


def _jsonable(value):
    """Convert Scene JSON values to plain JSON primitives for the WebGL renderer."""
    if isinstance(value, np.ndarray):
        return [_jsonable(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _neighbor_graph(structure):
    from pymatgen.analysis.graphs import StructureGraph
    from pymatgen.analysis.local_env import CrystalNN
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        graph = StructureGraph.from_local_env_strategy(structure.copy(), CrystalNN())
    return graph, sorted({str(w.message) for w in caught})


def _graph_scene(structure, options, repeat, show_bonds, graph):
    """Use one periodic graph for bonds and polyhedra, including image vertices."""
    from scipy.spatial import ConvexHull, QhullError
    # This also enforces the existing repeat and atom-count limits.
    raw = build_scene(structure, repeat=repeat, show_bonds=False, show_polyhedra=False,
                      element_styles=options['element_styles'])
    view = graph if tuple(repeat) == (1, 1, 1) else graph * list(repeat)
    atoms, bonds, polyhedra = raw['atoms'], [], []
    locations = {tuple(np.round(a['position'], 8)): i for i, a in enumerate(atoms)}
    pairs = set()
    centers, ligands = set(options['polyhedra_centers']), set(options['polyhedra_neighbors'])
    skipped = 0

    def add_neighbor(neighbor):
        position = neighbor.site.coords.tolist()
        key = tuple(np.round(position, 8))
        if key not in locations:
            if len(atoms) >= 3000:
                raise ValueError('完整周期配位超出 3000 个球的显示限额，请减少扩胞。')
            species = site_species(neighbor.site)
            label, color = species_display(species, options['element_styles'])
            atoms.append({'index': int(neighbor.index) + 1,
                'label': view.structure[neighbor.index].label,
                'position': position, 'fractional': neighbor.site.frac_coords.tolist(),
                'species': species, 'display_species': label, 'color': color,
                'boundary_copy': True})
            locations[key] = len(atoms) - 1
        return locations[key]

    # Add one complete neighbour shell to the displayed cell; do not recursively
    # follow the added images, which would expand a periodic network forever.
    for center_atom, atom in enumerate(list(atoms)):
        index = atom['index'] - 1
        image = np.rint(np.array(atom['fractional']) - view.structure[index].frac_coords).astype(int)
        neighbors = view.get_connected_sites(index, jimage=tuple(map(int, image)))
        selected = []
        for neighbor in neighbors:
            elements = {s['element'] for s in site_species(neighbor.site)}
            if show_bonds:
                target = add_neighbor(neighbor)
                pair = tuple(sorted((center_atom, target)))
                if pair not in pairs:
                    pairs.add(pair)
                    bonds.append({'a': pair[0], 'b': pair[1], 'distance_A': float(neighbor.dist)})
                    if len(bonds) > 15000:
                        raise ValueError('近邻连线超出 15000 条，请减少扩胞或关闭连线。')
            if ligands & elements:
                selected.append(neighbor)
        if not options['show_polyhedra'] or not centers & {s['element'] for s in atom['species']}:
            continue
        points = np.array([n.site.coords for n in selected])
        if len(points) < 4 or np.linalg.matrix_rank(points - points.mean(axis=0), tol=1e-7) < 3:
            skipped += 1
            continue
        if len(points) > 32:
            raise ValueError('单个多面体超过 32 个顶点，请使用距离模式并减小截断。')
        try:
            hull = ConvexHull(points)
        except QhullError:
            skipped += 1
            continue
        if hull.volume < 1e-6 or np.any(hull.equations[:, :3] @ np.array(atom['position']) + hull.equations[:, 3] > 1e-6):
            skipped += 1
            continue
        if len(polyhedra) >= 500:
            raise ValueError('多面体超过 500 个，请减少扩胞或中心元素。')
        vertex_atoms = [add_neighbor(n) for n in selected]
        polyhedra.append({'center_label': atom['label'], 'center_species': atom['display_species'],
            'center_position': atom['position'], 'coordination': len(points),
            'vertices': points.tolist(), 'triangles': hull.simplices.tolist(),
            'vertex_atoms': vertex_atoms, 'color': atom['color'],
            'bond_lengths_A': [float(n.dist) for n in selected]})
    raw.update(bonds=bonds, polyhedra=polyhedra,
        boundary_copies=sum(bool(a['boundary_copy']) for a in atoms),
        view_options=options, bond_method='CrystalNN periodic graph')
    if skipped:
        raw['warnings'].append(f'{skipped} 个中心配位不足、共面或不在凸包内，未画三维多面体。')
    return raw


def build_crystal_scene(structure, *, repeat=(1, 1, 1), show_bonds=True, labels=False,
                        show_polyhedra=True, neighbor_method='crystalnn', _graph=None,
                        **view_options):
    """Return (Crystal Toolkit scene JSON, geometry/diagnostic metadata).

    A failed CrystalNN search falls back visibly to the existing distance
    method. A manual polyhedron cutoff explicitly selects distance mode.
    Input structures and CIF files are never mutated.
    """
    Scene, Spheres, Cylinders, Surface, Lines, Label, _, _ = _dependencies()
    if neighbor_method not in {'crystalnn', 'distance'}:
        raise ValueError('neighbor_method 应为 crystalnn 或 distance。')
    options = normalize_view_options(structure, show_polyhedra=show_polyhedra, **view_options)
    messages = []
    method = 'distance' if options['polyhedra_cutoff'] is not None else neighbor_method
    if options['polyhedra_cutoff'] is not None and neighbor_method != 'distance':
        messages.append('已设置手动截断，本次多面体按距离模式显示。')
    if method == 'crystalnn':
        try:
            graph, notices = _graph if _graph is not None else _neighbor_graph(structure)
        except Exception as exc:
            method = 'distance'
            messages.append(f'CrystalNN 未能确定近邻，已改用距离估计：{type(exc).__name__}: {exc}')
        else:
            messages.extend(notices)
            raw = _graph_scene(structure, options, repeat, show_bonds, graph)
    if method == 'distance':
        raw = build_scene(structure, repeat=repeat, show_bonds=show_bonds, **options)
    messages.extend(raw['warnings'])
    if options['show_polyhedra'] and not raw['polyhedra']:
        messages.append('当前近邻与元素设置没有形成三维配位多面体，可调整中心、配体或距离模式。')
    atoms, bonds, surfaces, outlines, text = [], [], [], [], []
    # Uniform 0.45 Å markers keep faces and connections legible; per-element
    # multipliers change markers only, never geometry or neighbour detection.
    for atom in raw['atoms']:
        tooltip = (f"{atom['label']} | {atom['display_species']}\n"
                   '分数坐标: ' + ', '.join(f'{x:.5f}' for x in atom['fractional']) +
                   ('\n周期副本' if atom['boundary_copy'] else ''))
        start = 0.
        for species in atom['species']:
            style = options['element_styles'].get(species['element'], {})
            occupancy = species['occupancy']
            partial = len(atom['species']) > 1 or occupancy < 1 - 1e-8
            atoms.append(Spheres(positions=[atom['position']], color=style.get('color', element_color(species['element'])),
                radius=.45 * style.get('size', 1.),
                phiStart=2 * np.pi * start if partial else None,
                phiEnd=2 * np.pi * (start + occupancy) if partial else None,
                clickable=True, tooltip=tooltip, reference=str(atom['index'])))
            start += occupancy
        if labels:
            text.append(Label(label=str(atom['label']), position=atom['position'], labelHover=tooltip))
    for bond in raw['bonds']:
        a, b = (raw['atoms'][bond[key]] for key in ('a', 'b'))
        middle = ((np.array(a['position']) + b['position']) / 2).tolist()
        for atom in (a, b):
            bonds.append(Cylinders(positionPairs=[[atom['position'], middle]], color=atom['color'],
                radius=.10 * options['bond_width'] / 1.55,
                tooltip=f"{a['label']} – {b['label']}: {bond['distance_A']:.3f} Å"))
    for poly in raw['polyhedra']:
        points = np.array(poly['vertices'])
        triangles = np.array(poly['triangles'])
        surfaces.append(Surface(positions=points[triangles.ravel()].tolist(), color=poly['color'],
            opacity=options['polyhedra_opacity'], show_edges=False))
        # Omit coplanar triangulation diagonals: outline the physical faces.
        edges = {}
        for triangle in triangles:
            vertices = points[triangle]
            normal = np.cross(vertices[1] - vertices[0], vertices[2] - vertices[0])
            normal /= np.linalg.norm(normal)
            for a, b in itertools.combinations(triangle, 2):
                edges.setdefault(tuple(sorted((int(a), int(b)))), []).append(normal)
        for (a, b), normals in edges.items():
            if len(normals) == 1 or abs(np.dot(normals[0], normals[1])) < 1 - 1e-6:
                outlines.append(Cylinders(positionPairs=[[points[a].tolist(), points[b].tolist()]],
                    color=poly['color'], radius=.018,
                    tooltip=f"{poly['center_label']}，{poly['coordination']} 配位"))
    matrix = np.array(structure.lattice.matrix) * np.array(repeat)[:, None]
    origin = (-matrix.sum(axis=0) / 2).tolist()
    # The WebGL renderer applies translations to child scenes, as in Crystal
    # Toolkit's own structure renderable. The top-level origin is axis metadata.
    groups = [Scene(name='atoms', contents=atoms, origin=origin),
              Scene(name='bonds', contents=bonds, origin=origin),
              Scene(name='polyhedra', contents=surfaces + outlines, origin=origin),
              Scene(name='unit_cell', origin=origin,
                    contents=[Lines(positions=[p for edge in raw['cell_edges'] for p in edge],
                    color='#455468', linewidth=2.)]), Scene(name='labels', contents=text, origin=origin)]
    from crystal_toolkit.renderables.lattice import _axes_from_lattice
    groups.append(_axes_from_lattice(structure.lattice))
    scene = Scene(name='CIF structure', contents=groups, origin=origin, lattice=matrix.tolist()).to_json()
    # The toolkit's lattice axes include NumPy arrays. Return ordinary JSON
    # values so callers do not need Dash's custom encoder to use this scene.
    scene = _jsonable(scene)
    raw['warnings'] = list(dict.fromkeys(messages))
    raw['neighbor_method'] = method
    raw['polyhedron_counts'] = dict(Counter(f"{p['center_species']}: {p['coordination']} 配位" for p in raw['polyhedra']))
    return scene, raw


def _scene_summary(raw):
    counts = '；'.join(f'{kind} × {count}' for kind, count in raw['polyhedron_counts'].items()) or '无三维多面体'
    return (f"近邻方法：{raw['neighbor_method']}；原 CIF {raw['original_num_sites']} 个位点；"
            f"显示晶胞 {raw['display_num_sites']} 个位点，周期副本 {raw['boundary_copies']} 个；"
            f"多面体 {len(raw['polyhedra'])} 个（{counts}）。\n"
            '多面体保留实际畸变，顶点包含跨晶胞近邻。连线是算法估计的近邻，不代表化学键或稳定性已核验。' +
            ('\n提示：' + '；'.join(raw['warnings']) if raw['warnings'] else ''))


def _initial_camera(raw):
    """Oblique camera only: leave the saved coordinates and lattice untouched."""
    from scipy.spatial.transform import Rotation
    direction = np.array([1.25, .85, 1.65])
    direction /= np.linalg.norm(direction)
    right = np.cross([0., 1., 0.], direction)
    right /= np.linalg.norm(right)
    up = np.cross(direction, right)
    quaternion = Rotation.from_matrix(np.column_stack([right, up, direction])).as_quat()
    points = np.array([atom['position'] for atom in raw['atoms']])
    distance = max(float(np.linalg.norm(np.ptp(points, axis=0))), 10.)
    return {'position':dict(zip('xyz', (direction * distance).tolist())),
            'quaternion':dict(zip('xyzw', quaternion.tolist())), 'zoom':4.}


def create_viewer_app(structure, *, parameters=None, cif_text='', status='unverified',
                      repeat=(1, 1, 1), show_bonds=True, labels=False, show_polyhedra=True,
                      neighbor_method='crystalnn', **view_options):
    """Build a local Dash app; graph work is cached per viewer, not globally."""
    *_, dash, CrystalToolkitScene = _dependencies()
    from dash import dcc, html, Input, Output, State, no_update
    source = structure.copy()
    initial = normalize_view_options(source, show_polyhedra=show_polyhedra, **view_options)

    @lru_cache(maxsize=1)
    def graph():
        return _neighbor_graph(source)

    def draw(repeats, method, **options):
        cached_graph = None
        if method == 'crystalnn' and options.get('polyhedra_cutoff') is None:
            try: cached_graph = graph()
            except Exception: pass  # build_crystal_scene reports fallback visibly.
        return build_crystal_scene(source, repeat=repeats, neighbor_method=method,
                                   _graph=cached_graph, **options)

    scene, raw = draw(repeat, neighbor_method, show_bonds=show_bonds, labels=labels, **initial)
    visibility = dict(atoms=True, bonds=show_bonds, polyhedra=show_polyhedra,
                      unit_cell=True, labels=labels)
    prefix = '/viewer/' + uuid.uuid4().hex + '/'
    app = dash.Dash(__name__, title='CIF 晶体查看器 · Crystal Toolkit',
                    url_base_pathname=prefix, serve_locally=True, update_title='更新结构图…')
    # Packaged desktop viewer always serves the retained production bundle.
    app.enable_dev_tools(debug=False, dev_tools_ui=False, dev_tools_props_check=False,
                         dev_tools_serve_dev_bundles=False, dev_tools_hot_reload=False)
    elements = sorted(source.composition.get_el_amt_dict())
    fields = [html.Label('近邻算法'), dcc.Dropdown(id='neighbor-method', clearable=False,
        options=[{'label':'CrystalNN（周期近邻）','value':'crystalnn'},
                 {'label':'距离 / 共价半径（与图片导出相同）','value':'distance'}], value=neighbor_method),
        html.Label('显示晶胞（a、b、c 方向）'),
        html.Div([dcc.Input(id=f'repeat-{i}', type='number', min=1, max=6, step=1, value=int(n),
                           style={'width':'28%'}) for i, n in enumerate(repeat)], style={'display':'flex','gap':'6px'}),
        dcc.Checklist(id='visible-parts', options=[{'label':label,'value':key} for key, label in
            [('atoms','原子'),('bonds','近邻连线'),('polyhedra','配位多面体'),('unit_cell','晶胞边界'),('labels','原子标签')]],
            value=['atoms','unit_cell'] + (['bonds'] if show_bonds else []) + (['polyhedra'] if show_polyhedra else []) + (['labels'] if labels else [])),
        html.H4('原子大小与颜色')]
    for i, symbol in enumerate(elements):
        style = initial['element_styles'].get(symbol, {})
        fields.append(html.Div([html.Strong(symbol, style={'width':'28px'}),
            dcc.Input(id=f'size-{i}', type='number', min=.1, max=5., step=.1, value=style.get('size',1.), style={'width':'70px'}),
            dcc.Input(id=f'color-{i}', type='text', value=style.get('color',element_color(symbol)), style={'width':'100px'})],
            style={'display':'flex','gap':'8px','alignItems':'center','marginBottom':'8px'}))
    fields += [html.Label('键粗细'), dcc.Slider(id='bond-width', min=.1, max=6, step=.1, value=initial['bond_width'], marks={1:'细',3:'中',6:'粗'}),
        html.H4('多面体'), html.Label('中心元素'), dcc.Dropdown(id='centers', options=elements, multi=True, value=initial['polyhedra_centers']),
        html.Label('配位元素'), dcc.Dropdown(id='ligands', options=elements, multi=True, value=initial['polyhedra_neighbors']),
        html.Label('手动距离截断 / Å（留空使用所选算法）'),
        dcc.Input(id='cutoff', type='number', min=.4, max=8., step=.05, value=initial['polyhedra_cutoff'], style={'width':'95%'}),
        html.Label('多面体不透明度'), dcc.Slider(id='opacity',min=0,max=1,step=.05,value=initial['polyhedra_opacity'],marks={0:'透明',.5:'半透明',1:'不透明'}),
        html.Button('应用显示设置',id='apply-view',n_clicks=0,style={'marginTop':'14px','padding':'10px','width':'100%'}),
        html.Button('关闭查看器服务',id='stop-viewer',n_clicks=0,style={'marginTop':'12px','width':'100%'})]
    legend = [html.Span(symbol, style={'background':initial['element_styles'].get(symbol,{}).get('color',element_color(symbol)),
                 'color':'white','padding':'4px 12px','borderRadius':'12px','marginRight':'8px'}) for symbol in elements]
    app.layout = html.Div([
        html.H2(source.composition.reduced_formula + ' · 晶体结构'),
        html.P(STATUS_TEXT.get(status, status), style={'color':'#805409' if status=='preliminary' else '#455468'}),
        html.Div([html.Aside(fields,style={'flex':'0 0 285px','padding':'16px','background':'#f4f7fb','borderRadius':'10px'}),
            html.Main([html.P('拖动旋转，滚轮缩放；悬停查看位点、坐标与键长。右上角可全屏或导出当前视角图片。'),
                html.Div(legend,id='element-legend',style={'padding':'8px 0'}),
                html.Div(CrystalToolkitScene(id='crystal-scene',data=scene,
                    toggleVisibility=visibility, sceneSize='100%',
                    customCameraState=_initial_camera(raw),
                    settings={'renderer':'webgl','antialias':True,'background':'#ffffff',
                              'defaultZoom':1.15,'extractAxis':True,
                              'sphereSegments':32,'cylinderSegments':16},
                    showControls=True,showExpandButton=True,showImageButton=True,
                    showExportButton=False,showPositionButton=True,axisView='SW'),
                    style={'position':'relative','height':'660px','width':'100%',
                           'border':'1px solid #dbe2ec','borderRadius':'10px','overflow':'hidden'}),
                dcc.Download(id='download-image'),
                html.Pre(_scene_summary(raw),id='scene-summary',style={'whiteSpace':'pre-wrap','lineHeight':'1.6'}),
                html.Details([html.Summary('CIF 参数与原子位点（可选择复制）'),
                    html.Pre(format_parameters(parameters) if parameters else f'{len(source)} 个位点；体积 {source.volume:.5f} Å³',style={'whiteSpace':'pre-wrap'})]),
                html.Details([html.Summary('完整 CIF 原文（可全选复制）'),
                    dcc.Textarea(id='complete-cif',value=cif_text,readOnly=True,style={'width':'100%','height':'350px','fontFamily':'monospace'})])],
                style={'flex':'1','minWidth':'0'})], style={'display':'flex','gap':'22px','alignItems':'flex-start','flexWrap':'wrap'})],
        style={'fontFamily':'sans-serif','color':'#203047','maxWidth':'1450px','margin':'auto','padding':'20px'})
    state_fields = [('neighbor-method','value'),('visible-parts','value')]
    state_fields += [(f'repeat-{i}','value') for i in range(3)]
    state_fields += [(f'{key}-{i}','value') for i in range(len(elements)) for key in ('size','color')]
    state_fields += [('bond-width','value'),('centers','value'),('ligands','value'),('cutoff','value'),('opacity','value')]

    @app.callback(Output('crystal-scene','data'),Output('crystal-scene','toggleVisibility'),
                  Output('scene-summary','children'),Output('element-legend','children'),
                  Output('crystal-scene','customCameraState'),
                  Input('apply-view','n_clicks'),*[State(key, prop) for key, prop in state_fields], prevent_initial_call=True)
    def update(_clicks, method, visible, a, b, c, *values):
        try:
            reps = (a, b, c)
            if any(v is None or isinstance(v, bool) or int(v) != v for v in reps):
                raise ValueError('显示晶胞需要三个 1–6 的整数。')
            styles = {s:{'size':values[2*i], 'color':values[2*i+1]} for i,s in enumerate(elements)}
            width, centers, ligands, cutoff, opacity = values[2*len(elements):]
            new_scene, new_raw = draw(tuple(map(int,reps)),method,show_bonds='bonds' in visible,
                labels='labels' in visible,show_polyhedra='polyhedra' in visible,element_styles=styles,
                bond_width=width,polyhedra_centers=centers or [],polyhedra_neighbors=ligands or [],
                polyhedra_cutoff=cutoff,polyhedra_opacity=opacity)
            colors = new_raw['view_options']['element_styles']
            new_legend = [html.Span(s,style={'color':colors.get(s,{}).get('color',element_color(s)),
                                          'fontWeight':'bold','marginRight':'16px'}) for s in elements]
            return (new_scene,{key:key in visible for key in ('atoms','bonds','polyhedra','unit_cell','labels')},
                    _scene_summary(new_raw),new_legend,_initial_camera(new_raw))
        except Exception as exc:
            return no_update,no_update,'显示设置未应用：'+str(exc),no_update,no_update

    @app.callback(Output('stop-viewer','children'),Input('stop-viewer','n_clicks'),prevent_initial_call=True)
    def stop(_clicks):
        handle = getattr(app, '_cif_viewer_handle', None)
        if handle is not None:
            threading.Thread(target=handle.close, daemon=True).start()
        return '服务已关闭，可以关闭此标签页。'

    @app.callback(Output('download-image','data'),
                  Input('crystal-scene','imageDataTimestamp'),
                  State('crystal-scene','imageData'), prevent_initial_call=True)
    def download_image(timestamp, image_data):
        prefix = 'data:image/png;base64,'
        if not timestamp or not isinstance(image_data, str) or not image_data.startswith(prefix):
            return no_update
        return {'content':image_data[len(prefix):],
                'filename':source.composition.reduced_formula + '-crystal.png',
                'base64':True, 'type':'image/png'}

    app.cif_scene_metadata = raw
    app.cif_url_path = prefix
    return app


@dataclass
class ViewerHandle:
    """Local service lifetime; use close() or a with block to release its port."""
    url: str
    app: object
    _server: object
    _thread: threading.Thread
    closed: bool = False

    def close(self):
        if not self.closed:
            self.closed = True
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=3)
            if self in _handles:
                _handles.remove(self)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def launch_viewer(structure, *, open_browser=True, **options):
    """Bind only to loopback on an OS-assigned port; no public network server."""
    from werkzeug.serving import WSGIRequestHandler, make_server
    class QuietHandler(WSGIRequestHandler):
        def log_request(self, *_args, **_kwargs):
            pass
    app = create_viewer_app(structure, **options)
    server = make_server('127.0.0.1', 0, app.server, threaded=True, request_handler=QuietHandler)
    thread = threading.Thread(target=server.serve_forever, name='cif-crystal-toolkit', daemon=True)
    url = f'http://127.0.0.1:{server.server_port}{app.cif_url_path}'
    handle = ViewerHandle(url, app, server, thread)
    app._cif_viewer_handle = handle
    _handles.append(handle)
    thread.start()
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    return handle


@atexit.register
def _shutdown_viewers():
    for handle in list(_handles):
        handle.close()


def main():
    import argparse
    from structure_display import load_structure, read_cif_text, structure_parameters
    parser = argparse.ArgumentParser(description='Crystal Toolkit 本地晶体查看器（不改写 CIF）')
    parser.add_argument('cif')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    structure, declared = load_structure(args.cif)
    handle = launch_viewer(structure, parameters=structure_parameters(structure, declared=declared),
        cif_text=read_cif_text(args.cif), open_browser=not args.no_browser)
    print('Crystal Toolkit: ' + handle.url, flush=True)
    try:
        while handle._thread.is_alive():
            handle._thread.join(timeout=.5)
    except KeyboardInterrupt:
        handle.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
