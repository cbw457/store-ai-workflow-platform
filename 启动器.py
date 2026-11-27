# -*- coding: utf-8 -*-
"""
一键启动器（桌面 App 形态）
==========================

商家双击这个文件就能用 —— 不需要装 Python，不需要开命令行。

⛔ **三种形态，一条代码**
  ① 源码运行（本文件，双击）
  ② 打包成 exe（PyInstaller）
  ③ 本地服务 + 浏览器（同一套 serve()）

打包命令（见 README）：
    pyinstaller --noconfirm --onefile --windowed ^
        --name "社群助手" --add-data "06_中控面板;06_中控面板" ^
        --add-data "07_知识库;07_知识库" ^
        启动器.py
"""

from __future__ import annotations

import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "01_平台核心"))
sys.path.insert(0, str(BASE / "05_接口服务"))

# ⛔⛔⛔ **Windows 控制台编码兜底**（2026-11-24 实测踩到）
#    现象：报错信息里带 emoji（❌）→ Windows 默认 GBK 编码
#         → `UnicodeEncodeError: 'gbk' codec can't encode character`
#         → **异常处理器自己崩了** → 真正的错误（sqlite3 缺失）被完全掩盖
#         → 排查时只看到"编码错误"，看不到"模块没找到"
#    修法：① stdout/stderr 换成 utf-8 + errors='replace'
#         ② 错误输出**只用纯 ASCII**，emoji 全部去掉
#    ⛔ 这条对**所有**要发给商家用的 Windows 程序都成立
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _open_browser(url: str, delay: float = 1.2):
    def _go():
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass
    threading.Thread(target=_go, daemon=True).start()


def main():
    print("=" * 56)
    print("  社群 AI 智能体平台")
    print("=" *56)

    try:
        import server
    except Exception as e:
        # ⛔ **错误信息只用 ASCII**（Windows GBK 控制台下 emoji 会让
        #    print 本身抛 UnicodeEncodeError，把真正的错误掩盖掉）
        print("")
        print("[ERROR] Failed to start: %s: %s" % (type(e).__name__, e))
        print("")
        print("Possible causes:")
        print("  1) PyYAML missing -> pip install pyyaml")
        print("  2) Incomplete install -> check 01_platform_core / 05_api_service exist")
        print("")
        try:
            input("Press Enter to exit...")
        except Exception:
            pass
        return 1

    # ⛔ 端口冲突：自动换端口（商家电脑上可能有别的服务占着）
    host = "127.0.0.1"
    port = int(os.environ.get("AGENT_PORT", "8945"))
    for _ in range(20):
        try:
            import socket
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind((host, port))
            break
        except OSError:
            port += 1
    else:
        print("❌ 找不到可用端口")
        input("\n按回车退出...")
        return 1

    url = f"http://{host}:{port}/"
    print(f"\n  面板地址：{url}")
    print("  关闭这个窗口 = 关闭平台\n")

    try:
        server.serve(host=host, port=port, open_browser=True)
    except KeyboardInterrupt:
        print("\n已退出")
    except Exception as e:
        print("")
        print("[ERROR] Runtime error: %s: %s" % (type(e).__name__, e))
        print("")
        try:
            input("Press Enter to exit...")
        except Exception:
            pass
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
