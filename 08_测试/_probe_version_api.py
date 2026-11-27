"""版本同步 HTTP 实测"""
import json
import urllib.error
import urllib.request
from pathlib import Path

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


print("=== 1. 状态（版本单元清单）===")
code, r = post("/api/version", {"action": "status"})
print(f"   HTTP {code}")
print(f"   当前模式: {r.get('installed', {}).get('policy')}")
units = r.get("installed", {}).get("units") or []
print(f"   单元数: {len(units)}")
for u in units[:5]:
    print(f"     {u['key']:20} v{u['version']:8} {u['kind']}")

print("\n=== 2. 策略：默认仅提示 ===")
code, r = post("/api/version", {"action": "policy"})
print(f"   HTTP {code} → policy={r.get('policy')} allowed={r.get('allowed')}")

print("\n=== 3. ⛔ 设 auto 应被拒 ===")
code, r = post("/api/version", {"action": "policy", "policy": "auto"})
print(f"   HTTP {code} → {r.get('error')}")

print("\n=== 4. 发布远端版本（平台方推）===")
code, r = post("/api/version", {"action": "publish",
                                "unit_key": "pack.retail",
                                "version": "0.2.0",
                                "notes": "零售包增强"})
print(f"   HTTP {code} → {r}")

print("\n=== 5. 检查更新（notify 档 → 只提示）===")
code, r = post("/api/version", {"action": "status"})
items = (r.get("updates") or {}).get("items") or []
upd = [i for i in items if i["newer"]]
print(f"   可更新数: {len(upd)}")
for i in upd:
    print(f"     {i['key']}: {i['local_version']} → {i['remote_version']}")
    print(f"       can_download={i['can_download']} can_update={i['can_update']}")

print("\n=== 6. 切到 notify_download → 可下载不可更新 ===")
post("/api/version", {"action": "policy", "policy": "notify_download"})
code, r = post("/api/version", {"action": "status"})
i = [x for x in (r.get("updates") or {}).get("items") or []
     if x["key"] == "pack.retail"][0]
print(f"   can_download={i['can_download']} can_update={i['can_update']}")

print("\n=== 7. 切到 manual → 可一键更新 ===")
post("/api/version", {"action": "policy", "policy": "manual"})
code, r = post("/api/version", {"action": "status"})
i = [x for x in (r.get("updates") or {}).get("items") or []
     if x["key"] == "pack.retail"][0]
print(f"   can_download={i['can_download']} can_update={i['can_update']}")

print("\n=== 8. 构建交付包 + 校验 ===")
code, r = post("/api/version", {"action": "build_package"})
print(f"   HTTP {code} → 文件数={r.get('file_count')} 单元={len(r.get('units') or [])}")
print(f"   路径: {Path(r.get('path', '')).name}")
code, v = post("/api/version", {"action": "verify_package",
                                "path": r.get("path")})
print(f"   校验: ok={v.get('ok')}")
for c in (v.get("checks") or []):
    print(f"     {'✅' if c['ok'] else '❌'} {c['name']}")

print("\n=== 9. 更新历史 ===")
code, h = post("/api/version", {"action": "history", "limit": 5})
print(f"   历史条数: {len(h.get('history') or [])}")

print("\n=== 10. ⛔ 未知单元应被拒 ===")
code, r = post("/api/version", {"action": "publish",
                                "unit_key": "not_exist",
                                "version": "1.0.0"})
print(f"   HTTP {code} → {r.get('error')}")

print("\n=== 11. 恢复默认（仅提示）===")
code, r = post("/api/version", {"action": "policy", "policy": "notify"})
print(f"   HTTP {code} → policy={r.get('policy')}")
