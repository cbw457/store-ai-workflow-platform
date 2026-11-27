// 行业包集市 + 详情页真浏览器验证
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
  await new Promise(r => setTimeout(r, 3800));

  // 进「我的行业」
  console.log('SHOP:', await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop');
    if(!t) return 'NO_TAB'; t.click(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 2600));

  console.log('MARKET:', await evalJs(`(function(){
    const box=document.querySelector('#packList');
    const items=box?box.querySelectorAll('.pack-item'):[];
    const pills=[...document.querySelectorAll('#packList .pill')].map(p=>p.textContent.trim());
    return JSON.stringify({
      count: items.length,
      pills: pills.slice(0,4),
      hasPrice: document.body.textContent.includes('10 元/月'),
      lockBtns: document.querySelectorAll('[data-plock]').length,
      detailBtns: document.querySelectorAll('[data-pdetail]').length,
      planChip: (document.querySelector('#packPlanChip')||{}).textContent,
      priceHint: (document.querySelector('#packPriceHint')||{}).textContent||''
    });
  })()`));

  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_market.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT market');

  // 点「看详情」
  console.log('DETAIL CLICK:', await evalJs(`(function(){
    const b=document.querySelector('[data-pdetail]');
    if(!b) return 'NO_BTN'; const k=b.dataset.pdetail; b.click(); return k;
  })()`));
  await new Promise(r => setTimeout(r, 2600));

  console.log('DETAIL PAGE:', await evalJs(`(function(){
    const v=document.querySelector('#view-packdetail');
    const vis=(el)=>el&&el.offsetParent!==null;
    return JSON.stringify({
      active: v?v.classList.contains('active'):false,
      visible: vis(v),
      title: (document.querySelector('.pd-title h2')||{}).textContent,
      capCount: document.querySelectorAll('#pdCaps .pd-cap').length,
      firstCap: (document.querySelector('#pdCaps .pd-cap strong')||{}).textContent,
      tplCount: document.querySelectorAll('#pdTpl .pd-cap').length,
      buyHtml: ((document.querySelector('#pdBuy')||{}).textContent||'').slice(0,110),
      hasSubBaseBtn: !!document.querySelector('#pdSubBase')
    });
  })()`));

  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_packdetail.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT detail');

  // 移动端
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await new Promise(r => setTimeout(r, 1200));
  console.log('MOBILE:', await evalJs(`(function(){
    const de=document.documentElement;
    const wide=[...document.querySelectorAll('#view-packdetail *, #packList *')]
      .filter(el=>{const r=el.getBoundingClientRect();
        return r.width>0 && r.right>de.clientWidth+2;})
      .slice(0,4).map(el=>el.tagName+'.'+(el.className||'').toString().slice(0,20));
    const small=[...document.querySelectorAll('#view-packdetail .btn, #packList .btn')]
      .filter(el=>el.offsetParent!==null)
      .map(el=>Math.round(el.getBoundingClientRect().height)).filter(h=>h<28);
    return JSON.stringify({overflow:de.scrollWidth-de.clientWidth,
                          wideEls:wide, tooSmall:small});
  })()`));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_packdetail_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT mobile');

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
