const version = 'v0.28.3'
const cdn = `https://cdn.jsdelivr.net/pyodide/${version}/full/`
let runtime
let chain = Promise.resolve()
function status(message) {
  postMessage({ type: 'status', message })
}
async function initialize() {
  if (runtime) return runtime
  status('正在加载本地计算环境，首次使用需要联网下载')
  importScripts(cdn + 'pyodide.js')
  const py = await loadPyodide({ indexURL: cdn })
  status('正在加载数据和计算组件')
  await py.loadPackage(['numpy', 'pillow', 'sqlite3'])
  const response = await fetch(new URL('../engine.zip', self.location.href))
  if (!response.ok) throw new Error('无法下载计算数据')
  const bytes = new Uint8Array(await response.arrayBuffer())
  py.unpackArchive(bytes, 'zip', { extractDir: '/home/pyodide' })
  await py.runPythonAsync("import sys; sys.path.insert(0, '/home/pyodide'); import web_adapter")
  runtime = py
  return py
}
self.onmessage = (event) => {
  chain = chain.then(async () => {
    const { id, name, args } = event.data
    try {
      const py = await initialize()
      status('正在计算')
      py.globals.set('_web_name', name)
      py.globals.set('_web_args', JSON.stringify(args))
      const json = await py.runPythonAsync('web_adapter.dispatch_json(_web_name, _web_args)')
      postMessage({ id, result: JSON.parse(json) })
    } catch (error) {
      const detail = String(error.message || error)
      const lines = detail.trim().split('\n')
      const pythonError = [...lines]
        .reverse()
        .find((line) =>
          /^(ValueError|TypeError|KeyError|RuntimeError|ModuleNotFoundError|OverflowError|MemoryError):/.test(
            line,
          ),
        )
      let message =
        pythonError || (detail.includes('Failed to fetch') ? '计算环境下载失败，请检查网络后重试' : detail)
      if (pythonError?.startsWith('ModuleNotFoundError:')) message = '当前计算需要浏览器中没有的组件'
      postMessage({
        id,
        error: message.replace(/^(ValueError|TypeError|KeyError|RuntimeError|OverflowError|MemoryError):\s*/, ''),
      })
    }
  })
}
