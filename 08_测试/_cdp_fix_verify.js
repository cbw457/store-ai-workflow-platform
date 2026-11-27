// #001 / #002 专项验证（2026-11-26）
// #001 版本单元标题不重复
// #002 详情页跳转不清空主导航 Tab 高亮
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
  const waitFor = async (sel, ms = 12000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) {
      if (await ev(`!!document.querySelector(${JSON.stringify(sel)})`)) return true;
      await new Promise(r => setTimeout(r, 300));
    }
    return false;
  };

  await ev(`location.href='http://127.0.0.1:8945/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 4200));

  let PASS = 0, FAIL = 0;
  const check = (name, cond, detail = '') => {
    if (cond) { PASS++; console.log(`  ✅ ${name}`); }
    else { FAIL++; console.log(`  ❌ ${name}` + (detail ? `  → ${detail}` : '')); }
  };

  // ══════════ #001 版本单元标题不重复 ══════════
  console.log('【#001 版本单元标题】');
  await ev(`[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more').click()`);
  await new Promise(r => setTimeout(r, 1200));
  await ev(`[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='version').click()`);
  await waitFor('#verUnitList .ver-row');

  const rows = await ev(`JSON.stringify(
    [...document.querySelectorAll('#verUnitList .ver-row')].map(r => ({
      kind: (r.querySelector('.ver-kind')||{}).textContent,
      title: (r.querySelector('.ver-title')||{}).textContent || '',
      num: (r.querySelector('.ver-num')||{}).textContent
    })))`);
  const arr = JSON.parse(rows || '[]');
  check('#001 渲染出版本单元', arr.length === 14, String(arr.length));
  const dup = arr.filter(x => x.kind && x.title && x.kind.trim() === x.title.trim());
  check('#001 无「类型=标题」重复行', dup.length === 0, JSON.stringify(dup));
  const core = arr.find(x => x.kind && x.kind.indexOf('平台核心') >= 0);
  check('#001 平台核心只有一行标签', !!core && core.title === '',
    JSON.stringify(core));
  check('#001 行业包行有中文名',
    arr.filter(x => x.kind && x.kind.indexOf('行业包') >= 0)
       .every(x => x.title && x.title.length > 0),
    JSON.stringify(arr.filter(x => x.title && x.kind.indexOf('行业包') >= 0).slice(0, 2)));
  check('#001 视觉无重复文本',
    await ev(`(function(){
       const r=[...document.querySelectorAll('#verUnitList .ver-row')]
         .map(x=>x.textContent.replace(/\\s+/g,' ').trim());
       return r.every(t=>{
         const parts=t.split(' ');
         return parts.length<2 || parts[0]!==parts[1];
       });
     })()`),
    '存在「X X」形式的行');

  // ══════════ #002 详情页不清空主导航高亮 ══════════
  console.log('\n【#002 详情页跳转】');
  await ev(`[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop').click()`);
  await waitFor('#packList .pack-item');
  await new Promise(r => setTimeout(r, 900));

  const beforeTabs = await ev(`JSON.stringify(
    [...document.querySelectorAll('.tab')].map(t=>({
      tab:t.dataset.tab, active:t.classList.contains('active'),
      border:getComputedStyle(t).borderBottomColor,
      weight:getComputedStyle(t).fontWeight
    })))`);
  const bArr = JSON.parse(beforeTabs || '[]');
  const shopBefore = bArr.find(x => x.tab === 'shop');
  check('#002 进入前「我的行业」tab 高亮', shopBefore && shopBefore.active === true,
    JSON.stringify(shopBefore));

  await ev(`(function(){ const b=document.querySelector('[data-pdetail]');
                   b.onclick(); return 'fired'; })()`);
  await waitFor('#pdCaps .pd-cap');
  await new Promise(r => setTimeout(r, 800));

  const afterTabs = await ev(`JSON.stringify(
    [...document.querySelectorAll('.tab')].map(t=>({
      tab:t.dataset.tab, active:t.classList.contains('active'),
      border:getComputedStyle(t).borderBottomColor
    })))`);
  const aArr = JSON.parse(afterTabs || '[]');
  const shopAfter = aArr.find(x => x.tab === 'shop');
  check('#002 进详情后「我的行业」tab **仍高亮**',
    shopAfter && shopAfter.active === true, JSON.stringify(shopAfter));
  check('#002 进详情后主导航下划线颜色未变',
    shopAfter && shopBefore && shopAfter.border === shopBefore.border,
    `${shopBefore && shopBefore.border} → ${shopAfter && shopAfter.border}`);
  const activeCount = aArr.filter(x => x.active).length;
  check('#002 主导航有且只有 1 个高亮',
    activeCount === 1, `实际 ${activeCount}`);
  check('#002 详情页已激活',
    await ev(`document.querySelector('#view-packdetail').classList.contains('active')`));

  // 返回
  await ev(`(function(){ const b=document.querySelector('[data-goto="shop"]');
                   b.onclick(); return 'fired'; })()`);
  await new Promise(r => setTimeout(r, 1200));
  const backTabs = await ev(`JSON.stringify(
    [...document.querySelectorAll('.tab')].map(t=>({
      tab:t.dataset.tab, active:t.classList.contains('active')})))`);
  const backArr = JSON.parse(backTabs || '[]');
  check('#002 返回后「我的行业」tab 仍高亮',
    backArr.find(x => x.tab === 'shop')?.active === true,
    JSON.stringify(backArr.find(x => x.tab === 'shop')));
  check('#002 返回后回到集市',
    await ev(`document.querySelector('#view-shop').classList.contains('active')`));

  console.log(`\n通过 ${PASS}  失败 ${FAIL}`);
  ws.close(); process.exit(FAIL ? 1 : 0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
