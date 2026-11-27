// 批量 raw 抓取（复用单 tab · 逐个导航 · 不关 tab）
// 用法：node _cdp_batch.js <输出JSON文件> <URL1> [URL2 ...]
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

  const results = [];
  for (const url of urls) {
    let ok = false, size = 0, body = '';
    try {
      await send('Page.navigate', { url });
      // 轮询等内容就绪（最多 12 秒）
      for (let i = 0; i < 12; i++) {
        await new Promise(r => setTimeout(r, 1000));
        try {
          const r = await send('Runtime.evaluate', {
            expression: `(()=>{const t=document.body?document.body.innerText:'';
              if(!t||t.indexOf('404: Not Found')>=0) return '';
              return t})()`,
            returnByValue: true });
          const v = r.result && r.result.value;
          if (typeof v === 'string' && v.length > 30) {
            body = v; size = v.length; ok = true; break;
          }
        } catch (e) { /* 页面还在导航 */ }
      }
    } catch (e) { body = 'ERR ' + e.message; }
    results.push({ url, ok, size, body });
    console.log(`  ${ok ? '✅' : '❌'} ${String(size).padStart(7)} ${url.split('/').pop().slice(0, 55)}`);
  }
  fs.writeFileSync(outFile, JSON.stringify(results), 'utf8');
  console.log(`\n完成 ${results.filter(r => r.ok).length}/${results.length} → ${outFile}`);
  process.exit(0);
}
main().catch(e => { console.error('FATAL', e.message); process.exit(2); });
