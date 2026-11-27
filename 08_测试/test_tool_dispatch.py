# -*- coding: utf-8 -*-
"""
平台底座 · A2 统一工具调度框架测试
===================================

覆盖：工具插槽 / 超时熔断 / 配额 / 独立审计 / 占位 / 租户隔离

用法：python 08_测试/test_tool_dispatch.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from tool_dispatch import (ToolDispatcher, ToolSpec, ToolError,   # noqa: E402
                           ToolTimeout, ToolCircuitOpen,
                           ToolQuotaExceeded, CircuitState)

PASS, FAIL = [], []
_OPEN_DISPATCHERS = []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(t: str):
    print(f"\n{'─' * 64}\n{t}\n{'─' * 64}")


# ═══════════════════════════════════════════════════════════════
section("A2-1 · 工具插槽（占位可先建）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    _OPEN_DISPATCHERS.append(d)
    d.register(ToolSpec(name="image_gen", title="AI 生图", slot="core",
                        timeout=60, desc="生成背景图"))
    d.register(ToolSpec(name="beauty_pack", title="美业包", slot="industry"))
    check("工具已注册", d.get("image_gen") is not None)
    check("占位工具未被实现",
          d.get("image_gen").to_public()["enabled"] is True)
    r = d.call("image_gen", {"prompt": "x"}, tenant="T1")
    check("⛔ 占位工具返回明确错误（不崩溃）",
          r.ok is False and "尚未实现" in r.error, r.error)
    slots = d.list_slots()
    check("插槽分组可用", len(slots) >= 2, str([s["slot"] for s in slots]))
    names = {s["slot"]: s["count"] for s in slots}
    check("core 插槽有工具", names.get("core", 0) >= 1, str(names))
    check("industry 插槽有工具", names.get("industry", 0) >= 1, str(names))

    # 填实现
    d.slot("image_gen", lambda req: {"img": "base64data"})
    r2 = d.call("image_gen", {"prompt": "x"}, tenant="T1")
    check("填实现后可调用", r2.ok is True and r2.data["img"] == "base64data",
          str(r2))

    # 未注册工具
    r3 = d.call("nope", {}, tenant="T1")
    check("未注册工具被拒（不崩）",
          r3.ok is False and "不存在" in r3.error, r3.error)
    d.close()


# ═══════════════════════════════════════════════════════════════
section("A2-2 · 超时")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    _OPEN_DISPATCHERS.append(d)
    d.register(ToolSpec(name="slow", timeout=0.4, circuit_threshold=9))
    d.slot("slow", lambda req: (time.sleep(3), "never")[1])
    t0 = time.time()
    r = d.call("slow", {}, tenant="T1")
    dt = time.time() - t0
    check("超时被捕获（返回而非抛出）", r.ok is False, str(r))
    check("错误信息含超时", "超时" in r.error, r.error)
    check("⛔ 超时后**立即返回**（没等满 3 秒）", dt < 2.0, f"{dt:.2f}s")
    # ⚠️ 超时的工作线程仍在跑（daemon）→ 它那份连接还开着
    #    → 必须等它结束，否则临时目录删不掉（Windows 文件锁）
    #    → 框架已让工作线程退出前自己关连接，这里等它退出
    time.sleep(3.2)
    d.close()


# ═══════════════════════════════════════════════════════════════
section("A2-3 · 熔断（fail-closed + 业务失败不计入）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    _OPEN_DISPATCHERS.append(d)
    # ① 系统级失败连续 3 次 → 熔断
    d.register(ToolSpec(name="broken", timeout=2, circuit_threshold=3,
                        circuit_cooldown=60))
    d.slot("broken", lambda req: (_ for _ in ()).throw(RuntimeError("boom")))
    for i in range(3):
        d.call("broken", {}, tenant="T1")
    check("熔断已打开", d._circuit_state("broken") == CircuitState.OPEN,
          d._circuit_state("broken"))
    # ⛔ 熔断后拒绝调用（fail-closed）
    try:
        d.call("broken", {}, tenant="T1")
        check("⛔ 熔断后拒绝调用", False, "竟然调用成功了")
    except ToolCircuitOpen:
        check("⛔ 熔断后拒绝调用（fail-closed）", True)

    # ② 业务性失败 → **不计入熔断**
    d.register(ToolSpec(name="biz", circuit_threshold=3))
    d.slot("biz", lambda req: (_ for _ in ()).throw(ToolError("参数不对")))
    for i in range(5):
        d.call("biz", {}, tenant="T1")
    check("⛔ 业务失败不计入熔断（不误伤）",
          d._circuit_state("biz") == CircuitState.CLOSED,
          d._circuit_state("biz"))

    # ③ 手动复位
    d.reset_circuit("broken")
    check("手动复位后恢复",
          d._circuit_state("broken") == CircuitState.CLOSED)
    d.close()


# ═══════════════════════════════════════════════════════════════
section("A2-4 · 配额")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    _OPEN_DISPATCHERS.append(d)
    d.register(ToolSpec(name="limited", quota="quota.tool_limited_day",
                        quota_limit=2))
    d.slot("limited", lambda req: "ok")
    r1 = d.call("limited", {}, tenant="T1")
    r2 = d.call("limited", {}, tenant="T1")
    check("前两次正常", r1.ok and r2.ok)
    try:
        d.call("limited", {}, tenant="T1")
        check("⛔ 超配额被拒", False, "居然成功了")
    except ToolQuotaExceeded:
        check("⛔ 超配额被拒", True)
    check("配额计数正确", d.quota_used("limited", "T1") == 2,
          str(d.quota_used("limited", "T1")))
    # ⛔ 租户隔离：A 用满了不影响 B
    r3 = d.call("limited", {}, tenant="T2")
    check("⛔ 配额按租户隔离（T2 不受影响）", r3.ok is True, str(r3))
    d.close()


# ═══════════════════════════════════════════════════════════════
section("A2-5 · 独立审计")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    _OPEN_DISPATCHERS.append(d)
    d.register(ToolSpec(name="t1"))
    d.slot("t1", lambda req: {"v": 1})
    d.call("t1", {"a": 1}, tenant="T1", run_id="run_1")
    d.call("t1", {"a": 2}, tenant="T2")
    d.call("nonexistent", {}, tenant="T1")     # 失败的也要记
    d.slot("t1", lambda req: (_ for _ in ()).throw(RuntimeError("x")))
    d.call("t1", {}, tenant="T1")              # 失败的也要记

    aud = d.tool_audit(limit=50)
    # ⛔ 4 次调用（2 成功 + 2 失败）→ 4 条审计（**一次都不能漏**）
    check("每次调用都落审计（含失败）", len(aud) == 4, str(len(aud)))
    ok_c = len([a for a in aud if a["ok"]])
    check("成功/失败分别记录", ok_c == 2, str(ok_c))
    check("审计含 request 内容",
          any(a["request"].get("a") == 1 for a in aud))
    check("审计含 run_id",
          any(a["run_id"] == "run_1" for a in aud))
    check("审计含错误类型",
          any(a["error_kind"] == "internal" for a in aud),
          str({a["error_kind"] for a in aud}))

    # ⛔ 租户隔离
    a1 = d.tool_audit(tenant="T1", limit=50)
    a2 = d.tool_audit(tenant="T2", limit=50)
    check("审计按租户隔离",
          all(a["tenant"] == "T1" for a in a1)
          and all(a["tenant"] == "T2" for a in a2),
          f"T1={len(a1)} T2={len(a2)}")

    # ⛔ 审计表独立于业务台账
    import sqlite3
    con = sqlite3.connect(str(Path(td) / "td.sqlite"))
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")]
    con.close()
    check("⛔ 审计表独立（tool_calls 独立库）",
          "tool_calls" in tables and "agent_runs" not in tables,
          str(tables))

    st = d.tool_stats()
    check("工具统计可用", "by_tool" in st and len(st["by_tool"]) >= 1,
          str(st))
    d.close()


# ═══════════════════════════════════════════════════════════════
section("A2-6 · 停用与工具清单")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    d = ToolDispatcher(Path(td) / "td.sqlite")
    _OPEN_DISPATCHERS.append(d)
    d.register(ToolSpec(name="off", enabled=False))
    d.slot("off", lambda req: "x")
    r = d.call("off", {}, tenant="T1")
    check("⛔ 停用工具被拒", r.ok is False and "停用" in r.error, r.error)
    lst = d.list_tools()
    check("清单含实现状态",
          all("implemented" in t for t in lst))
    d.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d_ in FAIL:
        print(f"  ❌ {n}" + (f"  → {d_}" if d_ else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
