"""底座写入本地复现"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from platform_base import BaseStore, get_base_store
from base_modules import MerchantProfile, AssetLibrary, QuickCommands

td = Path(__file__).resolve().parent / "_probe_base"
td.mkdir(exist_ok=True)
store = BaseStore(td / "base.sqlite")
mp = MerchantProfile(store)
try:
    r = mp.save("T1", {"shop_name": "老王水果店", "phone": "138"})
    print("save ok:", r)
except Exception as e:
    import traceback
    traceback.print_exc()
    print("SAVE FAILED:", type(e).__name__, e)

print()
try:
    al = AssetLibrary(store)
    a = al.add("T1", {"kind": "image", "title": "苹果图", "tags": ["水果"]})
    print("asset ok:", a)
except Exception as e:
    import traceback
    traceback.print_exc()

print()
try:
    qc = QuickCommands(store)
    c = qc.add("T1", {"label": "写团购", "text": "写文案"})
    print("quick ok:", c)
except Exception as e:
    import traceback
    traceback.print_exc()
store.close()
