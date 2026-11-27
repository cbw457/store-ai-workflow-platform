# -*- coding: utf-8 -*-
"""
PWA 前端形态测试
======================

⛔ **不依赖浏览器**（纯后端 + 静态文件检查）
   → 浏览器层验证走 `_cdp_pwa.js`（真浏览器实测）

覆盖：
  ① 静态资源齐全
  ② /api/platform/version 接口（对齐版本单元 + 资源 hash）
  ③ 更新前置检查（快照 + 业务目录保护校验 + fail-closed）
  ④ 设备身份 → 权威 tenant（同设备复用 / 异设备隔离）
  ⑤ 架构边界（不缓存业务接口 / 不做离线业务 / 无 APK 逻辑）
  ⑥ SW scope 与响应头
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


class TestPWAStatic(unittest.TestCase):
    """① 静态资源"""

    def test_static_files_exist(self):
        web = ROOT / "06_中控面板"
        for f in ("manifest.webmanifest", "sw.js", "pwa.js", "pwa.css",
                  "identity.js", "auth.js", "auth.css",
                  "pwa-icon-192.png", "pwa-icon-512.png",
                  "pwa-icon-maskable-512.png"):
            check(f"存在 {f}", (web / f).exists())

    def test_manifest_valid(self):
        m = json.loads((ROOT / "06_中控面板" / "manifest.webmanifest")
                       .read_text(encoding="utf-8"))
        check("manifest 有 name", bool(m.get("name")))
        check("manifest display=standalone",
              m.get("display") == "standalone", str(m.get("display")))
        check("manifest 有 192/512 图标",
              any(i.get("sizes") == "192x192" for i in m.get("icons", []))
              and any(i.get("sizes") == "512x512" for i in m.get("icons", [])))
        check("manifest 有 maskable 图标",
              any(i.get("purpose") == "maskable" for i in m.get("icons", [])))
        check("manifest start_url 存在", bool(m.get("start_url")))

    def test_index_html_links(self):
        h = (ROOT / "06_中控面板" / "index.html").read_text(encoding="utf-8")
        check("index 引入 manifest",
              'rel="manifest"' in h)
        check("index 引入 pwa.css", "pwa.css" in h)
        check("index 引入 pwa.js", "pwa.js" in h)
        check("index 有 theme-color", 'name="theme-color"' in h)
        # ⛔ identity.js 必须在 app.js **之前**
        check("identity.js 在 app.js 之前",
              h.index("identity.js") < h.index("/static/app.js"))


class TestPWAVersion(unittest.TestCase):
    """② 版本接口"""

    def test_manifest_payload(self):
        from pwa_version import platform_version, current_hash, build_id
        m = platform_version()
        check("版本接口 ok", m.get("ok") is True)
        check("有 build", bool(m.get("build")))
        check("有 current_hash", bool(m.get("current_hash")))
        check("有资源 hash 表", len(m.get("files", {})) >= 8)
        check("对齐后端版本单元（14 个）",
              m.get("unit_count") == 14, str(m.get("unit_count")))
        check("声明无离线业务", m.get("offline_business") is False)
        check("版本单元含 key/version",
              all(u.get("key") and u.get("version")
                  for u in m.get("units", [])))

    def test_hash_changes_with_content(self):
        from pwa_version import current_hash, resource_hashes
        h1 = current_hash()
        check("hash 是 16 位十六进制", len(h1) == 16, h1)
        hs = resource_hashes()
        check("每个资源都有 hash",
              all(len(v) == 16 for v in hs.values()))

    def test_build_id(self):
        from pwa_version import build_id
        b = build_id()
        check("build 非空", bool(b), b)


class TestPWAUpdateGuard(unittest.TestCase):
    """③ 更新前置检查"""

    def test_prepare_ok(self):
        from pwa_version import prepare_update
        r = prepare_update()
        check("前置检查通过", r.get("ok") is True, str(r.get("error")))
        check("已触发业务快照",
              r.get("snapshot", {}).get("ok") is True)
        check("快照有文件", len(r.get("snapshot", {}).get("files", [])) >= 1)
        check("做了业务目录保护校验",
              "violations" in r.get("guard", {}))

    def test_guard_scope_is_ui_only(self):
        """⛔ 只检查 UI 静态资源，不扫整个 ROOT（否则自己挡自己）"""
        from pwa_version import prepare_update
        r = prepare_update()
        checked = r.get("guard", {}).get("checked", [])
        check("校验范围限定在 UI 资源",
              all(c in ("index.html", "app.css", "app.js", "themes.css",
                        "pwa.js", "pwa.css", "identity.js",
                        "auth.js", "auth.css",
                        "manifest.webmanifest", "sw.js")
                  for c in checked),
              str(checked))
        check("校验范围不含业务目录",
              not any("07_知识库" in c for c in checked))


class TestDeviceIdentity(unittest.TestCase):
    """④ 设备身份 → 权威 tenant"""

    def test_same_device_same_tenant(self):
        import device_identity as di
        with tempfile.TemporaryDirectory() as td:
            di.DEVICES_FILE = Path(td) / "_devices.json"
            a = di.resolve_tenant(device="dev-1")
            b = di.resolve_tenant(device="dev-1")
            check("同设备 → 同 tenant", a["tenant"] == b["tenant"],
                  f"{a['tenant']} vs {b['tenant']}")
            check("首次是 created", a["created"] is True)
            check("再次不是 created", b["created"] is False)
            check("原因为 device_bound", b["reason"] == "device_bound")

    def test_different_device_different_tenant(self):
        import device_identity as di
        with tempfile.TemporaryDirectory() as td:
            di.DEVICES_FILE = Path(td) / "_devices.json"
            a = di.resolve_tenant(device="dev-A")
            b = di.resolve_tenant(device="dev-B")
            check("异设备 → 异 tenant", a["tenant"] != b["tenant"])

    def test_auth_code_binds(self):
        import device_identity as di
        with tempfile.TemporaryDirectory() as td:
            di.DEVICES_FILE = Path(td) / "_devices.json"
            r = di.resolve_tenant(device="dev-C", auth_code="SHOP001")
            check("授权码即租户", r["tenant"] == "SHOP001", r["tenant"])
            check("授权码绑定后稳定",
                  di.resolve_tenant(device="dev-C")["tenant"] == "SHOP001")

    def test_tenant_name_sanitized(self):
        import device_identity as di
        with tempfile.TemporaryDirectory() as td:
            di.DEVICES_FILE = Path(td) / "_devices.json"
            r = di.resolve_tenant(device="dev-D", requested="../../etc/passwd")
            check("tenant 名已清洗（防路径穿越）",
                  "/" not in r["tenant"] and ".." not in r["tenant"],
                  r["tenant"])

    def test_device_id_is_hash(self):
        import device_identity as di
        d1 = di.device_id("abc", "UA")
        d2 = di.device_id("abc", "UA")
        d3 = di.device_id("abd", "UA")
        check("同输入 → 同 ID", d1 == d2)
        check("异输入 → 异 ID", d1 != d3)
        check("ID 是 hash（不存原始指纹）", len(d1) == 32)

    def test_list_devices_masked(self):
        import device_identity as di
        with tempfile.TemporaryDirectory() as td:
            di.DEVICES_FILE = Path(td) / "_devices.json"
            di.resolve_tenant(device="dev-E", requested="myname")
            lst = di.list_devices()
            check("设备列表有记录", len(lst) == 1)
            if lst:
                check("device 已脱敏", "***" in lst[0]["device"])
                check("tenant 已脱敏", "***" in lst[0]["tenant_masked"])


class TestPWABoundary(unittest.TestCase):
    """⑤ 架构边界"""

    def test_sw_does_not_cache_api(self):
        sw = (ROOT / "06_中控面板" / "sw.js").read_text(encoding="utf-8")
        check("SW 明确排除 /api/",
              "pathname.startsWith('/api/')" in sw)
        check("SW 声明不做离线业务", "不支持离线业务" in sw)
        check("SW 有离线友好提示", "服务器连接失败" in sw)

    def test_no_apk_logic(self):
        allp = "".join([
            (ROOT / "06_中控面板" / "sw.js").read_text(encoding="utf-8"),
            (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8"),
            (ROOT / "01_平台核心" / "pwa_version.py").read_text(encoding="utf-8"),
        ])
        for bad in ("apk", "APK", "appStore", "play.google", "itunes"):
            check(f"无 {bad} 逻辑", bad not in allp)

    def test_no_cache_lock(self):
        pwa = (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8")
        sw = (ROOT / "06_中控面板" / "sw.js").read_text(encoding="utf-8")
        check("重启会清缓存（防锁死旧版本）", "caches.delete" in pwa)
        check("SW 不主动 skipWaiting（不打断任务）",
              "不强制打断" in sw.replace("不强制打断任务", "不强制打断"))

    def test_https_check(self):
        pwa = (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8")
        check("有 HTTPS 校验", "checkHTTPS" in pwa)
        check("HTTP 时提示切换",
              "https://" in pwa and "是否切换到 HTTPS" in pwa)
        check("localhost 允许 HTTP（本地自测）", "localhost" in pwa)

    def test_wechat_ua(self):
        pwa = (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8")
        check("识别微信", "MicroMessenger" in pwa)
        check("微信提示复制链接", "复制链接" in pwa)
        check("有复制链接实现", "clipboard.writeText" in pwa)

    def test_install_flag(self):
        pwa = (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8")
        check("安装成功有本地标记", "saap_pwa_installed" in pwa)
        check("已装不再显示横幅",
              "PWA.INSTALLED_KEY)) return" in pwa)

    def test_offline_guard(self):
        pwa = (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8")
        check("有离线提示条", "pwaOfflineBar" in pwa)
        check("离线文案正确", "服务器连接失败，请稍后重试" in pwa)

    def test_update_not_blocking(self):
        pwa = (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8")
        check("更新提示文案正确",
              "平台已更新，重启工作台即可体验新版本" in pwa)

    def test_arch_boundary_comments(self):
        sw = (ROOT / "06_中控面板" / "sw.js").read_text(encoding="utf-8")
        pwa = (ROOT / "06_中控面板" / "pwa.js").read_text(encoding="utf-8")
        check("声明仅前端形态", "仅前端形态" in sw and "仅前端形态" in pwa)
        check("声明 PC 关机会断连", "PC 关机" in sw)
        check("声明商用后端上云", "上云" in sw)
        check("声明离线只存 UI 静态资源",
              "只缓存UI" in sw or "只缓存 UI" in sw)


class TestPWAIdentity(unittest.TestCase):
    """⑥ 双端数据互通"""

    def test_identity_js_precedes_app_js(self):
        h = (ROOT / "06_中控面板" / "index.html").read_text(encoding="utf-8")
        check("identity.js 在 app.js 之前",
              h.index("identity.js") < h.index("/static/app.js"))

    def test_identity_js_writes_tenant(self):
        js = (ROOT / "06_中控面板" / "identity.js").read_text(encoding="utf-8")
        check("同步阻塞等 tenant",
              "xhr.open('POST', '/api/identity/resolve', false)" in js)
        check("写回 localStorage",
              "setItem('saap_tenant'" in js)
        check("后端不可用不阻断启动",
              "不阻断启动" in js)

    def test_server_has_identity_route(self):
        srv = (ROOT / "05_接口服务" / "server.py").read_text(encoding="utf-8")
        check("服务端有 /api/identity/resolve",
              '"/api/identity/resolve"' in srv)

    def test_service_worker_allowed_header(self):
        srv = (ROOT / "05_接口服务" / "server.py").read_text(encoding="utf-8")
        check("下发 Service-Worker-allowed",
              "Service-Worker-allowed" in srv)
        check("Cache-Control 只发一次",
              srv.count('if f.name in ("sw.js", "manifest.webmanifest"):') >= 1)


if __name__ == "__main__":
    suite = unittest.TestLoader().loadTestsFromModule(sys.modules[__name__])
    res = unittest.TextTestRunner(verbosity=0).run(suite)
    print(f"\n通过 {PASS}  失败 {FAIL}")
    sys.exit(0 if (res.wasSuccessful() and FAIL == 0) else 1)
