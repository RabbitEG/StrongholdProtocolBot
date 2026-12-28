// Offline event-level checks. No Bot, model, secrets or QQ connection.
import { getVersionData, setData } from '/engine/server/data.js';
import { makeBattle, chessRec, enemyRec } from '/engine/test/helpers/battleHarness.js';
import * as enemies from '/engine/server/sim/content/enemies.js';
import * as bosses from '/engine/server/sim/content/bosses.js';
import { leaderHitCancelled } from '/engine/server/sim/attack/health.js';
import clemnt from '/engine/server/sim/content/kits/ops/op-clemnt.js';
import { install as installItems } from '/engine/server/sim/content/items/battle.js';

const data = getVersionData('act3autochess@V3_1_1');
setData(data);
const probe = {};
function itemScene(item, other, col=5, secondCol=6) {
  const ids = ['test_one','test_two'];
  const chess = Object.fromEntries(ids.map(id => [id,chessRec({id,rangeGrid:[[0,0],[0,1],[0,2]]})]));
  const h=makeBattle({content:'lite',extraContent:[installItems],autoFinish:false,
    defs:{chess,enemies:{test_foe:enemyRec({key:'test_foe',hp:1e6,speed:0})}},
    units:ids.map((chessId,i)=>({chessId,row:10,col:4-i,
      items:[item,other][i] ? ['chess_item_'+[item,other][i]+'_e_a'] : []})),
    enemies:[col,secondCol].map(c=>({key:'test_foe',pos:[10,c]}))});
  h.step(1);
  return [h,...h.enemies(),h.unit(ids[0]),h.unit(ids[1])];
}
probe.gas=['5_12','6_05'].map(item=>{
  const [h,e] = itemScene(item,'5_12');
  h.b.applyStatus(e,'stun',{duration:2});
  h.b.applyStatus(e,'cold',{duration:2});
  const cold=e.findBuff('cold')?.timeLeft;
  h.b.applyStatus(e,'cold',{duration:2});
  return [e.findBuff('stun')?.timeLeft,cold,e.findBuff('freeze')?.timeLeft,h.b.errors.length];
});
{
  const [h,e,,u]=itemScene('6_08');
  h.b.rng=Object.assign(()=>0,h.b.rng);
  let candidates=[], picks=0;
  h.b.enemiesInKeys=()=>{picks++;return candidates;};
  for (let n=0;n<61;n++) h.b.emit('attack',{attacker:u});
  const hp=e.hp, emptyCalls=picks;
  candidates=[e];
  h.b.emit('attack',{attacker:u});
  const post=e.hp;
  h.b.emit('attack',{attacker:u});
  probe.crossbow=[emptyCalls>0,picks-emptyCalls,post<hp,e.hp===post,h.b.errors.length];
}
{
  const [h,e,,u] = itemScene('4_12');
  h.b.applyStatus(e,'cold',{duration:2});
  const before=e.hp;
  h.b.dealDamage(u,e,{type:'true',amount:1000});
  probe.baton=[before-e.hp,h.b.errors.length];
}
probe.riot=[[5,6,false,'stun'],[7,8,true,'freeze'],[5,6.1,true,'stun'],[5,6,true,'cold']].map(([a,b,own,status])=>{
  const [h,e,t,u,other]=itemScene('6_05',null,a,b);
  h.b.rng=Object.assign(()=>0,h.b.rng);
  u.skill.active=true;
  h.b.applyStatus(e,status,{duration:2,source:own?u:other});
  return [t.findBuff('cold')?.timeLeft??0,!!t.findBuff('stun'),!!t.findBuff('freeze'),h.b.errors.length];
});
function spawn(key) {
  const h = makeBattle({ content: 'generic', extraContent: [enemies, bosses], seed: 1, autoFinish: false,
    timeLimit: 90, defs: { enemies: data.enemies, chess: {} }, units: [] });
  const pos = [9,8];
  const e = h.spawn(key, { pos, route: { motion: 'WALK', start: pos, end: pos, steps: [{ t:'wait', s:99999 }] } });
  return [h, e];
}
{
  const [h,e] = spawn('enemy_9035_acspider_2');
  const series = [];
  for (const hp of [0.75,0.74,0.74,0.50,0.49,0.49,0.24,0.24]) {
    e.hp = hp * e.s.maxHp;
    h.run(hp === series.at(-1)?.hp ? 20 : 0.1);
    series.push({hp, evasion:e.s.dodgePhys});
  }
  probe.spider = series.map(({evasion})=>evasion);
  probe.spiderErrors = h.b.errors.length;
}
{
  const [h,e] = spawn('enemy_9029_acfnc_2');
  const armor = () => h.b.aliveEnemies().filter(u => u.mem.regBossId === e.id);
  h.step(1);
  probe.columns = armor().map(a=>a.x);
  const before = armor().map(a=>a.id);
  const hits = [];
  for (const x of [6,7,8,9,10,null]) {
    const start = e.hp;
    const source = x == null ? null : h.spawn('enemy_9028_acfncb', {pos:[9,x]});
    h.b.dealDamage({ source, target:e, type:'true', amount:1000, canDodge:false });
    hits.push(start-e.hp);
  }
  probe.hits = hits;
  e.hp = e.s.maxHp * 0.49;
  h.run(0.6);
  probe.replaced = armor().length === 2 && armor().every(a => !before.includes(a.id));
  const ids = armor().map(a=>a.id);
  h.run(1);
  probe.stable = armor().length === 2 && armor().every(a => ids.includes(a.id));
  probe.mechErrors = h.b.errors.length;
}
{
  const chess = chessRec({id:'t_urs',bonds:['ursusShip'],stats:{atk:10,def:0,maxHp:10000,bat:100},skill:null});
  const spec = {...data, chess:{...data.chess,t_urs:chess},
    enemies:{...data.enemies,t_enemy:enemyRec({key:'t_enemy',atk:0,hp:100000,speed:0})}};
  for (const count of [3,6]) {
    const h = makeBattle({data:spec,autoFinish:false,players:[{playerId:'p1',seat:0,side:'L',colOffset:0,
      bonds:{ursusShip:{count,active:true,tier:count===6?2:1,layers:0}},units:[{uid:1,chessId:'t_urs',row:10,col:4}]}]});
    h.step();
    const u=h.unit('t_urs'), e=h.spawn('t_enemy',{pos:[10,7]}), hp=u.hp;
    h.b.dealDamage(e,u,{amount:1000,type:'arts',canDodge:false});
    probe['ursus'+count] = [hp-u.hp,!!u.mem.ursusBleed];
    h.b.dealDamage(u,u,{amount:1e6,type:'true',canDodge:false});
    h.step(1);
    probe['layers'+count] = h.b.tempLayers('p1','ursusShip');
    probe['errors'+count] = h.b.errors.length;
  }
}
probe.limit = [299999,299999.1,299999.999999,300000,300000.01].map(x=>leaderHitCancelled({kind:'hidden',fx(){}},{isBoss:true},x));
probe.precision = [2,3].map(count => {
  const ops = ['ALL','RANGED','MELEE','MELEE'].map((position,i) => chessRec({
    id:'t_p'+i,position,stats:{atk:100},bonds:i===3?['preciShip']:[],skill:null}));
  const spec = {...data,chess:{...data.chess,...Object.fromEntries(ops.map(o=>[o.chessId,o]))}};
  const h = makeBattle({data:spec,autoFinish:false,players:[{playerId:'p1',seat:0,side:'L',colOffset:0,
    bonds:{preciShip:{count,active:true,tier:count===3?2:1,layers:100}},
    units:ops.map((o,i)=>({uid:i+1,chessId:o.chessId,row:10,col:4+i}))}]});
  h.step();
  return [...ops.map(o=>h.unit(o.chessId).s.atk>100),h.b.errors.length];
});
probe.trainingLimit = [false,true].map(trainingHitLimit => leaderHitCancelled(
  {kind:'normal',flags:{trainingHitLimit},fx(){}}, {defId:'enemy_bot_fixed_target',isBoss:false},300000));
probe.shield = [undefined,75,70].map(percent => {
  const [h,e] = spawn('enemy_9037_aceel_2');
  h.b.flags.finShieldPercent = percent;
  h.step(1);
  const {physTakenMul,artsTakenMul} = e.findBuff('reg:shield').mods;
  return [physTakenMul,artsTakenMul,h.b.errors.length];
});
{
  const [h,e] = spawn('enemy_9028_acfncb');
  const second = h.spawn('enemy_9028_acfncb',{pos:[9,8]});
  const third = h.spawn('enemy_9028_acfncb',{pos:[9,10]});
  const raw = Object.values(data.chess).find(op=>op.name==='克莱门莎' && op.isGolden);
  const s3 = clemnt.char_4231_clemnt({},raw).skills.skchr_clemnt_3;
  const unit = {x:3,y:9,s:{atk:100},canAct:true,mem:{},id:1337,side:'ally'};
  const skill = {ammoLeft:10};
  s3.onStart({unit});
  const {marks,tiles} = unit.mem.clemntBombs;
  for (const target of [third,second,e]) marks.set(target,1);
  s3.onTick({battle:h.b,unit,skill});
  probe.bombs = [marks.size,marks.has(third),skill.ammoLeft,...tiles.values(),h.b.errors.length];
}
process.stdout.write(JSON.stringify(probe));
