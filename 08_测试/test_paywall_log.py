# -*- coding: utf-8 -*-
"""
付费墙埋点测试
===============

覆盖：
  ① 埋点写入 mc_paywall_log
  ② 埋点失败不阻断主流程
  ③ 各拦截分支都埋点（orchestrator / pack_mount / pack_showcase /
     merchant_templates / server）
  ④ 中控后台可读取

用法：python 08_测试/test_paywall_log.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

PASS, FAIL = [], []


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
section("① 埋点写入")
from mission_control import MissionControl       # noqa: E402
import paywall_log                               # noqa: E402

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    mc = MissionControl(Path(td) / "mc.sqlite")
    import mission_control as mcm
    # 让 paywall_log 用同一个库
    mcm._MC = mc

    ok = paywall_log.log_paywall("T1", feature="feat.test",
                                  source="unit", detail="测试")
    check("⭐ 埋点返回成功", ok is True)
    log = mc.paywall_log(limit=10)
    check("⭐ 写入 mc_paywall_log", len(log) == 1, str(len(log)))
    if log:
        e = log[0]
        check("⭐ 记录含租户", e["tenant"] == "T1", str(e["tenant"]))
        check("⭐ 记录含权益位", e["feature"] == "feat.test", str(e["feature"]))
        check("⭐ 记录含来源", e["source"] == "unit", str(e["source"]))
        check("⭐ 记录含时间戳", e["ts"] > 0)

    # 多次埋点
    for i in range(3):
        paywall_log.log_paywall("T1", feature="f", source="unit")
    check("⭐ 多次埋点都记录", len(mc.paywall_log(limit=10)) == 4)

    # 按租户过滤
    paywall_log.log_paywall("T2", feature="f", source="unit")
    check("⭐ 可按租户过滤",
          len(mc.paywall_log(limit=10, tenant="T2")) == 1,
          str(len(mc.paywall_log(limit=10, tenant="T2"))))
    mc.close()


# ═══════════════════════════════════════════════════════════════
section("② 埋点失败不阻断")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    import mission_control as mcm
    mcm._MC = MissionControl(Path(td) / "mc2.sqlite")
    # 破坏 get_mission_control，让埋点必失败
    orig = mcm.get_mission_control

    def _boom():
        raise RuntimeError("埋点服务挂了")

    mcm.get_mission_control = _boom
    try:
        ok = paywall_log.log_paywall("T1", feature="f", source="unit")
        check("⭐ 埋点失败返回 False（不抛异常）", ok is False)
        # ⛔ 关键：不能因为埋点失败而把商家请求也炸掉
        try:
            paywall_log.log_paywall("T1", feature="f", source="unit")
            check("⭐ 埋点失败不抛异常（主流程不受影响）", True)
        except Exception as e:
            check("⭐ 埋点失败不抛异常（主流程不受影响）", False, str(e))
    finally:
        mcm.get_mission_control = orig


# ═══════════════════════════════════════════════════════════════
section("③ 各拦截分支都埋点（静态检查）")
CORE = ROOT / "01_平台核心"
SRV = ROOT / "05_接口服务" / "server.py"

cases = [
    ("orchestrator", CORE / "orchestrator.py", "log_paywall"),
    ("pack_mount", CORE / "pack_mount.py", "log_paywall"),
    ("pack_showcase", CORE / "pack_showcase.py", "log_paywall"),
    ("merchant_templates", CORE / "merchant_templates.py", "log_paywall"),
    ("server", SRV, "log_paywall_http"),
]
for name, path, fn in cases:
    src = path.read_text(encoding="utf-8")
    check(f"⭐ {name} 有付费墙埋点", fn in src,
          f"{path.name} 缺 {fn}")

# 编排器：权益 + 配额 两处
orch = (CORE / "orchestrator.py").read_text(encoding="utf-8")
check("⭐ orchestrator 权益拦截有埋点",
      'feature=feat' in orch and "quota.runs_month" in orch)
check("⭐ orchestrator 至少 2 处埋点",
      orch.count("log_paywall(") >= 2, str(orch.count("log_paywall(")))

# 行业包：购买 + 试用 两处
ps = (CORE / "pack_showcase.py").read_text(encoding="utf-8")
check("⭐ pack_showcase 购买/试用都有埋点",
      ps.count("log_paywall(") >= 2, str(ps.count("log_paywall(")))

# server：3 处 403
srv = SRV.read_text(encoding="utf-8")
check("⭐ server 至少 3 处 HTTP 埋点",
      srv.count("log_paywall_http(") >= 3, str(srv.count("log_paywall_http(")))


# ═══════════════════════════════════════════════════════════════
section("④ 中控后台可读")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    import mission_control as mcm
    mc = MissionControl(Path(td) / "mc3.sqlite")
    mcm._MC = mc
    paywall_log.log_paywall("T_MC", feature="feat.x", source="test")
    log = mc.paywall_log(limit=10)
    check("⭐ 中控读得到埋点", len(log) == 1, str(len(log)))
    check("⭐ 中控读到的含来源", log[0]["source"] == "test")
    mc.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
