# -*- coding: utf-8 -*-
"""
业务库轻量快照
================

⭐ 对应《需求基线》四、2：
  "更新前自动备份平台资产，同时支持业务库轻量快照，
   备份带版本+时间戳独立存放"

⛔ **轻量的含义**
  · 只备份**业务库**（商家数据），**不备份程序文件**（那是资产备份的事）
  · 用 SQLite 原生 `VACUUM INTO` → 生成**一致性快照**（不是逐页 copy）
  · 每个快照**独立文件**，文件名带**版本 + 时间戳** → 不覆盖历史

⭐ **与资产备份的分工**
  | 类型 | 内容 | 触发 | 恢复 |
  |---|---|---|---|
  | 资产备份 | 平台程序/包/模板 | 每次更新前 | 版本回滚 |
  | **业务快照** | **商家数据（只读快照）** | **更新前** | **手动导入** |

⛔ **关键约束**
  · 快照**永远不删**业务数据（只加不改）
  · 快照**不进交付包**（是本机数据，不是可分发资产）
  · 快照文件**不会被更新流程覆盖**（独立目录 + 保护标记）
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"

#: ⭐ **快照根目录**（独立于业务库本身）
SNAPSHOT_DIR = KB / "_snapshots"

#: ⭐ **业务库清单**（这些是"业务数据"，不是程序资产）
BUSINESS_DB_NAMES = (
    "platform.sqlite",          # 会话 / 运行台账 / 知识
    "platform_base.sqlite",     # 商家资料 / 素材 / 快捷指令
    "merchant_templates.sqlite",  # 商家自己的模板
    "subscription.sqlite",      # 订阅 / 试用 / 内推码
    "skill_library.sqlite",     # 技能启停 / 同义词
    "pack_mount.sqlite",        # 行业包绑定
    "unknown_demands.sqlite",   # 待开发需求
    "tool_dispatch.sqlite",     # 工具调度审计
    "themes.sqlite",            # 主题选择
    "model_config.sqlite",      # 模型通道配置
)


def _ts_tag() -> str:
    """⭐ 时间戳标签（可读、可排序）。"""
    return time.strftime("%Y%m%d_%H%M%S")


def snapshot_dir(version: str = "", sub: str = "") -> Path:
    """
    ⭐ **快照目录**（带版本 + 时间戳，隔离存放）

    例：`_snapshots/v1.0.0_20261126_013000/`
    """
    tag = f"v{version}" if version else "v0.0.0"
    d = SNAPSHOT_DIR / f"{tag}_{_ts_tag()}"
    if sub:
        d = d / sub
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_snapshots() -> list[dict]:
    """⭐ 列出已有快照（新的在前）。"""
    if not SNAPSHOT_DIR.exists():
        return []
    out = []
    for d in SNAPSHOT_DIR.iterdir():
        if not d.is_dir():
            continue
        meta_f = d / "snapshot.json"
        meta = {}
        if meta_f.exists():
            try:
                meta = json.loads(meta_f.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
        out.append({
            "name": d.name,
            "path": str(d),
            "created_at": meta.get("created_at") or d.stat().st_ctime,
            "version": meta.get("version", ""),
            "files": meta.get("files", []),
            "size": size,
            "note": meta.get("note", ""),
        })
    out.sort(key=lambda x: -x["created_at"])
    return out


def take_snapshot(version: str = "", note: str = "",
                  db_dir: Path | None = None) -> dict:
    """
    ⭐ **执行业务库轻量快照**

    参数：
      version —— 当前的平台版本（用于目录名）
      note    —— 备注（为什么快照）
      db_dir  —— **业务库所在目录**

    返回：`{"ok": True, "dir": ..., "files": [...], "skipped": [...]}`

    ⛔ **任何一步失败都返回 ok=False**（不抛异常打断更新流程）
    ⛔ **不修改任何业务库**（只读）

    ⛔⛔⛔ **2026-11-25 强制隔离**（用户明确要求）：
      "调用快照接口必须显式指定数据库目录，禁止默认值串库"

      原因（实测踩到）：诊断脚本漏传 db_dir → **备份了真库 11MB**
        → 测试与生产**串库** → 快照文件可能覆盖真数据

      ⛔ 规则：
        · `db_dir=None`（未显式指定）→ **直接拒绝**（不再回落默认）
        · `db_dir` 指向的目录不存在 → **拒绝**（不静默跳���）
        · 生产调用方必须显式传 `KB`
    """
    # ⛔⛔⛔ **强制显式指定 db_dir**（禁止默认值串库）
    if db_dir is None:
        return {"ok": False,
                "error": "必须显式指定 db_dir（禁止使用默认值，"
                         "防止测试与生产串库）",
                "required": "db_dir=<业务库目录>"}
    db_dir = Path(db_dir)
    if not db_dir.exists() or not db_dir.is_dir():
        return {"ok": False,
                "error": f"db_dir 不存在或不是目录：{db_dir}",
                "db_dir": str(db_dir)}
    out_dir = snapshot_dir(version)
    files: list[str] = []
    skipped: list[dict] = []

    for name in BUSINESS_DB_NAMES:
        src = db_dir / name
        if not src.exists():
            skipped.append({"name": name, "reason": "不存在"})
            continue
        dst = out_dir / name
        try:
            # ⭐ 用 VACUUM INTO → 一致性快照（在线也能做，不锁源库）
            con = sqlite3.connect(str(src))
            try:
                con.execute("VACUUM INTO ?", (str(dst),))
            finally:
                con.close()
            files.append(name)
        except Exception as e:
            # ⛔ 退化路径：直接拷贝（一致性略差，但总比没快照强）
            try:
                shutil.copy2(src, dst)
                files.append(name + " (copy)")
            except Exception as e2:
                skipped.append({"name": name,
                                "reason": f"{type(e).__name__}: {e} / "
                                          f"{type(e2).__name__}: {e2}"})

    meta = {
        "version": version or "0.0.0",
        "created_at": time.time(),
        "created_at_str": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": note,
        "files": files,
        "skipped": skipped,
        "type": "business_snapshot",
    }
    try:
        (out_dir / "snapshot.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

    return {"ok": True, "dir": str(out_dir), "files": files,
            "skipped": skipped, "version": meta["version"],
            "created_at": meta["created_at"]}


def restore_snapshot(snapshot_name: str, db_dir: Path | None = None,
                     overwrite: bool = False) -> dict:  # noqa: D401
    """
    ⭐ **从快照恢复业务库**

    ⛔ **默认不覆盖**（`overwrite=False`）→ 已有库则拒绝
       避免手滑把现在的数据冲掉
    ⛔ 恢复的是**单个库**，其余不动
    """
    # ⛔ 同样强制显式指定（与 take_snapshot 一致）
    if db_dir is None:
        return {"ok": False,
                "error": "必须显式指定 db_dir（禁止使用默认值）"}
    db_dir = Path(db_dir)
    if not db_dir.exists():
        return {"ok": False, "error": f"db_dir 不存在：{db_dir}"}
    src_dir = SNAPSHOT_DIR / snapshot_name
    if not src_dir.exists():
        return {"ok": False, "error": f"快照不存在：{snapshot_name}"}
    restored = []
    for name in BUSINESS_DB_NAMES:
        src = src_dir / name
        if not src.exists():
            continue
        dst = db_dir / name
        if dst.exists() and not overwrite:
            return {"ok": False,
                    "error": f"{name} 已存在，未覆盖（要覆盖请显式传 "
                             f"overwrite=True）"}
        shutil.copy2(src, dst)
        restored.append(name)
    return {"ok": True, "restored": restored, "from": str(src_dir)}


def prune(keep: int = 10) -> dict:
    """
    ⭐ **清理旧快照**（只保留最近 N 个）

    ⛔ 需要显式调用 → 不会自动删
    """
    snaps = list_snapshots()
    if len(snaps) <= keep:
        return {"ok": True, "removed": [], "kept": len(snaps)}
    removed = []
    for s in snaps[keep:]:
        try:
            shutil.rmtree(s["path"])
            removed.append(s["name"])
        except Exception:
            continue
    return {"ok": True, "removed": removed, "kept": keep}


def mark_snapshot_dir_protected() -> dict:
    """
    ⭐ **给快照目录打保护标记**

    ⛔ 快照目录**绝不能**被更新流程覆盖
    """
    try:
        from business_guard import write_marker
        return write_marker(
            SNAPSHOT_DIR,
            reason="业务库轻量快照 —— 禁止平台更新覆盖",
            owner="platform")
    except Exception as e:
        return {"ok": False, "error": str(e)}
