// 模板编辑器界面真浏览器验证（2026-11-25）
// 用法：node 08_测试/_cdp_tpl.js
// ⛔ 用 Node 原生 WebSocket（不依赖 ws 模块）
const fs = require('fs');
const path = require('path');

const PORT = process.argv[2] || '9333';
const APP = 'http://127.0.0.1:8945/';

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
  console.log('TAB:', target.url);

  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true });
    return r.result?.value;
  };

  await send('Page.enable');
  await send('Runtime.enable');
  await evalJs(`location.href='${APP}'`);
  await new Promise(r => setTimeout(r, 3000));

  // ① 切到「我的模板」
  const tabs = await evalJs(
    `[...document.querySelectorAll('.tab')].map(x=>x.dataset.tab).join(',')`);
  console.log('TABS:', tabs);
  const sw = await evalJs(`(function(){
    const b=[...document.querySelectorAll('.tab')].find(x=>x.dataset.tab==='tpl');
    if(!b) return 'NO_TPL_TAB';
    b.click(); return 'CLICKED';
  })()`);
  console.log('SWITCH:', sw);
  await new Promise(r => setTimeout(r, 1800));

  // ② 列表状态（免费档应显示权益提示）
  const gate = await evalJs(`(function(){
    const g=document.querySelector('#tplGate');
    const e=document.querySelector('#tplEmpty');
    return JSON.stringify({
      gateVisible: g ? !g.classList.contains('hidden') : null,
      gateText: g ? g.textContent.slice(0,60) : '',
      emptyVisible: e ? !e.classList.contains('hidden') : null,
      listItems: document.querySelectorAll('#tplList .tpl-item').length
    });
  })()`);
  console.log('LIST:', gate);

  // ③ 点「新建模板」
  const nb = await evalJs(`(function(){
    const b=document.querySelector('#tplNewBtn');
    if(!b) return 'NO_BTN'; b.click(); return 'CLICKED';
  })()`);
  console.log('NEW:', nb);
  await new Promise(r => setTimeout(r, 1500));

  // ④ 表单结构（关键：**没有 textarea / contenteditable**）
  const form = await evalJs(`(function(){
    const ed=document.querySelector('#tplEditor');
    return JSON.stringify({
      editorVisible: ed ? !ed.classList.contains('hidden') : false,
      rowCount: document.querySelectorAll('#tplForm .tpl-row').length,
      selectCount: document.querySelectorAll('#tplForm select').length,
      inputCount: document.querySelectorAll('#tplForm input[type=text]').length,
      textareaCount: document.querySelectorAll('#tplForm textarea').length,
      editableCount: document.querySelectorAll('#tplForm [contenteditable]').length,
      maxLens: [...document.querySelectorAll('#tplForm input[type=text]')].map(i=>i.maxLength),
      presets: [...document.querySelectorAll('#tplPresetSel option')].map(o=>o.value),
      fieldLabels: [...document.querySelectorAll('#tplForm .tpl-row label')].map(l=>l.textContent)
    });
  })()`);
  console.log('FORM:', form);

  // ⑤ 截图
  await evalJs(`document.querySelector('#tplEditor').scrollIntoView({block:'center'})`);
  await new Promise(r => setTimeout(r, 600));
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  const out = path.join(__dirname, '_tpl_shot.png');
  fs.writeFileSync(out, Buffer.from(shot.data, 'base64'));
  console.log('SHOT:', out);

  ws.close();
  process.exit(0);
}
main().catch(e => { console.log('ERR', e.message); process.exit(1); });
