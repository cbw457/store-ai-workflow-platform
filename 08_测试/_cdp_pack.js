// 行业包前端浏览器验收（2026-11-25 A4）
// 用法：node 08_测试/_cdp_pack.js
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

  // ① 切到「我的行业」
  console.log('SHOP TAB:', await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop');
    if(!t) return 'NO_SHOP_TAB'; t.click(); return 'CLICKED';
  })()`));
  await new Promise(r => setTimeout(r, 2500));

  console.log('PACK LIST:', await evalJs(`(function(){
    const box=document.querySelector('#packList');
    if(!box) return 'NO_PACK_LIST';
    const items=box.querySelectorAll('.pack-item');
    const vis=(el)=>el&&el.offsetParent!==null;
    const first=items[0];
    return JSON.stringify({
      itemCount: items.length,
      allVisible: [...items].every(vis),
      firstName: first?(first.querySelector('strong')||{}).textContent:null,
      firstIcon: first?(first.querySelector('.pack-icon')||{}).textContent:null,
      hasBuyBtn: box.querySelectorAll('[data-buy]').length,
      hasOwned: box.querySelectorAll('.pack-owned').length,
      emptyHint: (box.textContent||'').includes('暂无可售行业包')
    });
  })()`));

  // ② 点「开通并启用」→ 看付费墙提示（demo1 已是 brand 档）
  console.log('BUY CLICK:', await evalJs(`(function(){
    const b=document.querySelector('[data-buy]');
    if(!b) return 'NO_BUY_BTN';
    b.setAttribute('data-pick', b.dataset.buy);
    b.click(); return 'CLICKED:'+b.dataset.buy;
  })()`));
  await new Promise(r => setTimeout(r, 2500));
  console.log('AFTER BUY:', await evalJs(`(function(){
    const box=document.querySelector('#packList');
    return JSON.stringify({
      owned: box.querySelectorAll('.pack-owned').length,
      buyBtns: box.querySelectorAll('[data-buy]').length,
      toastText: (document.querySelector('.toast')||{}).textContent||''
    });
  })()`));

  // ③ 截图
  await evalJs(`document.querySelector('#view-shop').scrollIntoView({block:'start'})`);
  await new Promise(r => setTimeout(r, 700));
  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_pack_desktop.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT desktop: _pack_desktop.png');

  // ④ 移动端
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await new Promise(r => setTimeout(r, 1500));
  console.log('MOBILE:', await evalJs(`(function(){
    const de=document.documentElement;
    const box=document.querySelector('#packList');
    const wide=[...box.querySelectorAll('*')].filter(el=>{
      const r=el.getBoundingClientRect();
      return r.width>0 && r.right > de.clientWidth+2;
    }).slice(0,4).map(el=>el.tagName+'.'+(el.className||'').toString().slice(0,24));
    const small=[...box.querySelectorAll('.btn')].filter(el=>el.offsetParent!==null)
      .map(el=>Math.round(el.getBoundingClientRect().height)).filter(h=>h<28);
    return JSON.stringify({
      overflow: de.scrollWidth-de.clientWidth,
      wideEls: wide,
      tooSmall: small,
      itemCount: box.querySelectorAll('.pack-item').length
    });
  })()`));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_pack_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT mobile: _pack_mobile.png');

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
