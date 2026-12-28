"""Measured comparisons of legal equipment-based covenant conversions."""
from dataclasses import dataclass, replace
from itertools import combinations
import json
from pathlib import Path
import re

from .battle_delivery import measurement_gap
from .battle_inputs import BattleInputs
from .battle_standings import MeasuredTables, _table, team_total_requested
from .paired_results import PairedResults, range_conflict
from .operator_aliases import OperatorAliases
from .question_edits import named_destinations


def _requested_wearers(question, roster):
    """Return explicit wearer names, or None when the player left them open."""
    names = tuple(roster)
    if not names:
        return None
    text = re.sub(r"\s+", "", OperatorAliases(names).expand(question))
    token = "(?:" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + ")"
    actor = token + r"(?:[sS][123])?"
    group = actor + r"(?:(?:和|与|及|、|,|，)" + actor + r"){0,7}"
    person_count = r"(?:两|二|三|四|五|六|七|八|[2-8])(?:个)?(?:人|位|名干员)"
    tail = r"(?:都|均|一起|同时|分别)?(?:转职|转)(?!给)"
    pattern = (r"(?:只|仅)(?:让|给|有|安排)?" + "(" + group + ")" + r"(?:" + person_count + r")?" + tail
               + r"|(" + group + r")(?:" + person_count + r")?(?:都|均|一起|同时)" + r"(?:转职|转)(?!给)")
    match = re.search(pattern, text, re.I)
    if match:
        return frozenset(re.findall(token, match[1] or match[2]))
    count_match = re.search(r"(" + person_count + r")(?:都|均|一起|同时)(?:转职|转)", text, re.I)
    if count_match:
        amount = next((int(n) if n.isdecimal() else "零一二三四五六七八".index(n.replace("两","二"))
                       for n in re.findall(r"[二两三四五六七八2-8]", count_match[1])), 0)
        mentioned = set(re.findall(token, text[:count_match.start()]))
        if len(mentioned) == amount:
            return frozenset(mentioned)
    return None


def _protected_gear(question, roster, items):
    """Extract only explicitly protected equipment, by actual owner and item ID."""
    text = OperatorAliases(tuple(roster)).expand(question)
    protected = {}
    for actor, unit in roster.items():
        original = unit.get('items', [])
        if not original:
            continue
        a = re.escape(actor)
        for clause in re.split(r'[，,。；;！？?\n]', text):
            all_gear = (re.search(a + r'(?:的)?(?:其他|原有|原来|现有)?(?:装备|配装).{0,6}(?:不变|不换|保留)', clause)
                        or re.search(a + r'.{0,5}(?:保留|不换)(?:其|他|她)?(?:的)?(?:其他|原有|原来|现有)?(?:装备|配装)', clause))
            if all_gear:
                protected.setdefault(actor, set()).update(original)
            for item in original:
                name = items.get(item, {}).get('name')
                if name and re.search(a + r'.{0,10}(?:保留|不换|不能换)' + re.escape(name)
                                      + r'|' + a + r'.{0,10}' + re.escape(name)
                                      + r'.{0,8}(?:不变|不换|保留|不能换)', clause):
                    protected.setdefault(actor, set()).add(item)
    return protected


def _explicit_wearer_count(question):
    match = re.search(r'(?:都|均|一起|同时)?(?:让)?([两二三四五六七八2-8])(?:个)?(?:人|位|名干员)'
                      r'(?:都|均|一起|同时)(?:转职|转)', question)
    if not match:
        return None
    value = match[1]
    return int(value) if value.isdecimal() else '零一二三四五六七八'.index(value.replace('两', '二'))


def transfer_options(question, destinations, engine_root):
    """Supply a small verified catalog slice, never a canned lineup or winner."""
    if not engine_root or len(destinations) < 2:
        return {}
    try:
        path = Path(engine_root) / 'data/versions/act3autochess-v3_1_1'
        bonds = json.loads((path / 'bonds.json').read_text())
        items = json.loads((path / 'items.json').read_text())
        units = json.loads((path / 'chess.json').read_text())
        roster = {u['name']: set(u['bonds']) for u in units.values()
                  if u.get('visible') and u.get('isGolden') and not u.get('isHidden') and not u.get('isDiy')}
        destinations_by_id = {k:b['name'] for k,b in bonds.items() if b['name'] in destinations}
        if len(destinations_by_id) != len(destinations):
            return {}
        core = {k:b['name'] for k,b in bonds.items() if b.get('isCore') and k not in destinations_by_id}
        before = re.split('转', question, maxsplit=1)[0].strip()
        primary = {k:name for k,name in core.items() if name in before or (
            before.endswith(name[0]) and sum(n.startswith(name[0]) for n in core.values()) == 1)}
        def members(key):
            return [n for n,ids in roster.items() if key in ids]
        options = {}
        for key,name in destinations_by_id.items():
            base = [i for i in items.values() if i.get('giveBondId') == key and not i.get('isGolden')
                    and i.get('itemType') == 'EQUIP' and not i.get('hideInShop')]
            base.sort(key=lambda i:(i['tier'], i['name']))
            options[name] = dict(激活人数=bonds[key]['thresholds'], 天生成员=members(key),
                                 搭档候选=[dict(名称=i['name'], 基础=i['id'], 进阶=i.get('goldenId'))
                                          for i in base[:2]])
        return {'主盟约候选': {n:members(k) for k,n in primary.items()},
                '两边都计人数的队友': [n for n,ids in roster.items() if ids.issuperset(destinations_by_id)],
                '转入盟约': options,
                '转职器': [i['name'] for i in items.values() if i.get('category') == 'BOND_GRANT'
                           and not i.get('isGolden')]}
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
        return {}


def requested_destinations(question, engine_root):
    """Identify explicitly named conversion destinations in player order."""
    if not isinstance(question,str) or not engine_root:
        return ()
    try:
        path=Path(engine_root)/'data/versions/act3autochess-v3_1_1/bonds.json'
        bonds=json.loads(path.read_text())
        names={b['name'] for b in bonds.values() if isinstance(b.get('name'),str) and b['name']}
        return named_destinations(question, names)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return ()


@dataclass(frozen=True)
class TransferComparison:
    summary: str
    tables: MeasuredTables
    missing: tuple
    complete: bool
    # Other conditions still require the assistant's normal request validation.
    controls: tuple
    records: tuple
    destinations: tuple
    focus_counts: tuple = ()
    comparisons: tuple = ()

    @property
    def gap(self):
        missing = ['尚未核实转' + '、转'.join(self.missing)] if self.missing else []
        missing.extend(note for note in self.controls if note.startswith('题设要求'))
        return '；'.join(missing)

    def conflict(self, text):
        if not isinstance(text, str):
            return ''
        if issue := range_conflict(text, self.comparisons):
            return issue
        for match in re.finditer(r'(?<!\d)(\d+|[一二两三四五六七八九十])人(?:伤害)?合计\s*[约为达：:]?\s*([\d,]+(?:\.\d+)?)\s*(万?)', text):
            count = int(match[1]) if match[1].isdigit() else '零一二三四五六七八九十'.index(match[1].replace('两','二'))
            stated = float(match[2].replace(',', '')) * (10000 if match[3] else 1)
            matches = {n for n, value in self.focus_counts if abs(value - stated) <= .51}
            if matches and count not in matches:
                return (f'文中的 {match[2]}{match[3]} 是' + '或'.join(map(str, sorted(matches))) +
                        '名统计对象的伤害合计。盟约激活人数和伤害统计人数需要分开写。')
        names={name:name for name in self.destinations}
        for name in self.destinations:
            short=name[0]
            if sum(other.startswith(short) for other in self.destinations)==1:
                names[short]=name
        token='(?:'+'|'.join(map(re.escape,sorted(names,key=len,reverse=True)))+')'
        pattern=re.compile(r'转('+token+r')(?:的?伤害|的?输出)?(?:都|均|全部|各状态)?比'
                           r'(不转|转'+token+r')(?:的?伤害|的?输出)?(?:都|均|更)?'
                           r'(高|低|多|少)(?:了|约|大约)?(\d+(?:\.\d+)?)?(%)?')
        for part in re.split(r'[。；;\n]',text.replace('**','').replace(',','')):
            compact=re.sub(r'\s+','',part)
            if re.search(r'是否|会不会|可能|假设|如果|若|不确定|待验证',compact):
                continue
            explicit=[r for r in self.records if r[0] in compact]
            selected=(explicit if len(explicit)==1 else list(self.records) if len(self.records)==1 or
                      re.search(r'每(?:个|种)?状态|各状态|全部状态|所有状态|都|均',compact) else [])
            if not selected:continue
            for m in pattern.finditer(compact):
                left=names.get(m[1]); right=names.get(m[2][1:]) if m[2].startswith('转') else None
                if not left or (m[2]!='不转' and not right) or left==right:continue
                sign=1 if m[3] in ('高','多') else -1
                for _,base,values in selected:
                    a=values[self.destinations.index(left)]
                    b=base if right is None else values[self.destinations.index(right)]
                    if (a-b)*sign<=0:
                        return '转职方案领先方向与同目标状态的已测伤害不一致。'
                    if m[4] and m[5]:
                        if b==0:return '比较基准伤害为零，相对百分比未定义。'
                        tolerance=.5*10**(-len(m[4].partition('.')[2]))+.001
                        if abs(abs(a/b-1)*100-float(m[4]))>tolerance:
                            return '转职方案相对提升率与对应基准伤害不一致。'
        return ''


def _layer_pairs(variants, base, result, question, root, ids, requested_layers):
    """Match repeated destinations at the same observed level, independent of labels."""
    groups = {}
    names = tuple(dict.fromkeys(name for name, *_ in variants))
    for name, plan, point, converted, _ in variants:
        bond = next(iter(converted.values()))[0]
        level = point['bonds'][bond]['layers']
        group = groups.setdefault(level, {})
        if name in group:
            return None  # More than one allocation at this level.
        group[name] = plan
    if len(groups) < 2 or len(names) < 2:
        return None
    tables, records, controls, summaries, comparisons = [], [], [], [], []
    parts_complete = True
    missing = set()
    for level, plans in sorted(groups.items()):
        if len(plans) != len(names):
            controls.append(f'题设要求的转职路线在副约 {level} 层尚未配齐。')
            continue
        subset = dict(result, plans=[base[0], *(plans[name] for name in names)])
        # The original batch already passed measurement_gap. Recheck the
        # selected plans together, with the same baseline in every table.
        # Only compare the plans here. Add scope and companion equipment
        # tables once for the entire question, with their own unique IDs.
        part = _compare_batches([subset], question, root, requested_layers)
        if part is None or part.destinations != names:
            return None
        parts_complete = parts_complete and part.complete
        controls.extend(part.controls)
        comparisons.extend(part.comparisons)
        summaries.append(part.summary)
        missing.update(part.missing)
        for table in part.tables.tables:
            tables.append(dict(table, id=f'measured-transfer-{level}',
                               title=f'副约 {level} 层｜' + table['title']))
        records.extend((f'{level}层 {name}', value, others) for name,value,others in part.records)
    if not tables:
        return None
    complete = parts_complete and not missing and not any(note.startswith('题设要求') for note in controls)
    return TransferComparison('\n'.join(summaries), MeasuredTables(tables, ids, '各档副约与同一不转方案对照。'),
                              tuple(sorted(missing)), complete, tuple(dict.fromkeys(controls)),
                              tuple(records), names, comparisons=tuple(comparisons))


def transfer_comparison(results, question, engine_root, *, requested_layers=None):
    """Retain a verified baseline if a later sensitivity probe is unpaired."""
    if not isinstance(results, (list, tuple)) or not isinstance(question, str):
        return None
    if requested_layers is None:
        requested_layers = BattleInputs.parse(question).layers
    measured = [r for r in results if isinstance(r, dict) and r.get('_partial_verified')
                and r.get('complete') and not r.get('warnings')]
    grouped = _compare_batches(measured, question, engine_root, requested_layers)
    if not (grouped and grouped.complete) and len(measured) > 1:
        for batch in reversed(measured):
            single = _compare_batches([batch], question, engine_root, requested_layers)
            if single and single.complete:
                single.tables.lead += '本表只列同批次完整对照，其他试验需按各自条件解读。'
                grouped = single
                break
    if grouped and grouped.complete:
        team = team_total_requested(question)
        return _with_partner_comparisons(_with_scope(grouped, measured, engine_root, team=team),
                                         measured, engine_root, team=team)
    return grouped


def _with_partner_comparisons(comparison, batches, engine_root, *, team=False):
    """Add same-setup partner tests, preserving the original baseline tables."""
    try:
        path = Path(engine_root) / 'data/versions/act3autochess-v3_1_1'
        items = json.loads((path/'items.json').read_text())
        bonds = json.loads((path/'bonds.json').read_text())
        chess = json.loads((path/'chess.json').read_text())
        groups = {}
        for batch in batches:
            if (not batch.get('_partial_verified') or not batch.get('complete') or batch.get('warnings')
                    or batch.get('metric') not in ('leader_damage','damage') or not batch.get('seeds')
                    or not batch.get('rules_revision') or not batch.get('engine_commit') or measurement_gap(batch)
                    or batch.get('sweep') or (batch.get('matrix') or {}).get('equipment')):
                continue
            header = {k:batch.get(k) for k in ('model','targets','target_kind','stage','seeds','window_s',
                'clock','rules','rules_revision','engine_commit','lock_layers','metric')}
            for plan in batch['plans']:
                if len(plan.get('points',())) != 1:
                    continue
                point = plan['points'][0]
                if not point.get('complete'):
                    continue
                roster = plan.get('roster',[])
                by_id = {u['uid']:u for u in roster}
                focus = plan.get('focus',[])
                if not focus or len(set(focus)) != len(focus) or any(uid not in by_id for uid in focus):
                    continue
                changed, normalized = [], []
                for unit in sorted(roster,key=lambda u:u['uid']):
                    gear = unit.get('items',[])
                    if not isinstance(gear,list) or len(gear)>2 or any(g not in items for g in gear):
                        break
                    forms = [g for g in gear if items[g].get('category') == 'BOND_GRANT']
                    if forms:
                        partners = [g for g in gear if g not in forms]
                        if len(forms)!=1 or len(partners)!=1:
                            break
                        partner = partners[0]
                        target = items[partner].get('giveBondId')
                        state = point.get('bonds',{}).get(target,{})
                        thresholds = bonds.get(target,{}).get('thresholds',[])
                        native = chess.get(unit.get('chessId'),{}).get('bonds')
                        if (not isinstance(native,list) or target in native or target not in unit.get('bonds',[])
                                or not thresholds or not state.get('active') or state.get('count',0)<min(thresholds)):
                            break
                        changed.append((unit['name'],target,partner))
                        normalized.append({**unit,'items':sorted([*forms,'<搭档>'])})
                    else:
                        normalized.append(unit)
                else:
                    if not changed or len({bond for _,bond,_ in changed})!=1:
                        continue
                    if any(f.get('warnings') or any(
                            f.get('units',{}).get(uid,{}).get('first_deploy_s') is None or
                            (f.get('panels_first_seed',{}).get(uid,{}).get('skill') or {}).get('number')
                            != by_id[uid].get('skillIndex',-1)+1 for uid in focus)
                           for f in point.get('fights',[])):
                        continue
                    bond = changed[0][1]
                    if bonds[bond]['name'] not in comparison.destinations:
                        continue
                    stable = json.dumps({'header':header,'focus':sorted(focus),'roster':normalized,
                        'layers':plan.get('layers'),'bonds':point.get('bonds'),'placements':plan.get('placements'),
                        'effective':plan.get('effective_output_s'),'warmup':plan.get('warmup_s'),
                        'windows':plan.get('output_windows_s')},sort_keys=True,ensure_ascii=False)
                    assignment = tuple(sorted((actor,partner) for actor,_,partner in changed))
                    values = {f['target']:f['team' if team else 'focus'][batch['metric']] for f in point['fights']}
                    group = groups.setdefault(stable,{'assignments':{},'ambiguous':False,'batch':batch,'bond':bond,
                                                      'actors':('全队（含召唤物等）' if team else '、'.join(by_id[uid]['name'] for uid in focus)),
                                                      'state':point['bonds'][bond]})
                    if assignment in group['assignments'] and group['assignments'][assignment] != values:
                        group['ambiguous'] = True
                    else:
                        group['assignments'][assignment] = values
        additions=[]; summaries=[]
        for group in groups.values():
            if group['ambiguous'] or not 2 <= len(group['assignments']) <= 4:
                continue
            batch=group['batch']; targets=batch['targets']; assignments=group['assignments']
            if any(set(values)!=set(targets) for values in assignments.values()):
                continue
            for first,second in combinations(sorted(assignments),2):
                def describe(assignment):
                    return '、'.join(actor+'：'+items[gear]['name']+('（进阶）' if items[gear].get('isGolden') else '（基础）')
                                    for actor,gear in assignment)
                left,right=assignments[first],assignments[second]
                n1=sum(left[t]>right[t]+.0011 for t in targets)
                n2=sum(right[t]>left[t]+.0011 for t in targets)
                equal=len(targets)-n1-n2
                name=bonds[group['bond']]['name']
                level=group['state']['layers']
                count=group['state']['count']
                brief=(f'{name}{level}层、{count}人激活时的搭档装备对照，'
                       f'{describe(first)} 领先 {n1} 个状态，{describe(second)} 领先 {n2} 个状态，持平 {equal} 个。')
                rows=[]
                ratios=[]
                for target,meta in targets.items():
                    ratio=f'{(right[target]/left[target]-1)*100:+.2f}%' if left[target] else '基准为零'
                    if left[target]:
                        ratios.append((right[target]/left[target]-1)*100)
                    rows.append([meta.get('label',meta.get('name',target)),f'{left[target]:,.2f}',
                                 f'{right[target]:,.2f}',ratio])
                if ratios:
                    brief+=f'后者相对前者变化 {min(ratios):+.2f}% 至 {max(ratios):+.2f}%。'
                if len(ratios)!=len(targets):
                    brief+='部分状态基准伤害为零，变化率未定义。'
                if n1 and n1<=n2:
                    exceptions=[targets[t].get('label',targets[t].get('name',t)) for t in targets
                                if left[t]>right[t]+.0011]
                    brief+='前者领先的状态：'+'、'.join(exceptions)+'。'
                if n2 and n2<=n1:
                    exceptions=[targets[t].get('label',targets[t].get('name',t)) for t in targets
                                if right[t]>left[t]+.0011]
                    brief+='后者领先的状态：'+'、'.join(exceptions)+'。'
                if equal:
                    ties=[targets[t].get('label',targets[t].get('name',t)) for t in targets
                          if abs(left[t]-right[t])<=.0011]
                    brief+='持平的状态：'+'、'.join(ties)+'。'
                metric='对领袖累计伤害' if batch['metric']=='leader_damage' else '累计伤害'
                note=(f'{group["actors"]}的{metric}合计。{batch["model"]}，{batch["window_s"]:g} 战斗秒，'
                      f'{len(batch["seeds"])} 个相同种子取均值。{brief}同一阵容、盟约和目标状态。'
                      '直接比较所列搭档装备，未计其他未测配装的机会成本。')
                additions.append(_table('transfer-partner-'+str(len(additions)), f'{group["actors"]}｜{name}{level}层搭档装备对照',
                    ['目标状态',describe(first),describe(second),'后者相对前者'],rows,note))
                summaries.append(brief)
        if not additions or len(additions)>12:
            return comparison
        comparison.tables.tables.extend(additions)
        return replace(comparison,summary=comparison.summary+'\n'+'\n'.join(summaries))
    except (AttributeError,KeyError,TypeError,ValueError,IndexError,OverflowError,ZeroDivisionError,OSError):
        return comparison


def _with_scope(comparison, batches, engine_root, *, team=False):
    """Separate the output subtotal from bond headcount, including extra trials."""
    rows, totals = [], set()
    try:
        path = Path(engine_root) / 'data/versions/act3autochess-v3_1_1'
        items = json.loads((path / 'items.json').read_text())
        bonds = json.loads((path / 'bonds.json').read_text())
        for batch in batches:
            if batch.get('metric') not in ('leader_damage', 'damage') or measurement_gap(batch):
                continue
            for plan in batch['plans']:
                roster = {u['uid']: u for u in plan['roster']}
                focus = [roster[uid]['name'] for uid in plan['focus']]
                if not focus or len(set(focus)) != len(focus):
                    continue
                for point in plan['points']:
                    if not point.get('complete'):
                        continue
                    for fight in point['fights']:
                        totals.add((len(roster) if team else len(focus),
                                    fight['team' if team else 'focus'][batch['metric']]))
                    partners = set()
                    for u in roster.values():
                        gear = [items[g] for g in u.get('items', [])]
                        if not any(g.get('category') == 'BOND_GRANT' for g in gear):
                            continue
                        for g in gear:
                            key = g.get('giveBondId')
                            if key in bonds and bonds[key]['name'] in comparison.destinations:
                                state = point['bonds'][key]
                                partners.add((bonds[key]['name'], state['count'],
                                              g['name'] + ('（进阶）' if g.get('isGolden') else '（基础）')))
                    for name, count, item in sorted(partners):
                        label = '全队（含召唤物等）' if team else f'{len(focus)}人，' + '、'.join(focus)
                        row = [name, str(count), item, label]
                        if row not in rows:
                            rows.append(row)
    except (KeyError, IndexError, AttributeError, TypeError, OSError, ValueError):
        return comparison
    if len(rows) > len(comparison.destinations) and len(rows) <= 24:
        comparison.tables.tables.insert(0, _table('transfer-scope', '转职与伤害统计范围',
            ['转入盟约', '激活人数', '搭档装备', '伤害合计包括'], rows,
            ('含补测方案。盟约按全部符合条件的干员计数，伤害为同场全队合计。' if team else
             '含补测方案。盟约按全部符合条件的干员计数，伤害仅计列出的成员。')))
    return replace(comparison, focus_counts=tuple(sorted(totals)))


def _compare_batches(results, question, engine_root, requested_layers):
    if not isinstance(question,str) or not re.search(r'转职|转[谢维叙炎萨乌阿莱哥莱]|同构体',question):
        return None
    if not isinstance(results,(tuple,list)) or not engine_root:
        return None
    try:
        path=Path(engine_root)/'data/versions/act3autochess-v3_1_1'
        items=json.loads((path/'items.json').read_text())
        bonds=json.loads((path/'bonds.json').read_text())
        if not isinstance(items,dict) or not isinstance(bonds,dict):return None
        team = team_total_requested(question)
        groups={}
        for r in results:
            if (not isinstance(r,dict) or not r.get('_partial_verified') or not r.get('complete') or r.get('warnings')
                    or not r.get('rules_revision') or not r.get('engine_commit') or not r.get('seeds')
                    or not r.get('targets') or r.get('sweep') or (r.get('matrix') or {}).get('equipment')
                    or r.get('metric') not in ('leader_damage','damage') or measurement_gap(r)):
                continue
            header=json.dumps({k:r.get(k) for k in ('model','targets','target_kind','stage','seeds','window_s',
                'clock','rules','rules_revision','engine_commit','lock_layers','metric')},sort_keys=True,ensure_ascii=False)
            groups.setdefault(header,[]).append(r)
        for grouped in sorted(groups.values(),key=lambda group:-sum(len(r.get('plans',())) for r in group)):
            by_fingerprint={}; ids=set()
            for r in grouped:
                if type(r.get('battle_result_id')) is int:ids.add(r['battle_result_id'])
                for plan in r['plans']:
                    # Repeated batches with identical measured plan are one case.
                    identity=json.dumps({k:v for k,v in plan.items() if k!='label'},sort_keys=True,ensure_ascii=False)
                    by_fingerprint.setdefault(identity,plan)
            plans=list(by_fingerprint.values())
            if not 2 <= len(plans) <= 32 or any(len(p.get('points',()))!=1 for p in plans):continue
            focus=None; analyzed=[]
            for plan in plans:
                point=plan['points'][0]
                if not point.get('complete'):break
                roster=plan['roster']; by_id={u['uid']:u for u in roster}
                slots=plan.get('focus',[])
                if (not slots or len(slots)!=len(set(slots)) or any(s not in by_id for s in slots)
                        or len({u['name'] for u in roster})!=len(roster)):
                    break
                subjects=tuple(sorted((by_id[s]['name'],by_id[s].get('skillIndex')) for s in slots))
                if any(type(i) is not int for _,i in subjects):break
                if focus is None:focus=subjects
                elif subjects!=focus:break
                converted={}; bad=False
                for unit in roster:
                    gear=unit.get('items',[])
                    if not isinstance(gear,list) or len(gear)>2 or any(g not in items for g in gear):
                        bad=True;break
                    forms=[g for g in gear if items[g].get('category')=='BOND_GRANT']
                    if not forms:continue
                    partner=[g for g in gear if g not in forms]
                    if len(forms)!=1 or len(partner)!=1:
                        bad=True;break
                    target=items[partner[0]].get('giveBondId')
                    status=point['bonds'].get(target,{})
                    thresholds=bonds.get(target,{}).get('thresholds',[])
                    if (target not in bonds or target not in unit.get('bonds',[]) or not thresholds
                            or not status.get('active') or status.get('count',0)<min(thresholds)):
                        bad=True;break
                    converted[unit['name']]=(target,partner[0])
                if bad:break
                if converted and len({target for target,_ in converted.values()})!=1:break
                fights={f['target']:f for f in point['fights']}
                if (set(fights)!=set(r['targets']) or any(f.get('warnings') for f in fights.values())
                        or any(f.get('units',{}).get(s,{}).get('first_deploy_s') is None
                               or (f.get('panels_first_seed',{}).get(s,{}).get('skill') or {}).get('number')
                                  != by_id[s]['skillIndex']+1
                               for f in fights.values() for s in slots)):
                    break
                if team:
                    # Preserve each measured team mean and team samples under
                    # the comparison interface, without mutating the archive.
                    if any(len(f.get('team_seed_values') or ()) != len(r['seeds'])
                           or r['metric'] not in f.get('team', {}) for f in fights.values()):
                        break
                    fights={key:{**fight, 'focus':fight['team'], 'seed_values':fight['team_seed_values']}
                            for key,fight in fights.items()}
                analyzed.append((plan,point,converted,fights))
            else:
                bases=[p for p in analyzed if not p[2]]
                alternatives=[p for p in analyzed if p[2]]
                if len(bases)!=1 or not alternatives:continue
                base=bases[0]; base_roster={u['name']:u for u in base[0]['roster']}
                destinations={next(iter(c.values()))[0] for _,_,c,_ in alternatives}
                common_bonds=set(base[1]['bonds'])-destinations
                if any(any(p[1]['bonds'].get(k,{}).get('layers',0)!=base[1]['bonds'][k].get('layers',0)
                           for k in common_bonds) for p in alternatives):
                    continue
                # An already innate bond is not an added conversion.
                if any(any(target in base_roster[name].get('bonds',[]) for name,(target,_) in conv.items()
                           if name in base_roster) for _,_,conv,_ in alternatives):
                    continue
                names={name for name,_ in focus}
                if any(any(name not in {u['name'] for u in p[0]['roster']} for name in names) for p in alternatives):continue
                requested_gaps=[]
                requested_wearers = _requested_wearers(question, base_roster)
                if requested_wearers is not None and any(set(conv) != requested_wearers
                                                         for _,_,conv,_ in alternatives):
                    requested_gaps.append('题设要求的转职者与实测穿戴者不一致。')
                count = _explicit_wearer_count(question)
                if count is not None and any(len(conv) != count for _,_,conv,_ in alternatives):
                    requested_gaps.append(f'题设要求 {count} 人转职，实测转职人数不一致。')
                if requested_wearers is None and re.search(r'(?:只|仅)(?:让|有|安排)[^，,。；;！？?]{1,20}转', question):
                    requested_gaps.append('题设要求的转职者未能在实测阵容中确认。')
                for actor, retained in _protected_gear(question, base_roster, items).items():
                    if any(not retained.issubset(set(next((u.get('items', []) for u in plan['roster']
                                                           if u['name'] == actor), [])))
                           for plan,_,_,_ in alternatives):
                        requested_gaps.append(f'题设要求{actor}保留的装备在实测方案中缺失。')
                if re.search(r'逐领袖|各领袖|六领袖|所有领袖|每个领袖|全部领袖',question):
                    leaders={row.get('boss_id',key) for key,row in r['targets'].items()}
                    if len(leaders)!=6:
                        requested_gaps.append('题设要求逐领袖比较，当前目标未覆盖六位领袖。')
                if re.search(r'前(?:两|二|2)人.{0,5}转|前(?:两|二|2)人.{0,5}一起转',question):
                    ordered=sorted((n for n in names if n in question),key=question.index)
                    if len(ordered)>=2 and any(set(conv)!=set(ordered[:2]) for _,_,conv,_ in alternatives):
                        requested_gaps.append('题设要求前两人转职，实测转职者不一致。')
                for actor in base_roster:
                    if re.search(re.escape(actor)+r'\s*(?:S[123])?\s*不转',question,re.I):
                        if any(actor in conv for _,_,conv,_ in alternatives):
                            requested_gaps.append(f'题设要求{actor}不转职，实测与之不一致。')
                for _, point, conv, _ in alternatives:
                    target = next(iter(conv.values()))[0]
                    name = bonds[target]['name']
                    if name in requested_layers:
                        level = requested_layers[name][0]
                        if point['bonds'][target].get('layers') != level:
                            requested_gaps.append(f'题设要求{name} {level} 层，实测层数不一致。')
                changed_team=False; replaced_gear=False
                for plan,_,conv,_ in alternatives:
                    roster={u['name']:u for u in plan['roster']}
                    if set(roster)!=set(base_roster):changed_team=True
                    for name in set(roster)&set(base_roster):
                        left,right=base_roster[name],roster[name]
                        # Ignore actual converted bond and gear only on wearers.
                        if name in conv:
                            if left.get('items'):replaced_gear=True
                            def stable(unit):return {k:v for k,v in unit.items() if k not in ('items','bonds')}
                        else:
                            def stable(unit):return unit
                        if stable(left)!=stable(right):changed_team=True
                # Identify only the destination from actual equipment, not model labels.
                variants=[]
                for plan,point,conv,fights in alternatives:
                    target=next(iter(conv.values()))[0]
                    variants.append((bonds[target]['name'],plan,point,conv,fights))
                if len({name for name,*_ in variants})!=len(variants):
                    paired = _layer_pairs(variants, base, r, question, engine_root, ids, requested_layers)
                    if paired:
                        return paired
                    continue
                data=[]
                for target,meta in r['targets'].items():
                    base_damage=base[3][target]['focus'][r['metric']]
                    values=[v[4][target]['focus'][r['metric']] for v in variants]
                    if any(type(x) not in (int,float) or x<0 for x in [base_damage,*values]):break
                    data.append((meta.get('label',meta.get('name',target)),base_damage,values))
                else:
                    if not data or len(data)>30:continue
                    lines=[f'{r["model"]}，{r["window_s"]:g} 战斗秒，{len(r["seeds"])} 个相同种子均值。',
                           ('输出范围：全队伤害（含召唤物等）。' if team else
                            '输出成员：'+'、'.join(f'{name} S{skill+1}' for name,skill in focus)+'。')]
                    common = []
                    for key, state in base[1]['bonds'].items():
                        if (key in bonds and state.get('active') and
                                all(p[1]['bonds'].get(key)==state for p in alternatives)):
                            label = f'{bonds[key]["name"]} {state["count"]} 人'
                            if state.get('layers'):
                                label += f' {state["layers"]} 层'
                            common.append(label)
                    if common:
                        lines.append('共同激活：'+'、'.join(common)+'。')
                    for name,plan,point,conv,_ in variants:
                        gear='、'.join(f'{actor}：{items[item]["name"]}'+('（进阶）' if items[item].get('isGolden') else '（基础）')
                                      for actor,(_,item) in sorted(conv.items()))
                        state=point['bonds'][next(iter(conv.values()))[0]]
                        lines.append(f'转{name}，实际 {state["count"]} 人、{state["layers"]} 层已激活。转职与搭档：{gear}。')
                    comparisons = ()
                    if len(variants) == 2:
                        levels = {p['bonds'][next(iter(c.values()))[0]]['layers'] for _,_,p,c,_ in variants}
                        paired = PairedResults.measure(
                            tuple(v[0] for v in variants), next(iter(levels)) if len(levels)==1 else None,
                            r, (variants[0][4], variants[1][4]), base[3])
                        if paired:
                            comparisons = (paired,)
                            lines.append(paired.summary())
                    warnings=list(dict.fromkeys(requested_gaps))
                    if changed_team:
                        warnings.append('方案间存在队友、练度或非转职装备差异，不能把总差额归因于转职。')
                        if re.search(r'别换|不换|保持.{0,6}队友|队友不变|固定队友|相同队伍|同队|其他.{0,4}不变', question):
                            warnings.append('题设要求保持队友或其他条件一致，现有方案尚不满足。')
                    if replaced_gear:warnings.append('不转基准已有装备被替换，方案差已包含该装备损失。')
                    if len(variants) > 1:
                        lines.append('各转职方案的搭档装备不同，差值包含装备效果。')
                    warnings.append('未穷举不转职时其他配装，不能将方案差直接等同装备机会成本后的净收益。')
                    lines.extend(warnings)
                    headers=['目标状态','不转伤害']+[f'转{name}伤害 / 相对不转' for name,*_ in variants]+['转职方案较高']
                    rows=[]
                    for label,baseline,values in data:
                        ratios=[f'{v:,.2f} / {(v/baseline-1)*100:+.2f}%' if baseline else f'{v:,.2f} / 基准为零'
                                for v in values]
                        high=max(values)
                        wins='、'.join(variants[i][0] for i,v in enumerate(values) if abs(v-high)<=.0011)
                        rows.append([label,f'{baseline:,.2f}',*ratios,wins])
                    # Explicitly preserve untested requested destinations.
                    asked_names=set(requested_destinations(question,engine_root))
                    asked={key for key,b in bonds.items() if b['name'] in asked_names}
                    observed={next(iter(conv.values()))[0] for _,_,conv,_ in alternatives}
                    missing=tuple(sorted(bonds[k]['name'] for k in asked-observed))
                    if missing:lines.append('尚未测出：'+'、'.join(missing)+'。')
                    note=''.join(lines)
                    table=_table('transfer-0',('全队' if team else '、'.join(n for n,_ in focus))+'｜转职前后累计伤害',headers,rows,note)
                    lead=('表中为同场全队在相同目标状态下的合计伤害（含召唤物等）。' if team else
                          '表中为所列成员在相同目标状态下的合计伤害。')
                    tables=MeasuredTables([table],ids,lead)
                    pending=bool(missing or requested_gaps or any(note.startswith('题设要求') for note in warnings))
                    return TransferComparison('\n'.join(lines),tables,missing,not pending,tuple(warnings),
                                              tuple(data),tuple(name for name,*_ in variants),comparisons=comparisons)
        return None
    except (AttributeError,KeyError,TypeError,ValueError,IndexError,OverflowError,ZeroDivisionError,OSError):
        return None
