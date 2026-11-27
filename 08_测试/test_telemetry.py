# -*- coding: utf-8 -*-
"""
遥测（埋点/反馈/监控）测试
============================

⛔ 为什么这个必须测（2026-11-24 血泪）
------------------------------------
加埋点是**横切改动** —— 插在核心执行路径里。
→ 我加了一次 `rec.duration`，但 RunRecord 根本没这个字段
→ **所有智能体当场崩掉**（AttributeError）
→ 只测「埋点能写进去」是**测不出来的**
→ ⛔ 必须同时断言「核心流程没被搞坏」

覆盖：
  ① 埋点写入与读取
  ② 反馈写入与读取
  ③ 统计汇总
  ④ **埋点故障不影响主流程**（遥测挂了也要能正常跑）
  ⑤ **埋点不引入新崩溃**（加埋点后全流程仍正常）
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from capability import CapabilityRegistry, RunContext  # noqa: E402
from agent_registry import AgentRegistry               # noqa: E402
from gates import GateRegistry                         # noqa: E402
from orchestrator import Orchestrator                  # noqa: E402
from ledger import Ledger                              # noqa: E402
from telemetry import Telemetry, Events               # noqa: E402

ok = 0
fail = 0
fails = []


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK  {name}")
    else:
        fail += 1
        fails.append(f"{name} — {detail}")
        print(f"  ERR {name}  {detail}")


def main():
    print("=== 遥测 · 测试 ===\n")
    tmp = Path(__file__).parent / "_tmp_telemetry.db"
    if tmp.exists():
        tmp.unlink()
    tel = Telemetry(tmp)

    print("[1] 埋点写入与读取")
    tel.track(Events.CLICK, "btnRun", tenant="t1")
    tel.track(Events.CLICK, "btnRun", tenant="t1")
    tel.track(Events.ERROR, "api_error:/api/x", ok=False, detail="500",
                tenant="t1")
    tel.track(Events.RUN, "daily_ops", tenant="t1", duration=1.5)
    ev = tel.recent(limit=10)
    check("读到 4 条事件", len(ev) == 4, str(len(ev)))
    check("按时间倒序", ev[0]["name"] == "daily_ops", ev[0]["name"])

    print("\n[2] 反馈写入与读取")
    tel.feedback("接龙认错了", kind="bug", tenant="t1")
    tel.feedback("很好用", kind="praise", tenant="t1", rating=5)
    fbs = tel.list_feedback(tenant="t1")
    check("读到 2 条反馈", len(fbs) == 2, str(len(fbs)))
    check("反馈内容对", fbs[0]["text"] == "很好用", fbs[0]["text"])

    print("\n[3] 统计汇总")
    st = tel.stats(since_hours=24, tenant="t1")
    check("总事件数 4", st["total"] == 4, str(st["total"]))
    check("错误数 1", st["errors"] == 1, str(st["errors"]))
    check("反馈数 2", st["feedback"] == 2, str(st["feedback"]))
    check("错误率 0.25", abs(st["error_rate"] - 0.25) < 0.001,
          str(st["error_rate"]))
    check("btnRun 计数 2", st["by_name"].get("btnRun", {}).get("total") == 2,
          str(st["by_name"].get("btnRun")))
    check("失败计数正确",
          st["by_name"].get("api_error:/api/x", {}).get("fail") == 1,
          str(st["by_name"].get("api_error:/api/x")))

    print("\n[4] 遥测故障不影响主流程")
    caps = CapabilityRegistry()
    caps.discover()
    g = GateRegistry()
    ag = AgentRegistry(capability_registry=caps, gate_registry=g)
    ag.load_all()

    class BrokenTelemetry:
        def track(self, *a, **k):
            raise RuntimeError("遥测挂了")

        def feedback(self, *a, **k):
            raise RuntimeError("遥测挂了")

    orch = Orchestrator(caps, ag, g, ledger=Ledger())
    orch.telemetry = BrokenTelemetry()
    rec = orch.run("daily_ops", {"product": "苹果", "price": "29.9"},
                   tenant="broken")
    check("遥测抛异常时智能体仍正常", rec.status in ("done", "blocked"),
          f"status={rec.status} err={rec.error}")

    print("\n[5] ⛔ 加埋点后核心流程仍正常（本文件的重点）")
    orch2 = Orchestrator(caps, ag, g, ledger=Ledger())
    orch2.telemetry = tel
    rec2 = orch2.run("daily_ops", {
        "orders": [{"no": "A1", "product": "苹果", "qty": 2, "amount": 59.8,
                    "cost": 40, "channel": "微信", "paid": True}],
        "customers": [{"name": "张三", "amount": 200, "orders": 3,
                       "days_since": 8, "last_buy_ts": time.time() - 8 * 86400}],
    }, tenant="t2")
    check("带埋点运行成功", rec2.status == "done",
          f"status={rec2.status} err={rec2.error}")
    check("产出正常（营业额）",
          abs(((rec2.outputs or {}).get("totals") or {}).get("revenue", 0) - 59.8) < 0.01,
          str((rec2.outputs or {}).get("totals")))
    # 运行级埋点应该被记下来
    runs = tel.recent(limit=20, kind=Events.RUN)
    check("运行级埋点已记录", len(runs) >= 1, str(len(runs)))
    check("运行埋点带耗时",
          bool(runs) and runs[0].get("duration", 0) > 0,
          str(runs[0].get("duration") if runs else None))
    check("运行埋点带状态",
          bool(runs) and runs[0].get("meta", {}).get("status") == "done",
          str(runs[0].get("meta") if runs else None))
    # 步骤级埋点
    steps = tel.recent(limit=60, kind=Events.STEP)
    check("步骤级埋点已记录", len(steps) >= 5, str(len(steps)))

    print("\n[6] 其它智能体也没被搞坏")
    # ⛔ groupon 没有真实照片时**应该**失败（这是正确行为，不是 bug）
    #    所以只断言「不抛异常」，不断言 status
    for agent in ("groupon", "import_ops"):
        try:
            r = orch2.run(agent, {"text": "张三 苹果2箱", "product": "苹果",
                                   "price": "29.9", "photos": []},
                          tenant="t3")
            check(f"{agent} 不抛异常", True)
            if agent == "import_ops":
                check("import_ops 正常完成", r.status == "done",
                      f"status={r.status} err={r.error}")
        except Exception as e:
            check(f"{agent} 运行不抛异常", False, f"{type(e).__name__}: {e}")

    print("\n[7] 清理（裁决5：clear() 需平台方密钥 + tenant）")
    import os as _os
    _os.environ["AGENT_PLATFORM_KEY"] = "test-key"
    try:
        tel.clear()
        check("无 tenant 时拒绝清理", False, "居然成功了")
    except PermissionError:
        check("无 tenant 时拒绝清理", True)
    n = tel.clear(platform_key="test-key", tenant="t1")
    check("清空本租户事件", tel.stats(tenant="t1")["total"] == 0, str(n))
    tel.close()
    if tmp.exists():
        tmp.unlink()

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
