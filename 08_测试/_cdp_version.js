// 版本面板真浏览器验证（2026-11-25 B③）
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

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  await evalJs(`location.href='http://127.0.0.1:8945/'`);
  await new Promise(r => setTimeout(r, 3500));

  console.log('MORE:', await evalJs(`(function(){
    const m=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    m.click(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 700));
  console.log('VER SUBTAB:', await evalJs(`(function(){
    const s=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='version');
    if(!s) return 'NO_SUBTAB:'+[...document.querySelectorAll('.sub-tab')].map(x=>x.dataset.more).join(',');
    s.click(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 2500));

  console.log('PANEL:', await evalJs(`(function(){
    const p=document.querySelector('#more-version');
    const vis=(el)=>el&&el.offsetParent!==null;
    return JSON.stringify({
      active: p?p.classList.contains('active'):false,
      cards: document.querySelectorAll('#more-version .card').length,
      allVisible: [...document.querySelectorAll('#more-version .card')].every(vis),
      policyChip: (document.querySelector('#verPolicyChip')||{}).textContent,
      policyValue: (document.querySelector('#selSyncPolicy')||{}).value,
      unitRows: document.querySelectorAll('#verUnitList .ver-row').length,
      updateRows: document.querySelectorAll('#verUpdateBox .ver-row').length,
      historyRows: document.querySelectorAll('#verHistory .ver-row').length,
      firstUnit: (document.querySelector('#verUnitList .ver-row')||{}).textContent||''
    });
  })()`));

  // 切策略 → notify_download → manual
  console.log('SWITCH POLICY:', await evalJs(`(function(){
    const s=document.querySelector('#selSyncPolicy');
    if(!s) return 'NO_SEL';
    s.value='manual';
    s.dispatchEvent(new Event('change'));
    return 'CHANGED';
  })()`));
  await new Promise(r => setTimeout(r, 2500));
  console.log('AFTER SWITCH:', await evalJs(`(function(){
    return JSON.stringify({
      chip: (document.querySelector('#verPolicyChip')||{}).textContent,
      updateRows: document.querySelectorAll('#verUpdateBox .ver-row').length,
      hasUpdateBtn: document.querySelectorAll('#verUpdateBox [data-upd]').length,
      hasDlBtn: document.querySelectorAll('#verUpdateBox [data-dl]').length
    });
  })()`));

  await evalJs(`document.querySelector('#more-version').scrollIntoView({block:'start'})`);
  await new Promise(r => setTimeout(r, 600));
  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_ver_desktop.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT: _ver_desktop.png');

  // 移动端
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await new Promise(r => setTimeout(r, 1200));
  console.log('MOBILE:', await evalJs(`(function(){
    const de=document.documentElement;
    const wide=[...document.querySelectorAll('#more-version *')].filter(el=>{
      const r=el.getBoundingClientRect();
      return r.width>0 && r.right > de.clientWidth+2;
    }).slice(0,3).map(el=>el.tagName+'.'+(el.className||'').toString().slice(0,20));
    return JSON.stringify({overflow: de.scrollWidth-de.clientWidth, wideEls: wide});
  })()`));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_ver_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT: _ver_mobile.png');

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
