"""审计漏记诊断"""
import sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from tool_dispatch import ToolDispatcher, ToolSpec

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    d.register(ToolSpec(name="t1"))
    d.slot("t1", lambda req: {"v": 1})
    print("1) 正常调用")
    d.call("t1", {"a": 1}, tenant="T1", run_id="run_1")
    print("   审计数:", len(d.tool_audit(limit=50)))
    print("2) 未注册工具")
    d.call("nonexistent", {}, tenant="T1")
    print("   审计数:", len(d.tool_audit(limit=50)))
    print("3) 异常实现")
    d.slot("t1", lambda req: (_ for _ in ()).throw(RuntimeError("x")))
    d.call("t1", {}, tenant="T1")
    print("   审计数:", len(d.tool_audit(limit=50)))
    for a in d.tool_audit(limit=50):
        print(f"   {a['tool']:12} ok={a['ok']} kind={a['error_kind']}")
    d.close()
