"""Bind module names to the loadout actually chosen by the simulation."""
import re


def _code(value):
    return str(value or "").upper().replace("Δ","D").rsplit("-",1)[-1]


def _name(value):
    return str(value or "").strip("《》 ")


def _title(info):
    code = str(info.get("type") or "").replace("-D","-Δ")
    name = _name(info.get("name"))
    return f"{code}《{name}》" if name else code


class ModuleEvidence:
    def __init__(self, operators):
        self.operators = set(operators)
        self.by_actor = {}

    def observe(self, result):
        if not self.operators or not result.get("_partial_verified"):
            return
        for plan in result.get("plans",[]):
            actors = {u["uid"]:u["name"] for u in plan.get("roster",()) if u.get("name") in self.operators and u.get("uid")}
            if not actors or not plan.get("points") or not plan["points"][0].get("fights"):
                continue
            # All targets and all points of this plan share an equipment selection.
            fight = plan["points"][0]["fights"][0]
            for slot,actor in actors.items():
                panel = fight.get("panels_first_seed",{}).get(slot,{})
                info = panel.get("module_info")
                if (isinstance(info,dict) and info.get("id") and info["id"]==panel.get("module")
                        and info.get("type") and info.get("name")):
                    self.by_actor.setdefault(actor,{})[info["id"]] = info

    def summary(self):
        lines = []
        for actor, modules in self.by_actor.items():
            for info in modules.values():
                default = "（该形态默认）" if info.get("default") is True else ""
                trait = str(info.get("trait") or "")[:135]
                lines.append(f"{actor} {info['id']} 为 {_title(info)}{default}。{trait}")
        return "\n".join(lines[:12])

    def conflict(self,text):
        if not self.by_actor or not isinstance(text,str):
            return ""
        for part in re.split(r"[。！？；;\n]|\\n",text.replace("**","")):
            names = {n for n in self.operators if n in part}
            if not names and len(self.operators)==1:
                names = self.operators
            if len(names)!=1:
                continue
            actor = next(iter(names))
            items = list(self.by_actor.get(actor,{}).values())
            if not items:
                continue
            code = r"(?:[A-Za-z]{2,5}-)?([XYZDΔδ])"
            for info in items:
                title = re.escape(_name(info["name"]))
                key = re.escape(info['id'])
                match = re.search(code+r"\s*模组\s*[「《【“]?\s*"+title,part,re.I)
                if not match:
                    match = re.search(key+r"\s*(?:对应|是|为|即|[（(：:])?\s*"+code+r"(?:模组|[《「）)])",part,re.I)
                if not match:
                    continue
                if _code(match[1]) != _code(info["type"]):
                    return f"{actor} 的 {info['id']} 对应 {_title(info)}，请核对模组名称与生效机制。"
            defaults = {_code(i['type']):i for i in items if i.get("default") is True}
            if len(defaults)==1:
                expected, info = next(iter(defaults.items()))
                m = re.search(r"默认(?:携带|装备|使用|带|的)?\s*(?:模组\s*(?:是|为|[：:])?\s*)?"+code+r"(?=\s*(?:模组|[《「（(。 ，,]|$))",part,re.I)
                if m and _code(m[1])!=expected:
                    return f"{actor} 的实测默认模组是 {_title(info)}。请按实际装配核对普通靶、领袖靶与额外回技的对应关系。"
        return ""
