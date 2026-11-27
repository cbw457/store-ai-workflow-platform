/* ══════════════════════════════════════════════════════════════════════
   PWA 前端引导模块（2026-11-26）
   ══════════════════════════════════════════════════════════════════════
   ⛔⛔⛔ **架构边界**
     · PWA **仅前端形态**，**无后端能力**
     · PWA **只承载前端 UI**（HTML / CSS / JS / 图标）
     · ⛔ 快照 / 技能调用 / 数据读写 **全部依赖后端**
     · ⛔ **不支持离线业务** —— 后端断开 → 业务功能不可用
     · ⛔ 本机自测时后端在 PC 上 → **PC 关机 PWA 全部断连**
     · ⛔ 商用后端上云 7×24h 独立运行

   ⭐ **本模块职责**
     ① 全站 HTTPS 校验（HTTP 弹窗提示切换）
     ② 「添加工作台到桌面」引导横幅（图文）
     ③ UA 识别：微信浏览器 → 提示复制链接到系统浏览器
     ④ 支持 PWA 的浏览器 → 直接展示「添加到桌面」按钮
     ⑤ 安装成功本地标记 → 不再重复弹窗
     ⑥ 服务离线提示（⛔ 禁止空白卡死）
     ⑦ 版本静默比对 + 手动检查更新入口
   ══════════════════════════════════════════════════════════════════════ */
'use strict';

(function () {
  const PWA = {
    INSTALLED_KEY: 'saap_pwa_installed',   // ⭐ 安装成功标记
    DISMISSED_KEY: 'saap_pwa_dismissed',   // 用户主动关闭横幅
    HASH_KEY: 'saap_pwa_hash',             // 已加载的资源 hash
    BUILD_KEY: 'saap_pwa_build',
  };

  /* ─────────────────────────────────────────────
     UA 识别
     ───────────────────────────────────────────── */
  function ua() { return navigator.userAgent || ''; }

  function isWeChat() {
    const s = ua();
    return /MicroMessenger/i.test(s) || /wxwork/i.test(s);
  }

  function isIOS() {
    const s = ua();
    return /iPhone|iPad|iPod/i.test(s)
      || (navigator.platform === 'MacIntel'
          && navigator.maxTouchPoints > 1);
  }

  function isSafari() {
    const s = ua();
    return /Safari/i.test(s) && !/Chrome|Chromium|Edg/i.test(s);
  }

  function isStandalone() {
    return (window.matchMedia && window.matchMedia(
      '(display-mode: standalone)').matches)
      || window.navigator.standalone === true;
  }

  function supportsPrompt() {
    return !isStandalone()
      && typeof window.deferredPrompt !== 'undefined';
  }

  /* ─────────────────────────────────────────────
     ① HTTPS 校验 → HTTP 时弹窗提示
     ───────────────────────────────────────────── */
  function checkHTTPS() {
    const loc = window.location;
    // localhost / 127.0.0.1 允许 HTTP（本地自测）
    const isLocal = loc.hostname === 'localhost'
      || loc.hostname === '127.0.0.1'
      || loc.hostname === '[::1]';
    if (loc.protocol === 'https:' || isLocal) return true;

    // ⛔ 弹窗提示（阻断式，确认后跳 HTTPS）
    const target = loc.protocol === 'http:'
      ? 'https://' + loc.host + loc.pathname + loc.search + loc.hash
      : loc.href;
    const msg = '当前使用 HTTP 连接，浏览器限制无法安装到桌面，'
      + '部分功能（如"添加到桌面"）不可用。\n\n'
      + '是否切换到 HTTPS 继续？';
    try {
      if (window.confirm(msg)) {
        window.location.replace(target);
        return false;
      }
    } catch (_) { /* confirm 被拦 → 继续用 HTTP */ }
    return false;
  }

  /* ─────────────────────────────────────────────
     ② 引导横幅（图文）
     ───────────────────────────────────────────── */
  function ensureBanner() {
    if (document.getElementById('pwaInstallBanner')) return;
    if (localStorage.getItem(PWA.INSTALLED_KEY)) return;   // 已装 → 不显示
    if (localStorage.getItem(PWA.DISMISSED_KEY)) return;    // 已关闭 → 不再显示
    if (isStandalone()) return;                            // 已是 APP 模式

    const wrap = document.createElement('div');
    wrap.id = 'pwaInstallBanner';
    wrap.className = 'pwa-banner';
    wrap.innerHTML = `
      <div class="pwa-banner-ico" aria-hidden="true">📱</div>
      <div class="pwa-banner-txt">
        <strong>添加工作台到桌面，像 APP 一样使用</strong>
        <span class="pwa-banner-sub" id="pwaBannerSub"></span>
      </div>
      <div class="pwa-banner-acts">
        <button class="pwa-banner-btn" id="pwaBannerMain">添加</button>
        <button class="pwa-banner-x" id="pwaBannerClose" aria-label="关闭">✕</button>
      </div>`;

    // 插到 body 最前（页面顶部）
    document.body.insertBefore(wrap, document.body.firstChild);

    const sub = wrap.querySelector('#pwaBannerSub');
    const mainBtn = wrap.querySelector('#pwaBannerMain');

    if (isWeChat()) {
      // ⛔ 微信浏览器不支持 PWA 安装 → 提示复制链接
      sub.textContent = '微信里无法直接添加，请点右上角「···」→ '
        + '「复制链接」→ 到系统浏览器打开再添加';
      mainBtn.textContent = '复制链接';
      mainBtn.onclick = async () => {
        const url = window.location.href;
        try {
          await navigator.clipboard.writeText(url);
          window.PWA.toast('链接已复制，去系统浏览器打开再添加', 'ok');
        } catch (_) {
          window.prompt('复制下面的链接，到系统浏览器打开：', url);
        }
      };
    } else if (isIOS() && isSafari()) {
      // iOS Safari → 手动步骤
      sub.textContent = '点底部「分享」→「添加到主屏幕」→ '
        + '即可像 APP 一样使用';
      mainBtn.textContent = '怎么添加';
      mainBtn.onclick = () => {
        window.PWA.toast('点 Safari 底部的「分享」按钮，'
          + '选择「添加到主屏幕」', 'ok');
      };
    } else {
      // ⭐ 支持 PWA 的浏览器 → 直接展示「添加到桌面」按钮
      sub.textContent = '一键添加到桌面，像 APP 一样打开';
      mainBtn.textContent = '添加到桌面';
      mainBtn.onclick = () => PWA.promptInstall();
    }

    wrap.querySelector('#pwaBannerClose').onclick = () => {
      localStorage.setItem(PWA.DISMISSED_KEY, String(Date.now()));
      wrap.remove();
    };
  }

  /* ─────────────────────────────────────────────
     ③ 安装提示（beforeinstallprompt）
     ───────────────────────────────────────────── */
  let deferredPrompt = null;

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredPrompt = e;
    window.deferredPrompt = e;
    // 事件到达后横幅才显示（此时才知道浏览器支持）
    ensureBanner();
  });

  async function promptInstall() {
    if (!deferredPrompt) {
      // ⛔ 已经安装过 / 不支持 → 给替代指引
      window.PWA.toast(
        isIOS() && isSafari()
          ? '请点 Safari 底部「分享」→「添加到主屏幕」'
          : '请用浏览器菜单里的「安装应用 / 添加到主屏幕」', 'ok');
      return false;
    }
    try {
      deferredPrompt.prompt();
      const choice = await deferredPrompt.userChoice;
      if (choice && choice.outcome === 'accepted') {
        // ⭐ 安装成功 → 本地标记 → 不再重复弹窗
        localStorage.setItem(PWA.INSTALLED_KEY, String(Date.now()));
        const b = document.getElementById('pwaInstallBanner');
        if (b) b.remove();
        window.PWA.toast('已添加到桌面，下次可从桌面直接打开', 'ok');
      }
      deferredPrompt = null;
      window.deferredPrompt = null;
      return true;
    } catch (_) {
      return false;
    }
  }

  // ⭐ 安装完成（appinstalled）也打标记
  window.addEventListener('appinstalled', () => {
    localStorage.setItem(PWA.INSTALLED_KEY, String(Date.now()));
    const b = document.getElementById('pwaInstallBanner');
    if (b) b.remove();
  });

  /* ─────────────────────────────────────────────
     ④ 服务离线提示（⛔ 禁止空白卡死）
     ───────────────────────────────────────────── */
  function ensureOfflineGuard() {
    // ⭐ 后端健康检查失败 → 顶部提示条（不遮住界面，不卡死）
    let lastState = null;
    const check = async () => {
      try {
        const r = await fetch('/api/health?t=' + Date.now(),
                              { cache: 'no-store' });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        PWA.setOffline(false);
      } catch (_) {
        PWA.setOffline(true);
      }
    };
    check();
    setInterval(check, 15000);
    // 页面从后台切回来时立刻查一次
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) check();
    });
    window.addEventListener('online', () => check());
    window.addEventListener('offline', () => PWA.setOffline(true));
    lastState = lastState;   // 保留引用避免 lint
  }

  function setOffline(isOffline) {
    let bar = document.getElementById('pwaOfflineBar');
    if (isOffline) {
      if (!bar) {
        bar = document.createElement('div');
        bar.id = 'pwaOfflineBar';
        bar.className = 'pwa-offline';
        bar.innerHTML = '<span class="pwa-offline-dot"></span>'
          + '服务器连接失败，请稍后重试';
        document.body.insertBefore(bar, document.body.firstChild);
      }
    } else if (bar) {
      bar.remove();
    }
    // ⭐ 加/去 body 类 → 离线条**占位**而不是覆盖内容
    //   （fixed 会压住页面标题，sticky + body 类才不会）
    try {
      document.body.classList.toggle('pwa-has-offline-bar',
                                     !!document.getElementById('pwaOfflineBar'));
    } catch (_) { /* 忽略 */ }
  }

  /* ─────────────────────────────────────────────
     ⑤ 版本比对 + 检查更新
     ───────────────────────────────────────────── */
  async function fetchManifest() {
    // ⛔⛔⛔ **必须用 POST**（2026-11-26 实测踩到）
    //   后端 `/api/platform/version` 在 do_POST 里（action 走 body）
    //   → 用 GET 会拿到 404 → silentCheck 返回 null
    //   → 手动检查报"检查失败" → 商家以为坏了
    const r = await fetch('/api/platform/version?t=' + Date.now(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'manifest' }),
      cache: 'no-store',
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return await r.json();
  }

  /** ⭐ 静默比对（启动时 + SW 消息），不打扰商家 */
  async function silentCheck() {
    try {
      const m = await fetchManifest();
      const cur = localStorage.getItem(PWA.HASH_KEY) || '';
      const serverHash = m.current_hash || '';
      localStorage.setItem(PWA.BUILD_KEY, m.build || '');
      if (cur && serverHash && cur !== serverHash) {
        // ⭐ 有新版本 → 提示（⛔ 不强制打断任务）
        showUpdateTip(m);
      } else if (!cur) {
        localStorage.setItem(PWA.HASH_KEY, serverHash);
      }
      return m;
    } catch (_) {
      // 后端不可用 → 静默（⛔ 不弹窗）
      return null;
    }
  }

  /** ⭐ 手动检查更新（「我的」页面入口） */
  async function manualCheck() {
    const t = window.PWA.toast
      ? window.PWA.toast('正在检查更新…') : null;
    try {
      const m = await fetchManifest();
      const cur = localStorage.getItem(PWA.HASH_KEY) || '';
      const serverHash = m.current_hash || '';
      if (cur && serverHash && cur !== serverHash) {
        showUpdateTip(m);
        if (window.PWA.toast) window.PWA.toast('发现新版本', 'ok');
        return { ok: true, has_update: true, manifest: m };
      }
      localStorage.setItem(PWA.HASH_KEY, serverHash);
      if (window.PWA.toast) window.PWA.toast('已是最新版本', 'ok');
      return { ok: true, has_update: false, manifest: m };
    } catch (e) {
      if (window.PWA.toast) {
        window.PWA.toast('检查失败：服务器连接失败，请稍后重试', 'err');
      }
      return { ok: false, error: String(e.message || e) };
    } finally {
      if (t && t.remove) t.remove();
    }
  }

  /** ⭐ 更新提示条：「平台已更新，重启工作台即可体验新版本」 */
  function showUpdateTip(m) {
    if (document.getElementById('pwaUpdateBar')) return;
    const bar = document.createElement('div');
    bar.id = 'pwaUpdateBar';
    bar.className = 'pwa-update';
    bar.innerHTML = `
      <span class="pwa-update-ico">✨</span>
      <span class="pwa-update-txt">
        平台已更新，重启工作台即可体验新版本
      </span>
      <button class="pwa-update-btn" id="pwaUpdateNow">重启</button>
      <button class="pwa-update-x" id="pwaUpdateLater">稍后</button>`;
    document.body.appendChild(bar);
    bar.querySelector('#pwaUpdateLater').onclick = () => bar.remove();
    bar.querySelector('#pwaUpdateNow').onclick = async () => {
      bar.remove();
      // ⭐ 重启 = 让 SW 激活新版本 + 清缓存 + 重新加载
      await PWA.restart();
    };
  }

  /** ⭐ 重启工作台（清 UI 缓存 → SW 激活 → reload） */
  async function restart() {
    try {
      // 通知 SW 强制激活
      const reg = await navigator.serviceWorker.getRegistration();
      if (reg && reg.waiting) {
        reg.waiting.postMessage({ type: 'skip-waiting' });
      }
      // ⛔⛔⛔ **清 UI 缓存 → 防止锁死旧版本**（关键自愈）
      if (window.caches) {
        const keys = await caches.keys();
        await Promise.all(keys.map(k => caches.delete(k)));
      }
      if ('serviceWorker' in navigator) {
        const regs = await navigator.serviceWorker.getRegistrations();
        await Promise.all(regs.map(r => r.update().catch(() => {})));
      }
      localStorage.removeItem(PWA.HASH_KEY);
    } catch (_) { /* 失败也继续 reload */ }
    window.location.reload();
  }

  /* ─────────────────────────────────────────────
     Service Worker 注册
     ───────────────────────────────────────────── */
  function registerSW() {
    if (!('serviceWorker' in navigator)) return;
    if (location.protocol === 'file:') return;
    navigator.serviceWorker.register('/static/sw.js', { scope: '/' })
      .then((reg) => {
        // ⭐ 监听 SW 消息 → 静默版本检查
        navigator.serviceWorker.addEventListener('message', (e) => {
          const d = e.data || {};
          if (d.type === 'pwa-version') {
            const cur = localStorage.getItem(PWA.HASH_KEY) || '';
            if (d.current_hash) {
              if (cur && cur !== d.current_hash) {
                showUpdateTip({ current_hash: d.current_hash });
              } else if (!cur) {
                localStorage.setItem(PWA.HASH_KEY, d.current_hash);
              }
            }
          }
        });
        // 定时静默检查
        setInterval(() => {
          const w = reg.active || reg.waiting || reg.installing;
          if (w) w.postMessage({ type: 'check-version' });
        }, 5 * 60 * 1000);
      })
      .catch(() => { /* 注册失败不影响主功能 */ });
  }

  /* ─────────────────────────────────────────────
     暴露 API
     ───────────────────────────────────────────── */
  // ⛔⛔⛔ **内部 PWA 常量对象必须挂上这些方法**（2026-11-26 实测踩到）
  //   本模块里有两处同名标识：
  //     ① 内部 `const PWA = { 常量 }`（模块作用域）
  //     ② 末尾 `window.PWA = { 对外API }`（全局）
  //   → 内部代码写 `PWA.setOffline(...)` / `PWA.toast(...)`
  //     命中的是 **①**（只有 4 个常量键）→ `PWA.setOffline is not a function`
  //     → 抛异常 → **离线提示条 / 版本提示整条链路挂掉**
  //   → 修法：把方法**挂回内部对象**（对外 API 不变，守卫断言不受影响）
  PWA.setOffline = setOffline;
  PWA.toast = (msg, kind) => {
    try { if (typeof window.toast === 'function') window.toast(msg, kind); }
    catch (_) { /* 忽略 */ }
  };
  PWA.INSTALLED_KEY = 'saap_pwa_installed';
  PWA.DISMISSED_KEY = 'saap_pwa_dismissed';
  PWA.HASH_KEY = 'saap_pwa_hash';
  PWA.BUILD_KEY = 'saap_pwa_build';

  window.PWA = {
    version: '1.0.0',
    installed: () => !!localStorage.getItem(PWA.INSTALLED_KEY),
    isStandalone: isStandalone,
    isWeChat: isWeChat,
    supportsPrompt: supportsPrompt,
    promptInstall: promptInstall,
    silentCheck: silentCheck,
    manualCheck: manualCheck,
    restart: restart,
    showUpdateTip: showUpdateTip,
    setOffline: setOffline,
    toast: (msg, kind) => {
      // ⛔ 复用商家端 toast（若可用），否则退回轻量提示
      if (typeof window.toast === 'function') {
        try { window.toast(msg, kind); return; } catch (_) { /* 降级 */ }
      }
      let t = document.getElementById('pwaToast');
      if (!t) {
        t = document.createElement('div');
        t.id = 'pwaToast';
        t.className = 'pwa-toast';
        document.body.appendChild(t);
      }
      t.textContent = msg;
      t.className = 'pwa-toast' + (kind === 'err' ? ' err' : '');
      t.style.display = 'block';
      clearTimeout(t._h);
      t._h = setTimeout(() => { t.style.display = 'none'; }, 3200);
    },
  };

  /* ─────────────────────────────────────────────
     启动
     ───────────────────────────────────────────── */
  function boot() {
    const ok = checkHTTPS();
    if (!ok) return;      // ⛔ HTTP 且未确认切换 → 不继续引导
    registerSW();
    ensureOfflineGuard();
    ensureBanner();
    silentCheck();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
