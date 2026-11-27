"""行业包挂载扫描诊断"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from pack_mount import PackMount

m = PackMount(Path(__file__).resolve().parent / "_probe_pack.sqlite")
packs = m.list_packs()
print(f"扫描到 {len(packs)} 个包：")
for p in packs:
    print(f"  {p['id']:26} {p['icon']} {p['name'][:18]:20} "
          f"demo={p['demo']!s:5} state={p['state']:10} "
          f"provides={len(p['provides'])} feat={p['requires']}")
print()
print("示范包（美业/餐饮/零售）：")
for p in packs:
    if p["demo"]:
        print(f"  ✅ {p['id']} → {p['provides'][:5]}")
print()
st = m.stats()
print("统计:", {k: v for k, v in st.items() if k != "packs"})
m.close()
