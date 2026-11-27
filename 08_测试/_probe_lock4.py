"""call 后立即删，能不能删"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from tool_dispatch import ToolDispatcher, ToolSpec


def try_del(tag, db):
    try:
        os.unlink(str(db))
        print(f"  {tag}: ✅ 可删")
        return True
    except Exception as e:
        print(f"  {tag}: ❌ {str(e)[:50]}")
        return False


print("=== A. call 正常实现 ===")
with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "a.sqlite"
    d = ToolDispatcher(db)
    d.register(ToolSpec(name="t"))
    d.slot("t", lambda req: {"v": 1})
    d.call("t", {}, tenant="T1")
    d.close()
    try_del("立即", db)

print("=== B. call 超时实现 ===")
with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "b.sqlite"
    d = ToolDispatcher(db)
    d.register(ToolSpec(name="s", timeout=0.3))
    d.slot("s", lambda req: (time.sleep(2), "x")[1])
    d.call("s", {}, tenant="T1")
    d.close()
    try_del("立即", db)
    time.sleep(2.5)
    try_del("等2.5s后", db)

print("=== C. 线程局部是否每线程独立 ===")
import threading
seen = []


def probe():
    seen.append(id(getattr(d._local, "con", None)))


d2 = ToolDispatcher(Path(tempfile.gettempdir()) / "probe_tl.sqlite")
probe()
t = threading.Thread(target=probe)
t.start()
t.join()
print("  主线程 conn id:", seen[0], " worker conn id:", seen[1],
      "→ 不同:", seen[0] != seen[1])
d2.close()
try:
    os.unlink(str(Path(tempfile.gettempdir()) / "probe_tl.sqlite"))
    print("  ✅ 可删")
except Exception as e:
    print("  ❌", str(e)[:50])
