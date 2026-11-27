/* ══════════════════════════════════════════════════════════════════
   社群 AI 智能体平台 · 中控面板前端
   ══════════════════════════════════════════════════════════════════ */

const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
const TENANT = localStorage.getItem('saap_tenant') || 'default';
const api = async (p, opt) => {
  // ⭐ 失败自动上报（平台方在监控终端能立刻看到哪个接口挂了）
  try {
    const _o = Object.assign({ headers: { 'Content-Type': 'application/json' } }, opt || {});
    // ⭐⭐⭐ **统一登录（2026-11-26）**：自动带服务端签发的会话 token
    //   → 服务端按 token 反查**权威 tenant** → 前端自报 tenant 不再作为身份依据
    //   → ⛔ 未登录（无 token）→ 完全保持改造前的匿名行为（零回归）
    const _t = (window.AuthKit && window.AuthKit.getToken) ? window.AuthKit.getToken() : '';
    if (_t) {
      _o.headers = Object.assign({}, _o.headers || {}, { 'X-Auth-Token': _t });
    }
    const r = await fetch(p, _o);
    if (!r.ok) {
      const t = await r.text();
      if (window.trackEvent) window.trackEvent('api_error:' + p.split('?')[0], 'error', false,
        `${r.status} ${t.slice(0, 200)}`, { path: p, status: r.status });
      throw new Error(`${r.status} ${t.slice(0, 200)}`);
    }
    return r.json();
  } catch (e) {
    if (window.trackEvent && !(e.message || '').startsWith('4')) {
      window.trackEvent('api_fail:' + p.split('?')[0], 'error', false,
        String(e.message).slice(0, 200), { path: p });
    }
    throw e;
  }
};
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ⛔⛔⛔ **商家端不可见的内部过程字段**（2026-11-27 决策层裁决）
   商家只拿到最终业务结果，不需要分支决策 / 内部路由过程 / 审计日志。
   → 服务端已剥离（merchant_visibility.py，单一事实源）
   → 前端再兜一层，防止任何回退路径把内部字段渲染出来
   → 管理员后台（中控）不受此限制，完整可查 */
const MERCHANT_HIDDEN_PROV = [
  'branch_decisions', 'branch_log', 'skipped_nodes',
  'route_trace', 'internal_route', 'audit_log', 'audit_detail',
  'gate_result', 'node_log',
];

let TOAST_T = null;
function toast(msg, kind) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast' + (kind ? ' ' + kind : '');
  t.hidden = false;
  clearTimeout(TOAST_T);
  TOAST_T = setTimeout(() => { t.hidden = true; }, 3200);
}

/* ══════════════════════════════════════════════════════════
   导航（用户视角，2026-11-24 重设计）
   主导航 6 项：首页 / 做事 / 今天要做 / 我的生意 / 我的行业 / 更多
   「更多」里再分 7 个技术页
   ══════════════════════════════════════════════════════════ */
const TAB_LOADERS = {
  home: loadHome,
  work: () => {},
  today: loadTasks,
  my: loadMy,
  shop: loadPackMarket,
  more: () => {},
  // 更多里的子页
  billing: loadBilling,
  agents: loadAgents,
  caps: loadCaps,
  kb: loadKb,
  runs: loadRuns,
  gates: loadGates,
  settings: loadSettings,
  // ⭐ 我的模板（受限编辑器）
  tpl: loadTemplates,
  // ⭐ 运营面板（P1）
  ops: loadOps,
  // ⭐ 我的数据（P2②）
  data: () => {},
  // ⭐ 平台底座（A3）
  base: loadBase,
  // ⭐ 版本与同步（B ③）
  version: loadVersion,
  // ⭐ 界面风格（主题皮肤）
  theme: loadThemeList,
};

function switchTab(name) {
  $$('.tab').forEach(x => x.classList.toggle('active', x.dataset.tab === name));
  $$('.view').forEach(x => x.classList.toggle('active', x.id === 'view-' + name));
  if (TAB_LOADERS[name]) {
    try { TAB_LOADERS[name](); } catch (e) { /* 静默 */ }
  }
}

$$('.tab').forEach(b => b.onclick = () => switchTab(b.dataset.tab));

/* 首页大按钮 → 跳到「做事」并切模式 */
$$('[data-goto]').forEach(b => b.onclick = () => {
  switchTab(b.dataset.goto);
  if (b.dataset.mode) setMode(b.dataset.mode);
});

/* 「更多」里的子标签 */
$$('.sub-tab').forEach(b => b.onclick = () => {
  $$('.sub-tab').forEach(x => x.classList.toggle('active', x === b));
  $$('.more-pane').forEach(x =>
    x.classList.toggle('active', x.id === 'more-' + b.dataset.more));
  const fn = TAB_LOADERS[b.dataset.more];
  if (fn) { try { fn(); } catch (e) { /* 静默 */ } }
});

/* ── 启动 ── */
async function boot() {
  loadPriceList();
  try {
    const h = await api('/api/health');
    // ⭐ 顶栏改成**商家视角**：不再显示「智能体 4 / 能力 77」这种技术数字
    const cq = $('#chipQuota');
    if (cq) cq.textContent = '本月 0 次';
    $('#brandSub').textContent = '发内容 · 跑经营 · 管客户 · 行业功能包';
  } catch (e) { toast('后端未连接：' + e.message, 'err'); }
  loadSettings();
  // ⭐ 顶栏显示当前档位（商家一眼看到自己是免费版还是付费版）
  loadBilling().then(() => {
    const chip = $('#chipPlan');
    if (!chip) return;
    const p = BILLING || {};
    chip.textContent = (p.plan_name || '免费版');
    chip.className = 'chip ' + (p.plan && p.plan !== 'free' ? 'on' : '');
  }).catch(() => {});
}

/* ── 照片选择 ── */
let photoFiles = [];
$('#inPhotos').onchange = (e) => {
  photoFiles = Array.from(e.target.files || []);
  const box = $('#photoThumbs');
  box.innerHTML = '';
  photoFiles.forEach(f => {
    const img = document.createElement('img');
    img.className = 'thumb';
    img.src = URL.createObjectURL(f);
    box.appendChild(img);
  });
};

/* ── 运行 ── */
$('#btnRun').onclick = async () => {
  const btn = $('#btnRun');
  const log = $('#runLog');

  // ⭐⭐⭐ **按模式分流**（2026-11-24 新增）
  //   content → 走 groupon（内容生产）
  //   daily   → 走 daily_ops（跑一天的经营）
  //   ⛔ daily 模式**不需要照片和价格**（那是内容的输入）
  if (WORK_MODE === 'daily') {
    await runDaily();
    return;
  }

  if (!photoFiles.length) { toast('请先选商品照片（必须是真实照片）', 'err'); return; }
  const product = $('#inProduct').value.trim();
  const price = $('#inPrice').value.trim();
  if (!product || !price) { toast('产品名和价格都要填', 'err'); return; }

  btn.disabled = true; btn.textContent = '生成中…';
  log.textContent = '上传照片…';

  try {
    // ① 上传照片（base64 走 JSON，商家照片不大）
    const photos = [];
    for (const f of photoFiles) {
      photos.push(await toBase64(f));
    }
    log.textContent = `已上传 ${photos.length} 张照片\n调用智能体…`;

    const payload = {
      tenant: TENANT,
      inputs: {
        photos, product, price,
        unit: $('#inUnit').value.trim(),
        brand: $('#inBrand').value.trim(),
        deadline: $('#inDeadline').value.trim(),
        trust: $('#inTrust').value.trim(),
        origin: $('#inOrigin').value.trim(),
        grade: $('#inGrade').value.trim(),
        storage: $('#inStorage').value.trim(),
        after_sales: $('#inAfterSales').value.trim(),
        pickup: $('#inPickup').value.trim(),
        variant_count: parseInt($('#inVariants').value, 10),
        bg_style: $('#inBgStyle').value,
      },
    };
    const rec = await api('/api/agents/groupon/run', {
      method: 'POST', body: JSON.stringify(payload),
    });
    log.textContent = `状态：${rec.status}  耗时 ${(rec.duration || 0).toFixed(1)}s  成本 ${rec.cost_yuan || 0} 元`;
    renderResult(rec);
    toast(rec.status === 'done' ? '生成完成' : (rec.status === 'blocked' ? '有违规，已标出' : '生成失败'), rec.status === 'done' ? 'ok' : 'err');
  } catch (e) {
    log.textContent = '错误：' + e.message;
    toast('失败：' + e.message, 'err');
  } finally {
    btn.disabled = false; btn.textContent = '生成文案 + 海报 + 合规报告';
  }
};

function toBase64(file) {
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(r.result);
    r.onerror = rej;
    r.readAsDataURL(file);
  });
}

/* ── 渲染结果 ── */
function renderResult(rec) {
  const box = $('#result');
  const o = rec.outputs || {};
  const variants = o.copy_variants || [];
  const poster = o.poster || {};
  const rep = o.compliance_report || {};
  let h = '';

  /* 合规报告 —— 放最上面，因为它决定能不能发 */
  if (rep.text) {
    h += `<div class="sec">
      <div class="sec-title">合规预检 ${rep.passed ? '✅ 通过' : '🔴 有必须改的地方'}</div>
      <div class="compliance ${rep.passed ? 'pass' : 'block'}">${esc(rep.text)}</div>
    </div>`;
  }

  /* 海报 */
  if (poster.png) {
    h += `<div class="sec">
      <div class="sec-title">海报</div>
      <div class="poster-box">
        <img src="/api/artifacts/file?path=${encodeURIComponent(poster.png)}" alt="海报"
             onerror="this.src='${esc(poster.png)}'">
        <div class="poster-meta">
          <dl>
            <dt>品牌</dt><dd>${esc(poster.brand || '-')}</dd>
            <dt>商品</dt><dd>${esc(poster.product || '-')}</dd>
            <dt>价格</dt><dd>${esc(poster.price || '-')} ${esc(poster.unit || '')}</dd>
            <dt>截单</dt><dd>${esc(poster.deadline || '-')}</dd>
            <dt>取货</dt><dd>${esc(poster.pickup || '-')}</dd>
            <dt>信任条</dt><dd>${(poster.trust || []).map(esc).join('、') || '-'}</dd>
            <dt>主体图片</dt><dd>真实照片</dd>
            ${poster.has_ai_image ? `<dt>AI 背景</dt><dd>是（已按标识办法标注）</dd>` : ''}
          </dl>
          <div style="margin-top:12px;display:flex;gap:6px;flex-wrap:wrap">
            <button class="btn sm" onclick="copyText('${esc((poster.png || ''))}', '海报路径已复制')">复制图片路径</button>
            <a class="btn sm" href="${esc(poster.png)}" download>下载 PNG</a>
          </div>
        </div>
      </div>
    </div>`;
  }

  /* 文案变体 */
  if (variants.length) {
    h += `<div class="sec"><div class="sec-title">文案变体 ${variants.length} 个</div>`;
    variants.forEach((v, i) => {
      const best = i === 0;
      h += `<div class="copy-variant ${best ? 'best' : ''}">
        <div class="cv-meta">
          ${best ? '<span class="tag hot">推荐</span>' : ''}
          ${Object.entries(v.dim_labels || {}).map(([k, val]) =>
            `<span class="tag">${esc(val)}</span>`).join('')}
          ${v.weight && v.weight !== 1 ? `<span class="tag">历史表现 ${esc(v.weight)}</span>` : ''}
        </div>
        <div class="cv-text">${esc(v.text)}</div>
        <div class="cv-actions">
          <button class="btn sm primary" onclick="copyText(${JSON.stringify(v.text).replace(/"/g, '&quot;')}, '文案已复制，去微信粘贴')">复制这段</button>
          <button class="btn sm" onclick="rate('${esc(rec.run_id)}', ${i}, 1)">👍 好</button>
          <button class="btn sm" onclick="rate('${esc(rec.run_id)}', ${i}, 0)">👎 不好</button>
        </div>
      </div>`;
    });
    h += `</div>`;
  }

  /* 步骤明细 */
  if ((rec.steps || []).length) {
    h += `<div class="sec"><div class="sec-title">执行明细</div><div class="meta-row">` +
      rec.steps.map(s => `<span class="pill ${s.ok ? 'ok' : (s.skipped ? 'warn' : 'bad')}">${
        esc(s.step_id)} ${s.ok ? '✓' : (s.skipped ? '跳过' : '✗')}${
        s.degrade ? ' (降级)' : ''}</span>`).join('') + `</div></div>`;
  }

  box.className = '';
  box.innerHTML = h || '<div class="result-empty">没有产出</div>';
}

window.copyText = async (t, msg) => {
  try {
    await navigator.clipboard.writeText(t);
    toast(msg || '已复制', 'ok');
  } catch (e) {
    const ta = document.createElement('textarea');
    ta.value = t; document.body.appendChild(ta); ta.select();
    document.execCommand('copy'); ta.remove();
    toast(msg || '已复制', 'ok');
  }
};

window.rate = async (runId, idx, rating) => {
  try {
    const o = (await api('/api/runs/' + runId + '?tenant=' + TENANT)).outputs || {};
    const v = (o.copy_variants || [])[idx];
    if (!v) { toast('找不到对应变体', 'err'); return; }
    const aid = 'art_' + Date.now().toString(36);
    await api('/api/artifacts/rate', { method: 'POST', body: JSON.stringify({ tenant: TENANT, rating, artifact_id: aid }) })
      .catch(() => {});
    toast(rating ? '👍 已记下，这个写法会优先用' : '👎 已记下，会少用这类');
  } catch (e) { toast(e.message, 'err'); }
};

/* ── 智能体 ── */
async function loadAgents() {
  const d = await api('/api/agents');
  $('#agentList').innerHTML = d.agents.map(a => `
    <div class="agent-card">
      <h3>${esc(a.name)} <span class="pill ${a.status === 'ready' ? 'ok' : 'bad'}">${esc(a.status)}</span></h3>
      <p>${esc(a.desc || '')}</p>
      <div class="meta-row">
        <span class="pill">id: ${esc(a.id)}</span>
        <span class="pill">${a.pipeline.length} 个环节</span>
        <span class="pill">${a.gates.length} 道闸门</span>
        ${a.human_confirm ? '<span class="pill warn">人工确认</span>' : ''}
      </div>
      ${a.issues && a.issues.length ? `<div class="meta-row" style="margin-top:6px">
        ${a.issues.map(i => `<span class="pill bad">${esc(i)}</span>`).join('')}</div>` : ''}
    </div>`).join('') || '<p class="hint">还没有智能体</p>';
}

/* ── 能力 ── */
/* ⭐ 能力目录 → 按「经营环节」分组（2026-11-24 用户指正后重构）
   原来按技术分类（文案/海报/生图…）→ 商家看不懂、也看不出缺什么
   现在按商家的一天分组 → 一眼知道「这个环节有没有工具、需不需要买包」 */
const STAGE_MAP = [
  ['① 获客引流', ['common.channel_attribution']],
  ['② 成交转化', ['ops.quote', 'ops.cashier', 'ops.promotion']],
  ['③ 交付履约', ['ops.inventory', 'ops.delivery']],
  ['④ 复购留存', ['common.repurchase', 'common.customer_insight']],
  ['⑤ 客户资产', ['crm.profile', 'crm.tags', 'crm.handover']],
  ['⑥ 人员产能', ['ops.schedule', 'ops.commission']],
  ['⑦ 风控合规', ['compliance.preflight', 'risk.complaint',
                 'risk.qualification']],
  ['⑧ 经营决策', ['ops.daily_report', 'ops.cashflow', 'ops.anomaly']],
  ['⑨ 内容生产（社群维护）',
   ['copywriting.build_facts', 'copywriting.variant_copy',
    'poster.layered_poster', 'poster.extract_text',
    'image_gen.background', 'image_gen.info']],
  ['⑩ 数据采集（只读）',
   ['collector.group_read', 'collector.parse_orders',
    'collector.to_clipboard', 'common.order_parse',
    'common.broadcast_quota']],
  ['⑪ 行业专属能力',
   ['fresh.', 'catering.', 'beauty.', 'retail.', 'bakery.', 'fitness.',
    'pet.', 'auto.', 'parenting.', 'homestay.', 'training.']],
];

async function loadCaps() {
  const d = await api('/api/capabilities');
  const caps = d.capabilities || [];
  const used = new Set();
  let html = '';

  for (const [stage, prefixes] of STAGE_MAP) {
    const items = caps.filter(c => {
      for (const p of prefixes) {
        if (c.id.startsWith(p)) { used.add(c.id); return true; }
      }
      return false;
    });
    if (!items.length) continue;
    const ind = stage.includes('行业');
    html += `<div class="stage-block">
      <h3 class="stage-title">${esc(stage)}
        <span class="stage-count">${items.length} 个能力</span>
        ${ind ? '<span class="pill warn">需购买对应行业包</span>' : ''}
      </h3>
      <div class="cap-list">` + items.map(c => `
        <div class="cap-card">
          <h4>${esc(c.name)}
            <span class="pill ${c.status === 'ready' ? 'ok' : 'warn'}">${esc(c.status)}</span></h4>
          <p>${esc(c.desc || '')}</p>
          <details class="cap-tech">
            <summary>技术信息</summary>
            <div class="meta-row">
              <span class="pill">${esc(c.id)}</span>
              ${c.inputs.map(i => `<span class="pill">入 ${esc(i)}</span>`).join('')}
              ${c.outputs.map(o => `<span class="pill">出 ${esc(o)}</span>`).join('')}
            </div>
          </details>
          ${c.unavailable_reason ? `<div class="meta-row" style="margin-top:6px"><span class="pill warn">${esc(c.unavailable_reason)}</span></div>` : ''}
        </div>`).join('') + '</div></div>';
  }

  // 未归类的
  const rest = caps.filter(c => !used.has(c.id));
  if (rest.length) {
    html += `<div class="stage-block"><h3 class="stage-title">其他
      <span class="stage-count">${rest.length} 个</span></h3><div class="cap-list">`
      + rest.map(c => `<div class="cap-card"><h4>${esc(c.name)}</h4>
        <p>${esc(c.desc || '')}</p></div>`).join('') + '</div></div>';
  }

  $('#capList').innerHTML = html;
}

/* ── 闸门 ── */
async function loadGates() {
  const d = await api('/api/gates');
  $('#gateList').innerHTML = d.gates.map(g => `
    <div class="gate-card ${g.severity === 'warn' ? 'warn-only' : ''}">
      <h3>${esc(g.name)}
        <span class="pill ${g.severity === 'block' ? 'bad' : 'warn'}">${g.severity === 'block' ? '拦下' : '提示'}</span></h3>
      <p>${esc(g.desc || '')}</p>
      <div class="gate-law">${esc(g.law)}</div>
    </div>`).join('');
}

/* ── 知识库 ── */
async function loadKb() {
  const d = await api('/api/knowledge/docs?tenant=' + TENANT);
  $('#kbList').innerHTML = d.docs.map(x => `
    <div class="kb-row">
      <div class="kb-main">
        <div class="kb-key">${esc(x.key)}</div>
        <div class="kb-val">${esc(x.value)}</div>
      </div>
      <span class="pill">${esc(x.category)}</span>
      <button class="btn sm" onclick="delDoc('${esc(x.id)}')">删</button>
    </div>`).join('') || '<p class="hint">还没有录入。填了产地/分级/售后，平台出稿就有依据，不会编。</p>';

  const s = await api('/api/knowledge/scores?tenant=' + TENANT);
  $('#scoreList').innerHTML = s.scores.map(x => `
    <div class="score-row">
      <div class="kb-main">
        <div class="kb-key">${esc(Object.values(x.dims || {}).join(' / ') || x.dim_key)}</div>
        <div class="kb-val">好 ${x.good} · 不好 ${x.bad}${x.rate != null ? ` · 胜率 ${(x.rate * 100).toFixed(0)}%` : ''}</div>
      </div>
    </div>`).join('') || '<p class="hint">还没有反馈。生成后点「好/不好」，这里会积累。</p>';
}

$('#btnKbSave').onclick = async () => {
  const key = $('#kbKey').value.trim();
  const value = $('#kbValue').value.trim();
  if (!key) { toast('名称要填', 'err'); return; }
  await api('/api/knowledge/docs', {
    method: 'POST',
    body: JSON.stringify({ tenant: TENANT, category: $('#kbCat').value, key, value }),
  });
  $('#kbKey').value = ''; $('#kbValue').value = '';
  toast('已保存', 'ok'); loadKb();
};

window.delDoc = async (id) => {
  await api('/api/knowledge/docs/' + id + '?tenant=' + TENANT, { method: 'DELETE' });
  toast('已删除', 'ok'); loadKb();
};

/* ── 运行记录 ── */
async function loadRuns() {
  const d = await api('/api/runs?tenant=' + TENANT);
  $('#runList').innerHTML = d.runs.map(r => `
    <div class="run-row">
      <div class="run-main">
        <div class="kb-key">${esc(r.agent_id)} · ${esc(r.status)}</div>
        <div class="run-id">${esc(r.run_id)} · ${(r.duration || 0).toFixed(1)}s · ${r.cost_yuan || 0} 元</div>
      </div>
      <span class="pill ${r.status === 'done' ? 'ok' : (r.status === 'blocked' ? 'bad' : 'warn')}">${esc(r.status)}</span>
      <button class="btn sm" onclick="showRun('${esc(r.run_id)}')">查看</button>
    </div>`).join('') || '<p class="hint">还没有运行记录</p>';
}

window.showRun = async (id) => {
  const r = await api('/api/runs/' + id + '?tenant=' + TENANT);
  const box = $('#result');
  box.className = '';
  box.innerHTML = `<div class="sec"><div class="sec-title">运行 ${esc(r.run_id)}</div>
    <pre class="compliance">${esc(JSON.stringify(r, null, 2))}</pre></div>`;
  $$('.tab').forEach(x => x.classList.remove('active'));
  $$('.view').forEach(x => x.classList.remove('active'));
  $('.tab[data-tab="work"]').classList.add('active');
  $('#view-work').classList.add('active');
};

/* ── 设置 ── */
async function loadSettings() {
  const d = await api('/api/settings');
  $('#channelList').innerHTML = (d.channels || []).map(c => `
    <div class="cap-card" style="margin-bottom:8px">
      <h3>${esc(c.name)}
        <span class="pill ${c.available ? 'ok' : 'warn'}">${c.available ? '可用' : '未配置'}</span></h3>
      <p>${esc(c.note || '')}</p>
      <div class="meta-row"><span class="pill">${esc(c.price || '')}</span></div>
    </div>`).join('');
  const k = d.keys || {};
  if (k.ARK_API_KEY && k.ARK_API_KEY.set) $('#keyArk').placeholder = '已保存 ' + k.ARK_API_KEY.masked;
  // ⭐ 顶栏改成商家能懂的说法（2026-11-24）
  //    原来「生图通道 未配置」—— 商家不知道"生图通道"是什么
  //    → 「海报背景图」+ 状态说明
  const chip = $('#chipChannels');
  const ark = (d.channels || []).find(c => c.id === 'ark');
  const free = (d.channels || []).find(c => c.id === 'pollinations');
  if (chip) {
    if (ark && ark.available) {
      chip.textContent = '高清背景图 已就绪';
      chip.className = 'chip on';
    } else if (free && free.available) {
      chip.textContent = '背景图 免费可用';
      chip.className = 'chip on';
    } else {
      chip.textContent = '背景图 未配置';
      chip.className = 'chip off';
    }
    chip.title = '只影响海报的背景图，不影响出文案。';
  }
}
  // ⭐ PWA 版本（2026-11-26）
  loadPwaVersion();


$('#btnSaveKeys').onclick = async () => {
  const keys = {};
  if ($('#keyArk').value.trim()) keys.ARK_API_KEY = $('#keyArk').value.trim();
  if ($('#keyAk').value.trim()) keys.ARK_ACCESS_KEY = $('#keyAk').value.trim();
  if ($('#keySk').value.trim()) keys.ARK_SECRET_KEY = $('#keySk').value.trim();
  if (!Object.keys(keys).length) { toast('没填任何 key', 'err'); return; }
  await api('/api/settings/keys', { method: 'POST', body: JSON.stringify({ keys }) });
  $('#keyArk').value = ''; $('#keyAk').value = ''; $('#keySk').value = '';
  $('#keyLog').textContent = '已保存到本机 07_知识库/settings.json';
  toast('已保存', 'ok'); loadSettings();
};

$('#btnReload').onclick = async () => {
  const d = await api('/api/agents/reload', { method: 'POST' });
  toast(`重载完成：智能体 ${d.agents.loaded} / 能力 ${d.capabilities.loaded}`, 'ok');
  

};

/* ══════════════════════════════════════════════════════════
   商业化：订阅与额度
   ══════════════════════════════════════════════════════════ */
const QUOTA_LABEL = {
  'quota.runs_month': '每月生成次数',
  'quota.ai_images_month': '每月 AI 背景图',
  'quota.api_calls_day': '每日 API 调用',
  'quota.stores': '门店数',
  'quota.knowledge_docs': '知识库条数上限',
};

const FEATURE_LABEL = {
  'feat.run_basic': '跑智能体', 'feat.poster': '生成海报',
  'feat.copywriting': '文案变体', 'feat.compliance': '合规检查',
  'feat.knowledge': '知识库', 'feat.feedback': '效果反馈',
  'feat.export': '导出', 'feat.ai_image': 'AI 背景图',
  'feat.ai_image_hd': '高清生图', 'feat.collector': '只读采集',
  'feat.insight': '经营洞察', 'feat.multi_agent': '多智能体',
  'feat.brand_kit': '品牌知识', 'feat.open_api': '开放 API',
  'feat.plugin_sdk': '插件 SDK', 'feat.batch': '批量任务',
  'feat.multi_store': '多门店', 'feat.backup': '备份恢复',
  'feat.priority_support': '优先支持',
  // ⭐ 品牌定制包（2026-11-25 P1）
  'feat.template_editor': '自定义模板', 'feat.custom_fields': '自定义表单',
  'feat.industry_pack': '行业包全开',
};

let BILLING = null;

async function loadBilling() {
  const d = await api('/api/billing/subscription?tenant=' + encodeURIComponent(TENANT));
  BILLING = d;

  $('#planName').textContent = d.plan_name || '—';
  $('#planSummary').textContent = d.plan_summary || '';

  const days = $('#planDays');
  if (d.days_left != null) {
    days.textContent = '还剩 ' + d.days_left + ' 天';
    days.className = 'chip on';
  } else if (d.plan === 'free') {
    days.textContent = '免费版 · 永久有效';
    days.className = 'chip on';
  } else {
    days.textContent = '已过期';
    days.className = 'chip off';
  }

  // 过期提示
  const note = $('#planNote');
  if (d.current_plan_expired) {
    note.className = 'notice err';
    note.innerHTML = '原订阅已过期，已自动回到<strong>免费版</strong>。' +
      '基础功能（文案 / 海报 / 合规 / 知识库）继续可用，' +
      '重新激活授权即可恢复。';
    note.classList.remove('hidden');
  } else { note.classList.add('hidden'); }

  // 配额条
  const qbox = $('#quotaBox');
  const qs = d.quotas || {};
  const rows = Object.keys(qs).map(k => {
    const q = qs[k];
    const lim = q.limit;
    const used = q.used || 0;
    const pct = lim ? Math.min(100, Math.round(used / lim * 100)) : 0;
    let cls = 'quota-fill';
    if (!lim) cls += ' none';
    else if (used >= lim) cls += ' full';
    else if (pct >= 80) cls += ' warn';
    const num = lim == null
      ? used + ' 次 · 不限'
      : used + ' / ' + lim + '（剩 ' + (q.remaining != null ? q.remaining : 0) + '）';
    return `<div class="quota-row">
      <span class="quota-name">${esc(QUOTA_LABEL[k] || k)}</span>
      <span class="quota-num">${esc(num)}</span>
      <span class="quota-bar"><span class="${cls}" style="width:${lim ? pct : 0}%"></span></span>
    </div>`;
  }).join('');
  qbox.innerHTML = rows || '<p class="hint">本档位无数量限制</p>';

  // 档位列表
  const feats = d.features || {};
  const list = (d.available_plans || []).map(p => {
    const isCur = p.id === d.plan;
    const pf = p.features || {};
    const keys = Object.keys(FEATURE_LABEL);
    const chips = keys.map(k => {
      const on = !!pf[k];
      const cur = !!feats[k];
      const mark = on ? (cur ? '✅' : '○') : '·';
      return `<li class="${on ? 'on' : ''}" title="${esc(FEATURE_LABEL[k])}">${mark} ${esc(FEATURE_LABEL[k])}</li>`;
    }).join('');
    return `<div class="plan-item ${isCur ? 'current' : ''}">
      <div class="plan-item-head">
        <strong>${esc(p.name)}</strong>
        <span class="plan-price">${esc(p.price_hint || '')}</span>
      </div>
      <p class="plan-desc">${esc(p.summary || '')}</p>
      <ul class="plan-feats">${chips}</ul>
      ${isCur ? '<div class="pack-owned">✓ 当前档位</div>'
               : '<p class="hint">联系平台方开通，或在「激活授权」粘贴授权码</p>'}
    </div>`;
  }).join('');
  $('#planList').innerHTML = list;

  // 开放 API 区
  const hasApi = !!feats['feat.open_api'];
  $('#apiLocked').classList.toggle('hidden', hasApi);
  $('#apiOpen').classList.toggle('hidden', !hasApi);
  if (hasApi) loadKeys();
}

async function loadKeys() {
  const d = await api('/api/openapi/keys?tenant=' + encodeURIComponent(TENANT));
  const keys = d.keys || [];
  $('#keyList').innerHTML = keys.length ? keys.map(k => `
    <div class="key-item">
      <div>
        <code>${esc(k.display)}</code>
        <div class="muted">${esc(k.name)} · ${k.revoked ? '已吊销' : '生效中'} ·
          最近使用 ${k.last_used_at ? new Date(k.last_used_at * 1000).toLocaleString('zh-CN') : '从未'}</div>
      </div>
      <button class="btn ghost sm" data-revoke="${esc(k.id)}">吊销</button>
    </div>`).join('')
    : '<p class="hint">还没有密钥。生成一个给开发者接入用。</p>';

  $('#keyList').querySelectorAll('[data-revoke]').forEach(b => {
    b.onclick = async () => {
      if (!confirm('吊销后这个密钥立刻失效，确定？')) return;
      await api('/api/openapi/keys/revoke', {
        method: 'POST',
        body: JSON.stringify({ tenant: TENANT, id: b.dataset.revoke }),
      });
      toast('已吊销', 'ok'); loadKeys();
    };
  });

  const chip = $('#chipQuota');
  if (chip && d.quota_day) {
    const used = d.calls_today || 0;
    chip.title = '今日 API 调用 ' + used + ' / ' + d.quota_day;
  }
}

$('#btnNewKey').onclick = async () => {
  const name = $('#inKeyName').value.trim() || '默认';
  const r = await api('/api/openapi/keys', {
    method: 'POST',
    body: JSON.stringify({ tenant: TENANT, name }),
  });
  if (r.error) { toast(r.error, 'err'); return; }
  $('#inKeyName').value = '';
  toast('已生成，明文只显示这一次', 'ok');
  const box = $('#keyList');
  box.insertAdjacentHTML('afterbegin',
    `<div class="key-secret"><strong>请立刻复制保存，之后不再显示：</strong><br>${esc(r.key)}</div>`);
  loadKeys();
};

$('#btnActivate').onclick = async () => {
  const code = $('#inLicense').value.trim();
  if (!code) { toast('请先粘贴授权码', 'err'); return; }
  const r = await api('/api/billing/license', {
    method: 'POST',
    body: JSON.stringify({ tenant: TENANT, license: code }),
  });
  const msg = $('#licenseMsg');
  if (r.ok) {
    msg.className = 'notice ok';
    msg.innerHTML = `✅ 激活成功：<strong>${esc(r.plan)}</strong>` +
      (r.shop_name ? ` · ${esc(r.shop_name)}` : '') +
      (r.expires_at ? ` · 到期 ${new Date(r.expires_at * 1000).toLocaleDateString('zh-CN')}` : '');
    msg.classList.remove('hidden');
    $('#inLicense').value = '';
    toast('激活成功', 'ok');
    loadBilling();
  } else {
    msg.className = 'notice err';
    msg.textContent = '❌ ' + (r.error || '激活失败');
    msg.classList.remove('hidden');
  }
};

/* ══════════════════════════════════════════════════════════
   商业化：行业功能包
   ══════════════════════════════════════════════════════════ */
async function loadPacks() {
  const [pl, pk] = await Promise.all([
    api('/api/plugins'), api('/api/packs'),
  ]);

  const plugins = pl.plugins || [];
  $('#pluginList').innerHTML = plugins.length ? plugins.map(p => `
    <div class="pack-item">
      <div class="pack-head">
        <span class="pack-icon">${esc(p.icon || (p.source === 'builtin' ? '🧩' : '🔌'))}</span>
        <strong>${esc(p.name)}</strong>
        <span class="pack-tag">${esc(p.source)}</span>
        ${p.error ? '<span class="pack-tag" style="color:#d9534f">加载出错</span>' : ''}
      </div>
      <p>${esc(p.summary || '')}</p>
      ${p.error ? `<pre class="code" style="color:#d9534f">${esc(p.error)}</pre>` : ''}
      ${p.capabilities && p.capabilities.length
        ? `<div class="pack-tags">${p.capabilities.map(c =>
            `<span class="pack-tag">${esc(c)}</span>`).join('')}</div>` : ''}
    </div>`).join('')
    : '<p class="hint">没有插件</p>';

  const owned = pk.owned || {};
  const cat = pk.catalog || [];
  $('#packList').innerHTML = cat.length ? cat.map(p => {
    const isOwned = !!owned[p.id];
    return `<div class="pack-item ${isOwned ? 'owned' : ''}">
      <div class="pack-head">
        <span class="pack-icon">${esc(p.icon || '🧰')}</span>
        <strong>${esc(p.name)}</strong>
        <span class="pack-price">${esc(p.price_hint || '')}</span>
      </div>
      ${p.detail ? `<p>${esc(p.detail).replace(/\n/g, '<br>')}</p>`
                 : `<p>${esc(p.summary || '')}</p>`}
      <div class="pack-tags">${(p.tags || []).map(t =>
        `<span class="pack-tag">${esc(t)}</span>`).join('')}</div>
      <div class="pack-actions">
        ${isOwned
          ? `<span class="pack-owned">✓ 已启用</span>
             <button class="btn ghost sm" data-unbuy="${esc(p.id)}">停用</button>`
          : `<button class="btn primary sm" data-buy="${esc(p.id)}">开通并启用</button>`}
      </div>
    </div>`;
  }).join('')
    : '<p class="hint">暂无可售行业包。平台方发布后会出现在这里，可单独购买。</p>';

  $('#packList').querySelectorAll('[data-buy]').forEach(b => {
    b.onclick = async () => {
      // ⛔ 必须 try/catch —— api() 在 403 时会抛
      //    （2026-11-25 实测：不 catch → 未捕获 rejection → 商家点了没反应）
      try {
        const r = await api('/api/packs/own', {
          method: 'POST',
          body: JSON.stringify({ tenant: TENANT, pack_id: b.dataset.buy }),
        });
        // ⛔ 付费墙在服务端 → 前端只负责把话说明白
        if (r.need_upgrade) {
          toast(r.error || '当前套餐暂不支持这个行业包，需要升级套餐', 'err');
          return;
        }
        if (r.error) { toast(r.error, 'err'); return; }
        toast('已启用', 'ok');
        loadPacks(); loadBilling();
      } catch (e) {
        // ⛔ 403 → 付费墙；其它 → 通用错误
        toast(parseApiError(e, '开通失败，请稍后再试'), 'err');
      }
    };
  });

  // ⭐ 停用（解绑）—— 技能不再路由，历史溯源保留
  $('#packList').querySelectorAll('[data-unbuy]').forEach(b => {
    b.onclick = async () => {
      try {
        const r = await api('/api/packs/own', {
          method: 'POST',
          body: JSON.stringify({ tenant: TENANT, pack_id: b.dataset.unbuy,
                                action: 'unown' }),
        });
        if (r.error) { toast(r.error, 'err'); return; }
        toast('已停用（历史记录仍可追溯）', 'ok');
        loadPacks();
      } catch (e) {
        toast(parseApiError(e, '停用失败'), 'err');
      }
    };
  });

  const feats = (BILLING && BILLING.features) || {};
  const locked = !feats['feat.plugin_sdk'];
  $('#pluginLocal').className = locked ? 'notice' : 'notice ok';
  $('#pluginLocal').innerHTML = locked
    ? '自己写插件属于<strong>专业版</strong>功能。'
    : '✅ 专业版已解锁。把插件目录放到「%APPDATA%\\SocialGroupAI\\plugins\\」即可加载。';
}


/* ══════════════════════════════════════════════════════════
   模式切换：发内容 / 跑一天的经营
   ══════════════════════════════════════════════════════════ */
let WORK_MODE = 'content';

function setMode(m) {
  WORK_MODE = m;
  $$('.mode-btn').forEach(b =>
    b.classList.toggle('active', b.dataset.mode === m));
  // 内容模式的字段在 daily 模式下折叠（反之亦然）
  $('#contentFields').classList.toggle('hidden', m !== 'content');
  $('#dailyFields').classList.toggle('hidden', m !== 'daily');
  const btn = $('#btnRun');
  if (m === 'daily') {
    btn.textContent = '跑今天的经营';
  } else {
    btn.textContent = '生成文案 + 海报 + 合规报告';
  }
  $('#modeHint').innerHTML = m === 'daily'
    ? '「跑一天的经营」：把今天的订单、客户、库存贴进来（Excel 也行），<br>' +
      '平台算出该联系谁、该补什么货、账对不对、今天该做什么。<br>' +
      '<strong>全部本地计算，不花钱。</strong>'
    : '「发内容」：拍张照、填个价格，出文案和海报，适合发群。';
}

$$('.mode-btn').forEach(b => b.onclick = () => setMode(b.dataset.mode));

/* 每日经营数据输入：支持直接贴 JSON 或 CSV 风格 */
function parseDailyData() {
  const out = {};
  const grab = (id, name) => {
    const el = document.getElementById(id);
    if (!el) return;
    const v = (el.value || '').trim();
    if (!v) return;
    try {
      out[name] = JSON.parse(v);
    } catch (e) {
      // ⛔ 提示但不中断（让其他字段照常跑）
      toast(`${name} 不是合法 JSON，已跳过（其它数据照常用）`, 'err');
    }
  };
  grab('inDailyCustomers', 'customers');
  grab('inDailyOrders', 'orders');
  grab('inDailyStock', 'stock');
  grab('inDailyComplaints', 'complaints');
  grab('inDailyChannels', 'channels');
  grab('inDailyReceivables', 'receivables');
  grab('inDailySeries', 'series');
  return out;
}


/* ⭐ 每日经营结果渲染（2026-11-24 新增）
   ⭐ 设计原则：先说「今天该做什么」，再说数字
      —— 商家要的是行动，不是报表 */
function renderDailyResult(rec) {
  const o = rec.outputs || {};
  const box = $('#result');
  if (!box) { return; }

  const todos = o.todos || [];
  const metrics = o.metrics || {};
  const totals = o.totals || {};
  const shortage = o.shortage || [];
  const churn = o.churn || [];
  const grow = o.grow || [];
  const overdueRecv = o.overdue || [];
  const overdueComp = o.overdue_complaints || [];
  const expQuals = o.expiring || [];
  const anomalies = o.anomalies || [];
  const hints = o.hints || [];

  const prioMark = { '高': '🔴', '中': '🟡', '低': '🟢' };

  let h = '';

  /* ① 今日待办（最重要，放最上面） */
  h += `<div class="daily-top">
    <h3>今天该做什么 <span class="pill">${todos.length} 件事</span></h3>`;
  if (!todos.length) {
    h += '<p class="hint">暂时没有待办 —— 补上订单/客户/库存数据就能算出来。</p>';
  } else {
    h += '<ul class="todo-list">' + todos.map(t => `
      <li class="todo-item p-${esc(t.priority || '中')}">
        <span class="todo-prio">${prioMark[t.priority] || '·'}</span>
        <div><strong>${esc(t.action || '待办')}</strong>
        <div class="todo-detail">${esc(t.detail || '')}</div></div>
      </li>`).join('') + '</ul>';
  }
  h += '</div>';

  /* ② 一天的账 */
  h += `<div class="daily-metrics">
    <div class="dm"><span class="dm-n">${Number(metrics.revenue || totals.revenue || 0).toFixed(2)}</span><span class="dm-l">营业额</span></div>
    ${(metrics.has_cost || totals.has_cost) ? `
    <div class="dm"><span class="dm-n">${Number(metrics.profit || totals.profit || 0).toFixed(2)}</span><span class="dm-l">毛利</span></div>
    <div class="dm"><span class="dm-n">${Math.round((metrics.margin || totals.margin || 0) * 100)}%</span><span class="dm-l">毛利率</span></div>` : `
    <div class="dm dm-muted"><span class="dm-n">—</span><span class="dm-l">毛利（缺成本）</span></div>`}
    <div class="dm"><span class="dm-n">${metrics.orders || 0}</span><span class="dm-l">订单</span></div>
    <div class="dm"><span class="dm-n">${Number(totals.credit || 0).toFixed(2)}</span><span class="dm-l">赊账</span></div>
  </div>`;

  /* ③ 风险提醒 */
  const alerts = [];
  if (shortage.length) alerts.push('🔴 缺货：' + shortage.map(s => s.product).join('、'));
  if (overdueRecv.length) alerts.push('🔴 应收逾期：' + overdueRecv.length + ' 笔，共 ' +
    overdueRecv.reduce((a, b) => a + (b.amount || 0), 0).toFixed(2) + ' 元');
  if (overdueComp.length) alerts.push('🔴 客诉超时：' + overdueComp.length + ' 条');
  if (expQuals.length) alerts.push('🟡 证照将到期：' + expQuals.map(q => q.name).join('、'));
  if (anomalies.length) alerts.push('🟡 数据异常：' + anomalies.map(a => a.name).join('、'));
  if (alerts.length) {
    h += '<div class="daily-alerts">' + alerts.map(a =>
      `<div class="alert-line">${esc(a)}</div>`).join('') + '</div>';
  }

  /* ④ 该联系的客户 */
  if (churn.length || grow.length) {
    h += '<h3 class="daily-h3">该联系的客户</h3><div class="cust-list">';
    churn.forEach(c => {
      h += `<div class="cust-row churn"><strong>${esc(c.name || '')}</strong>
        <span>${Number(c.days_since || 0).toFixed(0)} 天没来了（该 ${c.cycle_days || 7} 天一次）</span>
        <button class="btn ghost sm" data-copy="${esc(c.name || '')}">复制称呼</button></div>`;
    });
    grow.forEach(c => {
      h += `<div class="cust-row grow"><strong>${esc(c.name || '')}</strong>
        <span>快到复购期了（${Number(c.days_since || 0).toFixed(0)} 天）</span>
        <button class="btn ghost sm" data-copy="${esc(c.name || '')}">复制称呼</button></div>`;
    });
    h += '</div>';
  }

  /* ⑤ 异常归因 */
  if (hints.length) {
    h += '<h3 class="daily-h3">异常与建议</h3><ul class="hint-list">' +
      hints.map(x => `<li>${esc(x)}</li>`).join('') + '</ul>';
  }

  /* ⑥ 催款话术（只生成不发送） */
  const scripts = o.scripts || [];
  if (scripts.length) {
    h += '<h3 class="daily-h3">催款话术（复制去用，平台不替你发）</h3>' +
      scripts.map(s => `<div class="script-box">${esc(s.text || '')}</div>`).join('');
  }

  box.innerHTML = h;

  box.querySelectorAll('[data-copy]').forEach(b => {
    b.onclick = async () => {
      try {
        await navigator.clipboard.writeText(b.dataset.copy);
        toast('已复制', 'ok');
      } catch (e) { toast('复制失败', 'err'); }
    };
  });
}


/* ══════════════════════════════════════════════════════════
   一键导入（2026-11-24）
   ⭐ 目标：商家**不用填 JSON**，用他已经有的东西
   ══════════════════════════════════════════════════════════ */
const IMPORT_STATE = { orders: [], customers: [], stock: [] };

$$('.imp-tab').forEach(b => b.onclick = () => {
  $$('.imp-tab').forEach(x => x.classList.toggle('active', x === b));
  $('#impGroup').classList.toggle('hidden', b.dataset.imp !== 'group');
  $('#impTable').classList.toggle('hidden', b.dataset.imp !== 'table');
});

/* 解析微信群接龙 */
$('#btnParseGroup').onclick = async () => {
  const text = $('#inGroupText').value.trim();
  if (!text) { toast('先把接龙内容粘进来', 'err'); return; }
  const box = $('#groupResult');
  box.innerHTML = '<div class="imp-busy">解析中…</div>';
  try {
    const rec = await api('/api/agents/import_ops/run', {
      method: 'POST',
      body: JSON.stringify({ tenant: TENANT,
        inputs: { text, products: PRICE_LIST } }),
    });
    const o = rec.outputs || {};
    const orders = o.group_orders || o.orders || [];
    IMPORT_STATE.orders = orders;
    let h = `<div class="imp-ok">✅ 认出 <strong>${orders.length}</strong> 条订单`
      + (o.buyers ? ` · <strong>${o.buyers.length}</strong> 位群友` : '')
      + `</div>`;
    if (orders.length) {
      h += '<table class="imp-table"><thead><tr><th>群友</th><th>商品</th>'
        + '<th>数量</th><th>单价</th><th>金额</th></tr></thead><tbody>'
        + orders.map(o2 => `<tr><td>${esc(o2.buyer || '—')}</td>
          <td>${esc(o2.product || '')}${o2.need_confirm
            ? ' <span class="pill warn">需确认</span>' : ''}</td>
          <td>${esc(o2.qty || '')}${esc(o2.unit || '')}</td>
          <td>${o2.price != null ? esc(o2.price) : '—'}</td>
          <td>${o2.amount ? esc(o2.amount) : '—'}</td></tr>`).join('')
        + '</tbody></table>';
      const sum = orders.reduce((a, b) => a + (b.amount || 0), 0);
      h += `<div class="imp-sum">合计 <strong>${sum.toFixed(2)}</strong> 元
        <button class="btn primary sm" id="btnUseOrders">用这些订单跑今天的经营</button></div>`;
    }
    if ((o.unparsed || []).length) {
      h += '<div class="imp-warn">这几行没看懂（已跳过）：<br>'
        + o.unparsed.map(x => '· ' + esc(x)).join('<br>') + '</div>';
    }
    box.innerHTML = h;
    const useBtn = $('#btnUseOrders');
    if (useBtn) {
      useBtn.onclick = async () => {
        await runDailyWithImported();
      };
    }
    toast('解析完成', 'ok');
  } catch (e) {
    box.innerHTML = '<div class="imp-err">解析失败：' + esc(e.message) + '</div>';
    toast('解析失败', 'err');
  }
};

/* 识别收银表格 */
$('#btnParseTable').onclick = async () => {
  const csv = $('#inTableText').value.trim();
  if (!csv) { toast('先把表格内容粘进来', 'err'); return; }
  const box = $('#tableResult');
  box.innerHTML = '<div class="imp-busy">识别中…</div>';
  try {
    const rec = await api('/api/agents/import_ops/run', {
      method: 'POST',
      body: JSON.stringify({ tenant: TENANT,
        inputs: { csv_text: csv, products: PRICE_LIST } }),
    });
    const o = rec.outputs || {};
    const rows = o.orders || [];
    IMPORT_STATE.orders = rows;
    IMPORT_STATE.customers = o.customers || [];
    let h = `<div class="imp-ok">✅ 认出 <strong>${rows.length}</strong> 条订单`
      + ` · <strong>${(o.customers || []).length}</strong> 位客户</div>`;
    if (rows.length) {
      h += '<table class="imp-table"><thead><tr><th>客户</th><th>商品</th>'
        + '<th>数量</th><th>金额</th><th>渠道</th><th>收款</th></tr></thead><tbody>'
        + rows.map(o2 => `<tr><td>${esc(o2.customer || '—')}</td>
          <td>${esc(o2.product || '')}</td>
          <td>${esc(o2.qty || '')}</td>
          <td>${esc(o2.amount || '—')}</td>
          <td>${esc(o2.channel || '—')}</td>
          <td>${o2.paid ? '已付' : '<span class="pill warn">赊账</span>'}</td></tr>`).join('')
        + '</tbody></table>';
      h += '<div class="imp-sum"><button class="btn primary sm" id="btnUseTable">'
        + '用这些数据跑今天的经营</button></div>';
    }
    if ((o.issues || []).length) {
      h += '<div class="imp-warn">注意：<br>'
        + o.issues.map(x => '· ' + esc(x)).join('<br>') + '</div>';
    }
    box.innerHTML = h;
    const useBtn = $('#btnUseTable');
    if (useBtn) { useBtn.onclick = async () => { await runDailyWithImported(); }; }
    toast('识别完成', 'ok');
  } catch (e) {
    box.innerHTML = '<div class="imp-err">识别失败：' + esc(e.message) + '</div>';
    toast('识别失败', 'err');
  }
};

/* 用导入的数据直接跑「今天的经营」 */
async function runDailyWithImported() {
  const inputs = parseDailyData();
  inputs.tenant = TENANT;
  if (IMPORT_STATE.orders.length) {
    inputs.orders = IMPORT_STATE.orders;
    delete inputs.inDailyOrders;
  }
  if (IMPORT_STATE.customers && IMPORT_STATE.customers.length) {
    inputs.customers = IMPORT_STATE.customers;
    delete inputs.inDailyCustomers;
  }
  const log = $('#runLog');
  log.textContent = '用导入的数据计算中…';
  try {
    const rec = await api('/api/agents/daily_ops/run', {
      method: 'POST', body: JSON.stringify({ tenant: TENANT, inputs }),
    });
    const steps = (rec.steps || []).filter(s => s.ok).length;
    log.textContent = `状态：${rec.status}  跑了 ${steps} 个环节  `
      + `耗时 ${(rec.duration || 0).toFixed(1)}s  成本 ${rec.cost_yuan || 0} 元`;
    renderDailyResult(rec);
    toast(rec.status === 'done' ? '算完了' : '部分环节没数据',
      rec.status === 'done' ? 'ok' : 'err');
    $('#result').scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (e) {
    log.textContent = '错误：' + e.message;
    toast('错误：' + e.message, 'err');
  }
}


/* ══════════════════════════════════════════════════════════
   商品价目表（商家填一次 → 之后接龙/表格自动算金额）
   ⭐ 2026-11-24 实测发现：接龙解析出来了但金额全是 0
      → 商家每次手动补 → 又一次劝退
   ══════════════════════════════════════════════════════════ */
let PRICE_LIST = [];

function renderPriceList() {
  const box = $('#priceListRows');
  if (!box) return;
  if (!PRICE_LIST.length) {
    box.innerHTML = '<div class="hint">还没有商品。不填也能用（只是金额算不出来）。</div>';
    return;
  }
  box.innerHTML = PRICE_LIST.map((p, i) =>
    `<div class="pl-row">
      <span class="pl-name">${esc(p.name)}</span>
      <span class="pl-price">${esc(p.price)} 元${esc(p.unit || '')}</span>
      <button class="pl-del" data-del="${i}" title="删除">×</button>
    </div>`).join('');
  box.querySelectorAll('[data-del]').forEach(b => {
    b.onclick = async () => {
      PRICE_LIST.splice(parseInt(b.dataset.del, 10), 1);
      renderPriceList();
      await savePriceList();
    };
  });
}

async function savePriceList() {
  try {
    await api('/api/settings/products', {
      method: 'POST',
      body: JSON.stringify({ products: PRICE_LIST }),
    });
    const el = $('#priceListSaved');
    if (el) el.textContent = '✅ 已保存（下次打开还在）';
    renderPriceList();
  } catch (e) {
    const el = $('#priceListSaved');
    if (el) el.textContent = '保存失败：' + e.message;
  }
}

async function loadPriceList() {
  try {
    const d = await api('/api/settings');
    PRICE_LIST = d.products || [];
    renderPriceList();
  } catch (e) { /* 没有就算了 */ }
}

$('#btnAddProduct').onclick = async () => {
  const name = $('#inPlName').value.trim();
  const price = $('#inPlPrice').value.trim();
  const unit = $('#inPlUnit').value.trim();
  if (!name) { toast('填商品名', 'err'); return; }
  const p = parseFloat(price);
  if (isNaN(p)) { toast('单价要填数字', 'err'); return; }
  PRICE_LIST.push({ name, price: p, unit });
  $('#inPlName').value = ''; $('#inPlPrice').value = ''; $('#inPlUnit').value = '';
  renderPriceList();
  await savePriceList();
};


/* ══════════════════════════════════════════════════════════
   自动埋点（2026-11-24）
   ⭐ 平台方在「实时监控终端」能实时看到用户在点啥
   ⛔ 只记「点了什么」，不记照片/价格/客户信息
   ══════════════════════════════════════════════════════════ */
const TELEMETRY_QUEUE = [];
let TELEMETRY_FLUSH_TIMER = null;

function trackEvent(name, kind = 'click', ok = true, detail = '', meta = {}) {
  TELEMETRY_QUEUE.push({
    kind, name, ok, detail: String(detail || '').slice(0, 400),
    tenant: TENANT, meta,
  });
  // 批量攒 1 秒再发，避免高频点击打爆请求
  if (!TELEMETRY_FLUSH_TIMER) {
    TELEMETRY_FLUSH_TIMER = setTimeout(flushTelemetry, 1000);
  }
}

async function flushTelemetry() {
  TELEMETRY_FLUSH_TIMER = null;
  if (!TELEMETRY_QUEUE.length) return;
  const items = TELEMETRY_QUEUE.splice(0, TELEMETRY_QUEUE.length);
  try {
    await fetch('/api/telemetry/track', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tenant: TENANT, events: items }),
    });
  } catch (e) {
    // 埋点失败不影响主流程（静默）
  }
}

/* 全局点击捕获：所有带 data-track / id 的元素自动埋点 */
document.addEventListener('click', (ev) => {
  const el = ev.target.closest('[data-track], .tab, .mode-btn, .imp-tab, button');
  if (!el) return;
  const name = el.dataset?.track
    || el.dataset?.tab
    || el.dataset?.mode
    || el.dataset?.imp
    || el.id
    || (el.textContent || '').trim().slice(0, 20);
  if (!name) return;
  trackEvent(name, 'click', true, '', {
    tag: el.tagName,
    cls: (el.className || '').toString().slice(0, 60),
  });
}, true);

/* 全局错误捕获 → 直接进监控终端 */
window.addEventListener('error', (ev) => {
  trackEvent('js_error', 'error', false,
    `${ev.message} @ ${ev.filename}:${ev.lineno}`,
    { message: ev.message, file: ev.filename, line: ev.lineno });
});
window.addEventListener('unhandledrejection', (ev) => {
  trackEvent('promise_reject', 'error', false,
    String(ev.reason && ev.reason.message || ev.reason).slice(0, 300));
});


/* ══════════════════════════════════════════════════════════
   反馈（2026-11-24）
   ⭐ 商家点一下「💬 反馈」→ 平台方在监控终端实时看到原话
   ══════════════════════════════════════════════════════════ */
function openFeedback() {
  const m = $('#feedbackMask');
  if (m) { m.hidden = false; $('#fbText').focus(); }
}
function closeFeedback() {
  const m = $('#feedbackMask');
  if (m) m.hidden = true;
  const t = $('#fbText');
  if (t) t.value = '';
}

const _fbBtn = $('#btnFeedback');
if (_fbBtn) _fbBtn.onclick = openFeedback;
const _fbCancel = $('#fbCancel');
if (_fbCancel) _fbCancel.onclick = closeFeedback;
const _fbMask = $('#feedbackMask');
if (_fbMask) _fbMask.onclick = (e) => {
  if (e.target === _fbMask) closeFeedback();
};
$$('.fb-chip').forEach(b => b.onclick = () => {
  const t = $('#fbText');
  t.value = t.value ? (t.value + ' ' + b.dataset.fb) : b.dataset.fb;
  t.focus();
});
const _fbSubmit = $('#fbSubmit');
if (_fbSubmit) _fbSubmit.onclick = async () => {
  const text = ($('#fbText').value || '').trim();
  if (!text) { toast('写一句再发吧', 'err'); return; }
  try {
    await api('/api/telemetry/feedback', {
      method: 'POST',
      body: JSON.stringify({ tenant: TENANT, text, kind: 'manual',
        meta: { page: (document.querySelector('.tab.active') || {}).dataset?.tab || '' } }),
    });
    if (window.trackEvent) trackEvent('feedback_submitted', 'feedback', true, text.slice(0, 100));
    closeFeedback();
    toast('收到了，谢谢！', 'ok');
  } catch (e) {
    toast('发送失败：' + e.message, 'err');
  }
};


/* ══════════════════════════════════════════════════════════
   问答入口（2026-11-24 · 封闭式智能体主入口）
   ⛔ 核心提示词要求：极简问答式，用户说需求 → 自动匹配
   ══════════════════════════════════════════════════════════ */
let CHAT_SESSION = '';

/* ── 气泡渲染 ── */
function chatBubble(who, html) {
  const log = $('#chatLog');
  if (!log) return;
  const d = document.createElement('div');
  d.className = 'chat-msg ' + (who === 'me' ? 'me' : 'bot');
  d.innerHTML = html;
  log.appendChild(d);
  log.scrollTop = log.scrollHeight;
  return d;
}

/* ── 服务清单渲染 ── */
function renderServices(groups, count) {
  const box = $('#svcList');
  const cc = $('#svcCount');
  if (cc) cc.textContent = count ? `（${count} 项）` : '';
  if (!box) return;
  if (!groups || !groups.length) {
    box.innerHTML = '<p class="hint">（服务清单读不到）</p>';
    return;
  }
  box.innerHTML = groups.map(g => `
    <div class="svc-group">
      <div class="svc-cat">${esc(g.category)}</div>
      ${g.items.map(it => `
        <div class="svc-item" data-sample="${esc(it.sample || it.name)}">
          <span class="svc-name">${esc(it.name)}</span>
          ${it.sample ? `<span class="svc-sample">${esc(it.sample)}</span>` : ''}
        </div>`).join('')}
    </div>`).join('');
  // ⭐ 点服务项目 → 直接把示例填进输入框（省打字）
  $$('.svc-item').forEach(el => {
    el.onclick = () => {
      const inp = $('#chatInput');
      if (inp) { inp.value = el.dataset.sample || ''; inp.focus(); }
    };
  });
}

/* ── 快捷入口 ── */
const QUICK = [
  '给我红富士苹果写条团购文案，29.9一箱',
  '今天该做什么',
  '帮我写口红推广文案，不要海报',
  '把群里的接龙帮我算成订单',
];
function renderQuick() {
  const box = $('#quickGrid');
  if (!box) return;
  box.innerHTML = QUICK.map(t =>
    `<button class="quick-btn">${esc(t)}</button>`).join('');
  $$('.quick-btn').forEach((b, i) => {
    b.onclick = () => {
      const inp = $('#chatInput');
      if (inp) { inp.value = QUICK[i]; inp.focus(); }
    };
  });
}

/* ── 发问 ── */
async function sendChat() {
  const inp = $('#chatInput');
  if (!inp) return;
  const text = inp.value.trim();
  if (!text) { toast('先说一句话吧', 'err'); return; }
  inp.value = '';
  chatBubble('me', esc(text));

  const thinking = chatBubble('bot', '<span class="typing">正在处理…</span>');
  const btn = $('#btnChat');
  if (btn) { btn.disabled = true; btn.textContent = '处理中…'; }

  try {
    const r = await api('/api/chat', {
      method: 'POST',
      body: JSON.stringify({ text, tenant: TENANT, session_id: CHAT_SESSION }),
    });
    if (thinking) thinking.remove();
    CHAT_SESSION = r.session_id || CHAT_SESSION;
    chatBubble('bot', renderChatReply(r));
    if (r.services && r.services.length) {
      // 未开发兜底时，后端已把清单放进 reply；这里不再重复渲染
    }
    loadHomeStats();
  } catch (e) {
    if (thinking) thinking.remove();
    chatBubble('bot', `<span class="chat-err">出错了：${esc(e.message)}<br>再试一次，或者点右上角「💬 反馈」告诉我们。</span>`);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '发送'; }
  }
}

/* ── 后端回复 → HTML ── */
function renderChatReply(r) {
  const st = r.status || '';
  let head = '';
  if (st === 'unmatched') {
    head = '<span class="chat-tag warn">还没开发</span>';
  } else if (st === 'out_of_scope') {
    head = '<span class="chat-tag dim">不在服务范围</span>';
  } else if (st === 'need_input') {
    head = '<span class="chat-tag info">还差点信息</span>';
  } else if (st === 'error') {
    head = '<span class="chat-tag err">出错了</span>';
  } else if (r.service) {
    head = `<span class="chat-tag ok">${esc(r.service.name)}</span>`;
  }
  let body = esc(r.reply || '');
  // ⛔ 后端文本里的换行要保留 → 转 <br>
  body = body.replace(/\n/g, '<br>');
  // ⛔⛔⛔ **后端 reply 已经包含文案和合规报告**（商家能直接看到）
  //    → 前端**不再重复渲染** extra 块
  //    → 否则同一段内容出现两遍（实测踩到：文案和合规各显示两次）
  //    → 保留 extra 逻辑仅用于「后端没塞进 reply 的产出」（比如将来加新形态）
  const outs = (r.run || {}).outputs || {};
  let extra = '';
  const alreadyInReply = /【文案】/.test(r.reply || '') &&
                        /【合规检查】/.test(r.reply || '');
  if (!alreadyInReply) {
    if (outs.compliance_report && outs.compliance_report.text) {
      extra += `<div class="chat-block"><div class="chat-block-t">合规检查</div>`
        + esc(outs.compliance_report.text).replace(/\n/g, '<br>') + '</div>';
    }
    if (outs.copy_variants && outs.copy_variants.length) {
      extra += '<div class="chat-block"><div class="chat-block-t">文案</div>'
        + outs.copy_variants.map((v, i) => {
            const t = (v && v.text) ? v.text : String(v);
            return `<div class="copy-ver"><b>版本${i + 1}</b><br>${esc(t).replace(/\n/g, '<br>')}</div>`;
          }).join('') + '</div>';
    }
  }
  if (outs.todos && outs.todos.length && !/今天该做的事/.test(r.reply || '')) {
    extra += '<div class="chat-block"><div class="chat-block-t">今天该做的事</div>'
      + outs.todos.map(t => {
          const s = (t && typeof t === 'object')
            ? (t.title || t.text || JSON.stringify(t)) : String(t);
          return '<div class="todo-item">· ' + esc(s) + '</div>';
        }).join('') + '</div>';
  }
  return `${head}<div class="chat-text">${body}</div>${extra}`;
}

/* ── 加载服务清单 ── */
async function loadServices() {
  try {
    const d = await api('/api/services');
    renderServices(d.groups || [], d.count || 0);
  } catch (e) { /* 静默 */ }
}

/* ── 首页统计（问答后刷新用）── */
async function loadHomeStats() {
  try {
    const runs = await api('/api/runs?tenant=' + TENANT + '&limit=20');
    const list = (runs && (runs.runs || runs)) || [];
    const today = new Date().toDateString();
    const todays = list.filter(r => {
      const t = r.created_at || r.started_at || 0;
      return new Date((t || 0) * 1000).toDateString() === today;
    });
    const box = $('#homeStats');
    if (box) {
      if (!todays.length) {
        box.innerHTML = '<div class="hs"><span class="hs-n">—</span>'
          + '<span class="hs-l">今天还没跑过</span></div>';
      } else {
        const okN = todays.filter(r => r.status === 'done').length;
        const failN = todays.length - okN;
        const cost = todays.reduce((a, b) => a + (b.cost_yuan || 0), 0);
        box.innerHTML =
          `<div class="hs"><span class="hs-n">${todays.length}</span><span class="hs-l">今天跑了</span></div>`
          + `<div class="hs"><span class="hs-n">${okN}</span><span class="hs-l">成功</span></div>`
          + (failN ? `<div class="hs"><span class="hs-n" style="color:#d9534f">${failN}</span><span class="hs-l">失败</span></div>` : '')
          + `<div class="hs"><span class="hs-n">${cost.toFixed(2)}</span><span class="hs-l">花了（元）</span></div>`;
      }
    }
  } catch (e) { /* 静默 */ }
}

/* ── 绑定 ── */
document.addEventListener('DOMContentLoaded', () => {
  const btn = $('#btnChat');
  if (btn) btn.onclick = sendChat;
  const inp = $('#chatInput');
  if (inp) {
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendChat();
      }
    });
  }
  renderQuick();
  loadServices();
  initTemplateUI();
  initOpsUI();
  initDataUI();
  initBaseUI();
  initVersionUI();
  initThemeUI();
  loadThemes();
});

/* ══════════════════════════════════════════════════════════
   首页 · 数据加载（2026-11-24）
   ⭐ 原则：首页只显示「真实发生了什么」，不显示空话
   ══════════════════════════════════════════════════════════ */
async function loadHome() {
  // 问候语（按时间）
  const hh = new Date().getHours();
  const greet = hh < 6 ? '还没睡？' : hh < 11 ? '早上好' :
                hh < 14 ? '中午好' : hh < 18 ? '下午好' : '晚上好';
  const g = $('#homeGreeting');
  if (g) g.textContent = greet;
  const sub = $('#homeSub');
  if (sub) sub.textContent = '说一句话，我把活干了。';

  loadServices();

  // 今日速览
  try {
    const runs = await api('/api/runs?tenant=' + TENANT + '&limit=20');
    const list = (runs && (runs.runs || runs)) || [];
    const today = new Date().toDateString();
    const todays = list.filter(r => {
      const t = r.created_at || r.started_at || 0;
      return new Date((t || 0) * 1000).toDateString() === today;
    });
    const box = $('#homeStats');
    if (box) {
      if (!todays.length) {
        box.innerHTML = '<div class="hs"><span class="hs-n">—</span>'
          + '<span class="hs-l">今天还没跑过</span></div>';
      } else {
        const okN = todays.filter(r => r.status === 'done').length;
        const failN = todays.length - okN;
        const cost = todays.reduce((a, b) => a + (b.cost_yuan || 0), 0);
        box.innerHTML =
          `<div class="hs"><span class="hs-n">${todays.length}</span><span class="hs-l">今天跑了</span></div>`
          + `<div class="hs"><span class="hs-n">${okN}</span><span class="hs-l">成功</span></div>`
          + (failN ? `<div class="hs"><span class="hs-n" style="color:#d9534f">${failN}</span><span class="hs-l">失败</span></div>` : '')
          + `<div class="hs"><span class="hs-n">${cost.toFixed(2)}</span><span class="hs-l">花了（元）</span></div>`;
      }
    }
    // 最近做的
    const rec = $('#homeRecent');
    if (rec) {
      if (!list.length) {
        rec.innerHTML = '<p class="hint">还没有记录。做完一件事就会出现在这里。</p>';
      } else {
        const AG = { daily_ops: '跑经营', groupon: '发内容', import_ops: '导入',
                     copy_only: '写文案', demo: '演示' };
        rec.innerHTML = list.slice(0, 6).map(r => {
          const t = r.created_at || r.started_at || 0;
          const ts = new Date(t * 1000);
          const hhmm = ts.toDateString() === today
            ? ts.toTimeString().slice(0, 5)
            : (ts.getMonth() + 1) + '/' + ts.getDate();
          const st = r.status === 'done' ? 'ok' : (r.status === 'blocked' ? 'warn' : 'err');
          const stTxt = r.status === 'done' ? '完成' : (r.status === 'blocked' ? '被拦' : '失败');
          return `<div class="recent-row">
            <span class="rr-dot ${st}"></span>
            <span class="rr-name">${esc(AG[r.agent_id] || r.agent_id || '任务')}</span>
            <span class="rr-time">${esc(hhmm)}</span>
            <span class="rr-st ${st}">${esc(stTxt)}</span>
          </div>`;
        }).join('');
      }
    }
  } catch (e) {
    const rec = $('#homeRecent');
    if (rec) rec.innerHTML = '<p class="hint">（读不到记录）</p>';
  }

  // 价目表摘要
  const pl = $('#homePriceList');
  if (pl) {
    if (!PRICE_LIST.length) {
      pl.innerHTML = '<p class="hint">还没填。填了之后，群里接龙就能自动算出金额。</p>';
    } else {
      pl.innerHTML = PRICE_LIST.slice(0, 8).map(p2 =>
        `<div class="recent-row">
          <span class="rr-name">${esc(p2.name)}</span>
          <span class="rr-time">${esc(p2.price)} 元${esc(p2.unit || '')}</span>
        </div>`).join('')
        + (PRICE_LIST.length > 8
          ? `<p class="hint">…共 ${PRICE_LIST.length} 个商品</p>` : '');
    }
  }
}

/* ══════════════════════════════════════════════════════════
   我的生意
   ══════════════════════════════════════════════════════════ */
async function loadMy() {
  // 客户
  try {
    const d = await api('/api/artifacts?tenant=' + TENANT + '&limit=50');
    const arts = (d && (d.artifacts || d)) || [];
    const cl = $('#custList');
    if (cl) {
      if (!arts.length) {
        cl.innerHTML = '<p class="hint">导入接龙或表格后，客户会自动建档。</p>';
      } else {
        const byKind = {};
        arts.forEach(a => {
          const k = a.kind || 'other';
          (byKind[k] = byKind[k] || []).push(a);
        });
        cl.innerHTML = Object.keys(byKind).map(k => {
          const n = byKind[k].length;
          const names = byKind[k].slice(0, 6)
            .map(a => esc(a.title || a.name || '')).filter(Boolean).join('、');
          return `<div class="recent-row">
            <span class="rr-name">${esc(k)}</span>
            <span class="rr-time">${n} 个</span>
          </div>` + (names ? `<p class="hint">${names}</p>` : '');
        }).join('');
      }
    }
    // 用过什么
    const al = $('#artList');
    if (al) {
      if (!arts.length) {
        al.innerHTML = '<p class="hint">生成过的文案和海报会留在这里。</p>';
      } else {
        al.innerHTML = arts.slice(0, 10).map(a => {
          const t = a.created_at || 0;
          const ts = new Date(t * 1000).toLocaleDateString('zh-CN');
          return `<div class="recent-row">
            <span class="rr-name">${esc(a.title || a.kind || '成品')}</span>
            <span class="rr-time">${esc(ts)}</span>
          </div>`;
        }).join('');
      }
    }
  } catch (e) {
    const cl = $('#custList');
    if (cl) cl.innerHTML = '<p class="hint">（读不到）</p>';
  }

  // 知识库
  try {
    const k = await api('/api/kb?tenant=' + TENANT);
    const docs = (k && (k.docs || k)) || [];
    const kb = $('#kbList');
    if (kb) {
      kb.innerHTML = docs.length
        ? docs.slice(0, 10).map(d =>
          `<div class="recent-row"><span class="rr-name">${esc(d.title || d.kind || '')}</span></div>`).join('')
        : '<p class="hint">还没有沉淀。确认过的内容会自动进来。</p>';
    }
    const kb2 = $('#kbList2');
    if (kb2) {
      kb2.innerHTML = docs.length
        ? docs.map(d => `<div class="recent-row"><span class="rr-name">${esc(d.title || d.kind || '')}</span></div>`).join('')
        : '<p class="hint">还没有沉淀。</p>';
    }
  } catch (e) { /* 静默 */ }
}


/* ══════════════════════════════════════════════════════════
   导出使用记录（2026-11-24）
   ⭐ 商家主动发给我们 → 我们才知道哪里不好用
   ⛔ 只含行为，不含价格/客户/照片
   ══════════════════════════════════════════════════════════ */
const _btnExport = $('#btnExportUsage');
if (_btnExport) _btnExport.onclick = async () => {
  const btn = _btnExport;
  btn.disabled = true;
  btn.textContent = '导出中…';
  const tip = $('#exportSaved');
  try {
    const r = await api('/api/telemetry/export?tenant=' + TENANT + '&save=1');
    const n = (r.events || []).length;
    const f = (r.feedback || []).length;
    if (tip) {
      tip.innerHTML = '✅ 已导出到桌面：<br><code>' +
        esc(String(r.saved_to || '').split(/[\\\\/]/).pop() || '（未知）') +
        `</code><br>${n} 条使用记录 · ${f} 条反馈。把这个文件发给我们。`;
    }
    trackEvent('export_usage', 'click', true, `saved=${n}`);
    toast('已导出到桌面', 'ok');
    // ⭐ **自动打开文件夹**（否则商家不知道文件在哪）
    try {
      await api('/api/system/open-folder', {
        method: 'POST',
        body: JSON.stringify({ path: String(r.saved_to || '') }),
      });
    } catch (e) { /* 打不开就算了，文字已经告诉他了 */ }
  } catch (e) {
    if (tip) tip.innerHTML = '❌ 导出失败：' + esc(e.message);
    toast('导出失败', 'err');
  } finally {
    btn.disabled = false;
    btn.textContent = '导出到桌面';
  }
};

boot();

// ══════════════════════════════════════════════════════════════
//  受限模板编辑器（2026-11-25 P0/P1）
//  ⛔ 底线：**只有表单填空 + 下拉 + 模板选择**
//     没有自由 prompt 输入框
//  ⛔ 表单由**预置模板的字段定义**动态生成
//     → 商家能填什么，平台说了算
// ══════════════════════════════════════════════════════════════
const TPL = { presets: [], list: [], editing: null };

async function loadTemplates() {
  // ① 预置模板池（白名单）
  try {
    const r = await api('/api/templates/presets', {
      method: 'POST', body: JSON.stringify({ tenant: TENANT })
    });
    TPL.presets = r.presets || [];
  } catch (e) { TPL.presets = []; }

  // ② 我已创建的模板
  let canEdit = true;
  try {
    const r = await api('/api/templates', {
      method: 'POST', body: JSON.stringify({ tenant: TENANT })
    });
    TPL.list = r.templates || [];
    canEdit = r.can_edit !== false;
    if (!canEdit) {
      const gate = $('#tplGate');
      if (gate) {
        gate.textContent = r.edit_hint ||
          '暂不支持自定义模板，需要「品牌定制包」及以上档位。';
        gate.classList.remove('hidden');
      }
    }
  } catch (e) {
    TPL.list = [];
    canEdit = false;
    const gate = $('#tplGate');
    if (gate) {
      gate.textContent = parseApiError(e, '暂不支持自定义模板。');
      gate.classList.remove('hidden');
    }
  }
  // ⛔ 无权限 → 连「新建」按钮都不给（前端不藏功能是底线，这里是提前告知）
  const nb = $('#tplNewBtn');
  if (nb) nb.classList.toggle('hidden', !canEdit);
  renderTemplates();
}

function renderTemplates() {
  const box = $('#tplList');
  const empty = $('#tplEmpty');
  if (!box) return;
  const cnt = $('#tplCount');
  if (cnt) cnt.textContent = `${TPL.list.length} 个模板`;

  if (!TPL.list.length) {
    box.innerHTML = '';
    if (empty) empty.classList.remove('hidden');
    return;
  }
  if (empty) empty.classList.add('hidden');

  box.innerHTML = TPL.list.map(t => {
    const preset = TPL.presets.find(p => p.key === t.template_key);
    const fields = Object.keys(t.fields || {}).map(k => {
      const def = (preset && preset.fields.find(f => f.key === k)) || null;
      const label = def ? def.label : k;
      const v = t.fields[k];
      if (def && def.type === 'select') {
        return `<li><span class="tpl-f-label">${esc(label)}</span>
                <span class="tpl-f-val">${esc(v)}</span></li>`;
      }
      return `<li><span class="tpl-f-label">${esc(label)}</span>
              <span class="tpl-f-val">${esc(v || '—')}</span></li>`;
    }).join('');
    return `<div class="tpl-item">
      <div class="tpl-item-head">
        <strong>${esc(t.name)}</strong>
        <span class="chip">${esc(preset ? preset.name : t.template_key)}</span>
      </div>
      <ul class="tpl-fields">${fields}</ul>
      <div class="tpl-item-actions">
        <button class="btn btn-ghost" data-tpl-edit="${esc(t.id)}">编辑</button>
        <button class="btn btn-ghost danger" data-tpl-del="${esc(t.id)}">删除</button>
      </div>
    </div>`;
  }).join('');

  box.querySelectorAll('[data-tpl-edit]').forEach(b => b.onclick = () => {
    const t = TPL.list.find(x => x.id === b.dataset.tplEdit);
    if (t) openTplEditor(t);
  });
  box.querySelectorAll('[data-tpl-del]').forEach(b => b.onclick = async () => {
    if (!confirm('确定删除这个模板？')) return;
    await api('/api/templates', {
      method: 'POST',
      body: JSON.stringify({ action: 'delete', id: b.dataset.tplDel, tenant: TENANT })
    });
    loadTemplates();
  });
}

function openTplEditor(tpl) {
  const ed = $('#tplEditor');
  if (!ed) return;
  TPL.editing = tpl || null;
  const presetKey = tpl ? tpl.template_key : (TPL.presets[0] || {}).key;
  const preset = TPL.presets.find(p => p.key === presetKey) || TPL.presets[0];
  if (!preset) return;

  $('#tplEditorTitle').textContent = tpl ? '编辑模板' : '新建模板';
  const desc = $('#tplPresetDesc');
  if (desc) desc.textContent = `骨架：${preset.name} —— ${preset.desc}`;

  // ① 模板选择（只能从预置池选）
  const presetSel = `<div class="tpl-row">
      <label>用哪个模板骨架</label>
      <select id="tplPresetSel">
        ${TPL.presets.map(p => `<option value="${esc(p.key)}"
          ${p.key === preset.key ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}
      </select>
    </div>`;

  // ② 按字段定义动态生成表单（**下拉 or 短文本，没有自由 prompt**）
  const fields = (preset.fields || []).map(f => {
    const cur = tpl ? (tpl.fields || {})[f.key] : f.default;
    if (f.type === 'select') {
      const opts = (f.options || []).map(o =>
        `<option value="${esc(o)}" ${o === cur ? 'selected' : ''}>${esc(o)}</option>`
      ).join('');
      return `<div class="tpl-row">
        <label>${esc(f.label)}</label>
        <select data-tpl-field="${esc(f.key)}">${opts}</select>
      </div>`;
    }
    // ⛔ 短文本：maxlength 限制 + placeholder 提示「写商品/卖点，不是指令」
    return `<div class="tpl-row">
      <label>${esc(f.label)}</label>
      <input type="text" data-tpl-field="${esc(f.key)}"
             maxlength="${f.max_len || 30}"
             placeholder="例如：${esc(f.label)}（最多 ${f.max_len || 30} 字）"
             value="${esc(cur || '')}">
    </div>`;
  }).join('');

  const nameRow = `<div class="tpl-row">
      <label>给模板起个名字</label>
      <input type="text" id="tplName" maxlength="30"
             placeholder="例如：我的团购话术"
             value="${esc(tpl ? tpl.name : '')}">
    </div>`;

  $('#tplForm').innerHTML = nameRow + presetSel + fields;
  ed.classList.remove('hidden');
  ed.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function collectTplForm() {
  const fields = {};
  $('#tplForm').querySelectorAll('[data-tpl-field]').forEach(el => {
    fields[el.dataset.tplField] = el.value;
  });
  const presetSel = $('#tplPresetSel');
  return {
    name: ($('#tplName') && $('#tplName').value) || '',
    template_key: presetSel ? presetSel.value : '',
    fields,
  };
}

async function saveTemplate() {
  const data = collectTplForm();
  if (!data.name.trim()) { alert('给模板起个名字'); return; }
  const body = TPL.editing
    ? { action: 'update', id: TPL.editing.id, ...data, tenant: TENANT }
    : { action: 'create', ...data, tenant: TENANT };
  try {
    const r = await api('/api/templates', { method: 'POST', body: JSON.stringify(body) });
    if (r && r.ok === false) { alert(r.error || '保存失败'); return; }
    $('#tplEditor').classList.add('hidden');
    TPL.editing = null;
    loadTemplates();
  } catch (e) {
    alert(parseApiError(e, '保存失败'));
  }
}

/**
 * 从 api() 抛出的错误里解析后端返回的 error 字段。
 * ⛔ api() 抛的是 `Error("403 {json}")` → 这里把 json 抠出来
 * ⛔ 解析不出来就用原始 message（不吞错）
 */
function parseApiError(e, fallback) {
  const raw = (e && e.message) || '';
  // ⛔⛔⛔ 2026-11-25 修：api() 抛的是 "403 {json}"
  //    原来只匹配 `{{...}}`（双层花括号）→ 单层 `{...}` 匹配不到
  //    → 商家看到的是一串原始 JSON，不是人话
  const m = raw.match(/\{.*\}/);
  if (m) {
    try {
      const j = JSON.parse(m[0]);
      if (j && j.error) {
        // ⛔ 付费墙 → 后端文案里已含权益位，前端不再重复追加
        //    （2026-11-25 实测：追加后变成「…需要 X 权益（需要 X）」）
        return j.error;
      }
    } catch (_) { /* 不是 JSON 就走下面 */ }
  }
  // 去掉状态码前缀，只留正文
  const body = raw.replace(/^\d{3}\s*/, '').trim();
  if (body && body !== raw) return body;
  if (raw && !/^\d{3}\s*$/.test(raw)) return raw;
  return fallback;
}

async function previewTemplate() {
  const data = collectTplForm();
  try {
    const r = await api('/api/templates', {
      method: 'POST',
      body: JSON.stringify({ action: 'preview', template_key: data.template_key,
                            tenant: TENANT, extra: {} })
    });
    const pre = $('#tplPreview');
    if (pre) {
      pre.textContent = r.text || r.error || '（没有可预览的模板）';
      pre.classList.remove('hidden');
    }
  } catch (e) {
    const pre = $('#tplPreview');
    if (pre) {
      pre.textContent = parseApiError(e, '预览失败');
      pre.classList.remove('hidden');
    }
  }
}

function initTemplateUI() {
  const nb = $('#tplNewBtn');
  if (nb) nb.onclick = () => openTplEditor(null);
  const cb = $('#tplCancelBtn');
  if (cb) cb.onclick = () => {
    $('#tplEditor').classList.add('hidden');
    TPL.editing = null;
  };
  const sb = $('#tplSaveBtn');
  if (sb) sb.onclick = saveTemplate;
  const pb = $('#tplPreviewBtn');
  if (pb) pb.onclick = previewTemplate;
}

// ══════════════════════════════════════════════════════════════
//  运营面板（P1）：技能热度 / 僵尸技能 / 需求回告 + 内部飞书推送
//  ⛔ 需求回告**只推平台内部飞书群**，绝不直接推商家
// ══════════════════════════════════════════════════════════════
async function loadOps() {
  const days = ($('#heatDays') && $('#heatDays').value) || 30;
  // ① 技能热度
  try {
    const r = await api('/api/ops/skill-heat', {
      method: 'POST', body: JSON.stringify({ days: Number(days) })
    });
    const svc = r.by_service || [];
    const hb = $('#heatBox');
    if (hb) {
      if (!svc.length) {
        hb.innerHTML = '<p class="hint">还没有运行记录</p>';
      } else {
        const max = Math.max(1, ...svc.map(x => x.runs || 0));
        // ⛔⛔⛔ **对数刻度**（实测发现线性刻度的问题）
        //    「未标注服务 384 次」vs「content_groupon 1 次」
        //    → 线性 → 后者条宽 0.3% → **几乎看不见**
        //    → 对数 → 1 次也有可见长度 → 小服务不被大服务淹没
        const w = (n) => {
          if (!n) return 0;
          const r = Math.log10(n + 1) / Math.log10(max + 1);
          return Math.max(4, Math.round(r * 100));   // 保底 4% 可见
        };
        hb.innerHTML = svc.map(x => `
          <div class="heat-row">
            <span class="heat-name" title="${esc(x.service_id)}">${esc(x.service_id)}</span>
            <span class="heat-bar"><i style="width:${w(x.runs||0)}%"></i></span>
            <span class="heat-num">${x.runs||0}</span>
            <span class="heat-rate">${Math.round((x.success_rate||0)*100)}%</span>
          </div>`).join('');
      }
    }
    // ② 僵尸技能
    const dead = r.dead_skills || [];
    const dc = $('#deadCount');
    if (dc) dc.textContent = `${dead.length} 个`;
    const db = $('#deadBox');
    if (db) {
      db.innerHTML = dead.length
        ? dead.map(d => `<div class="dead-row">
            <span>${esc(d.name || d.service_id)}</span>
            <span class="hint">${esc(d.verdict || '未被使用')}</span>
          </div>`).join('')
        : '<p class="hint">全部技能都有使用记录 👍</p>';
    }
  } catch (e) {
    const hb = $('#heatBox');
    if (hb) hb.innerHTML = `<p class="hint">加载失败：${esc(parseApiError(e, '未知错误'))}</p>`;
  }

  // ③ 需求回告清单
  try {
    const r = await api('/api/ops/notify-demand', {
      method: 'POST', body: JSON.stringify({})
    });
    const list = r.notifiable || [];
    const nc = $('#notifyCount');
    if (nc) nc.textContent = `${list.length} 条`;
    const nb = $('#notifyBox');
    if (nb) {
      nb.innerHTML = list.length ? list.map(x => `
        <div class="notify-row">
          <div class="notify-main">
            <span class="notify-text">${esc((x.text || '').slice(0, 46))}</span>
            <span class="hint">${esc((x.matched_services || []).map(m => m.service_id).join('、'))}
              ｜ 提交 ${x.hits || 1} 次</span>
          </div>
          <button class="btn btn-ghost" data-notify-mark="${esc(x.demand_id)}">标记已回告</button>
        </div>`).join('')
        : '<p class="hint">暂时没有可回告的需求</p>';
      nb.querySelectorAll('[data-notify-mark]').forEach(b => b.onclick = async () => {
        await api('/api/ops/notify-demand', {
          method: 'POST',
          body: JSON.stringify({ action: 'mark', demand_id: b.dataset.notifyMark })
        });
        loadOps();
      });
    }
  } catch (e) { /* 静默 */ }
}

async function pushToFeishu() {
  const msg = $('#pushMsg');
  const btn = $('#btnPushFeishu');
  if (btn) btn.disabled = true;
  if (msg) msg.textContent = '推送中…';
  try {
    const r = await api('/api/ops/notify-demand', {
      method: 'POST', body: JSON.stringify({ action: 'push_feishu' })
    });
    if (msg) {
      if (r.ok) msg.textContent = `✅ 已推送到内部飞书群（${r.count || 0} 条）`;
      else msg.textContent = `⚠️ ${r.skipped ? '未配置飞书 webhook' : (r.error || '推送失败')}`;
    }
  } catch (e) {
    if (msg) msg.textContent = `⚠️ ${parseApiError(e, '推送失败')}`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

function initOpsUI() {
  const pb = $('#btnPushFeishu');
  if (pb) pb.onclick = pushToFeishu;
  const hd = $('#heatDays');
  if (hd) hd.onchange = loadOps;
}

// ══════════════════════════════════════════════════════════════
//  我的数据（P2②）：导出 / 迁移 / 停用 / 注销
//  ⛔ 注销确认码不在界面暴露 → 必须向平台方索取
// ══════════════════════════════════════════════════════════════
async function exportMyData() {
  const msg = $('#exportDataMsg');
  const btn = $('#btnExportData');
  if (btn) btn.disabled = true;
  if (msg) msg.textContent = '导出中…';
  try {
    const r = await api('/api/data/lifecycle', {
      method: 'POST',
      body: JSON.stringify({ action: 'export', tenant: TENANT })
    });
    if (r.ok) {
      if (msg) {
        msg.textContent = `✅ 已导出 ${r.total_rows} 条记录（校验和已带）`;
      }
    } else if (msg) {
      msg.textContent = `⚠️ ${r.error || '导出失败'}`;
    }
  } catch (e) {
    if (msg) msg.textContent = `⚠️ ${parseApiError(e, '导出失败')}`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function migrateMyData() {
  const target = ($('#inMigrateTarget') || {}).value || '';
  const msg = $('#migrateMsg');
  if (!target.trim()) { if (msg) msg.textContent = '先填目标账号'; return; }
  if (msg) msg.textContent = '迁移中…';
  try {
    const r = await api('/api/data/lifecycle', {
      method: 'POST',
      body: JSON.stringify({ action: 'migrate', tenant: TENANT,
                            target_tenant: target.trim() })
    });
    if (msg) {
      msg.textContent = r.ok
        ? `✅ 已迁移 ${r.export_rows} 条记录到 ${r.dst}（原账号数据保留）`
        : `⚠️ ${r.error || '迁移失败'}`;
    }
  } catch (e) {
    if (msg) msg.textContent = `⚠️ ${parseApiError(e, '迁移失败')}`;
  }
}

async function deactivateMyAccount() {
  const msg = $('#deactivateMsg');
  if (!confirm('停用后服务立即停止，但数据全部保留。确定继续？')) return;
  try {
    const r = await api('/api/data/lifecycle', {
      method: 'POST',
      body: JSON.stringify({ action: 'deactivate', tenant: TENANT,
                            reason: '商家主动停用' })
    });
    if (msg) msg.textContent = r.ok ? '✅ 账号已停用' : '⚠️ 停用失败';
  } catch (e) {
    if (msg) msg.textContent = `⚠️ ${parseApiError(e, '停用失败')}`;
  }
}

async function previewPurge() {
  const msg = $('#purgeMsg');
  const box = $('#purgeDetail');
  try {
    const r = await api('/api/data/lifecycle', {
      method: 'POST',
      body: JSON.stringify({ action: 'purge_preview', tenant: TENANT })
    });
    if (box) {
      const lines = [`共 ${r.total_rows} 条记录将被删除：`, ''];
      for (const [db, ts] of Object.entries(r.would_delete || {})) {
        lines.push(`  ${db}`);
        for (const [t, n] of Object.entries(ts)) lines.push(`    ${t}: ${n} 条`);
      }
      lines.push('');
      lines.push('以下平台数据会保留：');
      lines.push('  ' + (r.skipped_platform_tables || []).join('、'));
      box.textContent = lines.join('\n');
      box.classList.remove('hidden');
    }
    if (msg) msg.textContent = '确认无误后再点「彻底删除」';
  } catch (e) {
    if (msg) msg.textContent = `⚠️ ${parseApiError(e, '预览失败')}`;
  }
}

async function purgeMyData() {
  const token = ($('#inPurgeToken') || {}).value || '';
  const msg = $('#purgeMsg');
  if (!token.trim()) { if (msg) msg.textContent = '需要平台方提供确认码'; return; }
  if (!confirm('彻底删除不可恢复（会先自动备份）。确定继续？')) return;
  try {
    const r = await api('/api/data/lifecycle', {
      method: 'POST',
      body: JSON.stringify({ action: 'purge', tenant: TENANT,
                            confirm_token: token.trim(), backup_first: true })
    });
    if (msg) {
      msg.textContent = r.ok
        ? `✅ 已删除（备份：${(r.backup || '').split(/[\\/]/).pop() || '已备份'}）`
        : `⚠️ ${r.error || '删除失败'}`;
    }
  } catch (e) {
    if (msg) msg.textContent = `⚠️ ${parseApiError(e, '删除失败')}`;
  }
}

function initDataUI() {
  const b1 = $('#btnExportData'); if (b1) b1.onclick = exportMyData;
  const b2 = $('#btnMigrate'); if (b2) b2.onclick = migrateMyData;
  const b3 = $('#btnDeactivate'); if (b3) b3.onclick = deactivateMyAccount;
  const b4 = $('#btnPurgePreview'); if (b4) b4.onclick = previewPurge;
  const b5 = $('#btnPurge'); if (b5) b5.onclick = purgeMyData;
}

// ══════════════════════════════════════════════════════════════
//  平台底座（A3）：额度 / 资料 / 快捷指令 / 素材 / 会话 / 帮助
//  ⛔ 全部走 /api/base（服务端统一租户隔离 + 权限校验）
// ══════════════════════════════════════════════════════════════
async function basePost(action, extra) {
  return api('/api/base', {
    method: 'POST',
    body: JSON.stringify(Object.assign({ action: action, tenant: TENANT },
                                      extra || {}))
  });
}

// ── 额度看板 ──
async function loadQuotaBoard() {
  const box = $('#quotaBoard');
  try {
    const r = await basePost('quota');
    const chip = $('#quotaPlanChip');
    if (chip) chip.textContent = r.plan_name || '';
    if (!box) return;
    if (!r.items || !r.items.length) {
      box.innerHTML = '<p class="hint">暂时没有额度信息。</p>';
      return;
    }
    box.innerHTML = r.items.map(i => {
      const pct = (i.percent === null || i.percent === undefined)
        ? 0 : i.percent;
      const lim = i.unlimited ? '不限' : i.limit;
      return `<div class="q">
        <div class="q-top"><span class="q-l">${esc(i.label)}</span>
          <span class="q-v">${esc(String(i.used))} / ${esc(String(lim))}
            ${esc(i.unit)}</span></div>
        <div class="q-bar"><i style="width:${Math.min(100, pct)}%"
          class="${i.warning ? 'warn' : ''}"></i></div>
        ${i.unlimited ? '' :
          `<div class="q-f">还剩 ${esc(String(i.remaining))} ${esc(i.unit)}</div>`}
      </div>`;
    }).join('');
    // ⚠️ 快用完提醒
    const warn = $('#quotaWarn');
    const bad = r.items.filter(i => i.warning);
    if (warn) {
      if (bad.length) {
        warn.classList.remove('hidden');
        warn.innerHTML = '⚠️ ' + bad.map(i =>
          esc(i.label) + ' 已用 ' + i.percent + '%').join('；') +
          '。额度按月重置，紧张的话可以看看套餐。';
      } else {
        warn.classList.add('hidden');
      }
    }
  } catch (e) {
    if (box) box.innerHTML =
      `<p class="hint">额度读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

// ── 商家资料 ──
async function loadProfile() {
  try {
    const r = await basePost('profile');
    const p = r.profile || {};
    const set = (id, v) => { const el = $(id); if (el) el.value = v || ''; };
    set('#pfShop', p.shop_name); set('#pfPhone', p.phone);
    set('#pfWechat', p.wechat); set('#pfAddr', p.address);
    set('#pfCat', p.category); set('#pfHours', p.open_hours);
    set('#pfNote', p.note);
  } catch (e) { /* 读不到就留空，不打扰商家 */ }
}

async function saveProfile() {
  const msg = $('#profileMsg');
  const data = {
    shop_name: ($('#pfShop') || {}).value || '',
    phone: ($('#pfPhone') || {}).value || '',
    wechat: ($('#pfWechat') || {}).value || '',
    address: ($('#pfAddr') || {}).value || '',
    category: ($('#pfCat') || {}).value || '',
    open_hours: ($('#pfHours') || {}).value || '',
    note: ($('#pfNote') || {}).value || '',
  };
  try {
    await basePost('profile', { op: 'save', data: data });
    if (msg) msg.textContent = '✅ 已保存';
    toast('资料已保存', 'ok');
  } catch (e) {
    if (msg) msg.textContent = `⚠️ ${parseApiError(e, '保存失败')}`;
  }
}

// ── 快捷指令 ──
async function loadQuick() {
  const box = $('#quickList');
  try {
    const r = await basePost('quick');
    const list = r.commands || [];
    if (!box) return;
    if (!list.length) {
      box.innerHTML = '<p class="hint">还没有收藏。</p>';
      return;
    }
    box.innerHTML = list.map(c => `
      <div class="quick-row ${c.pinned ? 'pinned' : ''}">
        <button class="quick-run" data-run="${esc(c.text)}"
          title="点一下就发">${esc(c.icon || '⚡')} ${esc(c.label)}</button>
        <span class="hint">${c.use_count ? '用过 ' + c.use_count + ' 次' : ''}</span>
        <button class="btn ghost sm" data-pin="${esc(c.id)}"
          data-pinned="${c.pinned ? '1' : '0'}">${c.pinned ? '取消置顶' : '置顶'}</button>
        <button class="btn ghost sm danger" data-delq="${esc(c.id)}">删</button>
      </div>`).join('');
    // 点一下就发
    box.querySelectorAll('[data-run]').forEach(b => {
      b.onclick = () => {
        const inp = $('#chatInput');
        if (inp) { inp.value = b.dataset.run; inp.focus(); }
        toast('已填好，点发送就行', 'ok');
      };
    });
    box.querySelectorAll('[data-pin]').forEach(b => {
      b.onclick = async () => {
        await basePost('quick', { op: 'pin', id: b.dataset.pin,
          pinned: b.dataset.pinned !== '1' });
        loadQuick();
      };
    });
    box.querySelectorAll('[data-delq]').forEach(b => {
      b.onclick = async () => {
        await basePost('quick', { op: 'delete', id: b.dataset.delq });
        loadQuick();
      };
    });
  } catch (e) {
    if (box) box.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

async function addQuick() {
  const label = prompt('这条指令叫什么？（如：写团购）');
  if (!label) return;
  const text = prompt('它要说什么？');
  if (!text) return;
  try {
    await basePost('quick', { op: 'add',
      data: { label: label, text: text } });
    toast('已收藏', 'ok');
    loadQuick();
  } catch (e) { toast(parseApiError(e, '收藏失败'), 'err'); }
}

// ── 素材库 ──
async function loadAssets() {
  const box = $('#assetList');
  try {
    const r = await basePost('assets');
    const list = r.assets || [];
    if (!box) return;
    if (!list.length) {
      box.innerHTML = '<p class="hint">素材库还是空的。</p>';
      return;
    }
    const KIND = { image: '🖼', text: '📝', doc: '📄', audio: '🎵' };
    box.innerHTML = list.map(a => `
      <div class="asset-row">
        <span class="asset-ico">${KIND[a.kind] || '📎'}</span>
        <span class="asset-title">${esc(a.title || '(未命名)')}</span>
        <span class="hint">${esc((a.tags || []).join('、'))}</span>
        <button class="btn ghost sm" data-usea="${esc(a.id)}">用一次</button>
        <button class="btn ghost sm danger" data-dela="${esc(a.id)}">删</button>
      </div>`).join('');
    box.querySelectorAll('[data-usea]').forEach(b => {
      b.onclick = async () => {
        await basePost('assets', { op: 'use', id: b.dataset.usea });
        toast('已记录使用', 'ok');
      };
    });
    box.querySelectorAll('[data-dela]').forEach(b => {
      b.onclick = async () => {
        await basePost('assets', { op: 'delete', id: b.dataset.dela });
        loadAssets();
      };
    });
  } catch (e) {
    if (box) box.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

async function addAsset() {
  const title = prompt('素材叫什么名字？');
  if (!title) return;
  const kind = prompt('类型？（image 图片 / text 文案 / doc 文档 / audio 音频）',
                     'text');
  if (!kind) return;
  const content = prompt('内容（选填）') || '';
  try {
    await basePost('assets', { op: 'add',
      data: { kind: kind, title: title, content: content } });
    toast('已存入素材库', 'ok');
    loadAssets();
  } catch (e) { toast(parseApiError(e, '保存失败'), 'err'); }
}

// ── 会话管理 ──
async function loadSessions() {
  const box = $('#sessionList');
  try {
    const r = await basePost('sessions');
    const list = r.sessions || [];
    if (!box) return;
    if (!list.length) {
      box.innerHTML = '<p class="hint">还没有对话记录。</p>';
      return;
    }
    box.innerHTML = list.map(s => `
      <div class="sess-row">
        <span class="sess-when">${esc(fmtTime(s.ts))}</span>
        <span class="hint">${esc(s.service_id || '未分类')}</span>
        ${s.last_text ? `<span class="sess-text">${esc(s.last_text)}</span>` : ''}
        <button class="btn ghost sm danger" data-dels="${esc(s.id)}">删</button>
      </div>`).join('');
    box.querySelectorAll('[data-dels]').forEach(b => {
      b.onclick = async () => {
        await basePost('sessions', { op: 'delete', id: b.dataset.dels });
        loadSessions();
      };
    });
  } catch (e) {
    if (box) box.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

async function clearSessions() {
  if (!confirm('清空全部历史对话？已生成的东西不受影响。')) return;
  try {
    await basePost('sessions', { op: 'delete_all' });
    toast('已清空', 'ok');
    loadSessions();
  } catch (e) { toast(parseApiError(e, '清空失败'), 'err'); }
}

// ── 帮助中心 ──
async function loadHelp(scene) {
  const box = $('#helpBox');
  try {
    const r = await basePost('help', { scene: scene || '' });
    const h = r.help || {};
    if (!box) return;
    let html = `<div class="help-title">${esc(h.title || '')}</div>`;
    if (h.example) {
      html += `<div class="help-eg">例：${esc(h.example)}</div>`;
    }
    if (h.tips && h.tips.length) {
      html += '<ul class="help-tips">' +
        h.tips.map(t => `<li>${esc(t)}</li>`).join('') + '</ul>';
    }
    if (h.links && h.links.length) {
      html += '<div class="help-links">' + h.links.map(l =>
        `<button class="btn ghost sm" data-hscene="${esc(l.scene)}">${
          esc(l.label)}</button>`).join('') + '</div>';
    }
    box.innerHTML = html;
    box.querySelectorAll('[data-hscene]').forEach(b => {
      b.onclick = () => {
        loadHelp(b.dataset.hscene);
        const sel = $('#helpScene');
        if (sel) sel.value = b.dataset.hscene;
      };
    });
  } catch (e) {
    if (box) box.innerHTML = '<p class="hint">帮助内容暂时读不出来。</p>';
  }
}

function initBaseUI() {
  const b1 = $('#btnSaveProfile'); if (b1) b1.onclick = saveProfile;
  const b2 = $('#btnAddQuick'); if (b2) b2.onclick = addQuick;
  const b3 = $('#btnAddAsset'); if (b3) b3.onclick = addAsset;
  const b4 = $('#btnClearSessions'); if (b4) b4.onclick = clearSessions;
  const b5 = $('#btnHelpProfile');
  if (b5) b5.onclick = () => loadHelp('profile');
  const sel = $('#helpScene');
  if (sel) sel.onchange = () => loadHelp(sel.value);
}

// ⭐ 底座面板加载器（切到「更多 → 底座」时触发）
async function loadBase() {
  await loadQuotaBoard();
  await loadProfile();
  await loadQuick();
  await loadAssets();
  await loadSessions();
  await loadHelp('');
}

// ⭐ 相对时间（移动端更好读：刚刚 / 3 分钟前 / 昨天）
function fmtTime(ts) {
  if (!ts) return '';
  const t = Number(ts) * 1000;
  if (!t) return '';
  const diff = (Date.now() - t) / 1000;
  if (diff < 60) return '刚刚';
  if (diff < 3600) return Math.floor(diff / 60) + ' 分钟前';
  if (diff < 86400) return Math.floor(diff / 3600) + ' 小时前';
  if (diff < 172800) return '昨天';
  if (diff < 604800) return Math.floor(diff / 86400) + ' 天前';
  const d = new Date(t);
  return (d.getMonth() + 1) + '月' + d.getDate() + '日';
}

// ══════════════════════════════════════════════════════════════
//  版本与同步（B ③）
//  ⛔ 默认仅提示；一键更新走服务端（先备份、可回滚）
// ══════════════════════════════════════════════════════════════
async function versionPost(action, extra) {
  return api('/api/version', {
    method: 'POST',
    body: JSON.stringify(Object.assign({ action: action }, extra || {}))
  });
}

async function loadVersion() {
  loadSnapshots();
  const ul = $('#verUnitList');
  const ub = $('#verUpdateBox');
  const chip = $('#verPolicyChip');
  const sel = $('#selSyncPolicy');
  try {
    const r = await versionPost('status');
    const inst = r.installed || {};
    const upd = r.updates || {};
    const policy = inst.policy || 'notify';
    if (chip) {
      chip.textContent = ({ notify: '仅提示',
                           notify_download: '提示并可下载',
                           manual: '可一键更新' })[policy] || policy;
    }
    if (sel && sel.value !== policy) sel.value = policy;

    // 组件版本
    if (ul) {
      const units = inst.units || [];
      const KIND = { core: '平台核心', pack: '行业包',
                     template_pool: '模板池', help: '帮助中心' };
      // ⛔ 标题去重：tag 已经写了类型（平台核心/行业包…）
      //    → title 只显示**具体名字**（行业包用中文名，不是内部 id）
      ul.innerHTML = units.length ? units.map(u => {
        // ⛔⛔⛔ **空 display_name 不能回落 title**（2026-11-26 评审前修复）
        //   `||` 把空串当 falsy → 回落到 title="平台核心"
        //   → 渲染成「平台核心 平台核心 v1.0.0」→ 商家以为重复了
        //   → 正确：core 的 display_name 为空 → 只显示类型标签
        const title = (u.display_name !== undefined && u.display_name !== null
                       && u.display_name !== '')
          ? u.display_name : (u.kind === 'core' ? '' : (u.title || u.key));
        return `<div class="ver-row">
          <span class="ver-kind">${esc(KIND[u.kind] || u.kind)}</span>
          ${title ? `<span class="ver-title">${esc(title)}</span>` : ''}
          <span class="ver-num">v${esc(u.version)}</span>
        </div>`;
      }).join('') : '<p class="hint">读不出来。</p>';
    }

    // 可更新
    const items = (upd.items || []).filter(i => i.newer);
    if (ub) {
      if (!items.length) {
        ub.innerHTML = '<p class="hint">当前都是最新版本 ✅</p>';
      } else {
        ub.innerHTML = items.map(i => `
          <div class="ver-row upd">
            <span class="ver-title">${esc(i.title)}</span>
            <span class="ver-num">${esc(i.local_version)} →
              ${esc(i.remote_version)}</span>
            ${i.can_update
              ? `<button class="btn primary sm" data-upd="${esc(i.key)}">更新</button>`
              : (i.can_download
                 ? `<button class="btn ghost sm" data-dl="${esc(i.key)}">下载</button>`
                 : '<span class="hint">仅提示</span>')}
          </div>`).join('');
        ub.querySelectorAll('[data-upd]').forEach(b => {
          b.onclick = async () => {
            if (!confirm('更新前会自动备份，确认继续？')) return;
            try {
              const rr = await versionPost('update',
                { unit_key: b.dataset.upd });
              toast('已更新（已备份，可回滚）', 'ok');
              loadVersion();
            } catch (e) {
              toast(parseApiError(e, '更新失败'), 'err');
            }
          };
        });
        ub.querySelectorAll('[data-dl]').forEach(b => {
          b.onclick = async () => {
            try {
              const rr = await versionPost('build_package',
                { unit_keys: [b.dataset.dl] });
              toast('交付包已生成：' + String(rr.path || '').split(/[\\/]/).pop(),
                    'ok');
            } catch (e) {
              toast(parseApiError(e, '生成失败'), 'err');
            }
          };
        });
      }
    }

    // 历史
    const h = await versionPost('history', { limit: 20 });
    const hb = $('#verHistory');
    if (hb) {
      const hist = h.history || [];
      hb.innerHTML = hist.length ? hist.map(x => `
        <div class="ver-row">
          <span class="ver-kind">${esc(x.action)}</span>
          <span class="ver-title">${esc(x.unit_key)}</span>
          <span class="ver-num">${esc(x.from_ver)} → ${esc(x.to_ver)}
            ${x.ok ? '' : '（失败）'}</span>
          ${x.backup ? `<button class="btn ghost sm" data-rb="${esc(x.id)}">回滚</button>` : ''}
        </div>`).join('') : '<p class="hint">还没有更新记录。</p>';
      hb.querySelectorAll('[data-rb]').forEach(b => {
        b.onclick = async () => {
          if (!confirm('回滚到这次更新之前？')) return;
          try {
            await versionPost('rollback', { history_id: b.dataset.rb });
            toast('已回滚', 'ok');
            loadVersion();
          } catch (e) {
            toast(parseApiError(e, '回滚失败'), 'err');
          }
        };
      });
    }
  } catch (e) {
    if (ul) ul.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

function initVersionUI() {
  const sel = $('#selSyncPolicy');
  if (sel) {
    sel.onchange = async () => {
      try {
        await versionPost('policy', { policy: sel.value });
        toast('同步方式已切换', 'ok');
        loadVersion();
      } catch (e) {
        toast(parseApiError(e, '切换失败'), 'err');
        loadVersion();
      }
    };
  }
  const b = $('#btnRefreshVer');
  if (b) b.onclick = loadVersion;
  const sb = $('#btnSnapRefresh');
  if (sb) sb.onclick = loadSnapshots;
  // ⭐ PWA 检查更新按钮（2026-11-26）
  const pb = $('#btnPwaCheck');
  if (pb) pb.onclick = pwaCheckUpdate;
}

// ══════════════════════════════════════════════════════════════
//  主题皮肤（订阅行业包解锁 · 切换只改视觉）
//  ⛔ 切换走服务端判定（未解锁 → 403）
// ══════════════════════════════════════════════════════════════
let THEME_VARS = {};      // {theme_key: {var: value}}

async function loadThemes() {
  try {
    const r = await api('/api/themes', {
      method: 'POST',
      body: JSON.stringify({ action: 'css', tenant: TENANT })
    });
    THEME_VARS = r.vars || {};
    applyTheme(r.current || 'default');
  } catch (e) { /* 读不到就用默认 */ }
}

function applyTheme(key) {
  // ⛔⛔⛔ **只改 data-theme 属性，绝不内联 CSS 变量**
  //   原来用 root.style.setProperty() 内联注入
  //   → 内联样式优先级**高于**任何 CSS 规则
  //   → `[data-theme="beauty"]` 的定义被完全压制 → **主题文件形同虚设**
  //   → 实测：注入 data-theme 后页面颜色毫无变化
  //   → 修法：变量由 themes.css 的 [data-theme=xxx] 提供
  //     → 切换 = 换一个属性值 → **浏览器自动重算样式**（秒切、零 JS 成本）
  //     → 且**天然保证「换皮肤不改布局」**（CSS 里只有变量）
  const root = document.documentElement;
  root.setAttribute('data-theme', key || 'default');
  try { localStorage.setItem('saap_theme', key || 'default'); } catch (_) {}
  // ⭐ **行业包主色**：只覆盖 `--accent` 这**一个变量**
  //   主题B 的其余视觉全部由 CSS 规则决定 → 仍是"纯 CSS 切换"
  applyIndustryAccent();
}

/**
 * ⭐ **行业包主色覆盖**（主题B 的 --accent 跟随行业包）
 *  · ⛔ 未订阅任何行业包 → 移除变量 → 回落到 themes.css 的默认色
 *  · ⛔ 非 industry 主题 → 一律移除（主题A 的主色固定 #c0392b）
 */
async function applyIndustryAccent() {
  try {
    const root = document.documentElement;
    if (root.getAttribute('data-theme') !== 'industry') {
      root.style.removeProperty('--accent');
      return;
    }
    const r = await api('/api/themes', {
      method: 'POST',
      body: JSON.stringify({ action: 'list', tenant: TENANT })
    });
    const accent = (r.accent || '').trim();
    if (accent) root.style.setProperty('--accent', accent);
    else root.style.removeProperty('--accent');
  } catch (_) {
    /* 主色取不到不影响主流程 */
  }
}

async function loadThemeList() {
  const box = $('#themeList');
  const chip = $('#themeCurrentChip');
  try {
    const r = await api('/api/themes', {
      method: 'POST',
      body: JSON.stringify({ action: 'list', tenant: TENANT })
    });
    if (chip) chip.textContent = r.current_name || '默认商务';
    if (!box) return;
    const list = r.themes || [];
    box.innerHTML = list.map(t => `
      <div class="theme-card ${t.active ? 'on' : ''} ${t.unlocked ? '' : 'locked'}"
           data-theme-key="${esc(t.key)}">
        <div class="theme-top">
          <span class="theme-ico">${esc(t.icon || '🎨')}</span>
          <span class="theme-name">${esc(t.name)}</span>
          ${t.active ? '<span class="pill ok">使用中</span>' : ''}
          ${!t.unlocked ? '<span class="pill warn">未解锁</span>' : ''}
        </div>
        <p class="hint">${esc(t.desc || '')}</p>
        ${t.unlocked
          ? (t.active ? '' :
             `<button class="btn primary sm" data-settheme="${esc(t.key)}">切换</button>`)
          : `<button class="btn ghost sm" data-locktheme="${esc(t.key)}">需订阅行业包</button>`}
      </div>`).join('');
    box.querySelectorAll('[data-settheme]').forEach(b => {
      b.onclick = async () => {
        try {
          const rr = await api('/api/themes', {
            method: 'POST',
            body: JSON.stringify({ action: 'set', tenant: TENANT,
                                  theme_key: b.dataset.settheme })
          });
          applyTheme(rr.theme_key || b.dataset.settheme);
          toast('已切换风格', 'ok');
          loadThemeList();
        } catch (e) {
          toast(parseApiError(e, '切换失败'), 'err');
        }
      };
    });
    box.querySelectorAll('[data-locktheme]').forEach(b => {
      b.onclick = () => {
        toast('订阅任意一个行业包，就能解锁「行业质感」风格', 'err');
      };
    });
  } catch (e) {
    if (box) box.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

function initThemeUI() {
  // ⭐ 启动时先应用本地缓存（秒切，不等接口）
  // ⛔⛔⛔ **严格两套**（2026-11-25 双主题规范）
  //   只认 default / industry
  //   → 旧版本残留的 base / beauty / catering 一律回落 default
  //   → 避免旧 key 让页面落在"没有样式定义"的状态
  try {
    const saved = localStorage.getItem('saap_theme');
    const ALLOWED = ['default', 'industry'];
    if (saved && ALLOWED.includes(saved)) {
      document.documentElement.setAttribute('data-theme', saved);
    } else {
      document.documentElement.setAttribute('data-theme', 'default');
    }
  } catch (_) {}
}

// ══════════════════════════════════════════════════════════════
//  行业包集市 + 详情预览（2026-11-25）
//  ⛔ 付费墙在服务端（free 档 → 403）
// ══════════════════════════════════════════════════════════════
let PACK_MARKET = [];

async function loadPackMarket() {
  const box = $('#packList');
  try {
    const r = await api('/api/packs/showcase', {
      method: 'POST',
      body: JSON.stringify({ action: 'market', tenant: TENANT })
    });
    PACK_MARKET = r.items || [];
    const chip = $('#packPlanChip');
    if (chip) chip.textContent = r.is_paid_plan ? '已订阅基础套餐' : '免费版';
    const hint = $('#packPriceHint');
    if (hint) {
      hint.innerHTML = r.is_paid_plan
        ? '你可以直接开通行业包，加购后总价 = 基础 + 包价。'
        : '⚠️ <strong>行业包需要先订阅基础套餐</strong>（免费版不能加购）。';
    }
    if (!box) return;
    if (!PACK_MARKET.length) {
      box.innerHTML = '<p class="hint">暂时没有行业包。</p>';
      return;
    }
    box.innerHTML = PACK_MARKET.map(p => {
      const st = p.state || {};
      const cls = st.subscribed ? 'ok' : (st.trial_active ? 'warn' : 'lock');
      const label = st.subscribed ? '已开通'
                  : (st.trial_active ? '试用中 ' + st.trial_days_left + ' 天'
                  : '未解锁');
      const acts = st.subscribed
        ? '<span class="pack-owned">✓ 已开通</span>'
        : (st.can_trial
           ? `<button class="btn ghost sm" data-ptrial="${esc(p.id)}">试用 ${p.trial_days} 天</button>
              <button class="btn primary sm" data-pbuy="${esc(p.id)}">${p.price} 元/月</button>`
           : '<button class="btn ghost sm" data-plock="1">需订阅基础套餐</button>');
      return `<div class="pack-item ${st.subscribed ? 'owned' : ''}">
        <div class="pack-head">
          <span class="pack-icon">${esc(p.icon || '🧰')}</span>
          <strong>${esc(p.name)}</strong>
          <span class="pill ${cls}">${esc(label)}</span>
          ${p.demo ? '<span class="pack-tag">示范</span>' : ''}
        </div>
        <p>${esc(p.summary || '')}</p>
        ${p.capability_preview && p.capability_preview.length
          ? `<div class="pack-tags">${p.capability_preview.map(c =>
              `<span class="pack-tag">${esc(c.name)}</span>`).join('')}
             ${p.capability_count > p.capability_preview.length
                ? `<span class="pack-tag">+${p.capability_count - p.capability_preview.length}</span>` : ''}
             </div>` : ''}
        <div class="pack-actions">
          ${acts}
          <button class="btn ghost sm" data-pdetail="${esc(p.id)}">看详情</button>
        </div>
      </div>`;
    }).join('');

    // 详情
    box.querySelectorAll('[data-pdetail]').forEach(b => {
      b.onclick = () => openPackDetail(b.dataset.pdetail);
    });
    // 试用
    box.querySelectorAll('[data-ptrial]').forEach(b => {
      b.onclick = async () => {
        if (!confirm('开始 7 天试用？试用期内这个包的功能都能用。')) return;
        try {
          const rr = await api('/api/packs/showcase', {
            method: 'POST',
            body: JSON.stringify({ action: 'buy', tenant: TENANT,
                                  pack_id: b.dataset.ptrial, trial: true })
          });
          toast(rr.message || '试用已开启', 'ok');
          loadPackMarket(); loadBilling();
        } catch (e) {
          toast(parseApiError(e, '开通失败'), 'err');
        }
      };
    });
    // 购买
    box.querySelectorAll('[data-pbuy]').forEach(b => {
      b.onclick = async () => {
        const p = PACK_MARKET.find(x => x.id === b.dataset.pbuy);
        if (!p) return;
        const total = 29 + p.price;
        if (!confirm(`基础 29 元 + ${p.name} ${p.price} 元\n合计 ${total} 元/月，确定订阅？`))
          return;
        try {
          const rr = await api('/api/packs/showcase', {
            method: 'POST',
            body: JSON.stringify({ action: 'buy', tenant: TENANT,
                                  pack_id: b.dataset.pbuy })
          });
          toast(rr.message || '已开通', 'ok');
          loadPackMarket(); loadBilling();
        } catch (e) {
          toast(parseApiError(e, '开通失败'), 'err');
        }
      };
    });
    // 锁定
    box.querySelectorAll('[data-plock]').forEach(b => {
      b.onclick = () => {
        toast('行业包需要先订阅基础套餐（29 元/月）', 'err');
      };
    });
  } catch (e) {
    if (box) box.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

async function openPackDetail(packId) {
  const head = $('#pdHead');
  const caps = $('#pdCaps');
  const tpl = $('#pdTpl');
  const buy = $('#pdBuy');
  if (head) head.innerHTML = '<p class="hint">读取中…</p>';
  try {
    const r = await api('/api/packs/showcase', {
      method: 'POST',
      body: JSON.stringify({ action: 'detail', tenant: TENANT,
                            pack_id: packId })
    });
    const p = r.pack || {};
    const st = r.state || {};
    if (head) {
      head.innerHTML = `
        <div class="pd-title">
          <span class="pack-icon">${esc(p.icon || '🧰')}</span>
          <div>
            <h2>${esc(p.name)}</h2>
            <p class="hint">${esc(p.summary || '')}</p>
          </div>
        </div>
        <div class="pd-meta">
          <span class="pill ${st.subscribed ? 'ok' : (st.trial_active ? 'warn' : 'lock')}">
            ${esc(st.label || '')}</span>
          <span class="hint">${r.price} 元/月 · 试用 ${r.trial_days} 天</span>
        </div>`;
    }
    if (caps) {
      const list = r.capabilities || [];
      caps.innerHTML = list.length ? list.map(c => `
        <div class="pd-cap">
          <strong>${esc(c.name)}</strong>
          <p class="hint">${esc(c.desc || '')}</p>
          <span class="pack-tag">${esc(c.category || '')}</span>
        </div>`).join('') : '<p class="hint">这个包的能力还在整理中。</p>';
    }
    if (tpl) {
      const list = r.templates || [];
      tpl.innerHTML = list.length ? list.map(t => `
        <div class="pd-cap">
          <strong>${esc(t.name || t.key)}</strong>
          ${t.desc ? `<p class="hint">${esc(t.desc)}</p>` : ''}
          <span class="pack-tag">${t.mine ? '我的模板' : '预置模板'}</span>
        </div>`).join('') : '<p class="hint">暂无配套模板。</p>';
    }
    if (buy) {
      if (st.subscribed) {
        buy.innerHTML = '<div class="notice ok">✅ 这个包已经开通了，功能直接可用。</div>';
      } else if (st.is_paid_plan) {
        buy.innerHTML = `
          <p class="hint">
            基础套餐 29 元/月 + 这个包 ${r.price} 元/月
            = <strong>${29 + r.price} 元/月</strong>
          </p>
          <div class="tpl-actions">
            <button class="btn ghost" id="pdTrial">先试用 ${r.trial_days} 天</button>
            <button class="btn btn-primary" id="pdBuy">立即订阅</button>
          </div>`;
        const bt = $('#pdTrial');
        if (bt) bt.onclick = async () => {
          try {
            const rr = await api('/api/packs/showcase', {
              method: 'POST',
              body: JSON.stringify({ action: 'buy', tenant: TENANT,
                                    pack_id: packId, trial: true })
            });
            toast(rr.message || '试用已开启', 'ok');
            openPackDetail(packId); loadPackMarket();
          } catch (e) { toast(parseApiError(e, '试用失败'), 'err'); }
        };
        const bb = $('#pdBuy');
        if (bb) bb.onclick = async () => {
          if (!confirm(`合计 ${29 + r.price} 元/月，确定订阅？`)) return;
          try {
            const rr = await api('/api/packs/showcase', {
              method: 'POST',
              body: JSON.stringify({ action: 'buy', tenant: TENANT,
                                    pack_id: packId })
            });
            toast(rr.message || '已开通', 'ok');
            openPackDetail(packId); loadPackMarket();
          } catch (e) { toast(parseApiError(e, '开通失败'), 'err'); }
        };
      } else {
        buy.innerHTML = `
          <div class="notice warn">
            ⚠️ ${esc(st.block_reason || '需要先订阅基础套餐')}
          </div>
          <p class="hint">基础套餐 29 元/月，含基础功能 + 7 天试用。</p>
          <div class="tpl-actions">
            <button class="btn btn-primary" id="pdSubBase">订阅基础套餐</button>
          </div>`;
        const sb = $('#pdSubBase');
        if (sb) sb.onclick = async () => {
          try {
            const rr = await api('/api/subscription', {
              method: 'POST',
              body: JSON.stringify({ action: 'subscribe', tenant: TENANT,
                                    plan: 'basic', trial: true })
            });
            toast('基础套餐已开通（含 7 天试用）', 'ok');
            openPackDetail(packId); loadPackMarket(); loadBilling();
          } catch (e) { toast(parseApiError(e, '订阅失败'), 'err'); }
        };
      }
    }
    // ⛔⛔⛔ **详情页不是主导航 tab**（2026-11-26 评审前修复）
    //   原来用 switchTab('packdetail') → 它会
    //     ① 把所有 .tab 的 active 取消 → 「我的行业」tab 失去高亮
    //        → 商家不知道自己还在哪个页面
    //     ② TAB_LOADERS 里没有 'packdetail' → 逻辑不匹配
    //   ✅ 正确：只切视图，**保持主导航 tab 状态不变**
    $$('.view').forEach(v => v.classList.toggle('active',
                                               v.id === 'view-packdetail'));
    // 「我的行业」tab 保持高亮（它是当前所在的功能区）
    $$('.tab').forEach(t => t.classList.toggle('active',
                                               t.dataset.tab === 'shop'));
    window.scrollTo({ top: 0, behavior: 'smooth' });
  } catch (e) {
    if (head) head.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

// ══════════════════════════════════════════════════════════════
//  做事清单（2026-11-25）
//  按 待启动 / 执行中 / 已完成 / 异常 分组
// ══════════════════════════════════════════════════════════════
let TASK_GROUPS = [];
let TASK_GROUP = 'all';

async function loadTasks() {
  const tabs = $('#taskTabs');
  const list = $('#taskList');
  if (list) list.innerHTML = '<div class="placeholder">正在读你的清单…</div>';
  try {
    const r = await api('/api/tasks', {
      method: 'POST',
      body: JSON.stringify({ action: 'list', tenant: TENANT, limit: 200 })
    });
    TASK_GROUPS = r.groups || [];
    renderTaskTabs();
    renderTaskList();
  } catch (e) {
    if (list) list.innerHTML =
      `<div class="placeholder">读不出来：${esc(parseApiError(e, '未知错误'))}</div>`;
  }
}

function renderTaskTabs() {
  const box = $('#taskTabs');
  if (!box) return;
  const total = TASK_GROUPS.reduce((s, g) => s + (g.count || 0), 0);
  const all = `<button class="task-tab${TASK_GROUP === 'all' ? ' active' : ''}"
      data-tg="all">全部 <b>${total}</b></button>`;
  const rest = TASK_GROUPS.map(g =>
    `<button class="task-tab ${g.key}${TASK_GROUP === g.key ? ' active' : ''}"
      data-tg="${esc(g.key)}">${esc(g.label)} <b>${g.count || 0}</b></button>`).join('');
  box.innerHTML = all + rest;
  box.querySelectorAll('[data-tg]').forEach(b => {
    b.onclick = () => { TASK_GROUP = b.dataset.tg; renderTaskTabs(); renderTaskList(); };
  });
}

function renderTaskList() {
  const box = $('#taskList');
  const title = $('#taskGroupTitle');
  const count = $('#taskGroupCount');
  if (!box) return;

  let items = [];
  let label = '全部';
  if (TASK_GROUP === 'all') {
    TASK_GROUPS.forEach(g => { items = items.concat(g.items || []); });
    items.sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
  } else {
    const g = TASK_GROUPS.find(x => x.key === TASK_GROUP);
    items = (g && g.items) || [];
    label = (g && g.label) || '全部';
  }
  if (title) title.textContent = label;
  if (count) count.textContent = items.length + ' 件事';

  if (!items.length) {
    const tips = {
      all: '还没有任务。到「做事」里说一句话，我就能帮你跑起来。',
      pending: '没有待启动的任务。',
      running: '现在没有正在跑的任务。',
      done: '还没有完成的任务。',
      error: '没有异常任务，都挺顺利。',
    };
    box.innerHTML = `<div class="placeholder">${esc(tips[TASK_GROUP] || '暂时没有任务。')}</div>`;
    return;
  }

  box.innerHTML = items.map(t => {
    const g = t.group || 'done';
    const ts = t.created_at ? new Date(t.created_at * 1000)
      .toLocaleString('zh-CN', { month: '2-digit', day: '2-digit',
                                  hour: '2-digit', minute: '2-digit' }) : '—';
    const dur = t.duration ? Math.round(t.duration) + ' 秒' : '';
    return `<div class="task-item ${g}" data-tdetail="${esc(t.run_id)}">
      <span class="task-dot"></span>
      <div class="task-body">
        <div class="task-title">${esc(t.title)}</div>
        <div class="task-meta">
          <span class="pill ${g}">${esc(t.group_label)}</span>
          <span class="task-tool">${esc(t.agent_name)}</span>
          ${t.pack_id ? `<span class="task-pack">${esc(String(t.pack_id).replace('pack.', ''))}</span>` : ''}
          <span class="task-time">${esc(ts)}</span>
          ${dur ? `<span class="task-time">${esc(dur)}</span>` : ''}
        </div>
      </div>
      <span class="task-arrow">›</span>
    </div>`;
  }).join('');

  box.querySelectorAll('[data-tdetail]').forEach(el => {
    el.onclick = () => openTaskDetail(el.dataset.tdetail);
  });
}

async function openTaskDetail(runId) {
  try {
    const r = await api('/api/tasks', {
      method: 'POST',
      body: JSON.stringify({ action: 'detail', tenant: TENANT, run_id: runId })
    });
    const t = r.task || {};
    const steps = r.steps || [];
    const prov = r.provenance || {};
    const modal = document.createElement('div');
    modal.className = 'task-modal';
    modal.innerHTML = `
      <div class="task-modal-box">
        <div class="task-modal-head">
          <strong>${esc(t.title || '任务详情')}</strong>
          <button class="task-modal-x" data-close="1">✕</button>
        </div>
        <div class="task-modal-body">
          <div class="task-meta">
            <span class="pill ${esc(t.group || '')}">${esc(t.group_label || '')}</span>
            <span class="task-tool">${esc(t.agent_name || '')}</span>
            ${t.pack_id ? `<span class="task-pack">${esc(String(t.pack_id).replace('pack.', ''))}</span>` : ''}
            <span class="task-time">${t.created_at ? new Date(t.created_at * 1000).toLocaleString('zh-CN') : ''}</span>
            ${t.duration ? `<span class="task-time">耗时 ${Math.round(t.duration)} 秒</span>` : ''}
          </div>

          ${steps.length ? `<h4>执行过程</h4>
            <div class="task-steps">${steps.map(s => `
              <div class="task-step ${esc(s.status || '')}">
                <span class="task-step-dot"></span>
                <div>
                  <strong>${esc(s.name)}</strong>
                  ${s.detail ? `<p>${esc(s.detail)}</p>` : ''}
                </div>
              </div>`).join('')}</div>` : ''}

          ${r.reply ? `<h4>结果</h4>
            <div class="task-reply">${esc(r.reply)}</div>` : ''}

          ${Object.keys(prov).length ? `<h4>溯源</h4>
            <div class="task-prov">${Object.entries(prov)
              .filter(([k]) => !MERCHANT_HIDDEN_PROV.includes(k))
              .map(([k, v]) =>
              `<div><span>${esc(k)}</span><b>${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</b></div>`).join('')}</div>`
            : `<p class="hint">这条任务没有溯源信息（平台侧待排查）。</p>`}
        </div>
      </div>`;
    document.body.appendChild(modal);
    modal.querySelector('[data-close]').onclick = () => modal.remove();
    modal.onclick = (e) => { if (e.target === modal) modal.remove(); };
  } catch (e) {
    toast(parseApiError(e, '读不出来'), 'err');
  }
}

// ══════════════════════════════════════════════════════════════
//  业务库快照（2026-11-25）
//  ⛔ 恢复默认禁止覆盖 → 必须显式确认
// ══════════════════════════════════════════════════════════════
// ⭐ 业务库目录（与后端隔离策略一致：显式传，不让服务端用默认值）
const SNAP_DB_DIR = '07_知识库';

async function loadSnapshots() {
  const box = $('#snapList');
  if (!box) return;
  box.innerHTML = '<p class="hint">正在读快照…</p>';
  try {
    const r = await api('/api/version', {
      method: 'POST',
      body: JSON.stringify({ action: 'snapshots', db_dir: SNAP_DB_DIR })
    });
    const list = r.snapshots || [];
    if (!list.length) {
      box.innerHTML =
        '<p class="hint">还没有快照。每次更新前会自动存一份。</p>';
      return;
    }
    box.innerHTML = list.map(s => {
      const ts = s.created_at
        ? new Date(s.created_at * 1000).toLocaleString('zh-CN') : '—';
      const kb = s.size ? Math.round(s.size / 1024) + ' KB' : '—';
      return `<div class="snap-item">
        <div class="snap-info">
          <strong>${esc(s.version || '未知版本')}</strong>
          <div class="snap-meta">
            <span>${esc(ts)}</span>
            <span>${esc(kb)}</span>
            <span>${(s.files || []).length} 个库</span>
          </div>
          ${s.note ? `<div class="hint">${esc(s.note)}</div>` : ''}
        </div>
        <button class="btn ghost sm" data-snap-restore="${esc(s.name)}">
          恢复
        </button>
      </div>`;
    }).join('');

    box.querySelectorAll('[data-snap-restore]').forEach(b => {
      b.onclick = async () => {
        const name = b.dataset.snapRestore;
        // ⛔⛔⛔ **两次确认**（覆盖业务数据是不可逆动作）
        const w1 = confirm(
          `确定要用这个快照覆盖当前业务数据吗？\n\n` +
          `快照：${name}\n\n` +
          `当前的数据会被替换，这一步不能撤销。`);
        if (!w1) return;
        const w2 = confirm(
          '再确认一次：真的要用这个快照覆盖吗？\n' +
          '（建议先导出当前数据做备份）');
        if (!w2) return;
        try {
          const r = await api('/api/version', {
            method: 'POST',
            body: JSON.stringify({
              action: 'snapshot_restore',
              db_dir: SNAP_DB_DIR,
              snapshot: name,
              overwrite: true          // ⭐ 显式确认覆盖
            })
          });
          toast('已恢复：' + (r.restored || []).length + ' 个库', 'ok');
          loadSnapshots();
        } catch (e) {
          toast(parseApiError(e, '恢复失败'), 'err');
        }
      };
    });
  } catch (e) {
    box.innerHTML =
      `<p class="hint">读不出来：${esc(parseApiError(e, '未知错误'))}</p>`;
  }
}

// ══════════════════════════════════════════════════════════════
//  PWA 版本入口（2026-11-26）
//  ⛔ 只做「显示版本 + 检查更新」两个动作
//  ⛔ 不改动任何现有业务逻辑
// ══════════════════════════════════════════════════════════════
async function loadPwaVersion() {
  const build = $('#pwaBuild');
  const log = $('#pwaVersionLog');
  if (!build && !log) return;
  try {
    const r = await api('/api/platform/version', {
      method: 'POST', body: JSON.stringify({ action: 'manifest' })
    });
    if (build) build.textContent = (r.build || '未知') + ' · '
      + (r.unit_count || 0) + ' 个组件';
    // ⭐ 记录当前 hash（供下次比对）
    try {
      if (r.current_hash) {
        localStorage.setItem('saap_pwa_hash', r.current_hash);
      }
    } catch (_) { /* 隐私模式可能禁写 */ }
  } catch (e) {
    if (build) build.textContent = '读不出来（服务器连接失败）';
  }
}

async function pwaCheckUpdate() {
  const log = $('#pwaVersionLog');
  if (log) log.innerHTML = '<div class="hint">正在检查…</div>';
  if (!window.PWA || typeof window.PWA.manualCheck !== 'function') {
    if (log) log.innerHTML = '<div class="hint">当前环境不支持版本检查</div>';
    return;
  }
  // ⭐ **更新前必须先做前置检查**（业务快照 + 业务目录保护校验）
  //   → PC 与移动端规则一致（都走同一个后端接口）
  try {
    const pre = await api('/api/platform/version', {
      method: 'POST', body: JSON.stringify({ action: 'prepare' })
    });
    if (!pre.ok) {
      if (log) log.innerHTML =
        '<div class="hint" style="color:var(--danger-text)">'
        + esc(pre.error || '更新前置检查未通过') + '</div>';
      toast('更新前置检查未通过，已取消', 'err');
      return;
    }
  } catch (e) {
    if (log) log.innerHTML =
      '<div class="hint" style="color:var(--danger-text)">'
      + esc(parseApiError(e, '前置检查失败')) + '</div>';
    return;
  }
  const r = await window.PWA.manualCheck();
  if (log) {
    if (r && r.ok && r.has_update) {
      log.innerHTML = '<div class="hint" style="color:var(--ok-text)">'
        + '发现新版本 —— 点提示条上的「重启」即可生效</div>';
    } else if (r && r.ok) {
      log.innerHTML = '<div class="hint">已是最新版本</div>';
    } else {
      log.innerHTML = '<div class="hint" style="color:var(--danger-text)">'
        + esc((r && r.error) || '检查失败') + '</div>';
    }
  }
}
