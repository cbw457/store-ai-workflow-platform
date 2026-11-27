// 我的数据页 + 工具调度面板验证（2026-11-25）
// 用法：node 08_测试/_cdp_data.js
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
  await new Promise(r => setTimeout(r, 3200));

  // ① 更多 → 我的数据
  console.log('MORE:', await evalJs(`(function(){
    const m=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    if(!m) return 'NO_MORE'; m.click(); return 'CLICKED';
  })()`));
  await new Promise(r => setTimeout(r, 700));
  console.log('DATA SUBTAB:', await evalJs(`(function(){
    const s=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='data');
    if(!s) return 'NO_DATA_SUBTAB:'+[...document.querySelectorAll('.sub-tab')].map(x=>x.dataset.more).join(',');
    s.click(); return 'CLICKED';
  })()`));
  await new Promise(r => setTimeout(r, 1200));

  console.log('PANEL:', await evalJs(`(function(){
    const p=document.querySelector('#more-data');
    const vis=(el)=>el&&el.offsetParent!==null;
    return JSON.stringify({
      paneVisible: p?p.classList.contains('active'):false,
      exportBtn: !!document.querySelector('#btnExportData'),
      migrateBtn: !!document.querySelector('#btnMigrate'),
      deactivateBtn: !!document.querySelector('#btnDeactivate'),
      purgeBtn: !!document.querySelector('#btnPurge'),
      previewBtn: !!document.querySelector('#btnPurgePreview'),
      tokenInput: !!document.querySelector('#inPurgeToken'),
      cards: document.querySelectorAll('#more-data .card').length,
      allVisible: [...document.querySelectorAll('#more-data .card')].every(vis)
    });
  })()`));

  // ② 点导出
  console.log('EXPORT:', await evalJs(`(function(){
    const b=document.querySelector('#btnExportData');
    if(!b) return 'NO_BTN'; b.click(); return 'CLICKED';
  })()`));
  await new Promise(r => setTimeout(r, 3000));
  console.log('EXPORT MSG:', await evalJs(
    `(document.querySelector('#exportDataMsg')||{}).textContent`));

  // ③ 点删除预览
  console.log('PREVIEW:', await evalJs(`(function(){
    const b=document.querySelector('#btnPurgePreview');
    if(!b) return 'NO_BTN'; b.click(); return 'CLICKED';
  })()`));
  await new Promise(r => setTimeout(r, 2000));
  console.log('PREVIEW MSG:', await evalJs(
    `(document.querySelector('#purgeMsg')||{}).textContent`));
  console.log('PREVIEW BOX:', (await evalJs(
    `(document.querySelector('#purgeDetail')||{}).textContent||''`)).slice(0, 200));

  await evalJs(`document.querySelector('#more-data').scrollIntoView({block:'start'})`);
  await new Promise(r => setTimeout(r, 600));
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  const out = path.join(__dirname, '_data_shot.png');
  fs.writeFileSync(out, Buffer.from(shot.data, 'base64'));
  console.log('SHOT:', out);

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
