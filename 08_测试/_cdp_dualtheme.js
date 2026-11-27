// 双主题真浏览器验收（2026-11-25）
// 验收标准：切换前后页面布局像素级不变 + 双端适配 + 无样式错乱
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = list.find(t => t.type === 'page' && t.url.includes('8945'))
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

  // 采样布局（关键元素的坐标）
  const SAMPLE = `(function(){
    const sels=['.topbar','.tabs','.wrap','.card','.logo','.brand h1'];
    const out={};
    sels.forEach(s=>{
      const el=document.querySelector(s);
      if(el){const r=el.getBoundingClientRect();
        out[s]=[Math.round(r.x),Math.round(r.y),
                Math.round(r.width),Math.round(r.height)];}
    });
    const cs=getComputedStyle(document.documentElement);
    out._vars={accent:cs.getPropertyValue('--accent').trim(),
               radius:cs.getPropertyValue('--radius').trim(),
               card:cs.getPropertyValue('--card').trim(),
               shadow:cs.getPropertyValue('--shadow-card').trim(),
               dur:cs.getPropertyValue('--dur').trim()};
    return JSON.stringify(out);
  })()`;

  await evalJs(`localStorage.setItem('saap_theme','default');
    location.href='http://127.0.0.1:8945/?t=' + Date.now()`);
  await new Promise(r => setTimeout(r, 3800));

  console.log('THEME A (default):', await evalJs(
    `document.documentElement.getAttribute('data-theme')`));
  const a = JSON.parse(await evalJs(SAMPLE));
  console.log('  vars:', JSON.stringify(a._vars));
  console.log('  layout:', JSON.stringify({topbar:a['.topbar'],
    tabs:a['.tabs'], logo:a['.logo']}));

  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_themeA_desktop.png'),
                   Buffer.from(shot.data, 'base64'));

  // 切到 industry
  await evalJs(`document.documentElement.setAttribute('data-theme','industry')`);
  await new Promise(r => setTimeout(r, 900));

  console.log('THEME B (industry):', await evalJs(
    `document.documentElement.getAttribute('data-theme')`));
  const b = JSON.parse(await evalJs(SAMPLE));
  console.log('  vars:', JSON.stringify(b._vars));
  console.log('  layout:', JSON.stringify({topbar:b['.topbar'],
    tabs:b['.tabs'], logo:b['.logo']}));

  // ⭐ 布局像素级对比
  let same = true; const diffs = [];
  ['.topbar', '.tabs', '.wrap', '.card', '.logo', '.brand h1'].forEach(k => {
    if (JSON.stringify(a[k]) !== JSON.stringify(b[k])) {
      same = false;
      diffs.push(`${k}: ${JSON.stringify(a[k])} → ${JSON.stringify(b[k])}`);
    }
  });
  console.log('⭐ LAYOUT IDENTICAL:', same, diffs.join(' | '));
  console.log('⭐ 视觉确实变了:',
    JSON.stringify(a._vars) !== JSON.stringify(b._vars));

  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_themeB_desktop.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT desktop B');

  // 移动端 390×844
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await new Promise(r => setTimeout(r, 1000));

  const mA = JSON.parse(await evalJs(SAMPLE));
  await evalJs(`document.documentElement.setAttribute('data-theme','default')`);
  await new Promise(r => setTimeout(r, 700));
  const mA2 = JSON.parse(await evalJs(SAMPLE));
  await evalJs(`document.documentElement.setAttribute('data-theme','industry')`);
  await new Promise(r => setTimeout(r, 700));
  const mB = JSON.parse(await evalJs(SAMPLE));

  let msame = true; const mdiffs = [];
  ['.topbar', '.tabs', '.wrap', '.card'].forEach(k => {
    if (JSON.stringify(mA2[k]) !== JSON.stringify(mB[k])) {
      msame = false;
      mdiffs.push(`${k}: ${JSON.stringify(mA2[k])} → ${JSON.stringify(mB[k])}`);
    }
  });
  console.log('⭐ MOBILE LAYOUT IDENTICAL:', msame, mdiffs.join(' | '));

  console.log('MOBILE OVERFLOW:', await evalJs(`(function(){
    const de=document.documentElement;
    return JSON.stringify({overflow:de.scrollWidth-de.clientWidth});
  })()`));

  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_themeB_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT mobile B');

  // 回到 default 截移动端 A
  await evalJs(`document.documentElement.setAttribute('data-theme','default')`);
  await new Promise(r => setTimeout(r, 700));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_themeA_mobile.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT mobile A');

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
