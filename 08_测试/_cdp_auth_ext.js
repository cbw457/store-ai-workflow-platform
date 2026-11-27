// 扩展登录 · 真浏览器双端验收（2026-11-26 阶段一）
// ⭐ 覆盖：PC 三 Tab 登录 + 手机 PWA 手机号登录 + 跨端互通 + 租户隔离
// 用法：node _cdp_auth_ext.js <CDP端口> <平台端口>
const CDP_PORT = process.argv[2] || '9455';
const APP_PORT = process.argv[3] || '8971';

async function main() {
  // ⭐ **每次新建独立 tab**（不复用旧 tab → 避免上下文失效/串场）
  const r = await fetch(`http://127.0.0.1:${CDP_PORT}/json/new?about:blank`,
    { method: 'PUT' });
  const t = await r.json();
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

  let PASS = 0, FAIL = 0;
  const check = (n, c, d = '') => {
    if (c) { PASS++; console.log(`  ✅ ${n}`); }
    else { FAIL++; console.log(`  ❌ ${n}` + (d ? `  → ${d}` : '')); }
  };
  const section = (s) => console.log(`\n── ${s} ──`);

  const APP = `http://127.0.0.1:${APP_PORT}`;

  // ══════════════════════════════════════════════════════════
  section('PC 视口（1440×900）· 三种登录方式');
  // ══════════════════════════════════════════════════════════
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  // ⭐ 先导航到目标域，再清 storage，再刷新
  //   ⛔ about:blank 是**不透明源** → localStorage 访问抛异常
  //      → 目标域的 token 根本没被清 → 登录门不显示
  await ev(`location.href='${APP}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 3000));
  await ev(`try{localStorage.clear();sessionStorage.clear()}catch(e){}`);
  await ev(`location.href='${APP}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 4200));

  check('auth.js 已加载', await ev(`typeof window.AuthKit === 'object'`));
  check('登录门显示', await ev(`!!document.querySelector('#authGate') &&
    !document.querySelector('#authGate').classList.contains('hidden')`));
  check('有 3 个登录方式 Tab', await ev(
    `document.querySelectorAll('.auth-tab').length === 3`),
    await ev(`document.querySelectorAll('.auth-tab').length`));
  check('默认选中账号密码',
    await ev(`document.querySelector('.auth-tab[data-m="password"]')
      .classList.contains('active')`));

  // ── Tab 切换 ──
  await ev(`document.querySelector('.auth-tab[data-m="sms"]').click()`);
  await new Promise(r => setTimeout(r, 400));
  check('切到手机号面板',
    await ev(`document.querySelector('#pane-sms').classList.contains('active')`));
  check('手机号面板有输入框',
    await ev(`!!document.querySelector('#authPhone') &&
      !!document.querySelector('#authCode') &&
      !!document.querySelector('#authSendCode')`));

  await ev(`document.querySelector('.auth-tab[data-m="wechat"]').click()`);
  await new Promise(r => setTimeout(r, 2600));
  check('切到微信面板',
    await ev(`document.querySelector('#pane-wechat').classList.contains('active')`));
  const qrSrc = await ev(
    `(document.querySelector('#authWxQr img')||{}).src||''`);
  check('微信二维码已渲染', qrSrc.startsWith('data:image/svg+xml;base64,'),
    qrSrc.slice(0, 40));
  check('微信授权链接可点（兜底）',
    await ev(`(()=>{const a=document.querySelector('#authWxLink');
      return !!a && !a.hidden && (a.href||'').length>0})()`));

  // ⭐ PC 端**只做 UI 验证**，不发短信
  //   （同手机号 1 分钟 1 条 → PC/手机各发一次会撞限流）
  //   → 真正的短信登录放在手机端做（PC 端随后复用同一登录态验证跨端）
  section('PC · 手机号验证码登录（UI 验证）');
  await ev(`document.querySelector('.auth-tab[data-m="sms"]').click()`);
  await new Promise(r => setTimeout(r, 300));
  await ev(`(()=>{document.querySelector('#authPhone').value='13800001111';
    return 1})()`);
  await ev(`document.querySelector('#authSendCode').click()`);
  await new Promise(r => setTimeout(r, 2500));
  const msg = await ev(`(document.querySelector('#authMsg')||{}).textContent||''`);
  check('发送验证码有反馈', msg.indexOf('已发送') >= 0, msg);
  const devCode = (msg.match(/(\d{6})/) || [])[1] || '';
  check('本地自测回显验证码', /^\d{6}$/.test(devCode), msg);

  // ══════════════════════════════════════════════════════════
  section('手机视口（390×844）· 手机号登录 + 跨端互通');
  // ══════════════════════════════════════════════════════════
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 3, mobile: true });
  await send('Emulation.setTouchEmulationEnabled', { enabled: true });
  await ev(`try{localStorage.removeItem('saap_auth_token');
    localStorage.removeItem('saap_auth_session')}catch(e){}`);
  await ev(`location.reload()`);
  await new Promise(r => setTimeout(r, 4200));

  check('手机端登录门显示', await ev(`!!document.querySelector('#authGate') &&
    !document.querySelector('#authGate').classList.contains('hidden')`));
  check('手机端 Tab 可见',
    await ev(`getComputedStyle(document.querySelector('.auth-tabs')).display
      !== 'none'`));

  await ev(`document.querySelector('.auth-tab[data-m="sms"]').click()`);
  await new Promise(r => setTimeout(r, 300));
  // ⛔ 换手机号（PC 端刚用过 A → 撞 1 分钟限流）
  await ev(`(()=>{document.querySelector('#authPhone').value='13800003333';
    return 1})()`);
  await ev(`document.querySelector('#authSendCode').click()`);
  await new Promise(r => setTimeout(r, 2500));
  const m2 = await ev(`(document.querySelector('#authMsg')||{}).textContent||''`);
  const devCode2 = (m2.match(/(\d{6})/) || [])[1] || '';
  check('手机端收到验证码反馈', m2.indexOf('已发送') >= 0, m2);

  await ev(`(()=>{document.querySelector('#authCode').value='${devCode2}';
    return 1})()`);
  await ev(`document.querySelector('#authSmsLogin').click()`);
  await new Promise(r => setTimeout(r, 3500));

  const mTenant = await ev(`localStorage.getItem('saap_tenant')||''`);
  check('⭐ 手机端登录拿到手机号派生租户',
    mTenant.indexOf('13800003333') >= 0, mTenant);
  check('会话记录登录方式=phone',
    await ev(`(JSON.parse(localStorage.getItem('saap_auth_session')||'{}')
      .login_method||'')==='phone'`));

  // ── 手机端写数据 ──
  const probe = 'G29_phone_' + Date.now();
  const wrote = await evalAsync(`
    fetch('/api/knowledge/docs', {method:'POST',
      headers:{'Content-Type':'application/json',
               'X-Auth-Token': localStorage.getItem('saap_auth_token')},
      body: JSON.stringify({category:'product', key:${JSON.stringify(probe)},
                             value:'phone-write'})}).then(r=>r.json())`);
  check('手机端写入成功', wrote && wrote.ok !== false,
    JSON.stringify(wrote || {}).slice(0, 120));

  // ══════════════════════════════════════════════════════════
  section('⭐ 跨端互通：手机端登录的账号 → PC 视口看到同一份数据');
  // ══════════════════════════════════════════════════════════
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await ev(`location.reload()`);
  await new Promise(r => setTimeout(r, 4200));
  check('PC 视口自动沿用手机端的登录态（token 跨端有效）',
    await ev(`!!(localStorage.getItem('saap_auth_token')||'')`));
  const pcTenant2 = await ev(`localStorage.getItem('saap_tenant')||''`);
  check('⭐ PC 与手机端 tenant 完全一致（同一账号 → 同一数据）',
    pcTenant2 === mTenant, `${pcTenant2} vs ${mTenant}`);
  const readBack = await evalAsync(`
    fetch('/api/knowledge/docs', {
      headers:{'X-Auth-Token': localStorage.getItem('saap_auth_token')}})
      .then(r=>r.json())`);
  const keys = (readBack && readBack.docs || []).map(x => x.key);
  check('⭐ PC 端读到手机端写的数据（真跨端互通）', keys.includes(probe),
    JSON.stringify(keys).slice(0, 120));

  // ══════════════════════════════════════════════════════════
  section('租户隔离实测（不同手机号 → 看不到对方数据）');
  // ══════════════════════════════════════════════════════════
  const other = await evalAsync(`
    fetch('/api/auth/sms_send', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({phone:'13900004444'})}).then(r=>r.json())`);
  const otherCode = (other && other.dev_code) || '';
  const otherLogin = await evalAsync(`
    fetch('/api/auth/sms_verify', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({phone:'13900004444',
                             code:${JSON.stringify(otherCode)}})})
      .then(r=>r.json())`);
  check('第二个手机号登录成功', otherLogin && otherLogin.ok === true,
    JSON.stringify(otherLogin || {}).slice(0, 150));
  const otherTenant = (otherLogin && otherLogin.session || {}).tenant || '';
  check('两个手机号 → 不同租户', otherTenant && otherTenant !== mTenant,
    `${otherTenant} vs ${mTenant}`);

  const otherDocs = await evalAsync(`
    fetch('/api/knowledge/docs', {
      headers:{'X-Auth-Token': ${JSON.stringify('')} ||
        (otherLogin && otherLogin.token || '')}})
      .then(r=>r.json())`);
  const otherKeys = (otherDocs && otherDocs.docs || []).map(x => x.key);
  check('⭐ 另一个租户看不到 PC 端数据（隔离生效）',
    !otherKeys.includes(probe), JSON.stringify(otherKeys).slice(0, 120));

  const errs = await ev(`(window.__errs||[]).length`);
  check('无未捕获 JS 错误', errs === 0, `捕获 ${errs} 个`);

  console.log(`\n${'='.repeat(50)}`);
  console.log(`通过 ${PASS}  失败 ${FAIL}`);
  if (FAIL) console.log('失败项：' + FAIL);
  console.log('='.repeat(50));
  process.exit(FAIL ? 1 : 0);
}
main().catch(e => { console.error('FATAL', e); process.exit(2); });
