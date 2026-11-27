# -*- coding: utf-8 -*-
"""
便利店 / 商超 · 行业增值包
============================

⭐ 为什么这个行业值得做
──────────────────────
· 调研：电子系统采用率 70.6%，但便利店/商超**成熟收银 SaaS 已覆盖**
  → 差异化低 → 所以本包只做**收银 SaaS 不做的**
· 真正的痛点：
  ① **临期分级**（收银系统只管进销存，不管"今天该打折的"）
  ② **坪效/客流转化**（店开得好不好，缺一个直观答案）
  ③ **SKU 过多导致缺货**（便利店 SKU 通常 2000+）

依据：GB/T 22502-2025《超市销售生鲜农产品管理技术规范》
     GB/T 33493-2017《零售商采购规程》
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class ExpiryDiscountCapability(Capability):
    """
    临期分级与建议折扣。

    ⭐ 便利店最赚钱的动作：**把临期货在过期前卖掉**
       → 但打折多少、什么时候打，靠人判断
       → 本能力给**可执行的折扣表**

    ⚠️ **折扣建议由商家拍板** —— 平台只给分级和区间
    """

    id = "retail.expiry_discount"
    name = "临期分级与折扣建议"
    category = "便利店"
    desc = "按剩余天数给临期分级，给出建议折扣区间（商家定最终价）"
    inputs = ["items", "policy"]
    outputs = ["graded", "suggestions", "value_at_risk"]
    status = "ready"

    DEFAULT_POLICY = [
        {"days": 7, "discount": 0.5, "label": "临期"},
        {"days": 3, "discount": 0.7, "label": "紧急"},
        {"days": 1, "discount": 0.85, "label": "清仓"},
    ]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        items = inputs.get("items") or []
        if not items:
            return CapabilityResult(ok=False, error="没有商品",
                                    degrade="没有商品数据")
        policy = inputs.get("policy") or self.DEFAULT_POLICY
        now = time.time()

        graded, risk = [], 0.0
        for it in items:
            if not isinstance(it, dict):
                continue
            exp = it.get("expire_at")
            if not exp:
                continue
            try:
                days = (float(exp) - now) / 86400
            except (TypeError, ValueError):
                continue
            try:
                cost = float(it.get("cost") or 0)
                price = float(it.get("price") or 0)
                qty = float(it.get("qty") or 0)
            except (TypeError, ValueError):
                continue
            rule = None
            for p in policy:
                if days <= float(p.get("days", 0)):
                    rule = p
                    break
            rec = {"name": it.get("name", ""), "days_left": round(days, 1),
                   "qty": qty, "cost": cost, "price": price}
            if rule:
                d = float(rule.get("discount", 0))
                rec["label"] = rule.get("label", "")
                rec["suggest_discount"] = f"{d*100:.0f}%"
                rec["suggest_price"] = round(price * (1 - d), 2)
                rec["loss_at_cost"] = round(cost * qty, 2)
                risk += cost * qty
                if rec["suggest_price"] < cost:
                    rec["note"] = "⚠️ 建议价低于成本，确认是否清仓"
            else:
                rec["label"] = "正常"
            graded.append(rec)

        graded.sort(key=lambda r: r["days_left"])
        ctx.cost(0.0, "临期分级（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "graded": graded, "value_at_risk": round(risk, 2),
            "urgent_count": len([g for g in graded
                                 if g.get("label") and g["label"] != "正常"])})


class StoreEfficiencyCapability(Capability):
    """
    门店坪效与客流转化。

    ⭐ 便利店老板最常问的两句：「我这店赚钱吗」「人怎么不多」
       → 本能力把「客流 × 转化 × 客单」拆开
       → 定位到**到底卡在哪一环**
    """

    id = "retail.store_efficiency"
    name = "门店坪效与转化"
    category = "便利店"
    desc = "拆开客流/转化/客单/坪效，定位门店效率卡在哪一环"
    inputs = ["store", "history"]
    outputs = ["metrics", "bottleneck", "compare"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        store = inputs.get("store") or {}
        hist = inputs.get("history") or []
        if not store:
            return CapabilityResult(ok=False, error="没有门店数据",
                                    degrade="还没有门店信息")

        area = float(store.get("area") or 0)
        try:
            foot = float(store.get("footfall") or 0)
            tx = float(store.get("transactions") or 0)
            revenue = float(store.get("revenue") or 0)
        except (TypeError, ValueError):
            foot = tx = revenue = 0.0

        conv = round(tx / foot, 4) if foot else 0
        aov = round(revenue / tx, 2) if tx else 0
        per_sqm = round(revenue / area, 2) if area else 0

        # 卡点定位
        bottleneck = "数据不足"
        if foot and tx and revenue:
            if conv < 0.25:
                bottleneck = ("转化率低（客流进店多但成交少）→ "
                              "查：商品陈列、收银速度、店员招呼")
            elif aov < 20:
                bottleneck = ("客单价低 → 查：连带销售、堆头、组合优惠")
            elif per_sqm < 1000:
                bottleneck = "坪效偏低 → 查：品类结构、周转、位置"
            else:
                bottleneck = "各项指标正常"

        # 与历史对比
        compare = []
        for h in hist:
            if not isinstance(h, dict):
                continue
            compare.append({"date": h.get("date", ""),
                            "revenue": h.get("revenue", 0),
                            "footfall": h.get("footfall", 0)})

        ctx.cost(0.0, "门店效率（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "metrics": {"footfall": foot, "transactions": tx,
                        "revenue": revenue, "conversion": conv,
                        "aov": aov, "revenue_per_sqm": per_sqm,
                        "area": area},
            "bottleneck": bottleneck, "compare": compare})


class SkuCapability(Capability):
    """
    SKU 精简建议（便利店的 2000 SKU 问题）。

    ⭐ 便利店 SKU 过多 → 缺货多、备货难、库存周转慢
       → 本能力找出**卖不动又占地方的 SKU**
    """

    id = "retail.sku_optimizer"
    name = "SKU 精简建议"
    category = "便利店"
    desc = "找出滞销占位 SKU，给出精简与调换建议"
    inputs = ["skus", "period"]
    outputs = ["dead", "star", "suggestions"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        skus = inputs.get("skus") or []
        if not skus:
            return CapabilityResult(ok=False, error="没有 SKU 数据",
                                    degrade="还没有 SKU 台账")
        period = int(inputs.get("period") or 30)

        dead, star = [], []
        for s in skus:
            if not isinstance(s, dict):
                continue
            try:
                sold = float(s.get("sold") or 0)
                qty = float(s.get("qty") or 0)
                cost = float(s.get("cost") or 0)
            except (TypeError, ValueError):
                continue
            rate = sold / qty if qty else 0
            rec = {"name": s.get("name", ""), "sold": sold, "qty": qty,
                   "sell_rate": round(rate, 4),
                   "capital": round(cost * qty, 2)}
            if qty > 0 and rate < 0.1:
                dead.append(rec)
            elif rate >= 0.6:
                star.append(rec)

        dead.sort(key=lambda r: -r["capital"])
        star.sort(key=lambda r: -r["sold"])
        capital = round(sum(r["capital"] for r in dead), 2)

        suggestions = []
        if dead:
            suggestions.append(f"{len(dead)} 个 SKU 30 天动销率 <10%，"
                               f"占用资金约 {capital:.0f} 元 → 建议精简或换位")
        if star:
            suggestions.append(f"{len(star)} 个 SKU 动销率高 → 建议加量、"
                               f"放堆头、提到黄金层位")
        if not suggestions:
            suggestions.append("动销分布正常，暂时无需调整")

        ctx.cost(0.0, "SKU 分析（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "dead": dead, "star": star, "suggestions": suggestions,
            "dead_capital": capital, "period_days": period})


CAPABILITIES = [
    ExpiryDiscountCapability(),
    StoreEfficiencyCapability(),
    SkuCapability(),
]
