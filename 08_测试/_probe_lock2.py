"""逐段定位：哪个 with 块结束后删不掉"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from tool_dispatch import ToolDispatcher, ToolSpec, ToolError

SEGMENTS = ["A2-1", "A2-2", "A2-3", "A2-4", "A2-5", "A2-6"]


def build(name, d):
    if name == "A2-1":
        d.register(ToolSpec(name="image_gen", slot="core", timeout=60))
        d.slot("image_gen", lambda req: {"img": "x"})
        d.call("image_gen", {}, tenant="T1")
        d.call("nope", {}, tenant="T1")
    elif name == "A2-2":
        d.register(ToolSpec(name="slow", timeout=0.4, circuit_threshold=9))
        d.slot("slow", lambda req: (time.sleep(3), "never")[1])
        d.call("slow", {}, tenant="T1")
        time.sleep(3.2)
    elif name == "A2-3":
        d.register(ToolSpec(name="broken", timeout=2, circuit_threshold=3))
        d.slot("broken", lambda req: (_ for _ in ()).throw(RuntimeError("b")))
        for _ in range(3):
            d.call("broken", {}, tenant="T1")
        d.register(ToolSpec(name="biz", circuit_threshold=3))
        d.slot("biz", lambda req: (_ for _ in ()).throw(ToolError("x")))
        for _ in range(5):
            d.call("biz", {}, tenant="T1")
    elif name == "A2-4":
        d.register(ToolSpec(name="limited", quota="q_day", quota_limit=2))
        d.slot("limited", lambda req: "ok")
        d.call("limited", {}, tenant="T1")
    elif name == "A2-5":
        d.register(ToolSpec(name="t1"))
        d.slot("t1", lambda req: {"v": 1})
        d.call("t1", {"a": 1}, tenant="T1")
        d.slot("t1", lambda req: (_ for _ in ()).throw(RuntimeError("x")))
        d.call("t1", {}, tenant="T1")
    elif name == "A2-6":
        d.register(ToolSpec(name="off", enabled=False))
        d.slot("off", lambda req: "x")
        d.call("off", {}, tenant="T1")


for seg in SEGMENTS:
    with tempfile.TemporaryDirectory() as td:
        d = ToolDispatcher(Path(td) / "td.sqlite")
        build(seg, d)
        d.close()
        bad = []
        for f in Path(td).iterdir():
            try:
                os.unlink(str(f))
            except Exception as e:
                bad.append((f.name, str(e)[:40]))
        print(f"{seg}: {'✅ 可删' if not bad else '❌ ' + str(bad)}")
