import { avatar } from './avatars.js'

/* Stable code orders mirror stronghold.ban_codes. */
const CORE = '炎 萨尔贡 维多利亚 谢拉格 阿戈尔 叙拉古 卡西米尔 乌萨斯 伊比利亚 莱塔尼亚'.split(' ')
const ADDON = '精准 迅捷 灵巧 坚守 助力 远见 奇迹 突袭 不屈 聚合 奥术'.split(' ')
const LETTERS = 'ABCDEFGHJKMNPRSTUVWXYZ'
const esc = (text) =>
  String(text).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
function combinations(items, n, start = 0, selected = [], result = []) {
  if (selected.length === n) {
    result.push([...selected])
    return result
  }
  for (let i = start; i <= items.length - (n - selected.length); i++) {
    selected.push(items[i])
    combinations(items, n, i + 1, selected, result)
    selected.pop()
  }
  return result
}
const coreGroups = combinations(CORE, 5)
const addonGroups = combinations(ADDON, 5)
const keyAt = (i) => LETTERS[Math.floor(i / LETTERS.length)] + LETTERS[i % LETTERS.length]
const coreKeys = coreGroups.map((_, i) => keyAt(i))
const addonKeys = addonGroups.map((_, i) => keyAt(i))
const total = coreGroups.length * addonGroups.length
let bookPromise
async function book() {
  if (!bookPromise)
    bookPromise = Promise.all([
      fetch(new URL('./data/ban-han-v1.json', import.meta.url)).then((r) => {
        if (!r.ok) throw Error('无法读取代号表')
        return r.json()
      }),
      fetch(new URL('./data/pool-regulation-i-1.0.1.json', import.meta.url)).then((r) => {
        if (!r.ok) throw Error('无法读取卡池')
        return r.json()
      }),
    ])
      .then(([names, pool]) => ({ names, pool }))
      .catch((e) => {
        bookPromise = null
        throw e
      })
  return bookPromise
}
function fromParts(ci, ai, names) {
  const code = coreKeys[ci] + addonKeys[ai],
    c = names.core[coreKeys[ci]],
    a = names.addon[addonKeys[ai]]
  if (!c || !a) throw Error('代号数据不完整')
  return {
    code,
    han: c[0] + a[0],
    number: ci * addonGroups.length + ai + 1,
    core: [...coreGroups[ci]],
    addon: [...addonGroups[ai]],
    parts: [c, a],
  }
}
export async function decodeBan(value) {
  const { names } = await book()
  let code = String(value).trim()
  if (/^#?\d+$/.test(code)) {
    const num = Number(code.replace(/^#/, ''))
    if (!Number.isSafeInteger(num) || num < 1 || num > total) throw Error('编号范围是 1 至 ' + total)
    return fromParts(Math.floor((num - 1) / addonGroups.length), (num - 1) % addonGroups.length, names)
  }
  if ([...code].length === 2 && !/^[A-Za-z]{2}$/.test(code)) {
    const [a, b] = [...code]
    const ci = coreKeys.findIndex((k) => names.core[k][0] === a),
      ai = addonKeys.findIndex((k) => names.addon[k][0] === b)
    if (ci < 0 || ai < 0) throw Error('两字代号有误，请检查顺序')
    return fromParts(ci, ai, names)
  }
  code = code.toUpperCase()
  if (!/^[A-Z]{4}$/.test(code)) throw Error('请输入两字代号、四字母短码或编号')
  const ci = coreKeys.indexOf(code.slice(0, 2)),
    ai = addonKeys.indexOf(code.slice(2))
  if (ci < 0 || ai < 0) throw Error('未找到这个四字母短码')
  return fromParts(ci, ai, names)
}
export async function encodeBan(core, addon) {
  const { names } = await book()
  const eq = (a, b) => a.length === 5 && new Set(a).size === 5 && b.every((v) => a.includes(v))
  const ci = coreGroups.findIndex((a) => eq(core, a)),
    ai = addonGroups.findIndex((a) => eq(addon, a))
  if (ci < 0 || ai < 0) throw Error('核心和附加盟约各选 5 个')
  return fromParts(ci, ai, names)
}
function randomNumber(max) {
  const array = new Uint32Array(1),
    limit = Math.floor(4294967296 / max) * max
  do {
    crypto.getRandomValues(array)
  } while (array[0] >= limit)
  return array[0] % max
}
function origins(part, pool) {
  const [char, name, source, faction] = part
  if (source === 'acg') return esc(char) + '（角色信息未公开）'
  if (source === 'external') return esc(name) + '（明日方舟）'
  if (source === 'faction') return esc(name) + '（' + esc(faction) + '）'
  const op = pool.operators.find((o) => o.name === name && !o.special)
  if (!op) return esc(name)
  const required = op.covenants.filter((x) => CORE.includes(x))
  return esc(name) + '（' + esc((required.length ? required : op.covenants).join('、')) + '）'
}
function rosterFor(match, pool) {
  const banned = new Set([...match.core, ...match.addon])
  return pool.operators.filter((o) => {
    if (o.special) return false
    const core = o.covenants.filter((x) => CORE.includes(x))
    const required = core.length ? core : o.covenants
    return !required.length || !required.every((x) => banned.has(x))
  })
}
export async function mountBan(root, ctx) {
  const { names, pool } = await book()
  let core = [],
    addon = [],
    result = null,
    history = []
  const initial = ctx.ban
  if (initial)
    try {
      result = await decodeBan(initial)
      core = result.core.slice()
      addon = result.addon.slice()
    } catch (_) {}
  root.innerHTML = `
    <div class="ban-page">
      <div class="ban-intro"><span class="ban-kicker">OPERATION BRIEF / 01</span><h1>本局禁用</h1><p>设置本局、查询代号，或随机抽一局。按照规程Ⅰ 1.0.1 联合终极模拟计算。</p></div>
      <div class="ban-layout"><section class="panel ban-panel"><h2 class="panel-title">选择禁用盟约</h2>
        <p class="ban-note">核心与附加盟约各选择 5 个。点击可取消。</p>
        <div class="ban-pick-head">核心盟约 <span data-core-count aria-live="polite"></span></div><div class="ban-picks" data-core role="group" aria-label="核心盟约"></div>
        <div class="ban-pick-head">附加盟约 <span data-addon-count aria-live="polite"></span></div><div class="ban-picks" data-addon role="group" aria-label="附加盟约"></div>
        <div class="ban-actions"><button type="button" class="btn" data-apply>确认本局</button><button type="button" class="btn secondary" data-clear>清空</button></div>
      </section><section class="panel ban-panel"><h2 class="panel-title">代号查询</h2>
        <p class="ban-note">输入两字、四字母短码或编号，例如 MATK。</p>
        <form class="ban-query"><label for="ban-code-input">本局代号</label><div class="ban-inline"><input id="ban-code-input" autocomplete="off" placeholder="输入代号或编号"><button class="btn" type="submit">查询</button></div></form>
        <div class="ban-divider"></div>
        <h3>随机抽取</h3><p class="ban-note">每次独立等概率抽取，结果可能重复。</p>
        <div class="ban-inline"><label for="ban-draw-count">抽取数量</label><input id="ban-draw-count" type="number" min="1" max="30" value="1"><button class="btn secondary" type="button" data-random>抽取</button></div>
        <div class="ban-draws" aria-live="polite"></div>
      </section></div><div class="ban-error" role="alert"></div><div class="ban-result" aria-live="polite"></div>
      <section class="panel ban-panel ban-upload"><h2 class="panel-title">读取截图</h2><p class="ban-note">选择「确认本局信息」截图。图片只在浏览器处理，保留左侧三排图标即可。</p><input type="file" accept="image/png,image/jpeg,image/webp" aria-label="选择本局截图" data-image><div class="ban-actions"><button class="btn secondary" type="button" data-scan>识别截图</button></div><p class="ban-scan-status" aria-live="polite"></p></section>
      <section class="panel ban-panel ban-roster" hidden><h2 class="panel-title">常规干员留池名单</h2><p class="ban-note">按该干员所在阶级统计。自选和原型单独计算。</p><div class="ban-filters"><label>阶级 <select data-tier><option value="">全部阶级</option>${[1, 2, 3, 4, 5, 6].map((x) => `<option value="${x}">${x} 阶</option>`).join('')}</select></label><label>搜索 <input data-search placeholder="干员或盟约"></label></div><div data-roster></div></section>
    </div>`
  const $ = (s) => root.querySelector(s)
  const error = (message) => {
    $('.ban-error').textContent = message || ''
  }
  function picks() {
    for (const [selector, items, selected, count] of [
      ['[data-core]', CORE, core, '[data-core-count]'],
      ['[data-addon]', ADDON, addon, '[data-addon-count]'],
    ]) {
      $(count).textContent = selected.length + ' / 5'
      $(selector).innerHTML = items
        .map(
          (n) =>
            `<button type="button" class="ban-chip ${selected.includes(n) ? 'is-active' : ''}" data-name="${esc(n)}" aria-pressed="${selected.includes(n)}">${esc(n)}</button>`,
        )
        .join('')
      $(selector)
        .querySelectorAll('button')
        .forEach(
          (btn) =>
            (btn.onclick = () => {
              const n = btn.dataset.name,
                i = selected.indexOf(n)
              if (i >= 0) selected.splice(i, 1)
              else if (selected.length < 5) selected.push(n)
              else {
                error('每类最多选择 5 个盟约')
                return
              }
              error('')
              picks()
              // Rebuilding the choice buttons must not strand keyboard users.
              Array.from($(selector).querySelectorAll('button')).find((next) => next.dataset.name === n)?.focus()
            }),
        )
    }
  }
  function renderRoster() {
    if (!result) return
    const tier = $('[data-tier]').value,
      q = $('[data-search]').value.trim().toLowerCase()
    const ops = rosterFor(result, pool).filter(
      (o) =>
        (!tier || String(o.tier) === tier) &&
        (!q || o.name.toLowerCase().includes(q) || o.covenants.join(' ').toLowerCase().includes(q)),
    )
    $('[data-roster]').innerHTML =
      `<p class="ban-roster-count" aria-live="polite">符合条件 ${ops.length} 人</p><div class="ban-roster-list" role="list">${ops.map((o) => `<div role="listitem"><div class="ban-roster-avatar" data-operator="${esc(o.name)}"></div><div class="ban-roster-text"><strong>${esc(o.name)}</strong><span>${o.tier} 阶 · ${esc(o.covenants.join('、'))}</span></div></div>`).join('')}</div>${ops.length ? '' : '<p>没有符合条件的干员</p>'}`
    $('[data-roster]').querySelectorAll('.ban-roster-avatar').forEach((node) => {
      node.append(avatar(node.dataset.operator, 36))
    })
  }
  function show(match) {
    result = match
    core = match.core.slice()
    addon = match.addon.slice()
    picks()
    if (ctx.setBan) ctx.setBan(match.code)
    $('.ban-result').innerHTML =
      `<section class="panel ban-panel"><div class="ban-result-head"><div><span class="ban-kicker">MATCH RECORD</span><h2>作战记录「${esc(match.han)}」</h2><p class="ban-code">${esc(match.code)} <span>#${String(match.number).padStart(6, '0')}</span></p></div><span class="ban-result-mark">✦</span></div><p class="ban-names">${origins(match.parts[0], pool)} × ${origins(match.parts[1], pool)}</p><div class="ban-record"><div><b>核心禁用</b><p>${match.core.map(esc).join('、')}</p></div><div><b>附加禁用</b><p>${match.addon.map(esc).join('、')}</p></div></div><button type="button" class="btn secondary" data-complex>组合概率与条件查询 →</button></section>`
    $('.ban-result [data-complex]').onclick = () =>
      ctx.go('tool/lookup_ban_pool', {
        query: { known_banned: [...match.core, ...match.addon], roster: { tier: 4 } },
      })
    $('.ban-roster').hidden = false
    renderRoster()
    error('')
  }
  root.querySelector('.ban-query').onsubmit = async (e) => {
    e.preventDefault()
    try {
      show(await decodeBan($('#ban-code-input').value))
    } catch (e) {
      error(e.message)
    }
  }
  $('[data-apply]').onclick = async () => {
    try {
      show(await encodeBan(core, addon))
    } catch (e) {
      error(e.message)
    }
  }
  $('[data-clear]').onclick = () => {
    core = []
    addon = []
    picks()
    error('')
  }
  $('[data-tier]').onchange = renderRoster
  $('[data-search]').oninput = renderRoster
  $('[data-random]').onclick = () => {
    const count = Number($('#ban-draw-count').value)
    if (!Number.isInteger(count) || count < 1 || count > 30) {
      error('抽取数量请填 1 至 30')
      return
    }
    history = Array.from({ length: count }, () =>
      fromParts(randomNumber(coreGroups.length), randomNumber(addonGroups.length), names),
    )
    $('.ban-draws').innerHTML = history
      .map(
        (m, i) =>
          `<button type="button" data-index="${i}"><strong>${esc(m.han)}</strong> <span>${m.code} · #${String(m.number).padStart(6, '0')}</span><small>${origins(m.parts[0], pool)} × ${origins(m.parts[1], pool)}</small></button>`,
      )
      .join('')
    $('.ban-draws')
      .querySelectorAll('button')
      .forEach((b) => (b.onclick = () => show(history[Number(b.dataset.index)])))
    if (count === 1) show(history[0])
    else error('')
  }
  $('[data-scan]').onclick = async () => {
    const file = $('[data-image]').files[0],
      status = $('.ban-scan-status')
    if (!file) {
      status.textContent = '请先选择截图'
      return
    }
    if (file.size > 12 * 1024 * 1024) {
      status.textContent = '图片超过 12 MB，请裁掉右侧地图后重试'
      return
    }
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) {
      status.textContent = '请选择 PNG、JPEG 或 WebP 图片'
      return
    }
    const button = $('[data-scan]')
    button.disabled = true
    status.textContent = '正在本地识别，请稍候…'
    try {
      const bytes = new Uint8Array(await file.arrayBuffer())
      let binary = ''
      for (let i = 0; i < bytes.length; i += 32768) binary += String.fromCharCode(...bytes.subarray(i, i + 32768))
      const scan = await ctx.run('__ban_scan', { base64: btoa(binary) }, (msg) => {
        status.textContent = String(msg)
      })
      show(await decodeBan(scan.code))
      status.textContent = '识别完成，请核对禁用名单'
    } catch (e) {
      status.textContent =
        '部分盟约图标不够清晰，请发送原图或单独截取左侧盟约区域。' + (e?.message ? ' ' + e.message : '')
    } finally {
      button.disabled = false
    }
  }
  picks()
  if (result) show(result)
}
