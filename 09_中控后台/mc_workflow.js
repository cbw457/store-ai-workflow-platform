/* ══════════════════════════════════════════════════════════════════════
   轮子资产后台 · 前端（2026-11-26 阶段二）
   ══════════════════════════════════════════════════════════════════════
   ⛔ 本文件**只在超级中控后台**加载（09_中控后台）
      → 商家端（06_中控面板）**没有**这个文件 → 商家无法编排

   ⭐ 三个模块
     ① 轮子市场管理面板（列表 / 筛选 / 批量 / 预览 / 测试运行 / 上下架）
     ② 管理员拖拽编排画布（8 类节点 + 保存强制守卫）
     ③ 需求收集看板（query / 租户 / 行业 / 时间）

   ⛔ 保存时**必须**过守卫；校验不通过 → **禁止上架**
   ══════════════════════════════════════════════════════════════════════ */
'use strict';

/* ══════════ 节点类型定义（与 workflow_guard.NODE_TYPES 一致）══════════ */
const WF_NODE_TYPES = [
  { t: 'collect',  n: '参数采集',  i: '📥', d: '采集商家必填入参（缺参时按话术追问）' },
  { t: 'llm',      n: '提示词LLM', i: '🧠', d: '调用模型执行提示词' },
  { t: 'api',      n: 'API调用',  i: '🔌', d: '调用外部 API（https）' },
  { t: 'image',    n: '生图',      i: '🎨', d: '生图（预留插槽，产物存素材库）' },
  { t: 'cron',     n: '定时cron',  i: '⏰', d: '独立调度（待机零 LLM token）' },
  { t: 'branch',   n: '分支判断',  i: '🔀', d: '条件分支' },
  { t: 'audit',    n: '审计',      i: '🛡️', d: '留痕 + 强制溯源标记' },
  { t: 'assemble', n: '结果组装',  i: '📦', d: '组装最终产出' },
];

const WF_SCENES = [
  { v: 'marketing', n: '营销获客' },
  { v: 'aftersale', n: '客诉回访' },
  { v: 'store_ops', n: '门店运营' },
  { v: 'media',     n: '多媒体' },
  { v: 'document',  n: '文档处理' },
  { v: 'automation',n: '定时自动化' },
];

const WF_INDUSTRIES = [
  { v: 'beauty',   n: '美业包' },
  { v: 'catering', n: '餐饮包' },
  { v: 'retail',   n: '零售包' },
  { v: 'all',      n: '全行业（通用）' },
];

const WF_STATUS = {
  draft:    { n: '草稿',   c: 'dim' },
  testing:  { n: '测试中', c: 'warn' },
  listed:   { n: '已上架', c: 'ok' },
  offline:  { n: '已下线', c: 'dim' },
};

/* ══════════ 画布状态 ══════════ */
const WF = {
  assets: [],
  filtered: [],
  selected: null,        // 当前选中轮子
  canvas: null,          // 画布数据 {id,name,scene,industries,slots,nodes,edges,...}
  canvasDirty: false,
  selectedNodes: new Set(),
  dragNode: null,
  linking: null,         // 连线起点
  demands: [],
  demandStats: {},
};

/* ══════════════════════════════════════════════════════════════════════
   ① 轮子市场管理面板
   ══════════════════════════════════════════════════════════════════════ */
async function wfLoadList() {
  const filters = {
    scene: (document.querySelector('#wfFilterScene') || {}).value || '',
    industry: (document.querySelector('#wfFilterIndustry') || {}).value || '',
    status: (document.querySelector('#wfFilterStatus') || {}).value || '',
    keyword: (document.querySelector('#wfFilterKeyword') || {}).value || '',
  };
  const { data } = await mcPost('/api/mc/wf/list', filters);
  WF.assets = data.assets || [];
  wfRenderList();
}

function wfRenderList() {
  const box = document.getElementById('wfList');
  if (!box) return;
  if (!WF.assets.length) {
    box.innerHTML = '<tr><td colspan="9" class="mc-dim">还没有轮子。'
      + '用「导入」或「编排画布」新建。</td></tr>';
    return;
  }
  const rows = WF.assets.map(a => {
    const st = WF_STATUS[a.status] || { n: a.status, c: 'dim' };
    const inds = (a.industries || []).map(i => {
      const o = WF_INDUSTRIES.find(x => x.v === i);
      return o ? o.n : i;
    }).join('、') || '通用';
    return `<tr data-wf="${esc(a.id)}">
      <td><label class="mc-chk"><input type="checkbox" data-wfchk="${esc(a.id)}"></label></td>
      <td><b>${esc(a.name)}</b><div class="mc-dim mono">${esc(a.id)}</div></td>
      <td><span class="mc-pill info">${esc(a.scene_name || a.scene)}</span></td>
      <td>${esc(inds)}</td>
      <td><span class="mc-pill">${esc(a.prov_label)}</span></td>
      <td><span class="mc-pill ${st.c}">${esc(st.n)}</span></td>
      <td class="mono">${a.slot_count}（必填 ${(a.required_slots || []).length}）</td>
      <td class="mono">${a.node_count}</td>
      <td class="nowrap">
        <button class="mc-btn sm" data-wfact="preview" data-id="${esc(a.id)}">预览</button>
        <button class="mc-btn sm" data-wfact="test" data-id="${esc(a.id)}">测试运行</button>
        <button class="mc-btn sm" data-wfact="toggle" data-id="${esc(a.id)}"
          data-status="${esc(a.status)}">${a.status === 'listed' ? '下线' : '上架'}</button>
        <button class="mc-btn sm" data-wfact="edit" data-id="${esc(a.id)}">编排</button>
      </td>
    </tr>`;
  }).join('');
  box.innerHTML = rows;
  // 事件
  box.querySelectorAll('[data-wfact]').forEach(b => {
    b.onclick = (e) => {
      e.stopPropagation();
      const id = b.dataset.id;
      const act = b.dataset.wfact;
      if (act === 'preview') wfPreview(id);
      else if (act === 'test') wfTestRun(id);
      else if (act === 'toggle') wfToggleStatus(id, b.dataset.status);
      else if (act === 'edit') wfOpenCanvas(id);
    };
  });
  box.querySelectorAll('[data-wfchk]').forEach(c => {
    c.onclick = (e) => e.stopPropagation();
  });
}

async function wfToggleStatus(id, cur) {
  const next = cur === 'listed' ? 'offline' : 'listed';
  const { status, data } = await mcPost('/api/mc/wf/status',
    { id, status: next });
  if (status !== 200 || !data.ok) {
    mcToast('上架被拒：' + (data.error || '未知原因'), 'err');
    if (data.validation && data.validation.errors) {
      wfShowValidation(data.validation);
    }
    return;
  }
  mcToast(next === 'listed' ? '已上架' : '已下线', 'ok');
  wfLoadList();
}

function wfShowValidation(v) {
  const box = document.getElementById('wfValidation');
  if (!box) return;
  const errs = (v.errors || []);
  const warns = (v.warnings || []);
  box.innerHTML = `<div class="mc-panel warn">
    <div class="mc-panel-h">守卫校验结果</div>
    ${errs.length ? `<div class="mc-err-list">${errs.map(e =>
      `<div>❌ ${esc(e)}</div>`).join('')}</div>` : ''}
    ${warns.length ? `<div class="mc-warn-list">${warns.map(e =>
      `<div>⚠️ ${esc(e)}</div>`).join('')}</div>` : ''}
    ${!errs.length && !warns.length
      ? '<div class="mc-dim">✅ 全部通过</div>' : ''}
  </div>`;
  box.hidden = false;
}

async function wfPreview(id) {
  const { data } = await mcPost('/api/mc/wf/preview', { id });
  if (!data.ok) { mcToast(data.error || '预览失败', 'err'); return; }
  const wf = data.workflow || {};
  const v = data.validation || {};
  const box = document.getElementById('wfPreview');
  if (!box) return;
  box.hidden = false;
  box.innerHTML = `
    <div class="mc-panel">
      <div class="mc-panel-h">${esc(wf.name || id)} <span class="mc-pill">${esc(data.prov_label || '')}</span></div>
      <div class="mc-kv"><span>场景</span><span>${esc(wf.scene || '')}</span></div>
      <div class="mc-kv"><span>状态</span><span>${esc((WF_STATUS[wf.status] || {}).n || wf.status || '')}</span></div>
      <div class="mc-kv"><span>行业</span><span>${esc((wf.industries || []).join('、') || '通用')}</span></div>
      <div class="mc-kv"><span>溯源来源</span><span>${esc((wf.provenance || {}).source || '')}</span></div>
      <div class="mc-kv"><span>模板链接</span><span class="mono">${esc((wf.provenance || {}).url || '—')}</span></div>
      <div class="mc-kv"><span>导入时间</span><span>${esc((wf.provenance || {}).imported_at || '—')}</span></div>
      <h4>入参清单</h4>
      <table class="mc-table"><thead><tr><th>key</th><th>名称</th><th>必填</th><th>缺参引导</th></tr></thead><tbody>
        ${(wf.slots || []).map(s => `<tr>
          <td class="mono">${esc(s.key)}</td><td>${esc(s.label)}</td>
          <td>${s.required ? '是' : '否'}</td>
          <td class="mc-dim">${esc(s.prompt || '')}</td></tr>`).join('')
          || '<tr><td colspan="4" class="mc-dim">无入参</td></tr>'}
      </tbody></table>
      <h4>节点链（${(wf.nodes || []).length}）</h4>
      <div class="wf-node-chips">${(wf.nodes || []).map(n => {
        const t = WF_NODE_TYPES.find(x => x.t === n.type);
        return `<span class="wf-chip">${t ? t.i : '❓'} ${esc(n.label || n.id)}</span>`;
      }).join('')}</div>
      <div class="mc-kv"><span>守卫结论</span><span>${v.ok
        ? '<span class="mc-ok">✅ 通过</span>'
        : '<span class="mc-bad">❌ ' + (v.errors || []).length + ' 项不通过</span>'}</span></div>
      ${v.errors && v.errors.length
        ? `<div class="mc-err-list">${v.errors.map(e => `<div>❌ ${esc(e)}</div>`).join('')}</div>` : ''}
      <div class="mc-panel-f"><button class="mc-btn" onclick="document.getElementById('wfPreview').hidden=true">关闭</button></div>
    </div>`;
}

async function wfTestRun(id) {
  const { data } = await mcPost('/api/mc/wf/test_run', { id });
  if (!data.ok) { mcToast(data.error || '测试失败', 'err'); return; }
  const box = document.getElementById('wfTestResult');
  if (!box) return;
  box.hidden = false;
  const miss = data.missing_slots || [];
  box.innerHTML = `<div class="mc-panel">
    <div class="mc-panel-h">测试运行结果</div>
    <div class="mc-kv"><span>缺失入参</span><span>${miss.length} 个</span></div>
    ${miss.length ? `<div class="mc-warn-list">${miss.map(m =>
      `<div>· ${esc(m.label)} —— ${esc(m.prompt)}</div>`).join('')}</div>` : ''}
    <div class="mc-kv"><span>断链</span><span>${(data.broken_edges || []).length} 条</span></div>
    <div class="mc-kv"><span>审计节点</span><span>${data.has_audit ? '✅ 有' : '❌ 无'}</span></div>
    <div class="mc-kv"><span>cron 节点</span><span>${(data.cron_nodes || []).length} 个</span></div>
    <div class="mc-dim" style="margin-top:8px">${esc(data.note || '')}</div>
  </div>`;
  mcToast('测试完成', 'ok');
}

/* ── 导入 ── */
async function wfImport() {
  const content = (document.getElementById('wfImportContent') || {}).value || '';
  const body = {
    content,
    name: (document.getElementById('wfImportName') || {}).value || '',
    source: (document.getElementById('wfImportSource') || {}).value || '手工导入',
    url: (document.getElementById('wfImportUrl') || {}).value || '',
    scene: (document.getElementById('wfImportScene') || {}).value || '',
    industries: Array.from(document.querySelectorAll('#wfImportIndustries input:checked'))
      .map(c => c.value),
    tags: (document.getElementById('wfImportTags') || {}).value
      ? (document.getElementById('wfImportTags').value.split(/[,，\s]+/).filter(Boolean)) : [],
  };
  if (!content.trim()) { mcToast('请粘贴 Flowise JSON 或 Dify YAML/JSON', 'err'); return; }
  const { status, data } = await mcPost('/api/mc/wf/import', body);
  if (status !== 200 || !data.ok) {
    mcToast('导入失败：' + (data.error || '未知'), 'err');
    if (data.validation) wfShowValidation(data.validation);
    if (data.errors) mcToast(data.errors.join('；'), 'err');
    return;
  }
  mcToast('导入成功：' + data.id + (data.warnings && data.warnings.length
    ? '（' + data.warnings.length + ' 条提示）' : ''), 'ok');
  if (data.warnings && data.warnings.length) {
    const box = document.getElementById('wfValidation');
    if (box) {
      box.hidden = false;
      box.innerHTML = `<div class="mc-panel warn"><div class="mc-panel-h">转换提示</div>
        ${data.warnings.map(w => `<div>⚠️ ${esc(w)}</div>`).join('')}</div>`;
    }
  }
  wfLoadList();
}

/* ── 批量操作 ── */
function wfSelectedIds() {
  return Array.from(document.querySelectorAll('[data-wfchk]:checked'))
    .map(c => c.dataset.wfchk);
}

async function wfBulkOffline() {
  const ids = wfSelectedIds();
  if (!ids.length) { mcToast('先勾选要下线的轮子', 'err'); return; }
  const { data } = await mcPost('/api/mc/wf/bulk',
    { action: 'offline', ids });
  mcToast(`下线 ${data.succeeded}/${data.total}`, 'ok');
  wfLoadList();
}

async function wfBulkBind() {
  const ids = wfSelectedIds();
  if (!ids.length) { mcToast('先勾选要绑定的轮子', 'err'); return; }
  const ind = (document.getElementById('wfBulkIndustry') || {}).value;
  if (!ind) { mcToast('先选一个行业包', 'err'); return; }
  const { data } = await mcPost('/api/mc/wf/bulk',
    { action: 'bind', ids, industries: [ind] });
  mcToast(`绑定 ${data.succeeded}/${data.total}`, 'ok');
  wfLoadList();
}

/* ══════════════════════════════════════════════════════════════════════
   ② 管理员拖拽编排画布
   ══════════════════════════════════════════════════════════════════════ */
function wfNewCanvas() {
  WF.canvas = {
    id: '', name: '', scene: 'marketing', industries: [], tags: [],
    desc: '', slots: [], nodes: [], edges: [],
    provenance: { type: 'preset_template', type_name: '模板预制兜底',
      source: '管理员画布自建', url: '', imported_at: '' },
    output_provenance: '【来源：{name}｜管理员画布自建】',
    status: 'draft',
  };
  WF.selectedNodes.clear();
  WF.canvasDirty = false;
  wfRenderCanvas();
}

async function wfOpenCanvas(id) {
  const { data } = await mcPost('/api/mc/wf/preview', { id });
  if (!data.ok) { mcToast(data.error || '打不开', 'err'); return; }
  WF.canvas = JSON.parse(JSON.stringify(data.workflow || {}));
  WF.selectedNodes.clear();
  WF.canvasDirty = false;
  wfRenderCanvas();
  const cv = document.getElementById('wfCanvasPanel');
  if (cv) { cv.hidden = false; cv.scrollIntoView({ behavior: 'smooth' }); }
}

function wfRenderCanvas() {
  const pal = document.getElementById('wfPalette');
  const cv = document.getElementById('wfCanvas');
  const meta = document.getElementById('wfCanvasMeta');
  if (!pal || !cv || !meta) return;
  const c = WF.canvas || {};

  // 节点面板
  pal.innerHTML = WF_NODE_TYPES.map(t => `
    <div class="wf-pal-item" draggable="true" data-wftype="${t.t}">
      <span class="wf-pal-i">${t.i}</span>
      <div><div class="wf-pal-n">${t.n}</div>
      <div class="wf-pal-d">${t.d}</div></div>
    </div>`).join('');
  pal.querySelectorAll('[data-wftype]').forEach(el => {
    el.ondragstart = (e) => {
      e.dataTransfer.setData('text/wf-type', el.dataset.wftype);
    };
    // 点击也能加（移动端没有拖拽）
    el.onclick = () => wfAddNode(el.dataset.wftype, 60, 60);
  });

  // 元信息
  meta.innerHTML = `
    <div class="wf-meta-grid">
      <label>名称<input id="wfCMetaName" value="${esc(c.name || '')}"
        placeholder="轮子名称"></label>
      <label>ID<input id="wfCMetaId" value="${esc(c.id || '')}"
        placeholder="小写英文/数字/下划线"${c.id ? ' readonly' : ''}></label>
      <label>场景<select id="wfCMetaScene">${WF_SCENES.map(s =>
        `<option value="${s.v}"${c.scene === s.v ? ' selected' : ''}>${s.n}</option>`
      ).join('')}</select></label>
      <label>溯源类型<select id="wfCMetaProv">
        <option value="preset_template"${(c.provenance || {}).type === 'preset_template' ? ' selected' : ''}>模板预制兜底</option>
        <option value="community_import"${(c.provenance || {}).type === 'community_import' ? ' selected' : ''}>开源社区导入</option>
      </select></label>
      <label>来源社区<input id="wfCMetaProvSource"
        value="${esc((c.provenance || {}).source || '管理员画布自建')}"></label>
      <label>模板链接<input id="wfCMetaProvUrl"
        value="${esc((c.provenance || {}).url || '')}"
        placeholder="社区导入必填"></label>
      <label class="wf-span2">描述<input id="wfCMetaDesc"
        value="${esc(c.desc || '')}"></label>
    </div>
    <div class="wf-industry-row">行业挂载：${WF_INDUSTRIES.map(i =>
      `<label class="mc-chk"><input type="checkbox" data-wfind="${i.v}"
        ${(c.industries || []).includes(i.v) ? 'checked' : ''}>${i.n}</label>`
    ).join('')}</div>
    <div class="wf-slots-box">
      <div class="wf-sub-h">入参清单（必填 + 缺参引导话术）</div>
      <table class="mc-table" id="wfSlotsTable"><thead><tr>
        <th>key</th><th>名称</th><th>类型</th><th>必填</th><th>缺参引导</th><th></th>
      </tr></thead><tbody></tbody></table>
      <button class="mc-btn sm" onclick="wfAddSlotRow()">+ 添加入参</button>
    </div>`;
  wfRenderSlots();

  // 画布
  wfRenderNodes();
}

function wfRenderSlots() {
  const tb = document.querySelector('#wfSlotsTable tbody');
  if (!tb) return;
  const slots = (WF.canvas && WF.canvas.slots) || [];
  tb.innerHTML = slots.map((s, i) => `<tr>
    <td><input data-wfslot="${i}" data-k="key" value="${esc(s.key || '')}"></td>
    <td><input data-wfslot="${i}" data-k="label" value="${esc(s.label || '')}"></td>
    <td><select data-wfslot="${i}" data-k="type">
      ${['text', 'number', 'select', 'file', 'bool'].map(t =>
        `<option value="${t}"${s.type === t ? ' selected' : ''}>${t}</option>`
      ).join('')}</select></td>
    <td><input type="checkbox" data-wfslot="${i}" data-k="required"
      ${s.required ? 'checked' : ''}></td>
    <td><input data-wfslot="${i}" data-k="prompt" value="${esc(s.prompt || '')}"
      placeholder="缺参时问商家什么"></td>
    <td><button class="mc-btn sm" onclick="wfDelSlot(${i})">删</button></td>
  </tr>`).join('');
  tb.querySelectorAll('[data-wfslot]').forEach(el => {
    el.onchange = () => {
      const i = parseInt(el.dataset.wfslot, 10);
      const k = el.dataset.k;
      WF.canvas.slots[i][k] = (el.type === 'checkbox') ? el.checked : el.value;
      WF.canvasDirty = true;
    };
  });
}

function wfAddSlotRow() {
  WF.canvas.slots = WF.canvas.slots || [];
  WF.canvas.slots.push({ key: '', label: '', type: 'text', required: false, prompt: '' });
  WF.canvasDirty = true;
  wfRenderSlots();
}

function wfDelSlot(i) {
  WF.canvas.slots.splice(i, 1);
  WF.canvasDirty = true;
  wfRenderSlots();
}

function wfAddNode(type, x, y) {
  const c = WF.canvas;
  if (!c) return;
  const n = (c.nodes || []).filter(z => z.type === type).length + 1;
  const nid = `${type}_${Date.now().toString(36).slice(-5)}`;
  const node = { id: nid, type, label: WF_NODE_TYPES.find(t => t.t === type).n + n };
  if (type === 'collect') node.slots = [];
  if (type === 'llm') { node.prompt = ''; }
  if (type === 'api') { node.url = ''; node.method = 'POST'; }
  if (type === 'image') { node.slot = 'image_default'; node.save_to_assets = true; }
  if (type === 'cron') { node.cron = '0 9 * * *'; node.timezone = 'Asia/Shanghai'; node.inline = false; }
  if (type === 'branch') node.branches = [{ name: '默认', condition: '', value: '' }];
  if (type === 'assemble') node.outputs = ['result'];
  node._x = x || 40; node._y = y || 40;
  c.nodes = c.nodes || [];
  c.nodes.push(node);
  WF.canvasDirty = true;
  wfRenderNodes();
}

function wfRenderNodes() {
  const cv = document.getElementById('wfCanvas');
  if (!cv) return;
  const c = WF.canvas || {};
  const nodes = c.nodes || [];
  if (!nodes.length) {
    cv.innerHTML = '<div class="wf-canvas-empty">'
      + '从左侧拖入节点开始编排<br><span class="mc-dim">'
      + '（节点类型：参数采集 / 提示词LLM / API调用 / 生图 / 定时cron / 分支判断 / 审计 / 结果组装）</span></div>';
    return;
  }
  const W = 240, H = 74;
  cv.innerHTML = nodes.map(n => {
    const t = WF_NODE_TYPES.find(x => x.t === n.type);
    const sel = WF.selectedNodes.has(n.id);
    const detail = wfNodeDetail(n);
    return `<div class="wf-node ${sel ? 'sel' : ''}" data-wfnode="${esc(n.id)}"
      style="left:${(n._x || 40) + 'px'};top:${(n._y || 40) + 'px'};width:${W}px">
      <div class="wf-node-h"><span>${t ? t.i : '❓'}</span>
        <b>${esc(n.label || n.id)}</b>
        <span class="wf-node-t">${esc(n.type)}</span></div>
      <div class="wf-node-d">${detail}</div>
      <div class="wf-node-ports"><span class="wf-port in"></span>
        <span class="wf-port out"></span></div>
    </div>`;
  }).join('') + wfRenderEdges(nodes, W, H);

  // 拖拽
  cv.querySelectorAll('[data-wfnode]').forEach(el => {
    el.onmousedown = (e) => {
      if (e.target.classList.contains('wf-port')) return;
      const nid = el.dataset.wfnode;
      if (!e.shiftKey) { WF.selectedNodes.clear(); }
      WF.selectedNodes.add(nid);
      WF.dragNode = { id: nid, dx: e.offsetX, dy: e.offsetY };
      wfRenderNodes();
      const cur = cv.querySelector(`[data-wfnode="${nid}"]`);
      if (cur) {
        const move = (ev) => {
          const rect = cv.getBoundingClientRect();
          const n = (WF.canvas.nodes || []).find(z => z.id === nid);
          if (!n) return;
          n._x = Math.max(0, ev.clientX - rect.left - WF.dragNode.dx);
          n._y = Math.max(0, ev.clientY - rect.top - WF.dragNode.dy);
          cur.style.left = n._x + 'px';
          cur.style.top = n._y + 'px';
          const svg = cv.querySelector('#wfEdges');
          if (svg) svg.outerHTML = wfRenderEdges(WF.canvas.nodes || [], W, H);
        };
        const up = () => {
          document.removeEventListener('mousemove', move);
          document.removeEventListener('mouseup', up);
          WF.dragNode = null;
          WF.canvasDirty = true;
          wfRenderNodes();
        };
        document.addEventListener('mousemove', move);
        document.addEventListener('mouseup', up);
      }
    };
  });
}

function wfNodeDetail(n) {
  if (n.type === 'llm') return esc((n.prompt || '（未填提示词）').slice(0, 40));
  if (n.type === 'api') return esc(n.url || '（未填 URL）');
  if (n.type === 'cron') return esc(n.cron || '');
  if (n.type === 'image') return '插槽 ' + esc(n.slot || '');
  if (n.type === 'collect') return '入参 ' + ((n.slots || []).length);
  if (n.type === 'branch') return '分支 ' + ((n.branches || []).length);
  if (n.type === 'assemble') return '产出 ' + ((n.outputs || []).join('/'));
  if (n.type === 'audit') return '留痕 + 溯源';
  return '';
}

function wfRenderEdges(nodes, W, H) {
  if (!nodes || !nodes.length) return '';
  const byId = {};
  nodes.forEach(n => { byId[n.id] = n; });
  const lines = (WF.canvas.edges || []).map(e => {
    const a = byId[e.from], b = byId[e.to];
    if (!a || !b) return '';
    const x1 = (a._x || 0) + W, y1 = (a._y || 0) + H / 2;
    const x2 = (b._x || 0), y2 = (b._y || 0) + H / 2;
    const mid = (x1 + x2) / 2;
    return `<path d="M ${x1} ${y1} C ${mid} ${y1}, ${mid} ${y2}, ${x2} ${y2}"
      stroke="#4a5a6a" stroke-width="1.6" fill="none" marker-end="url(#wfArrow)"/>`;
  }).join('');
  const maxX = Math.max(600, ...nodes.map(n => (n._x || 0) + W + 40));
  const maxY = Math.max(300, ...nodes.map(n => (n._y || 0) + H + 40));
  return `<svg id="wfEdges" class="wf-edges" width="${maxX}" height="${maxY}">
    <defs><marker id="wfArrow" markerWidth="8" markerHeight="8"
      refX="7" refY="4" orient="auto">
      <path d="M0,0 L8,4 L0,8 z" fill="#4a5a6a"/></marker></defs>
    ${lines}</svg>`;
}

/* ── 连线：点 out 口 → 点另一个节点 ── */
function wfStartLink(nodeId, ev) {
  ev.stopPropagation();
  WF.linking = nodeId;
  mcToast('已选择起点，再点另一个节点完成连线', 'info');
}

/* ── 保存（强制守卫）── */
async function wfSaveCanvas(listAfterSave) {
  const c = WF.canvas;
  if (!c) { mcToast('先新建或打开一个轮子', 'err'); return; }
  // 收元信息
  c.name = (document.getElementById('wfCMetaName') || {}).value || '';
  if (!c.id) c.id = (document.getElementById('wfCMetaId') || {}).value || '';
  c.scene = (document.getElementById('wfCMetaScene') || {}).value || 'marketing';
  c.desc = (document.getElementById('wfCMetaDesc') || {}).value || '';
  const ptype = (document.getElementById('wfCMetaProv') || {}).value || 'preset_template';
  c.provenance = {
    type: ptype,
    type_name: ptype === 'community_import' ? '开源社区导入' : '模板预制兜底',
    source: (document.getElementById('wfCMetaProvSource') || {}).value || '管理员画布自建',
    url: (document.getElementById('wfCMetaProvUrl') || {}).value || '',
    imported_at: (c.provenance || {}).imported_at || new Date().toLocaleString('zh-CN'),
  };
  c.industries = Array.from(document.querySelectorAll('[data-wfind]:checked'))
    .map(x => x.value);
  c.output_provenance = `【来源：${c.name || '轮子'}｜${c.provenance.source}】`;
  // 清理画布内部坐标（不落 yaml）
  const clean = JSON.parse(JSON.stringify(c));
  (clean.nodes || []).forEach(n => { delete n._x; delete n._y; });

  const { status, data } = await mcPost('/api/mc/wf/save',
    { workflow: clean, strict: false });
  if (status !== 200 || !data.ok) {
    mcToast('守卫校验不通过，未保存', 'err');
    wfShowValidation(data.validation || { errors: [data.error || ''] });
    return;
  }
  WF.canvasDirty = false;
  mcToast('已保存：' + data.id, 'ok');
  wfShowValidation(data.validation || {});
  if (listAfterSave) wfLoadList();
}

/* ── 保存并上架（必须过上架级守卫）── */
async function wfSaveAndList() {
  const c = WF.canvas;
  if (!c) return;
  // 先保存
  await wfSaveCanvas(false);
  if (!c.id) {
    // 保存后 id 才生成
    const idEl = document.getElementById('wfCMetaId');
    if (idEl && !idEl.value) {
      c.id = '';
    }
  }
  const aid = c.id;
  if (!aid) { mcToast('保存后才有 id，请先保存', 'err'); return; }
  const { status, data } = await mcPost('/api/mc/wf/status',
    { id: aid, status: 'listed' });
  if (status !== 200 || !data.ok) {
    mcToast('上架被拒：' + (data.error || '未知'), 'err');
    if (data.validation) wfShowValidation(data.validation);
    return;
  }
  mcToast('已上架', 'ok');
  wfLoadList();
}

/* ══════════════════════════════════════════════════════════════════════
   ③ 需求收集看板
   ══════════════════════════════════════════════════════════════════════ */
async function wfLoadDemands() {
  const { data } = await mcPost('/api/mc/wf/demands', {
    status: (document.getElementById('wfDemandStatus') || {}).value || '',
    keyword: (document.getElementById('wfDemandKeyword') || {}).value || '',
  });
  WF.demands = data.demands || [];
  WF.demandStats = data.stats || {};
  wfRenderDemands();
}

function wfRenderDemands() {
  const box = document.getElementById('wfDemands');
  if (!box) return;
  const st = WF.demandStats || {};
  const top = (st.top || []).slice(0, 5).map(t =>
    `<span class="wf-chip">${esc(t.query)} ×${t.hits}</span>`).join('');
  if (!WF.demands.length) {
    box.innerHTML = '<tr><td colspan="6" class="mc-dim">还没有需求上报</td></tr>';
  } else {
    box.innerHTML = WF.demands.map(d => `<tr>
      <td class="mono">${new Date(d.ts * 1000).toLocaleString('zh-CN')}</td>
      <td class="mono">${esc(d.tenant_masked || '—')}</td>
      <td>${esc(d.query)}</td>
      <td>${esc(d.industry || '未标注')}</td>
      <td class="mono">${d.hits}</td>
      <td><select class="mc-btn sm" data-wfdstat="${esc(d.id)}">
        ${['new', 'assessing', 'building', 'done', 'ignored'].map(s =>
          `<option value="${s}"${d.status === s ? ' selected' : ''}>${s}</option>`
        ).join('')}</select></td>
    </tr>`).join('');
    box.querySelectorAll('[data-wfdstat]').forEach(s => {
      s.onchange = async () => {
        await mcPost('/api/mc/wf/demand_status',
          { id: s.dataset.wfdstat, status: s.value });
        mcToast('已更新', 'ok');
        wfLoadDemands();
      };
    });
  }
  const stat = document.getElementById('wfDemandStats');
  if (stat) {
    stat.innerHTML = `<div class="mc-kpi"><div class="k-l">需求总数</div>
      <div class="k-v">${st.total || 0}</div></div>
      <div class="mc-kpi"><div class="k-l">待处理</div>
      <div class="k-v">${(st.by_status || {}).new || 0}</div></div>
      <div class="mc-kpi"><div class="k-l">已完成</div>
      <div class="k-v">${(st.by_status || {}).done || 0}</div></div>
      <div class="mc-kpi"><div class="k-l">最热需求</div>
      <div class="k-v" style="font-size:13px">${top || '—'}</div></div>`;
  }
}
