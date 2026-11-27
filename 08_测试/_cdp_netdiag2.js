// CDP Network 域抓请求（不依赖页面内注入）
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const t = list.find(x => x.type === 'page' && x.url.includes('8945'));
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  let id = 0; const p = new Map();
  const reqs = [];
  const send = (m, q = {}) => new Promise((res, rej) => {
    const i = ++id; p.set(i, { res, rej });
    ws.send(JSON.stringify({ id: i, method: m, params: q }));
  });
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.method === 'Network.responseReceived') {
      const r = m.params.response;
      if (r.url.includes('/api/')) {
        reqs.push({ url: r.url.split('?')[0].slice(-46), status: r.status });
      }
    }
    if (m.method === 'Runtime.exceptionThrown') {
      reqs.push({ EX: m.params.exceptionDetails.text,
                  desc: (m.params.exceptionDetails.exception || {}).description
                    ? String(m.params.exceptionDetails.exception.description).slice(0, 200)
                    : '' });
    }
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
    const r = await send('Runtime.evaluate', {
      expression: x, returnByValue: true, awaitPromise: true });
    return r.result && r.result.value;
  };

  await ev(`location.href='http://127.0.0.1:8945/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 5000));
  await ev(`[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop').click()`);
  await new Promise(r => setTimeout(r, 3500));

  console.log('API 请求:');
  reqs.filter(r => r.url).forEach(r =>
    console.log(`  ${r.status}  ${r.url}`));
  const exs = reqs.filter(r => r.EX);
  if (exs.length) {
    console.log('\n异常:');
    exs.forEach(x => console.log('  ', x.EX, x.desc));
  }
  console.log('\npackList 条数:', await ev(
    `document.querySelectorAll('#packList .pack-item').length`));
  console.log('packList HTML:', await ev(
    `((document.querySelector('#packList')||{}).innerHTML||'NONE').slice(0,150)`));

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
