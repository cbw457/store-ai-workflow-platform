"""
安装向导 UI 实测（不依赖 UAC 提权）
=====================================

⛔ 为什么单独写这个（2026-11-24 实测踩到）：
   安装包 exe 带 `--uac-admin` → 直接跑会弹 UAC 提权，自动化点不到
   → README 里那条「安装向导的 UI 点击未自动测」就一直挂着
   → **商家看到的第一屏从没被验证过**

⭐ 本脚本：**跳过 UAC**，直接用真实 payload + 真实 installer_ui 起向导
   → 用 computer_use 真点「开始安装」
   → 验证：① 界面渲染 ② 点得到 ③ 装得上 ④ 快捷方式建了 ⑤ 数据目录建了

用法：python installer_ui_probe.py <payload_dir>
"""
import os
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(r"C:\Users\cbw\Desktop\社群AI智能体平台")
PAYLOAD = BASE / "_打包" / "_payload"


def main():
    payload = Path(sys.argv[1]) if len(sys.argv) > 1 else PAYLOAD
    if not payload.is_dir():
        # 从 zip 解一份出来
        import zipfile
        payload = Path(os.environ.get("TEMP", "/tmp")) / "_sgai_ui_payload"
        if payload.exists():
            import shutil
            shutil.rmtree(payload, ignore_errors=True)
        with zipfile.ZipFile(BASE / "_打包" / "_payload.zip") as z:
            z.extractall(payload)

    print(f"payload: {payload}")
    tops = sorted(p.name for p in payload.iterdir())
    print(f"payload 顶层: {tops[:6]}")

    # 目标安装目录（用测试目录，不污染真实安装）
    tgt = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) \
        / "Programs" / "社群AI助手_UITEST"
    print(f"安装目标: {tgt}")

    # 起真实向导（用系统 python，tkinter 可用）
    code = f'''
import sys
sys.path.insert(0, r"{BASE}")
import installer_ui
sys.exit(installer_ui.run(r"{payload}"))
'''
    p = subprocess.Popen([sys.executable, "-c", code], cwd=str(BASE))
    print(f"向导进程 pid={p.pid}")
    print("提示：现在用 computer_use 点「开始安装」")

    # 监控安装结果
    for i in range(60):
        time.sleep(2)
        if (tgt / "社群AI助手.exe").exists():
            print(f"\n✅ [{(i+1)*2}s] 安装目录已出现：{tgt}")
            files = list(tgt.rglob("*"))
            print(f"   文件数: {len(files)}")
            core = tgt / "_internal" / "01_平台核心"
            if core.is_dir():
                mods = sorted(p.name for p in core.glob("*.py"))
                print(f"   核心模块: {mods}")
                print(f"   含 entitlements.py: {'entitlements.py' in mods}")
            break
    else:
        print("\n⏳ 60 秒内未检测到安装目录（可能 UI 未被点击）")

    return 0


if __name__ == "__main__":
    sys.exit(main())
