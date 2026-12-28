// Offline regression for the configured rule. This does not prove official gameplay.
import assert from 'node:assert/strict';
import { getVersionData, setData } from '/engine/server/data.js';
import { makeBattle, chessRec } from '/engine/test/helpers/battleHarness.js';
import * as enemies from '/engine/server/sim/content/enemies.js';
import * as bosses from '/engine/server/sim/content/bosses.js';
import { SharedBossPool } from '/engine/server/match/finalAssault.js';

const data = getVersionData('act3autochess@V3_1_1');
setData(data);
const actor = chessRec({id:'t_probe', profession:'SNIPER', stats:{atk:0,maxHp:1e9,bat:1e6},skill:null});
const leaderKey = 'enemy_9013_acstmk_2';
const droneKey = 'enemy_1005_yokai';
const droneSkill = data.enemies[leaderKey].skills.find(s => s.prefabKey === '2');
assert.equal(droneSkill.bb.hp_ratio, 0.02);
const waitAt = pos => ({motion:'WALK',start:pos,end:pos,steps:[{t:'wait',s:99999}]});
function run(poolMax) {
  const pool = new SharedBossPool(poolMax);
  const h = makeBattle({kind:'hidden',sharedBoss:pool,content:'generic',extraContent:[enemies,bosses],
    seed:1,autoFinish:false,timeLimit:90,defs:{enemies:data.enemies,chess:{t_probe:actor}},
    units:[{uid:1,chessId:'t_probe',row:10,col:4}]});
  h.step(1);
  const at = [9,8];
  const leader = h.spawn(leaderKey,{pos:at,route:waitAt(at),tag:'boss'});
  assert.ok(leader?.isBoss,'hidden leader tag');
  assert.equal(leader.s.maxHp,poolMax,'leader maximum follows current pool');
  const caps=[];
  const originalFx=h.b.fx.bind(h.b);
  h.b.fx=(key,payload)=>{if(key==='hitCap')caps.push(payload.n);return originalFx(key,payload);};
  const observed=[];
  const originalLose=h.b.loseHp.bind(h.b);
  h.b.loseHp=(target,amount,options={})=>{
    if(target===leader)observed.push({amount,noHitLimit:options.noHitLimit});
    return originalLose(target,amount,options);
  };
  assert.ok(h.runUntil(b=>b.enemies.some(e=>e.alive&&e.defId===droneKey),10),'skill summons a drone');
  const drone=h.b.enemies.find(e=>e.alive&&e.defId===droneKey);
  const killer=h.unit(1);
  assert.ok(killer?.alive && drone.alive);
  const before=pool.hp;
  const playerStats=h.b._pp(killer.ownerId);
  assert.ok(playerStats,'killer belongs to a player');
  const creditedBefore=playerStats.bossDamage;
  h.b.dealDamage(killer,drone,{amount:1e9,type:'true',ignoreSleep:true});
  assert.equal(drone.alive,false,'the drone actually died');
  assert.equal(observed.length,1,'one linked loss');
  assert.equal(observed[0].amount,poolMax*0.02);
  assert.notEqual(observed[0].noHitLimit,true,'linked damage must obey the limit');
  assert.equal(h.b.errors.length,0);
  const lost=before-pool.hp;
  const expected=poolMax*0.02>=300000 ? 0 : poolMax*0.02;
  assert.ok(Math.abs(lost-expected)<1e-6,`${poolMax}: ${lost} vs ${expected}`);
  assert.equal(caps.length,expected===0 ? 1 : 0);
  const credited=playerStats.bossDamage-creditedBefore;
  assert.ok(Math.abs(credited-expected)<1e-6,'the linked loss is credited only when applied');
  return {poolMax,linkedAmount:observed[0].amount,lost,credited,capEvents:caps};
}
const values=[14999950,14999951,15000000,10773000,21546000,32319000,43092000];
const cases=values.map(value=>run(value));
process.stdout.write(JSON.stringify({cases,warning:'actual game behavior remains to be verified'}));
