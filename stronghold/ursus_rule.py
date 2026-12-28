"""Auditable local correction for six-Ursus delayed HP loss.

The upstream file is independently hash-checked by regulation_rules before this
function is called. PRTS describes each damage instance becoming HP loss with
the original source and ending when that source is defeated. The tick spacing,
post-shield split and behavior for a sourceless hit remain model assumptions.
"""


def patch_ursus(lines: list[str]) -> None:
    """Replace the pinned 1-based lines 782–803 without shifting later lines."""
    if len(lines) <= 803 or "battle.on('hit'" not in lines[782]:
        raise ValueError("乌萨斯补丁不匹配已核验的引擎行号")
    lines[782] = '''  if (!six) return;
  // Each eligible HP-damage packet owns its own pending loss. Split the
  // already settled incoming value after DEF/RES and injury effects. A
  // one-second tick, this ordering and the sourceless behavior are assumptions.
  const pendingLosses = new Set();
  const cancelLoss = entry => {
    entry.timer.cancel();
    pendingLosses.delete(entry);
    entry.target.mem.ursusBleed.delete(entry);
  };
  battle.on('death', ({ unit, reason }) => {
    for (const entry of pendingLosses) {
      if (entry.target !== unit && !(entry.source === unit && reason === 'killed')) continue;
      cancelLoss(entry);
    }
  });
  battle.on('hpDamage', (c) => {
    const u = c.target, dmg = c.dmg;
    if (!set.has(u) || !dmg || dmg.type === 'true' || dmg.type === 'element' ||
        tagged(dmg, 'bond:ursus') || !(c.amount > 0)) return;
    const L = S.bondLayers(battle, pid, 'ursusShip');
    const r = scaled(bb, 'damage_one_minus_base', 'damage_one_minus_per_stack', L, 'damage_one_minus_max');
    const cut = Math.max(0, Math.min(num(bb.damage_one_minus_max, 1), r));
    const converted = c.amount * cut;
    if (!(converted > 0)) return;
    c.amount -= converted;
    const entry = { source: c.source ?? null, target: u, timer: null };
    const duration = num(bb.bleed_duration, 10);
    const tick = converted / duration;
    let ticks = 0;
    entry.timer = battle.every(1, () => {
      if (!u.alive) return cancelLoss(entry);
      ticks++;
      battle.dealHPLose({ source: entry.source, target: u, amount: tick,
        type: 'true', tags: ['bond:ursus', 'periodic'] });
      if (ticks >= duration && pendingLosses.has(entry)) cancelLoss(entry);
    }, { owner: u });
    pendingLosses.add(entry);
    (u.mem.ursusBleed ??= new Set()).add(entry);
  });
'''
    for index in range(783, 804):
        lines[index] = ""
