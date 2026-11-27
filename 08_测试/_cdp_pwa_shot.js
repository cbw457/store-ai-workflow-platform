// PWA 界面截图（2026-11-26）
const fs = require('fs');
const path = require('path');
const PORT = process.argv[2] || '9345';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const t = list.filter(x => x.type === 'page').pop();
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
  await send('Network.clearBrowserCache');

  const ev = async (x) => {
    const r = await send('Runtime.evaluate', {
      expression: x, returnByValue: true });
    return r.result && r.result.value;
  };
  const shot = async (name, w, h, mobile = false) => {
    await send('Emulation.setDeviceMetricsOverride', {
      width: w, height: h, deviceScaleFactor: 1,
      mobile: mobile ? true : false,
    });
    await new Promise(r => setTimeout(r, 900));
    const r = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(path.join(__dirname, name),
                     Buffer.from(r.data, 'base64'));
    console.log('SHOT', name, `${w}x${h}`);
  };

  await ev(`location.href='http://127.0.0.1:8945/?t='+Date.now()`);
  await new Promise(r => setTimeout(r, 4500));

  // 确保横幅在（beforeinstallprompt 没触发时手动造一个）
  await ev(`(function(){
    const b = document.getElementById('pwaInstallBanner');
    if (b) return 'exists';
    return 'no-banner';
  })()`);

  await shot('_pwa_desktop.png', 1440, 900);

  // 离线提示 + 更新提示一起展示
  await ev(`window.PWA.setOffline(true); window.PWA.showUpdateTip({});`);
  await new Promise(r => setTimeout(r, 700));
  await shot('_pwa_offline_update.png', 1440, 900);
  await ev(`window.PWA.setOffline(false);
            (document.getElementById('pwaUpdateBar')||{}).remove?.();`);

  await shot('_pwa_mobile.png', 390, 844, true);

  await send('Emulation.clearDeviceMetricsOverride');
  ws.close(); process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
