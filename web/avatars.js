// Resolve only a complete operator field. Prototype IDs never enter this index.
const ids = new Map(), names = new Map(), poolForms = new Map()
let roles = {}
const key = (text) => text.normalize('NFKC').trim().toLowerCase()
export function initAvatars(meta) {
  roles = meta.roleIcons || {}
  ids.clear()
  names.clear()
  poolForms.clear()
  for (const [id, name, role] of meta.forms || []) {
    const op = { id, name, role }
    ids.set(id, op)
    names.set(key(name), names.has(key(name)) ? null : op)
  }
  for (const [alias, target] of Object.entries(meta.avatarAliases || {})) {
    if (!names.has(key(alias))) names.set(key(alias), names.get(key(target)))
  }
  for (const [name, id] of Object.entries(meta.poolForms || {})) poolForms.set(key(name), ids.get(id))
}

function identity(name, { charId, pool = true }) {
  if (charId != null) return ids.get(charId)
  if (typeof name !== 'string' || name.length > 64) return
  return ids.get(name) || (pool && poolForms.get(key(name))) || names.get(key(name))
}

let files = new Map()
function paint(node, op) {
  const [color, path] = roles[op.role]
  node.style.color = color
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('viewBox', '0 0 24 24')
  const line = document.createElementNS(svg.namespaceURI, 'path')
  line.setAttribute('d', path)
  svg.append(line)
  node.replaceChildren(svg)
  const file = files.get(op.id)
  if (!file) return
  const image = new Image(parseInt(node.style.width), parseInt(node.style.height))
  image.alt = ''
  image.loading = 'lazy'
  image.decoding = 'async'
  image.onerror = () => image.remove()
  image.onload = () => image.classList.add('ready')
  image.src = file
  node.append(image)
}

export function avatar(name, size = 32, options = {}) {
  const op = identity(name, options)
  if (!op || !Object.hasOwn(roles, op.role)) return document.createDocumentFragment()
  const node = document.createElement('span')
  node.className = 'op-avatar'
  node.dataset.operator = op.id
  node.title = op.name + ' · ' + op.role
  node.setAttribute('aria-hidden', 'true')
  node.style.width = node.style.height = size + 'px'
  paint(node, op)
  return node
}

function replacePack(next) {
  for (const url of files.values()) URL.revokeObjectURL(url)
  files = next
  for (const node of document.querySelectorAll('.op-avatar[data-operator]')) paint(node, ids.get(node.dataset.operator))
}

export function packControls() {
  const section = document.createElement('section')
  section.className = 'avatar-pack'
  section.innerHTML = `<h3>干员小头像</h3>
    <p>默认显示职业图标。可多选已获许可、与本版校验清单一致的 PNG，文件名用角色 ID。图片仅在当前页面使用，不上传，刷新后清除。<a href="https://github.com/RabbitEG/StrongholdProtocolBot/blob/main/web/README.md#干员小头像" target="_blank" rel="noopener">头像包说明 ↗</a></p>
    <div><button type="button" class="btn">选择本地头像</button>
    <button type="button" class="btn secondary">清除</button></div>
    <input type="file" multiple accept="image/png" hidden><p role="status"></p>`
  const input = section.querySelector('input')
  const [choose, clear] = section.querySelectorAll('button')
  const status = section.querySelector('[role=status]')
  let pending
  function report(message = '') {
    clear.disabled = !files.size
    status.textContent = (files.size ? '已加载 ' + files.size + ' 张。' : '当前使用职业图标。') + message
  }
  report()
  clear.onclick = () => {
    pending?.abort()
    choose.disabled = false
    replacePack(new Map())
    report()
  }
  choose.onclick = () => input.click()
  input.onchange = async () => {
    const selected = Array.from(input.files)
    input.value = ''
    if (!selected.length) return
    if (selected.length > ids.size) return report('一次最多选择 ' + ids.size + ' 张。')
    pending?.abort()
    pending = new AbortController()
    const { signal } = pending
    choose.disabled = true
    clear.disabled = false
    status.textContent = '正在核对角色和文件…'
    const next = new Map()
    try {
      const response = await fetch(new URL('data/avatar-checksums.json', import.meta.url), { signal })
      if (!response.ok || !crypto.subtle) throw Error()
      const hashes = await response.json()
      for (const file of selected) {
        signal.throwIfAborted()
        const id = /^([a-z0-9_]+)\.png$/.exec(file.name)?.[1]
        if (!ids.has(id) || !hashes[id] || file.size > 131072 || !file.size || next.has(id)) continue
        const bytes = await file.arrayBuffer()
        const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
        signal.throwIfAborted()
        if (Array.from(digest, (n) => n.toString(16).padStart(2, '0')).join('') === hashes[id])
          next.set(id, URL.createObjectURL(new Blob([bytes], { type: 'image/png' })))
      }
      signal.throwIfAborted()
      if (next.size) replacePack(next)
      const missed = selected.length - next.size
      report(missed ? missed + ' 个文件的名称、版本或大小不符，已跳过。' : '')
    } catch {
      for (const url of next.values()) URL.revokeObjectURL(url)
      if (!signal.aborted) report('未能核验，请检查网络或使用 HTTPS 页面。')
    } finally {
      if (pending.signal === signal) choose.disabled = false
    }
  }
  return section
}
