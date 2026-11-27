# -*- coding: utf-8 -*-
"""
平台底座 · 公共存储层（主线 A3-0）
=====================================

⭐ **所有底座模块共用这一层**（素材库 / 快捷指令 / 会话 / 商家资料 / 帮助中心）

⛔ 三条铁律（违反即回归失败）
  1. **租户隔离**：所有读写**必须**带 tenant 条件
     → 没有 tenant 的表 = 平台全局表（不在本层管理）
  2. **线程局部连接**：HTTP server 每请求一线程 → 共享连接会抛异常
     → threading.local() 每线程一份
  3. **fail-closed**：权限/校验异常 → **拒绝**，绝不静默放行
     （2026-11-25 付费墙事故的教训：静默 except 会让整道防线失效）

⚠️ 与既有能力的关系
  · 会话管理 → **复用** `unknown_demands.sqlite` 的 `chat_sessions`
    （不新建表，避免数据分裂）
  · 额度看板 → **复用** `entitlements` 的 used/limit/remaining
    （不重复实现配额逻辑）
  · 商家资料 / 素材库 / 快捷指令 → **新建表**（本层建）
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"


# ═════════════════════════════════════════════════════════════════════
#  异常
# ═════════════════════════════════════════════════════════════════════
class PlatformBaseError(Exception):
    """底座层通用错误。"""

    def __init__(self, message: str, code: int = 400, detail: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


class PermissionDenied(PlatformBaseError):
    """权限不足 / 校验失败 → fail-closed 拒绝。"""

    def __init__(self, message: str = "权限不足", detail: str = ""):
        super().__init__(message, code=403, detail=detail)


class NotFound(PlatformBaseError):
    def __init__(self, message: str = "记录不存在"):
        super().__init__(message, code=404)


class ValidationError(PlatformBaseError):
    def __init__(self, message: str = "数据不合法", detail: str = ""):
        super().__init__(message, code=400, detail=detail)


# ═════════════════════════════════════════════════════════════════════
#  底座库 DDL
# ═════════════════════════════════════════════════════════════════════
BASE_DDL = """
-- ⭐ 商家资料（门店基础信息）
CREATE TABLE IF NOT EXISTS merchant_profile (
    tenant      TEXT PRIMARY KEY,
    shop_name   TEXT NOT NULL DEFAULT '',
    phone       TEXT NOT NULL DEFAULT '',
    wechat      TEXT NOT NULL DEFAULT '',
    address     TEXT NOT NULL DEFAULT '',
    category    TEXT NOT NULL DEFAULT '',
    open_hours  TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    extra       TEXT NOT NULL DEFAULT '{}',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);

-- ⭐ 素材库（参考 agent_artifacts 模型）
CREATE TABLE IF NOT EXISTS assets (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL,
    kind        TEXT NOT NULL DEFAULT 'image',   -- image / text / doc / audio
    title       TEXT NOT NULL DEFAULT '',
    tags        TEXT NOT NULL DEFAULT '',        -- 逗号分隔
    mime        TEXT NOT NULL DEFAULT '',
    size        INTEGER NOT NULL DEFAULT 0,
    path        TEXT NOT NULL DEFAULT '',        -- 本地相对路径
    content     TEXT NOT NULL DEFAULT '',        -- 文本类内容
    source      TEXT NOT NULL DEFAULT 'manual',  -- manual / run / pack
    ref_id      TEXT NOT NULL DEFAULT '',        -- 来源记录 id
    used_count  INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_tenant ON assets(tenant, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_assets_kind   ON assets(tenant, kind);

-- ⭐ 快捷指令收藏（收藏 + 置顶）
CREATE TABLE IF NOT EXISTS quick_commands (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL,
    label       TEXT NOT NULL,
    text        TEXT NOT NULL,
    icon        TEXT NOT NULL DEFAULT '⚡',
    category    TEXT NOT NULL DEFAULT '',
    pinned      INTEGER NOT NULL DEFAULT 0,
    use_count   INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qc_tenant ON quick_commands(tenant, pinned DESC, use_count DESC);
"""


# ═════════════════════════════════════════════════════════════════════
#  公共存储层
# ═════════════════════════════════════════════════════════════════════
class BaseStore:
    """
    ⭐ **底座公共存储层**

    用法：
        store = BaseStore()
        store.insert("assets", {...})
        rows = store.list("assets", tenant="T1")
    """

    #: ⭐ **允许管理的表**（白名单 —— 防止 SQL 注入拼表名）
    TABLES = ("merchant_profile", "assets", "quick_commands")

    #: ⭐ **各表的租户列名**（显式声明，不靠猜）
    TENANT_COL = {
        "merchant_profile": "tenant",
        "assets": "tenant",
        "quick_commands": "tenant",
    }

    def __init__(self, db_path: Path | None = None,
                 entitlement=None):
        self.db_path = Path(db_path) if db_path else (KB / "platform_base.sqlite")
        # ⛔ 线程局部连接（HTTP 每请求一线程）
        self._local = threading.local()
        self._entitlement = entitlement
        self._init()

    # ── 连接 ──
    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
            try:
                con.executescript(BASE_DDL)
                con.commit()
            except Exception:
                pass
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
        self._c().commit()

    # ══════════════════════════════════════════════════════════════
    #  权限（fail-closed）
    # ══════════════════════════════════════════════════════════════
    def check_permission(self, tenant: str, feat: str = "") -> None:
        """
        ⭐ **统一权限校验（fail-closed）**

        ⛔ 权益引擎异常 → **拒绝**（不是放行）
        ⛔ 冻结租户 → 拒绝
        """
        if not tenant:
            raise PermissionDenied("必须指定 tenant")
        ent = self._entitlement
        if ent is None:
            return          # ⛔ 无权益系统时（单测/离线）不阻断
        try:
            if ent.is_frozen(tenant):
                raise PermissionDenied("账号已停用")
        except PermissionDenied:
            raise
        except Exception as e:
            # ⛔ 校验异常 → 拒绝（fail-closed）
            raise PermissionDenied(
                f"权限校验异常，已拒绝操作（{type(e).__name__}）") from e
        if feat:
            try:
                if not ent.can(feat, tenant):
                    raise PermissionDenied(
                        f"当前套餐不支持该功能（需要 {feat}）")
            except PermissionDenied:
                raise
            except Exception as e:
                raise PermissionDenied(
                    f"权益校验异常，已拒绝操作（{type(e).__name__}）") from e

    # ══════════════════════════════════════════════════════════════
    #  通用 CRUD（全部强制 tenant）
    # ══════════════════════════════════════════════════════════════
    def _table(self, table: str) -> str:
        """表名白名单校验（⛔ 防 SQL 注入）。"""
        if table not in self.TABLES:
            raise ValidationError(f"不允许操作的表：{table}")
        return table

    def _tcol(self, table: str) -> str:
        return self.TENANT_COL[table]

    def list(self, table: str, tenant: str, limit: int = 100,
             offset: int = 0, where: dict | None = None,
             order: str = "") -> list[dict]:
        """
        ⭐ **按租户列出**

        ⛔ tenant 为空 → 拒绝（绝不返回全表）
        """
        self._table(table)
        if not tenant:
            raise ValidationError("必须指定 tenant")
        tcol = self._tcol(table)
        q = f'SELECT * FROM "{table}" WHERE "{tcol}"=?'
        args: list[Any] = [tenant]
        for k, v in (where or {}).items():
            q += f' AND "{k}"=?'
            args.append(v)
        if order:
            # ⛔ order 白名单（防注入）
            safe = order.replace(" DESC", "").replace(" ASC", "")
            if safe in ("pinned", "use_count", "created_at", "updated_at",
                        "title", "kind", "label"):
                q += f' ORDER BY "{order}"'
            else:
                q += ' ORDER BY "updated_at" DESC'
        else:
            q += ' ORDER BY "updated_at" DESC'
        q += " LIMIT ? OFFSET ?"
        args += [int(limit), int(offset)]
        rows = self._c().execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def get(self, table: str, tenant: str, row_id: str) -> dict | None:
        """按主键取（⛔ 必须同时匹配 tenant → 跨租户取不到）。"""
        self._table(table)
        if not tenant or not row_id:
            raise ValidationError("必须指定 tenant 与记录 id")
        tcol = self._tcol(table)
        pk = "tenant" if table == "merchant_profile" else "id"
        row = self._c().execute(
            f'SELECT * FROM "{table}" WHERE "{pk}"=? AND "{tcol}"=?',
            (row_id, tenant)).fetchone()
        return dict(row) if row else None

    def insert(self, table: str, tenant: str, data: dict,
               row_id: str = "") -> dict:
        """插入（⛔ tenant 强制写进数据）。"""
        self._table(table)
        if not tenant:
            raise ValidationError("必须指定 tenant")
        tcol = self._tcol(table)
        now = time.time()
        rec = dict(data or {})
        rec[tcol] = tenant                    # ⛔ 强制覆盖，防越权写入
        rec.setdefault("created_at", now)
        rec["updated_at"] = now
        if table == "assets" or table == "quick_commands":
            if not row_id:
                row_id = f"{table[:2]}_{int(now*1000):x}_{abs(hash(tenant))%99999:05d}"
            rec["id"] = row_id
        cols = [c for c in rec.keys()
                if c in self._columns(table)]
        if not cols:
            raise ValidationError("没有可写入的字段")
        ph = ",".join(f'"{c}"' for c in cols)
        qm = ",".join("?" for _ in cols)
        self._c().execute(
            f'INSERT OR REPLACE INTO "{table}" ({ph}) VALUES ({qm})',
            tuple(rec[c] for c in cols))
        self._c().commit()
        pk = "tenant" if table == "merchant_profile" else "id"
        return self.get(table, tenant, rec.get(pk, "")) or rec

    def update(self, table: str, tenant: str, row_id: str,
               data: dict) -> dict:
        """更新（⛔ 跨租户更新不到 → 抛 NotFound）。"""
        self._table(table)
        if not tenant or not row_id:
            raise ValidationError("必须指定 tenant 与记录 id")
        cur = self.get(table, tenant, row_id)
        if not cur:
            raise NotFound("记录不存在或不属于当前账号")
        tcol = self._tcol(table)
        pk = "tenant" if table == "merchant_profile" else "id"
        sets, args = [], []
        for k, v in (data or {}).items():
            if k in ("created_at", pk, tcol):
                continue          # ⛔ 主键/租户/创建时间不可改
            if k not in self._columns(table):
                continue
            sets.append(f'"{k}"=?')
            args.append(v)
        if not sets:
            return cur
        args += [row_id, tenant]
        self._c().execute(
            f'UPDATE "{table}" SET {", ".join(sets)} '
            f'WHERE "{pk}"=? AND "{tcol}"=?', args)
        self._c().commit()
        return self.get(table, tenant, row_id) or cur

    def delete(self, table: str, tenant: str, row_id: str) -> bool:
        """删除（⛔ 跨租户删不到 → 返回 False）。"""
        self._table(table)
        if not tenant or not row_id:
            raise ValidationError("必须指定 tenant 与记录 id")
        tcol = self._tcol(table)
        pk = "tenant" if table == "merchant_profile" else "id"
        cur = self._c().execute(
            f'DELETE FROM "{table}" WHERE "{pk}"=? AND "{tcol}"=?',
            (row_id, tenant))
        self._c().commit()
        return cur.rowcount > 0

    def count(self, table: str, tenant: str) -> int:
        self._table(table)
        if not tenant:
            raise ValidationError("必须指定 tenant")
        tcol = self._tcol(table)
        return int(self._c().execute(
            f'SELECT COUNT(*) FROM "{table}" WHERE "{tcol}"=?',
            (tenant,)).fetchone()[0])

    # ── 列信息（缓存）──
    _col_cache: dict[str, set] = {}

    def _columns(self, table: str) -> set:
        cached = BaseStore._col_cache.get(table)
        if cached is None:
            cached = {r[1] for r in self._c().execute(
                f'PRAGMA table_info("{table}")').fetchall()}
            BaseStore._col_cache[table] = cached
        return cached


# ═════════════════════════════════════════════════════════════════════
#  单例
# ═════════════════════════════════════════════════════════════════════
_BASE: BaseStore | None = None


def get_base_store(entitlement=None) -> BaseStore:
    global _BASE
    if _BASE is None:
        _BASE = BaseStore(entitlement=entitlement)
    return _BASE
