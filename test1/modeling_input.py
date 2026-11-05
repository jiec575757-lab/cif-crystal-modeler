"""Explicit modeling request schema and a bilingual, learned-assisted reader.

Numbers are extracted from text, never predicted by the classifier. Unknowns
remain unknown. The wizard uses this same schema without a prose round trip.
"""
from copy import deepcopy
from functools import lru_cache
import json
import math
from pathlib import Path
import re

from pymatgen.core import Composition, Element
from pymatgen.symmetry.groups import SpaceGroup
import cif_builder
from constraints import (normalize_description, extract_neighbor_lists, local_shape,
                         update_site_consistency)
from modeling_catalog import GEOMETRIES, TRIANGULAR_FACE_SHAPES
from text_normalization import clean_text, normalize_text, ordinal_site_subject
from crystallographic_consistency import update_crystallographic_consistency

ELEMENT = r"[A-Z][a-z]?"
LABEL = r"[A-Z][a-z]?(?:\(\d+\)|\d+)?"
NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
COUNT = r"(?:\d+|twenty-four|twelve|eleven|thirteen|fourteen|fifteen|sixteen|ten|nine|eight|seven|six|five|four|three|two|one|零|一|二|两|三|四|五|六|七|八|九|十[一二三四五六七八九]?|二十[一二三四五六七八九]?)"
UNKNOWN = {"", "未知", "unknown", "待搜索", "不确定", "?", "none"}


def parse_count(value):
    value = str(value).strip().lower()
    if value in UNKNOWN: return None
    if value.isdigit(): return int(value)
    from constraints import WORDS
    if value in WORDS: return WORDS[value]
    digits = dict(zip("零一二三四五六七八九",range(10))); digits["两"] = 2
    if value in digits: return digits[value]
    if "十" in value:
        a,b=value.split("十",1); return (digits.get(a,1)*10)+digits.get(b,0)
    raise ValueError(f"无法识别配位数量: {value}")


def validate_formula(value):
    value = normalize_text(value).strip()
    if not value or not re.fullmatch(r"[A-Za-z0-9().]+",value):
        raise ValueError("请输入有效化学式，例如 CuCl、Sr2MnSbO6、Ca(OH)2。")
    try:
        comp = Composition(value, strict=True)
        for e in comp.elements: Element(e.symbol)
    except Exception as exc:
        raise ValueError("化学式中的元素或计量无法识别。") from exc
    if not 1 <= len(comp.elements) <= 10:
        raise ValueError("目前交互建模支持 1 至 10 种元素。")
    if any(not math.isfinite(a) or a <= 0 for a in comp.values()):
        raise ValueError("元素计量必须是有限的正数。")
    return value, [e.symbol for e in comp.elements]


def parse_space_group(value):
    if value is None or str(value).strip().lower() in UNKNOWN: return None
    s = str(value).strip()
    if s.isdigit():
        if not 1 <= int(s) <= 230: raise ValueError("空间群编号必须在 1–230 之间。")
        return int(s)
    return SpaceGroup(cif_builder.normalize_space_group(s)).int_number


def empty_request(formula):
    formula,elements = validate_formula(formula)
    return {"schema_version":2,"formula":formula,"elements":elements,"space_group":None,"crystal_system":None,
            "prototype":None,"prototype_source":None,"lattice":None,"reference_cif":None,"sites":[],"sharing":[],"networks":[],
            "length_constraints":{},"warnings":[],"unverified_terms":[],"assumptions":[],
            "site_counts_complete":False,"base_spec":{"formula":formula,"space_group":None,"constraints":{}},
            "input_mode":"keywords","parser_evidence":[]}


def upsert_site(request, label, element=None):
    label = re.sub(r"[()\s]","",label)
    for s in request["sites"]:
        if s["label"] == label: return s
    element = element or re.match(ELEMENT,label)[0]
    site = {"label":label,"element":element}; request["sites"].append(site); return site


def set_environment(request, center, neighbor_counts, shape=None):
    """Unknown is not zero; partially known directed environments stay partial."""
    known = {e:parse_count(v) for e,v in neighbor_counts.items() if v is not None and str(v).lower().strip() not in UNKNOWN}
    if any(n<0 or n>64 for n in known.values()): raise ValueError("配位数量应为 0–64 的整数，或未知。")
    if not known and not shape: return
    site = upsert_site(request,center)
    site["neighbor_elements"] = known
    site["neighbor_elements_partial"] = len(known) < len(request["elements"])
    if not site["neighbor_elements_partial"]: site["coordination"] = sum(known.values())
    if shape and shape != "none":
        site["shape"] = shape
        site.pop('geometry_preference', None)
    elif shape == 'none':
        site.pop('shape', None)
        site['geometry_preference']='irregular'


def finalize_request(request, *, review=True):
    r = deepcopy(request); comp = Composition(r["formula"])
    r["space_group"] = parse_space_group(r.get("space_group"))
    update_crystallographic_consistency(r)
    base = r.setdefault("base_spec",{}); base.update(formula=r["formula"],space_group=r["space_group"],
                                                      prototype=r.get("prototype"),prototype_source=r.get("prototype_source"),
                                                      lattice=r.get("lattice"))
    indexed_elements={s['element'] for s in r['sites'] if s['label']!=s['element']}
    by_element={s['element']:s for s in r['sites']
                if s['label']==s['element'] and s['element'] not in indexed_elements}
    for i,a in enumerate(r['elements']):
        for b in r['elements'][i+1:]:
            ab=by_element.get(a,{}).get('neighbor_elements',{}).get(b)
            ba=by_element.get(b,{}).get('neighbor_elements',{}).get(a)
            if b in by_element.get(a,{}).get('neighbor_elements_lower_bounds',{}) or a in by_element.get(b,{}).get('neighbor_elements_lower_bounds',{}):
                continue
            if ab is not None and ba is not None and abs(float(comp[a])*ab-float(comp[b])*ba)>1e-6:
                r['warnings'].append(f"INCONSISTENT: {a}–{b} 配位不满足计量互易关系 ({comp[a]:g}×{ab} ≠ {comp[b]:g}×{ba})")
    # The current sharing feature counts common vertices for each ligand.
    # It cannot prove polygonal faces or an entire mixed-ligand polyhedron.
    for relation in r['sharing']:
        centers=[s for s in r['sites'] if s['label']==relation.get('center_site') or s['element']==relation.get('center_element')]
        partners=[s for s in r['sites'] if s['element']==relation['partner_element']]
        for s in centers+partners:
            if s.get('shape') and len([e for e,n in s.get('neighbor_elements',{}).items() if n is not None and n>0])>1:
                r['unverified_terms'].append(f"mixed-ligand sharing at {s['label']}: 共用单一配体的顶点数不能验证整个混合配体多面体")
            if relation['counts'].get('face-sharing',0)!=0 and s.get('shape') and s['shape'] not in TRIANGULAR_FACE_SHAPES:
                r['unverified_terms'].append(f"polygonal face-sharing at {s['label']}: 共用三个顶点不足以验证带多边形面的多面体共面")
    for site in r['sites']:
        if site.get('geometry_preference')=='irregular':
            r['unverified_terms'].append(f"{site['label']} 不形成规则多面体: 当前几何检查尚不能证明这一否定条件")
    update_site_consistency(r)
    if review and r.get('original_text'):
        from text_coverage import review_sentences, REVIEW_PREFIX
        r['unverified_terms']=[term for term in r['unverified_terms'] if not term.startswith(REVIEW_PREFIX)]
        if r.get('hybrid_review'):
            from hybrid_text import refresh_review
            refresh_review(r)
        else:
            r['text_review']=review_sentences(r,split_sentences,normalize_text)
        r['unverified_terms'].extend(REVIEW_PREFIX+sentence['text']+' ['+'; '.join(sentence['reasons'])+']'
            for sentence in r['text_review']['pending_sentences'])
    r['warnings']=list(dict.fromkeys(r['warnings']));r['unverified_terms']=list(dict.fromkeys(r['unverified_terms']))
    from input_reading import build_reading_report
    r['reading_report']=build_reading_report(r)
    return r


@lru_cache(maxsize=1)
def reader_model():
    p=Path(__file__).parent/'models/text_reader/field_reader.joblib'
    if not p.exists(): return None
    import joblib
    return joblib.load(p)


def route_sentence(sentence):
    model=reader_model()
    if model is None: return None,0.
    scores=model.decision_function([sentence])[0]
    order=scores.argsort(); margin=float(scores[order[-1]]-scores[order[-2]])
    return str(model.classes_[order[-1]]),margin


def split_sentences(text):
    # No. 160 is a group number; decimal points are lengths, not boundaries.
    return re.split(r'(?<!\d)(?<!No)(?<!no)\.(?!\d)|[。;；\n]',text)


def optional_base(text):
    """Retain an unambiguous formula even when optional prose is invalid.

    Recover independent clauses and record every failed or conflicting field.
    The strict legacy reader still raises on contradictions in its own API.
    """
    formula,_=cif_builder.extract_formula(text)
    validate_formula(formula)
    warnings=[];unverified=[]
    try:return cif_builder.extract_description(text,allow_partial=True),warnings,unverified
    except (ValueError,KeyError) as exc:
        message=str(exc)
        if 'space-group symbol and international number are inconsistent' in message:
            warnings.append('INCONSISTENT: 输入的空间群符号与编号不一致，保留符号作为建模条件；编号冲突已记录。')
            try:
                symbol,evidence=cif_builder.extract_space_group(text,check_consistency=False)
                # Remove only the local group number that conflicted. Other
                # numbers retain their chemical, lattice and site meaning.
                cleaned=text
                for item in evidence:
                    if item['symbol'] and item['number'] and cif_builder.space_group_number(item['symbol'])!=item['number']:
                        fragment=item['context']
                        revised=re.sub(rf'(?<![\w.]){item["number"]}(?![\w.])','',fragment)
                        cleaned=cleaned.replace(fragment,revised,1)
                return cif_builder.extract_description(cleaned,allow_partial=True),warnings,unverified
            except (ValueError,KeyError):pass
        else:
            warnings.append('部分可选条件读取失败，保留组成并逐句恢复: '+message)
        unverified.append('输入可选条件含无效或矛盾信息: '+message)
    base={'formula':formula,'space_group':None,'prototype':None,'prototype_source':None,
          'lattice':None,'constraints':{},'description':text}
    for clause in split_sentences(text):
        clause=clause.strip()
        if not clause:continue
        try:part=cif_builder.extract_description('Formula: '+formula+'\n'+clause,allow_partial=True)
        except (ValueError,KeyError) as exc:
            unverified.append('未能读取条件: '+clause+' ('+str(exc)+')');continue
        if part.get('space_group'):
            if base.get('space_group') and base['space_group']!=part['space_group']:
                warnings.append(f'INCONSISTENT: space_group 有多个值，暂保留先出现的 {base["space_group"]}')
            else:base['space_group']=part['space_group']
        if part.get('prototype'):
            incoming_source=part.get('prototype_source') or 'inferred_candidate'
            current_source=base.get('prototype_source')
            promote=(incoming_source=='explicit' and current_source!='explicit')
            if not base.get('prototype') or promote:
                base['prototype']=part['prototype']
                base['prototype_source']=incoming_source
            elif base['prototype']!=part['prototype'] and incoming_source=='explicit' and current_source=='explicit':
                warnings.append(f'INCONSISTENT: prototype 有多个明示值，暂保留先出现的 {base["prototype"]}')
        if part.get('lattice'):
            old=base.setdefault('lattice',None) or {};base['lattice']=old
            for key,value in part['lattice'].items():
                if key in old and not math.isclose(old[key],value):
                    warnings.append(f'INCONSISTENT: 晶格 {key} 有多个值，暂保留先出现的 {old[key]}')
                else:old[key]=value
        for key,value in part.get('constraints',{}).items():
            old=base['constraints'].get(key)
            if isinstance(value,dict):base['constraints'].setdefault(key,{}).update(value)
            elif old is not None and old!=value:
                warnings.append(f'INCONSISTENT: {key} 有多个值，暂保留先出现的条件')
            else:base['constraints'][key]=value
        for key in ['sites','parameters','oxygen_x','element_roles','prototype_map','role_elements']:
            if key in part:base[key]=part[key]
    return base,warnings,unverified


def _legacy_parse_text(text, use_learned=True, *, review=True):
    normalized,cleanup=clean_text(text)
    diagnosis=cif_builder.formula_diagnostics(normalized)
    # Full base parser remains responsible for explicit sites and AFLOW ids.
    base,parsing_warnings,parsing_unverified=optional_base(normalized)
    if not base.get('formula'):
        raise ValueError("文本中没有识别到化学式，请在第一行写‘化学式: CuCl’。")
    r=empty_request(base['formula']);r.update(input_mode='text',original_text=text,normalized_text=normalized,
        formula_diagnostics=diagnosis,normalization_changes=cleanup,
        space_group_evidence=base.get('space_group_evidence',[]))
    try:c=normalize_description(normalized,base)
    except (ValueError,KeyError) as exc:
        parsing_unverified.append('部分位点或连接条件读取失败: '+str(exc))
        c=normalize_description('',base)
        for clause in split_sentences(normalized):
            try:part=normalize_description(clause,base)
            except (ValueError,KeyError):continue
            for key in ['sites','sharing','networks','warnings','unverified_terms']:
                for item in part.get(key,[]):
                    if item not in c[key]:c[key].append(item)
    for k in ['space_group','lattice','sites','sharing','networks','warnings','unverified_terms','site_counts_complete','graph_dimension']:
        if k in c:r[k]=deepcopy(c[k])
    r['base_spec']=base;r['prototype']=base.get('prototype')
    r['prototype_source']=base.get('prototype_source')
    r['warnings'].extend(parsing_warnings)
    if diagnosis['multiple']:
        r['warnings'].append('MULTIPLE_FORMULAS: 识别到多个化学式 ('+
            ', '.join(item['formula'] for item in diagnosis['candidates'])+')，采用第一个 '+r['formula']+'。')
    r['unverified_terms'].extend(parsing_unverified)
    if r.get('lattice'):
        for key,value in list(r['lattice'].items()):
            if not math.isfinite(value) or value<=0 or (key in ['alpha','beta','gamma'] and value>=180):
                r['unverified_terms'].append(f'无效晶格参数 {key}={value}，保留为待搜索条件')
                r['lattice'].pop(key)
        r['lattice']=r['lattice'] or None
    sentences=split_sentences(normalized)
    for sentence in sentences:
        sentence=sentence.strip()
        if not sentence:continue
        field,margin=route_sentence(sentence) if use_learned else (None,0.)
        r['parser_evidence'].append({'text':sentence,'learned_field':field,'margin':round(margin,4)})
        ordinal=ordinal_site_subject(sentence)
        # Local context is restricted to a center clause. Ionic valence and
        # bond lengths must not be interpreted as neighbor counts.
        m=re.search(rf'(?<![A-Za-z0-9])({LABEL})\s*(?:的?周围|的?邻近|的?近邻|的?配位|由|被|is\b|has\b|bonds?\b|coordinates?\b|sits\b|中心)',sentence)
        if not m and field=='coordination' and margin>.4:
            # The learned field classifier does not identify a center. Only
            # a grounded inventory subject may supply one; the first ligand
            # in an 'Its neighbors ...' sentence is not its center atom.
            m=re.match(rf'\s*(?:For|At|Around)\s+({LABEL})(?![A-Za-z0-9])',sentence,re.I)
        if not m:
            m=re.match(rf'\s*({LABEL})\s*:',sentence)
        if not m and re.search(r'^(?:Its|Their)\b.*\bneighbou?rs?\b',sentence,re.I):
            r['unverified_terms'].append('邻居分项的代词未归属到明确中心位点: '+sentence)
        if m or ordinal:
            center=ordinal['label'] if ordinal else m[1];element=re.match(ELEMENT,center)[0]
            if element in r['elements']:
                tail=sentence[ordinal['end'] if ordinal else m.end():]
                local=re.split(r'\bto form\b|\bwith neighboring\b|\bthat share\b|之间|共角|共边|共面',tail)[0]
                pairs,indexed=extract_neighbor_lists(local,r['elements'],COUNT,parse_count)
                shape=local_shape(tail)
                cn=re.search(rf'(?:CN\s*[:=]?\s*|配位数\s*(?:为|是|[:=])?\s*)({COUNT})|({COUNT})\s*[- ](?:coordinate|coordinated|fold)',local,re.I)
                if pairs or shape or cn:
                    s=upsert_site(r,center,element)
                    if pairs:
                        if 'neighbor_elements' not in s:
                            s['neighbor_elements_partial']=True
                        s['neighbor_elements']=pairs
                        if indexed:
                            s['neighbor_sites']=indexed
                            indexed_elements={re.match(ELEMENT,target)[0] for target in indexed}
                            if any(n>0 and e not in indexed_elements for e,n in pairs.items()):
                                s['neighbor_sites_partial']=True
                        # Only one species mentioned does not rule out all
                        # other species unless a total CN is stated.
                        if cn:s['coordination']=parse_count(next(g for g in cn.groups() if g))
                    elif cn:s['coordination']=parse_count(next(g for g in cn.groups() if g))
                    if s.get('coordination')==0:
                        s.setdefault('neighbor_elements',{})
                        if not s['neighbor_elements']:s['neighbor_elements_partial']=False
                    if shape:
                        s['shape']=shape
                        s.setdefault('coordination',GEOMETRIES[shape][1])
                    wyckoff=re.search(r'(?:Wyckoff|威科夫(?:位置)?)\s*[:=]?\s*(\d+[a-z])',tail,re.I)
                    if wyckoff:s['wyckoff']=wyckoff[1]
        # MP "to form corner-sharing CuCl4 tetrahedra" and Chinese equivalents.
        shape_formula=re.search(rf'({ELEMENT})({ELEMENT})(\d+)\s*(?:tetrahedr\w*|octahedr\w*|polyhedr\w*|四面体|八面体|多面体)',sentence,re.I)
        # A formula after "share ... with" names the partner, not the
        # sentence's subject. Site-aware parsing above already owns this
        # relation; inferring a second subject here invents self-sharing.
        partner_formula = shape_formula and re.search(
            r'\bshares?\b|共[角边面]|共享', sentence[:shape_formula.start()], re.I)
        if shape_formula and not partner_formula:
            center,ligand,_=shape_formula.groups()
            modes=[]
            for word,mode in [('corner','corner-sharing'),('edge','edge-sharing'),('face','face-sharing')]:
                zh={'corner':'角','edge':'边','face':'面'}[word]
                if re.search(rf'{word}[- ]sharing|{word}\s+(?:and|,|/)\s*(?:corner|edge|face)[- ]sharing|share\s+{word}s|共{zh}|{zh}共享',sentence,re.I):modes.append(mode)
            if modes and center in r['elements'] and ligand in r['elements']:
                partner=re.search(rf'(?:with|与|和)\s*(?:neighboring\s+|adjacent\s+)?({ELEMENT}){ligand}\d+',sentence)
                relation={'center_element':center,'partner_element':partner[1] if partner else center,'ligand':ligand,
                          'counts':dict.fromkeys(modes)}
                if relation not in r['sharing']:r['sharing'].append(relation)
        if re.search(r'三维(?:网络|结构)|three[- ]dimensional|3D\s*network',sentence,re.I):r['graph_dimension']=3
        elif re.search(r'二维(?:网络|层)|two[- ]dimensional|2D\s*network|层状网络',sentence,re.I):r['graph_dimension']=2
        elif re.search(r'一维(?:网络|链)|one[- ]dimensional|1D\s*network|链状网络',sentence,re.I):r['graph_dimension']=1
        elif re.search(r'孤立单元|零维|zero[- ]dimensional|0D\s*network',sentence,re.I):r['graph_dimension']=0
        # Explicitly grounded alternatives to the canonical Sharing grammar.
        if field=='sharing' or re.search(r'多面体连接|polyhedr(?:on|a) links?',sentence,re.I):
            center=re.search(rf'(?:中心|center)\s*[:=]?\s*({LABEL})',sentence)
            partner=re.search(rf'(?:对方|partner)\s*[:=]?\s*({ELEMENT})',sentence)
            ligand=re.search(rf'(?:配体|ligand)\s*[:=]?\s*({ELEMENT})',sentence)
            if center and partner and ligand:
                counts={}
                for zh,en in [('角','corner'),('边','edge'),('面','face')]:
                    match=re.search(rf'(?:共{zh}(?:连接)?(?:数)?|{en}(?:-sharing)?(?: count)?)\s*[:=]?\s*({COUNT})',sentence,re.I)
                    if match:counts[en+'-sharing']=parse_count(match[1])
                if counts:r['sharing'].append({'center_site':re.sub('[()]','',center[1]),'partner_element':partner[1],
                                               'ligand':ligand[1],'counts':counts})
        # Split 3+1 bonds, as well as ordinary ranges. All lengths are in Å
        # after normalize_text. The count distribution is retained explicitly.
        bond_pairs=[m for m in re.finditer(rf'(?<![A-Za-z0-9])({LABEL})\s*-\s*({ELEMENT})(?![a-zA-Z])',sentence)
                    if re.match(ELEMENT,m[1])[0] in r['elements'] and m[2] in r['elements']]
        length_pattern=rf'({NUM})(?:\s*(?:-|to|至|~)\s*({NUM}))?\s*(?:Å(?![\d³])|angstroms?\b|埃|A\b)'
        scale_marker=r'(?i)(?:\b(?:lattice|cell volume|volume|density)\b|晶格|晶胞体积|密度|(?<![A-Za-z0-9])[abc]\s*[:=])'
        for i,bp in enumerate(bond_pairs):
            a,b=bp.groups()
            # A sentence may contain a lattice value and several different
            # bonds. Each pair owns only its following local distance clause.
            end=bond_pairs[i+1].start() if i+1<len(bond_pairs) else len(sentence)
            local=re.split(scale_marker,sentence[bp.end():end],maxsplit=1)[0]
            lengths=[float(n) for m in re.finditer(length_pattern,local,re.I) for n in m.groups() if n is not None]
            if not lengths and len(bond_pairs)==1 and re.search(r'(?i)bond|键',sentence):
                # MP also writes "three shorter (2.31 Å) and one longer
                # (2.34 Å) Cu-Cl bond length". A scale clause is not a bond.
                prefix=sentence[:bp.start()]
                scale_value=rf'{scale_marker}\s*(?:is|为)?\s*{NUM}\s*(?:Å|angstroms?|埃|A\b)?'
                local=re.split(scale_value,prefix)[-1]
                lengths=[float(n) for m in re.finditer(length_pattern,local,re.I) for n in m.groups() if n is not None]
            if lengths:
                s=upsert_site(r,a);s.setdefault('bond_ranges',{})[b]=[min(lengths),max(lengths)]
                distribution=[]
                for n,d in re.findall(rf'(?<![\w.])({COUNT})\s*(?:条(?:短键|长键|短|长)?|个|(?:shorter|longer|short|long|bonds?)\s+)\s*\(?\s*({NUM})\s*(?:Å|angstroms?|埃)',local,re.I):
                    distribution.append({'count':parse_count(n),'distance':float(d)})
                if distribution:s.setdefault('bond_distributions',{})[b]=distribution
        for key,words,unit in [('density',r'密度|density',r'g\s*/\s*cm(?:3|³)|g\s*cm\s*-?3'),
                               ('volume',r'晶胞体积|cell volume|volume',r'Å(?:3|³)|angstroms?\s*(?:\^?3)|A\^?3')]:
            m=re.search(rf'(?:{words})\s*(?:is|为|[:=])?\s*({NUM})\s*(?:({unit}))?',sentence,re.I)
            if m:
                r['length_constraints'][key]={'value':float(m[1]),'relative_tolerance':.05,
                    'unit':'g/cm3' if key=='density' else 'Å3','basis':'conventional_cell' if key=='volume' else 'bulk'}
        tol=re.search(rf'(?:键长允许偏差|bond tolerance)\s*[:=]?\s*({NUM})',sentence,re.I)
        if tol:r['length_constraints']['bond_tolerance']=float(tol[1])
    supported_modes={mode for q in r['sharing'] for mode in q['counts']}
    r['unverified_terms']=[q for q in r['unverified_terms'] if not
        (q.startswith('unspecified center/ligand for ') and any(mode in q for mode in supported_modes))
        ]
    # Text with obvious geometry language that was not grounded is visible.
    for sentence in sentences:
        if re.search(r'共[角边面]|corner-sharing|edge-sharing|face-sharing',sentence,re.I) and not r['sharing']:
            r['unverified_terms'].append('连接关系的中心或配体未识别: '+sentence.strip())
    return finalize_request(r, review=review)


def parse_text(text, use_learned=True, *, review=True, llm=False, llm_config=None):
    """Public text entry: dedicated parsers, semantics, checks and evidence."""
    from hybrid_text import extract
    request = extract(text, _legacy_parse_text, use_learned=use_learned, review=review)
    if llm:
        from llm_converter import convert_description
        return convert_description(text, config=llm_config, review=review, baseline=request)
    return request


def request_summary(request):
    r=request;lines=[f"化学式: {r['formula']}",f"结构类型: {r.get('prototype') or '未知'}",f"空间群: {r.get('space_group') or '未知'}"]
    for s in r['sites']:
        pairs=', '.join(f'{e}:{n}' for e,n in s.get('neighbor_elements',{}).items())
        geometry='不形成规则多面体（未验证）' if s.get('geometry_preference')=='irregular' else GEOMETRIES.get(s.get('shape'),('未知',))[0]
        lines.append(f"{s['label']} 邻居: {pairs or '未知'}; 总配位: {s.get('coordination','未知')}; 几何: {geometry}")
        if s.get('neighbor_sites'):
            lines.append('  位点邻居: '+', '.join(f'{label}:{n}' for label,n in s['neighbor_sites'].items()))
        for e,bounds in s.get('bond_ranges',{}).items():
            lines.append(f"  {s['label']}–{e} 键长: {bounds[0]:g}–{bounds[1]:g} Å")
        for e,distribution in s.get('bond_distributions',{}).items():
            lines.append(f"  {s['label']}–{e} 键长分布: "+', '.join(f"{q['count']}×{q['distance']:g} Å" for q in distribution))
    for q in r['sharing']:
        counts=', '.join(f"{k}: {'存在，数量未知' if v is None else v}" for k,v in q['counts'].items())
        lines.append(f"{q.get('center_element',q.get('center_site'))} 与 {q['partner_element']}, 配体 {q['ligand']}: {counts}")
    lines.append('晶格: '+json.dumps(r.get('lattice'),ensure_ascii=False))
    lines.append('长度约束: '+json.dumps(r.get('length_constraints',{}),ensure_ascii=False))
    if r.get('graph_dimension') is not None:lines.append(f"网络维度: {r['graph_dimension']}")
    consistency=r.get('consistency_check')
    if consistency:
        failures=sum(not q['match'] for q in consistency['checks'])
        lines.append('配位信息一致性: '+(f'发现 {failures} 项冲突' if failures else
            ('已知信息之间未发现冲突；未知项保留' if consistency['checks'] else '暂无可相互核对的信息')))
    lines.extend(r.get('warnings',[]));lines.extend(r.get('unverified_terms',[]))
    report=r.get('reading_report',{})
    lines.extend(['','缺失 / 尚未填写的信息:'])
    lines.extend('• '+item['label'] for item in report.get('missing_fields',[]))
    if not report.get('missing_fields'):lines.append('常用输入字段已填写；仍需检查具体结构与未支持条件。')
    return '\n'.join(lines)
