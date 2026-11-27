# -*- coding: utf-8 -*-
"""
能力包 · 公用工具（跨行业通用）
================================

⭐ 为什么这个包最重要
──────────────────────
2026-11-24 调研（北大光华 / 国家信息中心 / 界面新闻一手报告）给出的结论：
  · 小微经营者电子系统采用率 70.6%，但「用了 ≠ 用起来」
  · **员工 1–4 人占 86.1%** → 数字技能是硬约束 → 工具必须轻量、开箱即用
  · 权威来源直接点名的核心痛点：
    「数据质量低、缺乏有效数据分析工具、数据难采集难整合」（界面新闻）
    「系统之间数据打通困难、线上线下库存与会员不互通」（同上）

→ 所以平台里的**公用工具**不是「每个行业各做一套」，而是**一套打穿所有行业**。

⚠️ **本包的能力是跨行业通用的**（行业专属的在行业包里）
──────────────────────────────────────────────────────
  ① 客户档案 + 分层      —— 客户信息散落、员工离职带走（所有行业都有）
  ② 复购提醒引擎        —— 复购靠人记、漏提醒（所有行业都有）
  ③ 订单/报数解析       —— 群里接龙统计手工做（所有行业都有）
  ④ 流失预警            —— 「谁快走了」比「今天卖了多少」更重要
  ⑤ 群发合规排期        —— 企微每客户每群每月最多 4 条（硬约束，所有行业都有）

⛔ **为什么不自己重写**
   groupon 包里已有成熟的 orders/customers/cycle/collector 实现
   （经过 136 条回归测试）→ **复用 > 重写**，且行为可验证
"""

from __future__ import annotations

import sys
from pathlib import Path

# ⛔ 平台核心可导入
_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


# ═════════════════════════════════════════════════════════════════════
#  ① 群消息 → 订单解析
# ═════════════════════════════════════════════════════════════════════
class OrderParseCapability(Capability):
    """
    把群里的报数消息解析成订单明细。

    ⛔ **不确定的一律标 need_confirm，不猜**
       （备货数量猜错 → 多了浪费、少了缺货赔付）
    """

    id = "common.order_parse"
    name = "报数解析"
    category = "公用工具"
    desc = "把群里的接龙/报数消息解析成订单明细（不确定的会标出来让你确认）"
    inputs = ["messages", "products"]
    outputs = ["orders", "need_confirm"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        msgs = inputs.get("messages") or []
        if isinstance(msgs, str):
            msgs = [msgs]
        if not msgs:
            return CapabilityResult(ok=False, error="没有消息",
                                    degrade="没有可解析的消息")

        try:
            from orders import parse_order_message
        except Exception as e:
            return CapabilityResult(ok=False,
                                    error=f"订单模块不可用: {e}",
                                    degrade="订单解析模块没加载")

        lines = []
        need_confirm = []
        for m in msgs:
            text = m if isinstance(m, str) else (m or {}).get("text", "")
            buyer = "" if isinstance(m, str) else (m or {}).get("buyer", "")
            try:
                got = parse_order_message(text, known=None, buyer=buyer)
            except Exception as e:
                ctx.warn(f"消息解析失败：{e}")
                continue
            for it in got:
                d = it.__dict__ if hasattr(it, "__dict__") else dict(it)
                lines.append(d)
                if d.get("need_confirm"):
                    need_confirm.append(d)

        ctx.cost(0.0, "报数解析（本地规则）")
        return CapabilityResult(
            ok=True,
            outputs={"orders": lines, "need_confirm": need_confirm},
            notes=[{"parsed": len(lines),
                    "need_confirm": len(need_confirm)}])


# ═════════════════════════════════════════════════════════════════════
#  ② 客户分层与流失预警
# ═════════════════════════════════════════════════════════════════════
class CustomerInsightCapability(Capability):
    """
    客户分层 + 流失预警。

    ⭐ 「谁快走了」比「今天卖了多少」更重要
       —— 新客永远在来，老客在悄悄走
    """

    id = "common.customer_insight"
    name = "客户分层与流失预警"
    category = "公用工具"
    desc = "按复购周期给客户分层，输出核心客/成长客/流失预警名单"
    inputs = ["customers", "as_of"]
    outputs = ["segments", "churn", "top_products"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        customers = inputs.get("customers") or []
        if not customers:
            return CapabilityResult(ok=False, error="没有客户数据",
                                    degrade="还没有客户数据")

        try:
            from customers import CustomerBase, churn_report, top_products
        except Exception as e:
            return CapabilityResult(ok=False,
                                    error=f"客户模块不可用: {e}",
                                    degrade="客户模块没加载")

        try:
            base = CustomerBase()
            for c in customers:
                try:
                    base.add(c) if hasattr(base, "add") else None
                except Exception:
                    pass
            if not hasattr(base, "buyers") or not base.buyers:
                return CapabilityResult(ok=False,
                                        error="客户数据格式不匹配",
                                        degrade="客户数据格式对不上")
            report = churn_report(base)
            tops = top_products(base.all_buyers(), n=10)
        except Exception as e:
            return CapabilityResult(ok=False,
                                    error=f"分层失败: {type(e).__name__}: {e}",
                                    degrade="客户分层算不出来")

        ctx.cost(0.0, "客户分层（本地计算）")
        return CapabilityResult(
            ok=True,
            outputs={"segments": report.get("segments", report),
                     "churn": report,
                     "top_products": [{"name": n, "amount": a} for n, a in tops]})


# ═════════════════════════════════════════════════════════════════════
#  ③ 复购提醒引擎
# ═════════════════════════════════════════════════════════════════════
class RepurchaseCapability(Capability):
    """
    复购提醒 —— 按品类可配置周期，产出「今天该联系谁」。

    ⛔ **周期必须按品类可配**（不是固定 7 天）
       调研结论：餐饮按周、生鲜 3–7 天、美业按疗程周期、宠物按驱虫周期
       → 周期由商家自己填，这里只负责算
    """

    id = "common.repurchase"
    name = "复购提醒"
    category = "公用工具"
    desc = "按复购周期算出该联系的客户，产出触达名单与话术"
    inputs = ["customers", "cycle_days", "as_of"]
    outputs = ["plan", "core", "grow", "churn"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        customers = inputs.get("customers") or []
        cycle_days = int(inputs.get("cycle_days") or 7)
        if not customers:
            return CapabilityResult(ok=False, error="没有客户数据",
                                    degrade="还没有客户数据")

        # ⛔ 本地算，不依赖 groupon 的 BusinessLedger（那个耦合太重）
        #    简化模型：每个客户有 last_buy 和 cycle_days
        today = inputs.get("as_of")
        core, grow, churn = [], [], []
        for c in customers:
            if not isinstance(c, dict):
                continue
            try:
                last = float(c.get("last_buy_ts") or 0)
            except (TypeError, ValueError):
                continue
            if not last:
                continue
            days = int(c.get("cycle_days") or cycle_days)
            import time
            elapsed = (time.time() - last) / 86400
            item = {"name": c.get("name", ""), "days_since": round(elapsed, 1),
                    "cycle_days": days,
                    "amount": c.get("amount", 0),
                    "items": c.get("items", [])}
            if elapsed >= days * 1.3:
                churn.append(item)
            elif elapsed >= days * 0.8:
                grow.append(item)
            else:
                core.append(item)

        churn.sort(key=lambda x: -x["days_since"])
        grow.sort(key=lambda x: -x["days_since"])
        ctx.cost(0.0, "复购提醒（本地计算）")
        return CapabilityResult(
            ok=True,
            outputs={"plan": {"core": core, "grow": grow, "churn": churn},
                     "core": core, "grow": grow, "churn": churn})


# ═════════════════════════════════════════════════════════════════════
#  ④ 群发合规排期器
# ═════════════════════════════════════════════════════════════════════
class BroadcastQuotaCapability(Capability):
    """
    群发合规排期器。

    ⭐ **硬约束**（企业微信官方文档）：
       每个客户 / 客户群 **每个自然月最多只能接收 4 条**企业群发消息
       → 商家普遍「发了没人看 / 发多了被限」
       → 排期器帮商家**不浪费这 4 条**

    ⛔ **只排期，不发送**（微信规范禁止批量机器生成内容）
    """

    id = "common.broadcast_quota"
    name = "群发合规排期"
    category = "公用工具"
    desc = "按企微「每客户每群每月最多 4 条」的硬约束排群发计划"
    inputs = ["campaigns", "as_of"]
    outputs = ["schedule", "violations"]
    status = "ready"

    MONTHLY_LIMIT = 4

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        camps = inputs.get("campaigns") or []
        if not camps:
            return CapabilityResult(ok=False, error="没有群发计划",
                                    degrade="没有要排的群发")

        import time
        now = float(inputs.get("as_of") or time.time())
        month_start = now - 30 * 86400

        used: dict[str, int] = {}
        for c in camps:
            ts = float(c.get("ts") or 0)
            if ts >= month_start:
                k = c.get("target", "default")
                used[k] = used.get(k, 0) + 1

        schedule, violations = [], []
        for c in camps:
            target = c.get("target", "default")
            n = used.get(target, 0)
            if n >= self.MONTHLY_LIMIT:
                violations.append({
                    "target": target, "count": n,
                    "reason": f"本月已排 {n} 条，超过企微上限 "
                              f"{self.MONTHLY_LIMIT} 条/客户/群/月"})
            else:
                used[target] = n + 1
            schedule.append({**c, "month_count": used.get(target, 0),
                             "limit": self.MONTHLY_LIMIT})

        ctx.cost(0.0, "群发排期（本地规则）")
        return CapabilityResult(
            ok=True,
            outputs={"schedule": schedule, "violations": violations},
            notes=[{"limit": self.MONTHLY_LIMIT,
                    "violations": len(violations)}])


# ═════════════════════════════════════════════════════════════════════
#  ⑤ 获客渠道记账与归因
# ═════════════════════════════════════════════════════════════════════
class ChannelAttributionCapability(Capability):
    """
    获客渠道记账 + 分渠道归因。

    ⭐ 调研核心发现：
       「获客投入无法量化回报」（IDC：数字化投入仅 40–50% 转化为可见成果）
       → 商家不知道哪条渠道有效 → 钱花错地方
       → 工具形态：**每渠道 投入 / 进店 / 成交 / 复购 / 获客成本**
    """

    id = "common.channel_attribution"
    name = "获客渠道归因"
    category = "公用工具"
    desc = "按渠道算投入/成交/获客成本，找出真正有效的获客渠道"
    inputs = ["channels"]
    outputs = ["roi", "best", "worst"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        chans = inputs.get("channels") or []
        if not chans:
            return CapabilityResult(ok=False, error="没有渠道数据",
                                    degrade="还没有渠道数据")

        roi = []
        for c in chans:
            if not isinstance(c, dict):
                continue
            spend = float(c.get("spend") or 0)
            orders = int(c.get("orders") or 0)
            revenue = float(c.get("revenue") or 0)
            cac = (spend / orders) if orders else None
            roi.append({
                "channel": c.get("name", ""),
                "spend": spend, "orders": orders, "revenue": revenue,
                "cac": round(cac, 2) if cac is not None else None,
                "roi": round((revenue - spend) / spend, 3) if spend else None,
                "aov": round(revenue / orders, 2) if orders else None,
            })

        roi.sort(key=lambda x: -(x["roi"] if x["roi"] is not None else -999))
        ctx.cost(0.0, "渠道归因（本地计算）")
        return CapabilityResult(
            ok=True,
            outputs={"roi": roi,
                     "best": roi[0] if roi else None,
                     "worst": roi[-1] if roi else None})


CAPABILITIES = [
    OrderParseCapability(),
    CustomerInsightCapability(),
    RepurchaseCapability(),
    BroadcastQuotaCapability(),
    ChannelAttributionCapability(),
]
