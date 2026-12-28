// Controlled, same-battle transitions against the production source overlays.
import assert from 'node:assert/strict';
import { getVersionData, setData } from '/engine/server/data.js';
import { DataSource } from '/engine/server/sim/simdata.js';
import { makeBattle, enemyRec } from '/engine/test/helpers/battleHarness.js';

const raw = getVersionData('act3autochess@V3_1_1');
setData(raw);
const data = new DataSource({...raw, enemies: {
  air: enemyRec({key:'air', hp:1e8, motion:'FLY', speed:0})
}});
const h = makeBattle({data, autoFinish:false, units:[
  {chessId:'chess_char_6_12_a', skillIndex:1, row:10, col:4},
  {chessId:'chess_char_6_03_b', skillIndex:2, row:11, col:4},
  {chessId:'chess_char_6_04_a', skillIndex:2, row:10, col:5}
]});
h.step();
const b=h.b, mage=h.unit('chess_char_6_12_a'), bard=h.unit('chess_char_6_03_b'), recipient=h.unit('chess_char_6_04_a');
const bonus=()=>recipient.findBuff('inspire')?.data;
b.addBuff(mage,{key:'boost',mods:{atkFinal:2000}});
assert(mage.skill.activate('probe',{free:true}));
assert.equal(mage.mem.motes.length,6);
assert.equal(bonus().src,mage.id);
assert.equal(bonus().ratio,0.65);
const before=recipient.s.atk;
b.addBuff(recipient,{key:'pct',mods:{atkPct:1}});
assert(Math.abs(recipient.s.atk-before-recipient.base.atk)<1e-6);
assert(bard.skill.activate('probe',{free:true}));
assert.equal(bonus().src,bard.id);
assert(bonus().ratio>0.65 && bonus().val<mage.s.atk*0.65);
bard.skill.end('probe');
assert.equal(bonus().src,mage.id);
assert(!bard.findBuff('inspire') && !mage.findBuff('inspire'));
h.run(4);
const left=h.spawn('air',{pos:[10,2]}), right=h.spawn('air',{pos:[10,6]});
for (const e of [left,right]) b.addBuff(e,{key:'stealth',flags:{stealth:true}});
const hits=[];
b.on('cetsyrContact',e=>hits.push(e));
h.run(4);
assert(hits.some(e=>e.target===left) && hits.some(e=>e.target===right));
assert.equal(hits.length,6);
assert.equal(new Set(hits.map(e=>e.slot)).size,6);
assert(hits.every(e=>e.radius===2));
const far=h.spawn('air',{pos:[10,10]});
b.dealDamage(mage,far,{type:'true',amount:123});
assert.equal(far.findBuff('bind')?.timeLeft,3);
mage.skill.end('probe');
assert(!bonus());
assert.equal(mage.mem.motes.length,3);
assert(mage.mem.motes.every(t=>t<=b.time));
b.removeBuff(far,'bind');
b.dealDamage(mage,far,{type:'true',amount:123});
assert(!far.findBuff('bind'));
h.run(5);
assert.equal(hits.length,6);
assert.equal(b.errorCount,0);
console.log(JSON.stringify({hits:hits.length}));
