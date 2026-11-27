"""底座写入 HTTP 实测（Python 发请求，避开 shell 中文编码问题）"""
import json
import urllib.request

BASE = "http://127.0.0.1:8945/api/base"


def post(body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"_http": e.code, **json.loads(e.read().decode("utf-8"))}
    except Exception as e:
        return {"_err": f"{type(e).__name__}: {e}"}


print("=== 1. 存商家资料（中文）===")
r = post({"action": "profile", "op": "save", "tenant": "demo1",
          "data": {"shop_name": "老王水果店", "phone": "1380000",
                   "category": "生鲜"}})
print("  ", json.dumps(r, ensure_ascii=False)[:200])

print("\n=== 2. 读回 ===")
r = post({"action": "profile", "tenant": "demo1"})
p = r.get("profile") or {}
print("  ", p.get("shop_name"), "|", p.get("phone"), "|", p.get("category"))

print("\n=== 3. 加快捷指令 ===")
r = post({"action": "quick", "op": "add", "tenant": "demo1",
          "data": {"label": "写团购", "text": "给我红富士写条团购文案"}})
print("  ", json.dumps(r, ensure_ascii=False)[:200])
cid = (r.get("cmd") or {}).get("id")

print("\n=== 4. 置顶 ===")
r = post({"action": "quick", "op": "pin", "tenant": "demo1", "id": cid,
          "pinned": True})
print("  ", json.dumps(r, ensure_ascii=False)[:150])

print("\n=== 5. 列快捷指令 ===")
r = post({"action": "quick", "tenant": "demo1"})
print("  ", json.dumps(r.get("commands"), ensure_ascii=False)[:220])

print("\n=== 6. 加素材 ===")
r = post({"action": "assets", "op": "add", "tenant": "demo1",
          "data": {"kind": "image", "title": "苹果主图", "tags": ["水果", "团购"]}})
print("  ", json.dumps(r, ensure_ascii=False)[:200])

print("\n=== 7. 素材统计 ===")
r = post({"action": "assets", "tenant": "demo1"})
print("  ", json.dumps(r.get("stats"), ensure_ascii=False))

print("\n=== 8. 租户隔离（T2 应看不到 demo1 的数据）===")
r = post({"action": "profile", "tenant": "demo2"})
p = r.get("profile") or {}
print("   T2 读回:", repr(p.get("shop_name")), "exists:", p.get("exists"))
r = post({"action": "quick", "tenant": "demo2"})
print("   T2 快捷指令数:", len(r.get("commands") or []))

print("\n=== 9. 非法素材类型（应 400）===")
r = post({"action": "assets", "op": "add", "tenant": "demo1",
          "data": {"kind": "exe", "title": "x"}})
print("  ", json.dumps(r, ensure_ascii=False)[:150])

print("\n=== 10. 帮助中心 ===")
r = post({"action": "help", "scene": "packs"})
print("  ", json.dumps(r.get("help"), ensure_ascii=False)[:200])
r = post({"action": "help", "scene": "不存在的场景"})
print("   兜底:", (r.get("help") or {}).get("is_fallback"))
