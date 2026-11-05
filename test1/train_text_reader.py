#!/usr/bin/env python3
"""Build structure-grounded varied/missing descriptions and train a field reader.

This trains a small supervised sentence router, not a crystal generative model
or a large language model. Geometry labels come from the existing structure
feature extractor. The corpus contains no fractional coordinates in its input.
"""
from collections import Counter, defaultdict
import argparse
import hashlib
import json
from pathlib import Path
import random
import time

import joblib
import numpy as np
from pymatgen.core import Composition, Lattice
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC

from build_corpus import split_for_family
from modeling_catalog import GEOMETRIES, PROTOTYPE_NAMES
from structure_database import connect, formula_key

ROOT=Path(__file__).resolve().parent
SEED=20261013
VARIANTS=['canonical_full','chinese_full','english_inventory','missing_group_and_scale',
          'missing_local_environments','formula_and_group','partial_environment','formula_only']
ZH_COUNTS={0:'零',1:'一',2:'两',3:'三',4:'四',5:'五',6:'六',7:'七',8:'八',9:'九',10:'十',11:'十一',12:'十二'}
EN_COUNTS={1:'one',2:'two',3:'three',4:'four',5:'five',6:'six',7:'seven',8:'eight',9:'nine',10:'ten',11:'eleven',12:'twelve'}


def write_json(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def describe(row,index):
    f=json.loads(row['feature_json']);language=['canonical','zh','en','zh','en','zh','zh','zh'][index]
    use_sg=index in [0,1,2,4,5]
    use_env=index in [0,1,2,3,6]
    use_scale=index in [0,1,2,4]
    use_bonds=index in [0,1,2,6]
    use_links=index in [0,1,2,3]
    fields=[];expected={'formula':f['formula'],'space_group':f['space_group_number'] if use_sg else None,
                        'lattice':f['lattice'] if use_scale else None,'sites':[],'sharing':[],
                        'graph_dimension':None,'length_constraints':{}}
    def emit(field,sentence):fields.append({'field':field,'text':sentence})
    if language=='en':emit('formula',f"Composition is {f['formula']}.")
    else:emit('formula',f"{'Formula' if index==0 else '化学式'}: {f['formula']}")
    if use_sg:
        if language=='en':sentence=f"Space group is {f['space_group']} (No. {f['space_group_number']})."
        elif index==5:sentence=f"群号={f['space_group_number']}"
        else:sentence=f"空间群: {f['space_group']} (No. {f['space_group_number']})"
        emit('space_group',sentence)
    if use_scale:
        metric=', '.join(f'{k}={v:.8f}' for k,v in f['lattice'].items())
        emit('lattice',('晶格参数: ' if language=='zh' else 'Lattice: ')+metric+'; lengths in Angstrom.')
        volume=Lattice.from_parameters(**f['lattice']).volume
        comp=Composition(f['formula']);density=float(comp.weight)*f['nsites']/float(comp.num_atoms)/volume*1.6605390666
        emit('volume',f"{'晶胞体积' if language=='zh' else 'Cell volume'}: {volume:.6f} Å³")
        emit('density',f"{'密度' if language=='zh' else 'Density'}: {density:.6f} g/cm³")
        expected['length_constraints']={'volume':volume,'density':density}
    if use_env:
        orbits=f['orbits'][:2] if index==6 else f['orbits']
        for o in orbits:
            label,e,cn=o['label'],o['element'],o['coordination'];pairs=o['neighbor_elements']
            wanted={'label':label,'element':e,'coordination':cn,'neighbor_elements':pairs,'bond_ranges':{}}
            if index==0:
                neighbor=','.join(f'{b}:{n}' for b,n in sorted(pairs.items()))
                bonds=','.join(f'{b}:{v[0]:.5f}-{v[1]:.5f}' for b,v in sorted(o['bond_ranges'].items()))
                sentence=f"Site constraint: {label} element={e} Wyckoff={o['wyckoff']} CN={cn} neighbors={neighbor} bonds={bonds};"
                wanted.update(wyckoff=o['wyckoff'],bond_ranges=o['bond_ranges'])
            elif language=='zh':
                neighbors='、'.join(f"{ZH_COUNTS.get(n,str(n))}个{b}原子" for b,n in sorted(pairs.items()))
                sentence=f"{label}周围有{neighbors}, 总配位数为{cn}。"
            else:
                neighbors=', '.join(f'{b}:{n}' for b,n in sorted(pairs.items()))
                sentence=f"For {label}, the first-shell inventory lists {neighbors}, CN={cn}."
            emit('coordination',sentence)
            if use_bonds and index!=0:
                for b,(lo,hi) in sorted(o['bond_ranges'].items()):
                    if index==6:
                        emit('bond',f'{label}-{b} 键长范围: {lo*100:.5f}-{hi*100:.5f} pm')
                    else:emit('bond',f"{label}-{b} {'键长范围' if language=='zh' else 'bond lengths'}: {lo:.5f}-{hi:.5f} Å")
                    wanted['bond_ranges'][b]=[lo,hi]
            expected['sites'].append(wanted)
    if use_links:
        for s in f['sharing']:
            counts={k:v for k,v in s['counts'].items() if k!='overlap>=4'}
            if not counts:continue
            wanted={'center_site':s['center_site'],'partner_element':s['partner_element'],'ligand':s['ligand'],'counts':counts}
            if index==0:
                data=','.join(f'{k}:{v}' for k,v in sorted(counts.items()))
                sentence=f"Sharing constraint: {s['center_site']} partner={s['partner_element']} ligand={s['ligand']} counts={data};"
            else:
                modes=', '.join(({'corner-sharing':'共角数','edge-sharing':'共边数','face-sharing':'共面数'}[k] if language=='zh' else k+' count')+':'+str(v) for k,v in sorted(counts.items()))
                sentence=(f"多面体连接: 中心{s['center_site']}, 对方{s['partner_element']}, 配体{s['ligand']}, {modes}。" if language=='zh' else
                          f"Polyhedron links: center {s['center_site']}, partner {s['partner_element']}, ligand {s['ligand']}, {modes}.")
            emit('sharing',sentence);expected['sharing'].append(wanted)
        dim=max((c['dimension'] for c in f['periodic_graph_components']),default=0)
        label={0:'孤立单元',1:'一维链状网络',2:'二维层状网络',3:'三维网络'}[dim]
        emit('network',f'整体连接网络为{label}。' if language=='zh' else f'The whole network is {dim}D network.')
        expected['graph_dimension']=dim
    return {'material_id':row['material_id'],'family_id':row['family_id'],'prototype_id':row['prototype_id'],
            'split':split_for_family(row['family_id']),'variant':VARIANTS[index],'language':language,
            'description':'\n'.join(q['text'] for q in fields),'fields':fields,'expected':expected,
            'missing_fields':[k for k,flag in [('space_group',use_sg),('coordination',use_env),('lattice',use_scale),('bonds',use_bonds),('sharing',use_links)] if not flag],
            'reference_cif':row['standard_cif'],'source_sha256':row['source_sha256'],
            'text_origin':'structure-derived grammars designed by the assistant; no batch LLM API calls',
            'label_scope':f['neighbor_method'],'fractional_coordinates_in_input':False}


def supplemental_sentences():
    examples=[]
    for shape,(zh,cn,aliases) in GEOMETRIES.items():
        for phrase in [zh,*aliases]:
            examples.append(('coordination',f'Cu 周围有 {cn} 个 Cl 原子，局部形状为 {phrase}。'))
    for key,zh in PROTOTYPE_NAMES.items():
        examples.extend([('prototype',f'结构原型选择{zh}。'),('prototype',f'The prototype is {key}.')])
    for line in ['其他条件暂时不知道。','这是一个几何初步模型。','Please build a candidate.',
                 'Unknown information can be searched.','Description generated from a reliable CIF.',
                 'No atomic coordinates are included.','尚未进行能量弛豫。','测量温度为300K。']:
        examples.append(('none',line))
    return examples


def build_and_train(limit=None, evaluate_count=640):
    started=time.time();rng=random.Random(SEED)
    corpus=ROOT/'datasets/text_reader';modeldir=ROOT/'models/text_reader';corpus.mkdir(parents=True,exist_ok=True);modeldir.mkdir(parents=True,exist_ok=True)
    db=connect();query='SELECT * FROM structures ORDER BY material_id'+(f' LIMIT {int(limit)}' if limit else '')
    handles={s:(corpus/(s+'.jsonl')).open('w',encoding='utf-8') for s in ['train','val','test']}
    counts=Counter();structures=Counter();families=defaultdict(set);sentences=defaultdict(lambda:defaultdict(list));seen=defaultdict(set)
    sample=defaultdict(list);eligible=Counter()
    for number,row in enumerate(db.execute(query),1):
        split=split_for_family(row['family_id']);structures[split]+=1;families[split].add(row['family_id'])
        for i in range(8):
            record=describe(row,i);handles[split].write(json.dumps(record,ensure_ascii=False)+'\n');counts[split]+=1
            for q in record['fields']:
                field,text=q['field'],q['text']
                if (field,text) in seen[split]:continue
                seen[split].add((field,text));items=sentences[split][field]
                # Reservoir cap controls memory and balances common/rare fields.
                cap=20000 if split=='train' else 3000
                if len(items)<cap:items.append(text)
                else:
                    key=f'{field}\0{text}'.encode();pos=int(hashlib.sha256(key).hexdigest()[:10],16)%(len(seen[split]) or 1)
                    if pos<cap:items[pos]=text
            if split=='test':
                eligible[i]+=1;items=sample[i];cap=max(1,evaluate_count//8)
                if len(items)<cap:items.append(record)
                else:
                    pos=rng.randrange(eligible[i])
                    if pos<cap:items[pos]=record
        if number%1000==0:print(f'结构 {number}; 已写描述 {sum(counts.values())}',flush=True)
    for h in handles.values():h.close()
    db.close()
    # Language-only examples are separate from the CIF-paired corpus.
    supplement=supplemental_sentences()
    for field,text in supplement:sentences['train'][field].append(text)
    write_json(corpus/'supplemental_routing_examples.json',[{'field':f,'text':t} for f,t in supplement])
    overlap={a+'/'+b:len(families[a]&families[b]) for a,b in [('train','val'),('train','test'),('val','test')]}
    assert not any(overlap.values())
    train=[(t,field) for field,items in sentences['train'].items() for t in items];rng.shuffle(train)
    model=Pipeline([('vectorizer',TfidfVectorizer(analyzer='char',ngram_range=(2,5),min_df=2,
                       max_features=60000,sublinear_tf=True,dtype=np.float32)),
                    ('classifier',LinearSVC(C=.8,class_weight='balanced',max_iter=3000,random_state=SEED))])
    print(f'训练文本句子 {len(train)}，特征上限 60000',flush=True)
    model.fit([t for t,_ in train],[label for _,label in train]);joblib.dump(model,modeldir/'field_reader.joblib',compress=3)
    metrics={}
    for split in ['val','test']:
        pairs=[(t,field) for field,items in sentences[split].items() for t in items]
        predicted=model.predict([t for t,_ in pairs]);actual=[f for _,f in pairs]
        metrics[split]={'sentences':len(pairs),'classification':classification_report(actual,predicted,output_dict=True,zero_division=0),
                        'labels':list(model.classes_),'confusion_matrix':confusion_matrix(actual,predicted,labels=model.classes_).tolist()}
    manifest={'structures':dict(structures),'paired_descriptions':dict(counts),'total_paired_descriptions':sum(counts.values()),
              'variants':VARIANTS,'families':{s:len(v) for s,v in families.items()},'family_overlap':overlap,
              'split_policy':'sha256 of coarse anonymous Wyckoff family; family members never cross local splits',
              'seed':SEED,'sentence_counts':{s:{f:len(v) for f,v in fields.items()} for s,fields in sentences.items()},
              'trained_model':'character TF-IDF + LinearSVC sentence field router; numbers extracted by rules',
              'llm_api_calls':0,'text_provenance':'structure-derived templates and assistant-designed paraphrases, not 10002 individual LLM generations',
              'reference_truth_scope':'CrystalNN and periodic graph labels; no assertion of experimental bonds or stable phases',
              'coordinate_leakage':False,'model_sha256':hashlib.sha256((modeldir/'field_reader.joblib').read_bytes()).hexdigest()}
    write_json(corpus/'manifest.json',manifest);write_json(modeldir/'classification_metrics.json',metrics)
    slot_report,example_rows=evaluate_records([r for i in range(8) for r in sample[i]],modeldir)
    manifest.update(seconds=time.time()-started,parser_evaluation_descriptions=len(example_rows));write_json(corpus/'manifest.json',manifest)
    report={'manifest':manifest,'field_accuracy':{s:q['classification']['accuracy'] for s,q in metrics.items()},'parser':slot_report}
    write_json(modeldir/'training_report.json',report)
    print(json.dumps({'structures':manifest['structures'],'descriptions':manifest['total_paired_descriptions'],
                      'field_accuracy':report['field_accuracy'],'parser':{n:{k:q[k] for k in ['descriptions','exceptions','slot_accuracy','exact_description_fraction'] if k in q} for n,q in slot_report.items()},'seconds':manifest['seconds']},ensure_ascii=False,indent=2),flush=True)
    return report


def assess_record(record,parsed):
    expected=record['expected'];checks={}
    checks['formula']=formula_key(parsed['formula'])==formula_key(expected['formula'])
    checks['space_group']=parsed.get('space_group')==expected['space_group']
    metric=parsed.get('lattice') or {}
    checks['lattice']=(parsed.get('lattice') is None if expected['lattice'] is None else
                       all(abs(metric.get(k,1e99)-v)<1e-5 for k,v in expected['lattice'].items()))
    for key,value in expected['length_constraints'].items():
        checks[key]=abs(parsed.get('length_constraints',{}).get(key,{}).get('value',1e99)-value)<1e-4
    by_label={s['label']:s for s in parsed['sites']}
    for site in expected['sites']:
        actual=by_label.get(site['label'],{})
        for field in ['coordination','neighbor_elements','wyckoff']:
            if field in site:checks[site['label']+'.'+field]=actual.get(field)==site[field]
        for b,bounds in site['bond_ranges'].items():
            got=actual.get('bond_ranges',{}).get(b)
            checks[site['label']+'.bonds.'+b]=got is not None and np.allclose(got,bounds,atol=1e-4)
    for i,s in enumerate(expected['sharing']):
        matches=[q for q in parsed['sharing'] if q.get('center_site')==s['center_site'] and q['partner_element']==s['partner_element'] and q['ligand']==s['ligand']]
        checks[f'sharing.{i}']=any(q['counts']==s['counts'] for q in matches)
    if expected['graph_dimension'] is not None:checks['graph_dimension']=parsed.get('graph_dimension')==expected['graph_dimension']
    if not expected['sites']:checks['missing_coordination_preserved']=not parsed['sites']
    return checks


def evaluate_records(records,output_dir):
    from modeling_input import parse_text,reader_model
    reader_model.cache_clear()
    output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
    slot_stats={name:Counter() for name in ['rules_only','learned_reader']};errors=[];error_counts=Counter()
    example_rows=[];variant_stats=defaultdict(lambda:defaultdict(Counter))
    digest=hashlib.sha256()
    for index,record in enumerate(records,1):
        digest.update((record['material_id']+'|'+record['variant']+'|'+record['description']).encode())
        row={'material_id':record['material_id'],'variant':record['variant']}
        for name,use in [('rules_only',False),('learned_reader',True)]:
            stat=slot_stats[name];stat['attempted_descriptions']+=1
            variant_stats[record['variant']][name]['attempted']+=1
            try:
                parsed=parse_text(record['description'],use_learned=use);checks=assess_record(record,parsed)
                stat['descriptions']+=1;stat['slots']+=len(checks);stat['correct']+=sum(checks.values());stat['exact_descriptions']+=all(checks.values())
                for k,v in checks.items():
                    category='sharing' if k.startswith('sharing.') else 'bond_ranges' if '.bonds.' in k else k.split('.')[-1]
                    stat['field:'+category+':total']+=1;stat['field:'+category+':correct']+=int(v)
                row[name]={'slots':len(checks),'correct':sum(checks.values()),'exact':all(checks.values())}
                variant_stats[record['variant']][name]['exact']+=all(checks.values())
                if not all(checks.values()) and error_counts[name]<60:
                    errors.append({'reader':name,'material_id':record['material_id'],'variant':record['variant'],
                                   'failed_checks':[k for k,v in checks.items() if not v],
                                   'description':record['description'],'parsed':parsed});error_counts[name]+=1
            except Exception as exc:
                stat['exceptions']+=1;row[name]={'error':str(exc)}
                if error_counts[name]<60:
                    errors.append({'reader':name,'material_id':record['material_id'],'variant':record['variant'],'error':str(exc),'description':record['description']});error_counts[name]+=1
        example_rows.append(row)
        if index%80==0:print(f'已评估 {index}/{len(records)} 段描述',flush=True)
    slot_report={name:{**dict(s),'exceptions':s['exceptions'],'slot_accuracy':s['correct']/max(1,s['slots']),
                      'exact_description_fraction':s['exact_descriptions']/max(1,s['attempted_descriptions']),
                      'parsed_only_exact_fraction':s['exact_descriptions']/max(1,s['descriptions'])} for name,s in slot_stats.items()}
    variant_report={v:{n:{**dict(s),'exact_fraction':s['exact']/max(1,s['attempted'])} for n,s in groups.items()} for v,groups in variant_stats.items()}
    write_json(output_dir/'parser_metrics.json',{'readers':slot_report,'variants':variant_report,
               'evaluation_policy':'fixed reservoir from held-out families; exceptions count against whole-description accuracy; both readers receive identical samples',
               'sample_sha256':digest.hexdigest(),'examples':example_rows})
    write_json(output_dir/'parser_errors.json',errors)
    return slot_report,example_rows


def evaluate_only(evaluate_count=640,output_dir=None):
    started=time.time();rng=random.Random(SEED);sample=defaultdict(list);eligible=Counter()
    # Reproduce the original test reservoir in the original file order. Corpus
    # generation consumed this RNG only for test sampling, before train shuffle.
    with (ROOT/'datasets/text_reader/test.jsonl').open(encoding='utf-8') as handle:
        for line in handle:
            record=json.loads(line);i=VARIANTS.index(record['variant']);eligible[i]+=1
            cap=max(1,evaluate_count//8);items=sample[i]
            if len(items)<cap:items.append(record)
            else:
                pos=rng.randrange(eligible[i])
                if pos<cap:items[pos]=record
    folder=Path(output_dir) if output_dir else ROOT/'models/text_reader/evaluation_after_parser_fix'
    records=[r for i in range(8) for r in sample[i]]
    report,rows=evaluate_records(records,folder)
    before=ROOT/'models/text_reader/evaluation_before_parser_fix/parser_metrics.json'
    comparisons={}
    if before.exists():
        old=json.loads(before.read_text());old_rows=old['examples']
        assert [(r['material_id'],r['variant']) for r in old_rows]==[(r['material_id'],r['variant']) for r in rows], 'evaluation samples differ from archived baseline'
        for name in report:
            previous=old['readers'][name]
            comparisons[name]={'before':{'attempted_descriptions':len(old_rows),'exceptions':previous.get('exceptions',0),
                'exact_descriptions':previous['exact_descriptions'],'exact_description_fraction':previous['exact_descriptions']/len(old_rows),
                'slot_accuracy':previous['slot_accuracy']},'after':{k:report[name][k] for k in ['attempted_descriptions','exceptions','exact_descriptions','exact_description_fraction','slot_accuracy']}}
    summary={'sample_count':len(rows),'same_samples_as_archived_baseline':bool(comparisons),'comparison':comparisons,
             'seconds':time.time()-started,'scope':'text field extraction only; not structure reconstruction or generative-model training'}
    write_json(folder/'evaluation_report.json',summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
    return summary


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--limit',type=int);p.add_argument('--evaluate-count',type=int,default=640)
    p.add_argument('--evaluate-only',action='store_true',help='reevaluate saved corpus and trained reader without retraining')
    p.add_argument('--output-dir',type=Path)
    args=p.parse_args()
    if args.evaluate_only:evaluate_only(args.evaluate_count,args.output_dir)
    else:build_and_train(args.limit,args.evaluate_count)
