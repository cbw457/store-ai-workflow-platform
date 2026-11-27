"""行业包挂载全链路实测"""
import json
import subprocess
import sys
import time

BASE = "http://127.0.0.1:8945"


def post(path, body, t=120):
    cmd = ("curl -s -m 100 -X POST " + BASE + path +
           ' -H "Content-Type: application/json" -d ' +
           json.dumps(json.dumps(body, ensure_ascii=False)))
    return subprocess.run(cmd, shell=True, capture_output=True,
                          text=True, timeout=t).stdout


def get(path, t=60):
    return subprocess.run(f"curl -s -m 50 '{BASE}{path}'", shell=True,
                          capture_output=True, text=True, timeout=t).stdout


print("health:", get("/api/health"))
print()
print("=== 1. GET /api/packs (front-end contract) ===")
pk = json.loads(get("/api/packs?tenant=demo1"))
print("  catalog:", len(pk.get("catalog") or []))
print("  owned:", pk.get("owned"))
c0 = (pk.get("catalog") or [{}])[0]
print("  first:", {k: c0.get(k) for k in ("id", "name", "icon", "demo",
                                          "state", "provides")})
print()
print("=== 2. bind (paywall) ===")
r = json.loads(post("/api/packs/own", {"tenant": "demo1",
                                       "pack_id": "pack.beauty"}))
print("  ", json.dumps(r, ensure_ascii=False)[:240])
print()
print("=== 3. owned after bind ===")
pk2 = json.loads(get("/api/packs?tenant=demo1"))
print("  owned:", pk2.get("owned"))
print()
print("=== 4. recommendations ===")
rec = json.loads(post("/api/packs", {"action": "recommend",
                                     "pack_id": "pack.beauty",
                                     "tenant": "demo1"}))
print("  services:", json.dumps(rec.get("services") or [],
                                 ensure_ascii=False)[:320])
print("  templates:", json.dumps(rec.get("templates") or [],
                                  ensure_ascii=False)[:200])
print()
print("=== 5. unbind ===")
u = json.loads(post("/api/packs/own", {"tenant": "demo1",
                                       "pack_id": "pack.beauty",
                                       "action": "unown"}))
print("  ", json.dumps(u, ensure_ascii=False)[:160])
print()
print("=== 6. stats ===")
st = json.loads(post("/api/packs", {"action": "stats"}))
print("  ", {k: v for k, v in st.items() if k != "packs"})
