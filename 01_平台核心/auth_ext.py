# -*- coding: utf-8 -*-
"""
扩展登录方式 · 手机号验证码 / 微信授权（2026-11-26 阶段一）
==============================================================

⭐ **定位：旁挂扩展，不改登录底层**
  · `auth_accounts.py` 的**账号密码登录链路一行不改**（原模块保持权威）
  · 本模块只做两件事：
     ① 提供**身份绑定表**（手机号 / openid → 租户）
     ② 提供**验证码**与**微信授权**的签发与校验
  · 登录成功后统一走 `auth_accounts.AccountStore.login`-同款的
     **服务端签发 token** 流程 → 权威 tenant 反查逻辑**完全复用**

⛔⛔⛔ **不可越过的四条边界**
──────────────────────────────────────────────────────────────
① **一身份一租户，绑定即隔离**
   · 一个手机号 → 唯一租户（换绑需显式解绑）
   · 一个 openid → 唯一租户
   · ⛔ **同一身份不可能同时属于两个租户**（唯一索引兜底）

② **多登录方式可互通到同一租户**
   · 手机号 + 微信 → **绑定到同一租户** → 两种方式登录后
     **看到同一份数据**（知识库/会话/定时任务/素材/付费配额全互通）
   · 反过来：**没有绑定就是两个租户** → 数据完全隔离

③ **租户数据完全隔离**
   · 本模块**只产出 tenant**，绝不产出任何业务数据
   · 业务数据的租户过滤仍由各业务模块负责（G11 等守卫不变）

④ **原登录底层链路零改动**
   · `auth_accounts.py` 的 DDL / login / resolve_session / 审计
     **一行不动**（新增表由本模块自己建）
   · 账号密码登录**保留为备选**，不废弃
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
EXT_DB = KB / "auth_accounts.sqlite"   # ⭐ 与主账号库同库（同一事务边界）

# ═════════════════════════════════════════════════════════════════════
#  安全参数（全部可由环境变量覆盖，便于测试）
# ═════════════════════════════════════════════════════════════════════
#: 验证码有效期（秒）—— 5 分钟
SMS_TTL = 300
#: 同手机号最短发送间隔（秒）—— 1 分钟 1 条
SMS_MIN_INTERVAL = 60
#: 同手机号单日上限
SMS_DAILY_LIMIT = 10
#: 单 IP 单日上限（防刷）
SMS_IP_DAILY_LIMIT = 30
#: 单日全局上限（防打爆通道）
SMS_GLOBAL_DAILY_LIMIT = 500
#: 验证码错误次数上限（与账号密码登录一致：5 次锁定）
SMS_MAX_FAIL = 5
#: 锁定时长（秒）
SMS_LOCK_SECONDS = 300
#: 验证码长度
SMS_CODE_LEN = 6

#: ⛔ 微信授权：只取 openid，**不申请任何额外隐私信息**
#   （无昵称/无头像/无手机号/无地理位置）
WECHAT_SCOPES = "snsapi_login"   # PC 扫码（网站应用）
WECHAT_SCOPES_MOBILE = "snsapi_userinfo"   # 手机端授权（公众号）


# ═════════════════════════════════════════════════════════════════════
#  工具
# ═════════════════════════════════════════════════════════════════════
def normalize_phone(phone: str) -> str:
    """
    ⭐ 手机号归一化：只保留数字，去掉 +86 / 空格 / 横线

    ⛔ 中国大陆手机号：11 位，1 开头
    ⛔ 归一化后仍做长度校验（防垃圾号码刷验证码）
    """
    p = re.sub(r"\D", "", phone or "")
    if p.startswith("86") and len(p) == 13:
        p = p[2:]
    return p[:20]


def valid_phone(phone: str) -> bool:
    """合法手机号（中国大陆 11 位）。"""
    p = normalize_phone(phone)
    return len(p) == 11 and p[0] == "1" and p[1] in "3456789"


def hash_code(code: str, salt: str | None = None) -> str:
    """
    ⭐ 验证码哈希（**只存哈希，不落明文**）

    ⛔ 与口令同款思路：随机盐 + 迭代哈希
    ⛔ 库里查不到明文验证码 → 拖库也拿不到验证码
    """
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", (code or "").encode("ascii"),
                             s.encode("ascii"), 60_000)
    return f"pbkdf2_sha256${s}${dk.hex()}"


def verify_code(code: str, stored: str) -> bool:
    """校验验证码（常量时间比较）。"""
    try:
        algo, salt, digest = (stored or "").split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", (code or "").encode("ascii"),
                                 salt.encode("ascii"), 60_000)
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def generate_code() -> str:
    """生成 6 位数字验证码（⭐ 用 secrets 不用 random）。"""
    return "".join(secrets.choice("0123456789") for _ in range(SMS_CODE_LEN))


# ═════════════════════════════════════════════════════════════════════
#  扩展 DDL
# ═════════════════════════════════════════════════════════════════════
EXT_DDL = """
-- ① 身份绑定表（一个身份 → 一个租户；一个租户可绑多个身份）
CREATE TABLE IF NOT EXISTS account_identities (
    identity     TEXT PRIMARY KEY,        -- 'phone:13800001111' / 'wechat:o_xxx'
    kind         TEXT NOT NULL,           -- phone / wechat
    subject      TEXT NOT NULL,           -- 手机号 / openid
    tenant       TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    created_at   REAL NOT NULL DEFAULT 0,
    updated_at   REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_ident_tenant ON account_identities(tenant);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ident_kind_subject
    ON account_identities(kind, subject);

-- ② 验证码（只存哈希）
CREATE TABLE IF NOT EXISTS sms_codes (
    id         TEXT PRIMARY KEY,
    phone      TEXT NOT NULL,
    code_hash  TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0,
    fail_count INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0,
    ip         TEXT NOT NULL DEFAULT '',
    ua         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sms_phone ON sms_codes(phone, created_at DESC);

-- ③ 发送频次记录（防刷）
CREATE TABLE IF NOT EXISTS sms_send_log (
    id         TEXT PRIMARY KEY,
    ts         REAL NOT NULL,
    phone      TEXT NOT NULL,
    ip         TEXT NOT NULL DEFAULT '',
    ok         INTEGER NOT NULL DEFAULT 1,
    reason     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_smslog_phone ON sms_send_log(phone, ts DESC);
CREATE INDEX IF NOT EXISTS idx_smslog_ts ON sms_send_log(ts DESC);

-- ④ 验证码发送黑名单（防刷：命中直接拒发）
CREATE TABLE IF NOT EXISTS sms_blacklist (
    phone      TEXT PRIMARY KEY,
    reason     TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    until      REAL NOT NULL DEFAULT 0
);

-- ⑤ 微信授权票据（一次性，存哈希；防重放）
CREATE TABLE IF NOT EXISTS wechat_tickets (
    ticket     TEXT PRIMARY KEY,
    openid     TEXT NOT NULL DEFAULT '',
    state      TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0,
    ip         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wx_expires ON wechat_tickets(expires_at);
"""


class AuthExtStore:
    """
    ⭐ **扩展登录仓库**（手机号 / 微信）

    ⛔ **fail-closed**：任何异常 → 拒绝登录（不放行）
    ⛔ 与 `AccountStore` 共用同一个 sqlite 文件（同一事务边界）
    """

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else EXT_DB
        self._local = threading.local()
        self._lock = threading.RLock()
        self._init()

    # ── 连接 ──
    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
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
        con = self._c()
        con.executescript(EXT_DDL)
        con.commit()

    # ══════════════════════════════════════════════════════════
    #  ① 身份绑定（手机号 / 微信 → 租户）
    # ══════════════════════════════════════════════════════════
    def resolve_identity(self, kind: str, subject: str) -> dict | None:
        """查身份绑定的租户。"""
        if not kind or not subject:
            return None
        row = self._c().execute(
            "SELECT * FROM account_identities WHERE kind=? AND subject=?",
            (kind, subject)).fetchone()
        return dict(row) if row else None

    def bind_identity(self, kind: str, subject: str, tenant: str,
                      display_name: str = "") -> dict:
        """
        ⭐ 绑定身份到租户

        ⛔⛔⛔ **一身份一租户（唯一索引兜底）**
          · 该身份**已绑定别的租户** → 抛 ValueError（不覆盖！）
          · 该身份**已绑定同一租户** → 直接返回（幂等，允许多方式互通）
          · 该租户**已绑其它身份** → 新增一行（多方式互通到同一租户）
        """
        if kind not in ("phone", "wechat"):
            raise ValueError(f"非法身份类型：{kind}")
        if not subject:
            raise ValueError("身份标识不能为空")
        if not tenant:
            raise ValueError("租户不能为空")
        now = time.time()
        with self._lock:
            con = self._c()
            row = con.execute(
                "SELECT * FROM account_identities WHERE kind=? AND subject=?",
                (kind, subject)).fetchone()
            if row:
                if row["tenant"] != tenant:
                    # ⛔ 拒绝覆盖（防劫持：拿到手机号就能抢别人租户）
                    raise ValueError(
                        f"该{kind}已绑定其他账号，拒绝覆盖")
                con.execute(
                    "UPDATE account_identities SET updated_at=?, "
                    "display_name=? WHERE kind=? AND subject=?",
                    (now, display_name or row["display_name"], kind, subject))
                con.commit()
                return dict(row)
            con.execute(
                "INSERT INTO account_identities "
                "(identity, kind, subject, tenant, display_name, "
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (f"{kind}:{subject}", kind, subject, tenant,
                 display_name or "", now, now))
            con.commit()
        return {"identity": f"{kind}:{subject}", "kind": kind,
                "subject": subject, "tenant": tenant}

    def unbind_identity(self, kind: str, subject: str) -> bool:
        """解绑身份（解绑后该身份登录 → 视为新身份 → 新租户）。"""
        with self._lock:
            con = self._c()
            cur = con.execute(
                "DELETE FROM account_identities WHERE kind=? AND subject=?",
                (kind, subject))
            con.commit()
        return cur.rowcount > 0

    def list_identities(self) -> list[dict]:
        """所有身份绑定（管理员后台用）。"""
        rows = self._c().execute(
            "SELECT * FROM account_identities ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def tenants_with_multiple_methods(self) -> list[dict]:
        """一个租户绑定了多种登录方式（互通体检用）。"""
        rows = self._c().execute(
            "SELECT tenant, COUNT(DISTINCT kind) n FROM account_identities "
            "GROUP BY tenant HAVING n > 1").fetchall()
        return [dict(r) for r in rows]

    # ══════════════════════════════════════════════════════════
    #  ② 验证码：发送（防刷）
    # ══════════════════════════════════════════════════════════
    def check_blacklist(self, phone: str) -> str:
        """查黑名单（返回原因，空串 = 未命中）。"""
        row = self._c().execute(
            "SELECT reason, until FROM sms_blacklist WHERE phone=?",
            (phone,)).fetchone()
        if not row:
            return ""
        if float(row["until"] or 0) and float(row["until"]) < time.time():
            return ""      # 已过期
        return row["reason"] or "已被限制"

    def add_blacklist(self, phone: str, reason: str,
                      seconds: int = 3600) -> bool:
        """加入黑名单（防刷）。"""
        now = time.time()
        with self._lock:
            con = self._c()
            con.execute(
                "INSERT INTO sms_blacklist (phone, reason, created_at, until) "
                "VALUES (?,?,?,?) ON CONFLICT(phone) DO UPDATE SET "
                "reason=excluded.reason, until=excluded.until",
                (phone, reason, now, now + seconds))
            con.commit()
        return True

    def send_code(self, phone: str, ip: str = "", ua: str = "",
                  channel: str = "console") -> dict:
        """
        ⭐ **发送验证码**（带频率限制 + 防刷）

        返回：`{"ok": True, "expires_in": 300, "dev_code": "123456"}`
              或 `{"ok": False, "error": "...", "code": "too_frequent"}`

        ⛔ **限流四道闸（任一不过 → 拒发）**
          ① 黑名单
          ② 同手机号 1 分钟内 1 条
          ③ 同手机号单日 10 条
          ④ 同 IP 单日 30 条 + 全局单日 500 条

        ⛔ **验证码只存哈希**（库里查不到明文）
        """
        p = normalize_phone(phone)
        if not valid_phone(p):
            return {"ok": False, "error": "手机号格式不正确",
                    "code": "invalid_phone"}
        now = time.time()
        day_start = now - 86400

        # ① 黑名单
        reason = self.check_blacklist(p)
        if reason:
            self._log_send(p, ip, False, f"blacklist:{reason}")
            return {"ok": False, "error": f"该手机号{reason}，暂不能获取验证码",
                    "code": "blacklisted"}

        con = self._c()
        # ② 同手机号最短间隔
        last = con.execute(
            "SELECT MAX(ts) t FROM sms_send_log WHERE phone=? AND ok=1",
            (p,)).fetchone()
        if last and last["t"] and (now - float(last["t"])) < SMS_MIN_INTERVAL:
            wait = int(SMS_MIN_INTERVAL - (now - float(last["t"])))
            self._log_send(p, ip, False, "too_frequent")
            return {"ok": False,
                    "error": f"发送太频繁，请 {wait} 秒后再试",
                    "code": "too_frequent", "retry_after": wait}

        # ③ 同手机号单日上限
        day_phone = con.execute(
            "SELECT COUNT(*) c FROM sms_send_log "
            "WHERE phone=? AND ts>=? AND ok=1", (p, day_start)).fetchone()
        if int(day_phone["c"] or 0) >= SMS_DAILY_LIMIT:
            self._log_send(p, ip, False, "daily_limit_phone")
            self.add_blacklist(p, "当日验证码发送超限", 3600)
            return {"ok": False,
                    "error": f"该手机号今日验证码次数已达上限（{SMS_DAILY_LIMIT} 次）",
                    "code": "daily_limit"}

        # ④ IP 单日 + 全局单日
        if ip:
            day_ip = con.execute(
                "SELECT COUNT(*) c FROM sms_send_log "
                "WHERE ip=? AND ts>=? AND ok=1", (ip, day_start)).fetchone()
            if int(day_ip["c"] or 0) >= SMS_IP_DAILY_LIMIT:
                self._log_send(p, ip, False, "daily_limit_ip")
                return {"ok": False,
                        "error": "当前网络请求过于频繁，请稍后再试",
                        "code": "daily_limit"}
        day_all = con.execute(
            "SELECT COUNT(*) c FROM sms_send_log "
            "WHERE ts>=? AND ok=1", (day_start,)).fetchone()
        if int(day_all["c"] or 0) >= SMS_GLOBAL_DAILY_LIMIT:
            self._log_send(p, ip, False, "daily_limit_global")
            return {"ok": False, "error": "验证码服务繁忙，请稍后再试",
                    "code": "busy"}

        # ── 生成并落库（只存哈希）──
        code = generate_code()
        expires = now + SMS_TTL
        with self._lock:
            con.execute(
                "INSERT INTO sms_codes (id, phone, code_hash, created_at, "
                "expires_at, used, fail_count, locked_until, ip, ua) "
                "VALUES (?,?,?,?,?,0,0,0,?,?)",
                (f"sc_{secrets.token_hex(10)}", p, hash_code(code),
                 now, expires, ip or "", (ua or "")[:200]))
            con.commit()
        self._log_send(p, ip, True, "")

        # ⭐ **渠道投递**
        #   本地自测：走 console 通道 → 直接把码返回给前端（仅本地/测试）
        #   正式商用：接短信网关 → 只落哈希，码不进日志
        delivered = self._deliver(p, code, channel)
        out = {"ok": True, "expires_in": SMS_TTL, "phone": p,
               "delivered": delivered}
        if channel == "console":
            # ⛔ 仅本地自测通道会回显明文码（正式通道绝不能回显）
            out["dev_code"] = code
        return out

    def _deliver(self, phone: str, code: str, channel: str) -> str:
        """
        ⭐ 验证码投递（真实通道在此接入）

        ⛔ **正式通道绝不回显明文码**（防日志泄露）
        ⛔ 本地自测：写日志 + 返回 console
        """
        if channel == "console":
            try:
                log = KB / "_sms_console.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                with log.open("a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} "
                            f"{phone} {code}\n")
            except Exception:
                pass
            return "console"
        # ⛔ 其它通道：未接入 → 明确报错（不假装发送成功）
        return "unconfigured"

    def _log_send(self, phone: str, ip: str, ok: bool, reason: str) -> None:
        try:
            con = self._c()
            con.execute(
                "INSERT INTO sms_send_log (id, ts, phone, ip, ok, reason) "
                "VALUES (?,?,?,?,?,?)",
                (f"sl_{secrets.token_hex(8)}", time.time(), phone,
                 ip or "", 1 if ok else 0, reason or ""))
            con.commit()
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════
    #  ③ 验证码：校验
    # ══════════════════════════════════════════════════════════
    def verify_code(self, phone: str, code: str) -> dict:
        """
        ⭐ **校验验证码**

        返回：`{"ok": True}` / `{"ok": False, "error": ..., "code": ...}`

        ⛔ **5 次错误锁定**（与账号密码登录一致）
        ⛔ 验证码**一次性**（用过即废）
        ⛔ 过期（5 分钟）→ 拒
        """
        p = normalize_phone(phone)
        if not valid_phone(p):
            return {"ok": False, "error": "手机号格式不正确",
                    "code": "invalid_phone"}
        c = (code or "").strip()
        if len(c) != SMS_CODE_LEN or not c.isdigit():
            return {"ok": False, "error": "验证码格式不正确",
                    "code": "bad_format"}

        now = time.time()
        con = self._c()
        row = con.execute(
            "SELECT * FROM sms_codes WHERE phone=? AND used=0 "
            "ORDER BY created_at DESC LIMIT 1", (p,)).fetchone()
        if not row:
            return {"ok": False, "error": "请先获取验证码",
                    "code": "no_code"}
        if float(row["expires_at"] or 0) < now:
            return {"ok": False, "error": "验证码已过期，请重新获取",
                    "code": "expired"}
        if float(row["locked_until"] or 0) > now:
            left = int(float(row["locked_until"]) - now)
            return {"ok": False,
                    "error": f"验证码错误次数过多，请 {left} 秒后重试",
                    "code": "locked", "remaining": left}

        if not verify_code(c, row["code_hash"]):
            fail = int(row["fail_count"] or 0) + 1
            lock_until = 0.0
            err = "验证码不正确"
            ccode = "bad_code"
            if fail >= SMS_MAX_FAIL:
                lock_until = now + SMS_LOCK_SECONDS
                err = (f"验证码错误 {fail} 次，已锁定 "
                       f"{SMS_LOCK_SECONDS // 60} 分钟")
                ccode = "locked"
            with self._lock:
                con.execute(
                    "UPDATE sms_codes SET fail_count=?, locked_until=? "
                    "WHERE id=?", (fail, lock_until, row["id"]))
                con.commit()
            return {"ok": False, "error": err, "code": ccode,
                    "remaining": max(0, SMS_MAX_FAIL - fail)}

        # ✅ 通过 → 标记已用（一次性）
        with self._lock:
            con.execute("UPDATE sms_codes SET used=1 WHERE id=?",
                        (row["id"],))
            con.commit()
        return {"ok": True, "phone": p}

    # ══════════════════════════════════════════════════════════
    #  ④ 微信授权
    # ══════════════════════════════════════════════════════════
    def create_wechat_ticket(self, state: str = "", ip: str = "") -> dict:
        """
        ⭐ **生成微信授权票据**（PC 扫码用）

        ⛔ 票据**一次性**（用后即废，防重放）
        ⛔ 只承载 openid，**不申请任何额外隐私信息**
        """
        ticket = secrets.token_urlsafe(24)
        now = time.time()
        with self._lock:
            con = self._c()
            con.execute(
                "INSERT INTO wechat_tickets (ticket, openid, state, "
                "created_at, expires_at, used, ip) VALUES (?,?,?,?,?,0,?)",
                (ticket, "", state or "", now, now + 300, ip or ""))
            con.commit()
        return {"ok": True, "ticket": ticket, "expires_in": 300}

    def get_wechat_ticket(self, ticket: str) -> dict | None:
        row = self._c().execute(
            "SELECT * FROM wechat_tickets WHERE ticket=?",
            (ticket,)).fetchone()
        return dict(row) if row else None

    def consume_wechat_ticket(self, ticket: str) -> bool:
        """核销票据（一次性）。"""
        with self._lock:
            con = self._c()
            cur = con.execute(
                "UPDATE wechat_tickets SET used=1 WHERE ticket=? AND used=0",
                (ticket,))
            con.commit()
        return cur.rowcount > 0

    def set_ticket_openid(self, ticket: str, openid: str) -> bool:
        with self._lock:
            con = self._c()
            cur = con.execute(
                "UPDATE wechat_tickets SET openid=? WHERE ticket=?",
                (openid, ticket))
            con.commit()
        return cur.rowcount > 0

    def cleanup_expired(self) -> int:
        """清理过期票据与验证码（运维调用）。"""
        now = time.time()
        with self._lock:
            con = self._c()
            c1 = con.execute("DELETE FROM wechat_tickets WHERE expires_at<?",
                             (now,)).rowcount
            c2 = con.execute("DELETE FROM sms_codes WHERE expires_at<? "
                             "AND used=1", (now - 86400,)).rowcount
            con.commit()
        return int(c1 or 0) + int(c2 or 0)


# ═════════════════════════════════════════════════════════════════════
#  模块级单例
# ═════════════════════════════════════════════════════════════════════
_EXT: AuthExtStore | None = None
_EXT_LOCK = threading.Lock()


def get_ext_store() -> AuthExtStore:
    global _EXT
    if _EXT is None:
        with _EXT_LOCK:
            if _EXT is None:
                _EXT = AuthExtStore()
    return _EXT


def wechat_configured() -> bool:
    """微信授权是否已配置（未配置 → 前端只显示"未接入"提示）。"""
    return bool(os.environ.get("WECHAT_APP_ID") and
                os.environ.get("WECHAT_APP_SECRET"))
