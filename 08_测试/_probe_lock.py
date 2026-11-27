"""诊断：谁在锁住 sqlite 文件"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from tool_dispatch import ToolDispatcher, ToolSpec

with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "td.sqlite"
    d = ToolDispatcher(db)
    d.register(ToolSpec(name="slow", timeout=0.4))
    d.slot("slow", lambda req: (time.sleep(3), "never")[1])
    r = d.call("slow", {}, tenant="T1")
    print("call:", r.ok, r.error[:60])
    d.close()
    print("主线程 close 完成")
    time.sleep(3.5)     # 等工作线程结束
    print("等线程结束")
    for f in Path(td).iterdir():
        try:
            os.unlink(str(f))
            print("  可删:", f.name)
        except Exception as e:
            print("  ❌ 删不掉:", f.name, e)
