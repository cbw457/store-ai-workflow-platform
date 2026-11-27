// 真交互测试：在浏览器里输入需求 → 点发送 → 验证气泡渲染
// 用法: node _cdp_chat_test.js <url> <要输入的话> <输出png>
const URL_ = process.argv[2];
const TEXT = process.argv[3] || '给我红富士苹果写条团购文案，29.9一箱';
const OUT = process.argv[4] || 'C:/tmp/chat_test.png';
const PORT = process.argv[5] || '9333';

async function main() {
  const list = await (await fetch(`http://127.0.0.1:${PORT}/json`)).json();
  const target = list.find(t => t.type === 'page' && !t.url.startsWith('edge://'));
  if (!target) { console.error('no target'); process.exit(1); }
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
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Emulation.setDeviceMetricsOverride',
    { width: 1400, height: 1200, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: URL_ });
  await new Promise(r => setTimeout(r, 3500));

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate',
      { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) return { error: JSON.stringify(r.exceptionDetails).slice(0, 300) };
    return r.result.value;
  };

  // ① 元素可见性检查
  const vis = await evalJs(`(() => {
    const sel = ['#chatInput', '#btnChat', '#quickGrid', '#svcList', '#chatLog'];
    const out = {};
    for (const s of sel) {
      const el = document.querySelector(s);
      out[s] = el ? { visible: el.offsetParent !== null, w: el.offsetWidth, h: el.offsetHeight } : 'MISSING';
    }
    out.svcItems = document.querySelectorAll('.svc-item').length;
    out.quickBtns = document.querySelectorAll('.quick-btn').length;
    out.svcCats = document.querySelectorAll('.svc-cat').length;
    return out;
  })()`);
  console.log('VISIBILITY:', JSON.stringify(vis));

  // ② 输入并发送
  const typed = await evalJs(`(() => {
    const el = document.querySelector('#chatInput');
    if (!el) return 'NO_INPUT';
    el.value = ${JSON.stringify(TEXT)};
    el.dispatchEvent(new Event('input', { bubbles: true }));
    return 'OK';
  })()`);
  console.log('TYPED:', typed);

  await evalJs(`(() => { document.querySelector('#btnChat').click(); return 'clicked'; })()`);

  // ③ 等结果（最多 90 秒）
  let done = false;
  for (let i = 0; i < 90; i++) {
    await new Promise(r => setTimeout(r, 1000));
    const st = await evalJs(`(() => {
      const log = document.querySelector('#chatLog');
      const msgs = document.querySelectorAll('.chat-msg.bot');
      const last = msgs[msgs.length - 1];
      return {
        botCount: msgs.length,
        hasThinking: !!document.querySelector('.typing'),
        text: last ? last.innerText.slice(0, 500) : ''
      };
    })()`);
    if (st && st.botCount > 0 && !st.hasThinking) {
      console.log('REPLY:', JSON.stringify(st, null, 1));
      done = true;
      break;
    }
    if (i % 10 === 9) console.log(`  ...waiting ${i + 1}s botCount=${st && st.botCount}`);
  }
  if (!done) console.log('TIMEOUT waiting for reply');

  // ④ 最终可见性 + 截图
  const final = await evalJs(`(() => {
    const log = document.querySelector('#chatLog');
    if (log) log.scrollTop = log.scrollHeight;
    return { msgs: document.querySelectorAll('.chat-msg').length };
  })()`);
  console.log('FINAL:', JSON.stringify(final));

  const shot = await send('Page.captureScreenshot', { format: 'png' });
  require('fs').writeFileSync(OUT, Buffer.from(shot.data, 'base64'));
  console.log('SHOT:', OUT);
  process.exit(0);
}
main().catch(e => { console.error('ERR', e); process.exit(1); });
