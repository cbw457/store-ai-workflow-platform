// CDP 取页工具：node _cdp_get.js <url> [waitMs] [evalExpr]
// 用于调研阶段：抓 Flowise / Dify 等站点的公开信息与导出格式
const url = process.argv[2];
const waitMs = parseInt(process.argv[3] || '6000', 10);
const expr = process.argv[4] || 'document.documentElement.outerHTML';

const CDP = process.env.CDP_PORT || '9455';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${CDP}/json`)).json();
  let t = list.filter(x => x.type === 'page' && x.url && x.url !== 'about:blank').pop();
  if (!t) {
    const r = await fetch(`http://127.0.0.1:${CDP}/json/new?about:blank`, { method: 'PUT' });
    t = await r.json();
  }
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
  await send('Page.navigate', { url });
  await new Promise(r => setTimeout(r, waitMs));
  const r = await send('Runtime.evaluate', {
    expression: expr, returnByValue: true, awaitPromise: true });
  const v = r.result && r.result.value;
  console.log(typeof v === 'string' ? v : JSON.stringify(v, null, 2));
  await fetch(`http://127.0.0.1:${CDP}/json/close/${t.id}`);
  process.exit(0);
}
main().catch(e => { console.error('ERR', e.message); process.exit(1); });
