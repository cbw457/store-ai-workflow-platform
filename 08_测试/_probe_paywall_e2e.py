"""付费墙埋点端到端实测：真实触发拦截 → 检查 mc_paywall_log"""
import json
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8945"
MC_DB = Path("07_知识库/mission_control.sqlite")


def post(path, body):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def count_paywall():
    if not MC_DB.exists():
        return 0, []
    import sqlite3
    con = sqlite3.connect(str(MC_DB))
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute(
        "SELECT * FROM mc_paywall_log ORDER BY ts DESC LIMIT 20").fetchall()]
    con.close()
    return len(rows), rows


print("=== 埋点前 ===")
n0, _ = count_paywall()
print(f"已有记录: {n0}")

print("\n=== ① free 档买行业包（应 403）===")
c, r = post("/api/packs/showcase",
            {"action": "buy", "tenant": "T_PAYWALL_1",
             "pack_id": "pack.beauty"})
print(f"HTTP {c} → {r.get('error', '')[:50]}")

print("\n=== ② free 档试用行业包（应 403）===")
c, r = post("/api/packs/showcase",
            {"action": "buy", "tenant": "T_PAYWALL_2",
             "pack_id": "pack.catering", "trial": True})
print(f"HTTP {c} → {r.get('error', '')[:50]}")

print("\n=== ③ 绑定付费包（应 403）===")
c, r = post("/api/packs/own",
            {"action": "own", "tenant": "T_PAYWALL_3",
             "pack_id": "pack.beauty"})
print(f"HTTP {c} → {r.get('error', '')[:60]}")

print("\n=== 埋点后 ===")
n1, rows = count_paywall()
print(f"新增记录: {n1 - n0}（共 {n1}）")
for r in rows[:6]:
    print(f"  · {r['tenant']:<16} feat={r['feature']:<22} "
          f"src={r['source']:<20} {r['detail'][:40]}")

ok = (n1 - n0) >= 3
print(f"\n{'✅ 埋点已生效' if ok else '❌ 埋点未生效'}")
