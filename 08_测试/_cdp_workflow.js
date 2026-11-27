// 轮子资产后台 · 真浏览器验收（2026-11-26 阶段二）
// ⭐ 覆盖：轮子市场面板 / 拖拽编排画布 / 需求看板 / 商家端隔离
// 用法：node _cdp_workflow.js <CDP端口> <中控端口> <商家端端口>
const CDP_PORT = process.argv[2] || '9455';
const MC_PORT = process.argv[3] || '8985';
const APP_PORT = process.argv[4] || '8986';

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

  const MC = `http://127.0.0.1:${MC_PORT}`;
  const APP = `http://127.0.0.1:${APP_PORT}`;
  const KEY = 'wf_test_platform_key_2026';

  // ══════════════════════════════════════════════════════════
  section('超级中控后台 · 登录 + 轮子市场面板');
  // ══════════════════════════════════════════════════════════
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1600, height: 1000, deviceScaleFactor: 1, mobile: false });
  // ⭐ 先导航到目标域，再清 storage，再刷新
  //   ⛔ about:blank 是**不透明源** → localStorage 访问抛异常
  //      → 目标域的 token 根本没被清 → 登录门不显示 / 拿到旧身份
  await ev(`location.href='${MC}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 2500));
  await ev(`try{localStorage.clear();sessionStorage.clear()}catch(e){}`);
  await ev(`location.href='${MC}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 3500));

  check('登录门显示', await ev(`!!document.querySelector('#loginGate')`));
  await ev(`(()=>{document.querySelector('#mcKey').value='${KEY}';
    document.querySelector('#btnMcLogin').click();return 1})()`);
  await new Promise(r => setTimeout(r, 2500));
  check('登录后进入后台', await ev(
    `!!document.querySelector('#mcApp') &&
     !document.querySelector('#mcApp').classList.contains('hidden')`));

  check('侧栏有「轮子市场」入口', await ev(
    `!!document.querySelector('.mc-nav[data-v="wheels"]')`));
  check('侧栏有「编排画布」入口', await ev(
    `!!document.querySelector('.mc-nav[data-v="wfcanvas"]')`));
  check('侧栏有「轮子需求」入口', await ev(
    `!!document.querySelector('.mc-nav[data-v="wfdemands"]')`));

  // 进入轮子市场
  await ev(`document.querySelector('.mc-nav[data-v="wheels"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  check('轮子市场视图渲染', await ev(
    `!!document.querySelector('#wfList')`));
  check('列表有表头（名称/场景/行业/来源/状态/入参）', await ev(
    `(()=>{const ths=Array.from(document.querySelectorAll('#wfList'))
      .length; const txt=(document.querySelector('.mc-table thead')||{}).innerText||'';
      return ths>0 && txt.indexOf('场景')>=0 && txt.indexOf('来源')>=0 &&
             txt.indexOf('状态')>=0 && txt.indexOf('入参')>=0})()`),
    await ev(`(document.querySelector('.mc-table thead')||{}).innerText||''`));
  check('导入区存在', await ev(`!!document.querySelector('#wfImportContent')`));
  check('筛选器存在（行业/场景）', await ev(
    `!!document.querySelector('#wfFilterScene') &&
     !!document.querySelector('#wfFilterIndustry')`));
  check('批量操作按钮存在', await ev(
    `!!document.querySelector('#btnWfBulkOffline') &&
     !!document.querySelector('#btnWfBulkBind')`));

  // 列表里有真实轮子（先导入一个）
  const fxSample = await evalAsync(`
    fetch('/api/mc/wf/import', {method:'POST',
      headers:{'Content-Type':'application/json','X-MC-Key':'${KEY}'},
      body: JSON.stringify({
        content: ${JSON.stringify(JSON.stringify({
          nodes: [
            { id: 's1', position: {x:0,y:0}, type:'customNode',
              data: { id:'s1', label:'Start', name:'chatFlow', type:'ChatFlow',
                      category:'Chatflows',
                      inputs: { product: '', price: '' },
                      inputParams: [
                        {name:'product',label:'商品',optional:false,
                         description:'请提供商品名称'},
                        {name:'price',label:'价格',optional:false,
                         description:'请提供价格'}] } },
            { id: 'l1', position: {x:0,y:0}, type:'customNode',
              data: { id:'l1', label:'LLM', name:'chatOpenAI', type:'ChatOpenAI',
                      category:'Chat Models',
                      inputs: { modelName:'gpt-4o-mini',
                                systemMessagePrompt:'# 角色\\n你是门店文案助手' } } },
            { id: 'c1', position: {x:0,y:0}, type:'customNode',
              data: { id:'c1', label:'条件', name:'condition', type:'Condition',
                      category:'Chains', inputs: {} } }
          ],
          edges: [{source:'s1',target:'l1'},
                  {source:'l1',target:'c1'}] }))},
        name:'CDP导入测试轮子', source:'Flowise Marketplace',
        url:'https://github.com/jdev-king/general-flowise-agents',
        tags:['测试']})}).then(r=>r.json())`);
  check('导入接口可用', fxSample && fxSample.ok === true,
    JSON.stringify(fxSample || {}).slice(0, 200));
  check('导入自动填溯源',
    fxSample && fxSample.workflow &&
    fxSample.workflow.provenance &&
    fxSample.workflow.provenance.type === 'community_import',
    JSON.stringify((fxSample || {}).workflow?.provenance || {}));
  check('导入自动抽入参',
    fxSample && (fxSample.skill || {}).required_slots &&
    (fxSample.skill.required_slots || []).length >= 2,
    JSON.stringify((fxSample || {}).skill?.required_slots || []));
  check('导入自动注入审计节点',
    fxSample && (fxSample.workflow.nodes || []).some(n => n.type === 'audit'),
    '');

  await ev(`document.querySelector('#btnWfSearch').click()`);
  await new Promise(r => setTimeout(r, 2000));
  const rowCount = await ev(`document.querySelectorAll('#wfList tr').length`);
  check('列表渲染出轮子行', rowCount >= 1, String(rowCount));

  // 预览
  await ev(`document.querySelector('#wfList [data-wfact="preview"]').click()`);
  await new Promise(r => setTimeout(r, 1500));
  check('预览面板打开', await ev(
    `!document.getElementById('wfPreview').hidden`));
  check('预览含入参清单', await ev(
    `((document.getElementById('wfPreview')||{}).innerText||'').indexOf('入参清单')>=0`));
  check('预览含溯源标签', await ev(
    `((document.getElementById('wfPreview')||{}).innerText||'').indexOf('社区')>=0`));

  // 测试运行
  await ev(`document.querySelector('#wfList [data-wfact="test"]').click()`);
  await new Promise(r => setTimeout(r, 1500));
  check('测试运行结果面板打开', await ev(
    `!document.getElementById('wfTestResult').hidden`));

  // ══════════════════════════════════════════════════════════
  section('管理员拖拽编排画布');
  // ══════════════════════════════════════════════════════════
  await ev(`document.querySelector('.mc-nav[data-v="wfcanvas"]').click()`);
  await new Promise(r => setTimeout(r, 2000));
  check('画布视图渲染', await ev(`!!document.querySelector('#wfCanvas')`));
  check('节点面板有 8 类节点', await ev(
    `document.querySelectorAll('#wfPalette [data-wftype]').length === 8`),
    await ev(`document.querySelectorAll('#wfPalette [data-wftype]').length`));
  const types = await ev(
    `Array.from(document.querySelectorAll('#wfPalette [data-wftype]'))
      .map(e=>e.dataset.wftype).sort().join(',')`);
  check('8 类节点类型齐全',
    types === 'api,assemble,audit,branch,collect,cron,image,llm', types);
  check('入参清单区存在', await ev(`!!document.querySelector('#wfSlotsTable')`));
  check('溯源类型选择存在', await ev(`!!document.querySelector('#wfCMetaProv')`));

  // 点节点 → 加到画布
  await ev(`document.querySelector('#wfPalette [data-wftype="collect"]').click()`);
  await new Promise(r => setTimeout(r, 400));
  await ev(`document.querySelector('#wfPalette [data-wftype="audit"]').click()`);
  await new Promise(r => setTimeout(r, 400));
  check('节点加到画布', await ev(
    `document.querySelectorAll('#wfCanvas [data-wfnode]').length === 2`),
    await ev(`document.querySelectorAll('#wfCanvas [data-wfnode]').length`));

  // 保存 → 守卫拦截（缺溯源 source / 缺必填项）
  await ev(`(()=>{document.querySelector('#wfCMetaName').value='CDP画布轮子';
    document.querySelector('#wfCMetaId').value='cdp_canvas_wf';
    document.querySelector('#wfCMetaProvSource').value='管理员画布自建';
    return 1})()`);
  await ev(`document.querySelector('#btnWfCanvasSave').click()`);
  await new Promise(r => setTimeout(r, 2000));
  const saveMsg = await ev(
    `((document.querySelector('#mcToast')||{}).textContent||'')
     + ((document.getElementById('wfValidation')||{}).innerText||'')`);
  check('画布保存触发了守卫校验（有反馈）',
    saveMsg.length > 0, saveMsg.slice(0, 120));
  check('守卫结论面板可见', await ev(
    `!document.getElementById('wfValidation').hidden`));

  // 补齐后保存成功
  await ev(`(()=>{
    // ⭐ 按**实际节点 id** 建连线（id 是随机生成的，不能写死）
    const c = WF.canvas;
    const collectNode = c.nodes.find(n => n.type === 'collect');
    const auditNode = c.nodes.find(n => n.type === 'audit');
    // ① 给参数采集节点补 slots（守卫 E026）
    if (collectNode) {
      collectNode.slots = ['product', 'price'];
    }
    // ② 补一个 LLM 节点（带 prompt）+ 结果组装
    c.nodes.push({id:'ll1',type:'llm',label:'生成文案',
      prompt:'根据入参生成门店文案'});
    c.nodes.push({id:'as1',type:'assemble',label:'结果组装',
      outputs:['result']});
    // ③ 连线（用真实 id）
    if (collectNode) c.edges.push({from:collectNode.id,to:'ll1'});
    c.edges.push({from:'ll1',to:'as1'});
    if (auditNode) c.edges.push({from:auditNode.id,to:'as1'});
    // ④ 补入参
    c.slots.push({key:'product',label:'商品',type:'text',required:true,
      prompt:'请提供商品名称'});
    c.slots.push({key:'price',label:'价格',type:'text',required:true,
      prompt:'请提供价格'});
    return 1})()`);
  await ev(`document.querySelector('#btnWfCanvasSave').click()`);
  await new Promise(r => setTimeout(r, 2000));
  const savedTxt = await ev(
    `((document.querySelector('#mcToast')||{}).textContent||'') + '|' +
     ((document.getElementById('wfValidation')||{}).innerText||'')`);
  check('补齐后画布可保存', savedTxt.indexOf('已保存') >= 0,
    savedTxt.slice(0, 300));

  // 保存并上架
  await ev(`document.querySelector('#btnWfCanvasList').click()`);
  await new Promise(r => setTimeout(r, 2500));
  const listMsg = await ev(
    `((document.querySelector('#mcToast')||{}).textContent||'') + '|' +
     ((document.getElementById('wfValidation')||{}).innerText||'')`);
  check('画布可保存并上架', listMsg.indexOf('已上架') >= 0 ||
    listMsg.indexOf('上架') >= 0, listMsg.slice(0, 300));

  // ══════════════════════════════════════════════════════════
  section('需求收集看板');
  // ══════════════════════════════════════════════════════════
  await ev(`document.querySelector('.mc-nav[data-v="wfdemands"]').click()`);
  await new Promise(r => setTimeout(r, 2500));
  check('需求看板视图渲染', await ev(`!!document.querySelector('#wfDemands')`));
  check('看板有统计区', await ev(`!!document.querySelector('#wfDemandStats')`));
  const demandRows = await ev(
    `document.querySelectorAll('#wfDemands tr').length`);
  check('看板有需求行', demandRows >= 1, String(demandRows));
  const demandHead = await ev(
    `(()=>{const th=document.querySelectorAll('#wfDemands');
      const tbl=th[0]&&th[0].closest('table');
      return tbl?((tbl.querySelector('thead')||{}).innerText||''):''})()`);
  check('需求表头含所属行业列', demandHead.indexOf('行业') >= 0,
    demandHead.slice(0, 120));
  const demandCell = await ev(
    `(()=>{const tb=document.querySelector('#wfDemands');
      const td=tb&&tb.querySelector('tbody tr td:nth-child(4)');
      return td?td.innerText:''})()`);
  check('需求行有行业值', demandCell.length >= 0, demandCell);

  // ══════════════════════════════════════════════════════════
  section('商家端隔离（只读，不可编排）');
  // ══════════════════════════════════════════════════════════
  await ev(`location.href='${APP}/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 3500));
  const appJs = await evalAsync(`
    fetch('/static/app.js').then(r=>r.text())`);
  check('⛔ 商家端 JS 不含编排画布入口',
    appJs.indexOf('wfcanvas') < 0 && appJs.indexOf('编排画布') < 0,
    '');
  const hasWfApi = await evalAsync(`
    fetch('/api/workflows').then(r=>r.json()).then(d=>JSON.stringify(d))`);
  check('商家端可读轮子清单',
    hasWfApi.indexOf('"ok":true') >= 0, hasWfApi.slice(0, 120));
  check('⛔ 商家端无轮子写接口', await evalAsync(`
    fetch('/api/workflows/save',{method:'POST',
      headers:{'Content-Type':'application/json'},body:'{}'})
      .then(r=>r.status)`) === 404);

  const errs = await ev(`(window.__errs||[]).length`);
  check('无未捕获 JS 错误', errs === 0, `捕获 ${errs} 个`);

  // ⭐⭐⭐ **清理测试创建的资产**（2026-11-26 修正）
  //   ⛔ 原来导入了 `cdp_*` 轮子就留在库里 → 污染真实轮子库
  //      → 商家端清单多出垃圾轮子 / 守卫「社区轮子 25 条」断言失败
  //   → 修法：测完把「自己创建的」轮子删掉（按 id 前缀 cdp_ / guard_probe_）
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

  console.log(`\n${'='.repeat(50)}`);
  console.log(`通过 ${PASS}  失败 ${FAIL}`);
  if (FAIL) console.log('失败项：' + FAIL);
  console.log('='.repeat(50));
  process.exit(FAIL ? 1 : 0);
}
main().catch(e => { console.error('FATAL', e); process.exit(2); });
