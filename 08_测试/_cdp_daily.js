// UI 实测：填数据 → 跑每日经营 → 看日报
const list = await (await fetch('http://127.0.0.1:9333/json')).json();
const target = list.find(t => t.type === 'page' && !t.url.startsWith('edge://'));
const ws = new WebSocket(target.webSocketDebuggerUrl);
let id = 0; const pending = new Map();
const send = (m, p = {}) => new Promise((res, rej) => {
  const mid = ++id; pending.set(mid, { res, rej });
  ws.send(JSON.stringify({ id: mid, method: m, params: p }));
});
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { res, rej } = pending.get(msg.id); pending.delete(msg.id);
    msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
  }
};
await new Promise(r => ws.onopen = r);
await send('Page.enable');
await send('Runtime.enable');
await send('Page.navigate', { url: 'http://127.0.0.1:8945/?v=' + Date.now() });
await new Promise(r => setTimeout(r, 4000));

await send('Runtime.evaluate', { expression:
  "document.querySelector('.mode-btn[data-mode=daily]').click()" });
await new Promise(r => setTimeout(r, 800));

const now = Date.now() / 1000;
const data = {
  inDailyCustomers: JSON.stringify([
    { name: '张姐', amount: 1200, orders: 6, days_since: 5,
      last_buy_ts: now - 5 * 86400, categories: ['苹果'] },
    { name: '李哥', amount: 300, orders: 1, days_since: 90,
      last_buy_ts: now - 90 * 86400, categories: ['面包'] },
    { name: '王姨', amount: 860, orders: 4, days_since: 25,
      last_buy_ts: now - 25 * 86400, categories: ['苹果'] }]),
  inDailyOrders: JSON.stringify([
    { no: 'A1', product: '红富士苹果', qty: 2, buyer: '张姐',
      amount: 59.8, cost: 40, channel: '微信', paid: true },
    { no: 'A3', product: '牛奶', qty: 3, buyer: '李哥',
      amount: 27, cost: 19, channel: '现金', paid: true },
    { no: 'A4', product: '面包', qty: 2, buyer: '李哥',
      amount: 16, cost: 9, channel: '微信', paid: false }]),
  inDailyStock: JSON.stringify([
    { name: '红富士苹果', qty: 20, safety: 5, locked: 2 },
    { name: '牛奶', qty: 3, safety: 2, locked: 0 }]),
  inDailyComplaints: JSON.stringify([
    { customer: '李哥', text: '苹果不新鲜，有点烂',
      created_at: now - 3600 * 30, state: '待处理' }]),
  inDailyReceivables: JSON.stringify([
    { who: '张姐', amount: 59.8, days: 35, reason: '微信转账' }]),
};
await send('Runtime.evaluate', { expression:
  '(function(){const d=' + JSON.stringify(data) +
  ';for(const [k,v] of Object.entries(d)){const el=document.getElementById(k);' +
  'if(el)el.value=v;}return "filled";})()' });
await new Promise(r => setTimeout(r, 500));

await send('Runtime.evaluate', { expression:
  "document.getElementById('btnRun').click()" });
await new Promise(r => setTimeout(r, 10000));

const r2 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    log: (document.getElementById('runLog')||{}).textContent,
    todoCount: document.querySelectorAll('.todo-item').length,
    metricCount: document.querySelectorAll('.dm').length,
    alertCount: document.querySelectorAll('.alert-line').length,
    custCount: document.querySelectorAll('.cust-row').length,
    scriptCount: document.querySelectorAll('.script-box').length,
    todos: Array.from(document.querySelectorAll('.todo-item')).slice(0,6)
            .map(e => e.innerText.replace(/\\n/g,' | ')),
    dm: Array.from(document.querySelectorAll('.dm')).map(e => e.innerText.replace(/\\n/g,'=')),
    alerts: Array.from(document.querySelectorAll('.alert-line')).map(e => e.innerText),
  })` });
console.log(r2.result.value);
ws.close();
process.exit(0);
