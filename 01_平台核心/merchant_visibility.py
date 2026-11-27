# -*- coding: utf-8 -*-
"""
商家端可见性过滤（单一事实源）
========================================

⭐ **需求来源（2026-11-27 决策层裁决）**
   「商家只拿到最终业务结果，不需要展示分支决策、内部路由过程；
     provenance.branch_decisions、审计日志、分支执行细节内部完整保留，
     后台管理员后台可查看用于排查问题，商家前端关闭分支决策卡片渲染。
     该可视化需求下线。」

🧭 **设计原则**
   ① **单一事实源** —— 商家端「哪些字段能外发」只在这里定义一次，
      商家 API / 任务详情 / 未来任何新出口都复用它，避免口径漂移。
   ② **只做减法** —— 只剥离「内部过程类」字段，
      **不改执行链路、不改审计逻辑、不改溯源数据本身**。
   ③ **内部零丢失** —— 落库数据原样保留；剥离只发生在**出站序列化**那一刻。

⛔ **不可动的东西**
   · 执行链路（wheel_runner / wheel_branch）—— 一行不改
   · 审计逻辑（_audit_output / 审计日志落库）—— 一行不改
   · 溯源标记本身（provenance 落库内容）—— 一行不改
   · 中控管理员后台接口（09_中控后台/server.py）—— 完整 provenance 照旧返回
"""

from __future__ import annotations

from typing import Any

# ══════════════════════════════════════════════════════════════
#  一、内部过程类字段黑名单（商家端不可见）
# ══════════════════════════════════════════════════════════════

#: ⭐ **分支决策** —— 内部过程，商家端不下发
INTERNAL_PROV_KEYS: frozenset[str] = frozenset({
    "branch_decisions",      # 分支决策明细（走了哪条分支/跳过了哪些节点）
    "branch_log",            # 分支执行日志
    "skipped_nodes",         # 被跳过节点清单
    "route_trace",           # 内部路由过程轨迹
    "internal_route",        # 内部路由细节
    "audit_log",             # 审计日志
    "audit_detail",          # 审计明细
    "gate_result",           # 守门/闸门内部结果
    "node_log",              # 节点级执行日志
})

#: ⭐ **对外仍可见的溯源字段**（白名单式核对用，保证不是"一刀切全删"）
#:   商家看到的溯源 = 来源标记 + 最终产物标记 + 精简告警 + 合规结论
MERCHANT_VISIBLE_PROV_KEYS: frozenset[str] = frozenset({
    "layer",
    "rule",
    "wheel_id",
    "wheel_name",
    "node_count",
    "warnings",
    "audit_blocked",
    "output_provenance",
    # 轮子资产溯源（资产库级来源标记，商家可见）
    "type",
    "source",
    "url",
    "url_kind",
    "scope",
    "industry_tag",
    "scope_note",
})


def strip_internal_provenance(prov: Any) -> Any:
    """
    ⭐ **商家端出站过滤**：剥离内部过程类字段。

    ⛔ **只剥离，不改写**
       · 非 dict → 原样返回（不猜测结构）
       · 保留原有 key 顺序
       · 不删除任何白名单字段（即使不在白名单里，只要不是黑名单就留着）

    参数
    ----
    prov : 任意来源的 provenance（dict / None / 其他类型）

    返回
    ----
    dict  —— 已剥离内部字段的**新** dict（原对象不被修改）
    """
    if not isinstance(prov, dict):
        return prov
    return {k: v for k, v in prov.items() if k not in INTERNAL_PROV_KEYS}


def is_merchant_visible(key: str) -> bool:
    """该溯源字段是否允许出现在商家端。"""
    return key not in INTERNAL_PROV_KEYS


def merchant_provenance(prov: Any) -> Any:
    """
    ⭐ **商家端溯源出口**（推荐入口）
       —— 过滤 + 明确列出「对外可见」的字段，供守卫逐字段核对。
    """
    if not isinstance(prov, dict):
        return prov
    out = strip_internal_provenance(prov)
    # ⛔ 不做白名单硬裁剪 —— 只保证黑名单字段出不去，
    #    避免新增合法字段因忘记加白名单而被误删（安全方向：多留不漏）
    return out
