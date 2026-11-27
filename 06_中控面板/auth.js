/* ══════════════════════════════════════════════════════════════════════
   统一登录（2026-11-26 · PC + PC PWA + 手机 PWA 共用一套鉴权）
   ══════════════════════════════════════════════════════════════════════
   ⛔⛔⛔ **为什么必须在 app.js 之前执行**
     app.js 第 7 行：`const TENANT = localStorage.getItem('saap_tenant')`
     → 它在加载瞬间就把 tenant 固化成常量
     → 所以登录态必须在 app.js 加载**之前**就绪

   ⭐ 作用
     · 启动时读本地 token → 调 /api/auth/session 验证
     · 已登录 → 写回**服务端权威 tenant**（PC/手机同账号 → 同数据）
     · 未登录 → 显示登录门（可用「先体验」跳过 → 保持改造前匿名行为）
     · ⛔ 所有业务请求自动带 `X-Auth-Token`

   ⛔ 架构边界
     · 身份凭证 = **服务端签发的 token**（不是 localStorage 里的 tenant）
     · localStorage 只存 token（会话凭据）→ 服务端才是权威
     · 后端不可用 → 保留上次 token，界面可用，业务功能不可用
   ══════════════════════════════════════════════════════════════════════ */
'use strict';

(function () {
  const TOKEN_KEY = 'saap_auth_token';
  const SESSION_KEY = 'saap_auth_session';
  const USER_KEY = 'saap_auth_user';

  /** ⭐ 设备安装 ID（与 identity.js 同一份，用于审计留痕） */
  function deviceId() {
    const KEY = 'saap_device_id';
    let id = null;
    try { id = localStorage.getItem(KEY); } catch (_) { /* 隐私模式 */ }
    if (!id) {
      const rnd = (crypto && crypto.randomUUID)
        ? crypto.randomUUID()
        : (Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
      id = 'd' + rnd.replace(/[^a-zA-Z0-9]/g, '').slice(0, 24);
      try { localStorage.setItem(KEY, id); } catch (_) { /* 忽略 */ }
    }
    return id;
  }

  /** ⭐ 取本地 token（没有 → 空串） */
  function getToken() {
    try { return localStorage.getItem(TOKEN_KEY) || ''; } catch (_) { return ''; }
  }

  function setToken(t) {
    try {
      if (t) localStorage.setItem(TOKEN_KEY, t);
      else localStorage.removeItem(TOKEN_KEY);
    } catch (_) { /* 隐私模式 */ }
  }

  function getSession() {
    try {
      const raw = localStorage.getItem(SESSION_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (_) { return null; }
  }

  function setSession(s) {
    try {
      if (s) localStorage.setItem(SESSION_KEY, JSON.stringify(s));
      else localStorage.removeItem(SESSION_KEY);
    } catch (_) { /* 忽略 */ }
  }

  function setUser(u) {
    try {
      if (u) localStorage.setItem(USER_KEY, JSON.stringify(u));
      else localStorage.removeItem(USER_KEY);
    } catch (_) { /* 忽略 */ }
  }

  function getUser() {
    try {
      const raw = localStorage.getItem(USER_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (_) { return null; }
  }

  /** ⭐ 同步调用（必须在 app.js 之前执行 → 阻塞等待） */
  function postSync(path, payload) {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', path, false);       // ⭐ 同步
    xhr.setRequestHeader('Content-Type', 'application/json');
    // ⛔⛔⛔ **同步请求不能设 timeout**（2026-11-26 实测踩到）
    //   浏览器规定：同步 XHR 设置 timeout 会抛
    //   `InvalidAccessError: Timeouts cannot be set for synchronous requests`
    //   → 这一行直接抛异常 → **整个 auth.js 挂掉** → AuthKit 未定义
    try {
      xhr.send(JSON.stringify(payload || {}));
      if (xhr.status === 200) return JSON.parse(xhr.responseText);
    } catch (_) { /* 后端不可用 */ }
    return null;
  }

  function getSync(path) {
    const xhr = new XMLHttpRequest();
    xhr.open('GET', path, false);
    // ⛔ 同步请求不设 timeout（同上）
    try {
      const t = getToken();
      if (t) xhr.setRequestHeader('X-Auth-Token', t);
      xhr.send();
      if (xhr.status === 200) return JSON.parse(xhr.responseText);
    } catch (_) { /* 忽略 */ }
    return null;
  }

  /**
   * ⭐ **启动时校验会话**
   * → 有效 → 写回服务端权威 tenant
   * → 无效/过期 → 清除本地 token（但**不**自动跳登录门，见下）
   */
  function restore() {
    const t = getToken();
    if (!t) return null;
    const r = getSync('/api/auth/session');
    if (r && r.authenticated) {
      setSession(r);
      applyAuthoritativeTenant(r.tenant);
      window.__AUTH__ = { authenticated: true, session: r, token: t };
      return r;
    }
    // ⛔ token 失效 → 清掉（不自动跳登录门：商家可选择先体验）
    setToken('');
    setSession(null);
    setUser(null);
    window.__AUTH__ = { authenticated: false, session: null, token: '' };
    return null;
  }

  /** ⭐ 把服务端权威 tenant 写回 localStorage（app.js 会读它） */
  function applyAuthoritativeTenant(tenant) {
    if (!tenant) return;
    try {
      if (localStorage.getItem('saap_tenant') !== tenant) {
        localStorage.setItem('saap_tenant', tenant);
      }
    } catch (_) { /* 忽略 */ }
  }

  /** ⭐ 登录成功后刷新顶栏账号信息（三种登录方式通用） */
  function paintUser() {
    const u = getUser();
    const sess = getSession();
    if (!u) return;
    const chip = document.getElementById('chipUser');
    if (chip) {
      const method = sess && sess.login_method;
      const tag = method === 'phone' ? '（手机号）'
        : (method === 'wechat' ? '（微信）' : '');
      chip.textContent = (u.username || '') + tag
        + (sess && sess.is_admin ? '（管理员）' : '');
      chip.hidden = false;
    }
  }

  /* ══════════════════════════════════════════════════════════════
     登录门 UI（未登录时显示）· 三种登录方式（2026-11-26 阶段一）
     ══════════════════════════════════════════════════════════════
     Tab：账号密码 / 手机号验证码 / 微信登录
     ⛔ PC 端 → 微信显示二维码扫码
     ⛔ 手机 PWA → 微信直接唤起授权（点链接）
     ⭐ 三种方式登录成功后 → **完全复用**原有 token 写入 +
        权威 tenant 回写 + 顶栏账号标识逻辑
     ══════════════════════════════════════════════════════════════ */
  function ensureGate() {
    if (document.getElementById('authGate')) return;
    const d = document.createElement('div');
    d.id = 'authGate';
    d.className = 'auth-gate';
    d.innerHTML = [
      '<div class="auth-box">',
      '  <div class="auth-brand">',
      '    <span class="auth-logo">◈</span>',
      '    <div>',
      '      <h1>门店数字员工</h1>',
      '      <p>可控的数字员工 · 专为门店商家打造</p>',
      '    </div>',
      '  </div>',
      '  <p class="auth-note">',
      '    ⛔ 同一账号在电脑和手机登录 → <strong>看到同一份数据</strong>',
      '  </p>',
      // ── Tab ──
      '  <div class="auth-tabs" id="authTabs">',
      '    <button class="auth-tab active" data-m="password">账号密码</button>',
      '    <button class="auth-tab" data-m="sms">手机号验证码</button>',
      '    <button class="auth-tab" data-m="wechat">微信登录</button>',
      '  </div>',
      // ── 面板 1：账号密码 ──
      '  <div class="auth-pane active" id="pane-password">',
      '    <label class="auth-field">',
      '      <span>账号</span>',
      '      <input type="text" id="authUser" placeholder="请输入账号"',
      '             autocomplete="username">',
      '    </label>',
      '    <label class="auth-field">',
      '      <span>密码</span>',
      '      <input type="password" id="authPass" placeholder="请输入密码"',
      '             autocomplete="current-password">',
      '    </label>',
      '    <button class="auth-btn primary" id="authLoginBtn">登录</button>',
      '  </div>',
      // ── 面板 2：手机号验证码 ──
      '  <div class="auth-pane" id="pane-sms">',
      '    <label class="auth-field">',
      '      <span>手机号</span>',
      '      <input type="tel" id="authPhone" placeholder="请输入手机号"',
      '             inputmode="numeric" autocomplete="tel">',
      '    </label>',
      '    <div class="auth-code-row">',
      '      <input type="text" id="authCode" placeholder="6 位验证码"',
      '             inputmode="numeric" maxlength="6" autocomplete="one-time-code">',
      '      <button class="auth-btn ghost sm" id="authSendCode">获取验证码</button>',
      '    </div>',
      '    <button class="auth-btn primary" id="authSmsLogin">登录</button>',
      '  </div>',
      // ── 面板 3：微信 ──
      '  <div class="auth-pane" id="pane-wechat">',
      '    <div class="auth-wx-box" id="authWxBox">',
      '      <div class="auth-wx-qr" id="authWxQr"></div>',
      '      <p class="auth-wx-tip" id="authWxTip">正在获取二维码…</p>',
      '    </div>',
      '    <a class="auth-wx-link" id="authWxLink" href="#" target="_blank"',
      '       rel="noopener" hidden>打开微信授权（手机端点此）</a>',
      '  </div>',
      '  <button class="auth-btn ghost" id="authSkipBtn">先体验一下</button>',
      '  <p class="auth-msg" id="authMsg"></p>',
      '  <p class="auth-hint" id="authHint">演示账号：demo / demo1234</p>',
      '</div>'
    ].join('\n');
    document.body.appendChild(d);

    const msg = document.getElementById('authMsg');
    const u = document.getElementById('authUser');
    const p = document.getElementById('authPass');
    const phone = document.getElementById('authPhone');
    const code = document.getElementById('authCode');
    const btn = document.getElementById('authLoginBtn');
    const smsBtn = document.getElementById('authSmsLogin');
    const sendBtn = document.getElementById('authSendCode');

    /* ── Tab 切换 ── */
    const setMsg = (text, err) => {
      msg.textContent = text || '';
      msg.className = 'auth-msg' + (err ? ' err' : '');
    };
    let currentMethod = 'password';
    const tabs = Array.from(document.querySelectorAll('.auth-tab'));
    tabs.forEach(function (t) {
      t.onclick = function () {
        tabs.forEach(function (x) { x.classList.toggle('active', x === t); });
        currentMethod = t.dataset.m;
        Array.from(document.querySelectorAll('.auth-pane')).forEach(function (x) {
          x.classList.toggle('active', x.id === 'pane-' + currentMethod);
        });
        setMsg('');
        if (currentMethod === 'wechat') loadWechatQr();
      };
    });

    /* ── 登录成功统一处理（三种方式共用）── */
    function onLoginSuccess(d, fallbackName) {
      const sess = d.session || {};
      setToken(d.token);
      setSession(sess);
      setUser({ username: sess.username || fallbackName || '' });
      applyAuthoritativeTenant(sess.tenant);
      window.__AUTH__ = { authenticated: true, session: sess, token: d.token };
      const gate = document.getElementById('authGate');
      if (gate) gate.classList.add('hidden');
      document.body.classList.remove('auth-locked');
      try { paintUser(); } catch (_) { /* 忽略 */ }
      toast('欢迎回来，' + (sess.display_name || sess.username || fallbackName || ''));
      try { location.reload(); } catch (_) { /* 忽略 */ }
    }

    /* ── ① 账号密码 ── */
    async function doLogin() {
      const username = (u.value || '').trim();
      const password = p.value || '';
      if (!username || !password) {
        setMsg('请输入账号和密码', true);
        return;
      }
      btn.disabled = true;
      btn.textContent = '登录中…';
      setMsg('');
      try {
        const r = await fetch('/api/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            username: username, password: password,
            device: deviceId()
          })
        });
        const d = await r.json();
        if (d && d.ok) { onLoginSuccess(d, username); return; }
        setMsg((d && d.error) || '登录失败', true);
        if (d && d.code === 'locked') { p.value = ''; }
      } catch (e) {
        setMsg('无法连接服务器：' + (e.message || e), true);
      }
      btn.disabled = false;
      btn.textContent = '登录';
    }
    btn.onclick = doLogin;
    p.onkeydown = (e) => { if (e.key === 'Enter') doLogin(); };
    u.onkeydown = (e) => { if (e.key === 'Enter') p.focus(); };

    /* ── ② 手机号验证码 ── */
    async function doSendCode() {
      const ph = (phone.value || '').trim();
      if (!/^1[3-9]\d{9}$/.test(ph)) {
        setMsg('请输入正确的 11 位手机号', true);
        return;
      }
      sendBtn.disabled = true;
      let left = 60;
      sendBtn.textContent = left + ' 秒后重发';
      const timer = setInterval(function () {
        left -= 1;
        if (left <= 0) {
          clearInterval(timer);
          sendBtn.disabled = false;
          sendBtn.textContent = '获取验证码';
        } else {
          sendBtn.textContent = left + ' 秒后重发';
        }
      }, 1000);
      try {
        const r = await fetch('/api/auth/sms_send', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ phone: ph, device: deviceId() })
        });
        const d = await r.json();
        if (d && d.ok) {
          let extra = '';
          // ⭐ 本地自测通道会回显验证码（正式短信通道不回显）
          if (d.dev_code) extra = '（本地自测验证码：' + d.dev_code + '）';
          setMsg('验证码已发送' + extra, false);
          code.focus();
        } else {
          clearInterval(timer);
          sendBtn.disabled = false;
          sendBtn.textContent = '获取验证码';
          setMsg((d && d.error) || '发送失败', true);
        }
      } catch (e) {
        clearInterval(timer);
        sendBtn.disabled = false;
        sendBtn.textContent = '获取验证码';
        setMsg('无法连接服务器：' + (e.message || e), true);
      }
    }
    sendBtn.onclick = doSendCode;

    async function doSmsLogin() {
      const ph = (phone.value || '').trim();
      const cd = (code.value || '').trim();
      if (!/^1[3-9]\d{9}$/.test(ph)) { setMsg('请输入正确的手机号', true); return; }
      if (!/^\d{6}$/.test(cd)) { setMsg('请输入 6 位验证码', true); return; }
      smsBtn.disabled = true;
      smsBtn.textContent = '登录中…';
      try {
        const r = await fetch('/api/auth/sms_verify', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ phone: ph, code: cd, device: deviceId() })
        });
        const d = await r.json();
        if (d && d.ok) { onLoginSuccess(d, ph); return; }
        setMsg((d && d.error) || '登录失败', true);
      } catch (e) {
        setMsg('无法连接服务器：' + (e.message || e), true);
      }
      smsBtn.disabled = false;
      smsBtn.textContent = '登录';
    }
    smsBtn.onclick = doSmsLogin;
    code.onkeydown = (e) => { if (e.key === 'Enter') doSmsLogin(); };

    /* ── ③ 微信登录 ── */
    let wxTimer = null;
    async function loadWechatQr() {
      const tip = document.getElementById('authWxTip');
      const qrBox = document.getElementById('authWxQr');
      const link = document.getElementById('authWxLink');
      try {
        const r = await fetch('/api/auth/wechat/qrcode', { cache: 'no-store' });
        const d = await r.json();
        if (!d || !d.ok) {
          tip.textContent = (d && d.error) || '微信登录暂不可用';
          qrBox.innerHTML = '';
          return;
        }
        // ⭐ 链接兜底（手机 PWA 直接点；二维码不可用时也能用）
        link.href = d.url;
        link.hidden = false;
        if (d.qr) {
          qrBox.innerHTML = '<img alt="微信扫码登录" src="' + d.qr + '">';
          tip.textContent = d.mock
            ? '本地自测：这是模拟二维码，点上方链接或让页面「模拟授权」'
            : '请用微信扫描二维码';
          startWxPoll(d.ticket);
        } else {
          qrBox.innerHTML = '';
          tip.textContent = (d.qr_error || '二维码不可用') + '，请点下方链接';
        }
      } catch (e) {
        tip.textContent = '无法连接服务器';
      }
    }

    function startWxPoll(ticket) {
      if (wxTimer) clearInterval(wxTimer);
      wxTimer = setInterval(async function () {
        try {
          const r = await fetch('/api/auth/wechat/poll?ticket=' +
            encodeURIComponent(ticket) + '&t=' + Date.now(),
            { cache: 'no-store' });
          const d = await r.json();
          if (d && d.ok && d.scanned) {
            clearInterval(wxTimer);
            wxTimer = null;
            setMsg('扫码成功，正在登录…', false);
          }
        } catch (_) { /* 忽略 */ }
      }, 2500);
    }

    document.getElementById('authSkipBtn').onclick = function () {
      document.getElementById('authGate').classList.add('hidden');
      document.body.classList.remove('auth-locked');
    };

    // ⭐ 手机端：微信 Tab 一打开就准备授权链接
    window.addEventListener('load', function () {
      if (currentMethod === 'wechat') loadWechatQr();
    });
  }

  /* ══════════════════════════════════════════════════════════════
     ⭐ 启动
     ══════════════════════════════════════════════════════════════ */
  const restored = restore();
  window.__AUTH__ = window.__AUTH__ || { authenticated: false };

  if (!restored) {
    // ⛔ 未登录 → 显示登录门（**不阻断**：可点"先体验"）
    ensureGate();
    document.addEventListener('DOMContentLoaded', function () {
      document.body.classList.add('auth-locked');
      const hint = document.getElementById('authHint');
      if (hint) {
        hint.textContent = '演示账号：demo / demo1234';
      }
    });
  } else {
    document.addEventListener('DOMContentLoaded', paintUser);
  }

  // ⭐ 暴露给 app.js：登录态 + token
  window.AuthKit = {
    getToken, setToken, getSession, setSession, getUser, setUser,
    // ⭐ 顶栏渲染（挂出来便于调试 + 真浏览器可断言其存在）
    paintUser: paintUser,
    isAdmin: function () {
      const s = getSession();
      return !!(s && s.is_admin);
    },
    logout: async function () {
      try {
        await fetch('/api/auth/logout', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Auth-Token': getToken()
          },
          body: '{}'
        });
      } catch (_) { /* 忽略 */ }
      setToken(''); setSession(null); setUser(null);
      try { localStorage.removeItem('saap_tenant'); } catch (_) { }
      try { location.reload(); } catch (_) { }
    }
  };
})();
