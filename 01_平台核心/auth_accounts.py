# -*- coding: utf-8 -*-
"""
租户账号 · 统一登录鉴权（2026-11-26 · PC + 移动 PWA 双端）
==============================================================

⭐ **为什么需要这个**
  改造前（2026-11-26 PWA 形态）：
    · tenant 只存浏览器 localStorage（`saap_tenant`）
    · PC 和手机是**两个浏览器** → localStorage **不共享**
    · ⛔ 商家在 PC 上做的数据，手机上**看不到**
    · 换浏览器 / 清缓存 → tenant 变了 → 以为数据"丢了"
    · 客户端自报 tenant → **可伪造**（租户越权风险）

  改造后（本次）：
    · **服务端持有权威租户账号**（`accounts` 表）
    · 登录成功 → 服务端签发**会话 token**（`sessions` 表）
    · 之后所有业务请求带 `X-Auth-Token`
    · ⛔ **服务端按 token 反查 tenant**，前端自报 tenant **不再作为身份依据**
    · ✅ 同一账号在 PC / PC PWA / 手机 PWA 登录 → **同一 tenant → 数据互通**

⛔⛔⛔ **不可越过的三条边界**
──────────────────────────────────────────────────────────────
① **不改动任何既有基线**
   · G1~G27 守卫、三级匹配、溯源标记、审计拦截、付费墙、
     租户隔离、PWA 能力、打包规则**一律保留**
   · 本模块是**旁挂**的鉴权层，不替换 `device_identity`
   · `device_identity.resolve_tenant()` 接口**签名与语义完全不变**
   → `test_guardrails.py` 的 G27 守卫（device_identity 静态审计）**必须继续全绿**

② **商家侧智能体仍然禁止自创工作流**
   · 登录只解决"你是谁、你能看谁的���据"
   · 不开"自创工作流"的口子 → 那是管理员后台的事

③ **fail-closed**
   · 账号库不可用 / 校验异常 → **拒绝登录**（不是"默认放行"）
   · 已登录会话失效 → **拒绝业务请求**（不是"降级成匿名"）
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
ACCOUNTS_DB = KB / "auth_accounts.sqlite"

#: 密码哈希迭代次数（PBKDF2）
_PBKDF2_ROUNDS = 120_000

#: 会话有效期（秒）—— 默认 7 天
SESSION_TTL = int(os.environ.get("AGENT_SESSION_TTL", str(7 * 24 * 3600)))

#: 登录失败阈值（连续失败 → 锁定）
MAX_FAIL = 5
#: 锁定时长（秒）
LOCK_SECONDS = 300

#: ⛔ 角色定义
ROLE_ADMIN = "admin"        # 管理员：可进前台体验 + 可见后台
ROLE_MERCHANT = "merchant"  # 商家：只见自己租户数据


# ═════════════════════════════════════════════════════════════════════
#  密码哈希（PBKDF2-HMAC-SHA256 · 自带盐）
# ═════════════════════════════════════════════════════════════════════
def hash_password(password: str, salt: str | None = None) -> str:
    """
    ⭐ 口令哈希（PBKDF2-HMAC-SHA256）

    ⛔ **不存明文**、**不存可逆密文**
    ⛔ 盐每次随机（存进哈希串里 → 校验时能取回）
    """
    pw = (password or "").encode("utf-8")
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw, s.encode("ascii"),
                             _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${s}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """校验口令（常量时间比较 → 防时序侧信道）。"""
    try:
        algo, rounds, salt, digest = (stored or "").split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", (password or "").encode("utf-8"),
            salt.encode("ascii"), int(rounds))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


# ═════════════════════════════════════════════════════════════════════
#  账号仓库
# ═════════════════════════════════════════════════════════════════════
DDL = """
-- 租户账号（服务端权威）
CREATE TABLE IF NOT EXISTS accounts (
    username     TEXT PRIMARY KEY,
    tenant       TEXT NOT NULL,
    password     TEXT NOT NULL,
    role         TEXT NOT NULL DEFAULT 'merchant',
    display_name TEXT NOT NULL DEFAULT '',
    industry     TEXT NOT NULL DEFAULT '',
    enabled      INTEGER NOT NULL DEFAULT 1,
    fail_count   INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0,
    last_login   REAL NOT NULL DEFAULT 0,
    created_at   REAL NOT NULL DEFAULT 0,
    updated_at   REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_acc_tenant ON accounts(tenant);

-- 登录会话（服务端签发 token）
CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    username   TEXT NOT NULL,
    tenant     TEXT NOT NULL,
    role       TEXT NOT NULL DEFAULT 'merchant',
    device     TEXT NOT NULL DEFAULT '',
    ua         TEXT NOT NULL DEFAULT '',
    ip         TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sess_user ON sessions(username);
CREATE INDEX IF NOT EXISTS idx_sess_exp  ON sessions(expires_at);

-- 登录审计（成功/失败都留痕）
CREATE TABLE IF NOT EXISTS login_audit (
    id       TEXT PRIMARY KEY,
    ts       REAL NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    tenant   TEXT NOT NULL DEFAULT '',
    action   TEXT NOT NULL DEFAULT '',
    detail   TEXT NOT NULL DEFAULT '',
    ip       TEXT NOT NULL DEFAULT '',
    ua       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_la_ts ON login_audit(ts DESC);
"""


class AccountStore:
    """
    ⭐ **账号 + 会话仓库**

    ⛔ **fail-closed**：本类任何异常 → 上层一律拒绝登录
    ⛔ 线程安全：连接用线程局部（跟 base_sessions 一致）
    """

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else ACCOUNTS_DB
        self._local = threading.local()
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
        con.executescript(DDL)
        con.commit()

    # ── 账号 CRUD ──
    def create_account(self, username: str, password: str, tenant: str,
                       role: str = ROLE_MERCHANT,
                       display_name: str = "", industry: str = "") -> dict:
        """建账号（管理员后台用）。已存在 → 抛 ValueError。"""
        u = (username or "").strip()
        t = (tenant or "").strip()
        if not u:
            raise ValueError("用户名不能为空")
        if not t:
            raise ValueError("租户不能为空")
        if role not in (ROLE_ADMIN, ROLE_MERCHANT):
            raise ValueError(f"非法角色：{role}")
        if not (password or ""):
            raise ValueError("密码不能为空")
        now = time.time()
        con = self._c()
        try:
            con.execute(
                "INSERT INTO accounts (username, tenant, password, role, "
                "display_name, industry, enabled, fail_count, locked_until, "
                "last_login, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,1,0,0,0,?,?)",
                (u, t, hash_password(password), role,
                 display_name or u, industry, now, now))
            con.commit()
        except sqlite3.IntegrityError as e:
            raise ValueError(f"账号已存在：{u}") from e
        return self.get_account(u) or {}

    def get_account(self, username: str) -> dict | None:
        row = self._c().execute(
            "SELECT * FROM accounts WHERE username=?", (username,)).fetchone()
        return dict(row) if row else None

    def list_accounts(self) -> list[dict]:
        rows = self._c().execute(
            "SELECT username, tenant, role, display_name, industry, "
            "enabled, fail_count, locked_until, last_login, created_at "
            "FROM accounts ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d.get("enabled"))
            out.append(d)
        return out

    def set_enabled(self, username: str, enabled: bool) -> bool:
        con = self._c()
        cur = con.execute(
            "UPDATE accounts SET enabled=?, updated_at=? WHERE username=?",
            (1 if enabled else 0, time.time(), username))
        con.commit()
        return cur.rowcount > 0

    def set_password(self, username: str, password: str) -> bool:
        con = self._c()
        cur = con.execute(
            "UPDATE accounts SET password=?, fail_count=0, locked_until=0, "
            "updated_at=? WHERE username=?",
            (hash_password(password), time.time(), username))
        con.commit()
        return cur.rowcount > 0

    # ── 登录 ──
    def login(self, username: str, password: str,
              device: str = "", ua: str = "", ip: str = "") -> dict:
        """
        ⭐ **登录**（服务端权威）

        返回：`{"ok": True, "token": ..., "tenant": ..., "role": ...}`
              或 `{"ok": False, "error": ..., "remaining": n}`

        ⛔ **失败计数 + 锁定**
          · 连续失败 MAX_FAIL 次 → 锁定 LOCK_SECONDS 秒
          · 登录成功 → 失败计数清零
        """
        u = (username or "").strip()
        now = time.time()
        con = self._c()

        acc = self.get_account(u)
        if not acc:
            self._audit(u, "", "login_fail", "账号不存在", ip, ua)
            return {"ok": False, "error": "账号或密码不正确",
                    "code": "no_account"}

        if not acc.get("enabled"):
            self._audit(u, acc.get("tenant", ""), "login_fail",
                        "账号已停用", ip, ua)
            return {"ok": False, "error": "账号已停用，请联系平台方",
                    "code": "disabled"}

        locked_until = float(acc.get("locked_until") or 0)
        if locked_until > now:
            left = int(locked_until - now)
            self._audit(u, acc.get("tenant", ""), "login_fail",
                        f"账号锁定中（剩余{left}s）", ip, ua)
            return {"ok": False,
                    "error": f"密码错误次数过多，账号已临时锁定，请 {left} 秒后重试",
                    "code": "locked", "remaining": left}

        if not verify_password(password or "", acc.get("password") or ""):
            fail = int(acc.get("fail_count") or 0) + 1
            lock_until = 0.0
            err = "账号或密码不正确"
            code = "bad_password"
            if fail >= MAX_FAIL:
                lock_until = now + LOCK_SECONDS
                err = (f"密码错误 {fail} 次，账号已锁定 "
                       f"{LOCK_SECONDS // 60} 分钟")
                code = "locked"
            con.execute(
                "UPDATE accounts SET fail_count=?, locked_until=?, "
                "updated_at=? WHERE username=?",
                (fail, lock_until, now, u))
            con.commit()
            self._audit(u, acc.get("tenant", ""), "login_fail",
                        f"口令错误（第{fail}次）", ip, ua)
            return {"ok": False, "error": err, "code": code,
                    "remaining": max(0, MAX_FAIL - fail)}

        # ── 成功 ──
        con.execute(
            "UPDATE accounts SET fail_count=0, locked_until=0, "
            "last_login=?, updated_at=? WHERE username=?",
            (now, now, u))
        con.commit()
        token = secrets.token_urlsafe(32)
        con.execute(
            "INSERT INTO sessions (token, username, tenant, role, device, "
            "ua, ip, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (token, u, acc["tenant"], acc.get("role") or ROLE_MERCHANT,
             device or "", (ua or "")[:300], ip or "",
             now, now + SESSION_TTL))
        con.commit()
        self._audit(u, acc["tenant"], "login_ok", "", ip, ua)
        return {
            "ok": True,
            "token": token,
            "tenant": acc["tenant"],
            "role": acc.get("role") or ROLE_MERCHANT,
            "username": u,
            "display_name": acc.get("display_name") or u,
            "industry": acc.get("industry") or "",
            "expires_at": now + SESSION_TTL,
        }

    # ── 会话校验 ──
    def resolve_session(self, token: str) -> dict | None:
        """
        ⭐ **会话反查**（服务端权威）

        ⛔ token 无效 / 过期 → 返回 None（上层一律拒绝业务请求）
        ⛔ **不降级成匿名**
        """
        if not token:
            return None
        try:
            row = self._c().execute(
                "SELECT s.token, s.username, s.tenant, s.role, s.expires_at, "
                "a.enabled FROM sessions s "
                "LEFT JOIN accounts a ON a.username = s.username "
                "WHERE s.token=?", (token,)).fetchone()
        except Exception:
            return None
        if not row:
            return None
        if float(row["expires_at"] or 0) < time.time():
            self._drop_session(token)
            return None
        # ⛔ 账号被停用 → 会话立即失效（fail-closed）
        if row["enabled"] is not None and not int(row["enabled"]):
            self._drop_session(token)
            return None
        return {
            "token": row["token"],
            "username": row["username"],
            "tenant": row["tenant"],
            "role": row["role"] or ROLE_MERCHANT,
            "expires_at": float(row["expires_at"]),
        }

    def _drop_session(self, token: str) -> None:
        try:
            con = self._c()
            con.execute("DELETE FROM sessions WHERE token=?", (token,))
            con.commit()
        except Exception:
            pass

    def logout(self, token: str) -> bool:
        if not token:
            return False
        con = self._c()
        cur = con.execute("DELETE FROM sessions WHERE token=?", (token,))
        con.commit()
        return cur.rowcount > 0

    def list_sessions(self) -> list[dict]:
        rows = self._c().execute(
            "SELECT token, username, tenant, role, device, ua, ip, "
            "created_at, expires_at FROM sessions ORDER BY created_at DESC"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["token"] = (d.get("token") or "")[:8] + "***"
            out.append(d)
        return out

    def cleanup_expired(self) -> int:
        con = self._c()
        cur = con.execute("DELETE FROM sessions WHERE expires_at < ?",
                           (time.time(),))
        con.commit()
        return int(cur.rowcount or 0)

    # ── 审计 ──
    def _audit(self, username: str, tenant: str, action: str,
               detail: str, ip: str = "", ua: str = "") -> None:
        try:
            con = self._c()
            con.execute(
                "INSERT INTO login_audit (id, ts, username, tenant, action, "
                "detail, ip, ua) VALUES (?,?,?,?,?,?,?,?)",
                (secrets.token_hex(8), time.time(), username or "",
                 tenant or "", action, detail or "", ip or "",
                 (ua or "")[:300]))
            con.commit()
        except Exception:
            pass     # ⛔ 审计失败不影响主流程

    def list_audit(self, limit: int = 100) -> list[dict]:
        rows = self._c().execute(
            "SELECT * FROM login_audit ORDER BY ts DESC LIMIT ?",
            (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    # ═════════════════════════════════════════════════════════════════════
    #  ⭐ 扩展登录支持（2026-11-26 阶段一）
    #  ⛔ **纯追加**：下面的方法**不改动**上面任何既有逻辑
    #     （`login()` / `resolve_session()` / DDL 一行未动）
    #     → 手机号验证码 / 微信授权登录**复用同一套 token 签发与审计**
    #     → 权威 tenant 反查链路**完全一致**（商家隔离/admin 视角都不变）
    # ═════════════════════════════════════════════════════════════════════
    def issue_session(self, username: str, tenant: str,
                      role: str = "merchant", device: str = "",
                      ua: str = "", ip: str = "") -> dict:
        """
        ⭐ **为已识别的身份签发会话**（手机号 / 微信登录用）

        ⛔ **不校验口令**（调用方已在上游完成身份核验）
        ⛔ **复用同一张 sessions 表 + 同一套审计**
        ⛔ token 由服务端签发 → 前端拿到的 token 与账号密码登录**完全同构**
           → `resolve_session()` 无需任何改动
        """
        u = (username or "").strip()
        t = (tenant or "").strip()
        if not u or not t:
            raise ValueError("账号与租户不能为空")
        now = time.time()
        token = secrets.token_urlsafe(32)
        con = self._c()
        con.execute(
            "INSERT INTO sessions (token, username, tenant, role, device, "
            "ua, ip, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (token, u, t, role, device or "", (ua or "")[:300], ip or "",
             now, now + SESSION_TTL))
        con.commit()
        return {
            "ok": True,
            "token": token,
            "tenant": t,
            "role": role,
            "username": u,
            "expires_at": now + SESSION_TTL,
        }

    def audit_login(self, username: str, tenant: str, action: str,
                    detail: str = "", ip: str = "", ua: str = "") -> None:
        """
        ⭐ **公开的登录审计入口**（扩展登录写审计用）

        ⛔ 与 `_audit` 同一套表 → 管理员在后台能看到**全部三种登录方式**
        """
        self._audit(username, tenant, action, detail, ip, ua)

    def account_for_tenant(self, tenant: str) -> dict | None:
        """
        ⭐ **按租户查账号**（扩展登录 → 找到对应账号行）

        ⛔ 扩展登录（手机号/微信）必须落到一个**真实账号行**上
           → 否则账号列表看不到这个租户 → 管理端会漏
        ⛔ 找不到 → 返回 None（调用方自行创建）
        """
        row = self._c().execute(
            "SELECT * FROM accounts WHERE tenant=? ORDER BY created_at ASC "
            "LIMIT 1", (tenant,)).fetchone()
        return dict(row) if row else None

    def ensure_account_for_identity(self, username: str, tenant: str,
                                    role: str = "merchant",
                                    display_name: str = "",
                                    industry: str = "") -> dict:
        """
        ⭐ **为扩展登录确保账号行存在**

        ⛔ 已存在同租户账号 → **直接复用**（不新建 → 不产生重复账号）
        ⛔ 不存在 → 建一个**无口令账号**（口令列存不可登录的随机哈希）
           → 该账号**不能用密码登录**（只有手机号/微信能进）
           → 管理员可在后台给它补设密码 → 变成"三种方式都能进"的可选账号
        """
        acc = self.account_for_tenant(tenant)
        if acc:
            return acc
        self.create_account(username, secrets.token_urlsafe(24), tenant,
                            role=role, display_name=display_name,
                            industry=industry)
        return self.get_account(username) or {}

    def set_identity_account_role(self, username: str, role: str) -> bool:
        """调整账号角色（admin/merchant）。"""
        if role not in ("admin", "merchant"):
            return False
        con = self._c()
        cur = con.execute(
            "UPDATE accounts SET role=?, updated_at=? WHERE username=?",
            (role, time.time(), username))
        con.commit()
        return cur.rowcount > 0



# ═════════════════════════════════════════════════════════════════════
#  模块级单例
# ═════════════════════════════════════════════════════════════════════
_STORE: AccountStore | None = None
_STORE_LOCK = threading.Lock()


def get_account_store() -> AccountStore:
    global _STORE
    if _STORE is None:
        with _STORE_LOCK:
            if _STORE is None:
                _STORE = AccountStore()
    return _STORE


def ensure_default_accounts() -> dict:
    """
    ⭐ **首次启动播种**（幂等）

    · 管理员：`admin` / 密码取环境变量 `AGENT_ADMIN_PASSWORD`，
      未设置则生成随机密码并**打印一次**（写进 `settings.json` 不安全）
    · 商家演示：`demo` / `demo1234`（仅本地自测用；正式环境应删除）

    ⛔ 已有账号 → **不改密码**（避免每次启动把管理员密码重置）
    """
    store = get_account_store()
    created: dict = {}

    # ── 管理员 ──
    if store.get_account("admin") is None:
        pw = os.environ.get("AGENT_ADMIN_PASSWORD") or \
            (secrets.token_urlsafe(9))
        store.create_account(
            "admin", pw, tenant="admin", role=ROLE_ADMIN,
            display_name="平台管理员", industry="通用")
        created["admin"] = pw

    # ── 商家演示账号 ──
    if store.get_account("demo") is None:
        store.create_account(
            "demo", "demo1234", tenant="demo", role=ROLE_MERCHANT,
            display_name="演示商家", industry="通用")
        created["demo"] = "demo1234"

    return created


def infer_login_method(username: str) -> str:
    """
    ⭐ **从账号名推断登录方式**（会话回显用）

    ⛔ **不新增数据库列**（避免改既有 sessions 表结构 → 零回归）
    ⛔ 账号名约定（`_issue_identity_session` 生成）：
       · `phone_<手机号>`   → phone
       · `wechat_<openid>`  → wechat
       · 其余（人工建的账号）→ password
    """
    u = (username or "").lower()
    if u.startswith("phone_"):
        return "phone"
    if u.startswith("wechat_"):
        return "wechat"
    return "password"


def public_session(session: dict) -> dict:
    """给前端的会话信息（不含 token 明文以外的敏感项）。"""
    return {
        "username": session.get("username", ""),
        "tenant": session.get("tenant", ""),
        "role": session.get("role", ROLE_MERCHANT),
        "expires_at": session.get("expires_at", 0),
        "is_admin": session.get("role") == ROLE_ADMIN,
        # ⭐ 登录方式（三种方式统一字段 → 前端顶栏标识兼容）
        "login_method": session.get("login_method")
                        or infer_login_method(session.get("username", "")),
    }



def mask_token(token: str) -> str:
    t = token or ""
    return (t[:6] + "***") if t else ""
