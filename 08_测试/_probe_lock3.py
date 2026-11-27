"""最小复现：只 create + close，能不能删"""
import os
import sqlite3
import tempfile
from pathlib import Path

print("=== 1. 裸 sqlite3 ===")
with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "a.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE t(x)")
    con.commit()
    con.close()
    try:
        os.unlink(str(db)); print("  ✅ 可删")
    except Exception as e:
        print("  ❌", e)

print("=== 2. ToolDispatcher 只 create+close ===")
import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from tool_dispatch import ToolDispatcher

with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "b.sqlite"
    d = ToolDispatcher(db)
    print("  线程局部连接存在:", getattr(d._local, "con", None) is not None)
    d.close()
    print("  close 后连接:", getattr(d._local, "con", None))
    try:
        os.unlink(str(db)); print("  ✅ 可删")
    except Exception as e:
        print("  ❌", e)

print("=== 3. ToolDispatcher + register（会写库）===")
from tool_dispatch import ToolSpec
with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "c.sqlite"
    d = ToolDispatcher(db)
    d.register(ToolSpec(name="x"))
    d.close()
    try:
        os.unlink(str(db)); print("  ✅ 可删")
    except Exception as e:
        print("  ❌", e)
