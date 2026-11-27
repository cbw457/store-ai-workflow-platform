// 批量下载 GitHub raw 文件（走 CDP —— api.github.com 直连不通）
// 用法：node _cdp_fetch_files.js <JSON清单文件> <输出目录>
// 清单格式：[{"repo":"owner/name","path":"a/b.json","out":"a_b.json"}, ...]
const fs = require('fs');
const path = require('path');

const listFile = process.argv[2];
const outDir = process.argv[3];
const CDP = process.env.CDP_PORT || '9455';

async function cdpEval(url, expr, waitMs = 4000) {
  const lst = await (await fetch(`http://127.0.0.1:${CDP}/json`)).json();
  let t = lst.filter(x => x.type === 'page' && /^https?:/.test(x.url || '')).pop();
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
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  const v = r.result && r.result.value;
  try { await fetch(`http://127.0.0.1:${CDP}/json/close/${t.id}`); } catch (e) { }
  return v;
}

async function main() {
  const items = JSON.parse(fs.readFileSync(listFile, 'utf8'));
  fs.mkdirSync(outDir, { recursive: true });
  const results = [];
  for (const it of items) {
    const url = `https://raw.githubusercontent.com/${it.repo}/${it.branch || 'main'}/${it.path}`;
    const expr = `document.body.innerText`;
    try {
      const txt = await cdpEval(url, expr, it.wait || 3500);
      const ok = typeof txt === 'string' && txt.length > 40 &&
        txt.indexOf('<!DOCTYPE') < 0 && txt.indexOf('404: Not Found') < 0;
      if (ok) {
        fs.writeFileSync(path.join(outDir, it.out), txt, 'utf8');
        results.push({ out: it.out, ok: true, size: txt.length });
        console.log(`  ✅ ${it.out}  ${txt.length} bytes`);
      } else {
        results.push({ out: it.out, ok: false, size: (txt || '').length });
        console.log(`  ❌ ${it.out}  ${(txt || '').slice(0, 60).replace(/\n/g, ' ')}`);
      }
    } catch (e) {
      results.push({ out: it.out, ok: false, err: e.message });
      console.log(`  ❌ ${it.out}  ${e.message}`);
    }
  }
  fs.writeFileSync(path.join(outDir, '_manifest.json'),
    JSON.stringify(results, null, 2), 'utf8');
  const okN = results.filter(r => r.ok).length;
  console.log(`\n完成：${okN}/${results.length}`);
  process.exit(0);
}
main().catch(e => { console.error('FATAL', e.message); process.exit(2); });
