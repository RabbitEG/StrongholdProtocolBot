import {trace} from '/lane.mjs';

// The hand is built by Match. Do not create a token from a name or assume
// that a particular operator always holds a token on every skill.
function inventory(ps, board, owner, check) {
  const u = board.find(x => x.name === owner);
  const piece = ps.board.get(u.row + ',' + u.col);
  const stacks = ps.hand.filter(x => x?.kind === 'token' && x.ownerUid === piece.uid);
  check(stacks.length === 1, owner + '当前' + u.skill + '技能没有唯一可手摆的召唤物，请核对干员和技能。');
  const stack = stacks[0];
  const rec = ps.gd.token(stack.id);
  const grants = ps.gd.placeableTokens(piece.id, ps.loadoutFor(ps.gd.chess(piece.id)));
  check(grants.length === 1 && grants[0].tokenId === stack.id && grants[0].count === stack.count,
    '召唤物数量与技能配置不符');
  const cells = [];
  for (const key of ps.deployMap().keys()) {
    if (ps.board.has(key)) continue;
    const [row, col] = key.split(',').map(Number);
    if (ps._legal(stack, row, col)) cells.push({row, col});
  }
  return {stack, info: {id:stack.id, name:rec.name, skill:u.skill, limit:stack.count, cells}};
}

function place(ps, stack, spots, check) {
  const deployed = [];
  const {id, ownerUid, count} = stack;
  check(spots.length <= count, '超过本体可发放的召唤物数量');
  for (const {row, col, dir} of spots) {
    const key = row + ',' + col;
    check(ps.hand.includes(stack) && !ps.board.has(key) &&
      ps.move(stack.uid, {area:'board', row, col}, dir).ok, '召唤物无法落在指定格子');
    const t = ps.board.get(key);
    check(t?.kind === 'token' && t.ownerUid === ownerUid && t.id === id && t.dir === dir,
      '召唤物所属或方向不符');
    deployed.push({uid:t.uid, tokenId:id, ownerUid, row, col, dir});
  }
  return deployed;
}

export function trySummons(input, {withRound, prepare, ready, check}) {
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const run = (seed, spots) => withRound(seed, (match, ids, scene) => {
    const ps = match.order[0];
    const board = prepare(ps, input.units, ids);
    const {stack, info} = inventory(ps, board, input.owner, check);
    const tokens = place(ps, stack, spots, check);
    match.seed = seed;
    ready(match, {a:board}, tokens);
    const layout = {board, info, ...scene};
    if (input.layout_only) return layout;
    check(same(layout, input.layout), '试放时原盘、召唤物或来敌发生改变');
    const battle = match._normalBattle(ps);
    check(tokens.every(t => battle.allyUnits.some(u =>
      u.kind === 'token' && u.uid === t.uid && u.defId === t.tokenId && u.ownerUnit?.uid === t.ownerUid &&
      u.tileR === t.row && u.tileC === t.col && u.dir === t.dir)), '实际参战的召唤物与指定布置不符');
    const sample = trace(battle, ps, check, false);
    check(!match.errorCount, '本路召唤物试打引擎报错');
    return {seed, leaks:sample.leaks, exits:sample.exits.length};
  });
  if (input.layout_only) return run(input.seed, []);
  return {cases: input.placements.map(spots => ({spots,
    runs:Array.from({length:input.trials}, (_, i) => run(input.seed+i, spots))}))};
}
