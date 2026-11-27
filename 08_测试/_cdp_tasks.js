// 做事清单真浏览器验证（2026-11-25）
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  let target = list.find(t => t.type === 'page' && t.url.includes('8945'))
             || list.find(t => t.type === 'page');
  if (!target) { console.error('NO_TARGET'); process.exit(1); }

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

  await evalJs(`location.href='http://127.0.0.1:8945/?t=' + Date.now()`);
  await new Promise(r => setTimeout(r, 3600));

  // 切到「今天要做」tab（= 做事清单）
  console.log('TAB:', await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='today');
    if(!t) return 'NO_TAB'; t.click(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 2600));

  console.log('LIST:', await evalJs(`(function(){
    const tabs=document.querySelectorAll('#taskTabs .task-tab');
    const items=document.querySelectorAll('#taskList .task-item');
    return JSON.stringify({
      tabs: [...tabs].map(t=>t.textContent.replace(/\\s+/g,' ').trim()),
      items: items.length,
      title: (document.querySelector('#taskGroupTitle')||{}).textContent,
      count: (document.querySelector('#taskGroupCount')||{}).textContent,
      placeholder: !!document.querySelector('#taskList .placeholder'),
      emptyMsg: (document.querySelector('#taskList .placeholder')||{}).textContent||''
    });
  })()`));

  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_tasks.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT tasks');

  // 切分组
  for (const g of ['pending', 'running', 'done', 'error']) {
    console.log('GROUP', g, '→', await evalJs(`(function(){
      const b=document.querySelector('[data-tg="${g}"]');
      if(!b) return 'NO_BTN'; b.click();
      const items=document.querySelectorAll('#taskList .task-item');
      const ph=document.querySelector('#taskList .placeholder');
      return JSON.stringify({
        title: (document.querySelector('#taskGroupTitle')||{}).textContent,
        count: (document.querySelector('#taskGroupCount')||{}).textContent,
        items: items.length,
        placeholder: ph?(ph.textContent||'').slice(0,40):null
      });
    })()`));
    await new Promise(r => setTimeout(r, 700));
  }

  // 点任务详情
  await evalJs(`(function(){
    const t=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='today');
    t.click();
  })()`);
  await new Promise(r => setTimeout(r, 1600));
  console.log('DETAIL:', await evalJs(`(function(){
    const b=document.querySelector('[data-tg="done"]') ||
              document.querySelector('[data-tg="error"]');
    if(b) b.click();
    return 'switched';
  })()`));
  await new Promise(r => setTimeout(r, 900));
  console.log('OPEN:', await evalJs(`(function(){
    const it=document.querySelector('#taskList .task-item');
    if(!it) return 'NO_ITEM'; it.click(); return 'clicked';
  })()`));
  await new Promise(r => setTimeout(r, 2000));

  console.log('MODAL:', await evalJs(`(function(){
    const m=document.querySelector('.task-modal');
    if(!m) return JSON.stringify({open:false});
    const box=m.querySelector('.task-modal-box');
    const r=box?box.getBoundingClientRect():null;
    return JSON.stringify({
      open:true,
      title:(m.querySelector('.task-modal-head strong')||{}).textContent,
      hasSteps: m.querySelectorAll('.task-step').length,
      hasReply: !!m.querySelector('.task-reply'),
      hasProv: !!m.querySelector('.task-prov'),
      inViewport: r? (r.top>=0 && r.right<=window.innerWidth+2):false,
      w: r?Math.round(r.width):0
    });
  })()`));

  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_taskdetail.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT detail');

  // 移动端
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await new Promise(r => setTimeout(r, 1200));
  console.log('MOBILE:', await evalJs(`(function(){
    const de=document.documentElement;
    const wide=[...document.querySelectorAll('#taskTabs *, #taskList *')]
      .filter(el=>{const r=el.getBoundingClientRect();
        return r.width>0 && r.right>de.clientWidth+2;})
      .slice(0,3).map(el=>el.tagName+'.'+(el.className||'').toString().slice(0,18));
    const small=[...document.querySelectorAll('#taskTabs .task-tab')]
      .filter(el=>el.offsetParent!==null)
      .map(el=>Math.round(el.getBoundingClientRect().height)).filter(h=>h<28);
    return JSON.stringify({overflow:de.scrollWidth-de.clientWidth,
                          wideEls:wide, tooSmall:small});
  })()`));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_tasks_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT mobile');

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
