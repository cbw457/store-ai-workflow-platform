# -*- coding: utf-8 -*-
"""
平台底座 · 商家资料 / 素材库 / 快捷指令（A3-3 / A3-4 / A3-5）
==============================================================

⛔ 全部走 `platform_base.BaseStore`（统一租户隔离 + 线程局部连接 + fail-closed）
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from platform_base import (BaseStore, PermissionDenied, NotFound,
                           ValidationError, get_base_store)

#: ⭐ **商家资料字段**（固定字段，不接受任意扩展）
PROFILE_FIELDS = ("shop_name", "phone", "wechat", "address",
                  "category", "open_hours", "note")

#: ⭐ **素材类型**
ASSET_KINDS = ("image", "text", "doc", "audio")

#: ⭐ **快捷指令字段长度上限**
MAX_LABEL = 30
MAX_TEXT = 500


# ═════════════════════════════════════════════════════════════════════
#  A3-3 · 商家资料
# ═════════════════════════════════════════════════════════════════════
class MerchantProfile:
    """门店基础资料（一个租户一条）。"""

    def __init__(self, store: BaseStore | None = None,
                 entitlement=None):
        self.store = store or get_base_store(entitlement=entitlement)

    def get(self, tenant: str) -> dict:
        """
        取资料。**没填过也返回结构完整的空模板**（前端不用判空）
        """
        self.store.check_permission(tenant)
        row = self.store.get("merchant_profile", tenant, tenant)
        if not row:
            now = time.time()
            return {"tenant": tenant, **{f: "" for f in PROFILE_FIELDS},
                    "extra": {}, "created_at": 0, "updated_at": 0,
                    "exists": False}
        row["extra"] = _loads(row.get("extra"))
        row["exists"] = True
        return row

    def save(self, tenant: str, data: dict) -> dict:
        """
        ⭐ 保存资料（覆盖式）。

        ⛔ 只接受**固定字段**（不在 PROFILE_FIELDS 里的忽略）
        ⛔ tenant 强制
        """
        self.store.check_permission(tenant)
        payload: dict = {}
        for f in PROFILE_FIELDS:
            v = (data or {}).get(f, "")
            payload[f] = str(v)[:500] if v is not None else ""
        payload["extra"] = json.dumps(
            _loads((data or {}).get("extra")), ensure_ascii=False)
        out = self.store.insert("merchant_profile", tenant, payload,
                                row_id=tenant)
        out["extra"] = _loads(out.get("extra"))
        out["exists"] = True
        return out

    def clear(self, tenant: str) -> bool:
        """清空资料（保留行，只清内容）。"""
        self.store.check_permission(tenant)
        return self.store.delete("merchant_profile", tenant, tenant)


# ═════════════════════════════════════════════════════════════════════
#  A3-4 · 素材库
# ═════════════════════════════════════════════════════════════════════
class AssetLibrary:
    """素材库（图片/文本/文档/音频）。"""

    def __init__(self, store: BaseStore | None = None,
                 entitlement=None):
        self.store = store or get_base_store(entitlement=entitlement)

    def list(self, tenant: str, kind: str = "", limit: int = 100,
             offset: int = 0, tag: str = "") -> list[dict]:
        self.store.check_permission(tenant)
        where = {}
        if kind:
            where["kind"] = kind
        rows = self.store.list("assets", tenant, limit=limit, offset=offset,
                               where=where, order="updated_at DESC")
        out = []
        for r in rows:
            r["tags"] = [t for t in (r.get("tags") or "").split(",") if t]
            out.append(r)
        if tag:
            out = [r for r in out if tag in r["tags"]]
        return out

    def add(self, tenant: str, data: dict) -> dict:
        """
        新增素材。

        ⛔ kind 必须是白名单
        ⛔ 只落**元数据 + 文本内容**，不存二进制
           （二进制走文件系统，避免 DB 膨胀）
        """
        self.store.check_permission(tenant)
        kind = str((data or {}).get("kind") or "image")
        if kind not in ASSET_KINDS:
            raise ValidationError(
                f"素材类型只能是：{'、'.join(ASSET_KINDS)}")
        payload = {
            "kind": kind,
            "title": str((data or {}).get("title") or "")[:120],
            "tags": _norm_tags((data or {}).get("tags")),
            "mime": str((data or {}).get("mime") or "")[:100],
            "size": int((data or {}).get("size") or 0),
            "path": str((data or {}).get("path") or "")[:500],
            "content": str((data or {}).get("content") or "")[:20000],
            "source": str((data or {}).get("source") or "manual")[:30],
            "ref_id": str((data or {}).get("ref_id") or "")[:120],
            "used_count": int((data or {}).get("used_count") or 0),
        }
        out = self.store.insert("assets", tenant, payload)
        out["tags"] = [t for t in (out.get("tags") or "").split(",") if t]
        return out

    def update(self, tenant: str, asset_id: str, data: dict) -> dict:
        self.store.check_permission(tenant)
        payload = {}
        for k in ("title", "tags", "content", "path"):
            if k in (data or {}):
                v = data[k]
                payload[k] = (_norm_tags(v) if k == "tags"
                              else str(v or "")[:20000])
        return self.store.update("assets", tenant, asset_id, payload)

    def delete(self, tenant: str, asset_id: str) -> bool:
        self.store.check_permission(tenant)
        return self.store.delete("assets", tenant, asset_id)

    def bump_used(self, tenant: str, asset_id: str) -> dict:
        """使用次数 +1（素材被复用时统计）。"""
        self.store.check_permission(tenant)
        row = self.store.get("assets", tenant, asset_id)
        if not row:
            raise NotFound("素材不存在或不属于当前账号")
        return self.store.update("assets", tenant, asset_id,
                                 {"used_count": int(row.get("used_count") or 0) + 1})

    def stats(self, tenant: str) -> dict:
        self.store.check_permission(tenant)
        rows = self.list(tenant, limit=1000)
        by_kind: dict[str, int] = {}
        for r in rows:
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
        return {"total": len(rows), "by_kind": by_kind,
                "total_size": sum(int(r.get("size") or 0) for r in rows)}


# ═════════════════════════════════════════════════════════════════════
#  A3-5 · 快捷指令收藏
# ═════════════════════════════════════════════════════════════════════
class QuickCommands:
    """快捷指令收藏（可置顶）。"""

    def __init__(self, store: BaseStore | None = None,
                 entitlement=None):
        self.store = store or get_base_store(entitlement=entitlement)

    def list(self, tenant: str, limit: int = 100) -> list[dict]:
        """⭐ 置顶优先，其次按使用次数。"""
        self.store.check_permission(tenant)
        rows = self.store.list("quick_commands", tenant, limit=limit,
                               order="pinned DESC, use_count DESC, updated_at DESC")
        return rows

    def add(self, tenant: str, data: dict) -> dict:
        """
        新增快捷指令。

        ⛔ label / text 必填 + 长度上限
        ⛔ 同一租户 label 重复 → 覆盖（不产生重复项）
        """
        self.store.check_permission(tenant)
        label = str((data or {}).get("label") or "").strip()
        text = str((data or {}).get("text") or "").strip()
        if not label:
            raise ValidationError("快捷指令要有名字")
        if not text:
            raise ValidationError("快捷指令要有内容")
        if len(label) > MAX_LABEL:
            raise ValidationError(f"名字不能超过 {MAX_LABEL} 字")
        if len(text) > MAX_TEXT:
            raise ValidationError(f"内容不能超过 {MAX_TEXT} 字")

        # ⛔ 同名覆盖
        for r in self.list(tenant, limit=500):
            if r.get("label") == label:
                return self.store.update("quick_commands", tenant,
                                         r["id"], {"text": text,
                                                   "icon": str(
                                                       (data or {}).get("icon")
                                                       or r.get("icon")
                                                       or "⚡")[:8],
                                                   "category": str(
                                                       (data or {}).get("category")
                                                       or r.get("category")
                                                       or "")[:30]})
        payload = {
            "label": label,
            "text": text,
            "icon": str((data or {}).get("icon") or "⚡")[:8],
            "category": str((data or {}).get("category") or "")[:30],
            "pinned": 1 if (data or {}).get("pinned") else 0,
            "use_count": 0,
        }
        return self.store.insert("quick_commands", tenant, payload)

    def update(self, tenant: str, cmd_id: str, data: dict) -> dict:
        self.store.check_permission(tenant)
        payload = {}
        if "label" in (data or {}):
            v = str(data["label"]).strip()
            if not v:
                raise ValidationError("名字不能为空")
            if len(v) > MAX_LABEL:
                raise ValidationError(f"名字不能超过 {MAX_LABEL} 字")
            payload["label"] = v
        if "text" in (data or {}):
            v = str(data["text"]).strip()
            if not v:
                raise ValidationError("内容不能为空")
            if len(v) > MAX_TEXT:
                raise ValidationError(f"内容不能超过 {MAX_TEXT} 字")
            payload["text"] = v
        for k, lim in (("icon", 8), ("category", 30)):
            if k in (data or {}):
                payload[k] = str(data[k] or "")[:lim]
        if "pinned" in (data or {}):
            payload["pinned"] = 1 if data["pinned"] else 0
        return self.store.update("quick_commands", tenant, cmd_id, payload)

    def pin(self, tenant: str, cmd_id: str, pinned: bool = True) -> dict:
        """⭐ 置顶 / 取消置顶。"""
        return self.update(tenant, cmd_id, {"pinned": bool(pinned)})

    def delete(self, tenant: str, cmd_id: str) -> bool:
        self.store.check_permission(tenant)
        return self.store.delete("quick_commands", tenant, cmd_id)

    def bump_used(self, tenant: str, cmd_id: str) -> dict:
        """使用次数 +1（点了快捷指令后统计 → 常用指令自动靠前）。"""
        self.store.check_permission(tenant)
        row = self.store.get("quick_commands", tenant, cmd_id)
        if not row:
            raise NotFound("快捷指令不存在或不属于当前账号")
        return self.store.update("quick_commands", tenant, cmd_id,
                                 {"use_count": int(row.get("use_count") or 0) + 1})


# ═════════════════════════════════════════════════════════════════════
#  工具
# ═════════════════════════════════════════════════════════════════════
def _loads(v) -> dict:
    if not v:
        return {}
    if isinstance(v, dict):
        return v
    try:
        d = json.loads(v)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _norm_tags(v) -> str:
    """标签统一成逗号分隔字符串（去重、限长）。"""
    if v is None:
        return ""
    if isinstance(v, str):
        items = [t.strip() for t in v.replace("，", ",").split(",")]
    elif isinstance(v, (list, tuple)):
        items = [str(t).strip() for t in v]
    else:
        items = [str(v).strip()]
    out, seen = [], set()
    for t in items:
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t[:20])
        if len(out) >= 10:
            break
    return ",".join(out)
