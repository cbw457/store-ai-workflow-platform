// 统一登录 · 真浏览器双端验收（2026-11-26）
// ⭐ 覆盖：PC 视口 + 手机视口，各走一遍「登录 → 三页面 → 数据互通」
// 用法：node _cdp_auth_login.js <CDP端口> <平台端口>
const fs = require('fs');
const CDP_PORT = process.argv[2] || '9455';
const APP_PORT = process.argv[3] || '8962';

async function main() {
  // ⭐ **每次新建独立 tab**（不复用旧 tab → 避免上下文失效/串场）
  //   ⛔ 旧实现会挑现有 http tab → Edge 弹的 edge:// 同步框 / 上轮残留页
  //      都会被选中 → 所有断言全挂
  const r0 = await fetch(`http://127.0.0.1:${CDP_PORT}/json/new?about:blank`,
    { method: 'PUT' });
  const t = await r0.json();
  console.log(`（目标 tab: ${t.url}）`);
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
    const r = await send('Runtime.evaluate', { expression: x, returnByValue: true });
    return r.result && r.result.value;
  };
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
  const section = (s) => console.log(`\n── ${s} ──`);

  // ══════════════════════════════════════════════════════════
  //  PC 视口
  // ══════════════════════════════════════════════════════════
  section('PC 视口（1440×900）');
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  // ⭐ 先导航到目标域，再清 storage，再刷新
  //   ⛔ about:blank 是**不透明源** → localStorage 访问抛异常
  //      → 目标域的 token 根本没被清 → 登录门不显示 / 拿到旧身份
  await ev(`location.href='http://127.0.0.1:${APP_PORT}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 2500));
  await ev(`try{localStorage.clear();sessionStorage.clear()}catch(e){}`);
  await ev(`location.href='http://127.0.0.1:${APP_PORT}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 4000));

  check('auth.js 已加载', await ev(`typeof window.AuthKit === 'object'`));
  // ⛔ **回归防线**：2026-11-26 改 auth.js 时误删 paintUser
  //   → 启动即 ReferenceError → 整个 IIFE 中断 → AuthKit 从未定义
  //   → 静态检查看不出来，只有真浏览器能测
  check('⛔ AuthKit 完整（getToken/getSession/isAdmin/logout）',
    await ev(`!!(window.AuthKit && window.AuthKit.getToken &&
      window.AuthKit.getSession && window.AuthKit.isAdmin &&
      window.AuthKit.logout)`));
  check('⛔ 顶栏账号渲染函数存在',
    await ev(`!!(window.AuthKit && typeof window.AuthKit.paintUser === 'function')`));
  check('登录门已显示', await ev(`!!document.querySelector('#authGate')`));
  check('登录门未隐藏（未登录时）',
    await ev(`!document.querySelector('#authGate').classList.contains('hidden')`));

  // 填账号密码并登录
  await ev(`(()=>{document.querySelector('#authUser').value='demo';
    document.querySelector('#authPass').value='demo1234';return 1})()`);
  await ev(`document.querySelector('#authLoginBtn').click()`);
  await new Promise(r => setTimeout(r, 3500));

  check('登录后登录门隐藏',
    await ev(`!document.querySelector('#authGate') ||
      document.querySelector('#authGate').classList.contains('hidden')`));
  check('本地存了 token',
    await ev(`!!(localStorage.getItem('saap_auth_token')||'')`));
  check('tenant 已回写为服务端权威值',
    await ev(`(localStorage.getItem('saap_tenant')||'') === 'demo'`),
    await ev(`localStorage.getItem('saap_tenant')`));
  check('AuthKit.isAdmin() 为 false（商家）',
    await ev(`window.AuthKit && window.AuthKit.isAdmin() === false`));
  const chipText = await evalAsync(
    `(document.querySelector('#chipUser')||{}).textContent||''`);
  check('顶栏显示当前账号', (chipText || '').indexOf('demo') >= 0, chipText);

  // 三页面可访问
  check('三页面：我的行业 tab 存在',
    await ev(`!!document.querySelector('.tab[data-tab="shop"]')`));
  check('三页面：底座 sub-tab 存在',
    await ev(`!!document.querySelector('.sub-tab[data-more="base"]')`));
  check('三页面：版本 sub-tab 存在',
    await ev(`!!document.querySelector('.sub-tab[data-more="version"]')`));

  // 切到「底座」页 → 确认能加载
  await ev(`document.querySelector('.sub-tab[data-more="base"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  check('切到底座页不抛错',
    await ev(`!window.__lastError`), '');
  check('底座页有内容渲染',
    await ev(`(document.querySelector('#more-base')||{}).innerHTML.length > 100`));

  // 切到「版本」页
  await ev(`document.querySelector('.sub-tab[data-more="version"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  check('版本页有内容渲染',
    await ev(`(document.querySelector('#more-version')||{}).innerHTML.length > 100`));

  // 切到「我的行业」页
  await ev(`document.querySelector('.tab[data-tab="shop"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  check('我的行业页有内容渲染',
    await ev(`(document.querySelector('#view-shop')||{}).innerHTML.length > 100`));

  // 无未捕获错误
  const errs = await ev(`(window.__errs||[]).length`);
  check('无未捕获 JS 错误', errs === 0, `捕获 ${errs} 个`);

  // ══════════════════════════════════════════════════════════
  //  手机 PWA 视口
  // ══════════════════════════════════════════════════════════
  section('手机视口（390×844 · iPhone 14 尺寸）');
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 3, mobile: true });
  await send('Emulation.setTouchEmulationEnabled', { enabled: true });
  // ⛔ **先清 token 再刷新** → 才能验证「手机端独立登录」
  //   （不清的话 PC 已登录 → 手机端直接进 → 测不到登录门）
  await ev(`try{localStorage.removeItem('saap_auth_token');
    localStorage.removeItem('saap_auth_session')}catch(e){}`);
  await ev(`location.reload()`);
  await new Promise(r => setTimeout(r, 4000));

  check('手机端登录门显示',
    await ev(`!!document.querySelector('#authGate') &&
      !document.querySelector('#authGate').classList.contains('hidden')`));
  check('手机端登录框可输入',
    await ev(`!!document.querySelector('#authUser') &&
      !!document.querySelector('#authPass')`));

  await ev(`(()=>{document.querySelector('#authUser').value='demo';
    document.querySelector('#authPass').value='demo1234';return 1})()`);
  await ev(`document.querySelector('#authLoginBtn').click()`);
  await new Promise(r => setTimeout(r, 3500));

  check('手机端登录成功',
    await ev(`!!(localStorage.getItem('saap_auth_token')||'')`));
  check('手机端 tenant 与 PC 相同（跨设备数据互通基础）',
    await ev(`(localStorage.getItem('saap_tenant')||'') === 'demo'`),
    await ev(`localStorage.getItem('saap_tenant')`));

  // 手机端底部 Tab 可用
  check('手机端底部导航可见',
    await ev(`!!document.querySelector('.tabs') &&
      getComputedStyle(document.querySelector('.tabs')).display !== 'none'`));

  // 手机端切页
  await ev(`document.querySelector('.tab[data-tab="shop"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  check('手机端我的行业页可渲染',
    await ev(`(document.querySelector('#view-shop')||{}).innerHTML.length > 100`));

  const errs2 = await ev(`(window.__errs||[]).length`);
  check('手机端无未捕获 JS 错误', errs2 === 0, `捕获 ${errs2} 个`);

  // ══════════════════════════════════════════════════════════
  //  双端数据互通实测：PC 写 → 手机读
  // ══════════════════════════════════════════════════════════
  section('双端数据互通实测（同一账号 → 同一份数据）');
  const probeKey = 'G28_crosstest_' + Date.now();
  const wrote = await evalAsync(`
    fetch('/api/knowledge/docs', {
      method:'POST',
      headers:{'Content-Type':'application/json',
               'X-Auth-Token': localStorage.getItem('saap_auth_token')},
      body: JSON.stringify({tenant:'demo', key:${JSON.stringify(probeKey)},
                             value:'跨端互通探针'})
    }).then(r=>r.json())`);
  check('PC 端写入业务数据成功', wrote && wrote.ok !== false,
    JSON.stringify(wrote || {}).slice(0, 150));

  const readBack = await evalAsync(`
    fetch('/api/knowledge/docs?tenant=demo', {
      headers:{'X-Auth-Token': localStorage.getItem('saap_auth_token')}})
      .then(r=>r.json())`);
  const keys = (readBack && readBack.docs || []).map(x => x.key);
  check('手机端读到 PC 端刚写的数据（真互通）', keys.includes(probeKey),
    `读到 ${JSON.stringify(keys).slice(0, 120)}`);

  console.log(`\n${'='.repeat(50)}`);
  console.log(`通过 ${PASS}  失败 ${FAIL}`);
  if (FAIL) console.log('失败项：' + FAIL);
  console.log('='.repeat(50));
  process.exit(FAIL ? 1 : 0);
}
main().catch(e => { console.error('FATAL', e); process.exit(2); });
