let worker
let sequence = 0
const pending = new Map()

function ensureWorker() {
  if (worker) return worker
  worker = new Worker(new URL('./worker.js', import.meta.url))
  worker.onmessage = ({ data }) => {
    if (data.type === 'status') {
      for (const job of pending.values()) job.onStatus?.(data.message)
      return
    }
    const job = pending.get(data.id)
    if (!job) return
    pending.delete(data.id)
    if (data.error) job.reject(new Error(data.error))
    else job.resolve(data.result)
  }
  worker.onerror = (event) => {
    const message = event.message || '计算组件启动失败'
    for (const job of pending.values()) job.reject(new Error(message))
    pending.clear()
    worker?.terminate()
    worker = null
  }
  return worker
}

export function runTool(name, args, onStatus) {
  return new Promise((resolve, reject) => {
    const id = ++sequence
    pending.set(id, { resolve, reject, onStatus })
    try {
      ensureWorker().postMessage({ id, name, args })
    } catch (error) {
      pending.delete(id)
      reject(error)
    }
  })
}

export function cancelTool() {
  if (!pending.size) return
  worker?.terminate()
  worker = null
  for (const job of pending.values()) job.reject(new Error('计算已取消'))
  pending.clear()
}
