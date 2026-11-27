"""订阅 · 试用 · 内推码 HTTP 实测"""
import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8945"


def post(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))
    except Exception as e:
        return 0, {"_err": f"{type(e).__name__}: {e}"}


T = "SUB_HTTP"
print("=== 1. 定价清单 ===")
code, r = post("/api/subscription", {"action": "pricing"})
print(f"   HTTP {code}")
print(f"   基础: {r['base']['price']} 元/月（试用 {r['base']['trial_days']} 天）")
print(f"   行业包数: {len(r['packs'])}，示例美业: "
      f"{[p for p in r['packs'] if p['id']=='pack.beauty']}")
print(f"   公式: {r['formula']}")
print(f"   示例: {r['example']}")

print("\n=== 2. 订阅基础套餐（试用）===")
code, r = post("/api/subscription", {"action": "subscribe", "tenant": T,
                                     "plan": "basic", "trial": True})
print(f"   HTTP {code} → ok={r.get('ok')} 价格={r.get('price')} "
      f"试用截止={bool(r.get('trial_until'))}")

print("\n=== 3. 我的订阅 ===")
code, r = post("/api/subscription", {"action": "my", "tenant": T})
s = r.get("subscription") or {}
print(f"   HTTP {code} → 套餐={s.get('plan')} 试用中={s.get('trial_active')} "
      f"剩余={s.get('trial_days_left')} 天 总价={s.get('total_price')}")

print("\n=== 4. 订阅美业包（单独试用）===")
code, r = post("/api/subscription", {"action": "subscribe_pack",
                                     "tenant": T, "pack_id": "pack.beauty",
                                     "trial": True})
print(f"   HTTP {code} → 价格={r.get('price')} 试用={bool(r.get('trial_until'))}")

print("\n=== 5. 报价（基础 29 + 美业 10 = 39）===")
code, r = post("/api/subscription", {"action": "quote", "tenant": T})
print(f"   HTTP {code} → 基础={r['base_price']} 已购={r['current_packs']} "
      f"总价={r['total']} {r['currency']}/{r['unit']}")

print("\n=== 6. ⛔ 内推码签发（无平台授权应拒绝）===")
code, r = post("/api/subscription", {"action": "issue_code"})
print(f"   HTTP {code} → {r.get('error')}")

print("\n=== 7. 内推码签发（有平台授权）===")
code, r = post("/api/subscription", {"action": "issue_code",
                                     "platform_auth": True,
                                     "note": "首发体验"})
invite = r.get("code")
print(f"   HTTP {code} → 码={invite} 今日={r.get('day')}")

print("\n=== 8. 兑换内推码（解锁全能力 7 天）===")
code, r = post("/api/subscription", {"action": "redeem", "tenant": "INV_USER",
                                     "code": invite})
print(f"   HTTP {code} → {r.get('message') or r.get('error')}")
code, r = post("/api/subscription", {"action": "my", "tenant": "INV_USER"})
s = r.get("subscription") or {}
print(f"   → 套餐={s.get('plan')} 试用={s.get('trial_active')} "
      f"剩余={s.get('trial_days_left')} 天")

print("\n=== 9. ⛔ 同一账号不能重复用邀请码 ===")
code, r = post("/api/subscription", {"action": "redeem", "tenant": "INV_USER",
                                     "code": invite})
print(f"   HTTP {code} → {r.get('error')}")

print("\n=== 10. ⛔ 无效码 ===")
code, r = post("/api/subscription", {"action": "redeem", "tenant": "X2",
                                     "code": "BADCODE1"})
print(f"   HTTP {code} → {r.get('error')}")
