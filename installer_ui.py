# -*- coding: utf-8 -*-
"""
安装向导 UI（独立模块）
=========================

⛔⛔⛔ **这个文件是独立模块，不是脚本**（2026-11-24 实测踩到）
   原因：安装包引导脚本会 `import installer_ui`
   → 如果这里写 `from __future__ import annotations`
      → 动态加载时报 "No module named '__future__'"
      → （__future__ 必须在模块顶层第一句，importlib 动态加载不满足）
   → **所以：整个文件不写 `from __future__`**，只用 Python 3.11 原生类型注解

这个界面就是"信任"的载体：
   商家看到陌生 exe 会怕 → 看到有向导、有说明、能卸载 → 才敢装
"""

import os
import shutil
import subprocess
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

NAME = "社群AI助手"
EXE_NAME = "社群AI助手.exe"


def _default_install_dir() -> Path:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    return Path(pf) / NAME


def _default_user_dir() -> Path:
    """
    ⛔ 用户目录降级路径（2026-11-24 实测踩到）
       装到 Program Files 需要管理员权限 → 商家可能没密码
       → 降级到 `%LOCALAPPDATA%\Programs\`（Windows 官方推荐的用户级安装位置）
    """
    base = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))
    return Path(base) / "Programs" / NAME


def _default_data_dir() -> Path:
    ad = os.environ.get("APPDATA", str(Path.home()))
    return Path(ad) / "SocialGroupAI"


class Installer:
    def __init__(self, payload: Path, root: tk.Tk):
        self.payload = Path(payload)
        self.root = root
        self.target = tk.StringVar(value=str(_default_install_dir()))
        self.add_exclusion = tk.BooleanVar(value=False)
        self._build_ui()
        self._center()

    def _center(self):
        self.root.update_idletasks()
        w, h = 640, 600
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _build_ui(self):
        f = ttk.Frame(self.root, padding=20)
        f.pack(fill="both", expand=True)

        ttk.Label(f, text=NAME, font=("Microsoft YaHei UI", 20, "bold")).pack(anchor="w")
        ttk.Label(f, text="社群内容 AI 生产与合规预检工具",
                  font=("Microsoft YaHei UI", 10)).pack(anchor="w", pady=(2, 14))

        box = tk.Text(f, height=13, wrap="word", font=("Microsoft YaHei UI", 9),
                      bg="#f7f7f7", relief="flat", padx=10, pady=8)
        box.pack(fill="both", expand=True, pady=(0, 12))
        box.insert("1.0", """这个工具会做什么
─────────────────────────────
· 你上传商品实拍照片，填上产品名和价格
· 自动生成几版社群文案、一张可以直接发群里的海报
· 发之前帮你检查一遍：有没有违禁词、有没有虚假宣传
· 记住哪些写法有效，越用越顺手

这个工具不会做什么
─────────────────────────────
· 不会自动往你的微信群里发消息（你自己点发送）
· 不会把商品主体换成 AI 生成的图（AI 只处理背景）
· 不会把你的商品图片传到网上（所有处理都在你自己电脑上）
· 不会替你决定卖多少钱

数据存在哪
─────────────────────────────
· 商品图片、知识库、生成记录 → 这个电脑的用户目录
· 卸载时保留（你的东西不会因为卸载而消失）
""")
        box.configure(state="disabled")

        row = ttk.Frame(f)
        row.pack(fill="x", pady=(0, 8))
        ttk.Label(row, text="安装到：").pack(side="left")
        ttk.Entry(row, textvariable=self.target).pack(side="left", fill="x",
                                                      expand=True, padx=6)
        ttk.Button(row, text="更改", command=self._pick).pack(side="left")

        cb = tk.Frame(f)
        cb.pack(fill="x", pady=(0, 4))
        ttk.Checkbutton(cb, text="把本程序加入 Windows Defender 排除项（可选）",
                        variable=self.add_exclusion).pack(anchor="w")
        ttk.Label(cb, text="· 仅当你信任本程序时勾选；不勾不影响使用",
                  font=("Microsoft YaHei UI", 8)).pack(anchor="w")

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=(12, 0))
        ttk.Button(btns, text="开始安装", command=self._install).pack(
            side="left", fill="x", expand=True)
        ttk.Button(btns, text="取消", command=self.root.destroy).pack(
            side="left", padx=(8, 0))

        self.status = ttk.Label(f, text="", font=("Microsoft YaHei UI", 9))
        self.status.pack(anchor="w", pady=(10, 0))

    def _pick(self):
        d = filedialog.askdirectory(initialdir=self.target.get())
        if d:
            self.target.set(d)

    def _install(self):
        src = self.payload / NAME
        # ⛔⛔⛔ **兼容两种 payload 结构**（2026-11-24 实测踩到）
        #    期望结构 A：payload/社群AI助手/社群AI助手.exe  ← installer_ui 原本的假设
        #    实际结构 B：payload/社群AI助手.exe           ← 旧版制作脚本产出（扁平）
        #    当初两者不匹配 → 商家点「开始安装」直接弹「安装包内容不完整」→ 根本装不上
        #    ⭐ 现在：**两种都能认**，谁存在用谁，且给出真实错误信息。
        if not (src / EXE_NAME).exists():
            alt = self.payload / EXE_NAME
            if alt.exists():
                src = self.payload
            else:
                # 最后再兜一次：递归找（防止以后又变出第三种结构）
                hits = list(self.payload.rglob(EXE_NAME))
                if hits:
                    src = hits[0].parent
        if not (src / EXE_NAME).exists():
            tops = sorted(p.name for p in self.payload.iterdir())[:8] if self.payload.is_dir() else []
            messagebox.showerror(
                "找不到程序",
                f"安装包内容不完整，请重新下载。\n\n"
                f"（期望 {NAME}\\{EXE_NAME}）\n"
                f"安装包实际内容：{tops}")
            return
        tgt = Path(self.target.get())
        try:
            tgt.parent.mkdir(parents=True, exist_ok=True)
            self.status.config(text="正在复制文件…")
            self.root.update()
            if tgt.exists():
                shutil.rmtree(tgt, ignore_errors=True)
            try:
                shutil.copytree(src, tgt)
            except PermissionError:
                # ⛔⛔⛔ **权限不足 → 降级到用户目录**（2026-11-24 实测踩到）
                #    装到 `C:\Program Files\` 需要管理员权限
                #    → 商家电脑可能没有管理员密码 → 只能"安装失败"→ 直接放弃
                #    ⭐ 正解：**问商家要不要装到用户目录**（无需提权）
                #    → 用户目录一样能用，只是不能所有用户共享
                alt = _default_user_dir()
                if not messagebox.askyesno(
                        "需要管理员权限",
                        f"安装到 {tgt} 需要管理员权限。\n\n"
                        f"是否改装到你的用户目录？\n{alt}\n\n"
                        "（功能完全一样，只是这个安装只对你自己生效）"):
                    return
                tgt = alt
                tgt.parent.mkdir(parents=True, exist_ok=True)
                if tgt.exists():
                    shutil.rmtree(tgt, ignore_errors=True)
                shutil.copytree(src, tgt)
                self.target.set(str(tgt))

            data = _default_data_dir()
            data.mkdir(parents=True, exist_ok=True)
            (data / "knowledge").mkdir(exist_ok=True)
            (data / "generated").mkdir(exist_ok=True)

            if self.add_exclusion.get():
                self.status.config(text="正在配置 Defender…")
                self.root.update()
                subprocess.run(
                    ["powershell", "-NoProfile", "-Command",
                     f'Add-MpPreference -ExclusionPath "{tgt}"'],
                    capture_output=True, timeout=60)

            self._shortcuts(tgt)
            self.status.config(text="安装完成")
            messagebox.showinfo(
                "安装完成",
                f"{NAME} 已安装到：\n{tgt}\n\n"
                "桌面已有快捷方式，双击即可使用。\n\n"
                "第一次使用建议先看「商家使用手册」。")
        except Exception as e:
            messagebox.showerror("安装失败", f"{type(e).__name__}: {e}")

    def _shortcuts(self, tgt: Path):
        try:
            import win32com.client
            shell = win32com.client.Dispatch("WScript.Shell")
            start = (Path(os.environ.get("APPDATA", "")) /
                     "Microsoft/Windows/Start Menu/Programs")
            for folder in (start, Path.home() / "Desktop"):
                folder.mkdir(parents=True, exist_ok=True)
                lnk = shell.CreateShortCut(str(folder / f"{NAME}.lnk"))
                lnk.Targetpath = str(tgt / EXE_NAME)
                lnk.WorkingDirectory = str(tgt)
                lnk.save()
        except Exception:
            pass


def run(payload: Path) -> int:
    """入口：弹向导，返回退出码。"""
    root = tk.Tk()
    root.title(f"{NAME} 安装向导")
    root.resizable(False, False)
    inst = Installer(Path(payload), root)
    root.mainloop()
    return 0
