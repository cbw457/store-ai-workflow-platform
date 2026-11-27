// 行业包按钮交互真测（点了必须有反应）
// 用法：node 08_测试/_cdp_pack2.js
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  let target = list.find(t => t.type === 'page' && t.url.includes('8945'))
             || list.find(t => t.type === 'page');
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
  await send('Log.enable'); await send('Runtime.enable');

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  // ⭐ 捕获未处理的 rejection
  await evalJs(`(function(){
    window.__rej = [];
    window.addEventListener('unhandledrejection', e => {
      window.__rej.push(String(e.reason && e.reason.message || e.reason));
    });
    return 'ok';
  })()`);

  await evalJs(`location.href='http://127.0.0.1:8945/'`);
  await new Promise(r => setTimeout(r, 3500));
  console.log('TENANT:', await evalJs(
    `localStorage.getItem('saap_tenant') || '(未设→default)'`));

  await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop');
    t.click(); return 'ok';
  })()`);
  await new Promise(r => setTimeout(r, 2500));

  // 点第一个「开通并启用」
  console.log('CLICK:', await evalJs(`(function(){
    const b=document.querySelector('[data-buy]');
    if(!b) return 'NO_BTN';
    const pk=b.dataset.buy; b.click(); return pk;
  })()`));
  await new Promise(r => setTimeout(r, 3000));

  console.log('REJECTIONS:', await evalJs(`JSON.stringify(window.__rej||[])`));
  console.log('TOAST:', await evalJs(`(function(){
    const t=document.querySelector('.toast');
    return t ? (t.textContent||'').trim() : '(无 toast 元素)';
  })()`));
  console.log('STATE:', await evalJs(`(function(){
    const box=document.querySelector('#packList');
    return JSON.stringify({
      owned: box.querySelectorAll('.pack-owned').length,
      buyBtns: box.querySelectorAll('[data-buy]').length,
      unbuyBtns: box.querySelectorAll('[data-unbuy]').length
    });
  })()`));

  await evalJs(`document.querySelector('#view-shop').scrollIntoView({block:'start'})`);
  await new Promise(r => setTimeout(r, 600));
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_pack_click.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT: _pack_click.png');

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
