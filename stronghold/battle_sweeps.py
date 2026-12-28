"""Separate sampled ties, direction changes and initial leads on a measured axis."""

from math import isfinite


def peer_lead_observation(samples, reference, peer):
    """Describe observations only. Never infer crossings across a missing sample."""
    points = []
    for x, shares in sorted(samples, key=lambda row: row[0]):
        a, b = shares.get(reference), shares.get(peer)
        valid = all(type(v) in (int, float) and isfinite(v) for v in (a, b))
        raw = shares.get("__damage__")
        raw = raw if isinstance(raw, dict) else {}
        aa, bb = raw.get(reference), raw.get(peer)
        if valid and all(type(v) in (int, float) and isfinite(v) for v in (aa, bb)):
            state = "leading" if aa > bb else "behind" if aa < bb else "tied"
        else:
            state = ("leading" if a > b else "behind" if a < b else "tied") if valid else "missing"
        points.append({"x":x, "reference":a if valid else None, "peer":b if valid else None, "state":state})
    missing = [p["x"] for p in points if p["state"] == "missing"]
    changes = [{"from":a["x"], "to":b["x"], "before":a["state"], "after":b["state"]}
               for a, b in zip(points, points[1:])
               if "missing" not in (a["state"], b["state"]) and a["state"] != b["state"]]
    first = next((p["x"] for p in points if p["state"] == "leading"), None)
    return {"points":points, "initial":points[0]["state"] if points else "missing",
            "first_lead":first, "changes":changes, "missing":missing}


def _groups(by_target, left, right):
    # States are grouped only when the full sequence of sampled signs agrees.
    groups = {}
    for target, samples in by_target.items():
        obs = peer_lead_observation(samples, left, right)
        if not obs["points"] or obs["missing"]:
            continue
        key = tuple((p["x"], p["state"]) for p in obs["points"])
        entry = groups.setdefault(key, {
            "targets": [], "initial": obs["initial"], "first_lead": obs["first_lead"],
            "changes": [[c["from"], c["to"], c["after"]] for c in obs["changes"]],
        })
        entry["targets"].append(target)
    return list(groups.values())


def sweep_observations(result):
    """Return conclusions about observed points; never interpolate unsampled values."""
    if not result.get("sweep") or not result.get("complete") or result.get("warnings") or result.get("matrix"):
        return {}
    plans = {p["label"]: p for p in result["plans"]}
    targets = result["targets"]
    observations = []
    for pair in result.get("comparisons", ()):
        left, right = pair["left"], pair["right"]
        if left not in plans or right not in plans or left == right:
            continue
        a, b = plans[left]["points"], plans[right]["points"]
        if len(a) != len(b) or not a or any(p.get("x") != q.get("x") or p.get("x") is None
                                           for p, q in zip(a, b)):
            continue
        by_target = {}
        for key in (["weighted_focus"] if result.get("aggregation") else targets):
            def value(p):
                return (p if key == "weighted_focus" else p.get("target_values", {}).get(key, {})).get("value")
            by_target[key] = [(p["x"], {left: value(p), right: value(q)}) for p, q in zip(a, b)]
        groups = _groups(by_target, left, right)
        if groups:
            observations.append(dict(plans=[left, right], groups=groups))
    metric = result["metric"]
    for plan in plans.values():
        slots = plan["focus"]
        if len(slots) < 2 or len(plan["points"]) < 2 or result.get("aggregation"):
            continue
        by_target = {key: [] for key in targets}
        for p in plan["points"]:
            fights = {f["target"]: f for f in p["fights"]}
            for key in targets:
                f = fights.get(key, {})
                team = f.get("team", {}).get(metric)
                values = {}
                if team and team > 0 and not f.get("warnings"):
                    values = {s: f["units"].get(s, {}).get(metric) for s in slots}
                by_target[key].append((p["x"], values))
        for slot in slots[1:]:
            groups = _groups(by_target, slots[0], slot)
            if groups:
                observations.append(dict(plan=plan["label"], slots=[slots[0], slot], groups=groups))
    if not observations:
        return {}
    return {
        "observations": observations,
        "reading": ("plans 为两方案，slots 为同队两人。均以左方对右方比较，leading 领先、behind 落后、tied 持平。"
                    "initial 为起点，changes 为[前档,后档,后档状态]。first_lead 仅是首次实测领先，"
                    "起点领先不能称为反超。跨档变号只确定区间，持平不算领先。"),
    }
