import { avatar, initAvatars, packControls } from './avatars.js'
import { icon, sprite } from './art.js'
import { mountBan, decodeBan } from './ban.js'
import { mountShop } from './shop.js'
import { mountRoster } from './roster.js'
import { mountForms, toolInfo } from './forms.js'
import { runTool, cancelTool } from './py/client.js'

const $ = (s) => document.querySelector(s)
const page = $('#page'),
  rail = $('#rail'),
  dialog = $('#info')
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  )
const key = 'stronghold.web.v1.'
function read(k, def) {
  try {
    return JSON.parse(localStorage.getItem(key + k)) ?? def
  } catch {
    return def
  }
}
function save(k, v) {
  try {
    localStorage.setItem(key + k, JSON.stringify(v))
    return true
  } catch {
    return false
  }
}
let timer,
  current,
  controller,
  screenId = 0
function toast(t) {
  const n = $('#toast')
  n.textContent = t
  n.classList.add('visible')
  clearTimeout(timer)
  timer = setTimeout(() => n.classList.remove('visible'), 2800)
}
const links = [
  ['home', '终端首页'],
  ['tools', '全部工具'],
  ['record', '我的记录'],
  ['', '作战准备'],
  ['ban', 'Ban 位分析'],
  ['shop', '商店招募'],
  ['teams', '队伍编成'],
  ['', '资料图鉴'],
  ['operators', '干员图鉴'],
  ['bonds', '盟约图鉴'],
  ['equipment', '装备图鉴'],
]
const shortcuts = [
  ['ban', 'Ban 位分析', '查禁用组合与剩余卡池', 'ban'],
  ['shop', '商店招募', '计算刷到目标的概率', 'shop'],
  ['tool/calculate_damage_packet', '伤害计算', '输入面板与目标抗性', 'damage'],
  ['tool/evaluate_covenant', '盟约效果', '对比层数与增益', 'bond'],
  ['tool/plan_equipment_picks', '装备搭配', '规划选取和自动合成', 'gear'],
  ['tool/compare_skill_timing', '技能覆盖', '查看技能轴和重叠时间', 'time'],
]
let pool,
  rewards,
  catalog = [],
  allSearch = [],
  historyItems = read('history', []),
  stars = new Set(read('stars', []))
let localStatus = null
const ctx = { guide, decodeBan, ban: read('match', ''), go, run, cancel, setBan }
const canRun = (name) => ctx.localTools.includes(name) || catalog.find((t) => t.name === name)?.available
function cancel() {
  if (controller) {
    controller.abort()
    controller = null
  }
  cancelTool()
}
async function run(name, args = {}, onStatus) {
  let result
  if (name === '__ban_scan') return runTool(name, args, onStatus)
  if (ctx.localTools.includes(name)) {
    const c = new AbortController()
    controller = c
    onStatus?.('正在本机计算…')
    try {
      const r = await fetch('./api/calc', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, args }),
        signal: c.signal,
      })
      const v = await r.json()
      if (!r.ok || v.error) throw Error(v.error || '本机计算失败')
      result = v.result
    } catch (e) {
      if (c.signal.aborted) throw Error('已取消等待')
      throw e
    } finally {
      if (controller === c) controller = null
    }
  } else if (canRun(name)) result = await runTool(name, args, onStatus)
  else throw Error('此项需要在本机启动扩展服务。请查看使用指南。')
  if (toolInfo[name] && name !== 'calculate_python') {
    const entry = { name, args, time: Date.now() }
    historyItems = [
      entry,
      ...historyItems.filter((h) => h.name !== name || JSON.stringify(h.args) !== JSON.stringify(args)),
    ].slice(0, 30)
    save('history', historyItems)
  }
  return result
}
function go(route, args) {
  if (!route || route === 'content') route = 'home'
  const url = new URL(location.href)
  url.hash = route
  if (route !== 'teams') url.searchParams.delete('team')
  history.pushState({ args }, '', url)
  render()
}
function setBan(code) {
  ctx.ban = code || ''
  save('match', ctx.ban)
  $('#match').innerHTML =
    '<button class="match-link" data-route="ban"><span>本局代号</span><b>' +
    esc(ctx.ban || '尚未选择') +
    '</b>' +
    icon('angle', 16) +
    '</button>' +
    (ctx.ban
      ? '<button class="forget" aria-label="清除本局" title="清除本局">' + icon('close', 15) + '</button>'
      : '')
  if (ctx.ban)
    $('#match .forget').onclick = () => {
      setBan('')
      toast('已解除本局选择')
      render()
    }
}
function drawer(open) {
  document.body.classList.toggle('nav-open', open)
  $('.mobile-toggle').setAttribute('aria-expanded', String(open))
  $('.veil').hidden = !open
}
function title(k) {
  return links.find((x) => x[0] === k)?.[1] || toolInfo[k.split('/')[1]]?.[0] || '终端首页'
}
const avatarSettings = packControls()
function guide() {
  dialog.innerHTML =
    '<div class="winbar"><strong>' +
    icon('help', 18) +
    ' 使用指南</strong><button class="plain" aria-label="关闭">' +
    icon('close') +
    '</button></div><div class="guide-body">' +
    '<h3>选择计算方式</h3><p>直接搜索干员、装备或工具。进入计算器后，修改示例里的数值和角色即可试算。点星标收藏，最近 30 组参数可在「我的记录」里重新打开。</p>' +
    '<h3>带入本局 Ban 位</h3><p>在 Ban 位分析中选择盟约、输入两字码、四字母码、编号，或导入截图。商店会使用选中的本局条件，其他相关工具可以点击「带入本局」。点击侧栏代号旁的 × 可清除。</p>' +
    '<h3>浏览器版和本机版</h3><p>计算不需要大模型。浏览器版部分工具首次使用会下载 Python 运行环境，请保持网络连接。截图在浏览器内识别，队伍、收藏和记录保存在当前浏览器。队伍分享链接包含所选干员。自定义脚本不写入计算记录。</p>' +
    '<p>标记「本机」的工具需要在自己的电脑上运行服务，并安装对应的资料库或逐帧战斗引擎。<a href="https://github.com/RabbitEG/StrongholdProtocolBot/blob/main/web/README.md" target="_blank" rel="noopener">查看部署说明 ↗</a></p>' +
    '<p>非官方数值工具，依据规程 Ⅰ 1.0.1。<a href="https://github.com/RabbitEG/StrongholdProtocolBot/blob/main/THIRD_PARTY_NOTICES.md" target="_blank" rel="noopener">数据来源及许可 ↗</a></p></div>'
  dialog.querySelector('button').onclick = () => dialog.close()
  dialog.querySelector('.guide-body').prepend(avatarSettings)
  dialog.showModal()
}
const dots = '<span class="pixels" aria-hidden="true"><i></i><i></i><i></i></span>'
function sectionTitle(text, extra = '') {
  return '<div class="section-heading"><h2>' + text + '</h2><div></div>' + extra + '</div>'
}
function searchBox(id, placeholder) {
  return (
    '<div class="search-box">' +
    icon('search', 22) +
    '<input id="' +
    id +
    '" type="search" aria-label="' +
    placeholder +
    '" placeholder="' +
    placeholder +
    '" autocomplete="off" maxlength="80"><kbd>/</kbd></div>'
  )
}
function home(root) {
  root.innerHTML = `<section class="dashboard">
  <div class="winbar"><strong>${icon('code', 19)} 作战控制台</strong><span>made by 光绫　${dots}</span></div>
  <div class="hero"><div class="hero-grid"></div><img src="./terminal.svg" alt="" fetchpriority="high" class="machine">
   <div class="hero-copy"><div class="overline"><b>规程 Ⅰ</b><span>联合模拟</span><i>/</i>终极模拟</div>
   <h1>数值分析终端<span aria-hidden="true"></span></h1>
   ${searchBox('search', '搜索干员、盟约、装备或工具')}
   </div>
  </div>
 </section>
 <div id="home-body">
  ${sectionTitle('常用工具', '<a class="inline-link" href="#tools">查看全部 ' + icon('next', 17) + '</a>')}
  <div class="tiles">${shortcuts
    .map(
      ([id, label, description, image]) => `
   <a class="tile tile-${image}" href="#${id}"><span class="tile-art">${sprite(image)}</span>
   <span><b>${label}</b><small>${description}</small></span>${icon('angle', 17)}</a>`,
    )
    .join('')}</div>
  ${sectionTitle('回合速查', '<a class="inline-link" href="#tool/lookup_round_rewards">奖励明细 ' + icon('next', 17) + '</a>')}
  <section class="turns"><div class="round-controls" role="group" aria-label="回合"></div><div class="turn-out"></div></section>
 </div><div id="matches" hidden></div>`
  const input = $('#search')
  input.addEventListener('input', () => search(input.value))
  input.onkeydown = (e) => {
    if (e.key === 'Enter') $('#matches button')?.click()
    if (e.key === 'Escape') {
      input.value = ''
      search('')
      input.blur()
    }
  }
  roundPicker(root)
}
function roundPicker(root) {
  const income = pool.ultimate_shop.income
  const controls = root.querySelector('.round-controls')
  const type = (n) => (rewards.special.includes(n) ? '机变' : rewards.boss.includes(n) ? '领袖' : '常规')
  controls.innerHTML = income
    .slice(1)
    .map(
      (_, i) =>
        '<button class="turn ' +
        (type(i + 1) === '机变' ? 'special' : type(i + 1) === '领袖' ? 'boss' : '') +
        '" data-n="' +
        (i + 1) +
        '" aria-label="第 ' +
        (i + 1) +
        ' 回合，' +
        type(i + 1) +
        '">' +
        (i + 1) +
        '</button>',
    )
    .join('')
  const select = (n) => {
    save('turn', n)
    controls.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(+b.dataset.n === n)))
    root.querySelector('.turn-out').innerHTML = `
   <div class="turn-name"><span>第 ${n} 回合</span><b>${type(n)}阶段</b></div>
   <span>基础收入 <strong class="coin">${income[n]}</strong></span>
   <span>累计收入 <strong>${income.slice(1, n + 1).reduce((a, b) => a + b, 0)}</strong></span>
   <span class="turn-remark">不含悬赏及额外收益</span>
   <button class="inline-link" data-round>规划预算 ${icon('next', 17)}</button>`
    root.querySelector('[data-round]').onclick = () =>
      go('tool/plan_round_budget', { round_no: n, deadline: Math.min(n + 1, 15), budget: income[n] })
  }
  controls.onclick = (e) => {
    const n = +e.target.dataset.n
    if (n) select(n)
  }
  const prev = read('turn', 1)
  select(Number.isInteger(prev) && prev > 0 && prev <= 15 ? prev : 1)
}
function search(text) {
  const q = text.trim().toLowerCase(),
    box = $('#matches')
  box.hidden = !q
  $('#home-body').hidden = !!q
  if (!q) {
    box.replaceChildren()
    return
  }
  const items = allSearch.filter((x) => x[0].toLowerCase().includes(q))
  items.sort((a, b) => Number(b[1].startsWith(q)) - Number(a[1].startsWith(q)))
  box.innerHTML = sectionTitle('搜索结果 · ' + items.length) + '<div class="result-grid"></div>'
  const grid = box.querySelector('div.result-grid')
  for (const [, name, label, route, args] of items) {
    const button = document.createElement('button')
    button.className = 'search-result'
    button.innerHTML = '<span>' + esc(label) + '</span><b>' + esc(name) + '</b>' + icon('angle', 16)
    if (route === 'operators') {
      button.classList.add('operator-result')
      button.prepend(avatar(name, 36))
    }
    button.onclick = () => go(route, args)
    grid.append(button)
  }
  if (!items.length) grid.innerHTML = '<p class="empty">未找到匹配项，试试干员全名、盟约名或关键词。</p>'
  if (ctx.localTools.includes('search_local')) {
    const b = document.createElement('button')
    b.className = 'search-result'
    b.textContent = '在本机规程资料库中查找「' + text.trim() + '」'
    b.onclick = () => go('tool/search_local', { query: text.trim(), limit: 5 })
    grid.append(b)
  }
}
function toolTile(name) {
  const [label, category, desc] = toolInfo[name],
    active = stars.has(name)
  return `<article class="tool-tile"><a href="#tool/${name}"><small>${category}${canRun(name) ? '' : ' · 需本机'}</small><b>${label}</b><span>${esc(desc)}</span></a>
 <button class="save-star" data-star="${name}" aria-label="收藏${label}" aria-pressed="${active}">${icon('star', 18)}</button></article>`
}
function tools(root) {
  const categories = ['全部', ...new Set(catalog.map((t) => toolInfo[t.name][1]))]
  root.innerHTML =
    '<div class="tool-top">' +
    searchBox('filter', '搜索计算工具') +
    '<label><input id="ready-only" type="checkbox">只看可运行</label></div><div class="filters">' +
    categories.map((c) => '<button data-category="' + c + '">' + c + '</button>').join('') +
    '</div><div class="tool-list"></div>'
  let category = '全部'
  function update() {
    const q = $('#filter').value.trim().toLowerCase()
    for (const b of root.querySelectorAll('[data-category]'))
      b.setAttribute('aria-pressed', b.dataset.category === category)
    const shown = catalog.filter(
      ({ name }) =>
        (category === '全部' || category === toolInfo[name][1]) &&
        (!$('#ready-only').checked || canRun(name)) &&
        [name, ...toolInfo[name]].join(' ').toLowerCase().includes(q),
    )
    root.querySelector('.tool-list').innerHTML = shown.length
      ? shown.map((t) => toolTile(t.name)).join('')
      : '<p class="empty">当前筛选没有匹配的工具。</p>'
  }
  root.querySelector('.filters').onclick = (e) => {
    if (e.target.dataset.category) {
      category = e.target.dataset.category
      update()
    }
  }
  $('#filter').oninput = update
  $('#ready-only').onchange = update
  update()
}
function records(root) {
  const saved = [...stars].filter((k) => toolInfo[k])
  root.innerHTML =
    sectionTitle('星标工具') +
    (saved.length
      ? '<div class="tool-list">' + saved.map(toolTile).join('') + '</div>'
      : '<p class="empty">在「全部工具」里点击星标，即可在这里快速访问。</p>') +
    sectionTitle(
      '最近计算',
      historyItems.length ? '<button class="inline-link" id="clear">清空记录</button>' : '',
    ) +
    '<div id="history"></div>'
  root.querySelector('#clear')?.addEventListener('click', () => {
    if (confirm('清空本机的计算记录？')) {
      historyItems = []
      save('history', [])
      records(root)
    }
  })
  const list = $('#history')
  if (!historyItems.length) list.innerHTML = '<p class="empty">完成一次计算后，参数会保存在这台设备上。</p>'
  historyItems.forEach(({ time, name, args }) => {
    const item = document.createElement('button')
    item.className = 'history-item'
    item.innerHTML =
      '<b>' +
      esc(toolInfo[name]?.[0]) +
      '</b><span>' +
      esc(new Date(time).toLocaleString('zh-CN')) +
      '</span>重新填入 ' +
      icon('angle', 15)
    item.onclick = () => go('tool/' + name, args)
    list.append(item)
  })
}
function showError(root, e) {
  root.innerHTML =
    '<div class="panel error"><h2>暂时无法打开</h2><p>' +
    esc(e.message) +
    '</p><button class="btn">重新加载</button></div>'
  root.querySelector('button').onclick = () => location.reload()
}
async function render() {
  const id = ++screenId
  drawer(false)
  if (current?.startsWith('tool/') || current === 'ban') cancel()
  const route = location.hash.slice(1) || 'home',
    args = history.state?.args
  current = route
  const isTool = route.startsWith('tool/'),
    name = route.slice(5)
  document.title = title(route) + ' · 卫戍协议'
  for (const a of rail.querySelectorAll('a'))
    a.setAttribute('aria-current', a.hash === '#' + (isTool ? 'tools' : route) ? 'page' : 'false')
  page.replaceChildren()
  if (route !== 'home') {
    const head = document.createElement('div')
    head.className = 'page-heading'
    head.innerHTML =
      `<a href="#${isTool ? 'tools' : 'home'}" class="back-link" aria-label="返回${isTool ? '全部工具' : '首页'}">${icon('back')}</a><h1>${esc(title(route))}</h1>` +
      (isTool && toolInfo[name]
        ? '<button class="save-star" aria-label="收藏" data-star="' +
          esc(name) +
          '" aria-pressed="' +
          stars.has(name) +
          '">' +
          icon('star') +
          '</button>'
        : '') +
      '<button class="plain print" title="打印或存为 PDF" aria-label="打印或存为 PDF">' +
      icon('print') +
      '</button>'
    head.querySelector('.print').onclick = () => print()
    page.append(head)
  }
  const root = document.createElement('div')
  page.append(root)
  window.scrollTo(0, 0)
  try {
    if (route === 'home') home(root)
    else if (route === 'tools') tools(root)
    else if (route === 'record') records(root)
    else if (route === 'ban') await mountBan(root, ctx)
    else if (route === 'shop') await mountShop(root, ctx, args)
    else if (['operators', 'equipment', 'bonds', 'teams'].includes(route))
      await mountRoster(root, ctx, route, args)
    else if (isTool && catalog.some((t) => t.name === name)) {
      if (!canRun(name)) {
        const note = document.createElement('div')
        note.className = 'local-warning'
        note.innerHTML =
          '该工具需要本机环境。可以先查看示例和参数。<button class="inline-link">查看使用指南</button>'
        note.querySelector('button').onclick = guide
        page.append(note)
      }
      const form = document.createElement('div')
      page.append(form)
      mountForms(form, ctx, name, args)
    } else {
      history.replaceState(null, '', '#home')
      return render()
    }
  } catch (e) {
    if (id === screenId) showError(root, e)
  }
}
async function load(name) {
  const r = await fetch('./' + name)
  if (!r.ok) throw Error('静态资源加载失败。请从构建目录启动网页。')
  return r.json()
}
async function init() {
  for (const n of document.querySelectorAll('[data-icon]'))
    n.insertAdjacentHTML('afterbegin', icon(n.dataset.icon))
  $('#guide').onclick = guide
  dialog.onclick = (e) => {
    if (e.target === dialog) dialog.close()
  }
  $('.mobile-toggle').onclick = () => drawer(!document.body.classList.contains('nav-open'))
  $('.veil').onclick = () => drawer(false)
  rail.querySelector('nav').innerHTML = links
    .map(([path, label]) =>
      path
        ? '<a href="#' + path + '">' + icon(path, 20) + label + '</a>'
        : '<div class="nav-label">' + label + '</div>',
    )
    .join('')
  const [data, rounds, list, meta] = await Promise.all([
    load('data/pool-regulation-i-1.0.1.json'),
    load('data/round-rewards-regulation-i-1.0.1.json'),
    load('tools.json'),
    load('meta.json'),
  ])
  const local =
    meta.local && ['localhost', '127.0.0.1'].includes(location.hostname) ? await load('api/status') : null
  initAvatars(meta)
  pool = data
  rewards = rounds
  localStatus = local
  ctx.localTools = Array.isArray(local?.tools) ? local.tools : []
  if (localStatus) $('#mode').textContent = local.engine ? '本机引擎' : '本机服务'
  $('#version').textContent = 'Bot v' + meta.version + ' · 更新记录 ↗'
  ctx.operators = pool.operators.map((o) => o.name)
  ctx.equipment = Object.keys(pool.ultimate_shop.equipment)
  ctx.bonds = pool.bonds.map((b) => b[0])
  const int = (minimum, maximum, title, description) => ({ type: 'integer', minimum, maximum, title, description })
  const localForm = (name, properties, required, reason) => ({
    name,
    available: false,
    parameters: { type: 'object', properties, required },
    reason,
  })
  list.push(
    localForm(
      'search_local',
      { query: { type: 'string', title: '资料关键词' }, limit: int(1, 20, '结果数量') },
      ['query'],
      '需在本机建立规程资料库。',
    ),
    localForm(
      'lookup_cn_operator',
      {
        name: { type: 'string', title: '干员名称' },
        elite: int(0, 2, '精英阶段'),
        level: int(1, 90, '干员等级', '留空按当前阶段满级计算'),
        trust: int(0, 200, '信赖（%）'),
        potential: int(1, 6, '潜能'),
        skill: int(1, 3, '技能序号'),
        rank: int(1, 10, '技能等级', '8 至 10 对应专一至专三'),
        module: { type: 'string', title: '模组名称或代号' },
        module_level: int(1, 3, '模组等级'),
      },
      ['name'],
      '需在本机建立国服干员目录。',
    ),
  )
  catalog = list.filter((t) => Object.hasOwn(toolInfo, t.name))
  for (const t of catalog) if (local?.unavailable?.[t.name]) t.reason = local.unavailable[t.name]
  ctx.tools = catalog.map((t) => ({ ...t, available: canRun(t.name) }))
  ctx.aliases = meta.aliases || {}
  const builtins = Object.entries(ctx.aliases)
  for (const [id, label, values] of [
    ['operators', '干员', ctx.operators],
    ['bonds', '盟约', ctx.bonds],
    ['equipment', '装备', ctx.equipment],
  ]) {
    for (const name of values) {
      const aliases =
        id === 'operators'
          ? builtins
              .filter(([, v]) => v === name)
              .map(([k]) => k)
              .join(' ')
          : ''
      allSearch.push([name + ' ' + aliases, name, label, id, { name }])
    }
  }
  allSearch.push(
    ...catalog.map(({ name }) => [
      [name, ...toolInfo[name]].join(' '),
      toolInfo[name][0],
      toolInfo[name][1],
      'tool/' + name,
    ]),
  )
  for (const [id, label] of links) if (id && id !== 'home') allSearch.push([label, label, '导航', id])
  if (ctx.ban)
    try {
      await decodeBan(ctx.ban)
    } catch {
      ctx.ban = ''
    }
  setBan(ctx.ban)
  window.addEventListener('popstate', render)
  document.addEventListener('click', (e) => {
    const star = e.target.closest('[data-star]'),
      jump = e.target.closest('[data-route]'),
      a = e.target.closest('a[href^="#"]')
    if (star) {
      const id = star.dataset.star
      if (stars.has(id)) stars.delete(id)
      else stars.add(id)
      save('stars', [...stars])
      star.setAttribute('aria-pressed', String(stars.has(id)))
      if (current === 'record') render()
      toast(stars.has(id) ? '已加入星标工具' : '已取消星标')
    } else if (jump) go(jump.dataset.route)
    else if (a?.hash === '#content') {
      e.preventDefault()
      $('#content').focus()
    } else if (a && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey && a.hash !== '#content') {
      e.preventDefault()
      go(a.hash.slice(1))
    }
  })
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') drawer(false)
    if (
      e.key === '/' &&
      !e.metaKey &&
      !e.ctrlKey &&
      !e.altKey &&
      !dialog.open &&
      !e.target.closest('input,textarea,select,[contenteditable]')
    ) {
      e.preventDefault()
      if (!$('#search') && !$('#filter')) go('home')
      ;($('#search') || $('#filter'))?.focus()
    }
  })
  await render()
}
init().catch((e) => showError(page, e))
