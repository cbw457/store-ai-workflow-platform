# -*- coding: utf-8 -*-
"""
扩展登录 · 手机号验证码 / 微信授权（2026-11-26 阶段一）
======================================================

⭐ **为什么必须真起服务跑**
  登录是**跨层**的：前端 → HTTP → 服务端反查权威 tenant → 覆盖业务参数
  纯单元测试测不到这层；且「租户隔离」必须用**真实数据**验证。

覆盖：
  ① 验证码发送：限流（1分钟1条 / 单日10条）、黑名单、只存哈希
  ② 验证码校验：过期、错误 5 次锁定、一次性
  ③ 手机号登录：自动注册 → 分配权威 tenant
  ④ 微信登录：只取 openid、未配置走模拟、票据一次性
  ⑤ ⭐ **账号隔离**：不同手机号 → 不同租户 → 数据互不可见
  ⑥ ⭐ **多方式互通**：手机号 + 微信绑同一租户 → 同一份数据
  ⑦ 三种方式 token 同构 → 都走权威 tenant 反查
  ⑧ 审计留痕
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8963
BASE = f"http://127.0.0.1:{PORT}"

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(t: str):
    print(f"\n{'─' * 64}\n{t}\n{'─' * 64}")


def http(path: str, body: dict | None = None, token: str = "") -> tuple[int, dict]:
    url = f"{BASE}{path}"
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Auth-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8"))
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def free_port(p: int) -> int:
    for cand in range(p, p + 30):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    return p


def main() -> int:
    global PORT
    PORT = free_port(PORT)
    print(f"（测试端口 {PORT}）")

    env = dict(os.environ)
    env["AGENT_HOST"] = "127.0.0.1"
    env["AGENT_PORT"] = str(PORT)
    env["AGENT_ADMIN_PASSWORD"] = "adm_test_123"
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "05_接口服务" / "server.py")],
        cwd=str(ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    up = False
    for _ in range(60):
        time.sleep(1)
        if proc.poll() is not None:
            break
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=1):
                up = True
                break
        except OSError:
            continue
    if not up:
        out = ""
        try:
            out = (proc.stdout.read() or "")[-2000:]
        except Exception:
            pass
        check("服务启动", False, out[:800])
        try:
            proc.kill()
        except Exception:
            pass
        return 1
    check("服务启动并监听端口", True)

    try:
        # ══════════════════════════════════════════════════════
        # ⭐ 先清理测试手机号的历史（避免上一轮跑的限流记录干扰）
        section("⓪ 测试前置清理")
        import sqlite3 as _sq
        _db = ROOT / "07_知识库" / "auth_accounts.sqlite"
        if _db.exists():
            _c = _sq.connect(str(_db))
            for _ph in ("13800001111", "13900002222"):
                _c.execute("DELETE FROM sms_codes WHERE phone=?", (_ph,))
                _c.execute("DELETE FROM sms_send_log WHERE phone=?", (_ph,))
            _c.commit()
            _c.close()
        check("测试手机号历史已清理", True)

        # ══════════════════════════════════════════════════════
        section("① 验证码发送（限流 + 只存哈希）")
        st, d = http("/api/auth/sms_send", {"phone": "13800001111"})
        check("发送成功", d.get("ok") is True, str(d)[:150])
        check("返回有效期 300 秒（5 分钟）",
              d.get("expires_in") == 300, str(d.get("expires_in")))
        code = d.get("dev_code") or ""
        check("本地自测回显验证码", len(code) == 6 and code.isdigit(),
              str(code))

        st, d2 = http("/api/auth/sms_send", {"phone": "13800001111"})
        check("⛔ 1 分钟内重复发送被拒", d2.get("ok") is False, str(d2)[:120])
        check("限流码是 too_frequent", d2.get("code") == "too_frequent",
              str(d2.get("code")))
        check("返回剩余等待秒数", int(d2.get("retry_after") or 0) > 0,
              str(d2.get("retry_after")))

        st, d3 = http("/api/auth/sms_send", {"phone": "bad-phone"})
        check("⛔ 非法手机号被拒", d3.get("ok") is False, str(d3)[:120])

        # ⛔ 库里不能有明文验证码
        import sqlite3
        db = ROOT / "07_知识库" / "auth_accounts.sqlite"
        con = sqlite3.connect(str(db))
        rows = con.execute(
            "SELECT phone, code_hash FROM sms_codes ORDER BY created_at DESC"
        ).fetchall()
        check("验证码只存哈希（无明文列）",
              all("code" not in (r[1] or "") or r[1].startswith("pbkdf2")
                  for r in rows), str(rows[:2]))
        check("哈希格式正确",
              all((r[1] or "").startswith("pbkdf2_sha256$") for r in rows),
              str(rows[:1]))
        con.close()

        # ══════════════════════════════════════════════════════
        section("② 验证码校验（一次性 + 5 次锁定）")
        st, d = http("/api/auth/sms_verify",
                     {"phone": "13800001111", "code": "000000"})
        check("错误验证码被拒", d.get("ok") is False, str(d)[:120])

        # 连续错 5 次 → 锁定
        codes = []
        for i in range(6):
            st, d = http("/api/auth/sms_verify",
                         {"phone": "13800001111", "code": f"111111"})
            codes.append(d.get("code"))
        check("连续错误触发锁定", "locked" in codes, str(codes))
        st, d = http("/api/auth/sms_verify",
                     {"phone": "13800001111", "code": code})
        check("锁定期间正确验证码也进不去", d.get("ok") is False, str(d)[:150])

        # 解锁后重发 + 正确登录
        try:
            con = sqlite3.connect(str(db))
            con.execute("DELETE FROM sms_codes WHERE phone='13800001111'")
            con.execute("DELETE FROM sms_send_log WHERE phone='13800001111'")
            con.commit()
            con.close()
        except Exception:
            pass
        st, d = http("/api/auth/sms_send", {"phone": "13800001111"})
        code = d.get("dev_code") or ""
        st, d = http("/api/auth/sms_verify",
                     {"phone": "13800001111", "code": code})
        check("⭐ 手机号验证码登录成功", d.get("ok") is True, str(d)[:200])
        phone_token = d.get("token") or ""
        phone_sess = d.get("session") or {}
        check("下发 X-Auth-Token 等价 token", bool(phone_token))
        check("返回权威 tenant", bool(phone_sess.get("tenant")),
              str(phone_sess))
        check("标记登录方式为 phone",
              phone_sess.get("login_method") == "phone",
              str(phone_sess.get("login_method")))

        # 验证码一次性
        st, d = http("/api/auth/sms_verify",
                     {"phone": "13800001111", "code": code})
        check("⛔ 验证码不能重复使用", d.get("ok") is False, str(d)[:120])

        # ══════════════════════════════════════════════════════
        section("③ 微信授权（只取 openid）")
        st, d = http("/api/auth/wechat/oauth", {"code": "mockcode_abc"})
        check("微信登录（未配置→模拟通道）成功", d.get("ok") is True,
              str(d)[:200])
        wx_token = d.get("token") or ""
        wx_sess = d.get("session") or {}
        check("微信登录返回 token", bool(wx_token))
        check("返回权威 tenant", bool(wx_sess.get("tenant")), str(wx_sess))
        check("标记登录方式为 wechat",
              wx_sess.get("login_method") == "wechat",
              str(wx_sess.get("login_method")))
        check("⛔ session 不含 openid 明文字段",
              "openid" not in wx_sess, str(wx_sess))

        st, d = http("/api/auth/wechat/oauth", {"code": ""})
        check("缺 code 被拒", d.get("ok") is False, str(d)[:120])

        st, d = http("/api/auth/wechat/qrcode")
        check("二维码接口可用", d.get("ok") is True, str(d)[:150])
        check("返回二维码 data URI", str(d.get("qr") or "").startswith(
            "data:image/svg+xml;base64,"), str(d.get("qr"))[:60])
        check("返回授权链接（兜底）", bool(d.get("url")), "")
        check("标记为模拟通道", d.get("mock") is True, str(d.get("mock")))

        # ══════════════════════════════════════════════════════
        section("④ 账号隔离（不同手机号 → 不同租户 → 数据隔离）")
        # 第二个手机号
        try:
            con = sqlite3.connect(str(db))
            con.execute("DELETE FROM sms_send_log WHERE phone='13900002222'")
            con.commit()
            con.close()
        except Exception:
            pass
        st, d = http("/api/auth/sms_send", {"phone": "13900002222"})
        c2 = d.get("dev_code") or ""
        st, d2 = http("/api/auth/sms_verify",
                      {"phone": "13900002222", "code": c2})
        check("第二个手机号登录成功", d2.get("ok") is True, str(d2)[:150])
        token2 = d2.get("token") or ""
        tenant2 = (d2.get("session") or {}).get("tenant") or ""

        check("两个手机号 → 不同租户",
              tenant2 and tenant2 != phone_sess.get("tenant"),
              f"{phone_sess.get('tenant')} vs {tenant2}")

        # 各自写一条数据，互相看不到
        st, _ = http("/api/knowledge/docs",
                     {"tenant": phone_sess.get("tenant"), "category": "product",
                      "key": "PHONE_A", "value": "A"},
                     token=phone_token)
        st, _ = http("/api/knowledge/docs",
                     {"tenant": tenant2, "category": "product",
                      "key": "PHONE_B", "value": "B"},
                     token=token2)

        st, d = http("/api/knowledge/docs?tenant=" + tenant2, token=phone_token)
        keys = [x.get("key") for x in (d.get("docs") or [])]
        check("⛔ A 读不到 B 的数据", "PHONE_B" not in keys, str(keys[:6]))
        check("A 能读到自己的数据", "PHONE_A" in keys, str(keys[:6]))

        st, d = http("/api/knowledge/docs?tenant=" + tenant2, token=token2)
        keys = [x.get("key") for x in (d.get("docs") or [])]
        check("B 能读到自己的数据", "PHONE_B" in keys, str(keys[:6]))
        check("⛔ B 读不到 A 的数据", "PHONE_A" not in keys, str(keys[:6]))

        # 越权：伪造 tenant 参数
        st, d = http("/api/knowledge/docs?tenant=" + tenant2, token=phone_token)
        keys = [x.get("key") for x in (d.get("docs") or [])]
        check("⛔ 伪造 tenant 参数无效（服务端强制覆盖）",
              "PHONE_B" not in keys, str(keys[:6]))

        # ══════════════════════════════════════════════════════
        section("⑤ 多登录方式互通（绑定到同一租户）")
        sys.path.insert(0, str(ROOT / "01_平台核心"))
        from auth_ext import get_ext_store
        ext = get_ext_store()
        rows = ext.list_identities()
        wx_row = next((r for r in rows if r["kind"] == "wechat"), None)
        check("微信身份已落库", wx_row is not None, str(rows[:3]))
        if wx_row:
            ext.unbind_identity("wechat", wx_row["subject"])
            ext.bind_identity("wechat", wx_row["subject"],
                              phone_sess["tenant"], "微信商家")
            # 重新用微信登录 → 应拿到同一个 tenant
            st, d = http("/api/auth/wechat/oauth", {"code": "mockcode_abc"})
            check("⭐ 微信登录拿到同一租户（与手机号互通）",
                  (d.get("session") or {}).get("tenant") == phone_sess["tenant"],
                  f"{(d.get('session') or {}).get('tenant')} vs "
                  f"{phone_sess['tenant']}")
            wx_token2 = d.get("token") or ""
            # 微信登录后应能看到手机号写的数据
            st, d = http("/api/knowledge/docs?tenant=x",
                         token=wx_token2)
            keys = [x.get("key") for x in (d.get("docs") or [])]
            check("⭐ 微信登录看到手机号写的同一份数据",
                  "PHONE_A" in keys, str(keys[:6]))

        # ══════════════════════════════════════════════════════
        section("⑥ 三种方式 token 同构 + 审计留痕")
        st, d = http("/api/auth/session", token=phone_token)
        check("手机号 token 能反查权威 tenant",
              d.get("authenticated") is True and
              d.get("tenant") == phone_sess["tenant"], str(d)[:150])
        st, d = http("/api/auth/session", token=wx_token)
        check("微信 token 能反查权威 tenant",
              d.get("authenticated") is True, str(d)[:150])

        # 密码登录仍可用（保留为备选）
        st, d = http("/api/auth/login",
                     {"username": "demo", "password": "demo1234"})
        check("⭐ 账号密码登录仍可用（备选保留）", d.get("ok") is True,
              str(d)[:150])

        # 审计留痕
        con = sqlite3.connect(str(db))
        con.row_factory = sqlite3.Row
        auds = [dict(r) for r in con.execute(
            "SELECT action, username FROM login_audit ORDER BY ts DESC "
            "LIMIT 40")]
        con.close()
        acts = [a["action"] for a in auds]
        check("审计记录了短信发送", "sms_send_ok" in acts, str(acts[:8]))
        check("审计记录了短信登录", "phone_login_ok" in acts, str(acts[:8]))
        check("审计记录了微信登录", "wechat_login_ok" in acts, str(acts[:8]))
        check("审计记录了失败尝试", any("fail" in a for a in acts),
              str(acts[:8]))

        # ══════════════════════════════════════════════════════
        section("⑦ 登录方式清单接口")
        st, d = http("/api/auth/methods")
        check("返回三种登录方式",
              len(d.get("methods") or []) == 3, str(d)[:200])
        ids = [m.get("id") for m in (d.get("methods") or [])]
        check("含 password / sms / wechat",
              set(ids) == {"password", "sms", "wechat"}, str(ids))

    finally:
        section("收尾")
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    print(f"\n{'=' * 64}")
    print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
    if FAIL:
        print("\n失败明细：")
        for n, d in FAIL:
            print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
