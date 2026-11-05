"""Grounded extraction: typed claims, numeric/table readers and local relations.

The semantic backend is a bilingual domain grammar, not an LLM and not the
TF-IDF sentence classifier. Every value has source evidence. Unknown prose is
kept for review; a source mention is never a license to invent a parameter.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from difflib import SequenceMatcher
from fractions import Fraction
import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pymatgen.core import Composition, Element, Lattice

from text_normalization import clean_text
from modeling_catalog import GEOMETRIES, identify_geometry
from semantic_qualifiers import cell_mentions, qualified_geometry, qualified_network

ELEMENT = r"[A-Z][a-z]?"
LABEL = rf"{ELEMENT}(?:\(\d+\)|\d+)?"
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?(?:/\d+)?"
COUNT = (r"(?:\d+|twenty-four|thirteen|fourteen|fifteen|sixteen|twelve|eleven|ten|"
         r"nine|eight|seven|six|five|four|three|two|one|零|二十[一二三四五六七八九]?|"
         r"十[一二三四五六七八九]?|一|二|两|三|四|五|六|七|八|九)")


class Evidence(BaseModel):
    model_config = ConfigDict(extra='forbid')
    quote: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    source_block: str
    table_row: int | None = None
    table_column: str | None = None


class Claim(BaseModel):
    model_config = ConfigDict(extra='forbid')
    field: str
    value: Any
    origin: Literal['explicit', 'derived', 'assumed'] = 'explicit'
    status: Literal['validated', 'partial', 'conflict', 'ambiguous', 'unknown'] = 'validated'
    parser: str
    evidence: list[Evidence]
    derivation: str | None = None
    depends_on: list[str] = Field(default_factory=list)


class SourceDocument:
    """Map normalized blocks back to exact original character ranges."""
    def __init__(self, original):
        self.original = original
        self.normalized, self.changes = clean_text(original)
        self.mapping = []
        self.char_map = []
        # Most generated fact records are unchanged except for outer whitespace.
        # Diffing a long repeated numeric appendix character by character is
        # quadratic even in that case. Map the exact unchanged span directly.
        if self.normalized == original.strip():
            offset = len(original) - len(original.lstrip())
            stop = offset + len(self.normalized)
            opcodes = ([('delete', 0, offset, 0, 0)] if offset else [])
            if self.normalized:
                opcodes.append(('equal', offset, stop, 0, len(self.normalized)))
            if stop < len(original):
                opcodes.append(('delete', stop, len(original), len(self.normalized), len(self.normalized)))
        else:
            opcodes = SequenceMatcher(None, original, self.normalized, autojunk=False).get_opcodes()
        for tag, a, b, c, d in opcodes:
            self.mapping.append({'operation': tag, 'original': [a, b], 'normalized': [c, d]})
            for i in range(c, d):
                if tag == 'equal': self.char_map.append((a+i-c, a+i-c+1))
                else: self.char_map.append((a, b))
        self.lines = []
        offset = 0
        for i, line in enumerate(self.normalized.splitlines(keepends=True), 1):
            self.lines.append({'id': f'line_{i}', 'line': i, 'start': offset,
                               'end': offset+len(line.rstrip('\n')), 'text': line.rstrip('\n')})
            offset += len(line)
        self.tables = []
        for i, line in enumerate(self.lines[:-1]):
            if '|' not in line['text'] or not re.fullmatch(r'\s*\|?[\s:|\-]+\|?\s*', self.lines[i+1]['text']):
                continue
            rows = []
            for row in self.lines[i+2:]:
                if '|' not in row['text'] or not row['text'].strip(): break
                rows.append(row)
            self.tables.append({'id': f'table_{len(self.tables)+1}', 'header': line,
                                'separator': self.lines[i+1], 'rows': rows})

    def evidence(self, start, end, block=None, row=None, column=None):
        start = max(0, start); end = min(len(self.char_map), end)
        positions = self.char_map[start:end]
        anchor=self.char_map[start][0] if start<len(self.char_map) else len(self.original)
        a = min((p[0] for p in positions), default=anchor)
        b = max((p[1] for p in positions), default=a)
        return Evidence(quote=self.original[a:b], start=a, end=b,
                        line_start=self.original.count('\n', 0, a)+1,
                        line_end=self.original.count('\n', 0, max(a, b-1))+1,
                        source_block=block or f'line_{self.normalized.count(chr(10), 0, start)+1}',
                        table_row=row, table_column=column).model_dump()

    def line_evidence(self, line, fragment=None, **kwargs):
        a = line['start']
        if fragment is not None:
            p = line['text'].find(fragment)
            if p >= 0: return self.evidence(a+p, a+p+len(fragment), line['id'], **kwargs)
        return self.evidence(a, line['end'], line['id'], **kwargs)

    def cells(self, line):
        result = []
        matches=list(re.finditer(r'[^|]*\|',line['text']+'|'))
        if line['text'].lstrip().startswith('|'): matches=matches[1:]
        if line['text'].rstrip().endswith('|'): matches=matches[:-1]
        for m in matches:
            content=m[0][:-1];value=content.strip()
            a=line['start']+m.start()+len(content)-len(content.lstrip())
            result.append((value,a,a+len(value)))
        return result

    def prose(self):
        from fact_text import is_fact_line
        table_lines = {x['id'] for t in self.tables for x in [t['header'],t['separator'],*t['rows']]}
        # Local cube geometry must not trigger the global bcc prototype.
        return '\n'.join(re.sub(r'体心立方型?配位|body[- ]centered cubic coordination',
                                 '立方体配位', l['text'], flags=re.I)
                         if l['id'] not in table_lines and not is_fact_line(l['text']) else '' for l in self.lines)


class Claims:
    def __init__(self, document):
        self.document = document; self.items = []; self.conflicts = []

    def add(self, field, value, evidence, parser='numeric', origin='explicit',
            status='validated', derivation=None, depends_on=None):
        claim = Claim(field=field, value=value, evidence=[Evidence(**q) for q in evidence],
                      parser=parser, origin=origin, status=status, derivation=derivation,
                      depends_on=depends_on or []).model_dump()
        for e in claim['evidence']:
            if self.document.original[e['start']:e['end']] != e['quote']:
                raise ValueError('Evidence does not match the original source')
        previous = [q for q in self.items if q['field']==field and q['status'] not in {'unknown','ambiguous'}]
        incompatible = [q for q in previous if q['value'] != value and
                        q['status'] != 'partial' and status not in {'partial','unknown','ambiguous'}]
        if incompatible:
            claim['status'] = 'conflict'
            for q in incompatible: q['status'] = 'conflict'
            self.conflicts.append({'field': field, 'values': [incompatible[0]['value'], value],
                                   'evidence': [*incompatible[0]['evidence'],*claim['evidence']]})
        self.items.append(claim)
        # The first explicit declaration wins; all conflicting claims remain.
        return next((q['value'] for q in previous if q['origin']=='explicit' and q['status']!='partial'), value)


def value_number(text):
    return float(Fraction(text)) if '/' in text else float(text)


def length_numbers(text):
    """Read positive lengths; an intervening range dash is not a unary minus.

    Keep signs inside scientific notation and genuine negative values intact
    so invalid lengths are rejected rather than silently made positive.
    """
    separated = re.sub(rf'({NUMBER})\s*(?:[-–—−]|to|至|~)\s*({NUMBER})',
                       r'\1 \2', text, flags=re.I)
    values = [value_number(x) for x in re.findall(NUMBER, separated)]
    if not values or any(value <= 0 or not math.isfinite(value) for value in values):
        raise ValueError('键长必须是有限正值')
    return values


def printed_precision(number):
    if '/' in number or '.' not in number: return 1e-8
    mantissa,_,exponent=number.lower().partition('e')
    return 10.**(int(exponent or 0)-len(mantissa.split('.')[1]))


def valid_label(text, elements):
    m = re.fullmatch(LABEL, text.strip())
    return bool(m and re.match(ELEMENT, text)[0] in elements)


def counted_neighbors(text, elements):
    """Separate element summaries and indexed breakdown; never double count."""
    from modeling_input import parse_count
    matches = []
    for pattern, reverse in [
        (rf'(?<![A-Za-z0-9.])({LABEL})\s*[×x*:]\s*({COUNT})(?![A-Za-z0-9.])', False),
        (rf'(?<![A-Za-z0-9.])({COUNT})\s*(?:个|颗|枚)?\s*(?:(?:equivalent|neighboring)\s+)?({LABEL})(?![A-Za-z0-9])(?:\s*(?:atoms?|原子|neighbors?|neighbours?))?', True),
    ]:
        for m in re.finditer(pattern, text):
            label, count = (m[2],m[1]) if reverse else (m[1],m[2])
            if not valid_label(label,elements): continue
            if any(m.start()<b and m.end()>a for a,b,_,_ in matches): continue
            matches.append((m.start(),m.end(),re.sub('[()]','',label),parse_count(count)))
    elements_only = defaultdict(int); indexed = defaultdict(int)
    for _,_,label,n in sorted(matches):
        (elements_only if label in elements else indexed)[label] += n
    aggregate = defaultdict(int)
    for label,n in indexed.items(): aggregate[re.match(ELEMENT,label)[0]] += n
    inventory = dict(aggregate); inventory.update(elements_only)
    return inventory, dict(indexed), matches


def minimum_neighbors(text, matches, elements):
    """Keep explicit lower limits separate from incomplete exact inventories."""
    element_limits = defaultdict(int); indexed_limits = defaultdict(int); site_limits = {}
    for start, _, label, number in matches:
        if not re.search(r'(?:at\s+least|至少|不少于|不小于)\s*(?:有|包含)?\s*$', text[:start], re.I):
            continue
        if label in elements:
            element_limits[label] += number
        else:
            site_limits[label] = number
            indexed_limits[re.match(ELEMENT, label)[0]] += number
    inventory = dict(indexed_limits); inventory.update(element_limits)
    return inventory, site_limits


COLUMN_ALIASES = {
    'element': ['元素','species','element','元素符号'], 'label': ['标签','label','site','位点'],
    'wyckoff': ['wyckoff','威科夫位置','威科夫'], 'multiplicity': ['多重度','multiplicity'],
    'coords': ['分数坐标','fractional coordinates','fractional','frac coords'],
    'cart_coords': ['笛卡尔坐标','cartesian coordinates','cartesian'],
    'x': ['x','分数x'], 'y':['y','分数y'], 'z':['z','分数z'],
    'occupancy': ['占据率','occupancy','占位率'],
    'coordination': ['配位数','coordination number','cn'],
    'neighbors': ['配位壳层','coordination shell','neighbors','neighbours','邻居','邻居清单'],
    'bonds': ['键长范围','bond range','bond length range','bond lengths','键长'],
    'mean_bond': ['平均键长','mean bond length'],
}


def column_key(text):
    text = re.sub(r'\s*\([^)]*\)\s*','',text.lower()).strip()
    text = re.sub(r'\s+', ' ', text)
    # A bilingual heading is still one field. Do not use substring matching:
    # "average CN" and "weighted coordination number" are different values.
    if re.fullmatch(r'(?:配位数\s*cn|cn\s*配位数|coordination number cn|cn coordination number)', text):
        return 'coordination'
    for key,names in COLUMN_ALIASES.items():
        if text in names: return key
    return None


def read_tables(doc, claims, request):
    sites = []; rows_audit = []; counters = Counter()
    for table in doc.tables:
        headers = doc.cells(table['header']); keys = [column_key(q[0]) for q in headers]
        if 'element' not in keys and 'label' not in keys: continue
        if not any(k in keys for k in ['coords','cart_coords','x','coordination','neighbors']): continue
        for row_number,line in enumerate(table['rows'],1):
            cells = doc.cells(line)
            if len(cells)!=len(keys):
                rows_audit.append({'table':table['id'],'row':row_number,'status':'unrecognized',
                                   'reason':'列数与表头不一致','evidence':doc.line_evidence(line)})
                continue
            data = {k:q for k,q in zip(keys,cells) if k}
            label = data.get('label',('',0,0))[0]
            element = data.get('element',('',0,0))[0]
            if not element and re.match(ELEMENT,label): element=re.match(ELEMENT,label)[0]
            try: Element(element)
            except ValueError: continue
            if element not in request['elements']: continue
            counters[element] += 1
            label = re.sub('[()]','',label) if valid_label(label,request['elements']) else element+str(counters[element])
            if any(s['label']==label for s in sites): label=element+str(counters[element])
            site = {'label':label,'element':element,'source_table':table['id'],'source_row':row_number}
            for k,(text,a,b) in data.items():
                ev=doc.evidence(a,b,table['id'],row_number,headers[keys.index(k)][0])
                field=f'sites.{label}.{k}'; status='validated'; value=None
                try:
                    if k in {'element','label'}: value=element if k=='element' else label
                    elif k in {'coords','cart_coords'}:
                        xyz=re.findall(NUMBER,text)
                        if len(xyz)!=3: raise ValueError('坐标必须有三项')
                        value=[value_number(x) for x in xyz]
                        site['frac_coords' if k=='coords' else 'cart_coords']=value
                        site['coordinate_basis']='fractional' if k=='coords' else 'cartesian'
                        # Retain actual printed precision; evidence contains units.
                        site['coordinate_precision']=max(printed_precision(x) for x in xyz)
                        if k=='cart_coords':
                            header=headers[keys.index(k)][0]
                            factor=10. if re.search(r'\bnm\b',header) else .01 if re.search(r'\bpm\b',header) else 1.
                            value=[x*factor for x in value];site['cart_coords']=value
                            site['coordinate_precision']*=factor
                    elif k in {'x','y','z'}: value=value_number(text)
                    elif k=='wyckoff':
                        if not re.fullmatch(r'\d*[a-z]',text): raise ValueError('无法读取 Wyckoff')
                        value=text; site['wyckoff_input']=text;site['wyckoff_letter']=text[-1]
                    elif k=='multiplicity': value=int(text); site['multiplicity']=value
                    elif k=='occupancy': value=value_number(text);site[k]=value
                    elif k=='coordination':
                        m=re.match(r'\d+',text)
                        if not m: raise ValueError('缺少整数配位数')
                        value=int(m[0]);site[k]=value
                        weighted=re.search(r'(?:加权|weighted)\s*[:=]?\s*(\d+(?:\.\d+)?)',text,re.I)
                        if weighted:
                            site['weighted_coordination']=float(weighted[1])
                            claims.add(f'sites.{label}.weighted_coordination',float(weighted[1]),[ev],parser='table')
                    elif k=='neighbors':
                        value,indexed,matches=counted_neighbors(text,request['elements'])
                        if not matches and text.strip().lower() not in {'none','无','无邻居'}:
                            raise ValueError('未读取邻居数量')
                        site['neighbor_elements']=value;site['neighbor_elements_partial']=False
                        if indexed or not matches:
                            site['neighbor_sites']=indexed;site['neighbor_sites_partial']=False
                        field=f'sites.{label}.neighbor_elements'
                    elif k in {'bonds','mean_bond'}:
                        nums=length_numbers(text)
                        value=[min(nums),max(nums)] if k=='bonds' else nums[0]
                        site['shell_bond_range' if k=='bonds' else 'mean_bond_length']=value
                    else: continue
                    claims.add(field,value,[ev],parser='table')
                except (ValueError,TypeError): status='unknown' if not text or re.search('未知|unknown|^[-?]$',text,re.I) else 'unrecognized'
                rows_audit.append({'table':table['id'],'row':row_number,'column':headers[keys.index(k)][0],
                                   'field':field,'value':value,'status':status,'evidence':ev})
            if all(k in data for k in ['x','y','z']):
                try:
                    site['frac_coords']=[value_number(data[k][0]) for k in ['x','y','z']]
                    site['coordinate_basis']='fractional'
                    site['coordinate_precision']=max(printed_precision(data[k][0]) for k in ['x','y','z'])
                except ValueError: pass
            if 'shell_bond_range' in site:
                for ligand in site.get('neighbor_elements',{}):
                    site.setdefault('bond_ranges',{})[ligand]=site['shell_bond_range']
                    site['bond_range_basis']='aggregate shell bounds; each ligand lies within this envelope'
                    site['bond_interval_only']=True
            sites.append(site)
    return sites,rows_audit


def read_cell(doc, claims, request):
    cell={'basis':'unspecified','site_mode':'unspecified','coordinate_basis':'fractional'}
    for line in doc.lines:
        text=line['text'];ev=doc.line_evidence(line)
        for mention in cell_mentions(text):
            mev=doc.evidence(line['start']+mention['start'],line['start']+mention['end'],line['id'])
            if mention['negative']:
                values=cell.setdefault('excluded_bases',[])
                if mention['basis'] not in values:
                    values.append(mention['basis'])
                    claims.add(f'cell.excluded_bases.{len(values)-1}',mention['basis'],[ev],parser='cell')
            else:
                cell['basis']=claims.add('cell.basis',mention['basis'],[mev],parser='cell')
        if re.search(r'(?:全部|所有|完整).*(?:原子|位点)|full[- ]cell|all atoms in',text,re.I):
            cell['site_mode']=claims.add('cell.site_mode','full-cell',[ev],parser='cell')
        elif re.search(r'不等价位点|inequivalent sites?|asymmetric',text,re.I):
            cell['site_mode']=claims.add('cell.site_mode','asymmetric',[ev],parser='cell')
        patterns={'atom_count':r'(?:单胞原子数|晶胞原子数|cell atoms?|atoms? per cell)\s*[:=]?\s*(\d+)',
                  'Z':rf'\bZ\s*[:=]\s*({NUMBER})',
                  'symprec':rf'\bsymprec\s*[:=]\s*({NUMBER})'}
        for name,pattern in patterns.items():
            m=re.search(pattern,text,re.I)
            if m:
                value=value_number(m[1]); value=int(value) if name=='atom_count' else value
                cell[name]=claims.add(f'cell.{name}',value,[doc.line_evidence(line,m[0])],parser='cell')
        # V= after a volume header, not per-atom volume or a bond range.
        volume=re.search(rf'(?:晶胞体积|cell volume)\s*[:=]?\s*(?:V\s*=\s*)?({NUMBER})',text,re.I)
        if volume:
            value=value_number(volume[1])
            request['length_constraints']['volume']={'value':value,'relative_tolerance':.02,'unit':'Å3','basis':'input_cell'}
            claims.add('length_constraints.volume',value,[doc.line_evidence(line,volume[0])],parser='cell')
    request['cell']=cell
    if cell['basis'] in cell.get('excluded_bases',[]):
        request['warnings'].append('INCONSISTENT: 同一种晶胞约定同时被肯定和否定: '+cell['basis'])


def read_coordinate_lines(doc,claims,request):
    """Explicit bilingual coordinate lists, kept separate from symmetry expansion."""
    rows=[]; table_lines={x['id'] for t in doc.tables for x in [t['header'],t['separator'],*t['rows']]}
    for line in doc.lines:
        if line['id'] in table_lines: continue
        text=line['text']
        m=re.search(rf'(?:Site\s+|位点\s*)?({LABEL})\s*[:：]?\s*(?:{ELEMENT}\s+)?'
                    rf'(?:fractional coordinates?|分数坐标|frac(?:tional)?\s*coords?)\s*[:=]?\s*[\[(]([^\])]+)[\])]',text,re.I)
        if not m or not valid_label(m[1],request['elements']): continue
        nums=re.findall(NUMBER,m[2])
        if len(nums)!=3: continue
        label=re.sub('[()]','',m[1]);site=next((s for s in request['sites'] if s['label']==label),None)
        if site is None:
            site={'label':label,'element':re.match(ELEMENT,label)[0]};request['sites'].append(site)
        site.update(frac_coords=[value_number(n) for n in nums],coordinate_basis='fractional',
                    coordinate_precision=max(printed_precision(n) for n in nums))
        wy=re.search(r'(?:Wyckoff|威科夫)\s*[:=]?\s*(\d+)([a-z])',text,re.I)
        if wy: site.update(multiplicity=int(wy[1]),wyckoff_input=wy[0].split()[-1],wyckoff_letter=wy[2])
        claims.add(f'sites.{label}.coords',site['frac_coords'],[doc.line_evidence(line,m[0])],parser='coordinates')
        rows.append(site)
    return rows


def resolve_center(request, label, text, *, table_sites=False, claims=None):
    """Resolve explicit site ID, or uniquely matching table row fingerprints."""
    label=re.sub('[()]','',label); element=re.match(ELEMENT,label)[0]
    sites=[s for s in request['sites'] if s['element']==element]
    exact=next((s for s in sites if s['label']==label),None)
    if not table_sites:
        # The compatibility reader sometimes loses a parenthesized site ID.
        # Rename only an ungrounded legacy summary, never an already asserted
        # element-wide environment or a site with supplied coordinates.
        bare=next((s for s in sites if s['label']==element),None)
        grounded=claims and any(q['field'].startswith(f'sites.{element}.') for q in claims.items)
        if label!=element and bare and not grounded and not any(k in bare for k in ('frac_coords','cart_coords')):
            if exact:
                request['sites'].remove(bare)
                return exact
            bare['label']=label
            return bare
        if exact: return exact
        site={'label':label,'element':element}; request['sites'].append(site);return site
    if exact: return exact
    wy=re.search(r'Wyckoff\s*[:=]?\s*(\d*[a-z])',text,re.I)
    if wy: sites=[s for s in sites if s.get('wyckoff_letter')==wy[1][-1]]
    cn=re.search(r'(?:配位数|CN)\s*[:=为]?\s*(\d+)|(\d+)\s*配位|'
                 r'(\d+)\s*[- ](?:coordinate|coordinated)\b',text,re.I)
    if cn: sites=[s for s in sites if s.get('coordination')==int(next(q for q in cn.groups() if q))]
    bounds=re.search(r'(?:键长|bond lengths?)\s*[:=]?\s*([\d.]+)\s*[-–]\s*([\d.]+)',text,re.I)
    if bounds:
        wanted=[float(bounds[1]),float(bounds[2])]
        sites=[s for s in sites if s.get('shell_bond_range')==wanted]
    return sites[0] if len(sites)==1 else None


def apply_geometry(site, interpretation, claims, evidence):
    """Keep advisory meanings separate from executable ideal-shape checks."""
    if not (interpretation['candidates'] or interpretation['comparison_references'] or
            interpretation['excluded_shapes'] or interpretation['irregular']):
        return
    path=f'sites.{site["label"]}'
    observations=site.setdefault('geometry_observations',[])
    observations.append(interpretation)
    advisory=bool(not interpretation['hard_shape'] or interpretation['comparison_references'] or
                  interpretation['excluded_shapes'])
    claims.add(f'{path}.geometry_observations.{len(observations)-1}',interpretation,[evidence],
               parser='semantic',status='partial' if advisory else 'validated')
    if interpretation['hard_shape']:
        shape=interpretation['hard_shape']
        site['shape']=claims.add(path+'.shape',shape,[evidence],parser='semantic')
        if site.get('coordination') is None:
            site['coordination']=claims.add(path+'.coordination',GEOMETRIES[shape][1],[evidence],parser='semantic',
                origin='derived',derivation='Vertex count of explicitly stated unqualified geometry',depends_on=[path+'.shape'])
    elif interpretation['irregular']:
        site['geometry_preference']='irregular'
        claims.add(path+'.geometry_preference','irregular',[evidence],parser='semantic',status='partial')


def separate_legacy_site_duplicates(request, element, scope, claims):
    """Keep grounded sites and quarantine compatibility-reader leftovers.

    The legacy reader flattens repeated ordinal inventories into one namespace.
    Semantic claims already read for earlier inventories identify which records
    are grounded; coordinate-bearing records remain available for review but
    cannot silently act as constraints in an unknown domain.
    """
    semantic_labels={
        claim['field'].split('.')[1]
        for claim in claims.items
        if claim.get('parser')=='semantic' and claim.get('field','').startswith('sites.')
    }
    kept=[];unresolved=[];semantic_seen=set()
    for site in request['sites']:
        label=site.get('label','')
        if site.get('element')!=element or not re.fullmatch(re.escape(element)+r'\d+',label):
            kept.append(site);continue
        if label in semantic_labels and label not in semantic_seen:
            kept.append(site);semantic_seen.add(label);continue
        if any(key in site for key in ('frac_coords','cart_coords','wyckoff_letter','occupancy')):
            site=deepcopy(site)
            site['source_label']=label
            site['site_scope_unresolved']=True
            site['label']=f'{label}_unresolved_scope{scope}'
            unresolved.append(site)
            continue
        unresolved.append({**deepcopy(site),'site_scope_unresolved':True,
                           'reason':'旧解析器未区分重复的不等价位点清单，未作为有效约束'})
    if unresolved:
        request.setdefault('unresolved_site_summaries',[]).extend(unresolved)
        request['warnings'].append(
            f'AMBIGUOUS: {element} 的旧位点摘要无法可靠归属到第 {scope} 个不等价位点清单，已隔离待核验')
    request['sites']=kept


def read_semantics(doc, claims, request, table_sites):
    """Ground relations to explicit centers; limited unique-center coreference."""
    from modeling_input import parse_count
    previous_center=None; geometry_ordinals=Counter(); cleared=set(); unknown=[]; relations=[]; resolved_pronouns=[]
    ordinal_scope_counts=Counter(); active_ordinal_scopes={}
    request.pop('graph_dimension',None)
    table_lines={x['id'] for t in doc.tables for x in [t['header'],t['separator'],*t['rows']]}
    # Negated sharing has its own claims. Remove positive legacy matches.
    negated=[]
    for line in doc.lines:
        if line['id'] in table_lines: continue
        text=line['text'];ev=doc.line_evidence(line)
        from fact_text import is_fact_line
        if is_fact_line(text):
            previous_center=None
            continue
        if not text.strip(): previous_center=None;continue
        if re.search(r'^(?:\d+[.)]\s*)?(?:配位多面体|多面体连接)',text): previous_center=None
        clauses=re.split(r'(?<!\d)(?<!No)(?<!no)\.(?!\d)|[。;；]',text)
        for clause in clauses:
            clause=clause.strip()
            if not clause: continue
            cev=doc.line_evidence(line,clause)
            # MP descriptions can number sites inside separate structural
            # domains (for example, the first O site in a cluster and the
            # first O site in a framework). A new inequivalent-site inventory
            # starts a new ordinal namespace for that element.
            site_inventory=re.search(
                r'\bthere\s+are\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+'
                r'inequivalent\s+([A-Z][a-z]?)\s+sites?\b', clause, re.I)
            if site_inventory:
                element=site_inventory[1]
                ordinal_scope_counts[element]+=1
                if ordinal_scope_counts[element]>1 and not table_sites:
                    separate_legacy_site_duplicates(request,element,ordinal_scope_counts[element],claims)
                active_ordinal_scopes[element]=ordinal_scope_counts[element]
            from text_normalization import ordinal_site_subject
            ordinal=ordinal_site_subject(clause)
            subject=re.match(rf'^[-•\s]*(?:For\s+|At\s+|Around\s+|Site constraint:\s*)?({LABEL})(?![A-Za-z0-9])'
                             r'\s*(?:\([^)]*\))?\s*(?=[:：]|的?周围|的?邻近|的?近邻|的?总?配位|'
                             r'is\b|has\b|bonds?\b|中心|[- ]cent(?:red|ered)\b|八面体|四面体|立方体|多面体|element\s*=|–)',clause)
            center=None
            subject_label=ordinal['label'] if ordinal else subject[1] if subject else None
            ordinal_scope=active_ordinal_scopes.get(ordinal['element'],0) if ordinal else 0
            if ordinal and not table_sites and ordinal_scope>1:
                subject_label=f'{subject_label}_scope{ordinal_scope}'
            if subject_label and re.match(ELEMENT,subject_label)[0] in request['elements']:
                center=resolve_center(request,subject_label,clause,table_sites=bool(table_sites),claims=claims)
                if center: previous_center=center
                elif re.search(r'配位|neighbor|surround|geometry|几何',clause,re.I):
                    unknown.append({'text':clause,'reason':'同元素/同 Wyckoff 有多个位点，中心无法唯一归属','evidence':cev})
            elif re.match(r'(?:Its\b|Their\b|它的|其)',clause,re.I):
                # Plural subjects or multiple centers invalidate a singular antecedent.
                if previous_center:
                    center=previous_center
                    resolved_pronouns.append(clause)
                    claims.add(f'sites.{center["label"]}.coreference',center['label'],[cev],parser='semantic',
                               origin='derived',derivation='Unique preceding explicit center in this paragraph')
                else: unknown.append({'text':clause,'reason':'代词的中心不唯一或缺失','evidence':cev})
            if re.match(rf'\s*{LABEL}\s+(?:and|与|和)\s*{LABEL}\s+(?:are|均|都)',clause): previous_center=None
            # A named polyhedral subject also identifies a center, without
            # treating its local formula as a second material composition.
            unit=re.match(rf'^({ELEMENT})({ELEMENT})(\d+)\s+(?:octahedr\w*|tetrahedr\w*|八面体|四面体)',clause)
            if not center and unit and unit[1] in request['elements'] and unit[2] in request['elements']:
                center=resolve_center(request,unit[1],clause,table_sites=bool(table_sites),claims=claims)
                if center: previous_center=center
            tail=clause[ordinal['end']:] if ordinal else clause[subject.end():] if subject else clause
            local=re.split(r'\bto form\b|\bthat share\b|\bwith neighboring\b|\bbonds=|共角|共边|共面',tail)[0]
            geometry_text=re.split(r'\bwith (?:neighboring|adjacent)\b|与.*(?:相邻|邻近)',tail)[0]
            if center:
                label=center['label'];path=f'sites.{label}'
                pairs,indexed,matches=counted_neighbors(local,request['elements'])
                element_limits,site_limits=minimum_neighbors(local,matches,request['elements'])
                explicit_cn=re.search(rf'(?:总?配位数\s*(?:为|是|[:=])?\s*|(?<![A-Za-z])CN\s*[:=]?\s*)({COUNT})(?!\d|\.\d)|'
                                      rf'({COUNT})\s*[- ](?:coordinate|coordinated|fold)\b|'
                                      rf'({COUNT})\s*配位',local,re.I)
                weighted_only=bool(re.search(r'(?:加权|weighted).*?(?:配位数|coordination)',local,re.I)) and not re.search(r'^.*?配位数\s*=',local)
                geometry=qualified_geometry(geometry_text)
                shape=geometry['hard_shape']
                geometry_mentioned=bool(geometry['candidates'] or geometry['comparison_references'] or
                                        geometry['excluded_shapes'] or geometry['irregular'])
                if pairs or explicit_cn or geometry_mentioned:
                    if not table_sites and label not in cleared:
                        # Clear legacy summaries so the evidence arbiter selects first declarations.
                        for k in ['neighbor_elements','neighbor_sites','coordination','shape','geometry_preference']:
                            center.pop(k,None)
                        cleared.add(label)
                    if explicit_cn and not weighted_only:
                        cn=parse_count(next(v for v in explicit_cn.groups() if v))
                        center['coordination']=claims.add(path+'.coordination',cn,[cev],parser='semantic')
                        if cn==0:
                            center['neighbor_elements']={};center['neighbor_elements_partial']=False
                            claims.add(path+'.neighbor_elements',{},[cev],parser='semantic',origin='derived',
                                       derivation='Explicit zero coordination has an empty neighbor inventory')
                    if pairs:
                        partial=bool(re.search(r'including|at least|among|其中|至少|不少于|不小于|部分|例如',local,re.I))
                        full=bool(re.search(r'only|all\b|完整|全部|仅有|第一配位壳层|neighbors? consist|neighbors? are',local,re.I))
                        # A counted shell that forms a stated polyhedron remains
                        # complete even when the shape is distorted or optional.
                        # Derive CN from the inventory, never from a reference motif.
                        full |= bool(geometry['candidates'] and re.search(r'surrounded\s+by|周围有|围绕',local,re.I))
                        total=center.get('coordination')
                        full |= total==sum(pairs.values()) or shape is not None or len(pairs)>1
                        is_partial=partial or not full
                        # Element-scoped breakdowns refine a prior mixed shell;
                        # they are not a new total shell declaration.
                        scoped=bool(re.search(r'(?:oxygen|fluorine|chlorine|bromine|hydrogen|氧|氟|氯|溴|氢).*?(?:neighbors?|邻居|近邻)',local,re.I))
                        field=path+'.neighbor_breakdown' if scoped else path+'.neighbor_elements'
                        inventory={**center.get('neighbor_elements',{}),**pairs} if scoped else pairs
                        chosen=claims.add(field,inventory if scoped else pairs,[cev],parser='semantic',
                                                               status='partial' if is_partial else 'validated')
                        center['neighbor_elements']=chosen
                        center['neighbor_elements_partial']=center.get('neighbor_elements_partial',is_partial) if scoped else is_partial
                        for key,limits in [('neighbor_elements_lower_bounds',element_limits),
                                           ('neighbor_sites_lower_bounds',site_limits)]:
                            if limits:
                                combined_limits={**center.get(key,{}),**limits} if scoped else limits
                                center[key]=claims.add(path+'.'+key,combined_limits,[cev],parser='semantic')
                            elif not scoped:
                                center.pop(key,None)
                        if indexed:
                            combined={**center.get('neighbor_sites',{}),**indexed} if scoped else indexed
                            partial_indexed=partial or sum(combined.values())!=center.get('coordination',sum(combined.values()))
                            center['neighbor_sites']=claims.add(path+'.neighbor_sites',combined,[cev],parser='semantic',
                                status='partial' if partial_indexed else 'validated')
                            center['neighbor_sites_partial']=partial_indexed or set(inventory)!=set(re.match(ELEMENT,l)[0] for l in combined)
                        if total is None and full and not partial:
                            center['coordination']=claims.add(path+'.coordination',sum(pairs.values()),[cev],parser='semantic',
                                origin='derived',derivation='Sum of complete neighbor inventory',depends_on=[path+'.neighbor_elements'])
                    apply_geometry(center,geometry,claims,cev)
            # Geometry lines in exported descriptions contain no unique site label.
            gm=re.search(rf'^[-\s]*({ELEMENT})[–-]({ELEMENT})\s+(\d+)\s*配位多面体.*?几何为\s*(.*)',clause)
            if gm and table_sites:
                element,ligand,cn,geom=gm.groups()
                sites=[s for s in table_sites if s['element']==element]
                ordinal=geometry_ordinals[element];geometry_ordinals[element]+=1
                bounds=re.search(r'键长\s*([\d.]+)\s*[-–]\s*([\d.]+)',clause)
                candidates=[s for s in sites if s.get('coordination')==int(cn)]
                if bounds: candidates=[s for s in candidates if s.get('shell_bond_range')==[float(bounds[1]),float(bounds[2])]]
                if len(candidates)==1: site=candidates[0]
                else:
                    # Ordered one-to-one geometry lists need an explicit assumption, not an arbitrary assignment.
                    site=sites[ordinal] if ordinal<len(sites) and sites[ordinal] in candidates else None
                    if site:
                        claims.add(f'sites.{site["label"]}.geometry_assignment',site['label'],[cev],parser='semantic',
                                   origin='derived',status='partial',derivation='Order of per-element geometry rows matches atom table order')
                if site:
                    apply_geometry(site,qualified_geometry(geom),claims,cev)
            if re.search(r'不共[角边面]|不共享|do(?:es)? not share|no (?:edge|corner|face)[- ]sharing',clause,re.I):
                negated.append(clause)
                claims.add('negated_relations',clause,[cev],parser='semantic')
            # Global pair statistics must not become per-center hard sharing counts.
            if re.search(r'统计得到|每个多面体平均|中心多面体.*平均',clause):
                stats={}
                for noun,mode in [('顶点','corner-sharing'),('棱','edge-sharing'),('面','face-sharing')]:
                    m=re.search(rf'共{noun}\s*({NUMBER})',clause)
                    if m: stats[mode]=value_number(m[1])
                if stats:
                    scope='per_element_average' if '平均' in clause else 'whole_cell_pairs'
                    record={'counts':stats,'basis':scope,'counting_rule':'shared vertices 1/2/>=3; not a proof of geometric faces'}
                    request.setdefault('sharing_statistics',[]).append(record)
                    claims.add(f'sharing_statistics.{len(request["sharing_statistics"])-1}',record,[cev],parser='semantic')
            # Preserve directions and relations even if current geometric checks cannot prove them.
            if re.search(r'共[角边面棱]|share.*?(?:edges?|corners?|faces?)|[- ]sharing',clause,re.I) and not re.search(r'统计得到|每个多面体平均|中心多面体',clause):
                direction=re.search(r'(?:parallel to|along|平行于?|沿)\s*(?:the\s+)?([abc])\s*(?:axis|轴)?',clause,re.I)
                relation={'center_site':center['label'] if center else None,'text':clause,
                          'direction':direction[1].lower() if direction else None,
                          'negative':clause in negated}
                relations.append(relation)
                claims.add(f'semantic_relations.{len(relations)-1}',relation,[cev],parser='semantic',
                           status='validated' if center else 'ambiguous')
                # Ground compatible legacy sharing records to this clause.
                # Counts remain in the executable request and are rechecked
                # whenever finalize_request is called again.
                for i,item in enumerate(request['sharing']):
                    ce=item.get('center_element') or re.match(ELEMENT,item.get('center_site',''))
                    if not isinstance(ce,str): ce=ce[0] if ce else None
                    if center and ce==center['element'] and (unit or re.search('多面体连接|Sharing',clause,re.I)
                            or re.search(rf'{ce}{item["ligand"]}\d+',clause)):
                        claims.add(f'sharing.{i}',deepcopy(item),[cev],parser='semantic')
            network=qualified_network(clause,center['label'] if center else None)
            if network:
                if network['scope']=='whole periodic graph':
                    request['graph_dimension']=claims.add('graph_dimension',network['dimensions'][0],[cev],parser='semantic')
                    request['graph_dimension_basis']=network['validation_basis']
                elif network['scope']=='local polyhedral subnetwork':
                    network['dimension']=network['dimensions'][0]
                    request.setdefault('semantic_networks',[]).append(network)
                    claims.add(f'semantic_networks.{len(request["semantic_networks"])-1}',network,[cev],parser='semantic',status='partial')
                else:
                    request.setdefault('network_annotations',[]).append(network)
                    claims.add(f'network_annotations.{len(request["network_annotations"])-1}',network,[cev],parser='semantic',status='partial')
    if negated:
        request['negated_relations']=negated
        # Legacy reader does not understand negation. Withhold these positive constraints.
        request['sharing']=[]
        request['unverified_terms'].append('已读取否定连接条件；当前候选检查尚未验证: '+'; '.join(negated))
    request['semantic_relations']=relations;request['unresolved_mentions']=unknown
    request['unverified_terms']=[q for q in request['unverified_terms'] if not
        (q.startswith('邻居分项的代词') and any(t in q for t in resolved_pronouns))]


def add_global_evidence(doc,claims,request):
    # Retain explicit legacy/canonical facts with grounded line evidence. The
    # dedicated readers own tables and numeric inventories.
    from crystallographic_consistency import extract_crystal_systems
    for declaration in extract_crystal_systems(doc.normalized):
        claims.add('crystal_system', declaration['value'],
                   [doc.evidence(declaration['start'], declaration['end'])], parser='crystal_system')
    for line in doc.lines:
        text=line['text'];ev=doc.line_evidence(line)
        if re.search(r'化学式|Formula',text,re.I) or request['formula'] in text:
            if request['formula'] in text: claims.add('formula',request['formula'],[ev],parser='formula')
        if re.search(r'空间群|space\s*group',text,re.I):
            from cif_builder import extract_space_group,space_group_number
            symbol=None;declarations=[]
            try:
                symbol,declarations=extract_space_group(text,check_consistency=False)
                if symbol:
                    chosen=next((i for i,item in enumerate(declarations)
                                 if item['symbol'] or item['number'] is not None),None)
                    anchors=list(re.finditer(
                        r'space\s*group|空间群|群号|(?<![A-Za-z])SG(?![A-Za-z])',text,re.I))
                    if chosen is not None and chosen < len(anchors):
                        start,end=_sentence_bounds(text,*anchors[chosen].span())
                        sg_evidence=doc.evidence(line['start']+start,line['start']+end,line['id'])
                    else:
                        sg_evidence=ev
                    claims.add('space_group',space_group_number(symbol),[sg_evidence],parser='space_group')
            except ValueError: pass
            if not symbol and re.search(
                    r'(?:space\s*group|空间群|群号|(?<![A-Za-z])SG(?![A-Za-z]))'
                    r'\s*(?:is|为|是|[:=])?\s*(?:unknown|未知|不确定|not\s+known)',text,re.I):
                anchor=re.search(
                    r'space\s*group|空间群|群号|(?<![A-Za-z])SG(?![A-Za-z])',text,re.I)
                if anchor:
                    start,end=_sentence_bounds(text,*anchor.span())
                    sg_evidence=doc.evidence(line['start']+start,line['start']+end,line['id'])
                    claims.add('space_group',None,[sg_evidence],status='unknown')
        if request.get('prototype') and re.search(r'结构类型|原型|structured|prototype|岩盐|闪锌矿|纤锌矿|钙钛矿',text,re.I):
            claims.add('prototype',request['prototype'],[ev],parser='prototype')
        for key in ['a','b','c','alpha','beta','gamma']:
            alias={'alpha':'(?:alpha|α)','beta':'(?:beta|β)','gamma':'(?:gamma|γ)'}.get(key,key)
            # Chemical symbols B/C in neighbor inventories are case sensitive.
            # Uppercase lattice axes need an explicit lattice context.
            context=bool(re.search(r'晶格|晶胞参数|lattice|cell parameters',text,re.I))
            flags=re.I if context or key not in {'a','b','c'} else 0
            m=re.search(rf'(?<![A-Za-z]){alias}\s*[:=]\s*({NUMBER})',text,flags)
            if m:
                value=value_number(m[1])
                if value<=0 or not math.isfinite(value) or (key not in {'a','b','c'} and value>=180): continue
                request['lattice']=request.get('lattice') or {}
                request['lattice'][key]=claims.add('lattice.'+key,value,[doc.line_evidence(line,m[0])],parser='lattice')
        for site in request['sites']:
            # Canonical grammar and bond-only prose do not need semantic reinterpretation.
            if not re.search(rf'(?<![A-Za-z0-9]){re.escape(site["label"])}(?![A-Za-z0-9])',text): continue
            for key in ['coordination','neighbor_elements','neighbor_sites','shape','wyckoff','bond_ranges']:
                field=f'sites.{site["label"]}.{key}'
                if key in site and not any(q['field']==field for q in claims.items):
                    markers={'coordination':r'CN|配位|coordinate|面体',
                             'neighbor_elements':r'neighbors|周围|bonded|surrounded|配位',
                             'neighbor_sites':r'neighbors|周围|bonded|surrounded|配位',
                             'shape':r'面体|棱柱|pyramid|prism|octa|tetra|cube',
                             'wyckoff':r'Wyckoff|威科夫','bond_ranges':r'bond|键長|键长|bonds='}
                    if re.search(markers[key],text,re.I):
                        claims.add(field,site[key],[ev],parser='canonical_compatibility',
                                   origin='derived' if key=='coordination' and not re.search(r'CN|配位数|coordinate',text,re.I) else 'explicit')


def _sentence_bounds(text,start,end):
    """Return the punctuation-bounded sentence containing a source span."""
    boundary=re.compile(r'(?<!No)(?<!no)(?<!\d)\.(?!\d)|[!?。！？;；\n]',re.I)
    left=0;right=len(text)
    for match in boundary.finditer(text):
        if match.end()<=start:
            left=match.end()
        elif match.start()>=end:
            right=match.start()
            break
    while left<right and text[left].isspace(): left+=1
    while right>left and text[right-1].isspace(): right-=1
    return left,right


def coordinate_data(request,claims):
    sites=[deepcopy(s) for s in request['sites'] if 'frac_coords' in s or 'cart_coords' in s]
    request.pop('explicit_coordinates',None)
    old_checks=request.pop('cell_consistency',{}).get('checks',[])
    obsolete={'INCONSISTENT: '+q['field']+' 与表格/晶格不一致' for q in old_checks}
    request['warnings']=[w for w in request['warnings'] if w not in obsolete]
    request['unverified_terms']=[q for q in request['unverified_terms'] if q !=
        '已读取坐标，但晶格、坐标基底或完整/不等价位点约定不足，暂未直接展开。']
    if not sites: return
    cell=request['cell'];n=cell.get('atom_count');mult=sum(s.get('multiplicity',1) for s in sites)
    mode=cell['site_mode']
    if n==len(sites) and (mode=='full-cell' or
            mode=='unspecified' and all(s.get('multiplicity',1)==1 for s in sites)):
        mode='full-cell';cell['site_mode']='full-cell'
    elif mode=='unspecified' and all('multiplicity' in s for s in sites): mode='asymmetric';cell['site_mode']=mode
    full_metric=all(k in (request.get('lattice') or {}) for k in ['a','b','c','alpha','beta','gamma'])
    request['explicit_coordinates']={'sites':sites,'cell':deepcopy(cell),'site_mode':mode,
        'coordinate_basis':'fractional' if all('frac_coords' in s for s in sites) else 'cartesian',
        'usable':bool(full_metric and mode in {'full-cell','asymmetric'}),
        'printed_coordinate_precision':max(s.get('coordinate_precision',1e-8) for s in sites),
        'scope':'Coordinates refer to the input cell; no conventional-cell multiplicity expansion is assumed.'}
    checks=[]
    complete_rows=len(sites)==len(request['sites'])
    checks.append({'field':'coordinates.all_listed_sites','match':complete_rows,
                   'expected':len(request['sites']),'actual':len(sites)})
    if n is not None and all('multiplicity' in s for s in sites):
        checks.append({'field':'cell.atom_count','match':(len(sites) if mode=='full-cell' else mult)==n,
                       'expected':n,'actual':len(sites) if mode=='full-cell' else mult})
    if mode in {'full-cell','asymmetric'}:
        comp=Composition({e:sum((1 if mode=='full-cell' else s.get('multiplicity',1))*s.get('occupancy',1)
            for s in sites if s['element']==e) for e in request['elements']})
        checks.append({'field':'cell.composition','match':comp.reduced_composition==Composition(request['formula']).reduced_composition,
                       'expected':request['formula'],'actual':comp.formula})
    if mode=='asymmetric' and request.get('space_group'):
        import spglib
        from coordinate_reconstruction import hall_settings
        raw=spglib.get_symmetry_from_database(hall_settings(request['space_group'])[0])
        max_multiplicity=len(raw['rotations'])
        if cell['basis']=='primitive':
            max_multiplicity=len({tuple(r.ravel()) for r in raw['rotations']})
        for site in sites:
            mult=site.get('multiplicity')
            if mult is not None:
                checks.append({'field':f'sites.{site["label"]}.symmetry_multiplicity_bound',
                               'match':mult<=max_multiplicity,'expected':f'<= {max_multiplicity} in stated cell',
                               'actual':mult})
    if full_metric and request['length_constraints'].get('volume'):
        volume=Lattice.from_parameters(**request['lattice']).volume;expected=request['length_constraints']['volume']['value']
        checks.append({'field':'cell.volume','match':abs(volume-expected)<=.01*expected,'expected':expected,'actual':volume})
    request['cell_consistency']={'checks':checks,'consistent':all(q['match'] for q in checks)}
    request['explicit_coordinates']['usable'] &= request['cell_consistency']['consistent']
    for q in checks:
        if not q['match']: request['warnings'].append('INCONSISTENT: '+q['field']+' 与表格/晶格不一致')
    if not request['explicit_coordinates']['usable']:
        request['unverified_terms'].append('已读取坐标，但晶格、坐标基底或完整/不等价位点约定不足，暂未直接展开。')


def claim_request_value(request, field):
    """Resolve a claim path into the current executable request."""
    parts=field.split('.')
    value=request
    if parts[0]=='sites' and len(parts)>2:
        value=next((s for s in request['sites'] if s['label']==parts[1]),{})
        aliases={'coords':'frac_coords','neighbor_breakdown':'neighbor_elements','cart_coords':'cart_coords',
                 'wyckoff':'wyckoff_input','bonds':'shell_bond_range','mean_bond':'mean_bond_length'}
        key=aliases.get(parts[2],parts[2])
        if parts[2] in {'x','y','z'}:
            xyz=value.get('frac_coords') or []
            return xyz['xyz'.index(parts[2])] if len(xyz)==3 else None
        if parts[2]=='wyckoff' and 'wyckoff' in value: key='wyckoff'
        if parts[2]=='coreference': return value.get('label')
        if parts[2]=='geometry_assignment': return value.get('label') if value.get('shape') or value.get('geometry_description') or value.get('geometry_observations') else None
        value=value.get(key)
        parts=parts[3:]
    else: parts=parts[:]
    for part in parts:
        if isinstance(value,dict): value=value.get(part)
        elif isinstance(value,list) and part.isdigit() and int(part)<len(value): value=value[int(part)]
        else: return None
    if field=='length_constraints.volume' and isinstance(value,dict): value=value.get('value')
    return value


def refresh_review(request):
    """Do not reuse stale 'read' flags after constraints were edited/deleted."""
    doc=SourceDocument(request['original_text']);claims=Claims(doc)
    claims.items=request.get('field_claims',[])
    coordinate_data(request,claims)
    for item in claims.items:
        # Claims retain the original extraction and its conflicts. Execution
        # coverage is tracked separately, without changing source evidence.
        actual=claim_request_value(request,item['field']);expected=item['value']
        if item['status']=='partial' and isinstance(expected,dict) and isinstance(actual,dict):
            match=all(actual.get(k)==v for k,v in expected.items())
        else: match=actual==expected
        item['request_validation']='matched' if match else 'missing' if actual is None else 'changed'
        item['current_request_value']=deepcopy(actual)
    request['text_review']=coverage_review(doc,claims,request,request.get('table_audit',[]))
    return request['text_review']


def coverage_review(doc,claims,request,table_audit):
    """Field-level evidence coverage, with special table-cell diagnostics."""
    from fact_text import is_fact_line
    review=[];mentions=[]
    unresolved=request.get('unresolved_mentions',[])
    table_lines={x['id'] for t in doc.tables for x in [t['header'],t['separator'],*t['rows']]}
    markers={
        'space_group':r'空间群|space\s*group', 'lattice':r'晶胞参数|晶格|(?<![A-Za-z])[abc]\s*=',
        'coordination':r'配位数\s*[:=为]|\bCN\s*=|[- ]coordinate\b',
        'neighbor':r'周围|surrounded|bonded to|neighbors? (?:are|consist)|配位壳层',
        'shape':r'几何为|形成.*(?:面体|棱柱)|octahedr|tetrahedr|pyramid|see-saw',
        'sharing':r'共[角边棱面顶]|share.*(?:edge|corner|face)|[- ]sharing',
        'network':r'三维|二维|一维|dimensional|chains?|layers?|网络|骨架',
        'length':r'键长|bond length|晶胞体积|密度|density|cell volume',
    }
    paths={'space_group':['space_group'],'lattice':['lattice.'],'coordination':['.coordination'],
           'neighbor':['.neighbor_'],'shape':['.shape','.geometry_'],'sharing':['sharing','semantic_relations','negated_relations'],
           'network':['graph_dimension','networks','network_annotations','semantic_networks','semantic_relations'],'length':['bond','length_constraints','lattice.']}
    for line in doc.lines:
        if not line['text'].strip() or line['id'] in table_lines: continue
        raw=doc.line_evidence(line);a,b=raw['start'],raw['end']
        local=[q for q in claims.items if any(e['start']<b and e['end']>a for e in q['evidence'])]
        active=[q for q in local if q.get('request_validation','matched')=='matched']
        fields=list(dict.fromkeys(q['field'] for q in active));reasons=[]
        for field,pattern in markers.items():
            # Dedicated fact records already have typed source claims. For
            # example C=1 is a carbon-site count here, not lattice c=1.
            if is_fact_line(line['text']): continue
            if not re.search(pattern,line['text'],re.I): continue
            linked=[q for q in active if any(p in q['field'] for p in paths[field])]
            status='read' if linked else 'unknown' if re.search('未知|unknown',line['text'],re.I) else 'mentioned_unread'
            mentions.append({'field_type':field,'status':status,'evidence':raw,'claims':[q['field'] for q in linked]})
            if status=='mentioned_unread': reasons.append('原文提及但未形成明确字段: '+field)
        reasons.extend(q['reason'] for q in unresolved if q['evidence']['start']<b and q['evidence']['end']>a)
        if any(q['status']=='conflict' for q in local): reasons.append('本行声明与其他字段或声明冲突')
        for q in local:
            if q['parser']=='facts-numeric' and q['status']=='unknown':
                reasons.append('数值事实记录无效或尚未支持，保留原文供核对')
            if '.geometry_observations.' in q['field'] and q['status']=='partial':
                reasons.append('形状包含备选、畸变、推定、比较或否定；已保留语义，尚未验证理想几何')
            if q['field'].startswith(('network_annotations.','semantic_networks.')):
                reasons.append(q['value']['reason'])
            if q['field'].startswith('cell.excluded_bases.'):
                reasons.append('已读取晶胞否定条件；否定本身不指定另一种晶胞')
            if q.get('request_validation','matched')!='matched':
                detail='连接数量或对象' if q['field'].startswith('sharing.') else '字段'
                reasons.append(detail+' 与当前请求不一致或已删除: '+q['field'])
        if re.search('螺旋|交替|chiral|helic|bridging|diphosphate',line['text'],re.I):
            reasons.append('基团/排列细节已保留，尚未建立专用约束')
        ignored=bool(re.match(r'^\s*\d+\.\s*[^:=]+$',line['text'])) or bool(re.search(
            r'数据来源|热力学稳定性|带隙|晶系 / 点群|序参量|算法给出|对称性分析给出',line['text'])) and not fields
        if not fields and not reasons and not ignored and not re.search('详细描述|基本晶体学|原子位点与|配位关系|多面体|其他结构信息',line['text']):
            reasons.append('尚未归类的原文，保留供复核')
        status='partial' if fields and reasons else 'unrecognized' if reasons else 'represented' if fields else 'ignored'
        review.append({'text':raw['quote'],'status':status,'represented_fields':fields,'reasons':list(dict.fromkeys(reasons)),
                       'evidence':raw})
    for row in table_audit:
        reasons=[] if row['status']=='validated' else ['表格字段未读取或明确为未知']
        if any(q['field']==row.get('field') and q.get('request_validation','matched')!='matched' for q in claims.items):
            reasons.append('表格字段与当前请求不一致或已删除')
        review.append({'text':row['evidence']['quote'],'status':'represented' if not reasons else 'partial',
                       'represented_fields':[row.get('field','')],'reasons':reasons,'evidence':row['evidence']})
    return {'method':'dedicated tables + semantic relations + field evidence coverage',
            'scope':'已读取只表示有证据的抽取；几何条件需要另行核验。',
            'sentences':review,'pending_sentences':[q for q in review if q['reasons']],
            'field_mentions':mentions,'table_cells':table_audit}


def extract(text, legacy_reader, *, use_learned=True, review=True):
    doc=SourceDocument(text);claims=Claims(doc)
    request=legacy_reader(doc.prose(),use_learned=use_learned,review=False)
    request.update(schema_version=3,original_text=text,normalized_text=doc.normalized,normalization_changes=doc.changes,
                   source_mapping=doc.mapping,extraction_backend='dedicated numeric/table parsers + bilingual semantic grammar')
    table_sites,table_audit=read_tables(doc,claims,request)
    if table_sites:
        request['sites']=table_sites;request['site_counts_complete']=True
        request['warnings']=[w for w in request['warnings'] if not w.startswith('INCONSISTENT: site consistency:')]
        request['unverified_terms']=[q for q in request['unverified_terms'] if not q.startswith('邻居分项的代词')]
    read_cell(doc,claims,request)
    read_coordinate_lines(doc,claims,request)
    read_semantics(doc,claims,request,table_sites)
    from fact_text import read_fact_lines
    read_fact_lines(doc,claims,request)
    add_global_evidence(doc,claims,request)
    coordinate_data(request,claims)
    for conflict in claims.conflicts:
        request['warnings'].append('INCONSISTENT: 多条原文声明冲突: '+conflict['field'])
    request['field_claims']=claims.items;request['extraction_conflicts']=claims.conflicts
    request['table_audit']=table_audit
    request['extraction_validation']={'schema':'pydantic typed Claim/Evidence, exact source slice verified',
                                      'claims':len(claims.items),'conflicts':len(claims.conflicts)}
    request['text_review']=coverage_review(doc,claims,request,table_audit)
    request['hybrid_review']=True
    if review:
        from text_coverage import REVIEW_PREFIX
        request['unverified_terms'].extend(REVIEW_PREFIX+q['text']+' ['+'; '.join(q['reasons'])+']'
                                           for q in request['text_review']['pending_sentences'])
    from modeling_input import finalize_request
    return finalize_request(request,review=review)
