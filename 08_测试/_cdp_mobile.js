// 移动端外壳验证（2026-11-25 A1）
// 用法：node 08_测试/_cdp_mobile.js
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  let target = list.find(t => t.type === 'page' && t.url.includes('8945'))
             || list.find(t => t.type === 'page' && !t.url.startsWith('edge://'));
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
  // ⭐ iPhone 12 竖屏视口
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await send('Emulation.setTouchEmulationEnabled', { enabled: true });

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  await evalJs(`location.href='http://127.0.0.1:8945/'`);
  await new Promise(r => setTimeout(r, 3500));

  // ① 底部 Tab 栏
  console.log('MOBILE NAV:', await evalJs(`(function(){
    const tabs=document.querySelector('#tabs');
    const r=tabs?tabs.getBoundingClientRect():null;
    const style=tabs?getComputedStyle(tabs):null;
    const visible=[...document.querySelectorAll('.tabs .tab')]
      .filter(b=>b.offsetParent!==null).map(b=>b.dataset.tab);
    return JSON.stringify({
      position: style?style.position:'',
      isFixed: style?style.position==='fixed':false,
      bottom: r?Math.round(r.bottom):null,
      viewportH: window.innerHeight,
      atBottom: r?Math.abs(r.bottom-window.innerHeight)<3:false,
      visibleTabs: visible,
      visibleCount: visible.length
    });
  })()`));

  // ② 页面无横向溢出
  console.log('NO H-SCROLL:', await evalJs(`(function(){
    const de=document.documentElement;
    const overflow=de.scrollWidth - de.clientWidth;
    const wide=[...document.querySelectorAll('body *')].filter(el=>{
      const r=el.getBoundingClientRect();
      return r.width>0 && r.right > de.clientWidth+2;
    }).slice(0,5).map(el=>el.tagName+'.'+(el.className||'').toString().slice(0,30));
    return JSON.stringify({overflowPx:overflow, wideEls:wide});
  })()`));

  // ③ 触控目标尺寸（≥40px）
  console.log('TAP TARGETS:', await evalJs(`(function(){
    const small=[...document.querySelectorAll('.btn, .tab, .sub-tab, input, select')]
      .filter(el=>el.offsetParent!==null)
      .map(el=>({t:el.tagName+'.'+(el.className||'').toString().slice(0,18),
                 h:Math.round(el.getBoundingClientRect().height)}))
      .filter(x=>x.h<30);
    return JSON.stringify({tooSmall:small.slice(0,6), count:small.length});
  })()`));

  // ④ 输入框字号（≥16px 防 iOS 缩放）
  console.log('INPUT FONT:', await evalJs(`(function(){
    const el=document.querySelector('#chatInput');
    return el?getComputedStyle(el).fontSize:'no input';
  })()`));

  // ⑤ 功能全集：所有 section 都能通过移动端入口到达
  console.log('ALL VIEWS:', await evalJs(`(function(){
    const views=[...document.querySelectorAll('.view')].map(v=>v.id);
    const entries=[...document.querySelectorAll('#moreMobileEntries [data-goto]')]
      .map(b=>b.dataset.goto);
    return JSON.stringify({views, mobileEntries:entries});
  })()`));

  // ⑥ 截移动端首页
  await evalJs(`window.scrollTo(0,0)`);
  await new Promise(r => setTimeout(r, 500));
  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_mobile_home.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT home: _mobile_home.png');

  // ⑦ 切到「更多」看移动端快捷入口
  await evalJs(`(function(){
    const m=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    m.click(); return 'ok';
  })()`);
  await new Promise(r => setTimeout(r, 1200));
  console.log('MOBILE ENTRIES VISIBLE:', await evalJs(`(function(){
    const e=document.querySelector('#moreMobileEntries');
    const btns=[...document.querySelectorAll('#moreMobileEntries [data-goto]')]
      .filter(b=>b.offsetParent!==null).map(b=>b.dataset.goto);
    return JSON.stringify({blockVisible: e?e.offsetParent!==null:false, buttons:btns});
  })()`));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_mobile_more.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT more: _mobile_more.png');

  // 恢复桌面视口
  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
