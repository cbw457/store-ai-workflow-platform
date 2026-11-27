"""A2-1 段单独复现"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from tool_dispatch import ToolDispatcher, ToolSpec

with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "td.sqlite"
    d = ToolDispatcher(db)
    d.register(ToolSpec(name="image_gen", title="AI 生图", slot="core",
                        timeout=60, desc="生成背景图"))
    d.register(ToolSpec(name="beauty_pack", title="美业包", slot="industry"))
    r = d.call("image_gen", {"prompt": "x"}, tenant="T1")
    print("  占位调用:", r.ok, r.error[:40])
    slots = d.list_slots()
    print("  插槽:", [(s['slot'], s['count']) for s in slots])
    d.slot("image_gen", lambda req: {"img": "base64data"})
    r2 = d.call("image_gen", {"prompt": "x"}, tenant="T1")
    print("  实现后:", r2.ok)
    r3 = d.call("nope", {}, tenant="T1")
    print("  未注册:", r3.ok, r3.error[:30])
    d.close()
    try:
        os.unlink(str(db))
        print("  ✅ 可删")
    except Exception as e:
        print("  ❌", str(e)[:60])
