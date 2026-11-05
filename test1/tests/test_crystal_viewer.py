"""Periodic geometry, WebGL initialization and local viewer integration."""
import base64
import json
from pathlib import Path
import socket
from urllib.parse import urlparse
from urllib.request import urlopen

import numpy as np
import pytest
from pymatgen.analysis.graphs import StructureGraph
from pymatgen.core import Lattice, Structure

pytest.importorskip('crystal_toolkit')
import crystal_viewer as viewer


@pytest.fixture
def octahedron():
    structure = Structure(Lattice.cubic(10), ['Mn'] + ['O'] * 6,
        [[.5,.5,.5],[.7,.5,.5],[.3,.5,.5],[.5,.71,.5],
         [.5,.3,.5],[.5,.5,.72],[.5,.5,.3]])
    graph = StructureGraph.from_empty_graph(structure)
    for i in range(1, 7):
        graph.add_edge(0, i, to_jimage=(0, 0, 0))
    return structure, graph


def test_periodic_graph_preserves_distorted_geometry_and_input(octahedron):
    structure, graph = octahedron
    before = structure.as_dict()
    scene, raw = viewer.build_crystal_scene(structure, _graph=(graph, []))
    assert structure.as_dict() == before
    assert len(raw['polyhedra']) == 1
    poly = raw['polyhedra'][0]
    assert poly['coordination'] == 6
    assert sorted(poly['bond_lengths_A']) == pytest.approx([2,2,2,2,2.1,2.2])
    assert {tuple(v) for v in poly['vertices']} == {tuple(s.coords) for s in structure[1:]}
    assert len(raw['bonds']) == 6
    origin = -structure.lattice.matrix.sum(axis=0) / 2
    assert all(np.allclose(g['origin'], origin) for g in scene['contents'] if g['name'] != 'axes')
    json.dumps(scene, allow_nan=False)


def test_cross_boundary_coordination_has_all_six_vertices():
    structure = Structure.from_spacegroup(225, Lattice.cubic(5.64),
        ['Na','Cl'], [[0,0,0],[.5,0,0]])
    _, raw = viewer.build_crystal_scene(structure, polyhedra_centers=['Na'], polyhedra_neighbors=['Cl'])
    assert len(raw['polyhedra']) >= 4
    assert {p['coordination'] for p in raw['polyhedra']} == {6}
    assert raw['boundary_copies'] > 0
    assert any(np.any(np.array(p['vertices']) < -1e-6) for p in raw['polyhedra'])
    assert all(np.allclose(p['bond_lengths_A'], 2.82) for p in raw['polyhedra'])


@pytest.mark.parametrize('count', [3, 4])
def test_low_coordination_or_coplanar_shell_is_not_drawn_as_polyhedron(count):
    structure = Structure(Lattice.cubic(10), ['Mn'] + ['O'] * count,
        [[.5,.5,.5], [.7,.5,.5],[.3,.5,.5],[.5,.7,.5],[.5,.3,.5]][:count+1])
    graph = StructureGraph.from_empty_graph(structure)
    for i in range(1, count+1): graph.add_edge(0, i, to_jimage=(0,0,0))
    _, raw = viewer.build_crystal_scene(structure, _graph=(graph, []))
    assert not raw['polyhedra']
    assert any('共面' in message for message in raw['warnings'])


def test_partial_occupancy_is_not_replaced_with_full_sphere():
    structure = Structure(Lattice.cubic(10), [{'Na':.25,'K':.5}], [[.5,.5,.5]])
    scene, _ = viewer.build_crystal_scene(structure, neighbor_method='distance', show_bonds=False)
    spheres = next(g['contents'] for g in scene['contents'] if g['name'] == 'atoms')
    assert len(spheres) == 2
    assert sorted(p['phiEnd']-p['phiStart'] for p in spheres) == pytest.approx([np.pi/2, np.pi])


def test_visual_settings_change_markers_not_neighbors(octahedron):
    structure, graph = octahedron
    scene, raw = viewer.build_crystal_scene(structure, _graph=(graph, []),
        element_styles={'Mn':{'size':2,'color':'orange'}}, bond_width=3.1, polyhedra_opacity=.6)
    groups = {g['name']:g['contents'] for g in scene['contents']}
    assert any(p.get('color') == '#ffa500' and p.get('radius') == .9 for p in groups['atoms'])
    assert all(p['radius'] == pytest.approx(.2) for p in groups['bonds'])
    assert any(p.get('opacity') == .6 for p in groups['polyhedra'])
    assert raw['polyhedra'][0]['coordination'] == 6


def test_failed_crystalnn_falls_back_with_visible_reason(monkeypatch, octahedron):
    def fail(_): raise RuntimeError('deliberate neighbor failure')
    monkeypatch.setattr(viewer, '_neighbor_graph', fail)
    _, raw = viewer.build_crystal_scene(octahedron[0])
    assert raw['neighbor_method'] == 'distance'
    assert any('deliberate neighbor failure' in m for m in raw['warnings'])


def test_manual_cutoff_uses_distance_without_crystalnn(monkeypatch, octahedron):
    def fail(_): raise AssertionError('CrystalNN should not run')
    monkeypatch.setattr(viewer, '_neighbor_graph', fail)
    _, raw = viewer.build_crystal_scene(octahedron[0], polyhedra_cutoff=2.3)
    assert raw['neighbor_method'] == 'distance'
    assert len(raw['polyhedra']) == 1 and raw['polyhedra'][0]['coordination'] == 6


def components(node):
    if isinstance(node, (list, tuple)):
        for child in node: yield from components(child)
    elif hasattr(node, 'to_plotly_json'):
        yield node
        yield from components(getattr(node, 'children', None))


@pytest.fixture
def app(octahedron, monkeypatch):
    structure, graph = octahedron
    monkeypatch.setattr(viewer, '_neighbor_graph', lambda _: (graph, []))
    return viewer.create_viewer_app(structure, cif_text='# original comments\ndata_MnO6\n', status='preliminary')


def test_initial_canvas_is_visible_centered_and_contains_original_cif(app):
    items = {c.id:c for c in components(app.layout) if hasattr(c, 'id')}
    canvas = items['crystal-scene']
    assert canvas.toggleVisibility['atoms'] and canvas.toggleVisibility['polyhedra']
    assert canvas.customCameraState['quaternion']['w'] != 1
    assert items['complete-cif'].value == '# original comments\ndata_MnO6\n'
    assert items['complete-cif'].readOnly
    client = app.server.test_client()
    assert client.get(app.cif_url_path).status_code == 200
    assert client.get(app.cif_url_path + '_dash-layout').status_code == 200
    assert client.get(app.cif_url_path + '_dash-dependencies').status_code == 200
    page = client.get(app.cif_url_path).get_data(as_text=True)
    assert 'cdn.jsdelivr.net' not in page and 'unpkg.com' not in page


def post_settings(app, overrides):
    items = {c.id:c for c in components(app.layout) if hasattr(c, 'id')}
    key, entry = next((key, entry) for key, entry in app.callback_map.items() if 'scene-summary.children' in key)
    states = [{'id':s['id'], 'property':s['property'],
               'value':overrides.get(s['id'], getattr(items[s['id']], s['property']))} for s in entry['state']]
    outputs = [{'id':o.component_id, 'property':o.component_property} for o in entry['output']]
    return app.server.test_client().post(app.cif_url_path + '_dash-update-component', json={
        'output':key, 'outputs':outputs, 'inputs':[{'id':'apply-view','property':'n_clicks','value':1}],
        'state':states, 'changedPropIds':['apply-view.n_clicks']})


def test_style_callback_and_hide_controls_work(app):
    response = post_settings(app, {'size-0':1.8, 'color-0':'#ff8800',
        'visible-parts':['atoms','polyhedra','unit_cell','labels']})
    assert response.status_code == 200
    changed = response.json['response']
    assert changed['crystal-scene']['toggleVisibility']['labels']
    assert not changed['crystal-scene']['toggleVisibility']['bonds']
    assert '6 配位' in changed['scene-summary']['children']
    assert 'customCameraState' in changed['crystal-scene']


def test_invalid_settings_keep_previous_geometry(app):
    response = post_settings(app, {'repeat-0':1.5})
    assert response.status_code == 200
    changed = response.json['response']
    assert '未应用' in changed['scene-summary']['children']
    assert 'crystal-scene' not in changed


def test_png_download_callback_returns_png_payload_only(app):
    from dash import no_update
    callback = app.callback_map['download-image.data']['callback'].__wrapped__
    assert callback(None, None) is no_update
    assert callback(1, 'data:text/plain;base64,SGk=') is no_update
    content = base64.b64encode(b'\x89PNG\r\n\x1a\n').decode()
    result = callback(1, 'data:image/png;base64,' + content)
    assert result['base64'] and result['type'] == 'image/png'
    assert base64.b64decode(result['content']).startswith(b'\x89PNG')


def test_local_service_opens_and_close_releases_socket(octahedron, monkeypatch):
    structure, graph = octahedron
    monkeypatch.setattr(viewer, '_neighbor_graph', lambda _: (graph, []))
    with viewer.launch_viewer(structure, open_browser=False) as handle:
        address = urlparse(handle.url)
        assert address.hostname == '127.0.0.1'
        assert urlopen(handle.url, timeout=5).status == 200
        assert handle._thread.is_alive()
    assert handle.closed and not handle._thread.is_alive()
    with socket.socket() as connection:
        assert connection.connect_ex(('127.0.0.1', address.port)) != 0
    handle.close()


def test_public_view_forwards_final_cif_without_changing_file(monkeypatch):
    from cif_modeler import load_cif
    path = Path(__file__).resolve().parents[1] / 'reference/llm_gpt6sol/Sr2MnSbO6.cif'
    original = path.read_bytes()
    result = load_cif(path)
    captured = {}
    def launch(structure, **options):
        captured.update(options)
        assert structure == result.structure
        return 'viewer-handle'
    monkeypatch.setattr(viewer, 'launch_viewer', launch)
    assert result.view(open_browser=False, polyhedra_centers=['Mn','Sb']) == 'viewer-handle'
    assert captured['cif_text'] == result.cif_text and captured['status'] == 'unverified'
    assert captured['show_polyhedra']
    assert path.read_bytes() == original
