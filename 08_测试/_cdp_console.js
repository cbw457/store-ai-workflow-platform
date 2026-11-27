// 抓页面 console 错误 + 执行表达式
const URL_ = process.argv[2];
const EXPR = process.argv[3] || '1';
const OUT = process.argv[4] || 'C:/Users/cbw/Desktop/社群AI智能体平台/08_测试/_ui_shots/console.txt';
const PORT = process.argv[5] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = list.find(t => t.type === 'page' && !t.url.startsWith('edge://'));
  if (!target) { console.error('no target'); process.exit(1); }

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  const logs = [];

  const send = (method, params = {}) => new Promise((res, rej) => {
    const mid = ++id;
    pending.set(mid, { res, rej });
    ws.send(JSON.stringify({ id: mid, method, params }));
  });

  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.method === 'Runtime.consoleAPICalled') {
      logs.push(`[${msg.params.type}] ` +
        msg.params.args.map(a => a.value ?? a.description ?? '').join(' '));
    }
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails;
      logs.push(`[EXCEPTION] ${d.text} ${d.exception?.description || ''}`);
    }
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
    }
  };

  await new Promise(r => ws.onopen = r);
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Log.enable');
  await send('Page.navigate', { url: URL_ });
  await new Promise(r => setTimeout(r, 5000));

  const r = await send('Runtime.evaluate', {
    expression: EXPR, returnByValue: true, awaitPromise: true,
  });
  const val = (r && r.result && r.result.value) || '';
  const fs = require('fs');
  fs.writeFileSync(OUT, '=== CONSOLE ===\n' + logs.join('\n') +
                   '\n\n=== EVAL ===\n' + String(val), 'utf8');
  console.log('CONSOLE (' + logs.length + '):');
  console.log(logs.slice(0, 25).join('\n'));
  console.log('\nEVAL:', String(val).slice(0, 1200));
  ws.close();
  process.exit(0);
}
main().catch(e => { console.error('ERR', e.message); process.exit(1); });
