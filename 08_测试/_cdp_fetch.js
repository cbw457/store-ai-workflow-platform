// 用原生 WebSocket 发 CDP 命令，抓取渲染后的正文
const TAB = process.argv[2];
const URL_ = process.argv[3];
const OUT = process.argv[4];
const EXPR = process.argv[5] || 'document.body.innerText';

async function main() {
  const list = await (await fetch('http://127.0.0.1:9333/json')).json();
  const target = list.find(t => t.id === TAB) || list.find(t => t.type === 'page' && t.url.includes('pollinations'));
  if (!target) { console.error('no target'); process.exit(1); }
  console.error('target:', target.url);

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();

  const send = (method, params = {}) => new Promise((res, rej) => {
    const mid = ++id;
    pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method, params }));
  });

  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
    }
  };

  await new Promise(r => ws.onopen = r);
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.navigate', { url: URL_ });
  await new Promise(r => setTimeout(r, 6000));

  const r = await send('Runtime.evaluate', {
    expression: EXPR, returnByValue: true, awaitPromise: true,
  });
  const val = (r && r.result && r.result.value) || '';
  require('fs').writeFileSync(OUT, val, 'utf8');
  console.log('LEN', val.length);
  console.log(val.slice(0, 3500));
  ws.close();
  process.exit(0);
}
main().catch(e => { console.error('ERR', e.message); process.exit(1); });
