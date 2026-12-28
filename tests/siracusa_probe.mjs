// Deterministic trials drive real bond handlers, never a Monte Carlo surrogate.
import { getVersionData, setData } from '/engine/server/data.js';
import { makeBattle, chessRec, enemyRec } from '/engine/test/helpers/battleHarness.js';

const data = getVersionData('act3autochess@V3_1_1');
setData(data);
function scene() {
  const roster = ['a','b','c'].map(id=>chessRec({id, bonds:['siracusaShip'], stats:{bat:500,atk:1}, skill:null}));
  const h = makeBattle({autoFinish:false, data:{...data,
    chess:{...data.chess,...Object.fromEntries(roster.map(o=>[o.chessId,o]))},
    enemies:{...data.enemies, dummy:enemyRec({key:'dummy',hp:1e9,atk:0,speed:0})}},
    players:[0,1].map(p=>({playerId:'p'+p,seat:p,side:p?'R':'L',coords:"field",colOffset:0,
      bonds:{siracusaShip:{count:6,active:true,tier:2,layers:0}},
      units:(p?['c']:['a','b']).map((chessId,i)=>({uid:3*p+i+1,chessId,row:10,col:3+i+4*p}))}))});
  h.step(1);
  const [a,b,c] = roster.map(o=>h.unit(o.chessId));
  if (![a,b,c].every(u => u.deployed && u.s.flags.stealth)) throw Error('all three operators must be deployed');
  const enemy=h.spawn('dummy',{pos:[9,8]});
  function hit(source=a,draw=0,dmg={}) {
    const hp=enemy.hp;
    const rng=h.b.rng;
    h.b.rng=Object.assign(()=>draw,rng);
    try { h.b.emit('damaged',{source,target:enemy,dmg:{type:'phys',...dmg},amount:1}); }
    finally { h.b.rng=rng; }
    if (h.b.errors.length) throw Error('simulation error');
    return hp>enemy.hp;
  }
  return {h,a,b,c,enemy,hit};
}
const results={};
{
  const {a,b,c,hit}=scene();
  const success=[];
  for (let i=1;i<=721;i++) {
    if (hit([a,b,c][i%3],.9999999999)) success.push(i);
  }
  results.guarantee=success;
}
{
  const {a,b,c,hit}=scene();
  results.shared=[hit(a,.001389), hit(a,.0014), hit(c,.00277), hit(b,.0014), hit(a,.00277)];
  results.filter=[hit(a,0,{attackType:'ADDITION'}),hit(a,0,{attackType:'SPLASH'}),hit(a,0,{tags:['dot']}),
    hit(a,0,{type:'element'}), hit(a,0,{type:'elemental'}),hit(a,0,{isSkill:true})];
}
function window(change, at=11) {
  const s=scene(), {a,h,hit}=s;
  h.b.removeBuff(a,'bond:siracusa:stealth');
  h.run(8);
  change(s);
  h.run(at-8);
  return hit(a);
}
results.owner=window(({h,a})=>h.b.applyStatus(a,'cold',{duration:5}));
results.foreign=window(({h,b})=>h.b.applyStatus(b,'cold',{duration:5}));
results.enemy=window(({h,enemy})=>h.b.applyStatus(enemy,'stun',{duration:5}));
results.stat=window(({h,a})=>h.b.addBuff(a,{key:'test',duration:5,mods:{atkPct:1}}));
results.immune=window(({a})=>{a.def={...a.def,immune:new Set(['stun'])};});
results.expiry=window(({h,a})=>h.b.applyStatus(a,'cold',{duration:3}),19);
results.deadline=window(({h,a})=>h.b.applyStatus(a,'cold',{duration:20}),18.2);
results.cancelled=window(({h,a})=>{h.b.on('beforeStatus',e=>{e.cancel=true;});h.b.applyStatus(a,'cold',{duration:5});});
results.sameTick=window(({h,a})=>{
  h.b.addBuff(a,{key:'instant',flags:{disarm:true}});
  h.b.removeBuff(a,'instant');
});
{
  const {h,a,hit}=scene();
  h.b.applyStatus(a,'stealth',{duration:13});
  h.b.removeBuff(a,'bond:siracusa:stealth');
  h.run(17);
  results.extraStealth=hit(a);
  h.run(7);
  results.extraStealthExpired=hit(a);
}
{
  const {h,a,hit}=scene();
  h.b.removeBuff(a,'bond:siracusa:stealth');
  h.run(2);
  h.b.applyStatus(a,'cold',{duration:20});
  h.run(7);
  h.b.applyStatus(a,'cold',{duration:20,refresh:'extend',force:true,ignoreSelect:true});
  h.run(4);
  results.refrozen=hit(a);
}
{
  const {h,a,hit}=scene();
  h.b.removeBuff(a,'bond:siracusa:stealth');
  h.run(2);
  h.b.applyStatus(a,'stun',{duration:20});
  h.run(7);
  h.b.applyStatus(a,'stun',{duration:20});
  h.run(4);
  results.repeat=hit(a);
  h.b.removeBuff(a,'stun');
  results.afterExpiry=hit(a);
}
process.stdout.write(JSON.stringify(results));
