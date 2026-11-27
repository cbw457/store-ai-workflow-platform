# -*- coding: utf-8 -*-
"""
烘焙 · 行业增值包
=====================

⭐ 为什么烘焙值得做
──────────────────
· 调研：国标集中在**质量通则**（可外化为可执行校验）
  GB/T 20981-2021《面包质量通则》、GB/T 20977-2024《糕点质量通则》
  GB/T 30645-2014《糕点分类》、GB/T 19855-2023《月饼质量通则》
· 老板真痛点：
  ① **当日售罄率**（今天该做多少，靠猜）
  ② **隔夜报损**（做多了全扔，扔了就是纯亏）
  ③ **保质期标签**（写错了会被投诉）
  ④ **定制蛋糕备注**（写字、口味、尺寸全靠人记）
"""

from __future__ import annotations

import sys
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class RecipeCostCapability(Capability):
    """
    配方克重与成本换算。

    ⭐ 烘焙的利润藏在配方里：同样的面粉，
       换个克重成本差 20%，而新手根本算不清
    """

    id = "bakery.recipe_cost"
    name = "配方成本换算"
    category = "烘焙"
    desc = "按配方克重和原料价算单份成本与毛利，标出最赚钱的料"
    inputs = ["recipe", "materials", "price"]
    outputs = ["cost", "margin", "material_rank"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        recipe = inputs.get("recipe") or {}
        mats = inputs.get("materials") or {}
        if not recipe:
            return CapabilityResult(ok=False, error="没有配方",
                                    degrade="还没有配方数据")
        try:
            price = float(inputs.get("price") or 0)
        except (TypeError, ValueError):
            price = 0.0

        total_cost = 0.0
        detail, missing = [], []
        for name, g in (recipe.get("items") or {}).items():
            try:
                gram = float(g)
            except (TypeError, ValueError):
                continue
            unit = float(mats.get(name, 0))     # 元/克
            if unit <= 0:
                missing.append(name)
                continue
            c = gram * unit
            total_cost += c
            detail.append({"material": name, "gram": gram,
                           "unit_price": unit, "cost": round(c, 3)})

        detail.sort(key=lambda d: -d["cost"])
        margin = ((price - total_cost) / price) if price else 0
        ctx.cost(0.0, "配方成本（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "cost": round(total_cost, 2), "price": price,
            "margin": round(margin, 4), "margin_pct": f"{margin*100:.0f}%",
            "detail": detail, "material_rank": detail,
            "missing_materials": missing})


class SellThroughCapability(Capability):
    """
    当日售罄率 + 截单建议 + 隔夜报损。

    ⭐ 这是烘焙老板每天都要做的决定：**明天做多少**
       → 做多了全扔（隔夜报损），做少了不够卖（断货）
       → 本能力按历史给**明日产量建议**
    """

    id = "bakery.sellthrough"
    name = "售罄率与产量建议"
    category = "烘焙"
    desc = "算当日售罄率，按历史给明日产量建议，估算隔夜报损"
    inputs = ["history", "today"]
    outputs = ["rate", "suggestion", "waste"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        hist = inputs.get("history") or []
        today = inputs.get("today") or {}
        if not hist and not today:
            return CapabilityResult(ok=False, error="没有数据",
                                    degrade="需要历史或今日数据")

        rates = []
        for h in hist:
            if not isinstance(h, dict):
                continue
            try:
                made = float(h.get("made") or 0)
                sold = float(h.get("sold") or 0)
            except (TypeError, ValueError):
                continue
            if made > 0:
                rates.append(sold / made)
        avg_rate = sum(rates) / len(rates) if rates else 0.8

        made = float(today.get("made") or 0)
        sold = float(today.get("sold") or 0)
        rate = (sold / made) if made else 0
        waste = round(max(0.0, made - sold), 2)

        # 明日产量建议：按平均售罄率反推
        tomorrow_made = 0.0
        if today.get("planned"):
            try:
                tomorrow_made = round(float(today["planned"]) * avg_rate, 2)
            except (TypeError, ValueError):
                tomorrow_made = 0.0

        ctx.cost(0.0, "售罄率计算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "today_rate": round(rate, 4),
            "today_rate_pct": f"{rate*100:.0f}%",
            "avg_rate": round(avg_rate, 4),
            "waste_today": waste,
            "suggest_made_tomorrow": tomorrow_made,
            "hint": (f"历史平均售罄 {avg_rate*100:.0f}% → "
                     f"明日建议做 {tomorrow_made:.0f} 个"
                     if tomorrow_made else "记一次今日数据就能给建议了")})


class ShelfLifeLabelCapability(Capability):
    """
    保质期标签生成 + 合规校验。

    ⭐ 依据：GB/T 20981-2021 / GB/T 20977-2024
       标签必含：品名、配料、生产日期、保质期、储存条件、生产者
       → 写漏一项就可能被投诉
    """

    id = "bakery.shelf_life_label"
    name = "保质期标签"
    category = "烘焙"
    desc = "按国标必填项生成保质期标签，缺项会报出来"
    inputs = ["products"]
    outputs = ["labels", "missing_fields"]
    status = "ready"

    REQUIRED = ["品名", "配料", "生产日期", "保质期", "储存条件", "生产者信息"]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        prods = inputs.get("products") or []
        if not prods:
            return CapabilityResult(ok=False, error="没有产品",
                                    degrade="还没有产品信息")

        labels, missing_all = [], []
        for p in prods:
            if not isinstance(p, dict):
                continue
            fields = p.get("fields") or {}
            missing = [f for f in self.REQUIRED if not fields.get(f)]
            lines = [f"【{fields.get('品名', p.get('name', '未命名'))}】"]
            for f in self.REQUIRED:
                if fields.get(f):
                    lines.append(f"{f}：{fields[f]}")
                else:
                    lines.append(f"{f}：__________")
            labels.append({"name": p.get("name", ""),
                           "text": "\n".join(lines),
                           "missing": missing})
            if missing:
                missing_all.append({"name": p.get("name", ""),
                                    "missing": missing})

        ctx.cost(0.0, "标签生成（本地模板）")
        return CapabilityResult(ok=True, outputs={
            "labels": labels, "missing_fields": missing_all,
            "required_fields": self.REQUIRED,
            "note": "依据 GB/T 20981-2021 / GB/T 20977-2024"})


class CustomOrderCapability(Capability):
    """
    定制蛋糕订单板（备注 / 尺寸 / 写字 / 交付时间）。

    ⭐ 定制蛋糕是烘焙店利润最高的品类，但**信息最乱**
       → 写字内容写在便利贴上 → 交错了就是事故
    """

    id = "bakery.custom_order"
    name = "定制订单板"
    category = "烘焙"
    desc = "整理定制订单的尺寸/口味/写字/交付时间，标出信息不全的"
    inputs = ["orders"]
    outputs = ["board", "incomplete", "timeline"]
    status = "ready"

    REQUIRED = ["尺寸", "口味", "写字内容", "交付时间", "客户电话"]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        orders = inputs.get("orders") or []
        if not orders:
            return CapabilityResult(ok=False, error="没有订单",
                                    degrade="还没有定制订单")

        board, incomplete, timeline = [], [], []
        for o in orders:
            if not isinstance(o, dict):
                continue
            rec = {"customer": o.get("customer", ""),
                    "size": o.get("size", ""), "flavor": o.get("flavor", ""),
                    "text": o.get("text", ""),
                    "pickup_at": o.get("pickup_at", ""),
                    "phone": o.get("phone", ""),
                    "note": o.get("note", "")}
            missing = [f for f in self.REQUIRED if not rec.get(
                {"尺寸": "size", "口味": "flavor", "写字内容": "text",
                 "交付时间": "pickup_at", "客户电话": "phone"}[f])]
            rec["missing"] = missing
            board.append(rec)
            if missing:
                incomplete.append(rec)
            if rec.get("pickup_at"):
                timeline.append({"customer": rec["customer"],
                                 "pickup_at": rec["pickup_at"]})

        timeline.sort(key=lambda x: str(x["pickup_at"]))
        ctx.cost(0.0, "定制订单整理（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "board": board, "incomplete": incomplete, "timeline": timeline,
            "incomplete_count": len(incomplete)})


CAPABILITIES = [
    RecipeCostCapability(),
    SellThroughCapability(),
    ShelfLifeLabelCapability(),
    CustomOrderCapability(),
]
