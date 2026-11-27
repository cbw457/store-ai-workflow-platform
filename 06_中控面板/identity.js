/* ══════════════════════════════════════════════════════════════════════
   设备身份引导（2026-11-26 · PWA 双端数据互通）
   ══════════════════════════════════════════════════════════════════════
   ⛔⛔⛔ **为什么必须在 app.js 之前执行**
     app.js 第 7 行：`const TENANT = localStorage.getItem('saap_tenant') || 'default'`
     → 它在**加载瞬间**就把 tenant 固化成常量
     → 后面再改 localStorage **不生效**
     → 所以必须在 app.js 之前拿到**服务端权威 tenant** 并写好 localStorage

   ⭐ 作用
     · 生成设备安装 ID（存 localStorage）
     · 调 /api/identity/resolve 换服务端权威 tenant
     · 写回 localStorage → app.js 读到的是权威值
     · ⛔ 后端不可用时**保留原值**（不阻断启动）

   ⛔ 架构边界
     · 本模块只解决**身份绑定**；业务数据隔离仍由各模块负责
     · **不做离线业务**：后端不可用 → 沿用上次 tenant（仅界面可用）
   ══════════════════════════════════════════════════════════════════════ */
'use strict';

(function () {
  const DEVICE_KEY = 'saap_device_id';

  /** ⭐ 设备安装 ID（随机，存本地；服务端只存它的 hash） */
  function deviceId() {
    let id = null;
    try { id = localStorage.getItem(DEVICE_KEY); } catch (_) { /* 隐私模式 */ }
    if (!id) {
      const rnd = (crypto && crypto.randomUUID)
        ? crypto.randomUUID()
        : (Date.now().toString(36) + Math.random().toString(36).slice(2, 10));
      id = 'd' + rnd.replace(/[^a-zA-Z0-9]/g, '').slice(0, 24);
      try { localStorage.setItem(DEVICE_KEY, id); } catch (_) { /* 忽略 */ }
    }
    return id;
  }

  /** ⭐ 拿服务端权威 tenant（同步阻塞等待，最多 3.5 秒） */
  function resolveTenant() {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/identity/resolve', false);   // ⭐ 同步
    xhr.setRequestHeader('Content-Type', 'application/json');
    // ⛔⛔⛔ **同步请求不能设 timeout**（2026-11-26 实测踩到）
    //   浏览器规定：同步 XHR 设置 timeout 会抛
    //   `InvalidAccessError: Timeouts cannot be set for synchronous requests`
    //   → 原来这一行直接抛异常 → **整个 identity.js 挂掉**
    //   → tenant 根本没写回 localStorage → **双端数据互通形同虚设**
    //   → 修法：同步请求**不设 timeout**（靠 try/catch 兜底）
    try {
      xhr.send(JSON.stringify({
        device: deviceId(),
        requested_tenant: (function () {
          try { return localStorage.getItem('saap_tenant') || ''; }
          catch (_) { return ''; }
        })(),
      }));
      if (xhr.status === 200) {
        const r = JSON.parse(xhr.responseText);
        if (r && r.tenant) {
          try {
            const old = localStorage.getItem('saap_tenant');
            if (old !== r.tenant) {
              localStorage.setItem('saap_tenant', r.tenant);
            }
          } catch (_) { /* 忽略 */ }
          window.__IDENTITY__ = r;
          return r;
        }
      }
    } catch (_) {
      // ⛔ 后端不可用 → 保留原 tenant（不阻断启动）
    }
    return null;
  }

  // ⭐ 立刻执行（app.js 还没加载）
  resolveTenant();
})();
