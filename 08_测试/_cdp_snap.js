// 快照面板真浏览器验证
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
  await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  await evalJs(`location.href='http://127.0.0.1:8945/?t=' + Date.now()`);
  await new Promise(r => setTimeout(r, 3600));

  // 进「更多」
  await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    if(t) t.click();
  })()`);
  await new Promise(r => setTimeout(r, 1500));

  // 点「版本」子页
  console.log('VERSION TAB:', await evalJs(`(function(){
    const b=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='version');
    if(!b) return 'NO_SUBTAB'; b.click(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 2600));

  console.log('SNAP LIST:', await evalJs(`(function(){
    const box=document.querySelector('#snapList');
    if(!box) return 'NO_PANEL';
    const items=box.querySelectorAll('.snap-item');
    return JSON.stringify({
      visible: box.offsetParent!==null,
      items: items.length,
      firstVer: (items[0]||{}).querySelector
        ? items[0].querySelector('strong').textContent : null,
      firstMeta: items[0] ? items[0].querySelector('.snap-meta').textContent
        .replace(/\\s+/g,' ').trim() : null,
      hasRestoreBtn: !!document.querySelector('[data-snap-restore]'),
      panelTitle: (document.querySelector('#snapList')||{})
        .closest('.card').querySelector('h2').textContent
    });
  })()`));

  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_snapshots.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT snapshots');

  // 移动端
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await new Promise(r => setTimeout(r, 1200));
  console.log('MOBILE:', await evalJs(`(function(){
    const de=document.documentElement;
    const wide=[...document.querySelectorAll('#snapList *')]
      .filter(el=>{const r=el.getBoundingClientRect();
        return r.width>0 && r.right>de.clientWidth+2;})
      .slice(0,3).map(el=>el.tagName+'.'+(el.className||'').toString().slice(0,18));
    const small=[...document.querySelectorAll('#snapList .btn')]
      .filter(el=>el.offsetParent!==null)
      .map(el=>Math.round(el.getBoundingClientRect().height)).filter(h=>h<28);
    return JSON.stringify({overflow:de.scrollWidth-de.clientWidth,
                          wideEls:wide, tooSmall:small});
  })()`));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_snapshots_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT mobile');

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
