// 截图：指定 tab
const list = await (await fetch('http://127.0.0.1:9444/json')).json();
const t = list.find(x => x.type === 'page' && !x.url.startsWith('edge://'));
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id = 0; const pend = new Map();
const send = (m, p = {}) => new Promise((res, rej) => {
  const i = ++id; pend.set(i, { res, rej });
  ws.send(JSON.stringify({ id: i, method: m, params: p }));
});
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (m.id && pend.has(m.id)) {
    const { res, rej } = pend.get(m.id); pend.delete(m.id);
    m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
  }
};
await new Promise(r => ws.onopen = r);
await send('Page.enable');
await send('Emulation.setDeviceMetricsOverride',
  { width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false });
await send('Page.navigate', { url: 'http://127.0.0.1:8945/' });
await new Promise(r => setTimeout(r, 4500));

const TAB = process.argv[2] || 'home';
const SUB = process.argv[3] || '';
const OUT = process.argv[4];

if (SUB) {
  await send('Runtime.evaluate', { expression:
    "document.querySelector('.tab[data-tab=more]').click()" });
  await new Promise(r => setTimeout(r, 400));
  await send('Runtime.evaluate', { expression:
    "document.querySelector('.sub-tab[data-more=" + SUB + "]').click()" });
} else {
  await send('Runtime.evaluate', { expression:
    "document.querySelector('.tab[data-tab=" + TAB + "]').click()" });
}
await new Promise(r => setTimeout(r, 1500));

const shot = await send('Page.captureScreenshot', { format: 'png' });
const fs = await import('node:fs');
fs.writeFileSync(OUT, Buffer.from(shot.data, 'base64'));
console.log('saved ' + OUT);
ws.close(); process.exit(0);
