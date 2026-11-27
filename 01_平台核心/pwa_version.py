# -*- coding: utf-8 -*-
"""
PWA 版本清单接口
====================

⭐ 对应《需求基线》PWA 版本更新逻辑

  · `/api/platform/version` → 对齐**后端版本单元**
  · 返回**资源 hash** → 前端静默比对 → 发现新版本就后台预缓存
  · ⛔ **更新前必须触发业务快照 + 业务目录保护校验**（PC/移动端规则一致）

⛔ **架构边界**
  · 本模块只提供**版本信息**，不提供任何离线业务能力
  · 离线缓存只存 UI 静态资源；业务操作必须后端在线
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "06_中控面板"

#: ⭐ **参与 hash 的 UI 资源**（只算前端静态资源，不含业务数据）
HASH_FILES = (
    "index.html",
    "app.css",
    "app.js",
    "themes.css",
    "pwa.js",
    "pwa.css",
    "identity.js",          # ⭐ 设备身份引导（双端互通）
    "auth.js",              # ⭐ 统一登录（PC/移动 PWA 共用鉴权）
    "auth.css",             # ⭐ 统一登录样式
    "manifest.webmanifest",
    "sw.js",
)


def _file_hash(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    except Exception:
        return ""


def resource_hashes() -> dict[str, str]:
    """⭐ 各 UI 资源的 hash（路径 → hash）。"""
    out = {}
    for name in HASH_FILES:
        p = WEB_DIR / name
        if p.exists():
            out[f"/static/{name}"] = _file_hash(p)
    return out


def current_hash() -> str:
    """
    ⭐ **整体版本 hash**（所有资源 hash 的汇总）

    → 前端拿它和本地存的比 → 不同就说明"平台更新了"
    """
    hs = resource_hashes()
    if not hs:
        return ""
    blob = json.dumps(hs, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def build_id() -> str:
    """
    ⭐ **构建标识**

    → 取所有资源里**最新的修改时间** → 便于运营侧看"这版是什么时候的"
    """
    ts = 0.0
    for name in HASH_FILES:
        p = WEB_DIR / name
        try:
            ts = max(ts, p.stat().st_mtime)
        except Exception:
            continue
    return time.strftime("%Y%m%d-%H%M", time.localtime(ts)) if ts else ""


def platform_version() -> dict:
    """
    ⭐ **PWA 版本清单**（前端拿它做静默比对）

    返回：
      build        —— 构建标识
      current_hash —— 整体版本 hash
      files        —— 各资源 hash
      units        —— **对齐后端版本单元**（平台核心 / 行业包 / 模板池 / 帮助中心）
      server_time  —— 服务器时间
    """
    units = []
    try:
        from version_sync import get_version_sync
        vs = get_version_sync()
        for u in vs.units():
            units.append({
                "key": u.key,
                "title": u.title,
                "kind": u.kind,
                "version": u.version,
                "display_name": u.display_name,
            })
    except Exception:
        # ⛔ 版本单元读不到**不阻断**（PWA 仍可用）
        units = []

    return {
        "ok": True,
        "build": build_id(),
        "current_hash": current_hash(),
        "files": resource_hashes(),
        "units": units,
        "unit_count": len(units),
        "server_time": time.time(),
        # ⭐ 架构边界（前端可展示，避免误解）
        "offline_business": False,
        "note": "PWA 仅前端形态；业务操作需后端在线",
    }


def prepare_update() -> dict:
    """
    ⭐ **更新前置检查**（PC 与移动端**规则一致**）

    流程：
      ① ⭐ **触发业务库轻量快照**（更新前保护商家数据）
      ② ⭐ **业务目录保护校验**（命中保护目录 → 阻断更新）
      ③ 通过 → 允许前端刷新缓存

    ⛔ 快照失败 / 保护校验失败 → **拒绝**（fail-closed）
    """
    out = {"ok": False, "snapshot": {}, "guard": {}}

    # ① 业务库快照（更新前保护）
    try:
        from business_snapshot import (take_snapshot, KB as _KB,
                                      mark_snapshot_dir_protected)
        mark_snapshot_dir_protected()
        snap = take_snapshot(version=build_id(),
                             note="PWA 版本更新前自动快照",
                             db_dir=_KB)
        out["snapshot"] = snap
        if not snap.get("ok"):
            return {**out,
                    "error": "业务快照失败，已拒绝更新（fail-closed）"}
    except Exception as e:
        return {**out,
                "error": f"业务快照异常，已拒绝更新（fail-closed）：{e}"}

    # ② 业务目录保护校验
    #    ⛔⛔⛔ **只检查本次更新实际会写入的路径**（2026-11-26 实测踩到）
    #      原来扫的是整个 ROOT → ROOT **包含**受保护的快照目录
    #      → 反向相对路径判定命中 → 永远报 violations
    #      → 更新被永久拒绝（自己挡自己）
    #    ✅ 正确：PWA 更新只写**前端静态资源** → 只检查那些路径
    try:
        from business_guard import scan_protected, scan_violations
        prot = scan_protected(ROOT)
        viol = []
        for _name in HASH_FILES:
            _v = scan_violations(WEB_DIR / _name, prot)
            if _v:
                viol.extend(_v)
        viol = sorted(set(viol))
        out["guard"] = {"protected_count": len(prot),
                        "violations": viol,
                        "checked": list(HASH_FILES)}
        if viol:
            return {**out,
                    "error": f"命中业务保护目录，已拒绝更新：{viol[:5]}"}
    except Exception as e:
        return {**out,
                "error": f"业务保护校验异常，已拒绝更新（fail-closed）：{e}"}

    out["ok"] = True
    out["message"] = "更新前置检查通过（快照已完成 + 业务目录未被占用）"
    return out
