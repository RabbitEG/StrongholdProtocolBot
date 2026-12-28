// Pin the cost and the enhanced effect independently, without waiting for auto-cast.
import assert from 'node:assert/strict';
import {getVersionData, setData} from '/engine/server/data.js';
import {DataSource} from '/engine/server/sim/simdata.js';
import {makeBattle, enemyRec} from '/engine/test/helpers/battleHarness.js';

const raw = getVersionData('act3autochess@V3_1_1');
setData(raw);
const data = new DataSource({...raw, enemies: {dummy: enemyRec({key:'dummy', hp:1e8, speed:0})}});
function cast(id, number, amount) {
  const skillIndex = number - 1;
  const pick = id.startsWith('char_')
    ? {diy:{slot:6, charId:id, skillIndex}, elite:true}
    : {chessId:'chess_char_' + id + '_b', skillIndex};
  const h = makeBattle({data, autoFinish:false, units:[{...pick, uid:1, row:10, col:4}]});
  h.step();
  const u = h.unit(1), s = u.skill;
  const enemy = h.spawn('dummy', {pos:[10,5]});
  h.step();
  u.hp = 1;
  s.charges = s.sp = 0;
  s.gainSp(amount * s.spCost, 'bond', false, {ignoreLock:true});
  const before = s.spTotal;
  assert(s.activate('probe'), s.id);
  assert.equal(h.b.errors.length, 0, s.id);
  assert.equal(s.botChargeCast.full, amount === s.maxCharges);
  return {u, s, before, enemy};
}

for (const amount of [1.5, 2]) {
  const full = amount === 2;
  for (const [id,n] of [['4_16',1],['4_09',2],['4_06',2],['char_1013_chen2',2],
                        ['3_02',1],['3_02',2],['3_02',3]]) {
    const {s,u,enemy} = cast(id,n,amount);
    assert.equal(s.spTotal, 0, s.id);
    if (id === '4_16') assert.equal(u.mem.judgeCharged, full);
    if (id === '4_09') assert.equal(!!enemy.findBuff('freeze'), full, 'Gnosis freeze');
    if (id === '4_06') assert(u.hp > 1, 'Lumen healed the injured ally');
    if (id === 'char_1013_chen2') assert.equal(u.mem.chen2Charged, full);
    if (id === '3_02') {
      assert.equal(u.mem.billroCharged, full);
      assert.equal(u.hp > u.s.maxHp * 0.6, full, 'Carnelian talent');
    }
  }
  const v = cast('5_11',1,amount);
  assert.equal(v.s.spTotal, full ? 0 : v.before - v.s.spCost);
  assert.equal(v.u.mem.vvanaCast, full ? 'charged' : 'plain');
  const stock = cast('6_17',1,amount);
  assert.equal(stock.s.spTotal, stock.before - stock.s.spCost);
}
const hits = [1,2,2.5,3].map(amount => {
  const {u,s,before} = cast('char_2024_chyue',1,amount);
  assert.equal(s.spTotal, amount === 3 ? 0 : before - s.spCost);
  return s.spec.attack.hitsFn(s.battle, u);
});
process.stdout.write(JSON.stringify({hits}));
