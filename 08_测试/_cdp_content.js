// 验证「发内容」模式没被改坏（加了模式切换 + 价目表之后）
const list = await (await fetch('http://127.0.0.1:9333/json')).json();
const t = list.find(x => x.type === 'page' && !x.url.startsWith('edge://'));
const ws = new WebSocket(t.webSocketDebuggerUrl);
let id = 0; const pend = new Map();
const send = (m, p = {}) => new Promise((res, rej) => {
  const i = ++id; pend.set(i, { res, rej });
  ws.send(JSON.stringify({ id: i, method: m, params: p }));
});
ws.onmessage = e => {
  const m = JSON.parse(e.data);
  if (m.id && pend.has(m.id)) {
    const { res, rej } = pend.get(m.id); pend.delete(m.id);
    m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result);
  }
};
await new Promise(r => ws.onopen = r);
await send('Page.enable'); await send('Runtime.enable');
await send('Page.navigate', { url: 'http://127.0.0.1:8945/?v=' + Date.now() });
await new Promise(r => setTimeout(r, 4000));

// ① 默认应该是 content 模式
const r1 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    activeMode: (document.querySelector('.mode-btn.active')||{}).dataset?.mode,
    contentVisible: !document.querySelector('#contentFields').classList.contains('hidden'),
    dailyHidden: document.querySelector('#dailyFields').classList.contains('hidden'),
    btnText: document.getElementById('btnRun').textContent
  })` });
console.log("① 默认状态:", r1.result.value);

// ② 切到 daily 再切回来，字段应恢复
await send('Runtime.evaluate', { expression:
  "document.querySelector('.mode-btn[data-mode=daily]').click()" });
await new Promise(r => setTimeout(r, 500));
await send('Runtime.evaluate', { expression:
  "document.querySelector('.mode-btn[data-mode=content]').click()" });
await new Promise(r => setTimeout(r, 500));
const r2 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    activeMode: (document.querySelector('.mode-btn.active')||{}).dataset?.mode,
    contentVisible: !document.querySelector('#contentFields').classList.contains('hidden'),
    dailyHidden: document.querySelector('#dailyFields').classList.contains('hidden'),
    btnText: document.getElementById('btnRun').textContent,
    // 内容模式的字段还在吗
    hasProduct: !!document.getElementById('inProduct'),
    hasPrice: !!document.getElementById('inPrice'),
    hasPhotos: !!document.getElementById('inPhotos'),
    hasVariants: !!document.getElementById('inVariants')
  })` });
console.log("② 切回 content:", r2.result.value);

// ③ 内容模式真实跑一次（用 base64 小图）
const r3 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  (async () => {
    // 造一张 1x1 png 的 base64
    const png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
    document.getElementById('inProduct').value = '红富士苹果';
    document.getElementById('inPrice').value = '29.9';
    document.getElementById('inUnit').value = '元/箱';
    document.getElementById('inDeadline').value = '今晚9点';
    document.getElementById('inPickup').value = '小区自提点';
    // 注入文件到 input
    const res = await fetch('data:image/png;base64,' + png);
    const blob = await res.blob();
    const file = new File([blob], 'apple.png', {type:'image/png'});
    const dt = new DataTransfer();
    dt.items.add(file);
    const inp = document.getElementById('inPhotos');
    inp.files = dt.files;
    inp.dispatchEvent(new Event('change'));
    return 'prepared';
  })()
` });
await new Promise(r => setTimeout(r, 800));
const r4 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({thumbs: document.querySelectorAll('#photoThumbs *').length,
                 fileCount: document.getElementById('inPhotos').files.length})` });
console.log("③ 照片注入:", r4.result.value);

await send('Runtime.evaluate', { expression:
  "document.getElementById('btnRun').click()" });
await new Promise(r => setTimeout(r, 12000));
const r5 = await send('Runtime.evaluate', { returnByValue: true, expression: `
  JSON.stringify({
    log: (document.getElementById('runLog')||{}).textContent,
    resultHasContent: (document.getElementById('result')||{}).innerHTML?.length > 100,
    compliance: (document.querySelector('.compliance')||{}).textContent?.slice(0,80),
    variants: document.querySelectorAll('.copy-card, .variant-card').length,
    imgs: document.querySelectorAll('#result img').length
  })` });
console.log("④ 内容模式结果:", r5.result.value);
ws.close(); process.exit(0);
