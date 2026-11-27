# -*- coding: utf-8 -*-
"""
餐饮 · 行业增值包
=====================

⭐ 为什么餐饮是优先级最高的行业包
────────────────────────────────
2026-11-24 调研：
  · **国标最密集** → 说明标准化程度最高，功能可外化为可执行校验
    GB/T 42966-2023《餐饮业反食品浪费管理通则》（2023-06-09 实施）
    GB 31654-2021《餐饮服务通用卫生规范》（留样，强标）
  · 老板真实痛点：翻台靠估、损耗看不出、备货超了变浪费、留样补不齐
  · **通用底座复用度最高**：选品→出稿→收单→复购 这条链完全通用

⚠️ 本包是「插件」，装上就多能力；不装平台照常工作。
"""

from __future__ import annotations

import sys
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class TableTurnoverCapability(Capability):
    """
    翻台预测与排班建议。

    ⭐ 翻台率是餐饮老板最关心的指标之一
       但「今天忙不忙」全凭感觉 → 备货备错、人手备错
    """

    id = "catering.table_turnover"
    name = "翻台预测与排班"
    category = "餐饮"
    desc = "按历史订单推今天的翻台与备货人手，给出排班建议"
    inputs = ["history", "date"]
    outputs = ["forecast", "staffing"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        hist = inputs.get("history") or []
        if not hist:
            return CapabilityResult(ok=False, error="没有历史数据",
                                    degrade="至少要一周历史才能预测")
        # 简化模型：按星期几取平均（餐饮有很强的周内规律）
        buckets: dict[int, list[float]] = {}
        for h in hist:
            if not isinstance(h, dict):
                continue
            try:
                wd = int(h.get("weekday", 0))
                orders = float(h.get("orders") or 0)
            except (TypeError, ValueError):
                continue
            buckets.setdefault(wd, []).append(orders)
        if not buckets:
            return CapabilityResult(ok=False, error="历史数据格式不对",
                                    degrade="看不懂历史数据")

        target = int(inputs.get("weekday") or 0)
        samples = buckets.get(target) or [
            v for vs in buckets.values() for v in vs]
        if not samples:
            return CapabilityResult(ok=False, error="样本不足",
                                    degrade="历史数据还不够")
        avg = sum(samples) / len(samples)
        peak = max(samples)
        # 人手建议：每 8 桌配 1 个服务员，按平均桌数算
        tables = avg / max(1.0, (float(inputs.get("turns_per_table") or 2.0)))
        staff = max(1, int(round(tables / 8)))

        ctx.cost(0.0, "翻台预测（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "forecast": {"avg_orders": round(avg, 1),
                         "peak_orders": peak,
                         "sample_days": len(samples)},
            "staffing": {"suggest_staff": staff,
                         "tables_estimate": round(tables, 1),
                         "note": "按每 8 桌 1 人估，实际按门店情况调"}})


class DishMarginCapability(Capability):
    """
    菜品毛利与 ABC 分级。

    ⭐ 餐饮老板最怕「看着赚钱其实亏钱」
       → 算不清单品毛利 → 不知道该砍哪个菜
    """

    id = "catering.dish_margin"
    name = "菜品毛利与ABC分级"
    category = "餐饮"
    desc = "算每个菜的毛利并分ABC级，标出该砍的和该推的"
    inputs = ["dishes"]
    outputs = ["margin", "abc", "advice"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        dishes = inputs.get("dishes") or []
        if not dishes:
            return CapabilityResult(ok=False, error="没有菜品数据",
                                    degrade="还没有菜品数据")

        rows = []
        for d in dishes:
            if not isinstance(d, dict):
                continue
            try:
                price = float(d.get("price") or 0)
                cost = float(d.get("cost") or 0)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            margin = (price - cost) / price
            rows.append({"name": d.get("name", ""), "price": price,
                         "cost": cost, "margin": round(margin, 4),
                         "margin_pct": f"{margin*100:.0f}%",
                         "sales": float(d.get("sales") or 0)})

        if not rows:
            return CapabilityResult(ok=False, error="菜品数据算不出毛利",
                                    degrade="价格或成本缺失")

        # ABC：按销售额降序，前 70% 为 A，20% B，10% C
        rows.sort(key=lambda r: -r["sales"])
        total = sum(r["sales"] for r in rows) or 1
        cum = 0
        for r in rows:
            cum += r["sales"] / total
            r["abc"] = "A" if cum <= 0.7 else ("B" if cum <= 0.9 else "C")

        advice = []
        for r in rows:
            if r["margin"] < 0.3 and r["sales"] > 0:
                advice.append(f"「{r['name']}」毛利只有 {r['margin_pct']}，"
                              f"销量还不低 → 建议提价或降本")
            if r["margin"] < 0:
                advice.append(f"⛔「{r['name']}」毛利为负 —— 每卖一份亏一份")
            if r["abc"] == "C" and r["margin"] > 0.6:
                advice.append(f"「{r['name']}」毛利高但卖得少 → 建议推到主推位")

        ctx.cost(0.0, "菜品毛利计算（本地计算）")
        return CapabilityResult(ok=True,
                                outputs={"margin": rows, "abc": rows,
                                         "advice": advice})


class FoodSampleCapability(Capability):
    """
    留样与效期台账。

    ⭐ 依据：GB 31654-2021《餐饮服务通用卫生规范》（食品安全**强标**）
       每餐食品成品留样 **125g**、冷冻 **(-18℃以下)** 48 小时内
       → 抽检时拿不出留样记录是要罚的
    """

    id = "catering.food_sample"
    name = "留样与效期台账"
    category = "餐饮"
    desc = "按餐饮通用卫生规范记录每餐留样与效期，缺项自动报出来"
    inputs = ["samples"]
    outputs = ["ledger", "missing", "expired"]
    status = "ready"

    STANDARD_GRAM = 125
    STANDARD_HOURS = 48

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        samples = inputs.get("samples") or []
        ledger, missing, expired = [], [], []
        for s in samples:
            if not isinstance(s, dict):
                continue
            rec = {"date": s.get("date", ""), "meal": s.get("meal", ""),
                   "dish": s.get("dish", ""), "gram": float(s.get("gram") or 0),
                   "temp": s.get("temp", ""), "keeper": s.get("keeper", ""),
                   "expire_at": s.get("expire_at", 0)}
            ledger.append(rec)
            if rec["gram"] < self.STANDARD_GRAM:
                missing.append({**rec, "issue":
                                f"留样量 {rec['gram']:.0f}g "
                                f"< 标准 {self.STANDARD_GRAM}g"})
            if rec["expire_at"]:
                import time
                try:
                    if float(rec["expire_at"]) < time.time():
                        expired.append(rec)
                except (TypeError, ValueError):
                    pass

        ctx.cost(0.0, "留样台账（本地记录）")
        return CapabilityResult(ok=True,
                                outputs={"ledger": ledger, "missing": missing,
                                         "expired": expired,
                                         "standard": {
                                             "gram": self.STANDARD_GRAM,
                                             "hours": self.STANDARD_HOURS,
                                             "basis": "GB 31654-2021"}})


class AntiWasteCapability(Capability):
    """
    反食品浪费提醒（GB/T 42966-2023）。

    ⭐ 依据：GB/T 42966-2023《餐饮业反食品浪费管理通则》（2023-06-09 实施）
       适用范围：**各类餐饮服务提供者和网络餐饮服务平台**
       → 调研发现「七成商家表示不会提供小份菜」〔B〕
       → 本能力给的是**可执行的提醒清单**，不是空泛倡议
    """

    id = "catering.anti_waste"
    name = "反食品浪费提醒"
    category = "餐饮"
    desc = "按GB/T 42966-2023给点小份菜、备餐过量、剩菜打包等可执行提醒"
    inputs = ["menu", "order"]
    outputs = ["reminders", "small_portion_available"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        menu = inputs.get("menu") or []
        order = inputs.get("order") or {}
        reminders = []

        names = [m.get("name", "") for m in menu if isinstance(m, dict)]
        has_small = any(("小份" in n or "例" in n) for n in names)
        if not has_small and names:
            reminders.append("建议至少 2 道菜提供小份选项"
                             "（GB/T 42966-2023 要求提供适量化选择）")
        if len(names) >= 10:
            reminders.append(f"菜单 {len(names)} 道偏多 → 建议做『精选/全量』分层，"
                             f"减少点单时的选择困难")

        qty = sum(float(o.get("qty") or 0) for o in order.values()
                  if isinstance(o, dict))
        people = float(order.get("people") or 0)
        if people and qty:
            per = qty / people
            if per > 2.5:
                reminders.append(f"人均点 {per:.1f} 份，偏多 → "
                                 f"下单时可提示『够吃了吗』")
            elif per < 0.8:
                reminders.append(f"人均 {per:.1f} 份，偏少 → "
                                 f"建议加一道主食或汤")

        reminders.append("顾客剩菜时主动提供打包（不额外收费）")

        ctx.cost(0.0, "反浪费提醒（本地规则）")
        return CapabilityResult(ok=True,
                                outputs={"reminders": reminders,
                                         "small_portion_available": has_small})


CAPABILITIES = [
    TableTurnoverCapability(),
    DishMarginCapability(),
    FoodSampleCapability(),
    AntiWasteCapability(),
]
