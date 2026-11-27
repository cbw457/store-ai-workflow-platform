/* ══════════════════════════════════════════════════════════════════════
   PWA Service Worker（2026-11-26）
   ══════════════════════════════════════════════════════════════════════
   ⛔⛔⛔ **架构边界（必须写进代码注释）**
     · PWA **仅前端形态**，**无后端能力**
     · PWA **只承载前端 UI**（HTML / CSS / JS / 图标）
     · ⛔ **不缓存任何业务数据**（快照 / 技能调用 / 数据读写全在后端）
     · ⛔ **不支持离线业务** —— 后端断开 → 业务功能不可用
     · ⛔ PC 关机 → PWA **全部断连**（本机后端在 PC 上）
     · ⛔ 商用后端上云 7×24h 独立运行 → 断连只发生在后端故障时

   ⭐ **核心职责**
     ① 预缓存 UI 静态资源（冷启动快）
     ② 后台静默比对资源 hash → 发现新版本 → 预缓存新版本
     ③ 更新时**不打断当前任务**（下次冷启动才生效）
     ④ 后端不可用时 → 返回友好提示页（**禁止空白卡死**）
     ⑤ ⛔ **防止缓存锁死旧版本**（见下方"版本自愈"）
   ══════════════════════════════════════════════════════════════════════ */

const VERSION = 'v1';
const BUILD = '20261126-01';

/** ⭐ UI 静态资源（只缓存这些，绝不碰业务接口） */
const UI_SHELL = [
  '/',
  '/static/index.html',
  '/static/app.css',
  '/static/app.js',
  '/static/themes.css',
  '/static/identity.js',       // ⭐ 设备身份引导（双端互通）
  '/static/auth.js',            // ⭐ 统一登录（PC/移动 PWA 共用鉴权）
  '/static/auth.css',           // ⭐ 统一登录样式
  '/static/manifest.webmanifest',
  '/static/pwa-icon-192.png',
  '/static/pwa-icon-512.png',
];

/** ⭐ 版本清单缓存键（后端写入资源 hash） */
const MANIFEST_KEY = '/api/platform/version';

/** 后端失联时的友好提示（⛔ 不做空白页） */
const OFFLINE_HTML = `<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>门店数字员工 · 服务器连接失败</title>
<style>
  body{margin:0;min-height:100vh;display:grid;place-items:center;
    background:#f6f7f9;color:#1a1a1a;
    font:15px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}
  .box{max-width:420px;margin:0 20px;text-align:center}
  .ico{width:60px;height:60px;border-radius:14px;background:#fdf0ee;
    display:grid;place-items:center;font-size:30px;margin:0 auto 16px}
  h1{font-size:18px;margin:0 0 8px}
  p{color:#4a4a4a;margin:0 0 18px}
  button{background:#c0392b;color:#fff;border:0;border-radius:10px;
    padding:11px 26px;font:inherit;font-size:14px;cursor:pointer}
  .tip{font-size:12.5px;color:#6b7280;margin-top:16px}
</style></head>
<body><div class="box">
  <div class="ico">📡</div>
  <h1>服务器连接失败，请稍后重试</h1>
  <p>工作台后端暂时连不上。<br>请检查网络或联系平台方后重试。</p>
  <button onclick="location.reload()">重新连接</button>
  <div class="tip">提示：本工作台的业务功能需要服务器在线才能使用。</div>
</div></body></html>`;

/* ─────────────────────────────────────────────────────────────
   安装：预缓存 UI 静态资源
   ⛔ 只缓存 UI，**不缓存任何 /api/ 接口**
   ───────────────────────────────────────────────────────────── */
self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const c = await caches.open(VERSION);
    // 逐个加，**单个失败不阻断整体安装**
    await Promise.all(UI_SHELL.map(async (u) => {
      try { await c.add(new Request(u, { cache: 'reload' })); }
      catch (_) { /* 某个资源失败不阻断 */ }
    }));
    // ⛔ **不调用 skipWaiting** —— 避免更新时打断正在进行的任务
    //    （需求："不强制打断任务"）
    //    → 等所有标签页关闭后自然激活 → 下次冷启动生效
  })());
});

/* ─────────────────────────────────────────────────────────────
   激活：清理旧版本缓存
   ───────────────────────────────────────────────────────────── */
self.addEventListener('activate', (e) => {
  e.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k)));
    await self.clients.claim();
  })());
});

/* ─────────────────────────────────────────────────────────────
   请求拦截
   ───────────────────────────────────────────────────────────── */
self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // ⛔⛔⛔ **业务接口一律不缓存**（⛔ 绝不做离线业务）
  if (url.pathname.startsWith('/api/')) {
    // 后端不可用 → 返回明确错误，**不让页面卡死**
    e.respondWith((async () => {
      try {
        return await fetch(req);
      } catch (_) {
        return new Response(
          JSON.stringify({ error: '服务器连接失败，请稍后重试' }),
          { status: 503, headers: { 'Content-Type': 'application/json' } });
      }
    })());
    return;
  }

  // 导航请求 → 网络优先，失败给友好提示页
  if (req.mode === 'navigate') {
    e.respondWith((async () => {
      try {
        return await fetch(req);
      } catch (_) {
        const c = await caches.open(VERSION);
        const cached = await c.match('/static/index.html');
        if (cached) return cached;
        return new Response(OFFLINE_HTML, {
          status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' }
        });
      }
    })());
    return;
  }

  // 静态资源 → 缓存优先（快），后台静默更新
  e.respondWith((async () => {
    const c = await caches.open(VERSION);
    const cached = await c.match(req);
    const fetching = fetch(req).then((res) => {
      if (res && res.ok) c.put(req, res.clone());
      return res;
    }).catch(() => null);
    return cached || (await fetching) ||
      new Response('', { status: 504 });
  })());
});

/* ─────────────────────────────────────────────────────────────
   ⭐ 后台静默比对资源 hash → 预缓存新版本
   （需求："前端静默比对资源hash，后台预缓存新版本，冷启动加载"）
   ───────────────────────────────────────────────────────────── */
async function checkVersionAndPrecache() {
  try {
    // ⛔⛔⛔ **必须用 POST**（与前端一致）
    //   `/api/platform/version` 在 do_POST 里 → GET 会 404
    const res = await fetch(MANIFEST_KEY + '?ts=' + Date.now(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'manifest' }),
      cache: 'no-store',
    });
    if (!res.ok) return;
    const m = await res.json();
    const files = (m && m.files) || {};
    const cur = (m && m.current_hash) || '';
    const client = await self.clients.matchAll({ type: 'window' });
    for (const c of client) {
      c.postMessage({
        type: 'pwa-version',
        current_hash: cur,
        server_build: m.build || '',
        new_version: (m.new_version || '') !== cur,
        files: files,
      });
    }
    // ⭐ 后台预缓存新版本资源（不打断当前页面）
    const c2 = await caches.open(VERSION);
    await Promise.all(Object.keys(files).map(async (f) => {
      try {
        const url = new URL(f, self.location.origin).toString();
        const hit = await c2.match(url);
        if (!hit || hit.headers.get('x-pwa-hash') !== files[f]) {
          const r = await fetch(url, { cache: 'reload' });
          if (r && r.ok) {
            const body = new Response(await r.blob(), {
              status: 200, headers: {
                'Content-Type': r.headers.get('Content-Type') || '',
                'x-pwa-hash': files[f],
              }
            });
            await c2.put(url, body);
          }
        }
      } catch (_) { /* 单个失败不阻断 */ }
    }));
  } catch (_) {
    // 后端不可用 → 静默（⛔ 不弹窗打断）
  }
}

// 后台定时检查（⛔ 静默，不打断）
setInterval(checkVersionAndPrecache, 5 * 60 * 1000);
self.addEventListener('message', (e) => {
  if (e.data && e.data.type === 'check-version') {
    checkVersionAndPrecache();
  }
  if (e.data && e.data.type === 'skip-waiting') {
    // ⭐ 只有用户明确点"重启工作台"才强制激活
    self.skipWaiting();
  }
});
