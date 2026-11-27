// 三页面评审前状态核对（2026-11-26）
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = list.find(t => t.type === 'page' && t.url.includes('8945'))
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

  // ── 页面1：我的行业 ──
  console.log('PAGE 1 我的行业:', await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop');
    if(!t) return 'NO_TAB';
    t.click();
    return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 2600));
  console.log('  状态:', await evalJs(`(function(){
    const cards=document.querySelectorAll('#packList .pack-item');
    const btnLabels=[...document.querySelectorAll('#packList .pack-actions button')]
      .map(b=>b.textContent.replace(/\\s+/g,' ').trim());
    return JSON.stringify({
      cards: cards.length,
      firstName: (cards[0]||{}).querySelector('.pack-head strong')
        ? cards[0].querySelector('.pack-head strong').textContent : null,
      pills: [...document.querySelectorAll('#packList .pill')].map(p=>p.textContent.trim()).slice(0,3),
      btnLabels: [...new Set(btnLabels)],
      hasPriceHint: !!document.querySelector('#packPriceHint'),
      priceHintText: (document.querySelector('#packPriceHint')||{}).textContent||''
    });
  })()`));

  // ── 页面2：底座 ──
  await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    if(t) t.click();
  })()`);
  await new Promise(r => setTimeout(r, 1400));
  await evalJs(`(function(){
    const b=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='base');
    if(b) b.click();
  })()`);
  await new Promise(r => setTimeout(r, 2400));
  console.log('PAGE 2 底座:', await evalJs(`(function(){
    const pane=document.querySelector('#more-base');
    const cards=pane?pane.querySelectorAll('.card'):[];
    return JSON.stringify({
      visible: pane?pane.offsetParent!==null:false,
      cards: cards.length,
      cardTitles: [...cards].map(c=>{
        const h=c.querySelector('h2,h3'); return h?h.textContent.trim():'?';}),
      placeholders: [...document.querySelectorAll('#more-base .placeholder')]
        .map(p=>p.textContent.slice(0,28))
    });
  })()`));

  // ── 页面3：版本管理 ──
  await evalJs(`(function(){
    const b=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='version');
    if(b) b.click();
  })()`);
  await new Promise(r => setTimeout(r, 2400));
  console.log('PAGE 3 版本管理:', await evalJs(`(function(){
    const pane=document.querySelector('#more-version');
    const cards=pane?pane.querySelectorAll('.card'):[];
    return JSON.stringify({
      visible: pane?pane.offsetParent!==null:false,
      cards: cards.length,
      cardTitles: [...cards].map(c=>{
        const h=c.querySelector('h2,h3'); return h?h.textContent.trim():'?';}),
      snapItems: document.querySelectorAll('#snapList .snap-item').length,
      verUnits: document.querySelectorAll('#verUnits li, #verUnits .recent-list li').length
    });
  })()`));

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
