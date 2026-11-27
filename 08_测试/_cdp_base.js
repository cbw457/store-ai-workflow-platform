// 底座面板真浏览器验证（2026-11-25 A3）
// 用法：node 08_测试/_cdp_base.js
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
  await new Promise(r => setTimeout(r, 3500));

  // ① 更多 → 底座
  console.log('MORE:', await evalJs(`(function(){
    const m=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    if(!m) return 'NO_MORE'; m.click(); return 'CLICKED';
  })()`));
  await new Promise(r => setTimeout(r, 700));
  console.log('BASE SUBTAB:', await evalJs(`(function(){
    const s=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='base');
    if(!s) return 'NO_BASE_SUBTAB:'+[...document.querySelectorAll('.sub-tab')].map(x=>x.dataset.more).join(',');
    s.click(); return 'CLICKED';
  })()`));
  await new Promise(r => setTimeout(r, 2500));

  console.log('PANEL:', await evalJs(`(function(){
    const p=document.querySelector('#more-base');
    const vis=(el)=>el&&el.offsetParent!==null;
    return JSON.stringify({
      paneActive: p?p.classList.contains('active'):false,
      cards: document.querySelectorAll('#more-base .card').length,
      allVisible: [...document.querySelectorAll('#more-base .card')].every(vis),
      quotaItems: document.querySelectorAll('#more-base .quota-grid .q').length,
      planChip: (document.querySelector('#quotaPlanChip')||{}).textContent,
      profileFields: ['#pfShop','#pfPhone','#pfWechat','#pfAddr','#pfCat','#pfHours','#pfNote']
        .filter(s=>!!document.querySelector(s)).length,
      hasQuick: !!document.querySelector('#quickList'),
      hasAsset: !!document.querySelector('#assetList'),
      hasSession: !!document.querySelector('#sessionList'),
      hasHelp: !!document.querySelector('#helpBox'),
      helpTitle: (document.querySelector('.help-title')||{}).textContent
    });
  })()`));

  // ② JS 错误检查
  console.log('JS ERRORS:', await evalJs(`(function(){
    return JSON.stringify(window.__errs||[]);
  })()`));

  // ③ 截图
  await evalJs(`document.querySelector('#more-base').scrollIntoView({block:'start'})`);
  await new Promise(r => setTimeout(r, 600));
  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_base_desktop.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT desktop: _base_desktop.png');

  // ④ 移动端
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await new Promise(r => setTimeout(r, 1200));
  console.log('MOBILE:', await evalJs(`(function(){
    const de=document.documentElement;
    const wide=[...document.querySelectorAll('#more-base *')].filter(el=>{
      const r=el.getBoundingClientRect();
      return r.width>0 && r.right > de.clientWidth+2;
    }).slice(0,4).map(el=>el.tagName+'.'+(el.className||'').toString().slice(0,24));
    const small=[...document.querySelectorAll('#more-base .btn, #more-base input, #more-base select')]
      .filter(el=>el.offsetParent!==null)
      .map(el=>({t:el.tagName, h:Math.round(el.getBoundingClientRect().height)}))
      .filter(x=>x.h<28);
    return JSON.stringify({
      overflow: de.scrollWidth-de.clientWidth,
      wideEls: wide,
      tooSmall: small.slice(0,4),
      quotaCols: getComputedStyle(document.querySelector('.quota-grid')).gridTemplateColumns
    });
  })()`));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_base_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT mobile: _base_mobile.png');

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
