"""快照列表 + 恢复 HTTP 实测（商家端真实路径）"""
import json
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8945"
DB_DIR = "07_知识库"


def post(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


print("=== ① 快照列表（显式 db_dir）===")
c, r = post("/api/version", {"action": "snapshots", "db_dir": DB_DIR})
check("① 列表接口 200", c == 200, str(c))
snaps = (r or {}).get("snapshots") or []
check("① 返回快照列表", isinstance(snaps, list), str(type(snaps)))
print(f"   快照数: {len(snaps)}")
for s in snaps[:3]:
    print(f"   · {s['name']}  v{s['version']}  {s['size']}B  "
          f"{s['created_at']}")

print("\n=== ② 不传 db_dir（应 400）===")
c, r = post("/api/version", {"action": "snapshots"})
check("② 不传 db_dir → 400", c == 400, f"实际 {c} · {str(r)[:80]}")
check("② 错误提示说清原因",
      "db_dir" in (r.get("error") or ""), str(r.get("error")))

print("\n=== ③ 非法 db_dir（应 400）===")
c, r = post("/api/version", {"action": "snapshots", "db_dir": "不存在/的/目录"})
check("③ 非法 db_dir → 400", c == 400, f"实际 {c} · {str(r)[:80]}")

print("\n=== ④ 恢复：不传 overwrite（应 409/400）===")
if snaps:
    name = snaps[0]["name"]
    c, r = post("/api/version", {
        "action": "snapshot_restore", "db_dir": DB_DIR,
        "snapshot": name})
    check("④ 默认不覆盖被拒", c in (400, 409),
          f"实际 {c} · {str(r)[:100]}")
    check("④ 拒绝原因说清",
          "overwrite" in (r.get("error") or ""), str(r.get("error")))

    print("\n=== ⑤ 恢复：显式 overwrite=True ===")
    c, r = post("/api/version", {
        "action": "snapshot_restore", "db_dir": DB_DIR,
        "snapshot": name, "overwrite": True})
    check("⑤ 显式 overwrite 可恢复", c == 200 and r.get("ok") is True,
          f"实际 {c} · {str(r)[:120]}")
    print(f"   恢复: {r.get('restored')}")

    print("\n=== ⑥ 恢复写审计 ===")
    c, r = post("/api/mc/audit", {"limit": 20}) if False else (0, {})
    # 审计在中控库，直接读
    import sqlite3
    con = sqlite3.connect("07_知识库/mission_control.sqlite")
    con.row_factory = sqlite3.Row
    rows = [dict(x) for x in con.execute(
        "SELECT * FROM mc_audit WHERE action='restore_business_snapshot' "
        "ORDER BY ts DESC LIMIT 5").fetchall()]
    con.close()
    check("⑥ 恢复有审计记录", len(rows) >= 1, str(len(rows)))
    if rows:
        print(f"   审计: {rows[0]['action']} target={rows[0]['target']}")
        print(f"        {rows[0]['detail'][:80]}")
else:
    print("  ⚠️ 没有快照可测")

print(f"\n通过 {len(PASS)}  失败 {len(FAIL)}")
for n, d in FAIL:
    print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
