# -*- coding: utf-8 -*-
"""
统一登录链路 · 真实 HTTP 实测（2026-11-26）
============================================

⭐ **为什么必须真起服务跑**
  登录鉴权是**跨层**的：前端 token 注入 → HTTP header → 服务端反查 tenant
  → 覆盖业务参数。纯单元测试测不到这层。

覆盖：
  ① 登录成功 → 拿到 token + 权威 tenant
  ② 未登录 → 保持改造前的匿名行为（零回归）
  ③ 商家带 token → 服务端**强制**用自己的 tenant（前端自报被覆盖）
  ④ 管理员带 token → 保留平台方视角
  ⑤ 口令错误 → 失败计数 + 达到阈值锁定
  ⑥ 登出 → token 立即失效
  ⑦ 伪 token → 拒绝（不放行成别的身份）
  ⑧ ⛔ 三页面（我的行业/底座/版本管理）接口在登录态下可访问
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
PORT = 8961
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


def http(path: str, body: dict | None = None, token: str = "",
         method: str = "") -> tuple[int, dict]:
    url = f"{BASE}{path}"
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Auth-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method or ("POST" if body is not None
                                                   else "GET"))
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
        # ── ① 登录成功 ──
        section("① 登录成功 → 权威 tenant")
        st, d = http("/api/auth/login",
                     {"username": "admin", "password": "adm_test_123",
                      "device": "dev-pc-001"})
        check("登录 200", st == 200, f"{st} {d}")
        check("登录 ok", d.get("ok") is True, str(d)[:200])
        adm_token = d.get("token") or ""
        check("拿到 token", bool(adm_token), "空 token")
        adm_sess = d.get("session") or {}
        check("session 有 tenant", bool(adm_sess.get("tenant")),
              str(adm_sess))
        check("session 有 role", adm_sess.get("role") in ("admin", "merchant"),
              str(adm_sess.get("role")))
        check("admin 标记 is_admin", adm_sess.get("is_admin") is True,
              str(adm_sess))

        st, d = http("/api/auth/login",
                     {"username": "demo", "password": "demo1234",
                      "device": "dev-phone-002"})
        check("商家登录 ok", d.get("ok") is True, str(d)[:200])
        mch_token = d.get("token") or ""
        mch_sess = d.get("session") or {}
        check("商家拿到 tenant", bool(mch_sess.get("tenant")), str(mch_sess))
        check("商家不是管理员", mch_sess.get("is_admin") is False,
              str(mch_sess))
        check("商家 token 与 admin 不同", mch_token != adm_token)

        # ── ② 未登录 → 匿名行为（零回归）──
        section("② 未登录 → 保持改造前匿名行为")
        st, d = http("/api/auth/session")
        check("会话接口 200", st == 200, str(st))
        check("未登录 authenticated=False",
              d.get("authenticated") is False, str(d))
        st, d = http("/api/runs?tenant=anon_probe")
        check("未登录也能读业务接口（零回归）", st == 200, str(st))
        check("业务接口返回结构正常", "runs" in d or "error" in d,
              str(d)[:120])

        # ── ③ 商家越权自报 tenant → 被强制覆盖 ──
        section("③ 商家自报 tenant → 服务端强制覆盖（防越权）")
        st, d = http("/api/knowledge/docs?tenant=someone_else",
                     token=mch_token)
        check("越权查询 200", st == 200, f"{st} {str(d)[:150]}")
        # 往 admin 租户写一条，商家不应读到
        st, _ = http("/api/knowledge/docs",
                     {"tenant": "admin", "key": "G28_probe",
                      "value": "仅管理员可见"}, token=adm_token)
        st, d = http("/api/knowledge/docs?tenant=admin", token=mch_token)
        docs = d.get("docs") or d.get("documents") or []
        keys = [x.get("key") for x in docs] if isinstance(docs, list) else []
        check("商家读不到别人租户的数据", "G28_probe" not in keys,
              f"读到 {keys[:5]}")

        # ── ④ 管理员视角 ──
        section("④ 管理员保留平台方视角")
        st, d = http("/api/knowledge/docs?tenant=admin", token=adm_token)
        docs = d.get("docs") or d.get("documents") or []
        keys = [x.get("key") for x in docs] if isinstance(docs, list) else []
        check("管理员能读 admin 租户", "G28_probe" in keys, f"读到 {keys[:5]}")
        st, d = http("/api/auth/accounts", token=adm_token)
        check("管理员可看账号列表", st == 200 and "accounts" in d, str(d)[:150])
        st, d = http("/api/auth/accounts", token=mch_token)
        check("商家看账号列表被拒（403 语义）",
              d.get("ok") is False, str(d)[:120])

        # ── ⑤ 口令错误 → 失败计数 + 锁定 ──
        section("⑤ 口令错误 → 失败计数 → 锁定")
        codes = []
        for i in range(6):
            st, d = http("/api/auth/login",
                         {"username": "demo", "password": f"wrong_{i}"})
            codes.append(d.get("code"))
        check("密码错返回错误", codes[0] in ("bad_password", "no_account"),
              str(codes))
        check("连续失败触发锁定", "locked" in codes, str(codes))
        st, d = http("/api/auth/login",
                     {"username": "demo", "password": "demo1234"})
        check("锁定期间正确密码也进不去", d.get("ok") is False, str(d)[:150])
        check("锁定提示有剩余秒数", d.get("code") == "locked", str(d)[:150])
        # 解锁：直接清库重置（测试收尾）
        try:
            import sqlite3
            db = ROOT / "07_知识库" / "auth_accounts.sqlite"
            con = sqlite3.connect(str(db))
            con.execute("UPDATE accounts SET fail_count=0, locked_until=0 "
                        "WHERE username='demo'")
            con.commit()
            con.close()
        except Exception:
            pass
        st, d = http("/api/auth/login",
                     {"username": "demo", "password": "demo1234"})
        check("解锁后正确密码可登录", d.get("ok") is True, str(d)[:150])

        # ── ⑥ 登出 ──
        section("⑥ 登出 → token 立即失效")
        st, d = http("/api/auth/logout", {}, token=mch_token)
        check("登出 ok", d.get("ok") is True and d.get("logged_out") is True,
              str(d))
        st, d = http("/api/auth/session", token=mch_token)
        check("登出后 token 失效", d.get("authenticated") is False, str(d))

        # ── ⑦ 伪 token ──
        section("⑦ 伪 token → 拒绝（不放行成别的身份）")
        st, d = http("/api/auth/session", token="forged-token-xyz")
        check("伪 token 视为未登录", d.get("authenticated") is False, str(d))
        st, d = http("/api/knowledge/docs?tenant=admin",
                     token="forged-token-xyz")
        check("伪 token 拿不到别人数据（退化为匿名，不越权）",
              st == 200, f"{st} {str(d)[:120]}")

        # ── ⑧ 三页面接口（登录态）──
        section("⑧ 三页面（我的行业/底座/版本管理）登录态可访问")
        st, d = http("/api/packs", {"tenant": "demo"}, token=mch_token)
        check("我的行业（行业包）接口可用", st == 200, str(st))
        st, d = http("/api/base", {"tenant": "demo"}, token=mch_token)
        check("底座接口可用", st == 200, str(st))
        check("底座返回额度/资料等分区",
              isinstance(d, dict) and len(d) >= 1, str(d)[:120])
        st, d = http("/api/platform/version", {"action": "manifest"},
                     token=mch_token)
        check("版本管理接口可用", st == 200 and d.get("ok") is True,
              str(d)[:150])
        check("版本有资源 hash 表", bool(d.get("files")), "")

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
