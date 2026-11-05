"""Public import/file/request API and saved-CIF result semantics."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cif_modeler import generate, generate_from_file, generate_from_request, load_cif, parse_description
from input_reading import STANDARD_EXAMPLE


def test_generation_uses_public_api_and_returns_final_cif_and_displays(tmp_path):
    result=generate(STANDARD_EXAMPLE,tmp_path/'model',database_dir=tmp_path/'empty_database',
                    search=False,execution='inprocess')
    assert result.status=='success'
    assert result.cif_path.is_file()
    assert result.parameters['formula']=='NaCl'
    assert result.parameters['inferred_space_group']['number']==225
    assert result.parameters['lattice']['a']==pytest.approx(5.64)
    assert all(path.is_file() for path in result.files.values())
    assert {'parameters_json','parameters_text','sites_csv','png','html'}==set(result.files)
    parsed=json.loads((result.output_dir/'report.json').read_text())
    assert parsed['display']['status']=='complete'
    edited=result.structure;edited.scale_lattice(edited.volume*2)
    assert result.structure.volume!=pytest.approx(edited.volume)


@pytest.mark.parametrize('encoding',['utf-8-sig','gb18030'])
def test_unicode_file_input_and_unknowns_are_preserved(tmp_path,encoding):
    path=tmp_path/'中文 描述.txt';path.write_bytes('化学式: NaCl\n其他信息未知。'.encode(encoding))
    result=generate_from_file(path,tmp_path/'model',search=False,execution='inprocess',
                              database_dir=tmp_path/'empty_database',export_visuals=False)
    assert result.status=='preliminary' and result.parameters['model_status']=='preliminary'
    assert 'space_group' in result.report['unknown_fields'] and not result.files


def test_request_dictionary_is_not_mutated(tmp_path):
    request=parse_description(STANDARD_EXAMPLE);before=deepcopy(request)
    result=generate_from_request(request,tmp_path/'model',database_dir=tmp_path/'empty_database',
                                 search=False,execution='inprocess',export_visuals=False)
    assert request==before and result.cif_path.is_file()


def test_old_outputs_are_never_silently_replaced(tmp_path):
    (tmp_path/'keep.txt').write_text('unchanged')
    with pytest.raises(FileExistsError,match='非空'):
        generate('NaCl',tmp_path,execution='inprocess')
    assert (tmp_path/'keep.txt').read_text()=='unchanged'


def test_existing_cif_is_unverified_not_assumed_checked():
    path=Path(__file__).resolve().parents[1]/'reference/llm_gpt6sol/Sr2MnSbO6.cif'
    result=load_cif(path)
    assert result.status=='unverified'
    assert result.parameters['inferred_space_group']['number']==225
    assert result.parameters['num_sites']==40


def test_full_cif_and_visual_options_are_exposed_by_the_library(tmp_path):
    path=Path(__file__).resolve().parents[1]/'reference/llm_gpt6sol/Sr2MnSbO6.cif'
    result=load_cif(path)
    assert result.cif_text==path.read_text(encoding='utf-8')
    options={'element_styles':{'Mn':{'size':1.7,'color':'orange'}},'bond_width':2.5,
             'show_polyhedra':True,'polyhedra_centers':['Mn'],'polyhedra_neighbors':['O']}
    figure=result.plot(**options)
    try:
        assert figure.cif_scene['polyhedra'] and {q['center_species'] for q in figure.cif_scene['polyhedra']}=={'Mn'}
        assert figure.cif_scene['view_options']['element_styles']['Mn']=={'size':1.7,'color':'#ffa500'}
    finally:figure.clear()
    report=result.export_display(tmp_path,**options)
    assert report['status']=='complete' and report['view_options']['bond_width']==2.5
    assert '完整 CIF 原文' in result.files['html'].read_text()


def test_show_reuses_exported_folder_and_notebook_embeds_real_png(tmp_path, monkeypatch):
    import IPython
    import IPython.display
    import webbrowser
    result=load_cif(Path(__file__).resolve().parents[1]/'reference/llm_gpt6sol/NaCl.cif')
    result.export_display(tmp_path/'display')
    monkeypatch.setattr(IPython,'get_ipython',lambda:None)
    opened=[]
    monkeypatch.setattr(webbrowser,'open',lambda url:opened.append(url) or True)
    path=result.show()
    assert path==tmp_path/'display/structure.html' and opened==[path.as_uri()]
    shown=[]
    monkeypatch.setattr(IPython,'get_ipython',lambda:SimpleNamespace(kernel=object()))
    monkeypatch.setattr(IPython.display,'display',shown.append)
    figure=result.show()
    try:
        assert len(shown)==1 and shown[0].data.startswith(b'\x89PNG\r\n\x1a\n')
    finally:
        figure.clear()


def test_invalid_input_and_execution_mode_raise_clear_errors(tmp_path):
    with pytest.raises(ValueError,match='非空'):parse_description('')
    with pytest.raises(ValueError,match='execution'):generate('NaCl',tmp_path,execution='thread')
    with pytest.raises(ValueError,match='on_timeout'):
        generate('NaCl',tmp_path,execution='inprocess',on_timeout=lambda job:True)


def test_real_spawn_worker_api_can_return_a_result(tmp_path):
    result=generate(STANDARD_EXAMPLE,tmp_path/'worker',database_dir=tmp_path/'empty_database',
                    search=False,execution='worker',timeout_seconds=120,export_visuals=False)
    assert result.status=='success' and result.cif_path.is_file()
    runtime=json.loads((result.output_dir/'runtime.json').read_text())
    assert runtime['status']=='complete' and not runtime['worker_alive']
