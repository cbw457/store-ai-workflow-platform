// 滚到快照面板截图
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = list.find(t => t.type === 'page' && t.url.includes('8945'))
             || list.find(t => t.type === 'page');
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
  await send('Page.enable'); await send('Runtime.enable');

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  console.log(await evalJs(`(function(){
    const box=document.querySelector('#snapList');
    if(!box) return 'NO_PANEL';
    box.scrollIntoView({block:'start'});
    window.scrollBy(0,-90);
    return 'scrolled';
  })()`));
  await new Promise(r => setTimeout(r, 1200));

  const shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_snapshots_view.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
