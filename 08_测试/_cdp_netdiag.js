// 前端网络诊断
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const t = list.find(x => x.type === 'page' && x.url.includes('8945'));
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
  await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });

  const ev = async (x) => {
    const r = await send('Runtime.evaluate', {
      expression: x, returnByValue: true, awaitPromise: true });
    return r.result && r.result.value;
  };

  await ev(`window.__net=[]; window.__errs=[];
    window.addEventListener('error',e=>window.__errs.push('ERR:'+String(e.message)));
    window.addEventListener('unhandledrejection',e=>window.__errs.push('REJ:'+String(e.reason)));
    const _f=window.fetch;
    window.fetch=async function(...a){
      try{ const r=await _f.apply(this,a);
        window.__net.push(String(a[0]).split('?')[0].slice(-42)+' → '+r.status);
        return r;
      }catch(e){ window.__net.push(String(a[0]).slice(-42)+' → EX:'+e.message); throw e; }
    };`);

  await ev(`location.href='http://127.0.0.1:8945/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 4500));

  await ev(`[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='shop').click()`);
  await new Promise(r => setTimeout(r, 3500));

  console.log('网络调用:', await ev(`JSON.stringify(window.__net)`));
  console.log('JS 错误:', await ev(`JSON.stringify(window.__errs)`));
  console.log('packList 内容:', await ev(
    `((document.querySelector('#packList')||{}).innerHTML||'NONE').slice(0,220)`));
  console.log('TAB_LOADERS.shop:', await ev(
    `String((window.TAB_LOADERS||{}).shop)`));
  console.log('loadPackMarket 存在:', await ev(
    `typeof loadPackMarket`));

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
