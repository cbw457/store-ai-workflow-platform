// 移动端布局诊断：量几何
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
  await send('Emulation.setDeviceMetricsOverride', {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true });

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };
  await evalJs(`location.href='http://127.0.0.1:8945/'`);
  await new Promise(r => setTimeout(r, 3500));

  console.log(await evalJs(`(function(){
    const out={vw:window.innerWidth, vh:window.innerHeight};
    const geo=(sel)=>{
      const el=document.querySelector(sel);
      if(!el) return {sel,missing:true};
      const r=el.getBoundingClientRect();
      const s=getComputedStyle(el);
      return {sel, x:Math.round(r.x), y:Math.round(r.y),
              w:Math.round(r.width), h:Math.round(r.height),
              pos:s.position, disp:s.display, flex:s.flex,
              vis:el.offsetParent!==null,
              cls:(el.className||'').toString().slice(0,40)};
    };
    out.els=[geo('.topbar'),geo('.topbar .brand'),geo('.tabs'),
              geo('main.wrap'),geo('#view-home'),
              geo('.home-hero'),geo('.hero-text'),geo('#chatInput')];
    out.bodyH=document.body.scrollHeight;
    out.htmlW=document.documentElement.clientWidth;
    out.bodyW=document.body.clientWidth;
    return JSON.stringify(out,null,1);
  })()`));

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
