"""Conservative sentence review for provisional output, preserving original text.

This is a finite reader audit, not a promise to recognize every possible fact.
Unclassified prose is retained for review instead of silently counted as passed.
"""
import re



REVIEW_PREFIX = '待核验原句: '


def review_sentences(request, split_sentences, normalize_text):
    review = []
    for raw in split_sentences(request.get('original_text', '')):
        raw = raw.strip()
        if not raw:
            continue
        text = normalize_text(raw)
        reasons = []; fields = []
        if not text or re.fullmatch(r'\s*#{1,6}\s*\d+[.)、]?\s*', raw) or re.fullmatch(r'(?:\|\s*:?-+:?\s*)+\|?', text) or re.fullmatch(r'(?:\d+[.)、]?\s*)?(?:基本晶体学信息|局部配位环境|多面体连接方式|'
                                   r'网络与连接|键长信息|结构描述|晶体学信息|基本信息|说明|参考信息)', text):
            review.append({'text': raw, 'status': 'ignored', 'represented_fields': [], 'reasons': []})
            continue
        if re.fullmatch(r'(?:其余|其他|其它|所有|全部)?(?:信息|条件)?(?:均|都)?(?:为|是)?未知[。.! ]*|'
                        r'(?:all|other|remaining) (?:information|details|conditions) (?:are )?unknown[.! ]*', text, re.I):
            review.append({'text': raw, 'status': 'unspecified', 'represented_fields': [], 'reasons': []})
            continue
        try:
            from modeling_input import parse_text
            local = parse_text('Formula: ' + request['formula'] + '\n' + text, review=False)
        except (ValueError, KeyError, TypeError) as exc:
            local = {}; reasons.append('该句条件读取失败: ' + str(exc))
        if request['formula'] in text or re.search(r'化学式|\bformula\b|\bcomposition\b', text, re.I):
            fields.append('composition_or_prototype')
        if re.search(r'空间群|space\s*group|\bSG\b|群号', text, re.I):
            if local.get('space_group') and local.get('space_group') == request.get('space_group'):
                fields.append('space_group')
            elif not re.search(r'未知|unknown', text, re.I):
                reasons.append('空间群没有形成可检查条件')
            else:
                fields.append('space_group_unknown')
        if re.search(r'结构类型|原型|\bprototype\b|\bstructured\b', text, re.I):
            if local.get('prototype') and local.get('prototype') == request.get('prototype'):
                fields.append('prototype')
            elif re.search(r'未知|unknown', text, re.I):
                fields.append('prototype_unknown')
        site_values = False
        for site in local.get('sites', []):
            retained = next((s for s in request['sites'] if s['label'] == site['label']), None)
            if not retained:
                reasons.append('该句位点没有保留在最终读取条件中: ' + site['label'])
                continue
            for key in ['coordination', 'shape', 'wyckoff', 'neighbor_elements', 'neighbor_sites']:
                if site.get(key) is None:
                    continue
                if isinstance(site[key], dict):
                    matches = all(retained.get(key, {}).get(k) == v for k, v in site[key].items())
                else:
                    matches = retained.get(key) == site[key]
                if matches:
                    site_values = True
                else:
                    reasons.append(f'该句 {site["label"]} 的 {key} 未完整保留或与其他句冲突')
        if site_values:
            fields.append('site_environment')
        # Learned-assisted grounded inventory and the GUI reader's variants.
        subject = re.search(r'(?:^|\b(?:For|At|Around)\s+)([A-Z][a-z]?(?:\(\d+\)|\d+)?)\s*'
                            r'(?:[:,]|的?周围|的?近邻|的?邻近|的?配位)', text, re.I)
        if re.search(r'\bneighbou?rs?\b|周围|近邻|配位|\bCN\s*[:=]|coordinate|bonded to|surrounded by', text, re.I) and 'site_environment' not in fields:
            reasons.append('邻居或配位条件没有归属到明确的已解析位点')
        if re.search(r'(?:inequivalent|不等价).*?(?:sites?|位点)|(?:sites?|位点).*?(?:inequivalent|不等价)', text, re.I):
            if not request.get('site_counts_complete'):
                reasons.append('精确不等价位点数尚未建立完整数量约束')
        sharing_words = re.search(r'共[角边面]|共享|(?:corner|edge|face)[- ]sharing|'
                                  r'\b(?:shares?|sharing|shared)\b.*\b(?:corners?|edges?|faces?)\b', text, re.I)
        if sharing_words:
            relations = local.get('sharing', [])
            if not relations:
                reasons.append('多面体连接没有形成中心、配体和连接方式的可检查条件')
            else:
                fields.append('sharing')
                for relation in relations:
                    if not any(all(candidate.get(k) == relation.get(k) for k in
                                   ['center_site', 'center_element', 'partner_element', 'ligand', 'counts', 'opposite_modes'])
                               for candidate in request['sharing']):
                        reasons.append('该句连接条件没有完整保留在建模请求中')
                if re.search(r'\bopposite\b|相对|对边', text, re.I) and not any(q.get('opposite_modes') for q in relations):
                    reasons.append('共享位置的相对方向尚未建立检查')
                if re.search(r'混合配体|[A-Z][a-z]?[A-Z][a-z]?\d+[A-Z][a-z]?\d+', text):
                    reasons.append('混合配体多面体的整个边或面尚未完成核验')
            # Compare explicit edge/corner/face quantities with the final
            # request even if a later generic-sharing clause overwrote them.
            from modeling_input import COUNT, parse_count
            nouns = {'corner': 'corner-sharing', 'edge': 'edge-sharing', 'face': 'face-sharing',
                     '角': 'corner-sharing', '边': 'edge-sharing', '面': 'face-sharing'}
            quantities = re.finditer(rf'({COUNT})\s*(?:opposite\s+|相对的?\s*)?'
                                    r'(corners?|edges?|faces?|(?:条|个)?[角边面])(?![A-Za-z]|体)', text, re.I)
            for quantity in quantities:
                noun = re.sub(r'^[条个]|s$', '', quantity[2].lower())
                mode = nouns[noun]; number = parse_count(quantity[1])
                if not any(relation.get('counts', {}).get(mode) == number for relation in request['sharing']):
                    reasons.append('原句明确给出的连接数量尚未完整形成对应约束')
        if re.search(r'\b(?:chains?|layers?|framework|network)\b|链|层|网络|框架', text, re.I):
            if local.get('networks') and all(q in request.get('networks', []) for q in local['networks']):
                fields.append('network')
            elif local.get('graph_dimension') is not None and local['graph_dimension'] == request.get('graph_dimension'):
                fields.append('graph_dimension')
                if re.search(r'\b(?:chains?|layers?)\b|链|层|平行|along|parallel', text, re.I):
                    reasons.append('整体维度已读取，具体链或层的中心、配体与连接方向仍待核验')
            else:
                reasons.append('该句的链、层或框架条件尚未逐句核验；整体维度不能替代具体连接')
        if re.search(r'parallel to|perpendicular to|along (?:the )?[abc]|\b[abc]\s*axis|'
                     r'沿\s*[abc]|平行|垂直|\[[0-9 -]+\]|晶面|Miller', text, re.I):
            reasons.append('方向或晶面条件尚未建立对应的坐标检查')
        if re.search(r'bridging|diphosphate|桥接|基团|螺旋|手性|helic|chiral|alternat', text, re.I):
            reasons.append('基团、桥接或排列细节尚未完成专门核验')
        if re.search(r'键长|bond length|\bbonds?\b.*(?:Å|angstrom|pm|nm)|'
                     r'晶格|\blattice\b|(?<![A-Za-z])[abc]\s*=|体积|\bvolume\b|密度|\bdensity\b', text, re.I):
            scale = False
            if local.get('lattice'):
                matches = all(request.get('lattice', {}).get(k) == v for k, v in local['lattice'].items()) if request.get('lattice') else False
                scale |= matches
                if not matches: reasons.append('该句晶格值未保留或与其他句冲突')
            for key, value in local.get('length_constraints', {}).items():
                matches = request.get('length_constraints', {}).get(key) == value
                scale |= matches
                if not matches: reasons.append('该句尺度条件未保留或与其他句冲突: ' + key)
            for site in local.get('sites', []):
                retained = next((s for s in request['sites'] if s['label'] == site['label']), {})
                for ligand, bounds in site.get('bond_ranges', {}).items():
                    matches = retained.get('bond_ranges', {}).get(ligand) == bounds
                    scale |= matches
                    if not matches: reasons.append('该句键长范围未保留或与其他句冲突: ' + site['label'] + '-' + ligand)
            if scale:
                fields.append('length_scale')
            elif not re.search(r'未知|unknown', text, re.I):
                reasons.append('长度尺度没有形成可检查条件')
        reasons.extend(term for term in local.get('unverified_terms', []) if term not in reasons)
        reasons.extend(local.get('warnings', []))
        # Entirely unfamiliar sentences are retained; no classifier confidence
        # can turn an ungrounded sentence into a verified crystal constraint.
        if not fields and not reasons:
            reasons.append('该句尚未归类为可核验的结构条件，保留原文供复核')
        review.append({'text': raw, 'status': 'partial' if fields and reasons else
                       'unrecognized' if reasons else 'represented',
                       'represented_fields': list(dict.fromkeys(fields)), 'reasons': list(dict.fromkeys(reasons))})
    return {'method': 'conservative sentence coverage, finite rule reader',
            'scope': 'represented 表示条件已被读取，不表示候选已满足；规则不能保证识别任意自然语言中的全部条件。',
            'sentences': review,
            'pending_sentences': [s for s in review if s['reasons']]}
