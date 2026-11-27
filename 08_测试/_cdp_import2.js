// UI 实测 v2：加价目表 → 解析接龙（金额要对）→ 跑经营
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

await send('Runtime.evaluate', { expression:
  "document.querySelector('.mode-btn[data-mode=daily]').click()" });
await new Promise(r => setTimeout(r, 700));

// 打开价目表并加两个商品
await send('Runtime.evaluate', { expression:
  "document.getElementById('priceListBox').open = true" });
await new Promise(r => setTimeout(r, 300));
const addProduct = async (name, price, unit) => {
  await send('Runtime.evaluate', { expression:
    `document.getElementById('inPlName').value=${JSON.stringify(name)};
     document.getElementById('inPlPrice').value=${JSON.stringify(String(price))};
     document.getElementById('inPlUnit').value=${JSON.stringify(unit)};
     document.getElementById('btnAddProduct').click();` });
  await new Promise(r => setTimeout(r, 700));
};
await addProduct('红富士苹果', 29.9, '箱');
await addProduct('牛奶', 9, '箱');

const r0 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    plRows: document.querySelectorAll('.pl-row').length,
    saved: (document.getElementById('priceListSaved')||{}).textContent
  })` });
console.log("PRICE:", r0.result.value);

const txt = "接龙\n张三 苹果2箱 牛奶1箱\n李四 苹果1箱\n王五 香蕉3斤\n王小明 苹果3箱 牛奶2箱";
await send('Runtime.evaluate', { expression:
  "document.getElementById('inGroupText').value = " + JSON.stringify(txt) });
await send('Runtime.evaluate', { expression:
  "document.getElementById('btnParseGroup').click()" });
await new Promise(r => setTimeout(r, 7000));

const r1 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    ok: (document.querySelector('.imp-ok')||{}).textContent,
    rows: Array.from(document.querySelectorAll('.imp-table tbody tr')).map(e=>e.innerText.replace(/\\t/g,' | ')),
    sum: (document.querySelector('.imp-sum')||{}).textContent
  })` });
console.log("STEP1:", r1.result.value);

await send('Runtime.evaluate', { expression:
  "document.getElementById('btnUseOrders').click()" });
await new Promise(r => setTimeout(r, 8000));
const r2 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    log: (document.getElementById('runLog')||{}).textContent,
    metrics: Array.from(document.querySelectorAll('.dm')).map(e => e.innerText.replace(/\\n/g,'=')),
    todos: Array.from(document.querySelectorAll('.todo-item')).map(e => e.innerText.replace(/\\n/g,' | '))
  })` });
console.log("STEP2:", r2.result.value);
ws.close(); process.exit(0);
