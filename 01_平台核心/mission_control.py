# -*- coding: utf-8 -*-
"""
超级中控后台 · 数据聚合层
=============================

⭐ 对应《超级中控后台》需求文档

⛔⛔⛔ **三条不可越过的边界**
  ① **独立部署** —— 私有化客户**不带这个后台**
     → 独立端口 + 独立数据库 + 独立授权
  ② **平台方授权** —— 所有接口都要平台方凭证
     → 无凭证 → **一律拒绝**（fail-closed）
  ③ **所有查看留痕** —— 查了哪家租户、导出了什么，都进审计

⛔ **数据隔离**：即使在后台，查看单租户数据也走**脱敏规范**
   （复用商家端的 `_mask_tenant` 代号机制）

⛔ **指标计算不影响商家主平台**：本层**只读**主库，
   聚合在**独立缓存**里算，不写主库、不加锁主库
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
MC_DB = KB / "mission_control.sqlite"

#: ⭐ **中控后台默认端口**（与商家端 8945 分开）
MC_PORT = int(os.environ.get("MC_PORT", "8950"))

#: ⭐ **平台方授权密钥**
#:   优先环境变量 `MC_PLATFORM_KEY`
#:   → 没有则读 settings.json
#:   → 都没有则**启动时随机生成并落盘**（首次启动打印给平台方）
_MC_KEY: str | None = None


DDL = """
-- 后台自身操作审计（谁看了什么）
CREATE TABLE IF NOT EXISTS mc_audit (
    id         TEXT PRIMARY KEY,
    ts         REAL NOT NULL,
    actor      TEXT NOT NULL DEFAULT 'platform',
    action     TEXT NOT NULL,          -- list / view / export / issue / mark
    target     TEXT NOT NULL DEFAULT '',   -- tenant / pack / demand
    detail     TEXT NOT NULL DEFAULT '',
    ip         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_mca_ts ON mc_audit(ts DESC);
CREATE INDEX IF NOT EXISTS idx_mca_target ON mc_audit(target, ts DESC);

-- 租户标记（正常 / 冻结 / 重点观测）
CREATE TABLE IF NOT EXISTS mc_tenant_flags (
    tenant     TEXT PRIMARY KEY,
    flag       TEXT NOT NULL DEFAULT 'normal',   -- normal / frozen / watch
    tags       TEXT NOT NULL DEFAULT '',
    note       TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

-- 需求池运营标记（待评估 / 开发中 / 已上线 / 暂搁置）
CREATE TABLE IF NOT EXISTS mc_demand_meta (
    demand_id  TEXT PRIMARY KEY,
    status     TEXT NOT NULL DEFAULT 'pending',
    category   TEXT NOT NULL DEFAULT '',
    want_tool  TEXT NOT NULL DEFAULT '',
    note       TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);

-- 付费墙拦截日志（用于优化提示文案）
CREATE TABLE IF NOT EXISTS mc_paywall_log (
    id         TEXT PRIMARY KEY,
    ts         REAL NOT NULL,
    tenant     TEXT NOT NULL,
    feature    TEXT NOT NULL DEFAULT '',
    source     TEXT NOT NULL DEFAULT '',
    detail     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_mpl_ts ON mc_paywall_log(ts DESC);

-- 交付分发登记（下载链接 / 离线介质）
CREATE TABLE IF NOT EXISTS mc_delivery_log (
    id         TEXT PRIMARY KEY,
    ts         REAL NOT NULL,
    channel    TEXT NOT NULL,          -- link / media
    target     TEXT NOT NULL DEFAULT '',
    package    TEXT NOT NULL DEFAULT '',
    note       TEXT NOT NULL DEFAULT '',
    operator   TEXT NOT NULL DEFAULT 'platform'
);
CREATE INDEX IF NOT EXISTS idx_mdl_ts ON mc_delivery_log(ts DESC);

-- 指标缓存（异步聚合，不查主库）
CREATE TABLE IF NOT EXISTS mc_metrics_cache (
    key        TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    built_at   REAL NOT NULL
);
"""


@dataclass
class MCAudit:
    actor: str = "platform"
    action: str = ""
    target: str = ""
    detail: str = ""
    ip: str = ""

    def to_dict(self) -> dict:
        return {"actor": self.actor, "action": self.action,
                "target": self.target, "detail": self.detail,
                "ip": self.ip}


class MissionControl:
    """
    ⭐ **超级中控后台 · 数据聚合层**
    """

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else MC_DB
        self._local = threading.local()
        self._init()

    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
            try:
                con.executescript(DDL)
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
    #  平台方授权
    # ══════════════════════════════════════════════════════════════
    def platform_key(self) -> str:
        """
        ⭐ **平台方授权密钥**

        ⛔ 优先级：环境变量 → settings.json → **已落盘文件** → 随机生成并落盘

        ⭐⭐⭐ **2026-11-27 修 bug**：原来优先级链**漏了「读已落盘文件」这一环**
           → 逻辑是「文件不存在才写」
           → 但文件**存在**时根本不读它 → 每次进程重启都生成**新 key**
           → 平台方上次拿到的 key 失效 → 登录不进去
           → 修法：把「已落盘文件」补进优先级链

           ⛔ 交付契约不受影响：`mission_control.key` **绝不打进交付包**
              （见 `打包.py`）→ 交付实例本来就是每份新 key
           ⛔ 环境变量 `MC_PLATFORM_KEY` 优先级最高 → 不受影响
        """
        global _MC_KEY
        if _MC_KEY:
            return _MC_KEY
        k = os.environ.get("MC_PLATFORM_KEY") or ""
        if not k:
            try:
                f = KB / "settings.json"
                if f.exists():
                    d = json.loads(f.read_text(encoding="utf-8"))
                    k = str((d.get("mission_control") or {}).get("platform_key")
                            or "")
            except Exception:
                k = ""
        if not k:
            # ⭐⭐⭐ **读已落盘文件**（2026-11-27 补）
            #   → 重启后 key 保持不变（平台方不用重新拿）
            try:
                f = KB / "mission_control.key"
                if f.exists():
                    k = f.read_text(encoding="utf-8").strip()
            except Exception:
                k = ""
        if not k:
            k = secrets.token_hex(24)
            try:
                f = KB / "mission_control.key"
                if not f.exists():
                    f.write_text(k, encoding="utf-8")
                    try:
                        f.chmod(0o600)
                    except Exception:
                        pass
            except Exception:
                pass
        _MC_KEY = k
        return k

    def check_auth(self, key: str) -> bool:
        """
        ⭐ **平台方授权校验**

        ⛔ **常量时间比较**（防时序攻击）
        ⛔ 无凭证 → **一律拒绝**（fail-closed）
        """
        if not key:
            return False
        return hmac.compare_digest(str(key), self.platform_key())

    # ══════════════════════════════════════════════════════════════
    #  审计（所有查看/导出/特权操作都记）
    # ══════════════════════════════════════════════════════════════
    def audit(self, action: str, target: str = "", detail: str = "",
              actor: str = "platform", ip: str = "") -> dict:
        rec = MCAudit(actor=actor, action=action, target=str(target)[:120],
                      detail=str(detail)[:800], ip=ip[:60])
        self._c().execute(
            "INSERT INTO mc_audit "
            "(id,ts,actor,action,target,detail,ip) VALUES(?,?,?,?,?,?,?)",
            (f"mca_{int(time.time()*1000):x}_{secrets.token_hex(3)}",
             time.time(), rec.actor, rec.action, rec.target, rec.detail,
             rec.ip))
        self._c().commit()
        return rec.to_dict()

    def audit_log(self, limit: int = 100, target: str = "") -> list[dict]:
        q = "SELECT * FROM mc_audit"
        args: list = []
        if target:
            q += " WHERE target=?"
            args.append(target)
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(int(limit))
        return [dict(r) for r in self._c().execute(q, args).fetchall()]

    # ══════════════════════════════════════════════════════════════
    #  租户标记
    # ══════════════════════════════════════════════════════════════
    def set_tenant_flag(self, tenant: str, flag: str = "normal",
                        tags: str = "", note: str = "") -> dict:
        """
        ⭐ **标记租户**（正常 / 冻结 / 重点观测）

        ⛔ flag 白名单
        """
        if flag not in ("normal", "frozen", "watch"):
            return {"ok": False,
                    "error": "标记只能是 normal / frozen / watch"}
        self._c().execute(
            "INSERT INTO mc_tenant_flags (tenant,flag,tags,note,updated_at) "
            "VALUES(?,?,?,?,?) ON CONFLICT(tenant) DO UPDATE SET "
            "flag=excluded.flag, tags=excluded.tags, note=excluded.note, "
            "updated_at=excluded.updated_at",
            (tenant, flag, str(tags)[:200], str(note)[:800], time.time()))
        self._c().commit()
        # ⛔ 标记为冻结 → 真的冻结（权益层 fail-closed）
        if flag == "frozen":
            try:
                from entitlements import get_entitlement
                get_entitlement().freeze(tenant, reason="中控后台标记冻结")
            except Exception:
                pass
        return {"ok": True, "tenant": tenant, "flag": flag}

    def tenant_flags(self) -> dict[str, dict]:
        return {r["tenant"]: {"flag": r["flag"], "tags": r["tags"],
                              "note": r["note"]}
                for r in self._c().execute(
                    "SELECT * FROM mc_tenant_flags").fetchall()}

    # ══════════════════════════════════════════════════════════════
    #  需求池运营标记
    # ══════════════════════════════════════════════════════════════
    def set_demand_status(self, demand_id: str, status: str = "pending",
                          category: str = "", want_tool: str = "",
                          note: str = "") -> dict:
        """
        ⭐ **标记需求状态**

        ⛔ status 白名单：pending / doing / shipped / paused
        """
        if status not in ("pending", "doing", "shipped", "paused"):
            return {"ok": False,
                    "error": "状态只能是 pending / doing / shipped / paused"}
        self._c().execute(
            "INSERT INTO mc_demand_meta "
            "(demand_id,status,category,want_tool,note,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(demand_id) DO UPDATE SET "
            "status=excluded.status, category=excluded.category, "
            "want_tool=excluded.want_tool, note=excluded.note, "
            "updated_at=excluded.updated_at",
            (demand_id, status, str(category)[:60], str(want_tool)[:120],
             str(note)[:800], time.time()))
        self._c().commit()
        return {"ok": True, "demand_id": demand_id, "status": status}

    def demand_meta(self) -> dict[str, dict]:
        return {r["demand_id"]: {"status": r["status"],
                                 "category": r["category"],
                                 "want_tool": r["want_tool"],
                                 "note": r["note"]}
                for r in self._c().execute(
                    "SELECT * FROM mc_demand_meta").fetchall()}

    # ══════════════════════════════════════════════════════════════
    #  付费墙拦截日志
    # ══════════════════════════════════════════════════════════════
    def log_paywall(self, tenant: str, feature: str = "",
                    source: str = "", detail: str = "") -> dict:
        self._c().execute(
            "INSERT INTO mc_paywall_log "
            "(id,ts,tenant,feature,source,detail) VALUES(?,?,?,?,?,?)",
            (f"mcp_{int(time.time()*1000):x}", time.time(),
             str(tenant)[:120], str(feature)[:120], str(source)[:60],
             str(detail)[:400]))
        self._c().commit()
        return {"ok": True}

    def paywall_log(self, limit: int = 100, tenant: str = "") -> list[dict]:
        q = "SELECT * FROM mc_paywall_log"
        args: list = []
        if tenant:
            q += " WHERE tenant=?"
            args.append(tenant)
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(int(limit))
        return [dict(r) for r in self._c().execute(q, args).fetchall()]

    # ══════════════════════════════════════════════════════════════
    #  交付分发登记
    # ══════════════════════════════════════════════════════════════
    def log_delivery(self, channel: str, target: str = "",
                     package: str = "", note: str = "",
                     operator: str = "platform") -> dict:
        """
        ⭐ **交付分发登记**

        ⛔ channel 白名单：link（下载链接）/ media（离线介质）
           （局域网共享**不作为标准通道** —— 需求明确排除）
        """
        if channel not in ("link", "media"):
            return {"ok": False,
                    "error": "分发通道只能是 link（下载链接）或 media（离线介质）"}
        self._c().execute(
            "INSERT INTO mc_delivery_log "
            "(id,ts,channel,target,package,note,operator) "
            "VALUES(?,?,?,?,?,?,?)",
            (f"mcd_{int(time.time()*1000):x}", time.time(), channel,
             str(target)[:120], str(package)[:200], str(note)[:400],
             operator))
        self._c().commit()
        return {"ok": True, "channel": channel}

    def delivery_log(self, limit: int = 100) -> list[dict]:
        return [dict(r) for r in self._c().execute(
            "SELECT * FROM mc_delivery_log ORDER BY ts DESC LIMIT ?",
            (int(limit),)).fetchall()]

    # ══════════════════════════════════════════════════════════════
    #  指标缓存（异步聚合 → 不影响主平台）
    # ══════════════════════════════════════════════════════════════
    def put_metrics(self, key: str, payload: dict) -> None:
        self._c().execute(
            "INSERT INTO mc_metrics_cache (key,payload,built_at) "
            "VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
            "payload=excluded.payload, built_at=excluded.built_at",
            (key, json.dumps(payload, ensure_ascii=False, default=str),
             time.time()))
        self._c().commit()

    def get_metrics(self, key: str, max_age: float = 300) -> dict | None:
        """
        ⭐ 取缓存指标。

        ⛔ 超过 max_age → 返回 None（让调用方重建）
        → 保证商家端读到的不是陈旧数据
        """
        row = self._c().execute(
            "SELECT * FROM mc_metrics_cache WHERE key=?", (key,)).fetchone()
        if not row:
            return None
        if time.time() - float(row["built_at"]) > max_age:
            return None
        try:
            return json.loads(row["payload"])
        except Exception:
            return None

    def invalidate(self, key: str = "") -> int:
        if key:
            cur = self._c().execute(
                "DELETE FROM mc_metrics_cache WHERE key=?", (key,))
        else:
            cur = self._c().execute("DELETE FROM mc_metrics_cache")
        self._c().commit()
        return cur.rowcount


_MC: MissionControl | None = None


def get_mission_control() -> MissionControl:
    global _MC
    if _MC is None:
        _MC = MissionControl()
    return _MC


# ═════════════════════════════════════════════════════════════════════
#  脱敏（复用商家端规范）
# ═════════════════════════════════════════════════════════════════════
def mask_tenant(tenant: str) -> str:
    """⭐ 租户代号（与商家端飞书脱敏同一套算法）。"""
    if not tenant:
        return "—"
    return hashlib.sha256(str(tenant).encode("utf-8")).hexdigest()[:4].upper()


def mask_text(text: str, limit: int = 40) -> str:
    """需求原文截断（与商家端一致）。"""
    s = str(text or "").replace("\n", " ").strip()
    return s[:limit] + ("…" if len(s) > limit else "")


def to_csv(rows: list[dict], columns: list[str] | None = None) -> str:
    """⭐ 导出 CSV（带 BOM → Excel 打开中文不乱码）。"""
    if not rows:
        return "﻿" + "no data\n"
    cols = columns or list(rows[0].keys())
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in cols})
    return "﻿" + buf.getvalue()
