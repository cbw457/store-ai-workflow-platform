# -*- coding: utf-8 -*-
"""
桌面窗口壳（pywebview）
========================

⛔⛔⛔ **为什么不能只让商家开浏览器**（2026-11-24 调研结论）
------------------------------------------------------------------
调研一手结论：
  · 国内做小商家生意的头部（有赞、小鹅通）是**纯 Web SaaS**
  · 需要桌面壳的（千牛、抖店、美图秀秀）也都是「桌面壳 + Web 后端」
  · **没有一家让商家自己跑本地后端服务**
  → 「浏览器 + 地址栏」在这个场景下**不是主流形态**，商家会觉得"这不像个软件"

所以：同一个后端，**两种呈现**——
  ① 默认：开一个真正的桌面窗口（无地址栏、无标签页）→ 商家感觉是软件
  ② 兜底：窗口起不来 → 自动退回浏览器（pywebview 在无 GUI 环境会失败）

⛔ **关键：本地服务仍然只监听 127.0.0.1，不对外开端口**
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

# ⛔⛔⛔ **路径必须在 import server 之前设好**（2026-11-24 实测踩到）
#    桌面壳.py 在平台根目录，server.py 在 05_接口服务/
#    → 打包成 onedir 后，05_接口服务 被 --add-data 放在 _internal/
#    → 不加 sys.path 就 `import server` 失败
# ⛔ 打包后 BASE 必须指向 _internal，不能是 exe 所在目录
#    （onedir 模式下 --add-data 的东西在 `_internal/` 子目录）
import os as _os

if getattr(sys, "frozen", False):
    # PyInstaller onedir：资源在 exe 同级的 _internal/
    _meipass = getattr(sys, "_MEIPASS", None)
    BASE = Path(_meipass) if _meipass else Path(sys.executable).parent / "_internal"
else:
    BASE = Path(__file__).resolve().parent

sys.path.insert(0, str(BASE / "01_平台核心"))
sys.path.insert(0, str(BASE / "05_接口服务"))
sys.path.insert(0, str(BASE))


def serve_background(host: str, port: int) -> None:
    """在后台线程里跑 HTTP 服务。"""
    import server
    server.serve(host=host, port=port, open_browser=False)


def open_window(url: str, title: str = "社群 AI 智能体平台",
                width: int = 1440, height: int = 960) -> bool:
    """
    开一个桌面窗口。成功返回 True，失败返回 False（调用方退回浏览器）。

    ⛔ 失败是**正常情况**（无 GUI 的服务器、缺 Edge WebView2、Linux 无 X11）
       → 必须有浏览器兜底，否则用户看到"双击没反应"
    """
    try:
        import webview
    except Exception:
        return False

    try:
        webview.create_window(
            title,
            url,
            width=width,
            height=height,
            min_size=(1100, 700),
            text_select=True,
        )
        # ⛔ 无边框样式会带来排版问题，用默认边框更稳
        webview.start()
        return True
    except Exception as e:
        print(f"[warn] window failed: {type(e).__name__}: {e}")
        return False


def main() -> int:
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    import os
    host = "127.0.0.1"
    port = int(os.environ.get("AGENT_PORT", "8945"))

    # 端口占用 → 自动往后找
    import socket
    for _ in range(20):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind((host, port))
            break
        except OSError:
            port += 1
    else:
        print("[ERROR] no free port")
        return 1

    url = f"http://{host}:{port}/"

    # ── 先起服务（后台线程） ──
    t = threading.Thread(target=serve_background, args=(host, port), daemon=True)
    t.start()

    # 等服务真的起来（别急着开窗口，否则显示连接失败）
    import urllib.request
    for _ in range(40):
        try:
            urllib.request.urlopen(f"{url}api/health", timeout=2).read()
            break
        except Exception:
            time.sleep(0.25)

    print(f"[platform] {url}")

    # ⛔⛔⛔ **--headless：只起服务不开窗口**（2026-11-25 P0 端到端实测用）
    #    → 打包后的 exe 要能被自动化测试驱动
    #    → 否则只能靠"手动点开看" → 自动化验收做不了
    #    → 用法：社群AI助手.exe --headless
    if "--headless" in sys.argv or "--no-browser" in sys.argv:
        print("[platform] headless 模式：只启动服务，不开窗口")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        return 0

    # ── 优先桌面窗口，失败退浏览器 ──
    if open_window(url):
        return 0

    print("[platform] fallback to browser")
    import webbrowser
    webbrowser.open(url)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
