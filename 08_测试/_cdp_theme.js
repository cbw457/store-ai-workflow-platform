// 主题皮肤真浏览器验证（2026-11-25）
// 用法：node 08_测试/_cdp_theme.js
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

  const readTheme = () => evalJs(`(function(){
    const cs=getComputedStyle(document.documentElement);
    return JSON.stringify({
      attr: document.documentElement.getAttribute('data-theme'),
      accent: cs.getPropertyValue('--accent').trim(),
      bg: cs.getPropertyValue('--bg').trim(),
      fg: cs.getPropertyValue('--fg').trim()
    });
  })()`);

  console.log('BASE THEME:', await readTheme());

  // 进入「更多 → 界面风格」
  console.log('MORE:', await evalJs(`(function(){
    const m=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='more');
    m.click(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 700));
  console.log('THEME SUBTAB:', await evalJs(`(function(){
    const s=[...document.querySelectorAll('.sub-tab')].find(x=>x.dataset.more==='theme');
    if(!s) return 'NO_SUBTAB:'+[...document.querySelectorAll('.sub-tab')].map(x=>x.dataset.more).join(',');
    s.click(); return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 2200));

  console.log('THEME LIST:', await evalJs(`(function(){
    const cards=[...document.querySelectorAll('.theme-card')];
    return JSON.stringify({
      count: cards.length,
      names: cards.map(c=>(c.querySelector('.theme-name')||{}).textContent),
      locked: cards.filter(c=>c.classList.contains('locked')).length,
      active: cards.filter(c=>c.classList.contains('on')).length,
      hasSwitchBtn: document.querySelectorAll('[data-settheme]').length,
      hasLockBtn: document.querySelectorAll('[data-locktheme]').length
    });
  })()`));

  // 点切换（美业）—— 未订阅应该被拒
  console.log('SWITCH:', await evalJs(`(function(){
    const b=document.querySelector('[data-settheme],[data-locktheme]');
    if(!b) return 'NO_BTN';
    const k=b.dataset.settheme||b.dataset.locktheme;
    b.click(); return k;
  })()`));
  await new Promise(r => setTimeout(r, 2500));
  console.log('AFTER SWITCH:', await readTheme());
  console.log('TOAST:', await evalJs(`(function(){
    const t=document.querySelector('.toast');
    return t?(t.textContent||'').trim():'(无)';
  })()`));

  // 强制注入美业主题，看视觉效果
  console.log('INJECT BEAUTY:', await evalJs(`(function(){
    document.documentElement.setAttribute('data-theme','beauty');
    return document.documentElement.getAttribute('data-theme');
  })()`));
  await new Promise(r => setTimeout(r, 700));
  let shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_theme_beauty.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT beauty');

  console.log('INJECT CATERING:', await evalJs(`(function(){
    document.documentElement.setAttribute('data-theme','catering');
    return 'ok';
  })()`));
  await new Promise(r => setTimeout(r, 700));
  shot = await send('Page.captureScreenshot', { format: 'png' });
  fs.writeFileSync(path.join(__dirname, '_theme_catering.png'),
                   Buffer.from(shot.data, 'base64'));
  console.log('SHOT catering');

  // ⭐ 布局一致性检查：三套主题下元素位置必须一致
  console.log('LAYOUT SAME ACROSS THEMES:', await evalJs(`(function(){
    const sel=['.topbar','.tabs','#view-home .card','.logo'];
    const grab=()=>sel.map(s=>{
      const e=document.querySelector(s);
      if(!e) return null;
      const r=e.getBoundingClientRect();
      return [s,Math.round(r.x),Math.round(r.y),Math.round(r.width)];
    });
    const results={};
    ['base','beauty','catering'].forEach(t=>{
      document.documentElement.setAttribute('data-theme',t);
      results[t]=JSON.stringify(grab());
    });
    const b=results.base, be=results.beauty, c=results.catering;
    return JSON.stringify({base_same_beauty:b===be, base_same_catering:b===c,
                           sample:b});
  })()`));

  await evalJs(`document.documentElement.setAttribute('data-theme','base')`);
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
