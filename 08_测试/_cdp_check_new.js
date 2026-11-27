// 检查新界面（全新浏览器实例，端口 9444）
const list = await (await fetch('http://127.0.0.1:9444/json')).json();
const t = list.find(x => x.type === 'page' && !x.url.startsWith('edge://'));
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id = 0; const pend = new Map();
const errs = [];
const send = (m, p = {}) => new Promise((res, rej) => {
  const i = ++id; pend.set(i, { res, rej });
  ws.send(JSON.stringify({ id: i, method: m, params: p }));
});
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (m.method === 'Runtime.exceptionThrown') {
    errs.push(m.params.exceptionDetails.exception?.description
      || m.params.exceptionDetails.text);
  }
  if (m.id && pend.has(m.id)) {
    const { res, rej } = pend.get(m.id); pend.delete(m.id);
    m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
  }
};
await new Promise(r => ws.onopen = r);
await send('Page.enable'); await send('Runtime.enable');
await send('Page.navigate', { url: 'http://127.0.0.1:8945/' });
await new Promise(r => setTimeout(r, 5000));

const r1 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    homeActive: document.querySelector('#view-home').classList.contains('active'),
    heroBtns: document.querySelectorAll('.big-btn').length,
    statsLen: (document.querySelector('#homeStats')||{}).innerHTML?.length,
    plan: (document.querySelector('#chipPlan')||{}).textContent,
    quota: (document.querySelector('#chipQuota')||{}).textContent,
    brandSub: (document.querySelector('#brandSub')||{}).textContent,
    mainTabs: document.querySelectorAll('.tab').length,
    subTabs: document.querySelectorAll('.sub-tab').length,
    kbBtn: !!document.getElementById('btnKbSave'),
    pluginList: !!document.getElementById('pluginList')
  })` });
console.log("STATE:", r1.result.value);
console.log("ERRORS:", JSON.stringify(errs));

// 逐个主标签点点看
for (const tab of ['work', 'today', 'my', 'shop', 'more']) {
  await send('Runtime.evaluate', { expression:
    "document.querySelector('.tab[data-tab=" + tab + "]').click()" });
  await new Promise(r => setTimeout(r, 900));
}
const r2 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({activeTab: (document.querySelector('.tab.active')||{}).dataset?.tab})` });
console.log("AFTER TABS:", r2.result.value);
console.log("ERRORS2:", JSON.stringify(errs));

// 子标签
for (const st of ['billing', 'agents', 'caps', 'kb', 'runs', 'gates', 'plugins', 'settings']) {
  await send('Runtime.evaluate', { expression:
    "document.querySelector('.sub-tab[data-more=" + st + "]').click()" });
  await new Promise(r => setTimeout(r, 700));
}
console.log("ERRORS3:", JSON.stringify(errs));
ws.close(); process.exit(0);
