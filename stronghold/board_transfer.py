"""Reuse a lane on another map or reserve squares for later deployments."""
import re

from . import board_codes as codes, normal_defense as defense
from .cancellation import check_cancelled
from .case_conditions import condition_key
from .regulation_rules import RULE_REVISION
from .research import check_scale
from .skill_selection import LINEUP_SKILLS


NAME = "plan_board_transfer"
_FIELDS = defense.TOOL["parameters"]["properties"]
TOOL = {
    "name": NAME, "type": "function", "strict": False,
    "description": "已有一张棋盘，换图尽量照原样摆或同图腾格。先最少换格人数，再最少横纵偏移格数之和。"
                   "有 -队 时省略 code。只问摆法不填轮数。给普通轮轮数则同种子试打全部并列摆法，最多16种。仅看本路。",
    "parameters": {"type": "object", "required": ["target"], "additionalProperties": False,
        "properties": {
            **{k:_FIELDS[k] for k in ("round_no", "seed", "wave_seed", "trials")},
            "target": dict(_FIELDS["stage"],description="目标战场号。同图腾格填原战场号。"),
            "code": {"type":"string","description":"原棋盘 B1 或 B2 码，本地复算必填。"},
            "reserve": {"type":"array","uniqueItems":True,"items":{"type":"string"},
                        "description":"目标图须留空的可用格，例如 C4、D3。"},
        }},
}
_LIMIT = 16


def _terrain(stage,reserve):
    if type(stage) is not int or stage not in codes.TILES:
        raise ValueError("请给目标普通轮图号，如 05。")
    cells = {"ABCD"[i]+str(j+1):(12-i,j+2,t)
             for i,line in enumerate(codes.TILES[stage]) for j,t in enumerate(line) if t!="-"}
    if (not isinstance(reserve,list) or len(reserve)>len(cells)
            or not all(isinstance(s,str) and s.upper() in cells for s in reserve)):
        raise ValueError(f"留空位置需是图{stage:02}可用的格子，如 B5。")
    empty = [s.upper() for s in reserve]
    if len(set(empty))!=len(empty):
        raise ValueError("请勿重复指定同一留空格。")
    return empty,[x for k,x in cells.items() if k not in empty]


class Layouts:
    """Count exact optima. A path visits each tile once and puts at most one person on it."""

    def __init__(self, code, target, reserve):
        if not isinstance(code,str):
            raise ValueError("请用 -队 带入一张棋盘码，或给原棋盘 code。")
        self.source,self.units,self.layers=codes.read(code)
        self.target=target
        self.reserve,self.cells=_terrain(target,reserve)
        ground=sum(t=="." for _,_,t in self.cells)
        melee=sum(u["name"] in codes._GROUND_ONLY for u in self.units)
        if len(self.cells)<len(self.units) or ground<melee:
            raise ValueError(f"留空后共{len(self.cells)}格，其中地面{ground}格。"
                             f"这队要{len(self.units)}格，其中至少{melee}格要地面。请减少留空格。")
        self.all=(1<<len(self.units))-1
        self.cost=[]
        for r,c,t in self.cells:
            choices=[]
            for i,u in enumerate(self.units):
                if t=="H" and u["name"] in codes._GROUND_ONLY:
                    continue
                delta=abs(r-u["row"])+abs(c-u["col"])
                choices.append((1<<i,int(delta>0),delta))
            self.cost.append(choices)
        # Suffix table keyed by the remaining players. Store both costs and
        # multiplicity, allowing any tied layout to be fetched by number.
        self.tables=[None]*len(self.cells)+[{0:(0,0,1)}]
        for j in reversed(range(len(self.cells))):
            after=self.tables[j+1]
            here=after.copy()
            for mask,(m,d,n) in after.items():
                for bit,changed,delta in self.cost[j]:
                    if mask & bit:
                        continue
                    key=mask|bit
                    val=m+changed,d+delta
                    prev=here.get(key)
                    if prev is None or val<prev[:2]:
                        here[key]=(*val,n)
                    elif val==prev[:2]:
                        here[key]=(*val,n+prev[2])
            self.tables[j]=here
        self.changed,self.distance,self.count=self.tables[0][self.all]

    def option(self, number):
        if type(number) is not int or not 1<=number<=self.count:
            raise ValueError(f"共有{self.count}种并列摆法，请从第1种选起。")
        units=[dict(u) for u in self.units]
        mask=self.all
        for j,(r,c,_) in enumerate(self.cells):
            m,d,_=self.tables[j][mask]
            for bit,changed,delta in self.cost[j]:
                if not mask&bit:
                    continue
                after=self.tables[j+1].get(mask^bit)
                if not after or (after[0]+changed,after[1]+delta)!=(m,d):
                    continue
                if number>after[2]:
                    number-=after[2]
                    continue
                units[bit.bit_length()-1].update(row=r,col=c)
                mask^=bit
                break
            if not mask:
                break
        if mask or number!=1:
            raise ValueError("并列摆法核对失败。")
        moves=[f"{u['name']} {codes.cell(old)}→{codes.cell(u)}"
               for old,u in zip(self.units,units,strict=True) if u!=old]
        return dict(moves=moves,code=codes.encode(self.target,units,self.layers))


def map_command(parts,render):
    if len(parts)<3:
        raise ValueError("换图用 "+render("/team map 05 棋盘码")+"，要留空格就在末尾加 C4 等格子。")
    target=codes.stage_number(parts[1])
    reserve=parts[3:]
    i=1
    if reserve and (match:=re.fullmatch(r"第([0-9]{1,12})种",reserve[-1])):
        i=int(match[1])
        reserve=reserve[:-1]
    plan=Layouts(parts[2],target,reserve)
    chosen=plan.option(i)
    suffix="，留空"+"、".join(plan.reserve) if reserve else ""
    detail="，".join(chosen["moves"]) or "全员都能留原位。"
    out=[chosen["code"],f"图{plan.source:02} → 图{target:02}{suffix}。最少挪{plan.changed}人，横纵共偏移{plan.distance}格。",
         detail,f"并列摆法 {i}/{plan.count}。保留朝向、技能设置、装备和层数，未试打。"]
    if plan.count>1:
        out.append("换一套可在原指令末尾指定第几种，例如 第2种。")
    if plan.count<=_LIMIT:
        out.append(render(f"/ask -队 {parts[2]} 换到图{target:02}{suffix}，第5轮最近的摆法里哪种漏得最少？"))
    else:
        out.append(render(f"/ask -队 {chosen['code']} 第5轮这盘漏几只？"))
    return "\n".join(out)


def apply_question(arguments,question,choices,aliases):
    boards=codes.supplied(question)
    if not boards:
        return choices
    if set(boards)!={"本题"}:
        raise ValueError("换图或腾格请用 -队 只带一张原棋盘。")
    stage,units,layers=boards["本题"]
    token=codes.encode(stage,list(units.values()),layers)
    if "code" in arguments and (not isinstance(arguments["code"],str) or arguments["code"].upper()!=token):
        raise ValueError("请沿用带入的原棋盘，省略 code。")
    arguments["code"]=token
    return defense.board_skills(boards,choices,question,aliases)["a"]


def run(engine,arguments,*,skill_preferences=None,player_skills=None):
    if not isinstance(arguments,dict) or arguments.keys()-TOOL["parameters"]["properties"].keys():
        raise ValueError("请给原棋盘、目标图号和要留空的格子。试打时再给轮数和种子。")
    plan=Layouts(arguments.get("code"),arguments.get("target"),arguments.get("reserve",[]))
    rows=[dict(number=i,**plan.option(i)) for i in range(1,min(_LIMIT,plan.count)+1)]
    result=dict(source=plan.source,target=plan.target,reserve=plan.reserve,changed=plan.changed,
                distance=plan.distance,count=plan.count,rows=rows,simulations=0,best=[],
                rules_revision=RULE_REVISION,engine_commit=engine.commit,
                scope="仅普通轮初始地形。先最少换格人数，再最少横纵偏移总格数。未计召唤物和机变。")
    if "round_no" not in arguments:
        if {"trials","seed","wave_seed"} & arguments.keys():
            raise ValueError("要试打请补普通轮轮数。")
        result["scope"]+="未试打。计数含全部并列，最多列前16种。未指定技能仍随提问时的设置。"
        return result
    seed,wave_seed,trials=defense.round_settings(arguments)
    if plan.count>_LIMIT:
        raise ValueError(f"有{plan.count}种并列，试打最多比较{_LIMIT}种。请先不填轮数看摆法，或指定更多留空格。")
    selected=dict(player_skills or {})
    for u in plan.units:
        if "skill" in u:
            selected.setdefault(u["name"],(u["skill"],))
    template=defense._board(plan.units,skill_preferences,selected)
    payload=dict(stage=plan.target,round_no=arguments["round_no"],layers=plan.layers,seed=seed,
                 wave_seed=wave_seed,trials=trials,lane=True,move=[],lineup_skills=LINEUP_SKILLS)
    seeds=list(range(seed,seed+trials))
    fixed=("stage_id","stage","wave","enemy","seconds","tiles")
    for i,row in enumerate(rows):
        check_cancelled()
        _,positions,_=codes.read(row["code"])
        units=[dict(u,row=p["row"],col=p["col"]) for u,p in zip(template,positions,strict=True)]
        if i==0:
            layout=defense.simulate(engine,dict(payload,units=units,layout_only=True))
            if layout["stage_id"]!=f"act3autochess_m{plan.target:02}":
                raise ValueError("试打地图与目标图不同。")
            template=[dict(u,skill=u.get("skill",observed["skill"]))
                      for u,observed in zip(template,layout["board"],strict=True)]
            units=[dict(u,row=p["row"],col=p["col"]) for u,p in zip(template,positions,strict=True)]
            check_scale(plan.count*trials,layout["seconds"])
        token=codes.encode(plan.target,units,plan.layers)
        observed=defense.simulate(engine,dict(payload,units=units,expected=1))
        case,=observed["cases"]
        if (any(layout[k]!=observed[k] for k in fixed) or case["move"] is not None
                or codes.encode(plan.target,observed["board"],plan.layers)!=token
                or [u["module"] for u in layout["board"]]!=[u["module"] for u in observed["board"]]
                or [r["seed"] for r in case["runs"]]!=seeds):
            raise ValueError("试打棋盘、模组、波次或种子改变，未采用比较。")
        leaks=[r["leaks"] for r in case["runs"]]
        row.update(code=token,leaks=leaks,total=sum(leaks),worst=max(leaks),clear=leaks.count(0))

    def score(row):
        return row["total"],row["worst"],-row["clear"]
    best=min(map(score,rows))
    result.update(round_no=payload["round_no"],stage=layout["stage"],wave=layout["wave"],enemy=layout["enemy"],
                  wave_seed=wave_seed,seeds=seeds,trials=trials,simulations=plan.count*trials,
                  best=[r["number"] for r in rows if score(r)==best])
    result["scope"]+=("只比这些最近摆法的社区引擎本路漏怪。先比总漏，再比最差一场，再比零漏次数。"
                     "best 为并列最佳的摆法编号，从1起。各码已固定实测技能。留出的格子未上人，不推断补人后的结果。")
    return result


def case_keys(result):
    return {condition_key([result.get("round_no"),result.get("wave_seed"),row["code"]]) for row in result["rows"]}
