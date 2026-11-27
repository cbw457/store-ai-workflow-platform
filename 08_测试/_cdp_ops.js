// 运营面板真浏览器验证（2026-11-25）
// 用法：node 08_测试/_cdp_ops.js
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  let target = list.find(t => t.type === 'page' && t.url.includes('8945'))
             || list.find(t => t.type === 'page' && !t.url.startsWith('edge://'));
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

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  await evalJs(`location.href='http://127.0.0.1:8945/'`);
  await new Promise(r => setTimeout(r, 3000));

  // ① 更多 → 运营
  const r1 = await evalJs(`(function(){
    const m=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    if(!m) return 'NO_MORE_TAB'; m.click(); return 'CLICKED';
  })()`);
  console.log('MORE TAB:', r1);
  await new Promise(r => setTimeout(r, 800));

  const r2 = await evalJs(`(function(){
    const s=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='ops');
    if(!s) return 'NO_OPS_SUBTAB:'+[...document.querySelectorAll('.sub-tab')].map(x=>x.dataset.more).join(',');
    s.click(); return 'CLICKED';
  })()`);
  console.log('OPS SUBTAB:', r2);
  await new Promise(r => setTimeout(r, 2000));

  const r3 = await evalJs(`(function(){
    const pane=document.querySelector('#more-ops');
    return JSON.stringify({
      paneVisible: pane ? pane.classList.contains('active') : false,
      heatRows: document.querySelectorAll('#heatBox .heat-row').length,
      deadRows: document.querySelectorAll('#deadBox .dead-row').length,
      notifyRows: document.querySelectorAll('#notifyBox .notify-row').length,
      deadCount: (document.querySelector('#deadCount')||{}).textContent,
      notifyCount: (document.querySelector('#notifyCount')||{}).textContent,
      pushBtn: !!document.querySelector('#btnPushFeishu'),
      hasFeishuBtnText: (document.querySelector('#btnPushFeishu')||{}).textContent
    });
  })()`);
  console.log('OPS PANEL:', r3);

  // ② 点推飞书（未配置 → 应给出提示，不崩）
  const r4 = await evalJs(`(function(){
    const b=document.querySelector('#btnPushFeishu');
    if(!b) return 'NO_BTN'; b.click(); return 'CLICKED';
  })()`);
  console.log('PUSH BTN:', r4);
  await new Promise(r => setTimeout(r, 2000));
  const r5 = await evalJs(`(document.querySelector('#pushMsg')||{}).textContent`);
  console.log('PUSH MSG:', r5);

  // ③ 标记已回告
  const r6 = await evalJs(`(function(){
    const b=document.querySelector('[data-notify-mark]');
    if(!b) return 'NO_MARK_BTN'; b.click(); return 'CLICKED';
  })()`);
  console.log('MARK BTN:', r6);
  await new Promise(r => setTimeout(r, 1800));

  await evalJs(`document.querySelector('#more-ops').scrollIntoView({block:'start'})`);
  await new Promise(r => setTimeout(r, 600));
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  const out = path.join(__dirname, '_ops_shot.png');
  fs.writeFileSync(out, Buffer.from(shot.data, 'base64'));
  console.log('SHOT:', out);

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
