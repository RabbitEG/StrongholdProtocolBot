// Offline event-level regression for 迅捷. No model, QQ or network access.
import assert from 'node:assert/strict';
import { getVersionData, setData } from '/engine/server/data.js';
import { makeBattle, chessRec } from '/engine/test/helpers/battleHarness.js';
import { procChance } from '/engine/server/sim/content/bonds/addon/battle.js';

const source = getVersionData('act3autochess@V3_1_1');
const run = (layers, isMember, random = 0, blocked = true) => {
  const id = 'swift_probe';
  const unitDef = chessRec({ id, bonds: isMember ? ['swiftShip'] : [],
    skill: { spCost: 100, initSp: 0, trigger: { rule: 'NEVER' } } });
  const data = { ...source, chess: { ...source.chess, [id]: unitDef } };
  setData(data);
  const h = makeBattle({ data, autoFinish: false, players: [{ playerId: 'p1', seat: 0,
    side: 'L', colOffset: 0, bonds: { swiftShip: { count: 2, active: true, tier: 1, layers } },
    units: [{ uid: 1, chessId: id, row: 10, col: 4 }] }] });
  h.step();
  const u = h.unit(id);
  assert.ok(u?.skill, 'test operator must have a skill');
  u.skill.sp = 0;
  u.skill.charges = 0;
  if (blocked) h.b.addBuff(u, { key: 'swift_probe:noSp', duration: 60, flags: { noSp: true } });
  assert.equal(!!u.s.flags.noSp, blocked, 'noSp condition applied');
  const ordinary = u.skill.gainSp(1, 'time');
  assert.equal(ordinary, blocked ? 0 : 1, 'ordinary regeneration respects noSp');
  u.skill.sp = 0;
  u.skill.charges = 0;
  h.b.rng = () => random;
  h.b.emit('skillEnd', { unit: u, skill: u.skill, reason: 'finished' });
  assert.equal(h.b.errors.length, 0, 'no hook exception');
  return u.skill.spTotal;
};

// Confirm the isolated bypass itself without weakening ordinary SP recovery.
{
  const id = 'swift_bypass_probe';
  const unitDef = chessRec({ id, skill: { spCost: 100, initSp: 0, trigger: { rule: 'NEVER' } } });
  const data = { ...source, chess: { ...source.chess, [id]: unitDef } };
  setData(data);
  const h = makeBattle({ data, autoFinish: false, players: [{ playerId: 'p1', seat: 0,
    side: 'L', colOffset: 0, bonds: {}, units: [{ uid: 1, chessId: id, row: 10, col: 4 }] }] });
  h.step();
  const u = h.unit(id);
  u.skill.sp = 0;
  u.skill.charges = 0;
  h.b.addBuff(u, { key: 'swift_bypass:noSp', duration: 60, flags: { noSp: true } });
  assert.equal(u.skill.gainSp(9, 'bond'), 0, 'without explicit bypass blocked');
  assert.equal(u.skill.gainSp(9, 'bond', false, { ignoreLock: true }), 9, 'explicit bypass grants SP');
  assert.equal(u.skill.gainSp(1, 'time'), 0, 'ordinary SP stays blocked afterwards');
}

// A sure roll isolates eligibility and the 40-layer boundary.
assert.equal(run(39, true), 12, 'member below 40 gains 12 through noSp');
assert.equal(run(39, false), 0, 'non-member below 40 gains no SP');
assert.equal(run(40, true), 27, 'member at 40 gains both 12 and 15 through noSp');
assert.equal(run(40, false), 15, 'non-member at 40 gains 15 through noSp');
assert.equal(run(40, true, 0, false), 27, 'unblocked behavior remains unchanged');

// Threshold and p comparisons test both sides without assuming independent RNG outcomes.
const bb = source.bonds.swiftShip.bb;
assert.ok(Math.abs(procChance(bb, 40) - 0.34) < 1e-12);
assert.ok(Math.abs(procChance(bb, 228) - 0.998) < 1e-12);
assert.equal(procChance(bb, 229), 1);
assert.equal(run(40, true, 0.3399), 27);
assert.equal(run(40, true, 0.3401), 0);
assert.equal(run(228, true, 0.999), 0);
assert.equal(run(229, true, 0.999), 27);

process.stdout.write(JSON.stringify({ bypass: true, tier39: [12, 0], tier40: [27, 15],
  ordinaryRecoveryBlocked: true, unblockedMember: 27, chance40: 0.34, chance228: 0.998, chance229: 1 }));
