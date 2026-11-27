// 测：首页导出按钮 → 文件落桌面
const list = await (await fetch('http://127.0.0.1:9555/json')).json();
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
    exportCard: !!document.querySelector('.export-card'),
    exportBtn: !!document.getElementById('btnExportUsage'),
    visible: document.querySelector('.export-card') ? 
             getComputedStyle(document.querySelector('.export-card')).display : 'none'
  })` });
console.log("BEFORE:", r1.result.value);

await send('Runtime.evaluate', { expression:
  "document.getElementById('btnExportUsage').click()" });
await new Promise(r => setTimeout(r, 4000));

const r2 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    saved: (document.getElementById('exportSaved')||{}).textContent?.trim().slice(0,120),
    btnText: document.getElementById('btnExportUsage').textContent,
    toast: (document.getElementById('toast')||{}).textContent
  })` });
console.log("AFTER:", r2.result.value);
console.log("ERRORS:", JSON.stringify(errs));
ws.close(); process.exit(0);
