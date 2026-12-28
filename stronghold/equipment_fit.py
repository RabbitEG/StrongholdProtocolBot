"""Carry a single, explicit transfer set through a change of wearer rank."""
import json
import re

from .equipment_rules import BASE_PARTNERS, EQUIPMENT_TOOL, slot_capacity

_SHORT = {bond[0]: bond for bond in BASE_PARTNERS}
_BOND = re.compile("|".join(sorted(BASE_PARTNERS, key=len, reverse=True)) + "|[" + "".join(_SHORT) + "]")
_SLOTS = re.compile(r"几格|多少格|装备格|格子|格够|几件|装备栏|穿得下|穿不下|放得下|放不下|带得下|带不下")
_OTHER = re.compile(r"策略|解锁|另问|换人|新问题|别沿用|不接上|另算|改转|不转|还是|或者|二选|分别|各自|对比|比较|"
                    r"进阶|金色|金装|特殊|终极|已有|原有|本来|先穿|穿着|在穿|还穿|再穿|另穿|多带|多穿|"
                    r"额外|(?:已(?:经)?|还|另|再|只|不|多|少|没|又|先)(?:带|穿|装|戴)|带着|穿了|拿掉|取下|"
                    r"[二两三四五六2-9](?:个|颗|件)?(?:基础)?(?:球|蛋|转职球|转职器|变形同构体)|金锤|金球|"
                    r"卸|换|销毁|移除|背包|库存|获得|合成|升阶|影子|合并|伤害|输出|领袖|首领|阵容|开约|激活|"
                    r"替代|备选|谁|几人|一起转给|[或/]|\d+人")
_RANK = re.compile(r"未精锐|非精锐|不精锐|精锐|初始档?|普通(?!装备|搭档|维式|锤|重锤|版|品质|攻击|档位的装备)")
_TRY = re.compile(r"转(?:职)?(?:了|成|为|到)?")
_ACTOR = "“暴躁铁皮”"


def _actor(name):
    return _ACTOR if isinstance(name, str) and name.strip(' “”「」"') in ("大丑", "暴躁铁皮") else name


def _targets(text):
    start = _TRY.search(text)
    if not start:
        return []
    tail, bonds = text[start.end():], []
    while match := _BOND.match(tail):
        bond = _SHORT.get(match[0], match[0])
        if bond not in bonds:
            bonds.append(bond)
        tail = tail[match.end():]
        if tail.startswith(("、", "和", "与", "加", "+")):
            tail = tail[1:]
            if not _BOND.match(tail):
                return []
    # Refuse partial parses, e.g. an unrecognized fifth destination or an alternative.
    if not re.match(r"$|[，,。!?！？]|普通|精锐|装备|还剩|能否|够|需要|要几|一共|能穿|能带|格子|占几", tail):
        return []
    if re.search(r"[,，](?:" + _BOND.pattern + r")+(?=[，,、。!?！？]|$)|转(?!职球|职器)", tail):
        return []
    return bonds if 2 <= len(bonds) <= 5 else []


def read(question, previous, aliases):
    """Attach defaults only for unambiguous same-wearer, basic-partner questions."""
    if not _SLOTS.search(question):
        return {}
    texts = ["".join(aliases.expand(question).split())]
    if not _TRY.search(texts[0]) and _RANK.search(texts[0]):
        for old in reversed(previous):
            texts.insert(0, "".join(aliases.expand(old).split()))
            if _TRY.search(texts[0]):
                break
    text = texts[0]
    if _OTHER.search("，".join(texts)) or not (bonds := _targets(text)):
        return {}
    valid = {"变形同构体", *(BASE_PARTNERS[b] for b in bonds)}
    wearer, elite = None, None
    for index, turn in enumerate(texts):
        named = aliases.mentioned(turn)
        if any(aliases.kind(n) == "equipment" and n not in valid for n in named):
            return {}
        actors = {_actor(n) for n in named if aliases.kind(n) == "operator"}
        if "大丑" in turn or "暴躁铁皮" in turn:
            actors.add(_ACTOR)
        if wearer:
            actors.add(wearer)
        if len(actors) != 1:
            return {}
        wearer = actors.pop()
        ranks = {r == "精锐" for r in _RANK.findall(turn)}
        if len(ranks) > 1 or (index and (not ranks or not _SLOTS.search(turn))):
            return {}
        if ranks:
            elite = ranks.pop()
    if elite is None and slot_capacity(wearer, True) != slot_capacity(wearer, False):
        return {}
    return dict(wearer=wearer, elite=True if elite is None else elite, transfer_covenants=bonds, check_slots=True)


def bind(raw, request):
    """Supplement missing conditions, never rewrite an explicit alternative."""
    try:
        args = json.loads(raw)
    except (TypeError, ValueError):
        return raw
    if not isinstance(args, dict) or any(args.get(k) for k in ("acquired", "reserve", "shadow_equipped")):
        return raw
    for key, value in request.items():
        if key == "transfer_covenants" and isinstance(args.get(key), list):
            if sorted(value) != sorted(str(b) for b in args[key]):
                return raw
        elif key == "wearer":
            if _actor(args.get(key, value)) != value:
                return raw
        elif args.get(key, value) is not value:
            return raw
    return json.dumps({**request, **args}, ensure_ascii=False)


def guide(request):
    return ("按同一人整套试穿，用 evaluate_equipment 核对 " + json.dumps(request, ensure_ascii=False)
            + "。同一件变形同构体只算一格。放不下时仍保留全部目标，报缺几格，不结算效果。"
              "放得下时分清每件搭档自身效果和额外盟约加成。")


def inspect(request, results):
    expected = sorted(["变形同构体", *(BASE_PARTNERS[b] for b in request["transfer_covenants"])])
    for name, result in results:
        if name != EQUIPMENT_TOOL["name"] or not (check := result.get("slot_check")):
            continue
        if (_actor(check["wearer"]) == request["wearer"] and check["elite"] is request["elite"]
                and sorted(i["name"] for i in check["items"] if i["quality"] == "基础") == expected
                and len(check["items"]) == len(expected)):
            return ""
    return guide(request)
