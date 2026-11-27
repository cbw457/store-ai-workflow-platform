# -*- coding: utf-8 -*-
"""
下载链路 HTTP 端到端测试（纳入回归）
=========================================

⛔ **需要中控服务在跑**（端口 8950）
  未跑时**跳过**而不是失败（不阻塞本地回归）
  → 但会明确打印"跳过"，避免假装通过

覆盖：
  ① 正常令牌 → 200 + 内容正确（PK 头 + 大小）
  ② 错误令牌 → 403
  ③ 过期令牌 → 410
  ④ 无令牌 → 403
  ⑤ 包名不匹配 → 403
  ⑥ 路径穿越 → 拒绝
  ⑦ 下载留审计
  ⑧ 中文包名 / 中文目标客户（base64url 令牌）可用

用法：python 08_测试/test_download_http.py
"""

from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

BASE = "http://127.0.0.1:8950"
KEY = os.environ.get("MC_PLATFORM_KEY", "test_mc_key_2026")

PASS, FAIL, SKIP = [], [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def skip(name, reason=""):
    SKIP.append(name)
    print(f"  ⏭️ {name}" + (f"（{reason}）" if reason else ""))


def _port_open() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 8950), timeout=2):
            return True
    except Exception:
        return False


def _get(path):
    if "?" in path:
        _p, _q = path.split("?", 1)
        _p = urllib.parse.quote(_p, safe="/")
        path = _p + "?" + _q
    else:
        path = urllib.parse.quote(path, safe="/")
    req = urllib.request.Request(BASE + path)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)
    except Exception as e:
        return 0, str(e).encode(), {}


def _post(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, headers={
        "Content-Type": "application/json", "X-MC-Key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


# ── 服务未起 → 跳过（不阻塞回归）──
if not _port_open():
    print("⏭️ 中控服务未启动（8950）—— 下载 HTTP 层测试跳过")
    print("   启动方式：MC_PLATFORM_KEY=<key> python 09_中控后台/server.py")
    print(f"\n通过 {len(PASS)}  失败 {len(FAIL)}  跳过 {len(SKIP)}")
    sys.exit(0)

import delivery   # noqa: E402

print("── 下载链路 HTTP 实测 ──")

# ── 发布一个包 ──
pkgs = sorted((ROOT / "07_知识库").glob("版本交付包_*.zip"),
              key=lambda p: -p.stat().st_mtime)
if not pkgs:
    skip("准备交付包", "没有可用交付包")
    print(f"\n通过 {len(PASS)}  失败 {len(FAIL)}  跳过 {len(SKIP)}")
    sys.exit(0)

st, r = _post("/api/mc/delivery_publish",
               {"action": "publish", "package": pkgs[0].name,
                "target": "客户中文名", "note": "HTTP 回归"})
check("发布交付包成功", r.get("ok") is True, str(r)[:120])
if not r.get("ok"):
    print(f"\n通过 {len(PASS)}  失败 {len(FAIL)}")
    sys.exit(1)

pkg = r["package"]
tok = r["token"]
check("⭐ 令牌是纯 ASCII（可放 URL）", tok.isascii(), tok)
exp_tok = delivery.make_token(pkg, target="客户中文名",
                               expires_at=time.time() - 60)

# ① 正常令牌
st, body, hdr = _get(f"/download/{pkg}?token={tok}")
check("① 正常令牌 → 200", st == 200, f"实际 {st} · {body[:80]}")
check("① 返回 zip（PK 头）", body[:2] == b"PK", str(body[:8]))
check("① 大小与包一致", len(body) == r.get("size"),
      f"{len(body)} vs {r.get('size')}")
check("⭐ Content-Disposition 用 RFC5987 编码",
      "filename*=UTF-8''" in (hdr.get("Content-Disposition") or ""),
      str(hdr.get("Content-Disposition"))[:80])

# ② 错误令牌
st, body, _ = _get(f"/download/{pkg}?token=bogus.token.here")
check("② 错误令牌 → 403", st == 403, f"实际 {st}")

# ③ 过期令牌
st, body, _ = _get(f"/download/{pkg}?token={exp_tok}")
check("③ 过期令牌 → 410", st == 410, f"实际 {st}")
check("③ 过期提示是人话", "过期" in body.decode("utf-8", "ignore"),
      body[:80].decode("utf-8", "ignore"))

# ④ 无令牌
st, body, _ = _get(f"/download/{pkg}")
check("④ 无令牌 → 403", st == 403, f"实际 {st}")

# ⑤ 包名不匹配
st, body, _ = _get(f"/download/别的包.zip?token={tok}")
check("⑤ 包名不匹配 → 403", st == 403, f"实际 {st}")

# ⑥ 路径穿越
st, body, _ = _get(f"/download/..%2f..%2f..%2fwindows%2fwin.ini?token={tok}")
check("⑥ 路径穿越被拒", st in (400, 403, 404), f"实际 {st}")

# ⑦ 下载留审计
st, r2 = _post("/api/mc/audit", {"limit": 60})
log = (r2 or {}).get("log") or []
check("⑦ 下载有审计记录",
      any(a.get("action") == "download_package" for a in log),
      str([a.get("action") for a in log])[:120])

# ⑧ 中文目标客户令牌可解码回原文
c = delivery.check_token(tok, package=pkg)
check("⑧ 中文目标客户解码正确",
      c.get("ok") is True and c.get("target") == "客户中文名",
      str(c))

print(f"\n通过 {len(PASS)}  失败 {len(FAIL)}  跳过 {len(SKIP)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
