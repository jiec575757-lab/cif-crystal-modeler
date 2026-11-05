"""Grounded adapter tests, using explicit simulated outputs, not a real LLM.

Each text declares its own expected facts. Adversarial replies check that a
plausible JSON object cannot silently override symmetry or mix site counts.
"""
from copy import deepcopy
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

import llm_converter as lc
from modeling_input import parse_text

CONFIG = lc.ConverterConfig(model='local-test-double')


def fact(text, field, value, *, quote=None, **options):
    quote = quote or text.split('\n')[-1]
    data = dict(field=field, value=str(value), subject=None, target=None, ligand=None, unit=None,
                qualifier='stated', quote=quote, start=text.index(quote), end=text.index(quote)+len(quote))
    data.update(options)
    return data


def envelope(facts, **options):
    content = {'facts':facts, 'unknowns':options.pop('unknowns', []), 'notes':[]}
    return {'choices':[{'finish_reason':'stop', 'message':{'content':json.dumps(content)}, **options}]}


def convert(text, facts, **options):
    return lc.convert_description(text, config=CONFIG,
                                  transport=lambda *_:envelope(facts), **options)


def site(r, label):
    return next(q for q in r['sites'] if q['label']==label)


def test_llm_can_fill_an_actual_grammar_gap_without_changing_composition():
    text = ('Formula: FeOF\nThe first shell about Fe1 comprises four O atoms plus two F atoms; '
            'total coordination number is six.')
    baseline = parse_text(text, use_learned=False)
    assert not baseline['sites']  # A real gap, not a claim that the local parser needed help.
    original = deepcopy(baseline)
    r = convert(text, [fact(text,'site.coordination',6,subject='Fe1'),
                       fact(text,'site.neighbor_count',4,subject='Fe1',target='O'),
                       fact(text,'site.neighbor_count',2,subject='Fe1',target='F')], baseline=baseline)
    assert baseline==original
    assert r['formula']=='FeOF' and r['space_group'] is None
    assert site(r,'Fe1')['coordination']==6
    assert site(r,'Fe1')['neighbor_elements']=={'O':4,'F':2}
    assert not site(r,'Fe1')['neighbor_elements_partial']
    assert r['llm_conversion']['counts']['applied']==3
    assert r['consistency_check']['consistent']
    assert all(text[e['start']:e['end']]==e['quote'] for f in r['llm_conversion']['facts'] for e in [f['evidence']])
    assert 'Fe1 is 6-coordinate to 4 O, 2 F' in r['llm_conversion']['generator_text']


def test_indexed_breakdown_is_not_summed_twice_or_mixed_with_element_total():
    text = ('Formula: PO4\nP1 is four-coordinate with one O(1), one O(2), and two O(3) neighbors.')
    facts = [fact(text,'site.neighbor_site_count',n,subject='P1',target=label)
             for label,n in [('O1',1),('O2',1),('O3',2)]]
    r=convert(text,facts)
    assert site(r,'P1')['coordination']==4
    assert site(r,'P1')['neighbor_elements']=={'O':4}
    assert site(r,'P1')['neighbor_sites']=={'O1':1,'O2':1,'O3':2}
    assert r['consistency_check']['consistent']


def test_chinese_first_shell_preserves_site_scope_and_mixed_ligand_counts():
    text = '化学式: FeOF\nFe1的第一配位壳层包含4个O原子和2个F原子，总配位数是6。'
    r = convert(text, [fact(text,'site.coordination',6,subject='Fe1'),
                       fact(text,'site.neighbor_count',4,subject='Fe1',target='O'),
                       fact(text,'site.neighbor_count',2,subject='Fe1',target='F')])
    assert not r['formula_diagnostics']['multiple']
    assert site(r,'Fe1')['coordination'] == 6
    assert site(r,'Fe1')['neighbor_elements'] == {'O':4,'F':2}
    assert r['llm_conversion']['counts']['applied'] == 3
    assert r['consistency_check']['consistent']


@pytest.mark.parametrize('qualifier', ['inferred','uncertain','alternative','negated','comparison'])
def test_nonexplicit_model_claims_do_not_become_hard_facts(qualifier):
    text='Formula: FeOF\nFe1 could have six neighbors.'
    r=convert(text,[fact(text,'site.coordination',6,subject='Fe1',qualifier=qualifier)])
    assert not any(s.get('coordination') for s in r['sites'])
    assert r['llm_conversion']['counts']['advisory']==1
    assert any('LLM 待核验' in q for q in r['unverified_terms'])


@pytest.mark.parametrize('prose,field,value,subject', [
    ('not the conventional cell','cell.basis','conventional',None),
    ('Fe1 is compared with a trigonal pyramidal reference motif','site.shape','trigonal_pyramid','Fe1'),
    ('Fe1 has octahedral / trigonal prismatic geometry, strongly distorted','site.shape','trigonal_prism','Fe1'),
    ('Fe1 has at least four O atoms','site.neighbor_count','4','Fe1'),
])
def test_false_stated_tag_cannot_bypass_local_qualifier_checks(prose,field,value,subject):
    text='Formula: FeOF\n'+prose
    opts={'subject':subject}
    if field=='site.neighbor_count':opts['target']='O'
    r=convert(text,[fact(text,field,value,**opts)])
    assert r['llm_conversion']['counts']['rejected']==1
    assert r['llm_conversion']['status']=='needs_review'


@pytest.mark.parametrize('field,value,target', [
    ('site.coordination','4',None), ('site.neighbor_count','2','O'), ('site.neighbor_count','4','F')])
def test_a_number_mentioned_elsewhere_cannot_supply_a_different_relation(field,value,target):
    text='Formula: FeOF\nThe first shell about Fe1 comprises four O atoms plus two F atoms; total coordination number is six.'
    r=convert(text,[fact(text,field,value,subject='Fe1',target=target)])
    assert r['llm_conversion']['counts']['rejected']==1
    assert not r['sites']


def test_hallucinated_space_group_number_cannot_replace_r_centering():
    text='TlGeBr3 crystallizes in the trigonal R-3m space group (No. 166).'
    r=convert(text,[fact(text,'space_group',47,quote=text)])
    assert r['space_group']==166
    assert r['llm_conversion']['counts']['rejected']==1


def test_disputed_space_group_blocks_acceptance_but_preserves_first_value():
    from cif_builder import build_from_description
    from constraints import check_candidate
    from structure_features import extract_features
    text='Formula: NaCl\nSpace group: Fm-3m (No. 225).\nAlternative space group: Pm-3m (No. 221).'
    r=convert(text,[fact(text,'space_group',221)])
    assert r['space_group']==225
    assert r['llm_conversion']['counts']['conflict']==1
    assert any(w.startswith('INCONSISTENT: LLM') for w in r['warnings'])
    structure=build_from_description('NaCl rock salt, space group Fm-3m, a=5.64 Å').structure
    assert not check_candidate(extract_features(structure),r)['accepted']


def test_second_material_is_never_applied_to_first_formula():
    text='NaCl crystallizes in Fm-3m.\nMgO has overall network dimensionality 3.'
    r=convert(text,[fact(text,'formula','MgO'),fact(text,'network.dimension','3')])
    assert r['formula']=='NaCl'
    assert r['llm_conversion']['counts']['rejected']==2
    assert r.get('graph_dimension') is None


def test_bare_element_cannot_fill_one_of_multiple_inequivalent_sites():
    text='Formula: FeOF\nFe1 is four-coordinate. Fe2 is six-coordinate.\nFe has eight neighbors.'
    r=convert(text,[fact(text,'site.coordination',8,subject='Fe')])
    assert r['llm_conversion']['counts']['rejected']==1
    assert site(r,'Fe1')['coordination']==4 and site(r,'Fe2')['coordination']==6


def test_indexed_neighbor_field_requires_an_indexed_target():
    text='Formula: FeOF\nFe1 is surrounded by four O atoms.'
    r=convert(text,[fact(text,'site.neighbor_site_count',4,subject='Fe1',target='O')])
    assert r['llm_conversion']['counts']['rejected']==1


@pytest.mark.parametrize('quote,offset,accepted', [
    ('NaCl', (100,104), True), ('Absent source',(0,1),False), ('repeated',(0,1),False)])
def test_evidence_can_relocate_only_an_exact_unique_quote(quote,offset,accepted):
    text='NaCl\nrepeated\nrepeated'
    f=fact(text,'formula','NaCl',quote='NaCl')
    f.update(quote=quote,start=offset[0],end=offset[1])
    r=convert(text,[f])
    assert (r['llm_conversion']['counts']['confirmed']==1)==accepted


@pytest.mark.parametrize('value,unit', [('[2.4,2.1]','angstrom'),('[2.1,2.4]','nm'),('[NaN,2.4]','angstrom')])
def test_invalid_bond_intervals_and_invented_units_are_rejected(value,unit):
    text='Formula: FeOF\nFe1-O bond length range is 2.1 to 2.4 Å.'
    r=convert(text,[fact(text,'site.bond_range',value,subject='Fe1',target='O',unit=unit)])
    assert r['llm_conversion']['counts']['rejected']==1


def test_explicit_pm_bond_range_converts_to_angstrom_without_guessing_extrema():
    text='Formula: FeOF\nFor Fe1 and O the allowed distance interval is 210 to 240 pm.'
    r=convert(text,[fact(text,'site.bond_range','[210,240]',subject='Fe1',target='O',unit='pm')])
    assert site(r,'Fe1')['bond_ranges']['O']==[2.1,2.4]
    assert site(r,'Fe1')['bond_interval_only']


def test_neighbor_count_cannot_be_borrowed_from_a_different_center_in_same_quote():
    text='Formula: FeMnOF\nFe1 comprises four O atoms; Mn1 comprises six O atoms.'
    r=convert(text,[fact(text,'site.neighbor_count',6,subject='Fe1',target='O')])
    assert r['llm_conversion']['counts']['rejected']==1
    assert not r['sites']


@pytest.mark.parametrize('field,value,unit,prose', [
    ('lattice.a','6.5','angstrom','Lattice a=4.2 Å; b=6.5 Å.'),
    ('lattice.alpha','90','degree','Lattice alpha=90.'),
    ('site.frac_coords','[0.2,0.1,0.3]','fractional','Fe1 fractional coordinates [0.1,0.2,0.3].'),
])
def test_numeric_witness_must_preserve_axis_units_and_coordinate_order(field,value,unit,prose):
    text='Formula: FeOF\n'+prose
    r=convert(text,[fact(text,field,value,unit=unit,subject='Fe1' if field.startswith('site.') else None)])
    assert r['llm_conversion']['counts']['rejected']==1


def test_explicit_equal_axis_chain_is_a_valid_numeric_witness():
    text='Formula: NaCl\nLattice a=b=c=5.64 Å.'
    r=convert(text,[fact(text,'lattice.b','5.64',unit='angstrom')])
    assert r['llm_conversion']['counts']['confirmed']==1
    assert r['lattice']['b']==pytest.approx(5.64)


def test_missing_configuration_is_reported_and_strict_mode_stops(monkeypatch):
    monkeypatch.delenv('CIF_LLM_MODEL',raising=False)
    r=lc.convert_description('NaCl')
    assert r['llm_conversion']['status']=='unavailable' and r['formula']=='NaCl'
    with pytest.raises(lc.ConversionError,match='未配置模型'):
        lc.convert_description('NaCl',config=lc.ConverterConfig(failure_policy='raise'))


@pytest.mark.parametrize('mutate', [
    lambda e:e['choices'][0].update(finish_reason='length'),
    lambda e:e['choices'][0]['message'].update(refusal='refused'),
    lambda e:e['choices'][0]['message'].update(content='not JSON'),
    lambda e:e['choices'][0]['message'].update(content=json.dumps({'facts':[],'unknowns':[],'notes':[], 'execute':'sh'})),
    lambda e:e['choices'][0]['message'].update(content=json.dumps({'facts':[{'field':'__import__'}],'unknowns':[],'notes':[]})),
])
def test_nonconforming_reply_applies_no_fields(mutate):
    reply=envelope([]);mutate(reply)
    r=lc.convert_description('NaCl',config=CONFIG,transport=lambda *_:reply)
    assert r['llm_conversion']['status']=='unavailable'
    assert not r['llm_conversion']['facts']


def test_overlong_input_is_not_silently_truncated_or_sent():
    calls=[]
    r=lc.convert_description('NaCl',config=replace(CONFIG,max_input_chars=3),transport=lambda *args:calls.append(args))
    assert not calls and r['llm_conversion']['status']=='unavailable'


@pytest.mark.parametrize('base_url', ['http://example.com/v1','https://key@example.com/v1','https://example.com/v1?key=abc'])
def test_invalid_remote_endpoints_are_rejected(base_url):
    with pytest.raises(lc.ConversionError):replace(CONFIG,base_url=base_url).checked()


@pytest.fixture
def local_service():
    captured=[]
    class Handler(BaseHTTPRequestHandler):
        mode='ok'
        def log_message(self,*args):pass
        def do_POST(self):
            data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            captured.append({'path':self.path,'data':data,'authorization':self.headers.get('Authorization')})
            if Handler.mode=='error':
                self.send_response(401);self.end_headers()
                self.wfile.write((self.headers.get('Authorization','')+' sensitive error body').encode());return
            if Handler.mode=='redirect':
                self.send_response(302);self.send_header('Location','http://127.0.0.1:1/leak');self.end_headers();return
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers()
            self.wfile.write(json.dumps(envelope([])).encode())
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}/v1',captured,Handler
    finally:server.shutdown();server.server_close();thread.join(timeout=3)


@pytest.mark.parametrize('fmt',['json_schema','json_object'])
def test_real_http_adapter_and_strict_schema_shape(local_service,fmt,monkeypatch):
    url,captured,_=local_service
    monkeypatch.setenv('CIF_TEST_ONLY_KEY','dummy-test-key')
    config=replace(CONFIG,base_url=url,api_key_env='CIF_TEST_ONLY_KEY',response_format=fmt)
    r=lc.convert_description('NaCl',config=config)
    assert r['llm_conversion']['status']=='completed'
    q=captured[0]
    assert q['path']=='/v1/chat/completions' and q['authorization']=='Bearer dummy-test-key'
    assert q['data']['messages'][1]['content']==json.dumps({'source_text':'NaCl'})
    assert q['data']['response_format']['type']==fmt
    if fmt=='json_schema':
        schema=q['data']['response_format']['json_schema']['schema']
        for node in [schema,*schema['$defs'].values()]:
            assert node['additionalProperties'] is False
            assert set(node['properties'])==set(node['required'])
    assert 'dummy-test-key' not in json.dumps(r)


@pytest.mark.parametrize('mode',['error','redirect'])
def test_http_failure_does_not_expose_secret_or_follow_redirect(local_service,mode,monkeypatch):
    url,captured,handler=local_service;handler.mode=mode
    monkeypatch.setenv('CIF_TEST_ONLY_KEY','dummy-test-key')
    r=lc.convert_description('NaCl',config=replace(CONFIG,base_url=url,api_key_env='CIF_TEST_ONLY_KEY'))
    assert r['llm_conversion']['status']=='unavailable'
    assert len(captured)==1
    assert 'dummy-test-key' not in json.dumps(r) and 'sensitive error body' not in json.dumps(r)


def test_public_api_cli_and_reading_files_use_the_same_adapter(tmp_path,monkeypatch):
    import cif_modeler
    import run_cif
    from input_reading import save_reading_files
    calls=[]
    def transport(*args):calls.append(1);return envelope([])
    monkeypatch.setattr(lc,'chat_transport',transport)
    assert 'llm_conversion' not in cif_modeler.parse_description('NaCl')
    r=cif_modeler.convert_description('NaCl',config=CONFIG)
    assert r['llm_conversion']['status']=='completed' and len(calls)==1
    save_reading_files(r,tmp_path/'api')
    assert (tmp_path/'api/llm_conversion.json').is_file()
    assert (tmp_path/'api/generator_description.txt').is_file()
    status=run_cif.main(['--text','NaCl','--llm-converter','--llm-model','local-test-double',
                         '--read-only','--output-dir',str(tmp_path/'cli')])
    assert status==0 and len(calls)==2
    assert json.loads((tmp_path/'cli/input.json').read_text())['llm_conversion']['status']=='completed'


def test_accepted_facts_flow_to_cif_generation_and_actual_symmetry_check(tmp_path,monkeypatch):
    from cif_modeler import generate
    from input_reading import STANDARD_EXAMPLE
    from pymatgen.core import Structure
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    f=fact(STANDARD_EXAMPLE,'space_group',225,
           quote=next(line for line in STANDARD_EXAMPLE.splitlines() if 'No. 225' in line))
    monkeypatch.setattr(lc,'chat_transport',lambda *_:envelope([f]))
    result=generate(STANDARD_EXAMPLE,tmp_path/'model',search=False,database_dir=tmp_path/'empty',
                    execution='inprocess',export_visuals=False,llm=True,llm_config=CONFIG)
    assert result.status=='success'
    assert SpacegroupAnalyzer(Structure.from_file(result.cif_path),symprec=.01).get_space_group_number()==225
    assert (result.output_dir/'llm_conversion.json').is_file()


def test_packaged_dependency_closure_includes_optional_adapters():
    from _python_library_build import engine_modules,relative_imports
    required = {'llm_converter', 'lapidary_full', 'lapidary_refiner', 'experimental_ranking',
                'robocrys_adapter', 'chemeleon_backend'}
    assert required <= set(engine_modules())
    from build_beta import LAZY_MODULES
    assert required <= set(LAZY_MODULES)
    assert 'from .llm_converter import' in relative_imports('from llm_converter import ConverterConfig',{'llm_converter'})
