# -*- coding: utf-8 -*-
"""
付费墙拦截埋点（统一出口）
============================

⭐ 对应《需求基线》商家端付费墙要求：
  "所有拦截分支写入 `mc_paywall_log` 并同步给内部目标"

⛔ **不是只记成功或前端按钮隐藏** —— 服务端每一个**真实拦截**都要落一条。

⭐ **设计要点**
  · 单一出口 `log_paywall(...)` → 所有模块共用
  · **写日志失败绝不阻断主流程**（埋点挂了不能影响商家使用）
  · **但日志内容本身要脱敏**（不写商家敏感信息）
  · 中控后台通过 `mission_control.log_paywall` 读取
"""

from __future__ import annotations

import time


def log_paywall(tenant: str, feature: str = "", source: str = "",
                detail: str = "") -> bool:
    """
    ⭐ **记录一次付费墙拦截**

    参数：
      tenant   —— 被拦截的租户
      feature  —— 被拦的权益位（如 `feat.pack_beauty`）
      source   —— 拦截来源（`orchestrator` / `pack_mount` /
                  `pack_showcase` / `merchant_templates` / `server`）
      detail   —— 补充说明（**不含商家敏感信息**）

    返回：是否记录成功（**永远不抛异常**）
    """
    try:
        from mission_control import get_mission_control
        mc = get_mission_control()
        mc.log_paywall(tenant, feature=feature, source=source,
                       detail=detail[:400])
        return True
    except Exception:
        # ⛔ 埋点失败**不阻断**主流程（商家该被拒还是被拒）
        #    但要留下痕迹，便于排查
        try:
            print(f"[paywall-log] 埋点失败: {feature} / {source}")
        except Exception:
            pass
        return False


def log_paywall_http(tenant: str, feature: str, source: str,
                      detail: str = "", status: int = 403) -> bool:
    """⭐ HTTP 层拦截（服务端返回 403 时）也记一笔。"""
    return log_paywall(tenant, feature=feature, source=source,
                       detail=f"http {status} · {detail}"[:400])


def recent(limit: int = 50) -> list[dict]:
    """⭐ 最近拦截记录（供商家端自己的「我的数据」查看）。"""
    try:
        from mission_control import get_mission_control
        return get_mission_control().paywall_log(limit=limit)
    except Exception:
        return []
