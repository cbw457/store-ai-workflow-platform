/* ══════════════════════════════════════════════════════════════════════
   超级中控后台 · 前端
   ══════════════════════════════════════════════════════════════════════ */
'use strict';

const MC = {
  key: sessionStorage.getItem('mc_key') || '',
  view: 'overview',
};

const $ = (s, r) => (r || document).querySelector(s);
const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

async function mcPost(path, body) {
  const r = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-MC-Key': MC.key },
    body: JSON.stringify(Object.assign({ platform_key: MC.key }, body || {}))
  });
  return { status: r.status, data: await r.json().catch(() => ({})) };
}

function mcToast(msg, kind) {
  let t = $('#mcToast');
  if (!t) {
    t = document.createElement('div');
    t.id = 'mcToast';
    t.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:99;'
      + 'padding:9px 14px;border-radius:5px;font-size:12.5px;max-width:420px;'
      + 'box-shadow:0 6px 20px rgba(0,0,0,.4)';
    document.body.appendChild(t);
  }
  t.textContent = msg;
  t.style.background = kind === 'err' ? '#3a1614' : '#12301f';
  t.style.color = kind === 'err' ? '#f0655a' : '#35c48b';
  t.style.border = '1px solid ' + (kind === 'err' ? 'rgba(240,101,90,.4)' : 'rgba(53,196,139,.4)');
  t.style.display = 'block';
  clearTimeout(t._h);
  t._h = setTimeout(() => { t.style.display = 'none'; }, 3200);
}

/* ══════════ 登录 ══════════ */
async function mcLogin() {
  const key = ($('#mcKey').value || '').trim();
  if (!key) { $('#loginMsg').textContent = '请输入授权码'; return; }
  MC.key = key;
  const { status, data } = await mcPost('/api/mc/login', {});
  if (status === 200 && data.ok) {
    sessionStorage.setItem('mc_key', key);
    $('#loginGate').classList.add('hidden');
    $('#mcApp').classList.remove('hidden');
    mcRender();
  } else {
    $('#loginMsg').textContent = data.error || '授权码不正确';
  }
}

function mcLogout() {
  sessionStorage.removeItem('mc_key');
  MC.key = '';
  location.reload();
}

/* ══════════ 视图路由 ══════════ */
const MC_VIEWS = {
  overview: mcViewOverview,
  tenants: mcViewTenants,
  runs: mcViewRuns,
  demands: mcViewDemands,
  subs: mcViewSubs,
  invites: mcViewInvites,
  versions: mcViewVersions,
  report: mcViewReport,
  audit: mcViewAudit,
  // ⭐ 轮子资产后台（2026-11-26 阶段二）
  wheels: mcViewWheels,
  wfcanvas: mcViewWfCanvas,
  wfdemands: mcViewWfDemands,
};

function mcRender() {
  const fn = MC_VIEWS[MC.view] || mcViewOverview;
  fn();
}

$$('.mc-nav').forEach(b => {
  b.onclick = () => {
    $$('.mc-nav').forEach(x => x.classList.remove('active'));
    b.classList.add('active');
    MC.view = b.dataset.v;
    mcRender();
  };
});

/* ══════════ ① 全局总览 ══════════ */
async function mcViewOverview() {
  const { data } = await mcPost('/api/mc/overview', {});
  const c = data.core || {};
  const m = $('#mcMain');
  const kpi = (l, v, s, cls) => `<div class="mc-kpi ${cls || ''}">
    <div class="k-l">${esc(l)}</div><div class="k-v">${esc(v)}</div>
    ${s ? `<div class="k-s">${esc(s)}</div>` : ''}</div>`;

  const planDist = Object.entries(c.plan_dist || {})
    .map(([k, v]) => `<span class="mc-pill info">${esc(k)} ${v}</span>`)
    .join(' ') || '<span class="mc-pill dim">无</span>';

  const heat = (data.capability_heat || []).slice(0, 12);
  const maxHeat = Math.max(1, ...heat.map(h => h.calls));
  const heatRows = heat.map(h => {
    const rate = h.success_rate;
    const cls = rate >= 90 ? 'ok' : (rate >= 60 ? 'warn' : 'err');
    return `<tr>
      <td class="mono">${esc(h.agent)}</td>
      <td class="mono">${h.calls}</td>
      <td style="width:150px"><div class="mc-bar ${cls}">
        <i style="width:${Math.round(h.calls / maxHeat * 100)}%"></i></div></td>
      <td class="mono"><span class="mc-pill ${cls}">${rate}%</span></td>
      <td class="mono">${esc(Object.entries(h.statuses || {})
        .map(([k, v]) => k + ':' + v).join(' '))}</td>
    </tr>`;
  }).join('');

  const alerts = (data.alerts || []).map(a =>
    `<tr><td><span class="mc-pill ${a.level === 'error' ? 'err' : 'warn'}">
      ${esc(a.kind)}</span></td>
      <td>${esc(a.message)}</td>
      <td class="mono">${a.count}</td></tr>`).join('')
    || '<tr><td colspan="3" class="mc-empty">暂无异常</td></tr>';

  const shortcuts = (data.shortcuts || []).map(s =>
    `<button class="mc-btn sm" data-short="${esc(s.key)}">
      ${esc(s.label)}${s.count ? ' (' + s.count + ')' : ''}</button>`).join(' ');

  m.innerHTML = `
    <div class="mc-card">
      <h3>核心大盘 <small>生成于 ${new Date(data.generated_at * 1000).toLocaleString('zh-CN')}</small></h3>
      <div class="mc-grid c6">
        ${kpi('商家总数', c.total_tenants || 0)}
        ${kpi('今日活跃', c.active_today || 0)}
        ${kpi('7 日活跃', c.active_7d || 0)}
        ${kpi('付费商家', c.paid_users || 0, '转化 ' + (c.conversion || 0) + '%', 'ok')}
        ${kpi('试用中', c.trial_users || 0, '', 'warn')}
        ${kpi('内推体验', c.invite_users || 0)}
      </div>
      <div style="margin-top:10px">套餐分布：${planDist}</div>
    </div>

    <div class="mc-card">
      <h3>快捷入口</h3>
      <div style="display:flex;gap:8px;flex-wrap:wrap">${shortcuts}</div>
    </div>

    <div class="mc-grid c2">
      <div class="mc-card">
        <h3>能力热度看板 <small>按智能体聚合</small></h3>
        <div class="mc-scroll">
          <table class="mc-table">
            <thead><tr><th>工具</th><th>调用</th><th>占比</th>
            <th>成功率</th><th>状态分布</th></tr></thead>
            <tbody>${heatRows || '<tr><td colspan="5" class="mc-empty">暂无数据</td></tr>'}</tbody>
          </table>
        </div>
      </div>

      <div class="mc-card">
        <h3>异常告警 <small>匹配失败 / 报错 / 推送 / 付费墙 / 版本</small></h3>
        <table class="mc-table">
          <thead><tr><th>类型</th><th>说明</th><th>次数</th></tr></thead>
          <tbody>${alerts}</tbody>
        </table>
      </div>
    </div>`;

  $$('[data-short]').forEach(b => {
    b.onclick = () => {
      const k = b.dataset.short;
      if (k === 'demands') MC_VIEWS.demands();
      else if (k === 'tenants') MC_VIEWS.tenants();
      else if (k === 'invites') MC_VIEWS.invites();
      else MC_VIEWS.report();
      const nav = $$('.mc-nav').find(x => x.dataset.v === k);
      if (nav) nav.click();
    };
  });
}

/* ══════════ ② 租户/商家 ══════════ */
async function mcViewTenants() {
  const q = $('#mcTenantQ') ? $('#mcTenantQ').value : '';
  const { data } = await mcPost('/api/mc/tenants', { q: q });
  const rows = (data.items || []).map(t => {
    const flagCls = t.flag === 'frozen' ? 'err'
                  : (t.flag === 'watch' ? 'warn' : 'ok');
    const planCls = t.plan === 'free' ? 'dim' : 'ok';
    const packs = (t.packs || []).filter(p => p.active).map(p =>
      `<span class="mc-pill info">${esc(p.pack_id.replace('pack.', ''))}</span>`).join(' ')
      || '<span class="mc-pill dim">无</span>';
    return `<tr>
      <td class="mono">${esc(t.tenant_masked)}</td>
      <td><span class="mc-pill ${planCls}">${esc(t.plan)}</span></td>
      <td>${packs}</td>
      <td>${t.trial_active ? `<span class="mc-pill warn">试用 ${t.trial_days_left || ''}</span>` : ''}
          ${t.invite_trial ? '<span class="mc-pill info">内推</span>' : ''}
          ${t.expired ? '<span class="mc-pill err">已到期</span>' : ''}</td>
      <td><span class="mc-pill ${flagCls}">${esc(t.flag)}</span></td>
      <td class="mono">${t.runs || 0}</td>
      <td class="mono">${t.last_run_at ? new Date(t.last_run_at * 1000).toLocaleString('zh-CN') : '—'}</td>
      <td class="nowrap">
        <button class="mc-btn sm" data-tview="${esc(t.tenant)}">档案</button>
        <button class="mc-btn sm" data-tflag="${esc(t.tenant)}">标记</button>
      </td>
    </tr>`;
  }).join('');

  $('#mcMain').innerHTML = `
    <div class="mc-toolbar">
      <input id="mcTenantQ" placeholder="搜索商家代号 / 套餐 / 标签" value="${esc(q)}">
      <button class="mc-btn sm" id="btnTenantSearch">搜索</button>
      <span class="mc-pill dim">共 ${data.count || 0} / ${data.total || 0}</span>
    </div>
    <div class="mc-card">
      <h3>全量商家 <small>按最近活跃排序</small></h3>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr><th>商家</th><th>套餐</th><th>行业包</th><th>状态</th>
          <th>标记</th><th>任务</th><th>最近活跃</th><th>操作</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="8" class="mc-empty">暂无商家</td></tr>'}</tbody>
        </table>
      </div>
    </div>`;

  const sb = $('#btnTenantSearch');
  if (sb) sb.onclick = () => mcViewTenants();
  const qi = $('#mcTenantQ');
  if (qi) qi.onkeydown = (e) => { if (e.key === 'Enter') mcViewTenants(); };

  $$('[data-tview]').forEach(b => {
    b.onclick = () => mcTenantDrawer(b.dataset.tview);
  });
  $$('[data-tflag]').forEach(b => {
    b.onclick = () => {
      const t = b.dataset.tflag;
      const flag = prompt('标记（normal 正常 / frozen 冻结 / watch 重点观测）', 'watch');
      if (!flag) return;
      const note = prompt('备注（选填）', '') || '';
      mcPost('/api/mc/flag', { tenant: t, flag: flag, note: note })
        .then(() => { mcToast('已标记'); mcViewTenants(); });
    };
  });
}

async function mcTenantDrawer(tenant) {
  const { data } = await mcPost('/api/mc/tenant', { tenant: tenant });
  if (!data.ok) { mcToast(data.error || '读取失败', 'err'); return; }
  const t = data.tenant || {};
  const tl = (data.timeline || []).slice(0, 30).map(d =>
    `<tr><td class="mono">${esc(d.date)}</td>
     <td class="mono">${d.runs}</td><td class="mono">${d.demands}</td></tr>`).join('');
  const d = document.createElement('div');
  d.className = 'mc-drawer';
  d.innerHTML = `
    <div class="d-head">
      <h4>商家档案 · ${esc(t.tenant_masked || '')}</h4>
      <button class="mc-btn sm" onclick="this.closest('.mc-drawer').remove()">关闭</button>
    </div>
    <div class="mc-card">
      <h3>基本信息</h3>
      <table class="mc-table">
        <tbody>
          <tr><th>套餐</th><td>${esc(t.plan)}</td>
              <th>价格</th><td class="mono">${t.price} 元/月</td></tr>
          <tr><th>试用</th><td>${t.trial_active ? '进行中' : '无'}</td>
              <th>内推</th><td>${t.invite_trial ? '是' : '否'}</td></tr>
          <tr><th>行业包</th><td colspan="3">${(t.packs || []).map(p =>
              esc(p.pack_id)).join('、') || '无'}</td></tr>
          <tr><th>任务数</th><td class="mono">${data.run_count || 0}</td>
              <th>需求数</th><td class="mono">${data.demand_count || 0}</td></tr>
          <tr><th>标记</th><td colspan="3">${esc(t.flag || 'normal')} ${esc(t.note || '')}</td></tr>
        </tbody>
      </table>
    </div>
    <div class="mc-card">
      <h3>使用时序 <small>最近 30 天</small></h3>
      <table class="mc-table">
        <thead><tr><th>日期</th><th>任务</th><th>需求上报</th></tr></thead>
        <tbody>${tl || '<tr><td colspan="3" class="mc-empty">无数据</td></tr>'}</tbody>
      </table>
    </div>
    <div class="mc-card">
      <h3>需求上报样本 <small>已脱敏</small></h3>
      <table class="mc-table">
        <thead><tr><th>时间</th><th>内容（脱敏）</th><th>状态</th></tr></thead>
        <tbody>${(data.demands || []).slice(0, 30).map(x =>
          `<tr><td class="mono">${new Date(x.ts * 1000).toLocaleDateString('zh-CN')}</td>
           <td>${esc(String(x.text || '').slice(0, 40))}</td>
           <td>${esc(x.status || '')}</td></tr>`).join('')}
          || '<tr><td colspan="3" class="mc-empty">无</td></tr>'}</tbody>
      </table>
    </div>`;
  document.body.appendChild(d);
}

/* ══════════ ③ 工作流链路透视 ══════════ */
async function mcViewRuns() {
  const { data } = await mcPost('/api/mc/runs', { limit: 300 });
  const rows = (data.items || []).map(r => {
    const st = r.status;
    const cls = st === 'done' ? 'ok'
              : (st === 'blocked' || st === 'error' ? 'err' : 'warn');
    return `<tr>
      <td class="mono">${esc(r.run_id)}</td>
      <td class="mono">${esc(r.agent_id)}</td>
      <td class="mono">${esc(r.tenant_masked)}</td>
      <td><span class="mc-pill ${cls}">${esc(st)}</span></td>
      <td class="mono">${r.duration ? r.duration.toFixed(2) + 's' : '—'}</td>
      <td class="mono">${new Date(r.created_at * 1000).toLocaleString('zh-CN')}</td>
      <td><button class="mc-btn sm" data-rview="${esc(r.run_id)}">回放</button></td>
    </tr>`;
  }).join('');

  $('#mcMain').innerHTML = `
    <div class="mc-card">
      <h3>运行记录 <small>点击「回放」看单任务全链路</small></h3>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr><th>run_id</th><th>工具</th><th>商家</th><th>状态</th>
          <th>耗时</th><th>时间</th><th></th></tr></thead>
          <tbody>${rows || '<tr><td colspan="7" class="mc-empty">暂无运行记录</td></tr>'}</tbody>
        </table>
      </div>
    </div>`;

  $$('[data-rview]').forEach(b => {
    b.onclick = () => mcRunDrawer(b.dataset.rview);
  });
}

async function mcRunDrawer(runId) {
  const { data } = await mcPost('/api/mc/run', { run_id: runId });
  if (!data.ok) { mcToast(data.error || '读取失败', 'err'); return; }
  const r = data.run || {};
  const steps = data.steps || [];
  const provOk = data.provenance_ok;
  const d = document.createElement('div');
  d.className = 'mc-drawer';
  d.innerHTML = `
    <div class="d-head">
      <h4>全链路回放 · ${esc(r.agent_id)}</h4>
      <button class="mc-btn sm" onclick="this.closest('.mc-drawer').remove()">关闭</button>
    </div>
    <div class="mc-card">
      <h3>运行信息</h3>
      <table class="mc-table"><tbody>
        <tr><th>run_id</th><td class="mono">${esc(r.run_id)}</td></tr>
        <tr><th>商家</th><td class="mono">${esc(r.tenant_masked)}</td></tr>
        <tr><th>状态</th><td>${esc(r.status)}</td></tr>
        <tr><th>耗时</th><td class="mono">${r.duration || 0}s</td></tr>
        <tr><th>溯源</th><td>${provOk
          ? '<span class="mc-pill ok">已带 provenance</span>'
          : '<span class="mc-pill err">缺 provenance（需排查）</span>'}</td></tr>
      </tbody></table>
    </div>
    <div class="mc-card">
      <h3>原始输入</h3>
      <pre>${esc(JSON.stringify(data.input || {}, null, 2))}</pre>
    </div>
    <div class="mc-card">
      <h3>执行步骤 <small>定位卡壳点</small></h3>
      <div class="mc-steps">${steps.map(s => `
        <div class="mc-step ${esc(s.status || '')}">
          <div>
            <div class="s-t">${esc(s.name || s.capability || s.step || '步骤')}</div>
            <div class="s-d">${esc(s.detail || s.desc || '')}</div>
          </div>
        </div>`).join('') || '<div class="mc-empty">无步骤日志</div>'}</div>
    </div>
    <div class="mc-card">
      <h3>最终输出</h3>
      <pre>${esc(JSON.stringify(data.outputs || {}, null, 2))}</pre>
    </div>
    <div class="mc-card">
      <h3>溯源明细</h3>
      <pre>${esc(JSON.stringify(data.provenance || {}, null, 2))}</pre>
    </div>`;
  document.body.appendChild(d);
}

/* ══════════ ④ 待开发需求 ══════════ */
async function mcViewDemands() {
  const { data } = await mcPost('/api/mc/demands', {});
  const items = (data.items || []).map(x => {
    const cls = { pending: 'warn', doing: 'info', shipped: 'ok',
                  paused: 'dim' }[x.op_status] || 'dim';
    return `<tr>
      <td class="mono">${new Date(x.ts * 1000).toLocaleString('zh-CN')}</td>
      <td class="mono">${esc(x.tenant_masked)}</td>
      <td>${esc(x.text_masked)}</td>
      <td class="mono">${x.hits}</td>
      <td><span class="mc-pill ${cls}">${esc(x.op_status)}</span></td>
      <td>${esc(x.category || '—')}</td>
      <td class="nowrap">
        <select data-dstat="${esc(x.id)}" class="mc-btn sm">
          <option value="pending"${x.op_status === 'pending' ? ' selected' : ''}>待评估</option>
          <option value="doing"${x.op_status === 'doing' ? ' selected' : ''}>开发中</option>
          <option value="shipped"${x.op_status === 'shipped' ? ' selected' : ''}>已上线</option>
          <option value="paused"${x.op_status === 'paused' ? ' selected' : ''}>暂搁置</option>
        </select>
      </td>
    </tr>`;
  }).join('');

  const clusters = (data.clusters || []).slice(0, 20).map(c =>
    `<tr><td>${esc(c.text)}</td>
     <td class="mono">${c.count}</td>
     <td class="mono">${c.tenant_count}</td>
     <td class="mono">${esc((c.tenants || []).slice(0, 6).join(' '))}</td></tr>`).join('');

  $('#mcMain').innerHTML = `
    <div class="mc-grid c2">
      <div class="mc-card">
        <h3>需求聚类 <small>同一需求被多少商家提过</small></h3>
        <div class="mc-scroll" style="max-height:300px">
          <table class="mc-table">
            <thead><tr><th>需求</th><th>次数</th><th>商家数</th><th>商家样本</th></tr></thead>
            <tbody>${clusters || '<tr><td colspan="4" class="mc-empty">暂无</td></tr>'}</tbody>
          </table>
        </div>
      </div>
      <div class="mc-card">
        <h3>迭代建议 <small>基于聚类与热度</small></h3>
        <div id="mcInsightBox"><div class="mc-empty">读取中…</div></div>
      </div>
    </div>
    <div class="mc-card">
      <h3>需求池 <small>共 ${data.count || 0} 条 · 原文已脱敏</small></h3>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr><th>时间</th><th>商家</th><th>内容</th><th>次数</th>
          <th>状态</th><th>行业</th><th>流转</th></tr></thead>
          <tbody>${items || '<tr><td colspan="7" class="mc-empty">暂无需求</td></tr>'}</tbody>
        </table>
      </div>
    </div>`;

  $$('[data-dstat]').forEach(sel => {
    sel.onchange = async () => {
      await mcPost('/api/mc/demand_status', {
        demand_id: sel.dataset.dstat, status: sel.value });
      mcToast('已更新状态');
      mcViewDemands();
    };
  });

  const { data: ins } = await mcPost('/api/mc/insights', {});
  const box = $('#mcInsightBox');
  if (box) {
    const hot = (ins.demand_hot || []).slice(0, 6).map(x =>
      `<tr><td>${esc(x.text)}</td><td class="mono">${x.tenant_count}</td>
       <td class="hint">${esc(x.advice)}</td></tr>`).join('');
    const ref = (ins.tool_refactor || []).slice(0, 6).map(x =>
      `<tr><td class="mono">${esc(x.agent)}</td><td class="mono">${x.success_rate}%</td>
       <td class="hint">${esc(x.advice)}</td></tr>`).join('');
    box.innerHTML = `
      <table class="mc-table">
        <thead><tr><th>高频需求</th><th>商家数</th><th>建议</th></tr></thead>
        <tbody>${hot || '<tr><td colspan="3" class="mc-empty">无</td></tr>'}</tbody>
      </table>
      <table class="mc-table" style="margin-top:10px">
        <thead><tr><th>工具</th><th>成功率</th><th>建议</th></tr></thead>
        <tbody>${ref || '<tr><td colspan="3" class="mc-empty">无</td></tr>'}</tbody>
      </table>`;
  }
}

/* ══════════ ⑤ 订阅与试用 ══════════ */
async function mcViewSubs() {
  const { data } = await mcPost('/api/mc/subscriptions', {});
  const packs = (data.pack_stats || []).map(p => `
    <tr><td class="mono">${esc(p.pack_id)}</td>
      <td class="mono">${p.price} 元</td>
      <td class="mono">${p.subscribed}</td>
      <td class="mono">${p.trial_users || 0}</td>
      <td class="mono">${p.conversion || 0}%</td></tr>`).join('');

  const subs = (data.subscriptions || []).map(s => `
    <tr><td class="mono">${esc(s.tenant_masked)}</td>
      <td>${esc(s.plan)}</td>
      <td class="mono">${s.price}</td>
      <td>${s.trial_kind ? `<span class="mc-pill info">${esc(s.trial_kind)}</span>` : ''}</td>
      <td class="mono">${s.expires_at ? new Date(s.expires_at * 1000).toLocaleDateString('zh-CN') : '—'}</td></tr>`).join('');

  const t = data.trials || {};
  $('#mcMain').innerHTML = `
    <div class="mc-grid c4">
      <div class="mc-kpi"><div class="k-l">基础套餐价</div>
        <div class="k-v">${data.base_price}</div><div class="k-s">元/月</div></div>
      <div class="mc-kpi warn"><div class="k-l">基础试用</div>
        <div class="k-v">${t.base || 0}</div><div class="k-s">人次</div></div>
      <div class="mc-kpi warn"><div class="k-l">行业包试用</div>
        <div class="k-v">${t.pack || 0}</div><div class="k-s">人次</div></div>
      <div class="mc-kpi"><div class="k-l">内推体验</div>
        <div class="k-v">${t.invite || 0}</div><div class="k-s">人次</div></div>
    </div>
    <div class="mc-grid c2">
      <div class="mc-card">
        <h3>行业包转化</h3>
        <table class="mc-table">
          <thead><tr><th>包</th><th>价格</th><th>已购</th><th>试用</th><th>转化率</th></tr></thead>
          <tbody>${packs || '<tr><td colspan="5" class="mc-empty">暂无</td></tr>'}</tbody>
        </table>
      </div>
      <div class="mc-card">
        <h3>订阅明细</h3>
        <div class="mc-scroll">
          <table class="mc-table">
            <thead><tr><th>商家</th><th>套餐</th><th>价格</th><th>来源</th><th>到期</th></tr></thead>
            <tbody>${subs || '<tr><td colspan="5" class="mc-empty">暂无</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    </div>`;
}

/* ══════════ ⑥ 邀请码管控 ══════════ */
async function mcViewInvites() {
  const { data } = await mcPost('/api/mc/invites', { action: 'list' });
  const codes = (data.codes || []).map(c => `
    <tr><td class="mono">${esc(c.code)}</td>
      <td class="mono">${esc(c.day)}</td>
      <td>${c.today ? '<span class="mc-pill ok">今日</span>' : '<span class="mc-pill dim">历史</span>'}</td>
      <td class="mono">${c.used_count}${c.max_uses ? '/' + c.max_uses : ''}</td>
      <td>${c.revoked ? '<span class="mc-pill err">已撤销</span>' :
            (c.valid ? '<span class="mc-pill ok">有效</span>' :
             '<span class="mc-pill warn">失效</span>')}</td>
      <td>${esc(c.note || '')}</td>
      <td><button class="mc-btn sm danger" data-irevoke="${esc(c.code)}">撤销</button></td>
    </tr>`).join('');

  const usage = (data.usage || []).map(u => `
    <tr><td class="mono">${esc(u.code)}</td>
      <td class="mono">${esc(u.tenant)}</td>
      <td class="mono">${new Date(u.used_at * 1000).toLocaleString('zh-CN')}</td></tr>`).join('');

  $('#mcMain').innerHTML = `
    <div class="mc-card">
      <h3>动态邀请码 <small>按日期 HMAC 生成 · 每日轮换</small></h3>
      <div class="mc-toolbar">
        <input id="mcInviteNote" placeholder="备注（选填）">
        <input id="mcInviteMax" type="number" placeholder="使用次数上限（0=不限）"
               value="0" style="width:150px">
        <button class="mc-btn sm" id="btnIssueInvite">签发今日码</button>
      </div>
      <table class="mc-table">
        <thead><tr><th>邀请码</th><th>日期</th><th>时效</th><th>使用</th>
        <th>状态</th><th>备注</th><th></th></tr></thead>
        <tbody>${codes || '<tr><td colspan="7" class="mc-empty">暂无签发记录</td></tr>'}</tbody>
      </table>
    </div>
    <div class="mc-card">
      <h3>领取记录</h3>
      <table class="mc-table">
        <thead><tr><th>邀请码</th><th>商家</th><th>领取时间</th></tr></thead>
        <tbody>${usage || '<tr><td colspan="3" class="mc-empty">暂无</td></tr>'}</tbody>
      </table>
    </div>`;

  const bi = $('#btnIssueInvite');
  if (bi) bi.onclick = async () => {
    const r = await mcPost('/api/mc/invites', {
      action: 'issue',
      note: ($('#mcInviteNote').value || ''),
      max_uses: parseInt($('#mcInviteMax').value || '0', 10)
    });
    if (r.data && r.data.code) {
      mcToast('已签发：' + r.data.code);
      mcViewInvites();
    } else mcToast('签发失败', 'err');
  };
  $$('[data-irevoke]').forEach(b => {
    b.onclick = async () => {
      if (!confirm('撤销这个邀请码？')) return;
      await mcPost('/api/mc/invites', { action: 'revoke', code: b.dataset.irevoke });
      mcToast('已撤销');
      mcViewInvites();
    };
  });
}

/* ══════════ ⑦ 版本交付 ══════════ */
async function mcViewVersions() {
  const { data } = await mcPost('/api/mc/versions', {});
  const units = ((data.installed || {}).units) || [];
  const rows = units.map(u => `
    <tr><td>${esc(u.title)}</td><td class="mono">${esc(u.kind)}</td>
      <td class="mono">${esc(u.version)}</td>
      <td class="mono">${u.files || 0}</td>
      <td><span class="mc-pill info">${esc(u.policy)}</span></td></tr>`).join('');
  const hist = (data.history || []).map(h => `
    <tr><td class="mono">${new Date(h.ts * 1000).toLocaleString('zh-CN')}</td>
      <td class="mono">${esc(h.unit_key)}</td>
      <td class="mono">${esc(h.from_ver)} → ${esc(h.to_ver)}</td>
      <td>${h.ok ? '<span class="mc-pill ok">成功</span>'
                : '<span class="mc-pill err">失败</span>'}</td>
      <td class="mono">${esc(h.action)}</td></tr>`).join('');

  $('#mcMain').innerHTML = `
    <div class="mc-card">
      <h3>版本单元 <small>同步策略：${esc(data.policy || '')}</small></h3>
      <table class="mc-table">
        <thead><tr><th>单元</th><th>类型</th><th>版本</th><th>文件数</th><th>策略</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="5" class="mc-empty">暂无</td></tr>'}</tbody>
      </table>
    </div>
    <div class="mc-card">
      <h3>更新 / 回滚记录</h3>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr><th>时间</th><th>单元</th><th>版本变化</th><th>结果</th><th>动作</th></tr></thead>
          <tbody>${hist || '<tr><td colspan="5" class="mc-empty">暂无</td></tr>'}</tbody>
        </table>
      </div>
    </div>
    <div class="mc-card">
      <h3>交付分发登记 <small>下载链接 / 离线介质</small></h3>
      <div class="mc-toolbar">
        <select id="mcDelChannel">
          <option value="link">下载链接</option>
          <option value="media">离线介质</option>
        </select>
        <input id="mcDelTarget" placeholder="客户 / 实例标识">
        <input id="mcDelPkg" placeholder="交付包名称">
        <button class="mc-btn sm" id="btnLogDelivery">登记</button>
      </div>
      <div id="mcDelList"><div class="mc-empty">读取中…</div></div>
    </div>`;

  const bd = $('#btnLogDelivery');
  if (bd) bd.onclick = async () => {
    await mcPost('/api/mc/delivery', {
      action: 'log',
      channel: $('#mcDelChannel').value,
      target: $('#mcDelTarget').value || '',
      package: $('#mcDelPkg').value || ''
    });
    mcToast('已登记');
    mcViewVersions();
  };

  const { data: dl } = await mcPost('/api/mc/delivery', {});
  const box = $('#mcDelList');
  if (box) {
    const log = (dl.log || []).map(d => `
      <tr><td class="mono">${new Date(d.ts * 1000).toLocaleString('zh-CN')}</td>
        <td><span class="mc-pill ${d.channel === 'link' ? 'info' : 'warn'}">${esc(d.channel)}</span></td>
        <td class="mono">${esc(d.target)}</td>
        <td class="mono">${esc(d.package)}</td>
        <td>${esc(d.operator)}</td></tr>`).join('');
    box.innerHTML = `<table class="mc-table">
      <thead><tr><th>时间</th><th>通道</th><th>对象</th><th>交付包</th><th>操作人</th></tr></thead>
      <tbody>${log || '<tr><td colspan="5" class="mc-empty">暂无登记</td></tr>'}</tbody>
    </table>`;
  }
}

/* ══════════ ⑧ 报表与洞察 ══════════ */
async function mcViewReport() {
  const dims = [['tool', '工具维度'], ['tenant', '商家维度'],
                ['pack', '行业包维度'], ['time', '时间维度']];
  const { data } = await mcPost('/api/mc/report', { dim: 'tool' });
  const rows = (data.rows || []).map(r => `
    <tr><td class="mono">${esc(r.agent || r.tenant || r.pack_id || r.date || '')}</td>
      <td class="mono">${r.calls ?? r.runs ?? r.subscribed ?? ''}</td>
      <td class="mono">${r.success_rate ?? r.conversion ?? ''}</td>
      <td class="mono">${r.price ?? ''}</td></tr>`).join('');

  const { data: ins } = await mcPost('/api/mc/insights', {});

  $('#mcMain').innerHTML = `
    <div class="mc-toolbar">
      ${dims.map(([k, l], i) =>
        `<button class="mc-btn sm${i === 0 ? ' primary' : ''}" data-dim="${k}">${l}</button>`).join('')}
      <button class="mc-btn sm" id="btnExportCsv">导出 CSV</button>
    </div>
    <div class="mc-card">
      <h3>报表 <small id="mcReportDim">工具维度</small></h3>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr><th>维度值</th><th>调用量</th><th>成功率/转化</th><th>价格</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="4" class="mc-empty">暂无</td></tr>'}</tbody>
        </table>
      </div>
    </div>
    <div class="mc-grid c3">
      <div class="mc-card">
        <h3>优先迭代的包</h3>
        <table class="mc-table">
          <tbody>${(ins.pack_priority || []).map(x =>
            `<tr><td class="mono">${esc(x.pack_id)}</td>
             <td>${esc(x.advice)}</td></tr>`).join('')
            || '<tr><td class="mc-empty">暂无</td></tr>'}</tbody>
        </table>
      </div>
      <div class="mc-card">
        <h3>需重构的工具</h3>
        <table class="mc-table">
          <tbody>${(ins.tool_refactor || []).map(x =>
            `<tr><td class="mono">${esc(x.agent)}</td>
             <td>${esc(x.advice)}</td></tr>`).join('')
            || '<tr><td class="mc-empty">暂无</td></tr>'}</tbody>
        </table>
      </div>
      <div class="mc-card">
        <h3>高频需求</h3>
        <table class="mc-table">
          <tbody>${(ins.demand_hot || []).map(x =>
            `<tr><td>${esc(x.text)}</td>
             <td class="mono">${x.tenant_count} 家</td></tr>`).join('')
            || '<tr><td class="mc-empty">暂无</td></tr>'}</tbody>
        </table>
      </div>
    </div>`;

  $$('[data-dim]').forEach(b => {
    b.onclick = async () => {
      $$('[data-dim]').forEach(x => x.classList.remove('primary'));
      b.classList.add('primary');
      const d = await mcPost('/api/mc/report', { dim: b.dataset.dim });
      const r2 = (d.data.rows || []).map(r => `
        <tr><td class="mono">${esc(r.agent || r.tenant || r.pack_id || r.date || '')}</td>
          <td class="mono">${r.calls ?? r.runs ?? r.subscribed ?? ''}</td>
          <td class="mono">${r.success_rate ?? r.conversion ?? ''}</td>
          <td class="mono">${r.price ?? ''}</td></tr>`).join('');
      const tb = $('#mcMain .mc-scroll tbody');
      if (tb) tb.innerHTML = r2 || '<tr><td colspan="4" class="mc-empty">暂无</td></tr>';
    };
  });

  const be = $('#btnExportCsv');
  if (be) be.onclick = async () => {
    const d = await mcPost('/api/mc/export', { dim: 'tool' });
    const csv = d.data.csv || '';
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'report_tool.csv';
    a.click();
    mcToast('已导出（已留审计）');
  };
}

/* ══════════ ⑨ 操作审计 ══════════ */
async function mcViewAudit() {
  const { data } = await mcPost('/api/mc/audit', { limit: 200 });
  const rows = (data.log || []).map(a => `
    <tr><td class="mono">${new Date(a.ts * 1000).toLocaleString('zh-CN')}</td>
      <td class="mono">${esc(a.actor)}</td>
      <td><span class="mc-pill ${a.action === 'unauthorized' ||
        a.action === 'login_failed' ? 'err' :
        (a.action === 'export_report' || a.action === 'issue_invite' ? 'warn' : 'dim')}">
        ${esc(a.action)}</span></td>
      <td class="mono">${esc(a.target)}</td>
      <td>${esc(a.detail || '')}</td></tr>`).join('');

  $('#mcMain').innerHTML = `
    <div class="mc-card">
      <h3>后台操作审计 <small>谁看了什么 · 谁签发了码 · 谁导出了报表</small></h3>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr><th>时间</th><th>操作人</th><th>动作</th><th>对象</th><th>详情</th></tr></thead>
          <tbody>${rows || '<tr><td colspan="5" class="mc-empty">暂无</td></tr>'}</tbody>
        </table>
      </div>
    </div>`;
}

/* ══════════ 启动 ══════════ */
$('#btnMcLogin').onclick = mcLogin;
$('#btnMcLogout').onclick = mcLogout;
$('#btnMcRefresh').onclick = mcRender;
$('#mcKey').onkeydown = (e) => { if (e.key === 'Enter') mcLogin(); };

setInterval(() => {
  const el = $('#mcClock');
  if (el) el.textContent = new Date().toLocaleString('zh-CN');
}, 1000);

if (MC.key) {
  mcPost('/api/mc/login', {}).then(({ status }) => {
    if (status === 200) {
      $('#loginGate').classList.add('hidden');
      $('#mcApp').classList.remove('hidden');
      mcRender();
    } else {
      sessionStorage.removeItem('mc_key');
      MC.key = '';
    }
  });
}

/* ══════════════════════════════════════════════════════════════════════
   ⭐ 轮子资产后台（2026-11-26 阶段二）
   ══════════════════════════════════════════════════════════════════════ */

/* ── 轮子市场管理面板 ── */
async function mcViewWheels() {
  $('#mcMain').innerHTML = `
    <div class="mc-card">
      <h3>轮子市场管理 <small>管理员专属 · 商家前台只读不可编辑</small></h3>
      <div class="mc-toolbar">
        <input id="wfFilterKeyword" placeholder="搜索名称/标签/ID">
        <select id="wfFilterScene">
          <option value="">全部场景</option>
          ${WF_SCENES.map(s => `<option value="${s.v}">${s.n}</option>`).join('')}
        </select>
        <select id="wfFilterIndustry">
          <option value="">全部行业</option>
          ${WF_INDUSTRIES.map(i => `<option value="${i.v}">${i.n}</option>`).join('')}
        </select>
        <select id="wfFilterStatus">
          <option value="">全部状态</option>
          ${Object.keys(WF_STATUS).map(k =>
            `<option value="${k}">${WF_STATUS[k].n}</option>`).join('')}
        </select>
        <button class="mc-btn sm" id="btnWfSearch">筛选</button>
        <span style="flex:1"></span>
        <button class="mc-btn sm" id="btnWfBulkOffline">批量下线</button>
        <select id="wfBulkIndustry" style="width:130px">
          <option value="">选行业包</option>
          ${WF_INDUSTRIES.map(i => `<option value="${i.v}">${i.n}</option>`).join('')}
        </select>
        <button class="mc-btn sm" id="btnWfBulkBind">批量绑定</button>
      </div>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr>
            <th><input type="checkbox" id="wfChkAll"></th>
            <th>名称</th><th>场景</th><th>适用行业</th><th>来源</th>
            <th>状态</th><th>入参</th><th>节点</th><th>操作</th>
          </tr></thead>
          <tbody id="wfList"></tbody>
        </table>
      </div>
    </div>

    <div class="mc-card">
      <h3>导入工作流 <small>支持 Flowise 导出 JSON / Dify 应用 JSON（DSL）</small></h3>
      <div class="mc-toolbar">
        <input id="wfImportName" placeholder="轮子名称（选填）" style="width:180px">
        <input id="wfImportSource" placeholder="来源社区" style="width:160px"
               value="Flowise Marketplace">
        <input id="wfImportUrl" placeholder="模板链接" style="width:220px">
        <select id="wfImportScene" style="width:130px">
          <option value="">自动识别场景</option>
          ${WF_SCENES.map(s => `<option value="${s.v}">${s.n}</option>`).join('')}
        </select>
        <input id="wfImportTags" placeholder="标签（逗号分隔）" style="width:170px">
      </div>
      <div class="wf-ind-row">行业挂载：
        ${WF_INDUSTRIES.map(i =>
          `<label class="mc-chk"><input type="checkbox"
            id="wfImportIndustries" value="${i.v}">${i.n}</label>`).join('')}
      </div>
      <textarea id="wfImportContent" class="wf-import-ta"
        placeholder="把 Flowise 导出的 JSON 或 Dify 应用的 YAML/JSON 粘贴到这里"></textarea>
      <div class="mc-toolbar">
        <button class="mc-btn" id="btnWfImport">导入并校验</button>
        <button class="mc-btn ghost" id="btnWfBatchImport">批量导入（多份用 --- 分隔）</button>
        <button class="mc-btn ghost" id="btnWfNewCanvas">+ 新建（编排画布）</button>
      </div>
      <div id="wfValidation" hidden></div>
      <div id="wfPreview" hidden></div>
      <div id="wfTestResult" hidden></div>
    </div>`;

  $('#btnWfSearch').onclick = wfLoadList;
  $('#btnWfImport').onclick = wfImport;
  $('#btnWfBatchImport').onclick = wfBatchImport;
  $('#btnWfNewCanvas').onclick = () => {
    wfNewCanvas();
    MC.view = 'wfcanvas';
    $$('.mc-nav').forEach(x => x.classList.remove('active'));
    const nav = document.querySelector('.mc-nav[data-v="wfcanvas"]');
    if (nav) nav.classList.add('active');
    mcRender();
  };
  $('#btnWfBulkOffline').onclick = wfBulkOffline;
  $('#btnWfBulkBind').onclick = wfBulkBind;
  $('#wfChkAll').onchange = (e) => {
    document.querySelectorAll('[data-wfchk]').forEach(c => { c.checked = e.target.checked; });
  };
  ['wfFilterKeyword'].forEach(id => {
    $('#' + id).onkeydown = (e) => { if (e.key === 'Enter') wfLoadList(); };
  });
  await wfLoadList();
}

async function wfBatchImport() {
  const raw = (document.getElementById('wfImportContent') || {}).value || '';
  const parts = raw.split(/\n---\s*\n/).map(s => s.trim()).filter(Boolean);
  if (!parts.length) { mcToast('没有内容', 'err'); return; }
  const items = parts.map(p => ({
    content: p,
    name: (document.getElementById('wfImportName') || {}).value || '',
    source: (document.getElementById('wfImportSource') || {}).value || '手工导入',
    url: (document.getElementById('wfImportUrl') || {}).value || '',
    scene: (document.getElementById('wfImportScene') || {}).value || '',
    industries: Array.from(document.querySelectorAll('#wfImportIndustries input:checked'))
      .map(c => c.value),
  }));
  const { data } = await mcPost('/api/mc/wf/batch_import', { items });
  mcToast(`导入 ${data.succeeded}/${data.total} 成功`, data.succeeded ? 'ok' : 'err');
  await wfLoadList();
}

/* ── 编排画布 ── */
async function mcViewWfCanvas() {
  $('#mcMain').innerHTML = `
    <div class="mc-card">
      <h3>管理员拖拽编排画布 <small>保存时强制守卫校验 · 不通过禁止上架</small></h3>
      <div class="wf-toolbar">
        <button class="mc-btn" id="btnWfCanvasSave">保存（草稿）</button>
        <button class="mc-btn" id="btnWfCanvasList">保存并上架</button>
        <button class="mc-btn ghost" id="btnWfCanvasNew">新建空白</button>
        <button class="mc-btn ghost" id="btnWfCanvasBack">← 回市场</button>
        <span class="mc-dim" id="wfCanvasHint">
          节点类型：参数采集 / 提示词LLM / API调用 / 生图 / 定时cron / 分支判断 / 审计 / 结果组装
        </span>
      </div>
      <div id="wfCanvasMeta"></div>
      <div class="wf-canvas-wrap">
        <div class="wf-palette" id="wfPalette"></div>
        <div class="wf-canvas" id="wfCanvas"></div>
      </div>
      <div id="wfValidation" hidden></div>
    </div>`;
  $('#btnWfCanvasSave').onclick = () => wfSaveCanvas(true);
  $('#btnWfCanvasList').onclick = wfSaveAndList;
  $('#btnWfCanvasNew').onclick = wfNewCanvas;
  $('#btnWfCanvasBack').onclick = () => {
    MC.view = 'wheels';
    $$('.mc-nav').forEach(x => x.classList.remove('active'));
    const nav = document.querySelector('.mc-nav[data-v="wheels"]');
    if (nav) nav.classList.add('active');
    mcRender();
  };
  if (!WF.canvas) wfNewCanvas();
  else wfRenderCanvas();
}

/* ── 需求收集看板 ── */
async function mcViewWfDemands() {
  $('#mcMain').innerHTML = `
    <div class="mc-card">
      <h3>需求收集看板 <small>商家无匹配工作流时自动上报</small></h3>
      <div class="mc-toolbar">
        <input id="wfDemandKeyword" placeholder="搜索需求原文/行业">
        <select id="wfDemandStatus" style="width:130px">
          <option value="">全部状态</option>
          <option value="new">新建</option>
          <option value="assessing">评估中</option>
          <option value="building">开发中</option>
          <option value="done">已完成</option>
          <option value="ignored">已忽略</option>
        </select>
        <button class="mc-btn sm" id="btnWfDemandSearch">查询</button>
      </div>
      <div class="mc-kpi-row" id="wfDemandStats"></div>
      <div class="mc-scroll">
        <table class="mc-table">
          <thead><tr><th>时间</th><th>租户</th><th>需求原文</th>
            <th>所属行业</th><th>次数</th><th>状态</th></tr></thead>
          <tbody id="wfDemands"></tbody>
        </table>
      </div>
    </div>`;
  $('#btnWfDemandSearch').onclick = wfLoadDemands;
  $('#wfDemandKeyword').onkeydown = (e) => { if (e.key === 'Enter') wfLoadDemands(); };
  await wfLoadDemands();
}
