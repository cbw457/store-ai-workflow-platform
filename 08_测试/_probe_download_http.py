"""
下载链路 HTTP 层实测（2026-11-25）
====================================

用例：
  ① 正常令牌 → 200 + 内容正确
  ② 错误令牌 → 403
  ③ 过期令牌 → 410
  ④ 无令牌 → 403
  ⑤ 包名不匹配 → 403
  ⑥ 路径穿越 → 400/403
  ⑦ 下载要留审计

用法：python 08_测试/_probe_download_http.py
"""

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "01_平台核心"))

BASE = "http://127.0.0.1:8950"
KEY = "test_mc_key_2026"

import delivery   # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def get(path):
    # ⛔ 客户端也要正确编码（中文包名）
    #   urllib 不会自动编码 → 必须自己 quote（保留 / 与 ? 结构）
    #   → 只编码路径段，不动 query
    if "?" in path:
        _p, _q = path.split("?", 1)
        _p = urllib.parse.quote(_p, safe="/")
        path = _p + "?" + _q
    else:
        path = urllib.parse.quote(path, safe="/")
    req = urllib.request.Request(BASE + path)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, str(e).encode()


def post(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, headers={
        "Content-Type": "application/json", "X-MC-Key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


# ── 准备：发布一个包 ──
print("=== 准备：发布交付包 ===")
pkgs = sorted(Path("07_知识库").glob("版本交付包_*.zip"),
              key=lambda p: -p.stat().st_mtime)
if not pkgs:
    print("  ❌ 没有交付包可测")
    sys.exit(1)
st, r = post("/api/mc/delivery_publish",
             {"action": "publish", "package": pkgs[0].name,
              "target": "客户HTTP", "note": "HTTP 实测"})
print(f"  发布: {st} {str(r)[:120]}")
if not r.get("ok"):
    sys.exit(1)
pkg = r["package"]
tok = r["token"]
exp_tok = delivery.make_token(pkg, target="客户HTTP",
                               expires_at=time.time() - 60)

print(f"\n=== ① 正常令牌（期望 200）===")
st, body = get(f"/download/{pkg}?token={tok}")
check("① 正常令牌 → 200", st == 200, f"实际 {st} · {body[:120]}")
check("① 返回的是 zip",
      body[:2] == b"PK", str(body[:8]))
check("① 内容非空", len(body) > 1000, str(len(body)))

print(f"\n=== ② 错误令牌（期望 403）===")
st, body = get(f"/download/{pkg}?token=bogus.token.here")
check("② 错误令牌 → 403", st == 403, f"实际 {st} · {body[:120]}")

print(f"\n=== ③ 过期令牌（期望 410）===")
st, body = get(f"/download/{pkg}?token={exp_tok}")
check("③ 过期令牌 → 410", st == 410, f"实际 {st} · {body[:120]}")

print(f"\n=== ④ 无令牌（期望 403）===")
st, body = get(f"/download/{pkg}")
check("④ 无令牌 → 403", st == 403, f"实际 {st} · {body[:120]}")

print(f"\n=== ⑤ 包名不匹配（期望 403）===")
st, body = get(f"/download/别的包.zip?token={tok}")
check("⑤ 包名不匹配 → 403", st == 403, f"实际 {st} · {body[:120]}")

print(f"\n=== ⑥ 路径穿越（期望 400/403）===")
st, body = get(f"/download/..%2f..%2fetc%2fpasswd?token={tok}")
check("⑥ 路径穿越被拒", st in (400, 403, 404), f"实际 {st}")

print(f"\n=== ⑦ 下载留审计 ===")
st, r = post("/api/mc/audit", {"limit": 50})
log = (r or {}).get("log") or []
check("⑦ 下载动作有审计记录",
      any(a.get("action") == "download_package" for a in log),
      str([a.get("action") for a in log])[:140])

print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
