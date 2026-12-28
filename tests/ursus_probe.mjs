// Event-level regression for the six-Ursus loss model. Offline, no Bot or QQ.
import assert from 'node:assert/strict';
import { getVersionData, setData } from '/engine/server/data.js';
import { makeBattle, chessRec, enemyRec } from '/engine/test/helpers/battleHarness.js';
const data = getVersionData('act3autochess@V3_1_1');
setData(data);
const close = (x, y, message) => assert.ok(Math.abs(x-y) < 1e-6, `${message}: expected ${y}, got ${x}`);
function scene(count=6, def=0, layers=0) {
  const units = [
    chessRec({id:'t_urs',bonds:['ursusShip'],stats:{atk:10,def,maxHp:10000,bat:100},skill:null}),
    chessRec({id:'t_ally',stats:{atk:10,def:0,maxHp:10000,bat:100},skill:null}),
  ];
  const spec = {...data,chess:{...data.chess,...Object.fromEntries(units.map(u=>[u.chessId,u]))},
    enemies:{...data.enemies,t_enemy:enemyRec({key:'t_enemy',atk:0,hp:100000,speed:0})}};
  const h = makeBattle({data:spec,autoFinish:false,players:[{playerId:'p1',seat:0,side:'L',colOffset:0,
    bonds:{ursusShip:{count,active:true,tier:count>=6?2:1,layers}},
    units:units.map((u,i)=>({uid:i+1,chessId:u.chessId,row:10,col:4-i}))}]});
  h.step();
  const u=h.unit('t_urs'), ally=h.unit('t_ally');
  const e=h.spawn('t_enemy',{pos:[10,7]});
  const e2=h.spawn('t_enemy',{pos:[10,8]});
  assert.ok(u && ally && e && e2);
  return {h,u,ally,e,e2,hp:u.hp};
}
function damage(h,src,u,n=1000,type='arts') {
  h.b.dealDamage({source:src,target:u,amount:n,type,canDodge:false});
}
const out = {};
for (const [layers,direct] of [[400,650],[1800,0]]) {
  const {h,u,e,hp}=scene(6,0,layers);
  damage(h,e,u);
  close(hp-u.hp,direct,'layer conversion with 100% cap');
  h.run(10.1);
  close(hp-u.hp,1000,'all ten ticks plus immediate damage preserve total');
  out['layers'+layers]=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene(3);damage(h,e,u);
  close(hp-u.hp,1000,'three members receive full immediate damage');
  assert.ok(!u.mem.ursusBleed || !u.mem.ursusBleed.size);
  h.run(10);close(hp-u.hp,1000,'three members have no delayed loss');
  out.three=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,e2,hp}=scene();
  let damageEvents=0,lossEvents=0;
  h.b.on('damageApplied',({target})=>{if(target===u)damageEvents++;});
  h.b.on('damaged',({target,dmg})=>{if(target===u && dmg?.tags?.includes('hpLoss')) lossEvents++;});
  damage(h,e,u);damage(h,e2,u,500);
  close(hp-u.hp,1275,'both hits split immediate damage');
  assert.equal(u.mem.ursusBleed.size,2,'both sources have a separate pending loss');
  h.run(10.1);
  close(hp-u.hp,1500,'two sources retain both losses');
  assert.equal(u.mem.ursusBleed.size,0);
  assert.equal(damageEvents,2,'the delayed portion is not true damage');
  assert.equal(lossEvents,20);
  out.twoSources=[hp-u.hp,damageEvents,lossEvents,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene();damage(h,e,u);damage(h,e,u,500);
  assert.equal(u.mem.ursusBleed.size,2,'two packets from the same source are separate');
  h.run(1.1);close(hp-u.hp,1297.5,'first delayed second accounts for both packets');
  h.run(9);close(hp-u.hp,1500,'both packets finish');
  out.sameSource=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene();
  h.b.dealElementDamage({source:e,target:u,amount:10,element:'erosion'});
  close(hp-u.hp,0,'elemental gauge does not remove health');
  assert.ok(!u.mem.ursusBleed || !u.mem.ursusBleed.size,'elemental gauge does not create HP loss');
  out.gauge=[u.elem.erosion,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene(6,200);damage(h,e,u,1000,'phys');
  close(hp-u.hp,680,'conversion is after defense');
  h.run(10.1);close(hp-u.hp,800,'split preserves post-defense damage');
  out.defense=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene();
  h.b.addBuff(u,{key:'test:barrier',shield:1000,duration:30});damage(h,e,u);
  close(hp-u.hp,0,'barrier fully blocks');
  assert.ok(!u.mem.ursusBleed || !u.mem.ursusBleed.size,'blocked damage does not convert');
  h.run(10.1);close(hp-u.hp,0,'blocked damage has no later loss');
  out.shield=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene();
  h.b.addBuff(u,{key:'test:barrier',shield:500,duration:30});damage(h,e,u);
  close(hp-u.hp,425,'only the unshielded portion splits');
  h.b.addBuff(u,{key:'test:newBarrier',shield:1000,duration:30});
  h.run(10.1);close(hp-u.hp,500,'loss bypasses later barriers');
  out.partialShield=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene();
  h.b.addBuff(u,{key:'test:reduction',mods:{artsTakenMul:0.5},duration:30});damage(h,e,u);
  close(hp-u.hp,425,'conversion follows incoming multiplier');
  h.run(10.1);close(hp-u.hp,500,'loss is not reduced again');
  out.reduction=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,hp}=scene();damage(h,e,u,1000,'true');
  close(hp-u.hp,1000,'true damage does not convert');
  assert.ok(!u.mem.ursusBleed || !u.mem.ursusBleed.size);
  h.run(10.1);close(hp-u.hp,1000,'true damage has no delayed loss');
  out.trueDamage=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e,e2,hp}=scene();damage(h,e,u);damage(h,e2,u);
  h.b.kill(e,null);
  assert.equal(u.mem.ursusBleed.size,1,'only the defeated source is cancelled');
  h.run(10.1);close(hp-u.hp,1850,'other source continues');
  out.sourceDeath=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,ally,hp}=scene();damage(h,ally,u);
  h.b.kill(ally,null);
  assert.ok(h.b.redeploy(ally,{free:true}),'attacker really redeploys');
  assert.equal(u.mem.ursusBleed.size,0,'source death cancels before redeployment');
  h.run(10.1);close(hp-u.hp,850,'old loss does not resume when source redeploys');
  out.sourceRevive=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,e}=scene();damage(h,e,u);
  assert.equal(u.mem.ursusBleed.size,1);
  h.b.kill(u,e);
  assert.ok(h.b.redeploy(u,{free:true}),'target really redeploys');
  assert.equal(u.mem.ursusBleed.size,0,'target defeat clears old loss');
  const hp=u.hp;h.run(10.1);close(u.hp,hp,'old loss does not return after target redeployment');
  out.targetRevive=[hp-u.hp,h.b.errors.length];
}
{
  const {h,u,hp}=scene();damage(h,null,u);
  close(hp-u.hp,850,'sourceless hit converts under current assumption');
  h.run(10.1);close(hp-u.hp,1000,'sourceless pending loss finishes');
  out.sourceless=[hp-u.hp,h.b.errors.length];
}
assert.ok(Object.values(out).every(row=>row.at(-1)===0),'no internal engine errors');
process.stdout.write(JSON.stringify(out));
