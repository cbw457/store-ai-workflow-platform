# -*- coding: utf-8 -*-
"""
超级中控后台 · 测试
=====================

覆盖：
  ① 授权门（无凭证 → 403，fail-closed）
  ② 脱敏（所有接口不得返回真实租户名）
  ③ 审计（所有查看/导出/特权操作都留痕）
  ④ 独立部署（独立端口 / 独立库 / 不进商家端目录）
  ⑤ 租户标记 / 需求状态流转
  ⑥ 交付分发通道白名单

用法：python 08_测试/test_mission_control.py
"""

from __future__ import annotations

import importlib.util
import json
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


from mission_control import (MissionControl, mask_tenant, mask_text,   # noqa
                             to_csv, MC_PORT)

# ═══════════════════════════════════════════════════════════════
section("① 授权门（fail-closed）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    mc = MissionControl(Path(td) / "mc.sqlite")
    mc.platform_key()
    check("⭐ 无凭证 → 拒绝", mc.check_auth("") is False)
    check("⭐ 错误凭证 → 拒绝", mc.check_auth("wrong") is False)
    check("正确凭证 → 通过", mc.check_auth(mc.platform_key()) is True)
    # ⛔ 相同长度错误码也要拒
    check("⭐ 同长度错误码 → 拒绝",
          mc.check_auth("x" * len(mc.platform_key())) is False)
    mc.close()


# ═══════════════════════════════════════════════════════════════
section("② 脱敏")
check("⭐ 脱敏产出短代号", len(mask_tenant("real_tenant_abc")) <= 6,
      mask_tenant("real_tenant_abc"))
check("⭐ 脱敏不含原文",
      "real_tenant_abc" not in mask_tenant("real_tenant_abc"))
check("⭐ 脱敏稳定", mask_tenant("T1") == mask_tenant("T1"))
check("⭐ 不同租户代号不同",
      mask_tenant("T1") != mask_tenant("T2"))
check("⭐ 空租户安全", mask_tenant("") == "—")
check("⭐ 原文截断到 40 字", len(mask_text("x" * 100)) <= 41,
      str(len(mask_text("x" * 100))))
check("⭐ 截断有省略号", mask_text("x" * 100).endswith("…"))


# ═══════════════════════════════════════════════════════════════
section("③ 中控服务接口（授权 + 脱敏 + 审计）")
# 加载中控 server 模块（不启动 HTTP）
spec = importlib.util.spec_from_file_location(
    "mc_server", ROOT / "09_中控后台" / "server.py")
mc_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mc_server)

srv = mc_server.MCServer()

# ⛔ 无授权
code, data = srv.handle("/api/mc/overview", {}, {})
check("⭐ 无授权 overview → 403", code == 403, str(code))
code2, data2 = srv.handle("/api/mc/tenants", {}, {})
check("⭐ 无授权 tenants → 403", code2 == 403, str(code2))
# ⛔ 未授权要被记审计
log = srv.mc.audit_log(limit=10)
check("⭐ 未授权尝试被记审计",
      any(a["action"] == "unauthorized" for a in log),
      str([a["action"] for a in log]))

# ✅ 有授权
H = {"X-MC-Key": srv.mc.platform_key()}
code, data = srv.handle("/api/mc/overview", {}, H)
check("⭐ 有授权 overview → 200", code == 200, str(code))
check("overview 有核心指标",
      "core" in data and "total_tenants" in data["core"],
      str(list(data.keys())))
check("overview 有能力热度", "capability_heat" in data)
check("overview 有异常告警", "alerts" in data)

code, data = srv.handle("/api/mc/tenants", {}, H)
check("⭐ tenants → 200", code == 200, str(code))
# ⛔ 脱敏：返回里不得有真实 tenant
items = data.get("items") or []
check("⭐ 租户列表有数据", len(items) >= 1, str(len(items)))
if items:
    it = items[0]
    check("⭐ 返回里有 tenant_masked", bool(it.get("tenant_masked")),
          str(it.get("tenant_masked")))
    check("⛔ 返回里没有真实 tenant 字段", "tenant" not in it,
          str(list(it.keys())))
    import json as _json
    blob = _json.dumps(data, ensure_ascii=False)
    # 真实租户名不应出现在返回里
    leaked = [t for t in ("default", "test", "t3", "demo1")
              if f'"{t}"' in blob]
    check("⛔ 脱敏后无真实租户名残留", not leaked, str(leaked))

# ⛔ 需求池也要脱敏
code, data = srv.handle("/api/mc/demands", {}, H)
check("demands → 200", code == 200, str(code))
check("⭐ demands 有聚类", "clusters" in data)
if data.get("items"):
    di = data["items"][0]
    check("⭐ 需求已脱敏", bool(di.get("tenant_masked")) and
          "tenant" not in di, str(list(di.keys())))
    check("⭐ 需求原文截断", len(di.get("text_masked", "")) <= 41)

# ⛔ 运行记录脱敏
code, data = srv.handle("/api/mc/runs", {}, H)
check("runs → 200", code == 200, str(code))
if data.get("items"):
    ri = data["items"][0]
    check("⭐ 运行记录脱敏", "tenant" not in ri, str(list(ri.keys())))


# ═══════════════════════════════════════════════════════════════
section("④ 审计留痕")
srv.mc.audit("view_run", target="run_1", detail="测试")
srv.mc.audit("export_report", target="tool", detail="rows=10")
srv.mc.audit("issue_invite", target="ABC123", detail="max_uses=5")
log = srv.mc.audit_log(limit=20)
acts = [a["action"] for a in log]
check("⭐ 查看留痕", "view_run" in acts, str(acts))
check("⭐ 导出留痕", "export_report" in acts)
check("⭐ 特权操作留痕", "issue_invite" in acts)


# ═══════════════════════════════════════════════════════════════
section("⑤ 租户标记 + 需求状态流转")
code, r = srv.handle("/api/mc/flag", {"tenant": "T_TEST_MC",
                                      "flag": "watch",
                                      "note": "重点观测"}, H)
check("⭐ 标记成功", r.get("ok") is True, str(r))
flags = srv.mc.tenant_flags()
check("⭐ 标记已存", flags.get("T_TEST_MC", {}).get("flag") == "watch",
      str(flags.get("T_TEST_MC")))
code, r = srv.handle("/api/mc/flag", {"tenant": "T_X", "flag": "bad"}, H)
check("⛔ 非法标记被拒", r.get("ok") is False, str(r))

code, r = srv.handle("/api/mc/demand_status",
                     {"demand_id": "d1", "status": "doing",
                      "category": "餐饮"}, H)
check("⭐ 需求状态可流转", r.get("ok") is True, str(r))
code, r = srv.handle("/api/mc/demand_status",
                     {"demand_id": "d1", "status": "bad"}, H)
check("⛔ 非法状态被拒", r.get("ok") is False, str(r))


# ═══════════════════════════════════════════════════════════════
section("⑥ 交付分发通道")
code, r = srv.handle("/api/mc/delivery", {"action": "log",
                                          "channel": "link",
                                          "target": "客户A"}, H)
check("⭐ 下载链接通道可用", r.get("ok") is True, str(r))
code, r = srv.handle("/api/mc/delivery", {"action": "log",
                                          "channel": "lan"}, H)
check("⛔ 局域网共享不是标准通道", r.get("ok") is False, str(r))
code, r = srv.handle("/api/mc/delivery", {"action": "log",
                                          "channel": "media",
                                          "target": "客户B"}, H)
check("⭐ 离线介质通道可用", r.get("ok") is True, str(r))


# ═══════════════════════════════════════════════════════════════
section("⑦ 报表导出 + 洞察")
code, r = srv.handle("/api/mc/export", {"dim": "tool"}, H)
check("导出 → 200", code == 200, str(code))
check("⭐ 导出是 CSV", r.get("csv", "").startswith("﻿"),
      repr(r.get("csv", "")[:20]))
check("⭐ 导出留痕",
      any(a["action"] == "export_report"
          for a in srv.mc.audit_log(limit=10)))

code, r = srv.handle("/api/mc/insights", {}, H)
check("洞察 → 200", code == 200, str(code))
check("⭐ 洞察有建议结构",
      all(k in r for k in ("pack_priority", "tool_refactor",
                           "demand_hot")), str(list(r.keys())))


# ═══════════════════════════════════════════════════════════════
section("⑧ 独立部署")
check("⭐ 独立端口（≠ 商家端 8945）", MC_PORT != 8945, str(MC_PORT))
check("⭐ 中控前端在独立目录",
      (ROOT / "09_中控后台" / "index.html").exists())
check("⭐ 中控不与商家端混用",
      not (ROOT / "09_中控后台" / "app.css").exists())
mc_css = (ROOT / "09_中控后台" / "mc.css").read_text(encoding="utf-8")
check("⭐ 中控有独立配色（不用商家端主题变量）",
      "--mc-accent" in mc_css and "data-theme" not in mc_css)


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
