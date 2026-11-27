// 主题 CSS 优先级诊断
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = list.find(t => t.type === 'page' && t.url.includes('8945'))
             || list.find(t => t.type === 'page');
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
  await send('Page.enable'); await send('Runtime.enable');
  await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  // 强制刷新（禁缓存）
  await evalJs(`location.href='http://127.0.0.1:8945/?t=' + Date.now()`);
  await new Promise(r => setTimeout(r, 4000));

  console.log('SHEETS:', await evalJs(`(function(){
    return JSON.stringify([...document.styleSheets].map(s=>({
      href:(s.href||'').split('/').pop(),
      rules: (function(){try{return s.cssRules.length}catch(e){return -1}})()
    })));
  })()`));

  console.log('BEAUTY RULE FOUND:', await evalJs(`(function(){
    for(const s of document.styleSheets){
      let rules; try{rules=s.cssRules}catch(e){continue}
      for(const r of rules){
        if(r.selectorText && r.selectorText.indexOf('data-theme')>=0){
          return JSON.stringify({sheet:(s.href||'').split('/').pop(),
            sel:r.selectorText, hasAccent:r.style.getPropertyValue('--accent')});
        }
      }
    }
    return 'NOT_FOUND';
  })()`));

  console.log('APPLY:', await evalJs(`(function(){
    document.documentElement.setAttribute('data-theme','beauty');
    const cs=getComputedStyle(document.documentElement);
    return JSON.stringify({
      attr:document.documentElement.getAttribute('data-theme'),
      accent:cs.getPropertyValue('--accent').trim(),
      bg:cs.getPropertyValue('--bg').trim()
    });
  })()`));

  await new Promise(r => setTimeout(r, 500));
  console.log('AFTER TICK:', await evalJs(`(function(){
    const cs=getComputedStyle(document.documentElement);
    return JSON.stringify({
      accent:cs.getPropertyValue('--accent').trim(),
      bg:cs.getPropertyValue('--bg').trim(),
      topbarBg:getComputedStyle(document.querySelector('.topbar')).backgroundColor
    });
  })()`));

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
