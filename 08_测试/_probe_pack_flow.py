"""行业包前端契约 + 付费墙正向验证"""
import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8945"


def post(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))
    except Exception as e:
        return 0, {"_err": str(e)}


T = "A4_FRONTEND"
print("=== 1. 默认 free 档 → 开通美业（应被付费墙拒绝）===")
code, r = post("/api/packs/own", {"tenant": T, "pack_id": "pack.beauty"})
print(f"   HTTP {code} → {r.get('error')}")
print(f"   need_upgrade={r.get('need_upgrade')} requires={r.get('requires')}")

print("\n=== 2. 升到 chain 档（含全部包权益）===")
code, r = post("/api/billing/plan", {"tenant": T, "plan": "chain"})
print(f"   HTTP {code} → plan={r.get('snapshot', {}).get('plan_name')}")

print("\n=== 3. 再开通美业（应成功）===")
code, r = post("/api/packs/own", {"tenant": T, "pack_id": "pack.beauty"})
print(f"   HTTP {code} → ok={r.get('ok')} pack={r.get('pack', {}).get('name')}")

print("\n=== 4. GET /api/packs 看 owned ===")
import urllib.parse
with urllib.request.urlopen(
        BASE + "/api/packs?tenant=" + T, timeout=30) as resp:
    d = json.loads(resp.read().decode("utf-8"))
print("   owned =", d.get("owned"))
print("   美业条目的 bound_to_me =",
      [c["bound_to_me"] for c in d["catalog"] if c["id"] == "pack.beauty"])

print("\n=== 5. 推荐技能（开通后）===")
code, r = post("/api/packs", {"action": "recommend", "pack_id": "pack.beauty",
                               "tenant": T})
print("   技能:", [s["name"] for s in (r.get("services") or [])][:3])

print("\n=== 6. 停用美业 ===")
code, r = post("/api/packs/own", {"tenant": T, "pack_id": "pack.beauty",
                                   "action": "unown"})
print(f"   HTTP {code} → {r}")

print("\n=== 7. 停用后 owned 应清空 ===")
with urllib.request.urlopen(
        BASE + "/api/packs?tenant=" + T, timeout=30) as resp:
    d2 = json.loads(resp.read().decode("utf-8"))
print("   owned =", d2.get("owned"))

print("\n=== 8. 租户隔离：别的租户看不到 ===")
with urllib.request.urlopen(
        BASE + "/api/packs?tenant=OTHER_T", timeout=30) as resp:
    d3 = json.loads(resp.read().decode("utf-8"))
print("   OTHER_T owned =", d3.get("owned"))
