"""配额 + 审计诊断"""
import sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台_core".replace("_core", "核心")))
from tool_dispatch import ToolDispatcher, ToolSpec

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    d.register(ToolSpec(name="limited", quota="quota.tool_limited_day",
                        quota_limit=2))
    d.slot("limited", lambda req: "ok")
    print("period:", d._period("quota.tool_limited_day"))
    for i in range(3):
        try:
            r = d.call("limited", {}, tenant="T1")
            print(f"  第{i+1}次 ok={r.ok} err={r.error[:30]}")
        except Exception as e:
            print(f"  第{i+1}次 抛异常: {type(e).__name__} {e}")
    print("used:", d.quota_used("limited", "T1"))
    print("remaining:", d.quota_remaining("limited", "T1"))
    # 审计
    d.register(ToolSpec(name="t1"))
    d.slot("t1", lambda req: {"v": 1})
    d.call("t1", {"a": 1}, tenant="T1")
    d.call("nonexistent", {}, tenant="T1")
    d.slot("t1", lambda req: (_ for _ in ()).throw(RuntimeError("x")))
    d.call("t1", {}, tenant="T1")
    aud = d.tool_audit(limit=50)
    print("审计条数:", len(aud))
    for a in aud:
        print(f"   {a['tool']:12} ok={a['ok']} kind={a['error_kind']}")
    d.close()
