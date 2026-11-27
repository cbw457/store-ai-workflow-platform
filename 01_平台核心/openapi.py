# -*- coding: utf-8 -*-
"""
开放 API：密钥管理 · 鉴权 · 限流 · Webhook
=============================================

⭐ 为什么这是「专业版」的核心价值
────────────────────────────────
商家要接自己的系统（收银台/ERP/小程序/公众号）→ 需要稳定的 HTTP 接口。
→ 这就是**付费版卖的东西之一**：不是"更多次数"，而是"能接进他自己的系统"。

⛔ **四条安全铁律**
────────────────────────────────
① **密钥不存明文**
   数据库里存 `sha256(key)`。丢了只能重置，不能找回。
   → 商家截图给开发者时，开发者只需要**前缀 + 后 4 位**（和 GitHub 一样）
② **本地服务也要鉴权**
   本地 127.0.0.1 也可能有别的程序在调 → 一律要 Bearer Token
   ⛔ 例外：`/api/health` 和静态资源免鉴权（UI 自己要用）
③ **限流用令牌桶**
   免费版 0 配额 → 专业版每日额度（rolling 24h 窗口）
   → 单个 Key 突发 20 次/分钟 + 全局每日上限
④ **Webhook 必须签名 + 幂等**
   HMAC-SHA256 签名 + `event_id` 去重 → 对方重试不会重复扣款/重复发消息

⚠️ **签名密钥怎么给**
   本地部署没有"服务器端私钥"的概念 → 用**租户自己的 API Key 派生**
   （HMAC(secret=api_key, msg=body)）→ 商家和开发者共享同一把钥匙，够用且简单。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "SocialGroupAI"


# ═════════════════════════════════════════════════════════════════════
#  API Key
# ═════════════════════════════════════════════════════════════════════
@dataclass
class ApiKey:
    id: str
    tenant: str
    name: str
    prefix: str                  # sgai_xxxx（展示用前 8 位）
    suffix: str                  # 后 4 位
    hash: str                    # sha256(明文)
    scopes: list[str] = field(default_factory=list)
    created_at: float = 0.0
    last_used_at: float = 0.0
    revoked: bool = False
    # 限流覆盖（次/分钟）
    rate_per_min: int = 20


class ApiKeyStore:
    """API Key 存储（SQLite，同 entitlements 库）。"""

    def __init__(self, db_path: Path | None = None):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path else DATA_DIR / "entitlements.db"
        self._conn = None
        self._lock = threading.RLock()
        self._init()

    def _c(self):
        """
        ⛔ **必须 check_same_thread=False**（2026-11-24 实测踩到）
           服务是多线程 HTTP server → 默认连接跨线程会抛异常
        """
        import sqlite3
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path),
                                         check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init(self):
        c = self._c()
        c.execute("""
            CREATE TABLE IF NOT EXISTS api_keys (
                id          TEXT PRIMARY KEY,
                tenant      TEXT NOT NULL,
                name        TEXT DEFAULT '',
                prefix      TEXT DEFAULT '',
                suffix      TEXT DEFAULT '',
                hash        TEXT NOT NULL,
                scopes      TEXT DEFAULT '[]',
                created_at  REAL DEFAULT 0,
                last_used_at REAL DEFAULT 0,
                revoked     INTEGER DEFAULT 0,
                rate_per_min INTEGER DEFAULT 20
            )""")
        c.execute("""
            CREATE TABLE IF NOT EXISTS api_calls (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant    TEXT NOT NULL,
                key_id    TEXT DEFAULT '',
                endpoint  TEXT DEFAULT '',
                status    INTEGER DEFAULT 0,
                at        REAL NOT NULL
            )""")
        c.execute("""
            CREATE INDEX IF NOT EXISTS idx_calls_tenant_at
            ON api_calls(tenant, at DESC)""")
        c.commit()

    # ── 生成 ──
    @staticmethod
    def _hash(key: str) -> str:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    def create(self, tenant: str, name: str = "默认",
               scopes: list[str] | None = None) -> tuple[ApiKey, str]:
        """创建密钥。返回 (记录, 明文)。⛔ 明文只在这一次返回，之后不可找回。"""
        raw = "sgai_" + secrets.token_urlsafe(32)
        k = ApiKey(
            id=secrets.token_hex(8),
            tenant=tenant, name=name or "默认",
            prefix=raw[:12], suffix=raw[-4:],
            hash=self._hash(raw),
            scopes=scopes or ["*"],
            created_at=time.time(),
            rate_per_min=20,
        )
        self._c().execute(
            "INSERT INTO api_keys "
            "(id,tenant,name,prefix,suffix,hash,scopes,created_at,rate_per_min) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (k.id, k.tenant, k.name, k.prefix, k.suffix, k.hash,
             json.dumps(k.scopes, ensure_ascii=False), k.created_at,
             k.rate_per_min))
        self._c().commit()
        return k, raw

    # ── 校验 ──
    def verify(self, raw: str) -> tuple[ApiKey | None, str]:
        """校验密钥。返回 (记录, 原因)。"""
        if not raw:
            return None, "缺少 API Key"
        h = self._hash(raw.strip())
        row = self._c().execute(
            "SELECT * FROM api_keys WHERE hash=? AND revoked=0", (h,)).fetchone()
        if not row:
            return None, "API Key 无效"
        k = ApiKey(
            id=row["id"], tenant=row["tenant"], name=row["name"],
            prefix=row["prefix"], suffix=row["suffix"], hash=row["hash"],
            scopes=json.loads(row["scopes"] or "[]"),
            created_at=row["created_at"], last_used_at=row["last_used_at"],
            revoked=bool(row["revoked"]), rate_per_min=row["rate_per_min"],
        )
        return k, "有效"

    def touch(self, key_id: str):
        self._c().execute("UPDATE api_keys SET last_used_at=? WHERE id=?",
                          (time.time(), key_id))
        self._c().commit()

    def revoke(self, key_id: str, tenant: str = "default") -> bool:
        cur = self._c().execute(
            "UPDATE api_keys SET revoked=1 WHERE id=? AND tenant=?",
            (key_id, tenant))
        self._c().commit()
        return cur.rowcount > 0

    def list(self, tenant: str = "default") -> list[dict]:
        rows = self._c().execute(
            "SELECT id,name,prefix,suffix,scopes,created_at,last_used_at,"
            "revoked,rate_per_min FROM api_keys WHERE tenant=? "
            "ORDER BY created_at DESC", (tenant,)).fetchall()
        return [
            {"id": r["id"], "name": r["name"],
             "display": f"{r['prefix']}••••{r['suffix']}",
             "scopes": json.loads(r["scopes"] or "[]"),
             "created_at": r["created_at"],
             "last_used_at": r["last_used_at"],
             "revoked": bool(r["revoked"]),
             "rate_per_min": r["rate_per_min"]}
            for r in rows
        ]

    # ── 调用统计 ──
    def log_call(self, tenant: str, key_id: str, endpoint: str, status: int):
        self._c().execute(
            "INSERT INTO api_calls (tenant,key_id,endpoint,status,at) "
            "VALUES(?,?,?,?,?)",
            (tenant, key_id, endpoint, status, time.time()))
        self._c().commit()

    def calls_today(self, tenant: str = "default") -> int:
        row = self._c().execute(
            "SELECT COUNT(*) n FROM api_calls WHERE tenant=? AND at>=?",
            (tenant, time.time() - 86400)).fetchone()
        return int(row["n"]) if row else 0

    def usage_by_day(self, tenant: str = "default", days: int = 14) -> list[dict]:
        rows = self._c().execute(
            "SELECT at, endpoint, status FROM api_calls "
            "WHERE tenant=? AND at>=? ORDER BY at",
            (tenant, time.time() - days * 86400)).fetchall()
        buckets: dict[str, int] = {}
        for r in rows:
            k = time.strftime("%m-%d", time.localtime(r["at"]))
            buckets[k] = buckets.get(k, 0) + 1
        return [{"day": k, "calls": v} for k, v in sorted(buckets.items())]


# ═════════════════════════════════════════════════════════════════════
#  限流（令牌桶）
# ═════════════════════════════════════════════════════════════════════
class RateLimiter:
    """
    令牌桶：单机内存版。

    ⚠️ 为什么够用：这是**单机本地服务**，商家自己跑
       → 并发量极低 → 内存桶完全够
       → 不需要 Redis（那会增加商家的部署负担）
    """

    def __init__(self):
        self._buckets: dict[str, list[float]] = {}

    def allow(self, key: str, per_min: int) -> tuple[bool, int]:
        """返回 (是否放行, 建议等待秒数)。"""
        now = time.time()
        ts = [t for t in self._buckets.get(key, []) if now - t < 60]
        if len(ts) >= per_min:
            wait = int(60 - (now - ts[0])) + 1
            self._buckets[key] = ts
            return False, wait
        ts.append(now)
        self._buckets[key] = ts
        return True, 0


# ═════════════════════════════════════════════════════════════════════
#  Webhook
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Webhook:
    id: str
    tenant: str
    url: str
    events: list[str] = field(default_factory=list)
    secret: str = ""
    active: bool = True
    created_at: float = 0.0
    fail_count: int = 0
    last_status: int = 0
    last_error: str = ""


class WebhookStore:
    """Webhook 订阅 + 投递（带签名、幂等、退避重试）。"""

    def __init__(self, db_path: Path | None = None):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.db_path = Path(db_path) if db_path else DATA_DIR / "entitlements.db"
        self._conn = None
        self._lock = threading.RLock()
        self._init()

    def _c(self):
        """
        ⛔ **必须 check_same_thread=False**（2026-11-24 实测踩到）
           服务是多线程 HTTP server → 默认连接跨线程会抛异常
        """
        import sqlite3
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path),
                                         check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        return self._conn

    def _init(self):
        c = self._c()
        c.execute("""
            CREATE TABLE IF NOT EXISTS webhooks (
                id          TEXT PRIMARY KEY,
                tenant      TEXT NOT NULL,
                url         TEXT NOT NULL,
                events      TEXT DEFAULT '[]',
                secret      TEXT DEFAULT '',
                active      INTEGER DEFAULT 1,
                created_at  REAL DEFAULT 0,
                fail_count  INTEGER DEFAULT 0,
                last_status INTEGER DEFAULT 0,
                last_error  TEXT DEFAULT ''
            )""")
        c.execute("""
            CREATE TABLE IF NOT EXISTS webhook_events (
                event_id   TEXT PRIMARY KEY,
                webhook_id TEXT NOT NULL,
                tenant     TEXT NOT NULL,
                payload    TEXT DEFAULT '',
                created_at REAL DEFAULT 0
            )""")
        c.commit()

    def create(self, tenant: str, url: str, events: list[str]) -> Webhook:
        w = Webhook(id=secrets.token_hex(8), tenant=tenant, url=url,
                    events=events or ["*"], secret="whsec_" + secrets.token_urlsafe(24),
                    active=True, created_at=time.time())
        self._c().execute(
            "INSERT INTO webhooks (id,tenant,url,events,secret,active,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (w.id, w.tenant, w.url, json.dumps(w.events, ensure_ascii=False),
             w.secret, 1, w.created_at))
        self._c().commit()
        return w

    def list(self, tenant: str = "default") -> list[dict]:
        rows = self._c().execute(
            "SELECT id,url,events,active,created_at,fail_count,last_status,"
            "last_error FROM webhooks WHERE tenant=? ORDER BY created_at DESC",
            (tenant,)).fetchall()
        return [{"id": r["id"], "url": r["url"],
                 "events": json.loads(r["events"] or "[]"),
                 "active": bool(r["active"]), "created_at": r["created_at"],
                 "fail_count": r["fail_count"], "last_status": r["last_status"],
                 "last_error": r["last_error"]} for r in rows]

    def delete(self, webhook_id: str, tenant: str = "default") -> bool:
        cur = self._c().execute(
            "DELETE FROM webhooks WHERE id=? AND tenant=?",
            (webhook_id, tenant))
        self._c().commit()
        return cur.rowcount > 0

    def active_for(self, tenant: str, event: str) -> list[Webhook]:
        rows = self._c().execute(
            "SELECT * FROM webhooks WHERE tenant=? AND active=1",
            (tenant,)).fetchall()
        out = []
        for r in rows:
            evs = json.loads(r["events"] or "[]")
            if "*" in evs or event in evs:
                out.append(Webhook(
                    id=r["id"], tenant=r["tenant"], url=r["url"], events=evs,
                    secret=r["secret"], active=bool(r["active"]),
                    created_at=r["created_at"], fail_count=r["fail_count"],
                    last_status=r["last_status"], last_error=r["last_error"]))
        return out

    # ── 签名 ──
    @staticmethod
    def sign(secret: str, body: str, timestamp: str) -> str:
        """
        生成签名头。

        格式：`t=<ts>,v1=<hmac_hex>`
        → 签名内容 = f"{timestamp}.{body}"
        → 接收方用同样算法验签，并检查时间戳偏差（防重放）
        """
        msg = f"{timestamp}.{body}".encode("utf-8")
        sig = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
        return f"t={timestamp},v1={sig}"

    @staticmethod
    def verify(secret: str, body: str, header: str,
               tolerance: int = 300) -> tuple[bool, str]:
        """验签（接收方逻辑，商家开发者用）。"""
        try:
            parts = dict(p.split("=", 1) for p in header.split(","))
            ts = parts.get("t", "")
            got = parts.get("v1", "")
            if not ts or not got:
                return False, "签名头格式不对"
            if abs(time.time() - float(ts)) > tolerance:
                return False, "时间戳超出容差（可能是重放）"
            msg = f"{ts}.{body}".encode("utf-8")
            want = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(want, got):
                return False, "签名不匹配"
            return True, "有效"
        except Exception as e:
            return False, f"验签异常：{type(e).__name__}"

    # ── 幂等 ──
    def seen(self, event_id: str) -> bool:
        row = self._c().execute(
            "SELECT 1 FROM webhook_events WHERE event_id=?", (event_id,)).fetchone()
        return row is not None

    def mark(self, event_id: str, webhook_id: str, tenant: str, payload: str):
        self._c().execute(
            "INSERT OR IGNORE INTO webhook_events "
            "(event_id,webhook_id,tenant,payload,created_at) VALUES(?,?,?,?,?)",
            (event_id, webhook_id, tenant, payload, time.time()))
        self._c().commit()

    def record_result(self, webhook_id: str, status: int, error: str = ""):
        self._c().execute(
            "UPDATE webhooks SET last_status=?, last_error=?, "
            "fail_count=fail_count+? WHERE id=?",
            (status, error[:200], 0 if status < 400 else 1, webhook_id))
        self._c().commit()


if __name__ == "__main__":
    s = ApiKeyStore()
    k, raw = s.create("demo", "测试")
    print("生成:", raw[:16], "…", raw[-4:])
    got, why = s.verify(raw)
    print("校验:", bool(got), why)
    print("错误密钥:", s.verify("sgai_wrong")[1])
    print("列表:", s.list("demo"))
    ws = WebhookStore()
    w = ws.create("demo", "https://example.com/hook", ["run.done"])
    body = '{"a":1}'
    hdr = WebhookStore.sign(w.secret, body, str(int(time.time())))
    print("签名:", hdr[:40], "…")
    print("验签:", WebhookStore.verify(w.secret, body, hdr))
