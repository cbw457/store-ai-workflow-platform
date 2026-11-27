// 品牌文案验证（2026-11-25 P2①）
// 用法：node 08_测试/_cdp_brand.js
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

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  await evalJs(`location.href='http://127.0.0.1:8945/'`);
  await new Promise(r => setTimeout(r, 3200));

  const r1 = await evalJs(`(function(){
    const eyebrow=document.querySelector('.hero-eyebrow');
    const trust=document.querySelector('.hero-trust');
    const card=document.querySelector('.brand-card');
    const slogan=document.querySelector('.brand-slogan');
    const desc=document.querySelector('.brand-desc');
    const points=document.querySelectorAll('.brand-points li');
    const h1=document.querySelector('.brand h1');
    const title=document.title;
    const vis=(el)=> el && el.offsetParent!==null;
    return JSON.stringify({
      title,
      h1: h1?h1.textContent:null,
      eyebrow: eyebrow?eyebrow.textContent:null,
      eyebrowVisible: vis(eyebrow),
      trustVisible: vis(trust),
      slogan: slogan?slogan.textContent:null,
      sloganVisible: vis(slogan),
      descVisible: vis(desc),
      pointCount: points.length,
      cardVisible: vis(card)
    });
  })()`);
  console.log('BRAND:', r1);

  // 截首页（品牌区）
  await evalJs(`document.querySelector('.brand-card').scrollIntoView({block:'center'})`);
  await new Promise(r => setTimeout(r, 700));
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  const out = path.join(__dirname, '_brand_shot.png');
  fs.writeFileSync(out, Buffer.from(shot.data, 'base64'));
  console.log('SHOT:', out);

  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
