"""Geometry and occupancy must survive presentation of the final CIF."""
import hashlib
import json

import numpy as np
import pytest
from PIL import Image
from pymatgen.core import Lattice, Structure
from pymatgen.io.cif import CifWriter

from structure_display import (build_scene, element_color, export_display, load_structure, make_figure,
                               normalize_view_options, read_cif_text, structure_parameters)


def test_parameters_preserve_triclinic_cell_and_mixed_occupancy():
    structure=Structure(Lattice.from_parameters(4.2,5.3,6.4,81,94,107),
                        [{'Na':.5,'K':.5},'Cl'],[[.1,.2,.3],[.65,.75,.85]],labels=['mixed','Cl1'])
    parameters=structure_parameters(structure)
    assert parameters['num_sites']==2 and parameters['num_atoms']==2
    assert not parameters['ordered']
    assert parameters['lattice']['gamma']==pytest.approx(107)
    assert parameters['volume_A3']==pytest.approx(structure.volume)
    assert parameters['density_g_cm3']==pytest.approx(float(structure.density))
    assert parameters['sites'][0]['fractional']==pytest.approx([.1,.2,.3])
    assert {s['element']:s['occupancy'] for s in parameters['sites'][0]['species']}=={'Na':.5,'K':.5}
    json.dumps(parameters,allow_nan=False)


def test_mixed_occupancy_is_visible_in_the_scene_and_legend():
    structure=Structure(Lattice.cubic(5),[{'Na':.5,'K':.5},'Cl'],[[.1,.2,.3],[.65,.75,.85]])
    scene=build_scene(structure,show_bonds=False)
    mixed=scene['atoms'][0]
    assert 'K:0.5' in mixed['display_species'] and 'Na:0.5' in mixed['display_species']
    assert mixed['color'] not in {element_color('Na'),element_color('K')}
    figure=make_figure(structure,show_bonds=False)
    try:
        labels=[text.get_text() for text in figure.axes[0].get_legend().get_texts()]
        assert mixed['display_species'] in labels and 'Cl' in labels
    finally:
        figure.clear()


def test_scene_cell_edges_use_cartesian_triclinic_vectors_and_never_edit_input():
    structure=Structure(Lattice.from_parameters(4.2,5.3,6.4,81,94,107),['Si'],[[.1,.2,.3]])
    before=structure.as_dict()
    scene=build_scene(structure,repeat=(2,1,1),show_bonds=False)
    assert structure.as_dict()==before
    assert scene['original_num_sites']==1 and scene['display_num_sites']==2
    assert len(scene['cell_edges'])==12
    corners=np.array([p for edge in scene['cell_edges'] for p in edge])
    far_corner=np.array([2,1,1]) @ structure.lattice.matrix
    assert any(np.allclose(corner,far_corner) for corner in corners)
    assert all(np.isfinite(a['position']).all() for a in scene['atoms'])


def test_periodic_boundary_copies_do_not_change_the_reported_site_count():
    structure=Structure(Lattice.cubic(3.6),['Cu'],[[0,0,0]])
    scene=build_scene(structure)
    assert scene['original_num_sites']==1 and scene['display_num_sites']==1
    assert len(scene['atoms'])==8 and scene['boundary_copies']==7
    assert all(a['boundary_copy'] for a in scene['atoms'][1:])


@pytest.mark.parametrize('repeat',[(0,1,1),(7,1,1),(1.5,1,1),(True,1,1)])
def test_invalid_repeat_is_rejected(repeat):
    structure=Structure(Lattice.cubic(3.6),['Cu'],[[0,0,0]])
    with pytest.raises(ValueError,match='repeat'):build_scene(structure,repeat=repeat)


def test_export_reads_the_final_cif_with_its_cell_and_keeps_the_cif_unchanged(tmp_path):
    structure=Structure.from_spacegroup(225,Lattice.cubic(5.64),['Na','Cl'],[[0,0,0],[.5,0,0]])
    cif=tmp_path/'model.cif';cif.write_text(str(CifWriter(structure)),encoding='utf-8')
    before=hashlib.sha256(cif.read_bytes()).hexdigest()
    result=export_display(cif,status='preliminary')
    assert result['status']=='complete' and not result['errors']
    assert hashlib.sha256(cif.read_bytes()).hexdigest()==before
    parameters=json.loads((tmp_path/'cif_parameters.json').read_text())
    assert parameters['model_status']=='preliminary'
    assert parameters['declared_space_group']['number']==1
    assert parameters['inferred_space_group']['number']==225
    assert parameters['num_sites']==8
    with Image.open(tmp_path/'structure.png') as img:
        assert img.format=='PNG' and img.width>800 and img.height>600
    html=(tmp_path/'structure.html').read_text()
    assert 'crystal-view' in html and 'plotly.js' in html
    assert '<script src=' not in html
    assert '初步模型' in html and 'Na' in html and 'Wyckoff' in html


def test_display_reader_does_not_snap_saved_coordinates_to_ideal_fractions(tmp_path):
    structure=Structure(Lattice.from_parameters(4.2,5.3,6.4,81,94,107),
                        ['Li','O'],[[.33332,.20001,.14284],[.7,.8,.9]])
    cif=tmp_path/'fractional.cif';cif.write_text(str(CifWriter(structure)),encoding='utf-8')
    loaded,_=load_structure(cif)
    assert np.allclose(loaded.frac_coords,structure.frac_coords,atol=1e-10,rtol=0)


def test_render_error_does_not_delete_parameters_or_cif(tmp_path,monkeypatch):
    import structure_display
    cif=tmp_path/'model.cif';cif.write_text(str(CifWriter(Structure(Lattice.cubic(3.6),['Cu'],[[0,0,0]]))))
    def fail(*args,**kwargs):raise RuntimeError('test rendering failure')
    monkeypatch.setattr(structure_display,'save_png',fail)
    result=export_display(cif)
    assert result['status']=='partial' and result['errors']
    assert 'png' not in result['files'] and 'html' in result['files']
    assert cif.is_file() and (tmp_path/'cif_parameters.json').is_file()


def test_periodic_tetrahedra_and_octahedra_use_actual_coordinates():
    zn_s=Structure.from_spacegroup(216,Lattice.cubic(5.4),['Zn','S'],[[0,0,0],[.25,.25,.25]])
    scene=build_scene(zn_s,show_polyhedra=True)
    assert scene['polyhedra'] and {p['coordination'] for p in scene['polyhedra']}=={4}
    from pathlib import Path
    sr,_=load_structure(Path(__file__).resolve().parents[1]/'reference/llm_gpt6sol/Sr2MnSbO6.cif')
    scene=build_scene(sr,show_polyhedra=True)
    assert {p['center_species'] for p in scene['polyhedra']}=={'Mn','Sb'}
    assert {p['coordination'] for p in scene['polyhedra']}=={6}
    assert len({p['center_index'] for p in scene['polyhedra']})==8


def shell_structure(offsets):
    lattice=Lattice.from_parameters(12,13,14,81,94,107)
    center=np.array([.96,.92,.91])
    positions=[center]+[(center+lattice.get_fractional_coords(offset))%1 for offset in offsets]
    return Structure(lattice,['Zn']+['S']*len(offsets),positions)


def test_triclinic_boundary_polyhedron_is_complete_and_distortion_is_preserved():
    offsets=np.array([[2.,0,0],[-2.1,0,0],[0,2.15,0],[0,-2.2,0],[0,0,1.95],[0,0,-2.05]])
    structure=shell_structure(offsets);before=structure.as_dict()
    scene=build_scene(structure,show_polyhedra=True)
    assert len(scene['polyhedra'])==1 and structure.as_dict()==before
    poly=scene['polyhedra'][0]
    assert poly['coordination']==6 and len(poly['triangles'])==8
    actual=np.array(poly['vertices'])-poly['center_position']
    assert all(any(np.allclose(point,offset) for point in actual) for offset in offsets)
    assert sorted(poly['bond_lengths_A'])==pytest.approx(sorted(np.linalg.norm(offsets,axis=1)))
    assert any(a.get('polyhedron_vertex_copy') for a in scene['atoms'])
    assert scene['original_num_sites']==7 and scene['display_num_sites']==7
    for index,point in zip(poly['vertex_atoms'],poly['vertices']):
        assert np.allclose(scene['atoms'][index]['position'],point)


@pytest.mark.parametrize('offsets',[
    [[2,0,0],[-2,0,0]],[[2,0,0],[-1,1.7,0],[-1,-1.7,0]],
    [[2,0,0],[-2,0,0],[0,2,0],[0,-2,0]],
])
def test_two_three_and_planar_neighbors_do_not_become_3d_polyhedra(offsets):
    scene=build_scene(shell_structure(offsets),show_polyhedra=True)
    assert not scene['polyhedra'] and scene['warnings']


def test_filters_and_manual_cutoff_control_the_shell():
    s=shell_structure([[2,0,0],[-2,0,0],[0,2,0],[0,-2,0],[0,0,2],[0,0,-2]])
    assert not build_scene(s,show_polyhedra=True,polyhedra_centers=[])['polyhedra']
    assert not build_scene(s,show_polyhedra=True,polyhedra_neighbors=['Zn'])['polyhedra']
    assert not build_scene(s,show_polyhedra=True,polyhedra_cutoff=1.9)['polyhedra']
    assert build_scene(s,show_polyhedra=True,polyhedra_cutoff=2.01)['polyhedra'][0]['coordination']==6


@pytest.mark.parametrize('options',[
    {'element_styles':{'Zn':{'size':0}}}, {'element_styles':{'Zn':{'size':float('nan')}}},
    {'element_styles':{'Zn':{'color':'invalid color'}}}, {'element_styles':{'Cu':{'size':1}}},
    {'bond_width':0}, {'bond_width':float('inf')}, {'polyhedra_cutoff':9},
    {'polyhedra_opacity':1.1}, {'polyhedra_centers':['Cu']},
])
def test_bad_display_options_are_rejected(options):
    with pytest.raises(ValueError):normalize_view_options(shell_structure([[2,0,0]]),**options)


def test_atom_diameter_color_and_line_width_reach_the_matplotlib_artists():
    from mpl_toolkits.mplot3d.art3d import Line3DCollection
    structure=Structure.from_spacegroup(216,Lattice.cubic(5.4),['Zn','S'],[[0,0,0],[.25,.25,.25]])
    baseline=make_figure(structure)
    custom=make_figure(structure,element_styles={'Zn':{'size':2,'color':'#123456'}},bond_width=3.5)
    try:
        a=next(c for c in baseline.axes[0].collections if c.get_label()=='Zn')
        b=next(c for c in custom.axes[0].collections if c.get_label()=='Zn')
        assert np.allclose(b.get_sizes(),a.get_sizes()*4)
        assert np.allclose(b.get_facecolor()[0,:3],np.array([0x12,0x34,0x56])/255)
        lines=[c for c in custom.axes[0].collections if isinstance(c,Line3DCollection)]
        assert lines[1].get_linewidths()==pytest.approx([3.5])
    finally:baseline.clear();custom.clear()


def test_complete_cif_and_shared_options_survive_html_export(tmp_path):
    from html import escape, unescape
    import re
    s=shell_structure([[2,0,0],[-2,0,0],[0,2,0],[0,-2,0],[0,0,2],[0,0,-2]])
    cif=tmp_path/'model.cif'
    text='# Original comment: <script>alert("test")</script> & symmetry\r\n'+str(CifWriter(s))
    cif.write_bytes(text.encode('utf-8'));digest=hashlib.sha256(cif.read_bytes()).hexdigest()
    assert read_cif_text(cif)==text
    options={'element_styles':{'Zn':{'size':1.8,'color':'#ff8800'}},'bond_width':3,
             'show_polyhedra':True,'polyhedra_cutoff':2.1,'polyhedra_opacity':.4}
    report=export_display(cif,tmp_path/'display',labels=True,**options)
    assert report['status']=='complete' and report['view_options']['element_styles']['Zn']['size']==1.8
    html=(tmp_path/'display/structure.html').read_text()
    raw=re.search(r'<pre id="full-cif">(.*?)</pre>',html,re.S).group(1)
    assert unescape(raw).replace('\r\n','\n')==text.replace('\r\n','\n')
    assert escape('<script>alert("test")</script>') in raw and '<script>alert("test")</script>' not in html
    metadata=json.loads(re.search(r'<script id="cif-view-settings" type="application/json">(.*?)</script>',html,re.S).group(1))
    assert metadata['polyhedra_count']==1 and metadata['labels'] is True
    assert metadata['view_options']==report['view_options']
    assert '"type":"mesh3d"' in html and '"opacity":0.4' in html and '"color":"#ff8800"' in html
    assert hashlib.sha256(cif.read_bytes()).hexdigest()==digest
