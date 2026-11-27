// 三套主题首页视觉对比截图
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
  await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  await evalJs(`location.href='http://127.0.0.1:8945/?t=' + Date.now()`);
  await new Promise(r => setTimeout(r, 4000));

  for (const t of ['base', 'beauty', 'catering']) {
    await evalJs(`document.documentElement.setAttribute('data-theme','${t}');
      try{localStorage.setItem('saap_theme','${t}')}catch(e){}`);
    await new Promise(r => setTimeout(r, 900));
    const shot = await send('Page.captureScreenshot', { format: 'png' });
    const out = path.join(__dirname, `_home_${t}.png`);
    fs.writeFileSync(out, Buffer.from(shot.data, 'base64'));
    const info = await evalJs(`(function(){
      const cs=getComputedStyle(document.documentElement);
      return JSON.stringify({accent:cs.getPropertyValue('--accent').trim(),
        bg:cs.getPropertyValue('--bg').trim()});
    })()`);
    console.log(t, '→', out, info);
  }
  await evalJs(`document.documentElement.setAttribute('data-theme','base')`);
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
