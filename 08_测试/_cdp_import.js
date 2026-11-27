// UI 实测：一键导入（接龙 → 订单 → 用它跑经营）
const list = await (await fetch('http://127.0.0.1:9333/json')).json();
const t = list.find(x => x.type === 'page' && !x.url.startsWith('edge://'));
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id = 0; const pend = new Map();
const send = (m, p = {}) => new Promise((res, rej) => {
  const i = ++id; pend.set(i, { res, rej });
  ws.send(JSON.stringify({ id: i, method: m, params: p }));
});
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (m.id && pend.has(m.id)) {
    const { res, rej } = pend.get(m.id); pend.delete(m.id);
    m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
  }
};
await new Promise(r => ws.onopen = r);
await send('Page.enable'); await send('Runtime.enable');
await send('Page.navigate', { url: 'http://127.0.0.1:8945/?v=' + Date.now() });
await new Promise(r => setTimeout(r, 4000));

// 切到 daily 模式
await send('Runtime.evaluate', { expression:
  "document.querySelector('.mode-btn[data-mode=daily]').click()" });
await new Promise(r => setTimeout(r, 700));

const txt = "接龙\n张三 苹果2箱 牛奶1箱\n李四 苹果1箱\n王五 香蕉3斤\n王小明 苹果3箱 牛奶2箱";
await send('Runtime.evaluate', { expression:
  "document.getElementById('inGroupText').value = " + JSON.stringify(txt) });
await send('Runtime.evaluate', { expression:
  "document.getElementById('btnParseGroup').click()" });
await new Promise(r => setTimeout(r, 7000));

const r1 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    impTabs: document.querySelectorAll('.imp-tab').length,
    ok: (document.querySelector('.imp-ok')||{}).textContent,
    rows: document.querySelectorAll('.imp-table tbody tr').length,
    sum: (document.querySelector('.imp-sum')||{}).textContent,
    warn: (document.querySelector('.imp-warn')||{}).textContent,
    hasUseBtn: !!document.getElementById('btnUseOrders')
  })` });
console.log("STEP1:", r1.result.value);

// 点「用这些订单跑今天的经营」
if (JSON.parse(r1.result.value).hasUseBtn) {
  await send('Runtime.evaluate', { expression:
    "document.getElementById('btnUseOrders').click()" });
  await new Promise(r => setTimeout(r, 8000));
  const r2 = await send('Runtime.evaluate', { returnByValue: true, expression: `
    JSON.stringify({
      log: (document.getElementById('runLog')||{}).textContent,
      todos: Array.from(document.querySelectorAll('.todo-item')).map(e => e.innerText.replace(/\\n/g,' | ')),
      metrics: Array.from(document.querySelectorAll('.dm')).map(e => e.innerText.replace(/\\n/g,'=')),
      alerts: Array.from(document.querySelectorAll('.alert-line')).map(e => e.innerText)
    })` });
  console.log("STEP2:", r2.result.value);
}
ws.close(); process.exit(0);
