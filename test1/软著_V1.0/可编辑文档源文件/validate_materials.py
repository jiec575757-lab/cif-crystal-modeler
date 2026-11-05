"""Validate this preparation project. Does not submit, sign, or rebuild its artifacts."""
from pathlib import Path
from datetime import datetime, timezone
import json, hashlib, csv, zipfile, shutil
import pdfplumber
from pypdf import PdfReader

HERE=Path(__file__).resolve().parent
OUT=HERE.parent
ROOT=OUT.parent
EV=OUT/'05_版本与构建证据'
WORK=Path('/data/zcy/cif_softcopyright_20261104_softcopyright_v1_0_build')
NAME='CIF晶体结构建模软件'
def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8'))
def dump(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

build=read(EV/'V1.0构建记录.json')
assert build['display_version']=='V1.0'
assert build['source_regression']['passed']==118
assert build['release_integrity']['passed']
assert build['installed_validation']['passed']
assert build['installed_validation']['native_windows_tested'] is False
assert "APP_VERSION = 'V1.0'" in (ROOT/'cif_gui.py').read_text()
assert "VERSION = 'V1.0'" in (ROOT/'build_windows.py').read_text()
assert "FILE_VERSION = '1.0.0.0'" in (ROOT/'build_windows.py').read_text()
assert "__version__ = '1.0.0'" in (ROOT/'cif_modeler/__init__.py').read_text()
artifacts=[]
for a in build['artifacts'].values():
    p=EV/'Windows发行包'/a['filename']
    assert p.stat().st_size==a['size_bytes']
    assert sha(p)==a['sha256']
    assert p.with_name(p.name+'.sha256').read_text().split()[0]==a['sha256']
    artifacts.append({**a,'verified':True})

snap=EV/'V1.0候选自主源码快照.zip'
assert sha(snap)==build['source_snapshot']['snapshot_sha256']
records=read(HERE/'源码行记录.json')
source_map=read(HERE/'源码页码原行号映射.json')
rows=list(csv.DictReader((EV/'原创源码清单.csv').open(encoding='utf-8-sig')))
assert len(rows)==64
with zipfile.ZipFile(snap) as z:
    assert z.testzip() is None
    assert set(z.namelist())==set(r['文件'] for r in rows)
    for row in rows:
        name=row['文件']
        data=z.read(name)
        assert hashlib.sha256(data).hexdigest()==row['SHA256']
        src=ROOT/'windows_assets'/name if name in {'windows_launcher.pyw','windows_selftest.py'} else ROOT/name
        assert sha(src)==row['SHA256'],name
        if name!='pyproject.toml':
            expected=[(i,t) for i,t in enumerate(data.decode('utf-8').splitlines(),1) if t.strip()]
            actual=[(r['line'],r['text']) for r in records if r['file']==name]
            assert expected==actual,name
assert len(records)==16170
assert [{'file':x['file'],'line':x['line'],'text':x['text']} for p in source_map['pages'] for x in p['lines']]==records
selected=[p for p in source_map['pages'] if p['selected_pdf_page'] is not None]
assert [p['complete_source_page'] for p in selected]==list(range(1,31))+list(range(294,324))
assert min(p['actual_nonempty_source_lines'] for p in selected)>=50
for p in selected:
    for l in p['lines']:assert ''.join(l['display_fragments'])==l['text']

layout=read(HERE/'PDF排版记录.json')
assert layout['all_characters_have_glyphs']
pdfs=[]
for entry in layout['outputs']:
    p=OUT/entry['file']
    pr=PdfReader(p)
    assert len(pr.pages)==60
    assert NAME+' V1.0' in pr.metadata.title
    extracted=[]
    with pdfplumber.open(p) as doc:
        for i,page in enumerate(doc.pages,1):
            text=page.extract_text() or ''
            assert NAME+' V1.0' in text,(p.name,i)
            assert '\ufffd' not in text,(p.name,i)
            assert not page.annots or p.name.startswith('03_')
            chars=page.chars
            assert len(chars)>100,(p.name,i)
            bad=[q for q in chars if q['x0']<25 or q['x1']>page.width-24 or q['top']<5 or q['bottom']>page.height-10]
            assert not bad,(p.name,i,'outside page margin')
            expected=entry['pages'][i-1]
            assert expected['body_nonempty_display_lines']>=30
            if p.name.startswith('02_'):assert expected['actual_nonempty_source_lines']>=50
            assert expected['minimum_y']>=42
            extracted.append({'page':i,'extracted_nonempty_lines':len([s for s in text.splitlines() if s.strip()]),'characters':len(chars),'body_nonempty_display_lines':expected['body_nonempty_display_lines']})
    label='source' if p.name.startswith('02_') else 'manual'
    rendered=list((WORK/'verification').glob('pdf_'+label+'-*.png'))
    assert len(rendered)==60,(p.name,len(rendered))
    pdfs.append({'file':p.name,'pages':60,'size_bytes':p.stat().st_size,'sha256':sha(p),'all_pages_rendered':True,'text_and_bounds_verified':True,'all_page_contact_sheets_visually_checked':True,'representative_full_page_checks':([2] if label=='source' else [45,52]),'page_statistics':extracted})
preview=EV/'PDF预览';preview.mkdir(exist_ok=True)
for label in ['source','manual']:
    for i in range(1,4):
        src=WORK/'verification'/f'contact_{label}_{i}.png'
        assert src.exists()
        shutil.copy2(src,preview/src.name)
dump(EV/'PDF校验记录.json',{'renderer':'/usr/bin/pdftoppm (system Poppler)','bundled_renderer':'not used; GLIBC_2.38 unavailable on this system','render_workspace':str(WORK/'verification'),'pdfs':pdfs,'source_original_lines_per_page_minimum':min(p['actual_nonempty_source_lines'] for p in selected),'manual_body_display_lines_minimum':min(p['body_nonempty_display_lines'] for d in layout['outputs'] if d['file'].startswith('03_') for p in d['pages']),'fonts_and_glyphs_verified':True})
report={
    'software_name':NAME,'version':'V1.0','verified_at_utc':datetime.now(timezone.utc).isoformat(),
    'technical_material_checks_passed':True,'official_submission_ready':False,'official_application_submitted':False,
    'source':{'candidate_files':64,'total_lines':17638,'nonempty_lines_including_pyproject':16203,'source_pdf_eligible_nonempty_lines':16170,'complete_source_pages':323,'pdf_selection':'first 30 and final 30 continuous pages','original_characters_preserved':True,'snapshot_sha256':sha(snap),'snapshot_and_current_source_files_verified':True,'scope':'candidate autonomous business code; legal ownership and reuse confirmation pending'},
    'pdfs':[{k:v for k,v in p.items() if k!='page_statistics'} for p in pdfs],
    'artifacts':artifacts,'source_regression':build['source_regression'],
    'wine_installation_validation_passed':True,'release_integrity_passed':True,
    'not_verified':['native Windows 10/11 acceptance','real browser WebGL rendering','external model full real inference','rights ownership and legal eligibility'],
    'applicant_confirmation_required':['legal rights holder and identity','employment/cooperation/commission ownership','candidate source and third-party/AI contribution scope','actual completion date and publication state','final name/version confirmation','official form and authentic signature/stamp','current official submission requirements'],
    'data_exclusions':['MP structure database','API credentials','personal identity documents','third-party runtime/library source as autonomous source','external generator/CLIP model weights'],
    'scientific_limits':['passing regressions does not establish material prediction hit rate','registration does not certify structural correctness or stability','full-coordinate reconstruction is not blind prediction'],
    'evidence':{'build':'05_版本与构建证据/V1.0构建记录.json','pdf_qa':'05_版本与构建证据/PDF校验记录.json','source_mapping':'可编辑文档源文件/源码页码原行号映射.json'},
}
dump(OUT/'材料校验报告.json',report)
inventory=[]
for p in sorted(OUT.rglob('*')):
    if p.is_file() and p.name not in {'材料文件清单.json','材料SHA256SUMS'} and '__pycache__' not in p.parts:
        inventory.append({'path':p.relative_to(OUT).as_posix(),'size_bytes':p.stat().st_size,'sha256':sha(p)})
dump(OUT/'材料文件清单.json',{'version':'V1.0','self_excluded':['材料文件清单.json','材料SHA256SUMS'],'files':inventory})
(OUT/'材料SHA256SUMS').write_text(''.join(r['sha256']+'  '+r['path']+'\n' for r in inventory),encoding='utf-8')
print(json.dumps({'passed':True,'pdf_pages':[p['pages'] for p in pdfs],'source_files':len(rows),'original_source_lines':len(records),'material_files':len(inventory),'installer_sha256':artifacts[0]['sha256'],'native_windows_tested':False,'legal_ownership_confirmed':False},ensure_ascii=False))
