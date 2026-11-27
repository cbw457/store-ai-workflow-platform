// 评审前可走通性验证（2026-11-26）
// 商家评审最怕「点了没反应」→ 把三个页面的关键交互全走一遍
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

  // ⚠️⚠️⚠️ **awaitPromise 只在真需要时用**（2026-11-26 评审前踩到）
  //   evalJs(同步表达式) 带 awaitPromise:true → CDP 会去 await 一个非 Promise
  //   → 某些情况下 evaluate 不返回 → 后续步骤全部错乱
  //   → 表现为"手动能跑、脚本跑不出"（最费时间的坑）
  // ✅ 拆成两个：evalJs（同步）与 evalAsync（需要 await 时）
  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true });
    return r.result && r.result.value;
  };
  const evalAsync = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result && r.result.value;
  };

  // 收集未捕获错误
  await evalJs(`window.__errs=[];
    window.addEventListener('error',e=>window.__errs.push(String(e.message)));
    window.addEventListener('unhandledrejection',e=>window.__errs.push('REJ:'+String(e.reason)));`);

  // ⭐⭐⭐ **强制清缓存 + 硬刷新**（2026-11-26 评审前踩到）
  //   只加 ?t= 时间戳**清不掉 app.js 的缓存**
  //   → 浏览器用旧 JS → 以为"改了没生效" → 白查半小时
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  await send('Network.clearBrowserCache');
  await evalJs(`location.href='http://127.0.0.1:8945/?t=' + Date.now()`);
  await new Promise(r => setTimeout(r, 3600));
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  // ⭐ **等关键元素真的渲染出来**（不靠固定等待时长）
  //   之前用固定 2500ms → 慢机器/冷启动时页面还没渲染 → 误判"按钮没了"
  const waitFor = async (sel, ms = 12000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) {
      const ok = await evalJs(
        `!!document.querySelector(${JSON.stringify(sel)})`);
      if (ok) return true;
      await new Promise(r => setTimeout(r, 400));
    }
    return false;
  };
  // ⚠️⚠️⚠️ **点击必须等 view 真的 active**（2026-11-26 评审前踩到）
  //   之前只等 DOM 里有元素（querySelector 能查到隐藏元素）
  //   → 元素在非 active 的 view 里 → 点了没反应
  //   → 表现为"详情页 active=false、内容为空"
  const waitViewActive = async (viewId, ms = 8000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) {
      const ok = await evalJs(
        `!!(document.querySelector('${viewId}')||{}).offsetParent`);
      if (ok) return true;
      await new Promise(r => setTimeout(r, 300));
    }
    return false;
  };
  await evalJs(`window.__errs=[];
    window.addEventListener('error',e=>window.__errs.push(String(e.message)));
    window.addEventListener('unhandledrejection',e=>window.__errs.push('REJ:'+String(e.reason)));`);

  // ── 页面1：我的行业 → 点详情 → 返回 ──
  console.log('【我的行业】');
  await evalJs(`[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop').click()`);
  await waitViewActive('#view-shop');
  console.log('  集市渲染:', await waitFor('#packList .pack-item'));

  console.log('  详情点击:', await evalJs(`(function(){
    const b=document.querySelector('[data-pdetail]');
    if(!b) return 'NO_BTN';
    const name=b.dataset.pdetail;
    // ⛔ **必须等按钮的 onclick 绑好**（集市是异步渲染的）
    //   直接 b.click() 若此时 handler 还没绑 → 点了没反应
    if(!b.onclick) return 'NO_HANDLER';
    // ⚠️ 用 onclick() 而不是 click()：
    //   click() 走完整用户交互路径 → 元素在**非 active 的 view** 里时
    //   浏览器**不派发** click → 表现为"点了没反应"
    //   （实测：view-shop 还没 active 时 b.click() 无效，onclick() 正常）
    b.onclick();
    return name;
  })()`));
  // ⛔⛔⛔ **选择器不能带逗号**（2026-11-26 评审前踩到）
  //   '#pdCaps .pd-cap, #pdBuy' 是 OR 语义 → #pdBuy 静态存在 → 立刻返回 true
  //   → 没等内容渲染 → 检查时 active 还是 false → 误判"点了没反应"
  await waitFor('#pdCaps .pd-cap');
  console.log('  详情页:', await evalJs(`(function(){
    const v=document.querySelector('#view-packdetail');
    return JSON.stringify({
      active: v?v.classList.contains('active'):false,
      title: (document.querySelector('.pd-title h2')||{}).textContent,
      caps: document.querySelectorAll('#pdCaps .pd-cap').length,
      tpls: document.querySelectorAll('#pdTpl .pd-cap').length,
      buyVisible: !!document.querySelector('#pdBuy'),
      buyText: ((document.querySelector('#pdBuy')||{}).textContent||'').replace(/\\s+/g,' ').trim().slice(0,80)
    });
  })()`));

  console.log('  返回按钮:', await evalJs(`(function(){
    const b=document.querySelector('[data-goto="shop"]');
    if(!b) return 'NO_BACK';
    if(!b.onclick) return 'NO_HANDLER';
    b.onclick(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 1800));
  console.log('  返回后:', await evalJs(`(function(){
    const s=document.querySelector('#view-shop'), d=document.querySelector('#view-packdetail');
    return JSON.stringify({shopActive:s?s.classList.contains('active'):false,
      detailActive:d?d.classList.contains('active'):false});
  })()`));

  // ── 页面2：底座 → 点每个子面板 ──
  console.log('【底座】');
  await evalJs(`[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more').click()`);
  await new Promise(r => setTimeout(r, 1300));
  await evalJs(`[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='base').click()`);
  console.log('  底座渲染:', await waitFor('#more-base .card'));
  console.log('  六模块:', await evalJs(`(function(){
    const pane=document.querySelector('#more-base');
    const cards=pane?[...pane.querySelectorAll('.card')]:[];
    return JSON.stringify({
      cards: cards.length,
      titles: cards.map(c=>{const h=c.querySelector('h2,h3');return h?h.textContent.trim():'?';}),
      empties: [...pane.querySelectorAll('.placeholder')].map(p=>p.textContent.slice(0,22)),
      kpiCount: pane.querySelectorAll('.quota-item, .quota-row, .kpi').length
    });
  })()`));

  // 资料表单能填
  console.log('  资料可填:', await evalJs(`(function(){
    const pane=document.querySelector('#more-base');
    const inp=pane?pane.querySelector('input[type=text], input:not([type])'):null;
    if(!inp) return 'NO_INPUT';
    const before=inp.value;
    inp.value='测试门店名';
    inp.dispatchEvent(new Event('input',{bubbles:true}));
    return JSON.stringify({found:true, placeholder:inp.placeholder||'',
      changed: inp.value!==before});
  })()`));

  // ── 页面3：版本管理 → 快照列表 → 恢复按钮（不点，只验证存在）──
  console.log('【版本管理】');
  await evalJs(`[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='version').click()`);
  console.log('  版本页渲染:', await waitFor('#verUnitList .ver-row'));
  console.log('  四卡:', await evalJs(`(function(){
    const pane=document.querySelector('#more-version');
    const cards=pane?[...pane.querySelectorAll('.card')]:[];
    return JSON.stringify({
      cards: cards.length,
      titles: cards.map(c=>{const h=c.querySelector('h2,h3');return h?h.textContent.trim():'?';}),
      units: document.querySelectorAll('#verUnitList li').length,
      snaps: document.querySelectorAll('#snapList .snap-item').length,
      restoreBtns: document.querySelectorAll('[data-snap-restore]').length,
      policySel: !!document.querySelector('#verPolicySel, select')
    });
  })()`));

  // 策略切换（仅提示 → 可一键更新）
  console.log('  策略切换:', await evalJs(`(function(){
    const sels=[...document.querySelectorAll('#more-version select')];
    if(!sels.length) return 'NO_SELECT';
    const s=sels[0];
    const opts=[...s.options].map(o=>o.value);
    return JSON.stringify({options:opts, current:s.value});
  })()`));

  console.log('\n【未捕获错误】:', await evalJs(
    `JSON.stringify(window.__errs||[])`));

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
