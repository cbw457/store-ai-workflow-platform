// 阶段五 · 分支求值端到端验收（真浏览器）
// ⭐ 覆盖：命中分支 / 未命中跳过 / 边界兜底 / 溯源日志 / 存量零影响
// 用法：node _cdp_branch.js <CDP端口> <商家端端口>
const CDP_PORT = process.argv[2] || '9455';
const APP_PORT = process.argv[3] || '9019';
const APP = `http://127.0.0.1:${APP_PORT}`;

let PASS = 0, FAIL = 0;
const check = (n, c, d = '') => {
  if (c) { PASS++; console.log(`  ✅ ${n}`); }
  else { FAIL++; console.log(`  ❌ ${n}` + (d ? `  → ${d}` : '')); }
};
const section = (s) => console.log(`\n── ${s} ──`);

async function main() {
  const r0 = await fetch(`http://127.0.0.1:${CDP_PORT}/json/new?about:blank`,
    { method: 'PUT' });
  const t = await r0.json();
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let id = 0; const pend = new Map();
  const send = (m, q = {}) => new Promise((res, rej) => {
    const i = ++id; pend.set(i, { res, rej });
    ws.send(JSON.stringify({ id: i, method: m, params: q }));
  });
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) {
      const { res, rej } = pend.get(m.id); pend.delete(m.id);
      m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
    }
  };
  await new Promise(r => { ws.onopen = r; });
  await send('Runtime.enable'); await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false });

  const ev = async (x) => {
    const r = await send('Runtime.evaluate',
      { expression: x, returnByValue: true, awaitPromise: true });
    return r.result && r.result.value;
  };

  // ── 登录（真实登录接口）──
  await ev(`location.href='${APP}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 3000));
  await ev(`try{localStorage.clear();sessionStorage.clear()}catch(e){}`);
  await ev(`location.href='${APP}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 3500));
  const login = await ev(`
    (async () => {
      const r = await fetch('/api/auth/login', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({username:'demo', password:'demo1234'})});
      const d = await r.json();
      if (d && d.token) {
        localStorage.setItem('saap_auth_token', d.token);
        if (d.session) localStorage.setItem('saap_auth_session', JSON.stringify(d.session));
        if (d.user) localStorage.setItem('saap_auth_user', JSON.stringify(d.user));
        if (d.tenant) localStorage.setItem('saap_tenant', d.tenant);
      }
      return JSON.stringify({ok: d && d.ok, hasToken: !!(d && d.token)});
    })()`);
  check('商家端登录成功', JSON.parse(login || '{}').ok === true, login);

  // ══════════════════════════════════════════════════════════
  section('分支求值 · 端到端（真浏览器）');
  // ══════════════════════════════════════════════════════════
  // 用平台内的测试轮子（真实条件分支）
  const ask = async (text) => {
    const raw = await ev(`
      (async () => {
        try {
          const body = {text: ${JSON.stringify(text)}, tenant: 'demo',
                        session_id: 'be_' + Date.now() + '_' +
                          Math.random().toString(36).slice(2, 7)};
          const r = await fetch('/api/chat', {
            method:'POST',
            headers:{'Content-Type':'application/json',
                     'X-Auth-Token': localStorage.getItem('saap_auth_token')},
            body: JSON.stringify(body)});
          const txt = await r.text();
          let d = {};
          try { d = JSON.parse(txt); } catch (e) {
            return JSON.stringify({_err: 'not json', _code: r.status,
                                  _raw: txt.slice(0, 300)});
          }
          return JSON.stringify({
            status: d.status || '', reply: (d.reply||'').slice(0, 400),
            route: d.route || {}, prov: d.provenance || {},
            _http: r.status});
        } catch (e) {
          return JSON.stringify({_err: String(e)});
        }
      })()`);
    return JSON.parse(raw || '{}');
  };

  // ══════════════════════════════════════════════════════════
  section('任务1 · 预制轮子真实分档（差评回复按评分）');
  // ══════════════════════════════════════════════════════════
  // ⭐ 预制轮子 cs_bad_review_reply 的分支条件已改成 {{rating}} 形式
  const rv5 = await ask('差评回复怎么写？差评内容：等位太久，服务态度还行，评分：1，问题类型：等位');
  check('差评回复轮子被命中', !!(rv5.route && rv5.route.wheel_id),
    JSON.stringify(rv5.route || {}).slice(0, 160));
  const rvBD = (rv5.prov && rv5.prov.branch_decisions) || [];
  check('⭐ 差评回复带分支决策', rvBD.length > 0,
    JSON.stringify(rv5.prov && rv5.prov.branch_decisions || null).slice(0, 200));
  if (rvBD.length > 0) {
    check('⭐ 评分1 → 命中「重度」分支', rvBD[0].selected_name === '重度',
      String(rvBD[0].selected_name));
    check('⭐ 轻度/中度分支被跳过',
      (rvBD[0].skipped_nodes || []).length >= 2,
      JSON.stringify(rvBD[0].skipped_nodes));
    check('⭐ 跳过的含 l2/l3（轻度/中度）',
      (rvBD[0].skipped_nodes || []).indexOf('l2') >= 0 &&
      (rvBD[0].skipped_nodes || []).indexOf('l3') >= 0,
      JSON.stringify(rvBD[0].skipped_nodes));
  }

  // ══════════════════════════════════════════════════════════
  section('任务1 · 预制轮子真实分档（上新/清仓）');
  // ══════════════════════════════════════════════════════════
  const sc5 = await ask('换季上新文案，动作类型：上新，商品范围：风衣，折扣/优惠：8折');
  check('换季文案轮子被命中', !!(sc5.route && sc5.route.wheel_id),
    JSON.stringify(sc5.route || {}).slice(0, 160));
  const scBD = (sc5.prov && sc5.prov.branch_decisions) || [];
  check('⭐ 换季文案带分支决策', scBD.length > 0,
    JSON.stringify(sc5.prov && sc5.prov.branch_decisions || null).slice(0, 200));
  if (scBD.length > 0) {
    check('⭐ 动作=上新 → 命中「上新」分支', scBD[0].selected_name === '上新',
      String(scBD[0].selected_name));
  }

  // ══════════════════════════════════════════════════════════
  section('分支求值 · 端到端（真浏览器）');
  // ══════════════════════════════════════════════════════════
  // ① 命中分支（走预置的分支测试轮子）
  const hit = await ask('客群等级分支测试，客群等级：高');
  check('命中分支：请求有响应', !!hit.status, JSON.stringify(hit).slice(0, 120));
  const hitBD = (hit.prov && hit.prov.branch_decisions) || [];
  check('⭐ 响应带分支决策（溯源）', hitBD.length > 0,
    JSON.stringify(hit.prov && hit.prov.branch_decisions || null).slice(0, 200));
  if (hitBD.length > 0) {
    const bd = hitBD[0];
    check('⭐ 命中了预定义分支', bd.selected_name === 'VIP路',
      String(bd.selected_name));
    check('⭐ 未命中分支节点被跳过', (bd.skipped_nodes || []).length > 0,
      JSON.stringify(bd.skipped_nodes));
    check('⭐ 跳过的正是未命中那条链',
      (bd.skipped_nodes || []).indexOf('L2') >= 0,
      JSON.stringify(bd.skipped_nodes));
  }

  // ② 未命中 → 走另一条分支
  const miss = await ask('客群等级分支测试，客群等级：低');
  check('未命中分支：请求有响应', !!miss.status);
  const missBD = (miss.prov && miss.prov.branch_decisions) || [];
  check('⭐ 换一条分支命中', missBD.length > 0 &&
    missBD[0].selected_name === '普通路',
    JSON.stringify(missBD || null).slice(0, 200));
  if (missBD.length > 0) {
    check('⭐ 这次跳过的是另一条链',
      (missBD[0].skipped_nodes || []).indexOf('L1') >= 0,
      JSON.stringify(missBD[0].skipped_nodes));
  }

  // ③ 无分支轮子 → 不带 branch_decisions
  const plain = await ask('写条朋友圈文案，产品名称：口红，卖点是自然不拔干，发布时间19:30');
  check('⭐ 无分支轮子 → 无分支决策字段',
    !(plain.prov && plain.prov.branch_decisions &&
      (plain.prov.branch_decisions || []).length > 0),
    JSON.stringify(plain.prov && plain.prov.branch_decisions || null).slice(0, 120));

  // ══════════════════════════════════════════════════════════
  section('分支决策 · 日志六要素');
  // ══════════════════════════════════════════════════════════
  const withBD = [hit, miss].find(x => (x.prov && x.prov.branch_decisions || []).length > 0);
  if (withBD) {
    const bd = withBD.prov.branch_decisions[0];
    check('日志①原始表达式文本', Array.isArray(bd.expressions) &&
      bd.expressions.length > 0, JSON.stringify(bd.expressions).slice(0, 100));
    check('日志②变量实时快照', !!bd.snapshots &&
      typeof bd.snapshots === 'object', JSON.stringify(bd.snapshots).slice(0, 100));
    check('日志③布尔判断结果', Array.isArray(bd.results));
    check('日志④命中分支名', 'selected_name' in bd, String(bd.selected_name));
    check('日志⑤跳过节点清单', Array.isArray(bd.skipped_nodes));
    check('日志⑥失败原因', 'reason' in bd, String(bd.reason));
  } else {
    check('（本轮未命中动态分支轮子）', true);
  }

  // ══════════════════════════════════════════════════════════
  section('⛔ 商家侧仍无编排能力');
  // ══════════════════════════════════════════════════════════
  check('⛔ 无轮子保存接口', await ev(`
    (async () => {
      const r = await fetch('/api/workflows/save', {method:'POST'});
      return r.status === 404;
    })()`));
  check('⛔ 无轮子状态接口', await ev(`
    (async () => {
      const r = await fetch('/api/workflows/status', {method:'POST'});
      return r.status === 404;
    })()`));
  check('⛔ 商家前端无编排画布入口', await ev(
    `!document.querySelector('#wfCanvas, .wf-canvas, [data-wf-canvas]')`));
  check('无未捕获 JS 错误', await ev(`(window.__errs||[]).length === 0`));

  console.log(`\n${'='.repeat(52)}`);
  console.log(`通过 ${PASS}  失败 ${FAIL}`);
  console.log('='.repeat(52));
  process.exit(FAIL ? 1 : 0);
}

main().catch(e => { console.error('FATAL', e); process.exit(1); });
