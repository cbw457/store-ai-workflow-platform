// PWA 真浏览器验收（2026-11-26）
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9345';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const t = list.filter(x => x.type === 'page').pop();
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let id = 0; const p = new Map();
  const send = (m, q = {}) => new Promise((res, rej) => {
    const i = ++id; p.set(i, { res, rej });
    ws.send(JSON.stringify({ id: i, method: m, params: q }));
  });
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && p.has(m.id)) {
      const { res, rej } = p.get(m.id); p.delete(m.id);
      m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
    }
  };
  await new Promise(r => ws.onopen = r);
  await send('Runtime.enable'); await send('Page.enable');
  await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  await send('Network.clearBrowserCache');

  const ev = async (x) => {
    const r = await send('Runtime.evaluate', {
      expression: x, returnByValue: true });
    return r.result && r.result.value;
  };
  // ⚠️ 异步表达式必须用 evalAsync（awaitPromise）
  //   用 ev 会拿到 Promise 对象 → "[object Object]" → 误判失败
  const evalAsync = async (x) => {
    const r = await send('Runtime.evaluate', {
      expression: x, returnByValue: true, awaitPromise: true });
    return r.result && r.result.value;
  };
  const waitFor = async (sel, ms = 12000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) {
      if (await ev(`!!document.querySelector(${JSON.stringify(sel)})`)) return true;
      await new Promise(r => setTimeout(r, 300));
    }
    return false;
  };

  let PASS = 0, FAIL = 0;
  const check = (n, c, d = '') => {
    if (c) { PASS++; console.log(`  ✅ ${n}`); }
    else { FAIL++; console.log(`  ❌ ${n}` + (d ? `  → ${d}` : '')); }
  };

  await ev(`location.href='http://127.0.0.1:8945/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 4500));

  console.log('【PWA 模块加载】');
  check('pwa.js 已加载', await ev(`typeof window.PWA === 'object'`));
  check('pwa.css 已生效',
    await ev(`!!document.querySelector('link[href*="pwa.css"]')`));
  check('manifest 已声明',
    await ev(`!!document.querySelector('link[rel="manifest"]')`));
  check('theme-color 已设置',
    await ev(`!!document.querySelector('meta[name="theme-color"]')`));

  console.log('\n【Service Worker】');
  const swState = await evalAsync(`(async function(){
    if(!('serviceWorker' in navigator)) return 'NO_SW_SUPPORT';
    const r = await navigator.serviceWorker.getRegistration();
    return r ? (r.active?'active':(r.installing?'installing':'waiting')) : 'NO_REG';
  })()`);
  check('Service Worker 已注册', swState !== 'NO_REG' && swState !== 'NO_SW_SUPPORT',
    String(swState));
  console.log(`     状态: ${swState}`);

  console.log('\n【引导横幅】');
  check('横幅元素存在', await ev(`!!document.querySelector('#pwaInstallBanner')`));
  check('横幅标题正确',
    await ev(`((document.querySelector('.pwa-banner-txt strong')||{}).textContent||'')
      .includes('添加工作台到桌面')`));
  check('横幅有按钮', await ev(`!!document.querySelector('#pwaBannerMain')`));
  check('横幅有说明文字',
    await ev(`((document.querySelector('#pwaBannerSub')||{}).textContent||'').length > 4`));

  console.log('\n【离线提示】');
  check('离线检测函数存在', await ev(`typeof window.PWA.setOffline === 'function'`));
  await ev(`window.PWA.setOffline(true)`);
  await new Promise(r => setTimeout(r, 500));
  check('离线提示条出现',
    await ev(`!!document.querySelector('#pwaOfflineBar')`));
  check('离线提示文案正确',
    await ev(`((document.querySelector('#pwaOfflineBar')||{}).textContent||'')
      .includes('服务器连接失败')`));
  await ev(`window.PWA.setOffline(false)`);
  await new Promise(r => setTimeout(r, 400));
  check('恢复后提示条消失',
    await ev(`!document.querySelector('#pwaOfflineBar')`));

  console.log('\n【版本比对】');
  const hash = await ev(`localStorage.getItem('saap_pwa_hash')`);
  check('资源 hash 已记录', !!hash, String(hash));
  const silent = await evalAsync(`(async function(){
    try { const m = await window.PWA.silentCheck();
          return m ? ('ok '+(m.current_hash||'')) : 'null'; }
    catch(e){ return 'ERR '+e.message; } })()`);
  check('静默比对可执行', String(silent).startsWith('ok'), String(silent));
  const manual = await evalAsync(`(async function(){
    try { const r = await window.PWA.manualCheck();
          return JSON.stringify({ok:r.ok, has_update:r.has_update}); }
    catch(e){ return 'ERR '+e.message; } })()`);
  check('手动检查可执行', String(manual).indexOf('"ok":true') >= 0, String(manual));

  console.log('\n【我的页面检查更新入口】');
  await ev(`[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more').click()`);
  await new Promise(r => setTimeout(r, 1200));
  await ev(`[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='settings').click()`);
  await new Promise(r => setTimeout(r, 2200));
  check('版本区存在', await ev(`!!document.querySelector('#pwaBuild')`));
  check('检查更新按钮存在', await ev(`!!document.querySelector('#btnPwaCheck')`));
  check('版本号已显示',
    await ev(`((document.querySelector('#pwaBuild')||{}).textContent||'')
      .includes('个组件')`));
  const btnBound = await ev(`typeof document.querySelector('#btnPwaCheck').onclick`);
  check('按钮已绑定点击', btnBound === 'function', btnBound);

  // 点检查更新
  await ev(`document.querySelector('#btnPwaCheck').click()`);
  await new Promise(r => setTimeout(r, 4000));
  check('检查更新有结果反馈',
    await ev(`((document.querySelector('#pwaVersionLog')||{}).textContent||'').length > 2`),
    await ev(`((document.querySelector('#pwaVersionLog')||{}).textContent||'')`));

  console.log('\n【架构边界声明】');
  check('页面标注了 PWA 仅前端形态',
    await ev(`document.body.textContent.includes('前端形态')`));
  check('页面标注业务需服务器在线',
    await ev(`document.body.textContent.includes('需要服务器在线')`));

  console.log(`\n通过 ${PASS}  失败 ${FAIL}`);
  ws.close(); process.exit(FAIL ? 1 : 0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
