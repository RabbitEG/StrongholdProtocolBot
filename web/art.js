const paths = {
  home: 'M3 11 12 3l9 8v10h-6v-7H9v7H3Z',
  tools: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  ban: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0M6 18 18 6',
  shop: 'M3 10V8l2-5h14l2 5v2a3 3 0 0 1-6 0 3 3 0 0 1-6 0 3 3 0 0 1-6 0M5 13v8h14v-8M10 21v-5h4v5',
  operators: 'M16 7a4 4 0 1 0-8 0 4 4 0 1 0 8 0M4 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2Z',
  teams:
    'M13 7a3.5 3.5 0 1 0-7 0 3.5 3.5 0 1 0 7 0M2 21v-2a6 6 0 0 1 6-6h3a6 6 0 0 1 6 6v2ZM17 4a3.5 3.5 0 0 1 0 7M18 14q4 1 4 7',
  bonds: 'M12 2 21 7V17L12 22 3 17V7ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
  equipment: 'M3 7h18v14H3zM8 7V3h8v4M3 12h18M10 11v3h4v-3',
  record: 'M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v6l4 2',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 5 2.25C12.5 12.4 12 12.5 12 14M12 17h.01',
  menu: 'M3 5h18M3 12h18M3 19h18',
  close: 'M5 5l14 14M5 19 19 5',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
  next: 'M4 12h16m-7-7 7 7-7 7',
  back: 'M20 12H4m7-7-7 7 7 7',
  angle: 'm9 5 7 7-7 7',
  star: 'm12 2 3 6.5 7 1-5 5 .9 7.1-5.9-3.5-5.9 3.5.9-7.1-5-5 7-1Z',
  round: 'M4 20V10h4v10zM11 20V5h4v15zM18 20V2h4v18z',
  code: 'M3 4h18v16H3zM7 9l3 3-3 3M13 15h4',
  print: 'M6 9V3h12v6M6 17H2V9h20v8h-4M6 14h12v7H6zM17 11h1',
  copy: 'M8 8h12v13H8ZM15 6V3H4v13h2',
  sword: 'M5 14l5 5M8 15 19 4h2v3L10 18M3 21l4-4M13 8 9 4H4v4l5 5M14 15l6 6M19 14l-5 5',
  book: 'M5 3h15v18H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM3 19a2 2 0 0 1 2-2h14M8 7h7M8 11h4',
}
export function icon(key, size = 20) {
  if (key === 'github')
    return '<svg viewBox="0 0 24 24" width="21" height="21" aria-hidden="true" fill="currentColor"><path d="M12 .8a11.5 11.5 0 0 0-3.64 22.4c.58.11.78-.25.78-.55v-2.14c-3.2.69-3.87-1.36-3.87-1.36-.52-1.33-1.28-1.68-1.28-1.68-1.05-.72.08-.7.08-.7 1.15.08 1.76 1.18 1.76 1.18 1.02 1.76 2.7 1.25 3.36.96.1-.74.4-1.25.73-1.54-2.56-.29-5.24-1.28-5.24-5.69 0-1.25.44-2.28 1.18-3.09-.12-.29-.51-1.46.11-3.04 0 0 .97-.31 3.17 1.18a10.9 10.9 0 0 1 5.77 0c2.2-1.49 3.16-1.18 3.16-1.18.64 1.58.24 2.75.12 3.04a4.48 4.48 0 0 1 1.18 3.09c0 4.42-2.7 5.39-5.26 5.68.42.36.78 1.06.78 2.13v3.16c0 .3.2.67.8.55A11.5 11.5 0 0 0 12 .8Z"/></svg>'
  return (
    '<svg aria-hidden="true" width="' +
    size +
    '" height="' +
    size +
    '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="' +
    (paths[key] || paths.tools) +
    '"/></svg>'
  )
}
// Small pixel sprites, drawn at 24 logical pixels. Dark outlines stay crisp at any scale.
const sprites = {
  ban: `<path fill="#6554ea" d="M4 1h15v2h2v17h-2v2H4v-2H2V3h2Z"/><path fill="#b4a5ff" d="M4 3h15v15H4Z"/><path fill="white" d="M5 4h13v2H5ZM5 7h5v2H5Z"/><path fill="#4838ae" d="M7 13h2v-2h4v2h2v3H7ZM9 7h5v4H9Z"/><path fill="#211843" d="M16 8h7v6h-2v3h-3v2h-2v2h-2v2H7v-6h2v-2h2v-2h3v-2h2Z"/><path fill="#ff6c98" d="M18 10h3v3h-2v2h-2v2h-3v2h-2v2H9v-3h2v-2h2v-2h3v-2h2Z"/>`,
  shop: `<path fill="#d47d32" d="M3 4h17v3h2v5h-1v9H2v-9H1V7h2Z"/><path fill="#ffdb7c" d="M4 12h15v8H4Z"/><path fill="#543779" d="M5 13h6v6H5ZM13 13h5v7h-5Z"/><path fill="#79def6" d="M6 14h4v3H6ZM14 14h3v5h-3Z"/><path fill="#fff1be" d="M3 6h17v5H3Z"/><path fill="#fc8153" d="M3 6h4v5H2V8h1ZM10 6h3v5h-3ZM16 6h4v2h1v3h-5Z"/><path fill="#ffcb45" d="M4 3H19v2H4Z"/>`,
  damage: `<path fill="#f66191" d="M21 1v7h-2v2h-2v2h-2v2h-3v3H8v-5h2V9h2V7h2V5h2V3h2V1Z"/><path fill="#ffc1ce" d="M19 3h1v2h-2v2h-2v2h-2v2h-2v2h-2v-2h2V9h2V7h2V5h2V3Z"/><path fill="#9b74e3" d="M8 14h3v4H8v2H6v2H2v-4h2v-2h2v-2Z"/><path fill="#ffce51" d="M3 10h4v2h2v2h2v2h2v2h2v3h-4v-2H9v-2H7v-2H5v-2H3Z"/><path fill="#fffcc6" d="M6 13h2v2H6ZM3 19h2v2H3Z"/>`,
  bond: `<path fill="#47bed5" d="M9 2h6v2h4v2h2v11h-3v2h-3v2H9v-2H6v-2H3V6h2V4h4Z"/><path fill="#8cf8e4" d="M10 3h4v2h4v2h2v2h-4v2H8V9H4V7h2V5h4Z"/><path fill="#2374be" d="M12 11h4V9h4v7h-3v2h-3v2h-2Z"/><path fill="#fff" d="M8 6h2V4h2v3h-2v2H8ZM5 11h2v4H5Z"/>`,
  gear: `<path fill="#8e73da" d="M7 4h10v4h4v2h1v10H2V10h1V8h4Z"/><path fill="#c9b5ff" d="M8 5h8v5H8Z"/><path fill="#2c2248" d="M10 7h4v2h-4Z"/><path fill="#ac8ff6" d="M3 10h18v4H3Z"/><path fill="#6453b3" d="M4 15h16v4H4Z"/><path fill="#ffe26d" d="M6 10h2v9H6ZM16 10h2v9h-2ZM10 13h4v3h-4Z"/><path fill="#fff" d="M4 10h3v1H4ZM10 13h3v1h-3Z"/>`,
  time: `<path fill="#3d64db" d="M9 1h6v4h4v3h2v10h-3v3H6v-3H3V8h2V5h4Z"/><path fill="#76bbff" d="M8 5h8v2h3v11H5V8h3Z"/><path fill="#e4f9ff" d="M9 6h6v2h3v8h-2v3H8v-3H6V8h3Z"/><path fill="#48337d" d="M11 8h2v4h3v2h-5Z"/><path fill="#ffbf57" d="M10 1h4v3h-4Z"/>`,
}
export function sprite(name) {
  const content = sprites[name]
  return (
    '<svg class="sprite" aria-hidden="true" viewBox="-1 -1 26 26" shape-rendering="crispEdges"><g stroke="#231942" stroke-width="2.7" style="paint-order:stroke">' +
    content.split('/>')[0] +
    '/></g>' +
    content +
    '</svg>'
  )
}
