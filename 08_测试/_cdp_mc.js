// 超级中控后台真浏览器验证
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';
const KEY = process.argv[3] || 'test_mc_key_2026';
const BASE = 'http://127.0.0.1:8950';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  let target = list.find(t => t.type === 'page' && !t.url.startsWith('edge://'));
  if (!target) { console.error('NO_TARGET'); process.exit(1); }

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

  await evalJs(`location.href='${BASE}/?t=' + Date.now()`);
  await new Promise(r => setTimeout(r, 2600));

  // ① 登录页存在
  console.log('LOGIN GATE:', await evalJs(`(function(){
    const g=document.querySelector('#loginGate');
    return JSON.stringify({visible: g?g.offsetParent!==null:false,
      hasInput: !!document.querySelector('#mcKey')});
  })()`));

  // ② 错误码
  await evalJs(`document.querySelector('#mcKey').value='wrong'; 
    document.querySelector('#btnMcLogin').click();`);
  await new Promise(r => setTimeout(r, 1800));
  console.log('BAD KEY:', await evalJs(
    `(document.querySelector('#loginMsg')||{}).textContent||''`));

  // ③ 正确码
  await evalJs(`document.querySelector('#mcKey').value='${KEY}';
    document.querySelector('#btnMcLogin').click();`);
  await new Promise(r => setTimeout(r, 3000));
  console.log('AFTER LOGIN:', await evalJs(`(function(){
    const g=document.querySelector('#loginGate'), a=document.querySelector('#mcApp');
    return JSON.stringify({gateHidden: g?g.classList.contains('hidden'):false,
      appVisible: a?a.offsetParent!==null:false,
      kpi: document.querySelectorAll('.mc-kpi').length,
      navs: document.querySelectorAll('.mc-nav').length});
  })()`));

  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_mc_overview.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT overview');

  // ④ 逐个视图
  for (const v of ['tenants', 'runs', 'demands', 'subs', 'invites',
                   'versions', 'report', 'audit']) {
    await evalJs(`(function(){
      const b=[...document.querySelectorAll('.mc-nav')].find(x=>x.dataset.v==='${v}');
      if(b) b.click();
    })()`);
    await new Promise(r => setTimeout(r, 1800));
    const info = await evalJs(`(function(){
      const m=document.querySelector('#mcMain');
      return JSON.stringify({
        cards: m?m.querySelectorAll('.mc-card').length:0,
        rows: m?m.querySelectorAll('.mc-table tbody tr').length:0,
        empty: m?m.textContent.includes('暂无'):false,
        err: m?(m.textContent.includes('Traceback')||m.textContent.includes('Error')):false,
        len: m?m.textContent.length:0
      });
    })()`);
    console.log(v, '→', info);
  }

  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_mc_audit.png'),
                   Buffer.from(shot.data, 'base64'));

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
