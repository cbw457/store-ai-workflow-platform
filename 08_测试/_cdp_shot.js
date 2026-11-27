// 截图指定标签页
const URL_ = process.argv[2];
const TAB = process.argv[3] || 'billing';
const OUT = process.argv[4];
const PORT = process.argv[5] || '9333';
const W = parseInt(process.argv[6] || '1400', 10);
const H = parseInt(process.argv[7] || '1100', 10);

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = list.find(t => t.type === 'page' && !t.url.startsWith('edge://'));
  if (!target) { console.error('no target'); process.exit(1); }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  let id = 0; const pending = new Map();
  const send = (m, p = {}) => new Promise((res, rej) => {
    const mid = ++id; pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method: m, params: p }));
  });
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id); pending.delete(msg.id);
      msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
    }
  };
  await new Promise(r => ws.onopen = r);
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride',
    { width: W, height: H, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: URL_ });
  await new Promise(r => setTimeout(r, 3500));
  await send('Runtime.evaluate', {
    expression: `document.querySelector('.tab[data-tab="${TAB}"]').click()`, });
  await new Promise(r => setTimeout(r, 2500));
  const r = await send('Page.captureScreenshot', { format: 'png' });
  require('fs').writeFileSync(OUT, Buffer.from(r.data, 'base64'));
  console.log('saved', OUT);
  ws.close(); process.exit(0);
}
main().catch(e => { console.error('ERR', e.message); process.exit(1); });
