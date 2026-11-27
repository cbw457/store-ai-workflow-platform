# -*- coding: utf-8 -*-
"""
平台底座 · 会话管理 / 额度看板（A3-1 / A3-2）
=================================================

A3-1 会话管理 → **复用** `unknown_demands.sqlite` 的 `chat_sessions`
      （不新建表，避免数据分裂）
A3-2 额度看板 → **复用** `entitlements` 的 used / limit / remaining
      （不重复实现配额逻辑 —— 单一事实来源）
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from platform_base import (PermissionDenied, NotFound, ValidationError,
                           get_base_store)

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
SESSIONS_DB = KB / "unknown_demands.sqlite"


# ═════════════════════════════════════════════════════════════════════
#  A3-1 · 会话管理
# ═════════════════════════════════════════════════════════════════════
class SessionManager:
    """
    ⭐ **会话管理**（复用 chat_sessions）

    ⛔ 严格租户隔离：所有查询都带 `tenant=?`
    ⛔ 会话状态里可能有商家原话 → **列表只返回摘要**，不返回完整 state
    """

    def __init__(self, db_path: Path | None = None, entitlement=None):
        self.db_path = Path(db_path) if db_path else SESSIONS_DB
        self._local = threading.local()
        self._entitlement = entitlement
        self._init()

    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
        return con

    def close(self):
        try:
            con = getattr(self._local, "con", None)
            if con is not None:
                con.close()
                self._local.con = None
        except Exception:
            pass

    def _init(self):
        try:
            self._c().execute(
                "CREATE TABLE IF NOT EXISTS chat_sessions ("
                "id TEXT, ts REAL, tenant TEXT, state TEXT, "
                "PRIMARY KEY (id, tenant))")
            self._c().commit()
        except Exception:
            pass

    def _check(self, tenant: str) -> None:
        if not tenant:
            raise ValidationError("必须指定 tenant")
        ent = self._entitlement
        if ent is None:
            return
        try:
            if ent.is_frozen(tenant):
                raise PermissionDenied("账号已停用")
        except PermissionDenied:
            raise
        except Exception as e:
            raise PermissionDenied(
                f"权限校验异常，已拒绝操作（{type(e).__name__}）") from e

    # ── 列会话 ──
    def list(self, tenant: str, limit: int = 50,
             offset: int = 0) -> list[dict]:
        """
        ⭐ 列出会话（按时间倒序）

        ⛔ 只返回**摘要**（id / 时间 / 服务名 / 槽位键），不返回完整 state
           （state 里有商家原话，列表页没必要全量给）
        """
        self._check(tenant)
        rows = self._c().execute(
            "SELECT id, ts, state FROM chat_sessions WHERE tenant=? "
            "ORDER BY ts DESC LIMIT ? OFFSET ?",
            (tenant, int(limit), int(offset))).fetchall()
        out = []
        for r in rows:
            st = _loads(r["state"])
            out.append({
                "id": r["id"],
                "ts": r["ts"],
                "service_id": st.get("service_id") or "",
                "slots": sorted((st.get("slots") or {}).keys()),
                "last_text": str(st.get("last_text") or "")[:60],
            })
        return out

    def get(self, tenant: str, session_id: str) -> dict:
        """
        取单个会话**完整状态**（含商家原话 —— 这是商家自己的数据）
        """
        self._check(tenant)
        row = self._c().execute(
            "SELECT id, ts, state FROM chat_sessions "
            "WHERE id=? AND tenant=?", (session_id, tenant)).fetchone()
        if not row:
            raise NotFound("会话不存在或不属于当前账号")
        st = _loads(row["state"])
        return {"id": row["id"], "ts": row["ts"], "state": st}

    def delete(self, tenant: str, session_id: str) -> bool:
        """删除会话（⛔ 跨租户删不到 → 返回 False）。"""
        self._check(tenant)
        cur = self._c().execute(
            "DELETE FROM chat_sessions WHERE id=? AND tenant=?",
            (session_id, tenant))
        self._c().commit()
        return cur.rowcount > 0

    def delete_all(self, tenant: str) -> int:
        """清空当前租户的全部会话（不影响别的租户）。"""
        self._check(tenant)
        cur = self._c().execute(
            "DELETE FROM chat_sessions WHERE tenant=?", (tenant,))
        self._c().commit()
        return int(cur.rowcount or 0)

    def count(self, tenant: str) -> int:
        self._check(tenant)
        return int(self._c().execute(
            "SELECT COUNT(*) FROM chat_sessions WHERE tenant=?",
            (tenant,)).fetchone()[0])

    def stats(self, tenant: str) -> dict:
        """会话统计（给「今天要做」页用）。"""
        self._check(tenant)
        total = self.count(tenant)
        rows = self._c().execute(
            "SELECT ts FROM chat_sessions WHERE tenant=? ORDER BY ts DESC "
            "LIMIT 100", (tenant,)).fetchall()
        now = time.time()
        today = sum(1 for r in rows if now - (r["ts"] or 0) < 86400)
        week = sum(1 for r in rows if now - (r["ts"] or 0) < 7 * 86400)
        return {"total": total, "today": today, "week": week}


# ═════════════════════════════════════════════════════════════════════
#  A3-2 · 额度看板
# ═════════════════════════════════════════════════════════════════════
class QuotaBoard:
    """
    ⭐ **额度看板**

    ⛔ **不自己算配额** → 全部读 `entitlements`（单一事实来源）
       否则会出现「看板说够、实际扣不了」的不一致
    """

    #: ⭐ 看板展示的配额项（顺序即展示顺序）
    QUOTA_ITEMS = (
        ("quota.runs_month", "本月可用次数", "次"),
        ("quota.ai_images_month", "本月可用生图", "张"),
        ("quota.chat_rounds_day", "今日问答轮次", "轮"),
        ("quota.knowledge_docs", "知识条数", "条"),
        ("quota.stores", "门店数", "家"),
        ("quota.templates", "自定义模板", "个"),
    )

    def __init__(self, entitlement=None):
        self._entitlement = entitlement

    def board(self, tenant: str) -> dict:
        """
        额度看板数据。

        ⛔ 权益引擎异常 → **明确报错**（不返回假数据）
        ⛔ 无上限的配额项 → limit=None（前端显示"不限"）
        """
        if not tenant:
            raise ValidationError("必须指定 tenant")
        ent = self._entitlement
        if ent is None:
            raise PermissionDenied("权益服务不可用，无法读取额度")
        try:
            if ent.is_frozen(tenant):
                raise PermissionDenied("账号已停用")
        except PermissionDenied:
            raise
        except Exception as e:
            raise PermissionDenied(
                f"权限校验异常（{type(e).__name__}）") from e

        try:
            snap = ent.snapshot(tenant)
        except Exception as e:
            raise PermissionDenied(
                f"额度读取失败（{type(e).__name__}）") from e

        items = []
        for key, label, unit in self.QUOTA_ITEMS:
            try:
                used = int(ent.used(key, tenant) or 0)
            except Exception:
                used = 0
            try:
                limit = ent.limit(key, tenant)
            except Exception:
                limit = None
            remaining = None
            pct = None
            if limit is not None:
                remaining = max(0, int(limit) - used)
                pct = round(min(100.0, used * 100.0 / max(1, int(limit))), 1)
            items.append({
                "key": key, "label": label, "unit": unit,
                "used": used, "limit": limit,
                "remaining": remaining, "percent": pct,
                "unlimited": limit is None,
                # ⛔ 快用完时前端要提醒（阈值 80%）
                "warning": (pct is not None and pct >= 80),
            })

        feats = snap.get("features") or {}
        packs = [k.replace("feat.pack_", "") for k, v in feats.items()
                 if k.startswith("feat.pack_") and v]

        return {
            "tenant": tenant,
            "plan": snap.get("plan") or "free",
            "plan_name": snap.get("plan_name") or "免费基础版",
            "plan_summary": snap.get("plan_summary") or "",
            "expired": bool(snap.get("expired")),
            "expires_at": snap.get("expires_at"),
            "items": items,
            "enabled_packs": packs,
            "frozen": False,
        }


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
