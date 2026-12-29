import { decodeBan } from './ban.js'
import { avatar } from './avatars.js'

const escapeHtml = (value) =>
  String(value).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
const combinations = (values, count) => {
  const result = []
  function visit(start, mask, left) {
    if (!left) {
      result.push(mask)
      return
    }
    for (let i = start; i <= values.length - left; i++) visit(i + 1, mask | values[i], left - 1)
  }
  visit(0, 0, count)
  return result
}
const percent = (x) => `${(100 * x).toFixed(2)}%`

/* Match the pool_state and ShopOdds model. All ban combinations are equally likely
   in this snapshot. A fresh card is sampled from the full remaining stock on every
   slot; seeing a card does not remove it from the pool. */
export function shopModel(pool, operator, level, banned = null) {
  const shop = pool.ultimate_shop
  const bonds = pool.bonds
  const byName = new Map(bonds.map(([name], i) => [name, 1 << i]))
  const mode = pool.modes.mode_multi_abyss
  if (!mode || mode.fixed_off.length || mode.draws[0] !== 5 || mode.draws[1] !== 5)
    throw Error('当前规则快照与商店模型不匹配')
  const cores = bonds.filter((b) => b[1] && b[2] > 0),
    addons = bonds.filter((b) => !b[1] && b[2] > 0)
  if (new Set(cores.map((b) => b[2])).size !== 1 || new Set(addons.map((b) => b[2])).size !== 1)
    throw Error('盟约权重不一致，请使用详细计算')
  const coreNames = new Set(bonds.filter((b) => b[1]).map((b) => b[0]))
  const eligible = pool.operators.filter((x) => !x.special)
  const target = eligible.find((x) => x.name === operator)
  if (!target) throw Error('请选择列表中的常驻干员')
  if (!Number.isInteger(level) || level < 1 || level > 6) throw Error('商店本数需要 1 至 6')
  const requirements = eligible.map((row) => {
    const core = row.covenants.filter((name) => coreNames.has(name))
    const names = core.length ? core : row.covenants
    return names.reduce((mask, name) => {
      if (!byName.has(name)) throw Error('盟约数据不完整')
      return mask | byName.get(name)
    }, 0)
  })
  const targetIndex = eligible.indexOf(target),
    targetMask = requirements[targetIndex]
  const totalCounts = Array(6).fill(0)
  eligible.forEach((row) => totalCounts[row.tier - 1]++)
  const coreAllowed = cores.reduce((a, [n]) => a | byName.get(n), 0),
    addonAllowed = addons.reduce((a, [n]) => a | byName.get(n), 0)
  const groupMasks = (bonds) =>
    combinations(
      bonds.map(([name]) => byName.get(name)),
      5,
    )
  let cm = groupMasks(cores),
    am = groupMasks(addons)
  if (banned !== null) {
    if (!Array.isArray(banned) || banned.length !== 10 || new Set(banned).size !== 10)
      throw Error('本局禁用需要十个不同的盟约')
    const mask = banned.reduce((m, name) => {
      if (!byName.has(name)) throw Error('本局禁用无效')
      return m | byName.get(name)
    }, 0)
    cm = cm.filter((x) => x === (mask & coreAllowed))
    am = am.filter((x) => x === (mask & addonAllowed))
    if (cm.length !== 1 || am.length !== 1 || (mask & ~(coreAllowed | addonAllowed)) !== 0)
      throw Error('本局禁用不符合联合终极规则')
  }
  function loss(mask, allowed) {
    const counts = Array(6).fill(0)
    let targetLost = false
    requirements.forEach((need, i) => {
      if (need && !(need & ~allowed) && (need & mask) === need) {
        counts[eligible[i].tier - 1]++
        if (i === targetIndex) targetLost = true
      }
    })
    return { counts, targetLost }
  }
  const ca = cm.map((mask) => loss(mask, coreAllowed)),
    aa = am.map((mask) => loss(mask, addonAllowed))
  const distribution = new Map()
  let retained = 0
  for (const c of ca)
    for (const a of aa) {
      if (c.targetLost || a.targetLost) continue
      retained++
      let total = 0
      for (let i = 0; i < level; i++)
        total += (totalCounts[i] - c.counts[i] - a.counts[i]) * shop.pool_copies[String(i + 1)]
      const rate =
        target.tier <= level
          ? 1 - (1 - shop.pool_copies[String(target.tier)] / total) ** shop.slots[String(level)]
          : 0
      distribution.set(rate, (distribution.get(rate) || 0) + 1)
    }
  const states = ca.length * aa.length
  const probability = (rows) => {
    if (!Number.isInteger(rows) || rows < 0 || rows > 10000) throw Error('排数需要 0 至 10000')
    let sum = 0
    for (const [rate, weight] of distribution) sum += weight * (1 - (1 - rate) ** rows)
    return sum / states
  }
  return { target, states, retained: retained / states, next: probability(1), probability }
}

// Adjacent rounds with identical base income share one label. Round zero is a sentinel.
function incomeRows(income) {
  const ranges = []
  for (let round = 1; round < income.length; round++) {
    const last = ranges.at(-1)
    if (last && last.value === income[round]) last.end = round
    else ranges.push({ start: round, end: round, value: income[round] })
  }
  return ranges.map(({ start, end, value }) => {
    const rounds = start === end ? start : `${start}–${end}`
    return `<div><dt>${rounds} 轮</dt><dd>${escapeHtml(value)}</dd></div>`
  }).join('')
}

export async function mountShop(root, ctx, initialArgs = {}) {
  root.innerHTML =
    '<section class="panel shop-panel"><div class="panel-title">商店招募概率</div><p>正在读取商店规则…</p></section>'
  let pool
  try {
    const response = await fetch(new URL('./data/pool-regulation-i-1.0.1.json', import.meta.url))
    if (!response.ok) throw Error('无法读取商店快照')
    pool = await response.json()
  } catch (err) {
    root.querySelector('p').textContent = err.message
    return
  }
  if (!root.isConnected) return
  let banned = null,
    code = ''
  if (ctx.ban) {
    try {
      const b = await decodeBan(ctx.ban)
      code = b.code
      banned = [...b.core, ...b.addon]
    } catch (err) {
      root.innerHTML = `<section class="panel shop-panel"><div class="panel-title">商店招募概率</div><p>${escapeHtml(err.message)}</p></section>`
      return
    }
  }
  const ops = pool.operators
    .filter((x) => !x.special)
    .map((x) => x.name)
    .sort((a, b) => a.localeCompare(b, 'zh-CN'))
  let selected = ops.includes(initialArgs.operator) ? initialArgs.operator : ops.includes('空弦') ? '空弦' : ops[0]
  root.innerHTML = `<section class="panel shop-panel"><div class="panel-title">商店招募概率 <span class="shop-tag">联合终极 · 规程Ⅰ 1.0.1</span></div>
  <p class="shop-intro">选择目标和商店本数，查看连续刷新时遇到目标的概率。${code ? `当前本局 <strong>${escapeHtml(code)}</strong>` : '未指定本局，对全部合法 Ban 位组合加权计算。'}</p>
  <div class="shop-fields"><label>目标干员<select data-shop="operator">${ops.map((name) => `<option${name === selected ? ' selected' : ''}>${escapeHtml(name)}</option>`).join('')}</select></label>
  <label>商店本数<select data-shop="level">${[1, 2, 3, 4, 5, 6].map((x) => `<option value="${x}"${Number(initialArgs.level ?? 5) === x ? ' selected' : ''}>${x} 本</option>`).join('')}</select></label>
  <label>查看排数<input data-shop="rows" type="number" value="${Number.isInteger(initialArgs.rows) && initialArgs.rows >= 0 && initialArgs.rows <= 10000 ? initialArgs.rows : 10}" min="0" max="10000" step="1"><small>计入你准备查看的免费商店和刷新排数</small></label></div>
  <p class="shop-error" role="alert" hidden></p><div data-shop="result" aria-live="polite"></div><div data-shop="chart" class="shop-chart"></div>
  <p class="shop-assumption">计算采用社区引擎的初始库存模型。各格按剩余库存独立抽取，看到但不购买不会改变库存；未考虑已购买的卡、升级奖励和锁店。未知 Ban 位时先逐局计算，再平均各局概率。${!code ? '结果含目标被 Ban 出池的情况。' : ''}</p>
  <div class="shop-actions"><button class="btn secondary" data-shop="detail">更多条件与详细计算 →</button><button class="btn secondary" data-shop="ban">选择本局 Ban 位</button></div></section>
  <section class="panel shop-panel"><div class="panel-title">回合收入与升本</div><p class="shop-intro">联合终极模拟的基础收入和升级价格，其他奖励、优惠与利息另计。</p><div class="shop-economy"><div><h3>每轮基础收入（金币）</h3><dl class="shop-income">${incomeRows(pool.ultimate_shop.income)}</dl></div><div><h3>升级价格</h3><div class="shop-prices">${pool.ultimate_shop.upgrade_prices.map((v, i) => `<div><small>${i + 1} → ${i + 2} 本</small><strong>${v}</strong></div>`).join('')}</div><p>付费刷新每次 ${pool.ultimate_shop.refresh_price} 金币。</p></div></div></section>`
  const select = root.querySelector('[data-shop="operator"]'),
    level = root.querySelector('[data-shop="level"]'),
    rows = root.querySelector('[data-shop="rows"]')
  let model = null, lastLevel = 0
  function draw() {
    const error = root.querySelector('.shop-error'),
      result = root.querySelector('[data-shop="result"]'),
      chart = root.querySelector('[data-shop="chart"]')
    try {
      const n = Number(rows.value)
      if (rows.value === '' || !Number.isInteger(n) || n < 0 || n > 10000)
        throw Error('排数请填 0 至 10000 的整数')
      if (model?.target.name !== select.value || lastLevel !== Number(level.value)) {
        model = shopModel(pool, select.value, Number(level.value), banned)
        lastLevel = Number(level.value)
      }
      const p = model.probability(n),
        steps = [1, 3, 5, 10, 20, 50, 100].filter((x) => x <= Math.max(20, n))
      if (n > 0 && !steps.includes(n)) steps.push(n)
      steps.sort((a, b) => a - b)
      result.innerHTML = `<div class="shop-target"><span class="shop-target-avatar"></span><div><small>当前目标 · ${model.target.tier} 阶</small><strong>${escapeHtml(model.target.name)}</strong></div></div><div class="shop-metrics"><div><small>${n} 排内至少遇到一次</small><strong>${percent(p)}</strong></div><div><small>下一排命中</small><strong>${percent(model.next)}</strong></div><div><small>目标留池</small><strong>${percent(model.retained)}</strong></div></div>${model.target.tier > Number(level.value) ? `<p class="shop-warning">${escapeHtml(model.target.name)} 是 ${model.target.tier} 阶，高于当前商店本数。</p>` : model.retained === 0 ? '<p class="shop-warning">目标被本局 Ban 出池。</p>' : ''}`
      result.querySelector('.shop-target-avatar').append(avatar(model.target.name, 40))
      const max = Math.max(...steps, 1),
        w = Math.min(800, Math.max(250, chart.clientWidth)),
        h = w > 550 ? 200 : 158,
        left = 45,
        right = 18,
        top = 15,
        bottom = 27
      const x = (i) => left + ((w - left - right) * i) / max,
        y = (p) => top + (h - top - bottom) * (1 - p)
      const grid = [0, 0.25, 0.5, 0.75, 1]
        .map(
          (v) =>
            `<line x1="${left}" y1="${y(v)}" x2="${w - right}" y2="${y(v)}"/><text x="${left - 8}" y="${y(v) + 4}" text-anchor="end">${Math.round(v * 100)}%</text>`,
        )
        .join('')
      const points = [...new Set([0, ...steps, ...Array.from({ length: 40 }, (_, i) => Math.round(max * ((i + 1) / 40) ** 2))])].sort((a, b) => a - b),
        coords = points.map((i) => `${x(i)},${y(model.probability(i))}`).join(' ')
      chart.innerHTML = `<div class="shop-chart-heading"><strong>累计命中概率</strong><span>至少遇到一次</span></div><svg viewBox="0 0 ${w} ${h}" role="img" aria-label="查看排数与命中概率曲线"><g class="shop-grid">${grid}</g><polyline class="shop-line" points="${coords}"/>${steps.map((i) => `<circle class="shop-point${i === n ? ' current' : ''}" cx="${x(i)}" cy="${y(model.probability(i))}" r="${i === n ? 5 : 3.5}"/>`).join('')}<text x="${left}" y="${h - 2}">0 排</text><text x="${w - right}" y="${h - 2}" text-anchor="end">${max} 排</text></svg><div class="shop-ticks">${steps.map((i) => `<span${i === n ? ' class="current"' : ''}>${i} 排 <b>${percent(model.probability(i))}</b></span>`).join('')}</div>`
      error.hidden = true
    } catch (err) {
      error.textContent = err.message
      error.hidden = false
      result.innerHTML = ''
      chart.innerHTML = ''
      model = null
    }
  }
  // Refit labels when the phone rotates without rebuilding the probability model.
  let width = root.clientWidth
  const resize = new ResizeObserver(() => {
    if (!root.isConnected) return resize.disconnect()
    if (root.clientWidth === width) return
    width = root.clientWidth
    draw()
  })
  resize.observe(root)
  select.addEventListener('change', draw)
  level.addEventListener('change', draw)
  rows.addEventListener('input', draw)
  root.querySelector('[data-shop="detail"]').onclick = () => {
    if (!model) return
    ctx.go('tool/calculate_shop_odds', {
      operator: select.value,
      level: Number(level.value),
      rows: Number(rows.value),
      ...(banned ? { banned_covenants: banned } : {}),
    })
  }
  root.querySelector('[data-shop="ban"]').onclick = () => ctx.go('ban')
  draw()
}
