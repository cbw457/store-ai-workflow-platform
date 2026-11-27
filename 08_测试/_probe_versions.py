"""版本单元扫描诊断"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from version_sync import VersionSync

vs = VersionSync(Path(__file__).resolve().parent / "_probe_sync.sqlite")
units = vs.units()
print(f"扫描到 {len(units)} 个版本单元：")
for u in units:
    print(f"  {u.key:22} {u.kind:14} v{u.version:10} "
          f"files={len(u.files):3} policy={u.policy}")
print()
inst = vs.installed()
print("已装清单:", [(i["key"], i["version"], i["registered"])
                    for i in inst["units"]][:6])
print()
print("检查更新:", vs.check_updates()["update_count"], "个可更新")
vs.close()
