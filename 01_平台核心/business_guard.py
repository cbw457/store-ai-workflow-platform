# -*- coding: utf-8 -*-
"""
业务目录保护标记
==================

⭐ 对应《需求基线》四、版本迭代 & 更新安全策略

  · **可更新资产**：核心程序、行业包、模板池、帮助文档、内置工作流描述、
    前端静态资源
  · **禁止更新触碰**：商家资料、素材库、快捷指令、会话记录、租户数据、
    密钥、运行配置
  · **更新流程不允许直接覆盖业务目录；业务目录设置保护标记，
    扫描命中直接阻断本次更新**

⛔ **为什么要有"标记"而不是只靠文件名特征**
  · `FORBIDDEN_PATTERNS` 是**文件名黑名单** → 只能挡住已知名字
  · 商家自己新建的目录（如 `07_知识库/我的门店资料/`）不在黑名单里
    → 但它**同样是不能被平台更新覆盖的业务数据**
  · ⛔ 所以需要**显式保护标记**（目录里放一个标记文件）
    → 扫描命中标记 → **整个更新阻断**（不是跳过该文件）

⭐ **标记文件**：`.business_protected`
  内容是 JSON（可带说明），**本身不进入交付包**
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: ⭐ **保护标记文件名**
MARKER_NAME = ".business_protected"

#: ⭐ **标记文件内容格式**
#:   {"reason": "为什么保护", "owner": "谁的业务", "created_at": "..."}
MARKER_SCHEMA = ("reason", "owner", "created_at")


def is_protected_dir(path: Path) -> bool:
    """
    ⭐ **该目录是否被保护**

    · 目录本身有标记文件 → 受保护
    · **父目录**有标记文件 → 也受保护（子目录继承）
    """
    try:
        p = Path(path)
        cur = p if p.is_dir() else p.parent
        while True:
            if (cur / MARKER_NAME).exists():
                return True
            if cur.parent == cur:
                break
            cur = cur.parent
    except Exception:
        return False
    return False


def marker_path(directory: Path) -> Path:
    """⭐ 标记文件路径。"""
    return Path(directory) / MARKER_NAME


def read_marker(directory: Path) -> dict | None:
    """
    ⭐ **读保护标记**

    返回标记内容（dict）；没有标记 → None
    """
    f = marker_path(directory)
    if not f.exists():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {"reason": str(d)}
    except Exception:
        return {"reason": "标记文件无法解析（仍视为受保护）"}


def write_marker(directory: Path, reason: str = "", owner: str = "",
                 created_at: str = "") -> dict:
    """
    ⭐ **打保护标记**

    ⛔ **不覆盖已有标记**（避免误改别人的业务说明）
    ⛔ 标记文件本身**不是业务数据** → 打标记不改变任何业务内容
    """
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    f = marker_path(d)
    if f.exists():
        return {"ok": True, "created": False,
                "marker": read_marker(d), "path": str(f)}
    payload = {
        "reason": reason or "业务数据目录，禁止平台更新覆盖",
        "owner": owner or "",
        "created_at": created_at or "",
        "schema": list(MARKER_SCHEMA),
    }
    f.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return {"ok": True, "created": True, "marker": payload, "path": str(f)}


def remove_marker(directory: Path) -> dict:
    """
    ⭐ **解除保护标记**

    ⛔ 需要显式调用（不做"自动解除"）—— 解除保护是危险动作
    """
    f = marker_path(Path(directory))
    if not f.exists():
        return {"ok": False, "error": "该目录没有保护标记"}
    f.unlink()
    return {"ok": True}


# ═════════════════════════════════════════════════════════════════════
#  扫描
# ═════════════════════════════════════════════════════════════════════
def scan_protected(root: Path | None = None,
                   subdirs: tuple[str, ...] | None = None) -> list[dict]:
    """
    ⭐ **扫描受保护目录**

    返回：`[{"path": ..., "relative": ..., "marker": {...}}, ...]`
    """
    root = Path(root) if root else ROOT
    subdirs = subdirs if subdirs is not None else (
        "07_知识库", "06_中控面板", "02_能力包", "04_工作流",
        "03_智能体模板", "01_平台核心")
    out = []
    for sd in subdirs:
        base = root / sd
        if not base.exists():
            continue
        # 只扫两层（顶层 + 下一层），避免深挖
        for d in [base] + [x for x in base.iterdir() if x.is_dir()]:
            if is_protected_dir(d):
                rel = str(d.relative_to(root)).replace("\\", "/")
                out.append({"path": str(d), "relative": rel,
                            "marker": read_marker(d) or {}})
    return out


def scan_violations(target_dir: Path,
                    protected_dirs: list[dict] | None = None) -> list[str]:
    """
    ⭐ **扫描更新源是否命中受保护目录**

    ⛔ **命中即阻断整个更新**（不是跳过单个文件）

    参数：
      target_dir    —— 即将写入的目录
      protected_dirs —— 已保护的目录清单（不传则自动扫描）

    返回：违规的相对路径列表（空 = 安全）
    """
    target = Path(target_dir).resolve()
    if protected_dirs is None:
        protected_dirs = scan_protected()

    violations: list[str] = []
    for pd in protected_dirs:
        prot = Path(pd["path"]).resolve()
        try:
            rel = target.relative_to(prot)
            violations.append(f"{pd['relative']}"
                              + (f"/{rel}".replace("\\", "/")
                                 if str(rel) != "." else "/"))
        except ValueError:
            # 反向：保护目录在 target 里面 → 也要拦（更新会覆盖它）
            try:
                rel = prot.relative_to(target)
                violations.append(f"{pd['relative']}"
                                  f"/{rel}".replace("\\", "/"))
            except ValueError:
                continue
    return sorted(set(violations))
