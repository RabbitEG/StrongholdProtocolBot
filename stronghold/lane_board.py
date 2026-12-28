"""Resolve a fixed ordinary board without letting a candidate replace its original fields."""
from . import board_codes as codes, board_loadout, normal_defense as defense


def apply_question(args, question, choices, aliases):
    boards = codes.supplied(question)
    if not boards:
        return choices
    seat = args.get("board_from", "a")
    selected = codes.select_source(args, boards, question)
    if not selected or not selected[1]:
        raise ValueError("请选一张带站位的棋盘，多队用 board_from 指定本路。")
    stage, units, layers = selected
    token = codes.encode(stage, list(units.values()), layers)
    if "code" in args and (not isinstance(args["code"], str) or args["code"].upper() != token):
        raise ValueError("请沿用本路的原棋盘码。")
    args["code"] = token
    return defense.board_skills(boards, choices, question, aliases)[seat]


def read(args, preferences, choices):
    if "code" in args:
        if not isinstance(args["code"], str) or {"stage", "units", "layers"} & args.keys():
            raise ValueError("已有棋盘码，请省略 units、stage 和 layers。")
        stage, roster, layers = codes.read(args["code"])
        choices = dict(choices or {})
        for u in roster:
            if "skill" in u:
                choices.setdefault(u["name"], (u["skill"],))
    else:
        stage, roster = args.get("stage"), args.get("units")
        layers = board_loadout.validate_layers(args.get("layers", {}))
    units = defense._board(roster, preferences, choices)
    return stage, units, layers
