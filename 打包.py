# -*- coding: utf-8 -*-
"""PyInstaller 打包脚本（Windows）。

⛔ 为什么用 PyInstaller 而不是 Nuitka：
   实测数据（2026-11-24，GitHub issue 计数）：
     PyInstaller: AV 88 / 病毒 107 / Defender 58
     Nuitka:      AV 24 / 病毒  43 / Defender  0
   → Nuitka 误报明显更少，但本机没装且编译需 MSVC 工具链（小时级）
   → 一期用 PyInstaller（先能用），误报问题用 **NSIS 安装包** 缓解
     （商家看到有安装向导/卸载入口/发布者信息，信任度远高于裸 exe）
   → 二期有商家反馈了，再上 Nuitka 复刻一个

用法：
    python 打包.py
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
NAME = "社群AI助手"
DIST = BASE / "_打包"

def main():
    if not shutil.which("pyinstaller") and not (sys.executable and "pyinstaller"):
        print("请先 pip install pyinstaller")
        return 1

    # ⛔ 必须一起带的资源
    # ⛔⛔⛔ **必须用绝对路径**（2026-11-24 实测踩到）
    #    原来传相对路径 → PyInstaller 把它当成相对 --specpath 解析
    #    → "Unable to find '...\\_build\\00_架构设计'"
    #    → 打包直接失败（而且报错信息看着像目录不存在，其实是路径解析问题）
    adds = []
    # ⛔⛔⛔ **绝不打包 `平台工具/`**（2026-11-24 加）
    #    那里有**私钥**（private_key.b64）—— 进了安装包就等于把签发权送出去
    # ⛔⛔⛔ **04_工作流 必须打包**（2026-11-24 验收发现）
    #    里面有 service_catalog.yaml（服务目录）和 core_prompt.yaml（核心提示词）
    #    → 漏了它 → exe 启动后**问答入口直接废**（找不到服务目录）
    #    → 而且这个 bug 只在**打包后**才出现 → 源码模式测不出来
    # ⛔⛔⛔ **07_知识库 必须逐文件白名单**（2026-11-26 实测发现）
    #   原来整目录 --add-data → 把 **249MB 业务快照**（20 个 × 12MB）
    #   连同**商家业务数据**一起打进安装包
    #   ⛔⛔⛔ 双重问题：
    #     ① 隐私 —— 快照里是**别人的商家数据**（资料/素材/会话）
    #        → 商家拿到手 = 拿到别人数据 = **严重事故**
    #     ② 体积 —— 249MB 无用数据 → 安装包巨大
    #   ✅ 改为逐文件白名单：只打**程序需要**的文件，不碰任何业务数据
    _KB_ALLOW = [
        "settings.json",          # 运行配置（不含密钥，密钥在 .env）
    ]
    _KB_ALLOW_DIRS = [
        "generated",              # 资源生成目录（静态资源）
    ]
    _KB_DENY = [
        "_snapshots",             # ⛔ 业务快照 —— 绝不打
        "_delivery",              # ⛔ 交付分发目录 —— 绝不打
        "*.sqlite",               # ⛔ 所有数据库 —— 运行时自己建
        "*.sqlite-wal", "*.sqlite-shm",
        "*.zip",                  # ⛔ 导出包/交付包 —— 绝不打
        "*.key",                  # ⛔ 授权码 —— 绝不打
        "mission_control.key",    # ⛔ 中控授权码 —— 绝不打
        "delivery.key",           # ⛔ 分发令牌密钥 —— 绝不打
    ]
    for src in ["00_架构设计", "01_平台核心", "02_能力包", "03_智能体模板",
                "04_工作流", "05_接口服务", "06_中控面板"]:
        p = BASE / src
        if not p.is_dir():
            continue
        if src == "04_工作流":
            # ⛔⛔⛔ **04_工作流 下的「轮子」目录单独处理**（2026-11-26 阶段二）
            #   整目录 --add-data 会把**草稿 / 测试中 / 已下线**的轮子一起打进包
            #   → 商家机器上会看到没校验过的半成品轮子
            #   → ✅ 正确做法：只打**已上架（status: listed）**的轮子
            _wf_dir = p / "轮子"
            # ⛔ **不打整目录**（会带进草稿轮子）→ 只打顶层文件 + 主题目录
            for _tf in sorted(p.iterdir()):
                if _tf.is_file():
                    adds += ["--add-data",
                             f"{_tf};{src}/{_tf.name}"]
                elif _tf.is_dir() and _tf.name != "轮子":
                    adds += ["--add-data",
                             f"{_tf};{src}/{_tf.name}"]
            if _wf_dir.is_dir():
                _n_listed = 0
                for _wd in sorted(_wf_dir.iterdir()):
                    if not _wd.is_dir():
                        continue
                    _wf_yaml = _wd / "workflow.yaml"
                    if not _wf_yaml.is_file():
                        continue
                    try:
                        _txt = _wf_yaml.read_text(encoding="utf-8")
                    except Exception:
                        continue
                    # ⛔ 只放行 status: listed（未上架的一律不打）
                    if "status: listed" not in _txt:
                        continue
                    adds += ["--add-data",
                             f"{_wd};04_工作流/轮子/{_wd.name}"]
                    _n_listed += 1
                print(f"   📦 04_工作流/轮子：只打包**已上架**轮子"
                      f"（{_n_listed} 个），草稿/测试中/已下线**不打**")
            continue
        adds += ["--add-data", f"{p};{src}"]

    # ── 07_知识库：逐文件白名单 ──
    _kb = BASE / "07_知识库"
    if _kb.is_dir():
        for _f in _kb.iterdir():
            if _f.is_file():
                # 只放行明确列出的（且不是密钥）
                if _f.name in _KB_ALLOW:
                    adds += ["--add-data", f"{_f};07_知识库"]
                continue
            if _f.is_dir():
                # 只放行明确列出的目录
                if _f.name in _KB_ALLOW_DIRS:
                    adds += ["--add-data", f"{_f};07_知识库/{_f.name}"]
                continue
        print("   📦 07_知识库：只打包白名单文件，"
              "**排除所有 sqlite / 快照 / 交付包 / 密钥**")

    # ── 商家试用包：随包文档（PWA 评审用）──
    _docs = BASE / "00_架构设计"
    _DOC_ALLOW = [
        "PWA前端形态评审文档-20261126.md",      # ⭐ PWA 架构边界（给商家看）
        "门店评审-三页面反馈表-20261126.md",      # ⭐ 评审反馈表
        "评审记录-封版后改动申请.md",             # ⭐ 评审记录表
        "封版基线-20261126.md",                  # ⭐ 权威基线
    ]
    for _d in _DOC_ALLOW:
        _f = _docs / _d
        if _f.exists():
            adds += ["--add-data", f"{_f};商家文档"]
    print("   📄 商家文档：PC/移动端启动说明 + 三页面反馈表 + 评审记录表")

    # ⛔⛔⛔ **不含 09_中控后台**（2026-11-26 用户拍板）
    #   私有化客户不能访问超级中控 → 商家试用包**绝不带**
    #   G25-3 守卫长期守护这一点
    print("   ⛔ 不含 09_中控后台（私有化客户不部署中控）")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        # ⛔⛔⛔ **onedir，不是 onefile**（2026-11-24 调研实测结论）
        #    PyInstaller issue #9138 / #9426：onefile 冷启动**2 秒起**
        #    原因：onefile 每次启动都要把整个包解压到 %TEMP%/_MEIxxxx
        #          → 解压耗时 + 杀软实时扫描 → 体感很慢
        #    onedir（文件夹模式）免解压 → **启动快得多**
        #    ⚠️ 代价：分发是"一个文件夹"而不是"一个 exe"
        #       → 所以**必须配安装包**（NSIS/Inno）把整个文件夹打进去
        "--onedir",
        "--windowed",
        "--name", NAME,
        "--distpath", str(DIST),
        "--workpath", str(BASE / "_build"),
        "--specpath", str(BASE / "_build"),
        "--hidden-import", "webview",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "yaml",
        "--hidden-import", "PIL.Image",
        # ⛔⛔⛔ **sqlite3 必须显式带上**（2026-11-24 实测踩到）
        #    PyInstaller 默认**不收集 sqlite3**（它是可选的 C 扩展）
        #    → 打包后 `import sqlite3` → ModuleNotFoundError
        #    → 平台台账/知识库直接不可用 → 整个 exe 白打
        "--hidden-import", "sqlite3",
        "--hidden-import", "sqlite3.dbapi2",
        # ⭐ qrcode（PC 端微信扫码登录的二维码）
        #   ⛔ PyInstaller 不会自动收集**纯 Python 但无 __init__ 引用**的包
        #   → 漏了它 → 商家机器上二维码空白 → 微信登录不可用
        #   → 显式带上（含 SVG 工厂，不依赖 PIL）
        "--hidden-import", "qrcode",
        "--hidden-import", "qrcode.image.svg",
        "--hidden-import", "qrcode.image.base",
        "--exclude-module", "torch",
        "--exclude-module", "paddle",
        "--exclude-module", "matplotlib",
        # ⛔ 排除大件（调研实测体积）
        "--exclude-module", "scipy",
        "--exclude-module", "pandas",
        "--exclude-module", "IPython",
        "--exclude-module", "notebook",
    ] + adds + [str(BASE / "桌面壳.py")]

    print("执行：")
    print(" ".join(cmd[:20]), "...")
    r = subprocess.run(cmd, cwd=str(BASE))
    if r.returncode != 0:
        print(f"\n❌ 打包失败（退出码 {r.returncode}）")
        return r.returncode

    out = DIST / NAME
    exe = out / f"{NAME}.exe"
    if exe.exists():
        size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
        print(f"\n✅ 打包成功：{exe}")
        print(f"   目录总大小：{size / 1024 / 1024:.1f} MB")
        print(f"   ⚠️ onedir 模式 → 分发时要打包**整个 {NAME} 文件夹**")
        return 0
    print("\n❌ 没找到产物")
    return 1


if __name__ == "__main__":
    sys.exit(main())
