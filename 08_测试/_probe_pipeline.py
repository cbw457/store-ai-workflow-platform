import sys, json, sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from ops_stats import _agent_pipeline_caps
from router import get_catalog

cat = get_catalog()
print("=== 智能体 pipeline 能力集 ===")
for a in ("groupon", "copy_only", "daily_ops", "import_ops"):
    print(f"  {a:12} {sorted(_agent_pipeline_caps(a))}")
print()

con = sqlite3.connect(str(ROOT / "07_知识库" / "platform.sqlite"))
con.row_factory = sqlite3.Row
rows = con.execute("SELECT payload FROM agent_runs").fetchall()

amap = {}
for it in cat.all():
    if it.agent:
        amap.setdefault(it.agent, []).append(it.id)

for r in rows:
    p = json.loads(r["payload"] or "{}")
    if p.get("agent_id") != "groupon":
        continue
    caps = {s.get("capability") for s in (p.get("steps") or [])}
    caps.discard("")
    pc = _agent_pipeline_caps("groupon")
    print("实际执行能力:", sorted(caps))
    print("pipeline 能力:", sorted(pc))
    print("交集数量:", len(caps & pc))
    print("groupon 的候选服务:", amap.get("groupon"))
    for s2 in amap.get("groupon", []):
        it2 = cat.get(s2)
        pc2 = _agent_pipeline_caps(it2.agent or "groupon")
        print(f"   {s2:20} agent={it2.agent:12} ov={len(caps & pc2)}")
    break
