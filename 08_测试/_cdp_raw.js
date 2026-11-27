// 批量 raw 抓取器（复用单 tab，页面内 fetch → 快且稳）
// 用法：node _cdp_raw.js <输出JSON文件> <URL1> [URL2 ...]
// 输出：[{url, ok, status, size, body}]  body 可能是 base64（大文件）
const fs = require('fs');
const CDP = process.env.CDP_PORT || '9455';
const outFile = process.argv[2];
const urls = process.argv.slice(3);

async function main() {
  const lst = await (await fetch(`http://127.0.0.1:${CDP}/json`)).json();
  let t = lst.filter(x => x.type === 'page').pop();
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
  // 先导航到一个可发跨域请求的页面（同源 fetch raw.githubusercontent 会 CORS 失败）
  // → 用 https://api.github.com 作为页面源（同源）
  await send('Page.navigate', { url: 'https://api.github.com/' });
  await new Promise(r => setTimeout(r, 2500));

  const results = [];
  for (const url of urls) {
    const expr = `
      (async () => {
        try {
          const r = await fetch(${JSON.stringify(url)}, {credentials:'omit'});
          const txt = await r.text();
          return JSON.stringify({url:${JSON.stringify(url)}, ok:r.ok,
            status:r.status, size:txt.length, body:txt});
        } catch(e) {
          return JSON.stringify({url:${JSON.stringify(url)}, ok:false,
            status:0, size:0, body:String(e)});
        }
      })()`;
    try {
      const r = await send('Runtime.evaluate', {
        expression: expr, returnByValue: true, awaitPromise: true });
      const v = r.result && r.result.value;
      if (v) {
        const o = JSON.parse(v);
        results.push(o);
        console.log(`  ${o.ok ? '✅' : '❌'} ${o.status} ${String(o.size).padStart(7)} ${url.split('/').pop().slice(0, 60)}`);
      } else {
        results.push({ url, ok: false, status: 0, size: 0, body: 'no value' });
        console.log(`  ❌ no value ${url}`);
      }
    } catch (e) {
      results.push({ url, ok: false, status: 0, size: 0, body: e.message });
      console.log(`  ❌ ${e.message} ${url}`);
    }
  }
  fs.writeFileSync(outFile, JSON.stringify(results), 'utf8');
  const okN = results.filter(r => r.ok).length;
  console.log(`\n完成 ${okN}/${results.length} → ${outFile}`);
  process.exit(0);
}
main().catch(e => { console.error('FATAL', e.message); process.exit(2); });
