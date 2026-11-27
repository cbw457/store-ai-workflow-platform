# -*- coding: utf-8 -*-
"""
一键安装包构建器
================

⛔ **最终交付给商家的就是一个 exe**：双击 → 出现安装向导 → 装完桌面出现图标

做法（两段式）：
  ① 先用 PyInstaller 把 `安装向导.py` 打成**单文件 exe**（自带 Python 运行时）
  ② 再把 onedir 产物（程序本体）**塞进**这个 exe 里
     → 运行时先释放到 %TEMP%，再弹向导

⚠️ 为什么要两段式：
   onefile 打包**自带解压**，正好用来装 onedir 的程序本体
   （程序本体本身用 onedir 是为了**运行时启动快**）

⛔ **绝不做的事**：
   · 不静默加 Defender 排除项（向导里征询，默认不勾）
   · 不静默改防火墙
   · 不静默装服务/开机自启
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
DIST = BASE / "_打包"
NAME = "社群AI助手"
DESKTOP = Path.home() / "Desktop"


def build() -> Path | None:
    src = DIST / NAME
    if not src.is_dir():
        print(f"[ERR] 找不到程序本体：{src}")
        print("      请先运行：python 打包.py")
        return None

    # ── 阶段 1：把程序本体 + 向导 UI 打成 zip ──
    payload = DIST / "_payload.zip"
    if payload.exists():
        payload.unlink()
    print("[1/3] 压缩程序本体…")
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        # ⛔⛔⛔ **必须保留 `社群AI助手/` 这一层目录**（2026-11-24 实测踩到）
        #    installer_ui._install 的取法是：
        #        src = self.payload / NAME      → payload/社群AI助手/
        #        检查 (src / EXE_NAME).exists()  → payload/社群AI助手/社群AI助手.exe
        #    原来这里写的是 `z.write(p, p.relative_to(src))`
        #    → payload 里是**扁平**结构（exe 直接在顶层）
        #    → installer_ui 找不到 → 商家点「开始安装」直接弹
        #      「安装包内容不完整，请重新下载。」→ **根本装不上**
        #    ⛔ 这个 bug 只有对着"释放后的 payload"测才能发现，
        #       光测源码和光测 exe 都会漏掉它。
        for root, dirs, files in os.walk(src):
            for f in files:
                p = Path(root) / f
                # ⭐ 保留顶层目录名：写 NAME/相对路径，而不是裸相对路径
                z.write(p, f"{NAME}/{p.relative_to(src).as_posix()}")
        # ⛔ 向导 UI 必须一起进 payload（引导脚本 import 它）
        z.write(BASE / "installer_ui.py", "installer_ui.py")

    # ⛔ 自检：打包完立刻验证结构，别等商家装的时候才发现
    import zipfile as _zf
    with _zf.ZipFile(payload) as _z:
        _names = _z.namelist()
    _need = f"{NAME}/{NAME}.exe"
    if _need not in _names:
        print(f"[ERR] payload 结构不对！期望 {_need}，实际顶层："
              f"{sorted(set(n.split('/')[0] for n in _names))[:5]}")
        return None
    print(f"      {payload.stat().st_size/1024/1024:.1f} MB  ✅ 结构自检通过（{_need}）")

    # ── 阶段 2：生成引导脚本（释放 payload + 跑向导） ──
    boot = DIST / "_boot.py"
    boot.write_text(BOOTSTRAP, encoding="utf-8")

    # ── 阶段 3：打包成单文件 exe ──
    print("[2/3] 打包引导程序…")
    out_dir = DIST / "_installer"
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        # ⛔⛔⛔ **必须 --uac-admin**（2026-11-24 实测踩到）
        #    默认装到 `C:\Program Files\` → **需要管理员权限**
        #    → 不加这个 → 双击后 PermissionError: [WinError 5] 拒绝访问
        #    → 商家看到的是"安装失败"，而不是 UAC 提权弹窗
        "--uac-admin",
        "--name", f"{NAME}_安装包",
        "--distpath", str(out_dir),
        "--workpath", str(BASE / "_build_inst"),
        "--specpath", str(BASE / "_build_inst"),
        "--add-data", f"{payload};payload",
        "--hidden-import", "tkinter",
        # ⛔⛔⛔ **tkinter 的子模块必须显式带上**（2026-11-24 实测踩到）
        #    PyInstaller 的 tkinter hook 只打进了 tkinter/__init__.py
        #    → `from tkinter import filedialog, messagebox, ttk`
        #      报 "cannot import name 'filedialog' from 'tkinter'"
        "--hidden-import", "tkinter.filedialog",
        "--hidden-import", "tkinter.messagebox",
        "--hidden-import", "tkinter.ttk",
        "--hidden-import", "tkinter.font",
        "--hidden-import", "tkinter.constants",
        str(boot),
    ]
    r = subprocess.run(cmd, cwd=str(BASE))
    if r.returncode != 0:
        print(f"[ERR] 打包失败（{r.returncode}）")
        return None

    exe = out_dir / f"{NAME}_安装包.exe"
    if not exe.exists():
        print("[ERR] 没找到产物")
        return None

    # ── 阶段 4：拷到桌面 ──
    print("[3/3] 输出到桌面…")
    final = DESKTOP / f"{NAME}_安装包.exe"
    if final.exists():
        final.unlink()
    shutil.copy2(exe, final)
    print(f"\n[OK] {final}")
    print(f"     体积 {final.stat().st_size/1024/1024:.1f} MB")
    return final


BOOTSTRAP = '''# -*- coding: utf-8 -*-
"""安装包引导：释放 payload → 打开安装向导。"""
import os, shutil, subprocess, sys, tempfile, zipfile
from pathlib import Path

BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def _find_payload():
    """
    ⛔⛔⛔ **不要在函数里给 PAYLOAD 重新赋值**（2026-11-24 实测踩到）
       原来写成：
           PAYLOAD = BASE / "payload" / "_payload.zip"   # 模块级
           def main():
               if not PAYLOAD.exists():
                   PAYLOAD = alt      # ← 这一行让 Python 认定它是**局部变量**
               if not PAYLOAD.exists():   # ← 读的时候还没赋值 → UnboundLocalError
       报错：UnboundLocalError: cannot access local variable 'PAYLOAD'
       修法：**函数内一律用新名字**，绝不覆盖模块级变量
    """
    cands = [
        BASE / "payload" / "_payload.zip",
        Path(__file__).resolve().parent / "_payload.zip",
    ]
    for c in cands:
        if c.exists():
            return c
    return None


def main():
    payload = _find_payload()
    if payload is None:
        from tkinter import messagebox
        messagebox.showerror("安装包损坏", "找不到安装内容，请重新下载。")
        return 1
    target = Path(tempfile.gettempdir()) / "SocialGroupAI_Install"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(payload) as z:
        z.extractall(target)
    env = dict(os.environ)
    env["SGAI_PAYLOAD"] = str(target)
    # ⛔⛔⛔ **不要动态 import 向导脚本**（2026-11-24 实测踩到两个坑）
    #    坑1：sys.executable = 安装包 exe 自己 → 用它跑脚本会无限套娃
    #    坑2：importlib 动态加载 → `from __future__ import annotations`
    #         报 "No module named '__future__'"
    #         （__future__ 必须在模块顶层第一句，动态加载时不满足）
    #    ⭐ 正解：**把向导逻辑内联进引导脚本**（同一进程 tkinter）
    #       简单、无进程分裂、无 import 坑
    try:
        os.environ["SGAI_PAYLOAD"] = str(target)
        # ⛔ **用 runpy 加载向导 UI**，不要用 importlib.spec_from_file_location
        #    （spec 方式会走 __future__ 的坑，见上）
        #    runpy.run_path 走的是正常文件执行路径，__future__ 正常工作
        import runpy
        ns = runpy.run_path(str(target / "installer_ui.py"))
        rc = ns["run"](target)
    except Exception:
        import traceback
        traceback.print_exc()
        rc = 1
    shutil.rmtree(target, ignore_errors=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
'''

if __name__ == "__main__":
    sys.exit(0 if build() else 1)
