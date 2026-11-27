# -*- coding: utf-8 -*-
"""
订阅 · 试用 · 特权内推码
============================

⭐ 对应《需求基线-产品总纲-20261125》第三节

  1. **基础套餐 29 元/月**，无定制行业包，**自带 7 天试用期**
  2. **行业定制包单独定价**
     → 订阅总额 = 基础订阅价 + 已选购行业包价格
     → 示例：基础 29 + 美业包 10 = **39 元/月**
     → 每个独立行业包**单独提供 7 天试用**
  3. **特权内推码**：**动态邀请码，每日更换**
     → 持有有效邀请码可**解锁平台全部能力免费体验 7 天**
     → 由**平台最高权限方**管控分发
  4. 付费墙保持**服务端校验**，全部 **fail-closed**

⛔⛔⛔ 三条不可越过的边界
  ① **试用是「能力试用」，不是「钱试用」**
     → 试用期内**功能全开**，但**到期自动回落**到基础套餐
     → 试用记录**持久化**（不靠进程内变量）
  ② **内推码每日更换** → 昨天的码今天必须失效
     → 码 = HMAC(日期盐 + 平台主密钥) → **不可枚举**
     → 且**服务端记录已用码**（一次性使用 + 防重放）
  ③ **试用/内推都要服务端判定**
     → 前端只负责显示，不负责放行
"""

from __future__ import annotations

import hashlib
import hmac
import math
import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
BILLING_DB = KB / "subscription.sqlite"

#: ⭐ **基础套餐价格**（元/月）
BASE_PRICE = 29

#: ⭐ **试用期天数**
BASE_TRIAL_DAYS = 7
PACK_TRIAL_DAYS = 7
INVITE_TRIAL_DAYS = 7

#: ⭐ **行业包定价**（元/月）—— 每个包**单独定价**
#:   ⚠️ 定价由业务方给定；此处只落地"可配置 + 可查"的机制
PACK_PRICES = {
    "pack.beauty": 10,
    "pack.catering": 10,
    "pack.retail": 10,
    "pack.fresh": 10,
    "pack.bakery": 10,
    "pack.fitness": 10,
    "pack.pet": 10,
    "pack.training": 10,
    "pack.homestay": 10,
    "pack.parenting": 10,
    "pack.autoservice": 10,
}

#: ⭐ **内推码主密钥来源**
#:   优先读环境变量 `INVITE_MASTER_KEY`
#:   → 没有就用 settings.json 的字段
#:   → 都没有则**每次启动随机生成**（→ 当天码当天有效，重启即失效）
_MASTER_KEY: str | None = None


DDL = """
-- 订阅（基础套餐 + 行业包组合）
CREATE TABLE IF NOT EXISTS subscriptions (
    tenant      TEXT PRIMARY KEY,
    plan        TEXT NOT NULL DEFAULT 'free',
    price       REAL NOT NULL DEFAULT 0,
    started_at  REAL NOT NULL DEFAULT 0,
    expires_at  REAL NOT NULL DEFAULT 0,
    trial_until REAL NOT NULL DEFAULT 0,      -- 试用期截止（0=无试用）
    trial_kind  TEXT NOT NULL DEFAULT '',     -- base / pack / invite
    frozen      INTEGER NOT NULL DEFAULT 0,
    updated_at  REAL NOT NULL DEFAULT 0
);

-- 已购行业包（各自有价格 + 各自有试用）
CREATE TABLE IF NOT EXISTS pack_subscriptions (
    tenant      TEXT NOT NULL,
    pack_id     TEXT NOT NULL,
    price       REAL NOT NULL DEFAULT 0,
    started_at  REAL NOT NULL DEFAULT 0,
    expires_at  REAL NOT NULL DEFAULT 0,
    trial_until REAL NOT NULL DEFAULT 0,
    updated_at  REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant, pack_id)
);

-- 试用使用记录（⛔ 一次性：一个租户每种试用只能享受一次）
CREATE TABLE IF NOT EXISTS trial_usage (
    tenant      TEXT NOT NULL,
    kind        TEXT NOT NULL,          -- base / pack / invite
    ref_id      TEXT NOT NULL DEFAULT '',   -- pack_id（base/invite 为空）
    started_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    PRIMARY KEY (tenant, kind, ref_id)
);

-- 内推码使用记录（防重放 + 审计）
CREATE TABLE IF NOT EXISTS invite_usage (
    code        TEXT NOT NULL,
    tenant      TEXT NOT NULL,
    used_at     REAL NOT NULL,
    expires_at  REAL NOT NULL,
    PRIMARY KEY (code, tenant)
);

-- 内推码签发记录（平台最高权限方分发用）
CREATE TABLE IF NOT EXISTS invite_codes (
    code        TEXT PRIMARY KEY,
    day         TEXT NOT NULL,          -- YYYY-MM-DD（每日更换）
    max_uses    INTEGER NOT NULL DEFAULT 0,   -- 0=不限
    used_count  INTEGER NOT NULL DEFAULT 0,
    note        TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    revoked     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_ic_day ON invite_codes(day);
"""


@dataclass
class Subscription:
    tenant: str = ""
    plan: str = "free"
    price: float = 0.0
    started_at: float = 0.0
    expires_at: float = 0.0
    trial_until: float = 0.0
    trial_kind: str = ""
    frozen: bool = False
    packs: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        now = time.time()
        return {
            "tenant": self.tenant,
            "plan": self.plan,
            "price": self.price,
            "total_price": self.price + sum(p["price"] for p in self.packs),
            "started_at": self.started_at,
            "expires_at": self.expires_at,
            "trial_until": self.trial_until,
            "trial_kind": self.trial_kind,
            "trial_active": bool(self.trial_until and self.trial_until > now),
            # ⛔⛔⛔ 用 **ceil**（不是 floor）
            #   原来 int((until-now)/86400) → 7 天少几毫秒 → 显示 **6 天**
            #   → 商家看到"还剩 6 天"会以为少了一天
            "trial_days_left": (max(0, int(math.ceil(
                (self.trial_until - now) / 86400)))
                                if self.trial_until and self.trial_until > now
                                else 0),
            "expired": bool(self.expires_at and self.expires_at <= now),
            "frozen": self.frozen,
            "packs": self.packs,
            "pack_count": len(self.packs),
        }


class SubscriptionManager:
    """
    ⭐ **订阅 · 试用 · 内推码 管理器**
    """

    def __init__(self, db_path: Path | None = None, entitlement=None):
        self.db_path = Path(db_path) if db_path else BILLING_DB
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
    #  内推码（动态 · 每日更换）
    # ══════════════════════════════════════════════════════════════
    def _master_key(self) -> bytes:
        """
        ⭐ 内推码主密钥。

        ⛔ 优先级：环境变量 → settings.json → 进程内随机
           进程内随机的后果：**重启后当天码失效**（可接受，且更安全）
        """
        global _MASTER_KEY
        if _MASTER_KEY:
            return _MASTER_KEY.encode("utf-8")
        import os
        k = os.environ.get("INVITE_MASTER_KEY") or ""
        if not k:
            try:
                f = ROOT / "07_知识库" / "settings.json"
                if f.exists():
                    d = json.loads(f.read_text(encoding="utf-8"))
                    k = str((d.get("invite") or {}).get("master_key") or "")
            except Exception:
                k = ""
        if not k:
            k = secrets.token_hex(32)
        _MASTER_KEY = k
        return k.encode("utf-8")

    def today(self) -> str:
        return time.strftime("%Y-%m-%d")

    def daily_code(self, day: str = "") -> str:
        """
        ⭐ **当日动态邀请码**

        ⛔ 码 = HMAC-SHA256(主密钥, 日期) 取前 8 位大写
           → **每天不同**（换日期盐即换码）
           → **不可枚举**（没有主密钥算不出来）
           → **不可预测**（不像自增 ID 能猜）
        """
        d = day or self.today()
        mac = hmac.new(self._master_key(), d.encode("utf-8"),
                       hashlib.sha256).hexdigest()
        return mac[:8].upper()

    def issue_code(self, max_uses: int = 0, note: str = "",
                   day: str = "") -> dict:
        """
        ⭐ **平台最高权限方签发内推码**

        ⛔ 每日自动轮换：同一天重复签发返回**同一个码**（保证"每日一个"）
        ⛔ max_uses=0 → 不限次数；>0 → 达到上限后失效
        """
        d = day or self.today()
        code = self.daily_code(d)
        con = self._c()
        row = con.execute(
            "SELECT * FROM invite_codes WHERE code=?", (code,)).fetchone()
        if row:
            return {"ok": True, "code": code, "day": d,
                    "max_uses": int(row["max_uses"]),
                    "used_count": int(row["used_count"]),
                    "revoked": bool(row["revoked"]), "existing": True}
        con.execute(
            "INSERT INTO invite_codes "
            "(code,day,max_uses,used_count,note,created_at,revoked) "
            "VALUES(?,?,?,0,?,?,0)",
            (code, d, int(max_uses), note, time.time()))
        con.commit()
        return {"ok": True, "code": code, "day": d, "max_uses": int(max_uses),
                "used_count": 0, "revoked": False, "existing": False}

    def list_codes(self, limit: int = 30) -> list[dict]:
        rows = self._c().execute(
            "SELECT * FROM invite_codes ORDER BY created_at DESC LIMIT ?",
            (int(limit),)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["today"] = (d["day"] == self.today())
            d["valid"] = (d["today"] and not d["revoked"]
                          and (not d["max_uses"]
                               or d["used_count"] < d["max_uses"]))
            out.append(d)
        return out

    def revoke_code(self, code: str) -> dict:
        self._c().execute(
            "UPDATE invite_codes SET revoked=1 WHERE code=?", (code,))
        self._c().commit()
        return {"ok": True, "code": code, "revoked": True}

    def redeem_invite(self, tenant: str, code: str) -> dict:
        """
        ⭐ **使用内推码 → 解锁全部能力 7 天**

        ⛔ 服务端校验（fail-closed）：
          ① 码必须存在且是**今天**的（旧码失效）
          ② 码未撤销
          ③ 未超使用次数
          ④ **同一租户每种试用只能一次**（试用记录持久化）
          ⑤ 成功后 → 订阅升到最高档 + 全行业包试用 7 天
        """
        if not tenant:
            return {"ok": False, "error": "必须指定 tenant"}
        code = (code or "").strip().upper()
        if not code:
            return {"ok": False, "error": "请输入邀请码"}

        con = self._c()
        row = con.execute(
            "SELECT * FROM invite_codes WHERE code=?", (code,)).fetchone()
        # ⛔ 失败信息统一（不泄露码是否存在）
        if not row:
            return {"ok": False, "error": "邀请码无效或已过期"}
        if row["day"] != self.today():
            return {"ok": False, "error": "邀请码无效或已过期"}
        if row["revoked"]:
            return {"ok": False, "error": "邀请码已停用"}
        if row["max_uses"] and row["used_count"] >= row["max_uses"]:
            return {"ok": False, "error": "邀请码已被用完"}

        # ④ 试用一次性
        used = con.execute(
            "SELECT * FROM trial_usage WHERE tenant=? AND kind='invite'",
            (tenant,)).fetchone()
        if used:
            return {"ok": False,
                    "error": "该账号已使用过体验邀请码（每个账号限一次）"}

        now = time.time()
        until = now + INVITE_TRIAL_DAYS * 86400
        # ⑤ 升级到最高档 + 全部能力
        con.execute(
            "INSERT INTO subscriptions "
            "(tenant,plan,price,started_at,expires_at,trial_until,"
            " trial_kind,frozen,updated_at) "
            "VALUES(?,?,?,?,?,?,'invite',0,?) "
            "ON CONFLICT(tenant) DO UPDATE SET plan=excluded.plan, "
            "price=excluded.price, started_at=excluded.started_at, "
            "expires_at=excluded.expires_at, trial_until=excluded.trial_until, "
            "trial_kind='invite', updated_at=excluded.updated_at",
            (tenant, "chain", 0.0, now, until, until, now))
        con.execute(
            "INSERT OR IGNORE INTO trial_usage "
            "(tenant,kind,ref_id,started_at,expires_at) "
            "VALUES(?,'invite','',?,?)", (tenant, now, until))
        con.execute(
            "INSERT OR IGNORE INTO invite_usage "
            "(code,tenant,used_at,expires_at) VALUES(?,?,?,?)",
            (code, tenant, now, until))
        con.execute(
            "UPDATE invite_codes SET used_count=used_count+1 WHERE code=?",
            (code,))
        con.commit()
        return {"ok": True, "code": code,
                "trial_until": until, "trial_days": INVITE_TRIAL_DAYS,
                "plan": "chain", "message": f"已解锁全部能力 {INVITE_TRIAL_DAYS} 天"}

    # ══════════════════════════════════════════════════════════════
    #  基础订阅与试用
    # ══════════════════════════════════════════════════════════════
    def subscribe(self, tenant: str, plan: str = "basic",
                  trial: bool = False) -> dict:
        """
        ⭐ **订阅基础套餐**

        ⛔ 试用是**一次性**的（trial_usage 记录）
        ⛔ 试用期内功能全开，到期自动回落（由 effective 判定，不靠定时任务）
        """
        if not tenant:
            return {"ok": False, "error": "必须指定 tenant"}
        now = time.time()
        # 试用一次性检查
        if trial:
            used = self._c().execute(
                "SELECT * FROM trial_usage WHERE tenant=? AND kind='base'",
                (tenant,)).fetchone()
            if used:
                trial = False      # ⛔ 已用过 → 不再给试用（但订阅照常）
        until = now + BASE_TRIAL_DAYS * 86400 if trial else 0
        expires = until if trial else now + 30 * 86400
        self._c().execute(
            "INSERT INTO subscriptions "
            "(tenant,plan,price,started_at,expires_at,trial_until,"
            " trial_kind,frozen,updated_at) "
            "VALUES(?,?,?,?,?,?,?,0,?) "
            "ON CONFLICT(tenant) DO UPDATE SET plan=excluded.plan, "
            "price=excluded.price, started_at=excluded.started_at, "
            "expires_at=excluded.expires_at, trial_until=excluded.trial_until, "
            "trial_kind=excluded.trial_kind, updated_at=excluded.updated_at",
            (tenant, plan, float(BASE_PRICE), now, expires, until,
             "base" if trial else "", now))
        if trial:
            self._c().execute(
                "INSERT OR IGNORE INTO trial_usage "
                "(tenant,kind,ref_id,started_at,expires_at) "
                "VALUES(?,'base','',?,?)", (tenant, now, until))
        self._c().commit()
        return {"ok": True, "tenant": tenant, "plan": plan,
                "price": BASE_PRICE, "trial": trial,
                "trial_until": until, "expires_at": expires}

    def subscribe_pack(self, tenant: str, pack_id: str,
                       trial: bool = False) -> dict:
        """
        ⭐ **订阅行业包（单独定价 + 单独 7 天试用）**
        """
        if not tenant:
            return {"ok": False, "error": "必须指定 tenant"}
        price = PACK_PRICES.get(pack_id)
        if price is None:
            return {"ok": False, "error": f"未知行业包或未定价：{pack_id}"}
        now = time.time()
        if trial:
            used = self._c().execute(
                "SELECT * FROM trial_usage WHERE tenant=? AND kind='pack' "
                "AND ref_id=?", (tenant, pack_id)).fetchone()
            if used:
                trial = False
        until = now + PACK_TRIAL_DAYS * 86400 if trial else 0
        expires = until if trial else now + 30 * 86400
        self._c().execute(
            "INSERT INTO pack_subscriptions "
            "(tenant,pack_id,price,started_at,expires_at,trial_until,"
            " updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(tenant,pack_id) DO UPDATE SET "
            "price=excluded.price, started_at=excluded.started_at, "
            "expires_at=excluded.expires_at, "
            "trial_until=excluded.trial_until, updated_at=excluded.updated_at",
            (tenant, pack_id, float(price), now, expires, until, now))
        if trial:
            self._c().execute(
                "INSERT OR IGNORE INTO trial_usage "
                "(tenant,kind,ref_id,started_at,expires_at) "
                "VALUES(?,'pack',?,?,?)", (tenant, pack_id, now, until))
        self._c().commit()
        return {"ok": True, "tenant": tenant, "pack_id": pack_id,
                "price": price, "trial": trial, "trial_until": until,
                "expires_at": expires}

    def cancel_pack(self, tenant: str, pack_id: str) -> dict:
        self._c().execute(
            "DELETE FROM pack_subscriptions WHERE tenant=? AND pack_id=?",
            (tenant, pack_id))
        self._c().commit()
        return {"ok": True, "tenant": tenant, "pack_id": pack_id}

    # ══════════════════════════════════════════════════════════════
    #  查询
    # ══════════════════════════════════════════════════════════════
    def get(self, tenant: str) -> Subscription:
        """⭐ 取订阅（**到期自动回落**：过期的试用不生效）。"""
        now = time.time()
        row = self._c().execute(
            "SELECT * FROM subscriptions WHERE tenant=?", (tenant,)).fetchone()
        packs = []
        for r in self._c().execute(
                "SELECT * FROM pack_subscriptions WHERE tenant=?",
                (tenant,)).fetchall():
            d = dict(r)
            # ⛔ 过期的包订阅**不生效**（自动回落）
            d["active"] = bool(d["expires_at"] > now)
            d["trial_active"] = bool(d["trial_until"]
                                     and d["trial_until"] > now)
            packs.append(d)
        if not row:
            return Subscription(tenant=tenant, plan="free", packs=packs)
        d = dict(row)
        plan = d["plan"]
        # ⛔ 到期 → 回落基础套餐
        if d["expires_at"] and d["expires_at"] <= now:
            plan = "free"
        trial_until = d["trial_until"] or 0
        if trial_until and trial_until <= now:
            trial_until = 0
        return Subscription(
            tenant=tenant, plan=plan, price=float(d["price"] or 0),
            started_at=d["started_at"], expires_at=d["expires_at"],
            trial_until=trial_until, trial_kind=d["trial_kind"],
            frozen=bool(d["frozen"]),
            packs=[p for p in packs if p["active"]])

    def pricing(self) -> dict:
        """
        ⭐ **定价清单**（透明给商家看）

        订阅总额 = 基础订阅价 + 已选购行业包价格
        """
        packs = []
        for pid, price in PACK_PRICES.items():
            packs.append({"id": pid, "price": price,
                          "trial_days": PACK_TRIAL_DAYS})
        return {
            "base": {"price": BASE_PRICE, "trial_days": BASE_TRIAL_DAYS},
            "packs": packs,
            "invite": {"trial_days": INVITE_TRIAL_DAYS,
                       "note": "动态邀请码每日更换，可解锁全部能力"},
            "formula": "订阅总额 = 基础订阅价 + 已选购行业包价格之和",
            "example": {"base": BASE_PRICE,
                        "pack_beauty": PACK_PRICES.get("pack.beauty", 10),
                        "total": BASE_PRICE
                        + PACK_PRICES.get("pack.beauty", 10)},
        }

    def quote(self, tenant: str, pack_ids: list[str] | None = None) -> dict:
        """⭐ 报价（当前订阅 + 拟加包 = 总价）。"""
        sub = self.get(tenant)
        base = float(sub.price or 0)
        cur_packs = {p["pack_id"]: p["price"] for p in sub.packs}
        add = {}
        for pid in (pack_ids or []):
            if pid not in PACK_PRICES:
                continue
            add[pid] = float(PACK_PRICES[pid])
        total = base + sum(cur_packs.values()) + sum(add.values())
        return {
            "tenant": tenant,
            "base_price": base,
            "current_packs": cur_packs,
            "adding": add,
            "total": total,
            "currency": "CNY",
            "unit": "元/月",
        }


_SUB: SubscriptionManager | None = None


def get_subscription_manager(entitlement=None) -> SubscriptionManager:
    global _SUB
    if _SUB is None:
        _SUB = SubscriptionManager(entitlement=entitlement)
    return _SUB
