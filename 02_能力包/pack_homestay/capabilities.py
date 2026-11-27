# -*- coding: utf-8 -*-
"""
民宿 / 旅宿 · 行业增值包
==========================

⭐ 民宿行业的独特性
────────────────────
· **房态是硬约束**（一间房一天只能卖一次）→ 超卖 = 事故
· **渠道多且要分账**（OTA、美团、抖音、线下）→ 对账是核心痛点
· **淡旺季定价** → 定价是利润关键
· **差评杀伤力大** → 卫生/服务问题的预警

依据：GB/T 41648-2022《旅游民宿基本要求与等级划分》
     GB/T 39000-2020《乡村民宿服务质量规范》
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class RoomAvailabilityCapability(Capability):
    """房态日历与超卖检测。"""

    id = "homestay.room_availability"
    name = "房态日历"
    category = "民宿"
    desc = "按房型和日期算可用房量，检出超卖与空置"
    inputs = ["rooms", "bookings"]
    outputs = ["calendar", "oversold", "vacant"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        rooms = inputs.get("rooms") or []
        bookings = inputs.get("bookings") or []
        if not rooms:
            return CapabilityResult(ok=False, error="没有房型数据",
                                    degrade="还没有房型")

        total_by_type: dict[str, int] = {}
        for r in rooms:
            if isinstance(r, dict):
                t = r.get("type", "标准房")
                total_by_type[t] = total_by_type.get(t, 0) + int(r.get("count") or 1)

        used: dict[tuple, int] = {}
        for b in bookings:
            if not isinstance(b, dict):
                continue
            t = b.get("type", "标准房")
            s, e = b.get("start"), b.get("end")
            if not (s and e):
                continue
            try:
                cur = int(s); end = int(e)
            except (TypeError, ValueError):
                continue
            for d in range(cur, end):
                used[(t, d)] = used.get((t, d), 0) + 1

        calendar, oversold, vacant = [], [], []
        for t, total in total_by_type.items():
            days = sorted({d for (tt, d) in used if tt == t}) or [0]
            for d in days:
                u = used.get((t, d), 0)
                rec = {"type": t, "date": d, "total": total, "booked": u,
                       "available": total - u}
                if u > total:
                    rec["alert"] = "⛔ 超卖"
                    oversold.append(rec)
                elif total - u == 0:
                    rec["alert"] = "满房"
                calendar.append(rec)
        for c in calendar:
            if c.get("available", 0) > 0 and c.get("date", 0) > 0:
                vacant.append(c)

        ctx.cost(0.0, "房态计算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "calendar": calendar, "oversold": oversold, "vacant": vacant,
            "oversold_count": len(oversold)})


class ChannelSettlementCapability(Capability):
    """
    渠道分销对账。

    ⭐ 民宿最痛的是**对账**：多渠道佣金规则不同，
       平台抽成、服务费、优惠券分摊算不清 → 一月底就是噩梦
    """

    id = "homestay.channel_settlement"
    name = "渠道对账"
    category = "民宿"
    desc = "按渠道算应收、佣金、实收，标出对不上的账"
    inputs = ["orders", "channels"]
    outputs = ["by_channel", "total", "disputes"]
    status = "ready"

    DEFAULT = {"携程": 0.12, "美团": 0.10, "抖音": 0.05,
               "飞猪": 0.12, "小红书": 0.0, "自有渠道": 0.0}

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        orders = inputs.get("orders") or []
        if not orders:
            return CapabilityResult(ok=False, error="没有订单",
                                    degrade="还没有订单数据")
        rules = inputs.get("channels") or self.DEFAULT

        by_channel: dict[str, dict] = {}
        disputes = []
        for o in orders:
            if not isinstance(o, dict):
                continue
            ch = o.get("channel", "自有渠道")
            try:
                gross = float(o.get("amount") or 0)
                coupon = float(o.get("coupon") or 0)
            except (TypeError, ValueError):
                continue
            rate = float(rules.get(ch, 0))
            commission = round(gross * rate, 2)
            # 优惠券通常由平台或商家承担
            coupon_bearer = o.get("coupon_by", "平台")
            coupon_cost = coupon if coupon_bearer == "商家" else 0
            net = round(gross - commission - coupon_cost, 2)
            settled = o.get("settled")
            rec = by_channel.setdefault(ch, {
                "channel": ch, "orders": 0, "gross": 0.0, "commission": 0.0,
                "coupon_cost": 0.0, "net": 0.0, "rate": rate})
            rec["orders"] += 1
            rec["gross"] = round(rec["gross"] + gross, 2)
            rec["commission"] = round(rec["commission"] + commission, 2)
            rec["coupon_cost"] = round(rec["coupon_cost"] + coupon_cost, 2)
            rec["net"] = round(rec["net"] + net, 2)
            if settled is not None:
                try:
                    if abs(float(settled) - net) > 0.01:
                        disputes.append({
                            "order": o.get("no", ""), "channel": ch,
                            "expect": net, "settled": float(settled),
                            "diff": round(float(settled) - net, 2)})
                except (TypeError, ValueError):
                    pass

        total = round(sum(v["net"] for v in by_channel.values()), 2)
        ctx.cost(0.0, "渠道对账（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "by_channel": list(by_channel.values()), "total": total,
            "disputes": disputes, "dispute_count": len(disputes)})


class SeasonPricingCapability(Capability):
    """淡旺季定价参考（区间，不替商家定价）。"""

    id = "homestay.season_pricing"
    name = "淡旺季定价参考"
    category = "民宿"
    desc = "按历史入住率给淡旺季价格区间参考（最终价由商家定）"
    inputs = ["history"]
    outputs = ["seasons", "suggestion"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        hist = inputs.get("history") or []
        if not hist:
            return CapabilityResult(ok=False, error="没有历史数据",
                                    degrade="需要历史入住与价格数据")

        buckets: dict[int, list] = {}
        for h in hist:
            if not isinstance(h, dict):
                continue
            try:
                m = int(h.get("month", 0))
                price = float(h.get("price") or 0)
                occ = float(h.get("occupancy") or 0)
            except (TypeError, ValueError):
                continue
            if m and price:
                buckets.setdefault(m, []).append((price, occ))

        seasons = []
        for m, lst in sorted(buckets.items()):
            avg_p = sum(x[0] for x in lst) / len(lst)
            avg_o = sum(x[1] for x in lst) / len(lst)
            level = "旺季" if avg_o >= 0.75 else ("平季" if avg_o >= 0.45 else "淡季")
            seasons.append({"month": m, "avg_price": round(avg_p, 2),
                            "occupancy": round(avg_o, 3), "level": level})

        # 建议区间（±15%）
        for s in seasons:
            s["price_range"] = (f"{s['avg_price']*0.85:.0f} ~ "
                                f"{s['avg_price']*1.15:.0f} 元")

        ctx.cost(0.0, "定价参考（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "seasons": seasons,
            "suggestion": "旺季可试探上限，淡季宜保入住率（价格由你定）",
            "note": "平台只给区间参考，不参与定价"})


CAPABILITIES = [
    RoomAvailabilityCapability(),
    ChannelSettlementCapability(),
    SeasonPricingCapability(),
]
