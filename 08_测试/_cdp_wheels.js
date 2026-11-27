// 阶段三 · 真浏览器验收（42 套轮子入库后）
// ⭐ 覆盖：商家端可见轮子 / 管理后台面板 / 筛选 / 预览 / 上下架 / 溯源标签
// 用法：node _cdp_wheels.js <CDP端口> <中控端口> <商家端端口>
const CDP_PORT = process.argv[2] || '9455';
const MC_PORT = process.argv[3] || '8987';
const APP_PORT = process.argv[4] || '8995';

async function main() {
  // ⭐ **每次新建独立 tab**（不复用旧 tab → 避免上下文失效/串场）
  const r = await fetch(`http://127.0.0.1:${CDP_PORT}/json/new?about:blank`,
    { method: 'PUT' });
  const t = await r.json();
  console.log(`（tab: ${t.url}）`);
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

  const ev = async x => {
    const r = await send('Runtime.evaluate', { expression: x, returnByValue: true });
    return r.result && r.result.value;
  };
  const evalAsync = async x => {
    const r = await send('Runtime.evaluate', {
      expression: x, returnByValue: true, awaitPromise: true });
    return r.result && r.result.value;
  };

  let PASS = 0, FAIL = 0;
  const check = (n, c, d = '') => {
    if (c) { PASS++; console.log(`  ✅ ${n}`); }
    else { FAIL++; console.log(`  ❌ ${n}` + (d ? `  → ${d}` : '')); }
  };
  const section = s => console.log(`\n── ${s} ──`);

  const MC = `http://127.0.0.1:${MC_PORT}`;
  const APP = `http://127.0.0.1:${APP_PORT}`;

  // ══════════════════════════════════════════════════════════
  section('商家端 · 轮子市场（只读）');
  // ══════════════════════════════════════════════════════════
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false });
  await ev(`location.href='${APP}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 3500));

  const mdata = await evalAsync(`fetch('/api/workflows').then(r=>r.json())`);
  const wl = (mdata && mdata.workflows) || [];
  check('商家端能读轮子清单', mdata && mdata.ok === true);
  check('⭐ 42+ 个轮子已上架可见', wl.length >= 42, String(wl.length));

  // 场景分布
  const sceneCount = {};
  wl.forEach(w => { sceneCount[w.scene] = (sceneCount[w.scene] || 0) + 1; });
  check('6 类场景都有轮子', Object.keys(sceneCount).length === 6,
    JSON.stringify(sceneCount));

  // 行业挂载
  const inds = new Set();
  wl.forEach(w => (w.industries || []).forEach(i => inds.add(i)));
  check('⭐ 行业包挂载齐全（美业/餐饮/零售/通用）',
    inds.has('beauty') && inds.has('catering') && inds.has('retail')
    && inds.has('all'), [...inds].join(','));

  // 溯源标签两种都有
  const provLabels = new Set(wl.map(w => w.prov_label || ''));
  const hasComm = [...provLabels].some(x => x.includes('community_import'));
  const hasPreset = [...provLabels].some(x => x.includes('preset_template'));
  check('⭐ 溯源标签两类齐全（社区导入 + 模板预制）',
    hasComm && hasPreset, [...provLabels].slice(0, 3).join(' | '));

  // 商家端看不到草稿
  check('⛔ 商家清单不含草稿态字段',
    wl.every(w => !('status' in w && w.status !== 'listed')),
    '');
  check('⛔ 商家清单不含节点链细节',
    wl.every(w => !('nodes' in w) && !('edges' in w)));
  check('⛔ 商家清单不含守卫结论',
    wl.every(w => !('validation' in w)));

  // 逐个详情（已上架才能预览）
  const one = wl.find(w => w.id && w.id.startsWith('mkt_')) || wl[0];
  const det = await evalAsync(
    `fetch('/api/workflows/preview?id=${encodeURIComponent(one.id)}').then(r=>r.json())`);

  check('轮子详情可读', det && det.ok === true, JSON.stringify(det || {}).slice(0, 120));
  check('详情含必填入参清单',
    det && Array.isArray(det.required_slots) && det.required_slots.length >= 1,
    JSON.stringify((det || {}).required_slots));
  check('详情含缺参引导话术',
    det && typeof det.missing_slots_prompt === 'string'
    && det.missing_slots_prompt.length > 0);

  // 未上架的看不到（用一个不存在的 id 试探）
  const notFound = await evalAsync(
    `fetch('/api/workflows/preview?id=__not_exist__').then(r=>r.json())`);
  check('⛔ 不存在的轮子返回明确错误',
    notFound && notFound.ok === false, JSON.stringify(notFound));

  // ══════════════════════════════════════════════════════════
  section('商家端 · 无写接口（隔离）');
  // ══════════════════════════════════════════════════════════
  check('⛔ 无保存接口',
    await evalAsync(`fetch('/api/workflows/save',{method:'POST',
      headers:{'Content-Type':'application/json'},body:'{}'})
      .then(r=>r.status)`) === 404);
  check('⛔ 无上下架接口',
    await evalAsync(`fetch('/api/workflows/status',{method:'POST',
      headers:{'Content-Type':'application/json'},body:'{}'})
      .then(r=>r.status)`) === 404);
  check('⛔ 无导入接口',
    await evalAsync(`fetch('/api/workflows/import',{method:'POST',
      headers:{'Content-Type':'application/json'},body:'{}'})
      .then(r=>r.status)`) === 404);

  // ══════════════════════════════════════════════════════════
  section('管理后台 · 轮子市场面板');
  // ══════════════════════════════════════════════════════════
  // ⭐ 先导航到 MC 域，再清 storage，再刷新
  //   ⛔ about:blank 是**不透明源** → localStorage 访问抛异常
  await ev(`location.href='${MC}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 2500));
  await ev(`try{localStorage.clear();sessionStorage.clear()}catch(e){}`);
  await ev(`location.href='${MC}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 3500));
  await ev(`(()=>{document.querySelector('#mcKey').value='wf_test_platform_key_2026';
    document.querySelector('#btnMcLogin').click();return 1})()`);
  await new Promise(r => setTimeout(r, 2500));
  await ev(`document.querySelector('.mc-nav[data-v="wheels"]').click()`);
  await new Promise(r => setTimeout(r, 3000));

  const rowN = await ev(`document.querySelectorAll('#wfList tr').length`);
  check('⭐ 管理后台列出全部轮子', rowN >= 42, String(rowN));

  // 筛选：按场景
  await ev(`(()=>{const s=document.querySelector('#wfFilterScene');
    s.value='document';return 1})()`);
  await ev(`document.querySelector('#btnWfSearch').click()`);
  await new Promise(r => setTimeout(r, 2000));
  const docRows = await ev(`document.querySelectorAll('#wfList tr').length`);
  check('按场景筛选生效', docRows > 0 && docRows < rowN,
    `${docRows} / ${rowN}`);

  // 筛选：按溯源（用行业筛通用）
  await ev(`(()=>{const s=document.querySelector('#wfFilterScene');
    s.value='';return 1})()`);
  await ev(`document.querySelector('#btnWfSearch').click()`);
  await new Promise(r => setTimeout(r, 2000));

  // 预览（看溯源标签）
  await ev(`document.querySelector('#wfList [data-wfact="preview"]').click()`);
  await new Promise(r => setTimeout(r, 2000));
  const prevTxt = await ev(
    `((document.getElementById('wfPreview')||{}).innerText||'')`);
  check('预览含溯源来源', prevTxt.indexOf('溯源来源') >= 0,
    prevTxt.slice(0, 100));
  check('预览含模板链接', prevTxt.indexOf('模板链接') >= 0);

  // 测试运行
  await ev(`document.querySelector('#wfList [data-wfact="test"]').click()`);
  await new Promise(r => setTimeout(r, 2000));
  check('测试运行可用',
    await ev(`!document.getElementById('wfTestResult').hidden`));

  // 下线一条 → 商家端应立刻看不到
  const target = await ev(
    `(()=>{const b=document.querySelector('#wfList [data-wfact="toggle"]');
      return b?b.dataset.id:''})()`);
  const beforeCount = (await (await fetch(`${APP}/api/workflows`)).json())
    .workflows.length;
  await ev(`document.querySelector('#wfList [data-wfact="toggle"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  const afterCount = (await (await fetch(`${APP}/api/workflows`)).json())
    .workflows.length;
  check('⭐ 下线后商家端立即少一个', afterCount === beforeCount - 1,
    `${beforeCount} → ${afterCount}`);

  // 重新上架
  await ev(`document.querySelector('#wfList [data-wfact="toggle"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  const backCount = (await (await fetch(`${APP}/api/workflows`)).json())
    .workflows.length;
  check('重新上架后商家端恢复', backCount === beforeCount,
    `${afterCount} → ${backCount}`);

  // ══════════════════════════════════════════════════════════
  section('管理后台 · 编排画布守卫拦截');
  // ══════════════════════════════════════════════════════════
  await ev(`document.querySelector('.mc-nav[data-v="wfcanvas"]').click()`);
  await new Promise(r => setTimeout(r, 2000));
  await ev(`(()=>{
    const c = WF.canvas;
    c.nodes.push({id:'bad1',type:'llm',label:'缺提示词'});   // 无 prompt
    c.edges.push({from:'bad1',to:'bad1'});
    return 1})()`);
  await ev(`(()=>{document.querySelector('#wfCMetaName').value='守卫拦截测试';
    document.querySelector('#wfCMetaId').value='guard_probe_wf';
    document.querySelector('#wfCMetaProvSource').value='测试';
    return 1})()`);
  await ev(`document.querySelector('#btnWfCanvasSave').click()`);
  await new Promise(r => setTimeout(r, 2500));
  const gTxt = await ev(
    `((document.querySelector('#mcToast')||{}).textContent||'') + '|' +
     ((document.getElementById('wfValidation')||{}).innerText||'')`);
  check('⭐ 不合规工作流被守卫拦下', gTxt.indexOf('守卫') >= 0
    || gTxt.indexOf('E0') >= 0, gTxt.slice(0, 200));


  // ⭐⭐⭐ **清理测试创建的资产**（2026-11-26 修正）
  //   ⛔ 测试创建的轮子留在库里 → 污染真实库 → 商家端清单多出垃圾轮子
  try {
    const lst = await (await fetch(`${MC}/api/mc/wf/list`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-MC-Key': KEY },
      body: JSON.stringify({ limit: 500 })
    })).json();
    const junk = (lst.assets || []).filter(a =>
      /^cdp_/.test(a.id) || /^guard_probe_/.test(a.id));
    for (const a of junk) {
      await fetch(`${MC}/api/mc/wf/delete`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-MC-Key': KEY },
        body: JSON.stringify({ id: a.id })
      });
    }
    if (junk.length) console.log(`  🧹 已清理测试资产 ${junk.length} 个`);
  } catch (e) { /* 中控不可用则跳过 */ }

  console.log(`\n${'='.repeat(52)}`);
  console.log(`通过 ${PASS}  失败 ${FAIL}`);
  if (FAIL) console.log('失败项：' + FAIL);
  console.log('='.repeat(52));
  process.exit(FAIL ? 1 : 0);
}
main().catch(e => { console.error('FATAL', e); process.exit(2); });
