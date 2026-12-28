"""Compare measured direct and wave-window damage on matching conditions."""
from dataclasses import dataclass
import json
from math import isfinite
import re

from .battle_delivery import measurement_gap
from .battle_standings import MeasuredTables, _table


def _num(v):
    return type(v) in (int, float) and isfinite(v) and v >= 0


def _mentioned_skills(question, actor, skills):
    patterns = []
    for a,b in (skills,skills[::-1]):
        patterns.append(re.escape(actor) + r'\s*(?:的|分别|使用|用|带|技能|选择|考虑|采用|是|为|\s)*'
                        + a + r'\s*(?:和|与|及|、|/|或|还是|换成|换|对比|比较|vs\.?)\s*'
                        + '(?:' + re.escape(actor) + r'\s*)?' + b + r'(?!\d)')
    return any(re.search('|'.join(patterns),part,re.I) for part in re.split(r'[，。；;！？?]',question))


_ADD_WINDOW = re.compile(r'(?:杂兵|小兵|每批|出怪)[^，；。！？]{0,10}?(?:可打|停留|持续|能打|可被攻击)'
                         r'\s*(\d+(?:\.\d+)?)\s*(?:战斗)?秒')


def _wave_settings_match(rules, question):
    sides = {key for pattern,key in (('双人(?:单侧|模板)','paired'), ('单人(?:单侧|模板)','solo'))
             if re.search(pattern, question)}
    if len(sides) == 1 and rules.get('wave_side') not in sides:
        return False
    # A skill duration or the total fight length is not the lifetime of an add.
    windows = set(_ADD_WINDOW.findall(question))
    return len(windows) != 1 or rules.get('add_duration_s') == float(next(iter(windows)))


def paired_gap(results, question):
    """Require both requested models, even if one tool call previously passed."""
    groups = {'L1': [], 'L2': []}
    for r in results:
        if (r.get('model') not in groups or not r.get('_partial_verified') or not r.get('complete')
                or r.get('warnings') or r.get('skills_missing_for_comparison') or r.get('missing_focus')):
            continue
        if r['model']=='L2' and not _wave_settings_match(r.get('rules',{}),question):
            continue
        groups[r['model']].append(r)
    missing = [m for m, runs in groups.items() if not runs]
    if missing:
        return "还缺" + "、".join(missing) + "的有效结果，请核对杂兵模板、停留时间和题设条件。"
    # Require a matching scenario per explicitly compared skill. Other
    # experiments (for example, an extra wave window) may still be present.
    coverage = {'L1':set(), 'L2':set()}
    requested = set()
    for model,runs in groups.items():
        for r in runs:
            for plan in r.get('plans',[]):
                for unit in plan.get('roster',[]):
                    actor, index = unit.get('name'), unit.get('skillIndex')
                    if not actor or type(index) is not int or unit.get('uid') not in plan.get('focus',[]):
                        continue
                    for left,right in (('S1','S2'),('S1','S3'),('S2','S3')):
                        if _mentioned_skills(question,actor,(left,right)):
                            requested.update(((actor,left),(actor,right)))
                    if (actor,f'S{index+1}') not in requested:
                        continue
                    for point in plan.get('points',[]):
                        common = [r.get(key) for key in ('engine_commit','rules_revision','window_s','seeds','lock_layers')]
                        common.extend((plan['roster'],point.get('bonds'),plan.get('output_windows_s'),
                                       plan.get('warmup_s'),plan.get('effective_output_s')))
                        fingerprint = json.dumps(common,sort_keys=True)
                        for target in r.get('targets',{}):
                            coverage[model].add((actor,f'S{index+1}',target,fingerprint))
    if requested:
        common = coverage['L1'] & coverage['L2']
        if not requested <= {c[:2] for c in common}:
            return "两种模型尚未按相同阵容、目标、时长和种子测齐所问技能。"
    return ''


@dataclass(frozen=True)
class WaveComparison:
    summary: str
    actor: str
    skills: tuple
    targets: dict
    cells: dict
    tables: MeasuredTables

    def conflict(self, text):
        if not isinstance(text,str):
            return ''
        for part in re.split(r'[。；;\n]',text.replace('**','').replace(',','')):
            compact=re.sub(r'\s+','',part)
            targets=[k for k,v in self.targets.items() if any(x and x in compact for x in (v.get('label'),v.get('state')))]
            if not targets and len(self.targets)==1:
                targets=list(self.targets)
            models=re.findall(r'L[12]',compact,re.I)
            models=list(dict.fromkeys(m.upper() for m in models))
            if len(targets)!=1:
                continue
            target=targets[0]
            # Only compare an explicitly model- and skill-labelled damage claim.
            if len(models)==1:
                model=models[0]
                pat=r'(S[123])(?:的)?(?:个人)?(对领袖伤害|领袖伤害|全敌伤害|总伤害)(?:为|是|约|达|[:：=])*' \
                    r'(\d+(?:\.\d+)?)(万|亿)?(?![\d.%层秒])'
                for m in re.finditer(pat,compact,re.I):
                    skill=m[1].upper()
                    if skill not in self.skills:
                        continue
                    metric='leader_damage' if '领袖' in m[2] else 'damage'
                    actual=self.cells[(model,skill,target)][metric]
                    scale={'万':1e4,'亿':1e8}.get(m[4] or '',1)
                    tolerance=scale*.5*10**(-len(m[3].partition('.')[2]))+.001
                    if abs(float(m[3])*scale-actual)>tolerance:
                        return f'{model} {skill} 的{m[2]}与同目标实测不一致。'
            # Explicit percentage for adding waves to the leader damage.
            change=re.search(r'(S[123]).{0,8}(?:领袖伤害|打领袖).{0,10}(?:提升|增加|上升|降低|下降|减少)'
                             r'(?:了|约)?(\d+(?:\.\d+)?)%',compact,re.I)
            if change and ('杂兵' in compact or '波次' in compact or set(models)=={'L1','L2'}):
                skill=change[1].upper()
                if skill in self.skills:
                    lo=self.cells[('L1',skill,target)]['leader_damage']
                    hi=self.cells[('L2',skill,target)]['leader_damage']
                    if lo:
                        expected=(hi/lo-1)*100
                        sign=-1 if re.search('降低|下降|减少',change[0]) else 1
                        tolerance=.5*10**(-len(change[2].partition('.')[2]))+.001
                        if abs(sign*float(change[2])-expected)>tolerance:
                            return f'{skill} 加入波次后的领袖伤害变化率与 L1 基准不一致。'
            # Claims that the ordering reverses are only decided when both
            # skills have distinct values in both independently verified runs.
            if (re.search(r'(?:反转|逆转)',compact)
                    and not re.search(r'是否|会不会|有没有|能否|不确定|无法判定|可能|待验证|尚未核实',compact)):
                a,b=self.skills
                d1=self.cells[('L1',a,target)]['leader_damage']-self.cells[('L1',b,target)]['leader_damage']
                d2=self.cells[('L2',a,target)]['leader_damage']-self.cells[('L2',b,target)]['leader_damage']
                if abs(d1)>.0011 and abs(d2)>.0011:
                    negated=bool(re.search(r'没有反转|并未反转|未发生反转|不会反转|不反转|未反转|没有逆转|未逆转',compact))
                    actual=d1*d2<0
                    if actual == negated:
                        return '有无反转与两种模型下同目标的技能伤害排序不一致。'
        return ''


def wave_comparison(results, question):
    """Only produce facts for one L1/L2 pair with a fully matched setup."""
    if not isinstance(question,str) or not isinstance(results,(tuple,list)):
        return None
    if (not re.search(r'L1',question,re.I) or not re.search(r'L2',question,re.I)
            or not re.search(r'波次|杂兵|小兵|出怪',question)
            or not re.search(r'领袖伤害|对领袖|打领袖|boss伤害|首领伤害',question,re.I)):
        return None
    found=[r for r in results if isinstance(r,dict) and r.get('_partial_verified') and r.get('complete')
           and not r.get('warnings') and r.get('model') in ('L1','L2')]
    if len(found)>8:
        return None
    try:
        unique={}
        for result in found:
            # Only collapse byte-identical numerical records with different
            # archive identifiers. Different calculations remain distinct.
            content={k:v for k,v in result.items() if k not in ('battle_result_id','_partial_verified')}
            fingerprint=json.dumps(content,sort_keys=True,ensure_ascii=False)
            unique.setdefault(fingerprint,result)
        valid=list(unique.values())
        if len(valid)!=2 or {r['model'] for r in valid}!={'L1','L2'}:
            return None
        by_model={r['model']:r for r in valid}
        a,b=by_model['L1'],by_model['L2']
        if any(not r.get('rules_revision') or measurement_gap(r) or r.get('sweep') or r.get('matrix')
               or r.get('skills_missing_for_comparison') or r.get('missing_focus') for r in valid):
            return None
        shared=('engine_commit','rules_revision','targets','target_kind','stage','seeds','window_s','lock_layers','metric','clock')
        if any(a.get(k)!=b.get(k) for k in shared) or not a.get('seeds') or not a.get('targets'):
            return None
        if a['metric'] not in ('damage','leader_damage'):
            return None
        a_rules=a.get('rules') or {};b_rules=b.get('rules') or {}
        if a_rules!={k:v for k,v in b_rules.items() if k not in ('wave_side','add_duration_s')}:
            return None
        if not _wave_settings_match(b_rules, question):
            return None
        windows = list(re.finditer(r'(\d+(?:\.\d+)?)\s*战斗秒', _ADD_WINDOW.sub('',question)))
        if len(windows) == 1:
            if a.get('window_s') != float(windows[0][1]):
                return None
        cells={}; actor=None;skills=None; baselines={}; comparison_setup=None
        for model in ('L1','L2'):
            r=by_model[model]; current=set()
            for p in r['plans']:
                focus=p.get('focus',[]);roster={u['uid']:u for u in p['roster']}
                if len(focus)!=1 or focus[0] not in roster:
                    return None
                operator=roster[focus[0]];name=operator['name'];index=operator.get('skillIndex')
                if type(index) is not int or index not in (0,1,2) or actor is not None and actor!=name:
                    return None
                actor=name; skill=f'S{index+1}'
                if skill in current or len(p.get('points',()))!=1:
                    return None
                current.add(skill);point=p['points'][0]
                if not point.get('complete'):
                    return None
                base=json.dumps({'roster': p['roster'], 'focus':focus, 'positions':p.get('placements'),
                  'layers':p.get('layers'), 'bonds':point.get('bonds'), 'effective':p.get('effective_output_s'),
                  'warmup':p.get('warmup_s'),'windows':p.get('output_windows_s')},sort_keys=True,ensure_ascii=False)
                if model=='L1':baselines[skill]=base
                elif baselines.get(skill)!=base:return None
                common=json.dumps({
                  'roster':[{k:v for k,v in u.items() if not (u['uid']==focus[0] and k=='skillIndex')}
                            for u in p['roster']],
                  'focus':focus, 'layers':p.get('layers'), 'bonds':point.get('bonds'),
                  'effective':p.get('effective_output_s'), 'warmup':p.get('warmup_s'),
                  'windows':p.get('output_windows_s')},sort_keys=True,ensure_ascii=False)
                if comparison_setup is None:comparison_setup=common
                elif comparison_setup!=common:return None
                for f in point.get('fights',()):
                    target=f.get('target');unit=f.get('units',{}).get(focus[0],{})
                    if 'panels_first_seed' in f:
                        panel=f['panels_first_seed'].get(focus[0],{})
                        if (panel.get('skill') or {}).get('number') != index+1:
                            return None
                    if (target not in r['targets'] or f.get('warnings') or unit.get('first_deploy_s') is None
                            or any(not _num(unit.get(k)) for k in ('damage','leader_damage'))
                            or unit['leader_damage'] > unit['damage'] + .0011):
                        return None
                    key=model,skill,target
                    if key in cells:return None
                    cells[key]={k:unit[k] for k in ('damage','leader_damage')}
                    for kind,damage in (('types','damage'),('leader_types','leader_damage')):
                        pieces=unit.get(kind)
                        if not isinstance(pieces,dict) or not all(_num(v) for v in pieces.values()):return None
                        if abs(sum(pieces.values())-unit[damage]) > .00051*(len(pieces)+1):return None
                        cells[key][kind]=pieces
            if skills is None:skills=tuple(sorted(current))
            elif set(skills)!=current:return None
        if len(skills)!=2 or actor not in question or not _mentioned_skills(question,actor,skills):
            return None
        if set(cells)!={(model,skill,target) for model in ('L1','L2') for skill in skills for target in a['targets']}:
            return None
        lines=[f'{actor} 同条件 L1 与 L2，{a["window_s"]:g} 战斗秒，{len(a["seeds"])} 个相同种子取均值。']
        types=bool(re.search(r'伤害类型|物伤|法伤|真伤|伤害分项|伤害构成',question))
        labels={'physical':'物理','arts':'法术','true':'真实','hp_loss':'扣血','elemental':'元素'}
        tables=[]
        for target,meta in a['targets'].items():
            label=meta.get('label',meta.get('name',target))
            table_rows=[]
            type_rows=[]
            for model in ('L1','L2'):
                for skill in skills:
                    cell=cells[(model,skill,target)]
                    table_rows.append([model,skill,f'{cell["leader_damage"]:,.2f}',f'{cell["damage"]:,.2f}'])
                    line=f'{label} · {model} {skill}，领袖伤害 {cell["leader_damage"]:,.3f}，全敌伤害 {cell["damage"]:,.3f}。'
                    if types:
                        pieces=[]
                        for key,desc in (('leader_types','领袖分项'),('types','全敌分项')):
                            detail=('、'.join(f'{labels.get(k,k)} {v:,.3f}' for k,v in cell[key].items()) or '0')
                            line+=desc+' '+detail+'。'
                            pieces.append(detail)
                        type_rows.append([model,skill,*pieces])
                    lines.append(line)
            changes=[]
            for skill in skills:
                x,y=(cells[(model,skill,target)]['leader_damage'] for model in ('L1','L2'))
                ratio=f'{(y/x-1)*100:+.2f}%' if x else 'L1 基准为零，变化率未定义'
                changes.append([skill,ratio])
                lines.append(f'{label} · {skill} 从 L1 到 L2 的领袖伤害变化 {ratio}。')
            lo,hi=skills
            d1=cells[('L1',hi,target)]['leader_damage']-cells[('L1',lo,target)]['leader_damage']
            d2=cells[('L2',hi,target)]['leader_damage']-cells[('L2',lo,target)]['leader_damage']
            state='存在持平，无法判定反转' if abs(d1)<=.0011 or abs(d2)<=.0011 else '发生反转' if d1*d2<0 else '未反转'
            lines.append(f'{label} · 两技能领袖伤害排序{state}。')
            note=(f'{a["window_s"]:g} 战斗秒，{len(a["seeds"])} 个相同种子取均值。'
                  f'L2 杂兵最多停留 {b_rules.get("add_duration_s", "未知")} 战斗秒。')
            tables.append(_table('wave-damage-'+str(len(tables)),f'{actor}｜{label}｜伤害对照',
                                 ['模型','技能','领袖伤害','全敌伤害'],table_rows,note))
            tables.append(_table('wave-change-'+str(len(tables)),f'{actor}｜{label}｜领袖伤害变化',
                                 ['技能','L2 相对 L1'],changes,'两技能领袖伤害排序'+state+'。'))
            if type_rows:
                tables.append(_table('wave-types-'+str(len(tables)),f'{actor}｜{label}｜伤害构成',
                                     ['模型','技能','领袖伤害构成','全敌伤害构成'],type_rows,note))
        summary='\n'.join(lines)
        experiments={r['battle_result_id'] for r in found if isinstance(r.get('battle_result_id'),int)}
        lead = f'{actor}的 L1、L2 结果按相同目标和条件对照。'
        if len(a['targets']) == 1:
            order = lambda d: '持平' if abs(d)<=.0011 else (hi if d > 0 else lo)+' 领先'
            lead = f'{actor}对领袖的伤害排序{state}。L1 {order(d1)}，L2 {order(d2)}。'
        measured=MeasuredTables(tables,experiments,lead)
        return WaveComparison(summary,actor,skills,a['targets'],cells,measured) if len(summary)<=12000 else None
    except (AttributeError,KeyError,TypeError,ValueError,IndexError,OverflowError,ZeroDivisionError):
        return None
