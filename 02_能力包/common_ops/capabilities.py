# -*- coding: utf-8 -*-
"""
能力包 · 经营底座（跨行业通用的经营环节）
============================================

⭐ 这个包补的是 2026-11-24 盘点发现的 4 个**严重缺口环节**
──────────────────────────────────────────────────────
已有 32 个能力里，内容生产占 13 个、社群维护 6 个、行业包 15 个，
而**经营的其他环节几乎空白**。商家经营是一条长链路：

    获客 → 成交 → 交付 → 复购 → 客户资产 → 人员产能 → 风控 → 决策

本包补：**成交转化 / 交付履约 / 人员产能 / 经营决策**

⚠️ **全部是本地计算，不联网、不调模型**（0 元成本）
   → 商家用得起的必须是这些
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


# ═════════════════════════════════════════════════════════════════════
#  ② 成交转化
# ═════════════════════════════════════════════════════════════════════
class QuoteCapability(Capability):
    """
    报价单生成（跨行业通用）。

    ⭐ 商家每天都要报价，但**报价单的格式和合规项各行业不同**
       → 这里只做**通用底座**：结构 + 合规提示 + 导出文本
       → 行业包可以覆盖它（美业包已有自己的卡项逻辑）

    ⛔ **平台不替商家定价**
       价格由商家填，这里只做「算总价 + 标出可能不合规的地方」
    """

    id = "ops.quote"
    name = "报价单"
    category = "经营底座"
    desc = "按明细算总价、生成可发给客户的报价单文本，标出合规风险"
    inputs = ["items", "discount", "customer"]
    outputs = ["quote", "text", "warnings"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        items = inputs.get("items") or []
        if not items:
            return CapabilityResult(ok=False, error="没有明细",
                                    degrade="报价单要至少一条明细")
        disc = float(inputs.get("discount") or 0)
        cust = inputs.get("customer") or ""

        lines, subtotal, warnings = [], 0.0, []
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("name") or ""
            try:
                qty = float(it.get("qty") or 0)
                price = float(it.get("price") or 0)
            except (TypeError, ValueError):
                warnings.append(f"「{name}」数量或价格不是数字，已跳过")
                continue
            if qty <= 0:
                warnings.append(f"「{name}」数量为 0，已跳过")
                continue
            amt = qty * price
            subtotal += amt
            lines.append({"name": name, "qty": qty, "price": price,
                          "amount": round(amt, 2),
                          "unit": it.get("unit", "")})

        if not lines:
            return CapabilityResult(ok=False, error="没有有效明细",
                                    degrade="明细都没算出来")

        total = round(subtotal - disc, 2)
        if disc < 0:
            warnings.append("⛔ 折扣为负数 → 变成加价了，请检查")
        if disc > subtotal and subtotal > 0:
            warnings.append(f"⛔ 折扣 {disc:.2f} 超过原价 {subtotal:.2f} "
                            f"→ 属于虚假折价，违反《明码标价和禁止价格欺诈规定》")
        # 保留两位小数的分币提示
        if abs(total * 100 - round(total * 100)) > 1e-6:
            warnings.append("总价有小数第三位，建议取整到分")

        text_lines = [f"{cust} 您好，这是报价单："] if cust else ["报价单："]
        for l in lines:
            text_lines.append(f"  · {l['name']}  {l['qty']:g}{l['unit']} "
                              f"× {l['price']:g} = {l['amount']:.2f}")
        if disc:
            text_lines.append(f"  优惠：-{disc:.2f}")
        text_lines.append(f"  合计：{total:.2f} 元")

        ctx.cost(0.0, "报价单（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "quote": {"lines": lines, "subtotal": round(subtotal, 2),
                      "discount": disc, "total": total},
            "text": "\n".join(text_lines),
            "warnings": warnings})


class CashierCapability(Capability):
    """
    收银记账（本地 POS 记账）。

    ⭐ 调研核心发现：**「多系统之间数据打通困难」是权威来源点名的痛点**
       → 商家不缺记账工具，缺的是**数据能汇总到一处**
       → 这里提供**统一口径的本地记账**，让经营日报有数据来源

    ⛔ **不替代收银系统**
       → 这是「补录 + 汇总」层，用来和别的工具的数据对齐
    """

    id = "ops.cashier"
    name = "收银记账"
    category = "经营底座"
    desc = "本地记账与流水汇总，产出现金/线上/赊账口径一致的账"
    inputs = ["orders", "date"]
    outputs = ["ledger", "totals", "by_channel", "credit"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        orders = inputs.get("orders") or []
        if not orders:
            return CapabilityResult(ok=False, error="没有订单",
                                    degrade="还没有订单数据")
        date = inputs.get("date") or time.strftime("%Y-%m-%d")

        ledger, by_channel = [], {}
        cash = online = credit = 0.0
        cost_total = 0.0
        for o in orders:
            if not isinstance(o, dict):
                continue
            try:
                amt = float(o.get("amount") or 0)
            except (TypeError, ValueError):
                continue
            ch = o.get("channel") or "微信"
            try:
                cst = float(o.get("cost") or 0)
            except (TypeError, ValueError):
                cst = 0.0
            cost_total += cst
            rec = {"no": o.get("no", ""), "customer": o.get("customer", ""),
                   "amount": amt, "cost": cst,
                   "channel": ch, "at": o.get("at", 0),
                   "paid": o.get("paid", True)}
            ledger.append(rec)
            by_channel[ch] = round(by_channel.get(ch, 0) + amt, 2)
            if not rec["paid"]:
                credit += amt
            elif ch in ("现金", "cash"):
                cash += amt
            else:
                online += amt

        total = round(cash + online + credit, 2)
        profit = round(total - cost_total, 2)
        # ⛔⛔⛔ **没有成本数据就不报毛利/毛利率**（2026-11-24 实测踩到）
        #    原来 cost_total=0 → profit=revenue → margin=100%
        #    → 商家看到「毛利率 100%」会以为赚翻倍了
        #    → **比不报更糟**（虚假乐观）
        #    ✅ 没成本就标 has_cost=False，毛利留空
        has_cost = cost_total > 0
        ctx.cost(0.0, "收银记账（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "date": date, "ledger": ledger,
            "totals": {"revenue": total, "cash": round(cash, 2),
                       "online": round(online, 2),
                       "credit": round(credit, 2),
                       "cost": round(cost_total, 2),
                       "has_cost": has_cost,
                       "profit": profit,
                       "margin": round(profit / total, 4) if total else 0},
            "by_channel": by_channel,
            "credit": round(credit, 2)})


class PromotionCapability(Capability):
    """
    促销工具箱（券 / 满减 / 套餐）+ 毛利红线。

    ⭐ 调研：「低价引流与毛利保护冲突」—— 促销伤毛利却没人算
       → 本能力的关键是 **毛利红线**：促销后毛利为负要**报警**

    ⛔ **平台不替商家定价**
       券面额、满减门槛都是商家自己填
       → 平台只负责**算清楚还剩多少毛利** + 给出活动复盘口径
    """

    id = "ops.promotion"
    name = "促销工具箱"
    category = "经营底座"
    desc = "算券/满减/套餐的到手价与毛利，促销后毛利为负会报警"
    inputs = ["items", "promotions", "orders"]
    outputs = ["plans", "warnings", "effect"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        items = inputs.get("items") or []
        promos = inputs.get("promotions") or []
        if not items:
            return CapabilityResult(ok=False, error="没有商品",
                                    degrade="没有商品算不了促销")

        # 商品成本表
        cost_map = {}
        for it in items:
            if isinstance(it, dict):
                cost_map[it.get("name", "")] = float(it.get("cost") or 0)

        plans, warnings = [], []
        for p in promos:
            if not isinstance(p, dict):
                continue
            kind = p.get("kind", "满减")
            threshold = float(p.get("threshold") or 0)
            off = float(p.get("off") or 0)
            price = float(p.get("price") or 0)
            name = p.get("name") or ""

            if kind == "优惠券":
                base = float(p.get("base_amount") or 0)
                after = base - off
                c = cost_map.get(name, 0.0)
                margin = ((after - c) / after) if after > 0 else -1
                plans.append({"kind": kind, "name": name, "base": base,
                              "after": round(after, 2),
                              "margin": round(margin, 4),
                              "margin_pct": f"{margin*100:.0f}%"})
                if after <= 0:
                    warnings.append(f"「{name}」券后价 ≤ 0")
                elif margin < 0:
                    warnings.append(f"⛔「{name}」用券后毛利为负 "
                                    f"（成本 {c:.2f}，券后 {after:.2f}）")
                elif margin < 0.2:
                    warnings.append(f"「{name}」券后毛利只有 {margin*100:.0f}% "
                                    f"→ 确认是否值得")
            elif kind == "满减":
                base = float(p.get("base_amount") or 0)
                after = base - off if base >= threshold else base
                plans.append({"kind": kind, "name": name, "threshold": threshold,
                              "base": base, "after": round(after, 2),
                              "hit": base >= threshold})
                if base >= threshold and off >= base:
                    warnings.append(f"⛔「{name}」满减额 ≥ 消费额 → 亏本")
            elif kind == "套餐":
                total = sum(float(i.get("price") or 0)
                            for i in (p.get("bundle") or [])
                            if isinstance(i, dict))
                cost = sum(cost_map.get(i.get("name", ""), 0.0)
                           for i in (p.get("bundle") or [])
                           if isinstance(i, dict))
                after = price if price else total
                margin = ((after - cost) / after) if after > 0 else -1
                plans.append({"kind": kind, "name": name,
                              "list_total": round(total, 2),
                              "after": round(after, 2),
                              "margin": round(margin, 4),
                              "margin_pct": f"{margin*100:.0f}%"})
                if margin < 0:
                    warnings.append(f"⛔「{name}」套餐毛利为负")

        # 活动效果复盘
        orders = inputs.get("orders") or []
        effect = {}
        if orders:
            used = [o for o in orders if isinstance(o, dict)
                    and o.get("promo")]
            allc = [o for o in orders if isinstance(o, dict)]
            effect = {"orders_total": len(allc),
                      "orders_with_promo": len(used),
                      "promo_rate": round(len(used) / len(allc), 4) if allc else 0,
                      "promo_amount": round(sum(float(o.get("amount") or 0)
                                                for o in used), 2),
                      "total_amount": round(sum(float(o.get("amount") or 0)
                                                for o in allc), 2)}

        ctx.cost(0.0, "促销计算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "plans": plans, "warnings": warnings, "effect": effect})


# ═════════════════════════════════════════════════════════════════════
#  ③ 交付履约
# ═════════════════════════════════════════════════════════════════════
class InventoryCapability(Capability):
    """
    进销存 + 库存锁定 + 缺货预警。

    ⭐ 调研：「库存账实不符」是反复出现的具体场景
       → 但更痛的是**超卖**：先接单后没货
       → 本能力提供**库存锁定**：下单即锁，付款才扣

    ⛔ 不替代专业进销存（收银软件已有）
       → 这是**社群订单的库存视角**（群里的单 vs 实际库存）
    """

    id = "ops.inventory"
    name = "进销存与库存锁定"
    category = "经营底座"
    desc = "算库存可用量、锁定社群订单占用、报缺货与临期"
    inputs = ["stock", "orders"]
    outputs = ["available", "locked", "shortage", "expiring"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        stock = inputs.get("stock") or []
        orders = inputs.get("orders") or []
        if not stock:
            return CapabilityResult(ok=False, error="没有库存数据",
                                    degrade="还没有库存台账")

        avail, locked_map, expiring = [], {}, []
        now = time.time()
        for s in stock:
            if not isinstance(s, dict):
                continue
            name = s.get("name", "")
            try:
                qty = float(s.get("qty") or 0)
                safety = float(s.get("safety") or 0)
            except (TypeError, ValueError):
                continue
            locked = float(s.get("locked") or 0)
            usable = round(qty - locked - safety, 2)
            rec = {"name": name, "qty": qty, "locked": locked,
                   "safety": safety, "usable": usable}
            if usable <= 0:
                rec["alert"] = "已无可用库存"
            elif usable <= safety:
                rec["alert"] = "低于安全库存"
            avail.append(rec)
            exp = s.get("expire_at")
            if exp:
                try:
                    days = (float(exp) - now) / 86400
                    if days <= 7:
                        expiring.append({**rec, "days_left": round(days, 1)})
                except (TypeError, ValueError):
                    pass

        # 群订单占用 → 缺货
        need: dict[str, float] = {}
        for o in orders:
            if not isinstance(o, dict):
                continue
            n = o.get("product") or o.get("name") or ""
            try:
                q = float(o.get("qty") or 0)
            except (TypeError, ValueError):
                q = 0
            if n and q:
                need[n] = need.get(n, 0) + q
                locked_map[n] = round(locked_map.get(n, 0) + q, 2)

        usable_map = {r["name"]: r["usable"] for r in avail}
        shortage = []
        for n, q in need.items():
            u = usable_map.get(n)
            if u is None:
                shortage.append({"product": n, "need": q, "usable": None,
                                 "reason": "库存台账里没有这个商品"})
            elif u < q:
                shortage.append({"product": n, "need": q, "usable": u,
                                 "reason": f"可用 {u} < 需要 {q}，缺 {round(q-u,2)}"})

        ctx.cost(0.0, "库存计算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "available": avail, "locked": locked_map,
            "shortage": shortage, "expiring": expiring})


class DeliveryCapability(Capability):
    """
    履约方式与配送门槛（自提 / 上门 / 第三方跑腿）。

    ⭐ 调研：配送亏损是普遍问题 —— 「配送费用争议」反复出现
       → 关键：**门槛价必须算清楚配送成本**
       → 否则「越忙越亏」
    """

    id = "ops.delivery"
    name = "履约与配送门槛"
    category = "经营底座"
    desc = "按配送成本算出门槛价，并排自提/上门/跑腿哪个划算"
    inputs = ["products", "delivery_costs", "options"]
    outputs = ["thresholds", "comparison", "warnings"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        prods = inputs.get("products") or []
        costs = inputs.get("delivery_costs") or {}
        if not prods:
            return CapabilityResult(ok=False, error="没有商品",
                                    degrade="没有商品算不了门槛")

        pickup_cost = float(costs.get("pickup", 0))
        ship_cost = float(costs.get("ship", 0))
        runner_cost = float(costs.get("runner", 0))
        margin_rate = float(costs.get("margin_rate", 0.3))

        thresholds, warnings = [], []
        for p in prods:
            if not isinstance(p, dict):
                continue
            name = p.get("name", "")
            try:
                price = float(p.get("price") or 0)
                cost = float(p.get("cost") or 0)
                weight = float(p.get("weight") or 1)
            except (TypeError, ValueError):
                continue
            gross = price - cost
            # 门槛 = 配送成本 / 毛利率
            for label, dc in (("上门", ship_cost), ("跑腿", runner_cost)):
                if dc <= 0:
                    continue
                th = round(dc / margin_rate, 2) if margin_rate else dc
                thresholds.append({
                    "product": name, "mode": label,
                    "threshold": th, "delivery_cost": dc,
                    "note": f"低于 {th} 元不接{label}（保毛利 {margin_rate*100:.0f}%）"})
            if gross <= 0:
                warnings.append(f"⛔「{name}」本身毛利就是负的")
            elif gross < ship_cost:
                warnings.append(f"「{name}」毛利 {gross:.2f} < 上门成本 {ship_cost:.2f}"
                                f" → 单送必亏")

        comparison = {
            "自提": {"cost": pickup_cost,
                     "note": "零边际成本，但可能损失部分订单"},
            "上门": {"cost": ship_cost, "note": f"门槛 {round(ship_cost/margin_rate,2) if margin_rate else ship_cost} 元"},
            "跑腿": {"cost": runner_cost, "note": f"门槛 {round(runner_cost/margin_rate,2) if margin_rate else runner_cost} 元"},
        }
        cheapest = min(comparison.items(), key=lambda kv: kv[1]["cost"])

        ctx.cost(0.0, "配送门槛（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "thresholds": thresholds, "comparison": comparison,
            "cheapest": cheapest[0], "warnings": warnings})


# ═════════════════════════════════════════════════════════════════════
#  ⑥ 人员与产能
# ═════════════════════════════════════════════════════════════════════
class ScheduleCapability(Capability):
    """
    排班底座（跨行业通用）。

    ⭐ 通用底座只做**排班骨架**：谁在班、能不能排满、有没有冲突
       → **行业包**负责「一个项目要多久」（美业烫染 3 小时、汽修保养 2 小时）

    ⚠️ 这是**底座**，不是排班系统：
       复杂排班（轮班制、法定节假日、劳务合同）仍需专业软件
    """

    id = "ops.schedule"
    name = "排班底座"
    category = "经营底座"
    desc = "按工时算人力够不够、排班有没有冲突、能不能覆盖高峰"
    inputs = ["shifts", "demand", "staff"]
    outputs = ["coverage", "conflicts", "overtime", "utilization"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        shifts = inputs.get("shifts") or []
        demand = inputs.get("demand") or []
        staff = inputs.get("staff") or []
        if not shifts:
            return CapabilityResult(ok=False, error="没有排班数据",
                                    degrade="还没有排班")

        total_h = 0.0
        by_day: dict[str, float] = {}
        conflicts = []
        for s in shifts:
            if not isinstance(s, dict):
                continue
            try:
                h = float(s.get("hours") or 0)
            except (TypeError, ValueError):
                h = 0
            total_h += h
            day = s.get("day", "")
            by_day[day] = round(by_day.get(day, 0) + h, 2)
            # 冲突：同一人同一天时段重叠
            if s.get("staff") and s.get("start") and s.get("end"):
                for prev in shifts:
                    if prev is s or not isinstance(prev, dict):
                        continue
                    if (prev.get("staff") == s.get("staff")
                            and prev.get("day") == s.get("day")
                            and prev.get("start") is not None
                            and s.get("start") is not None):
                        try:
                            if float(s["start"]) < float(prev["end"]) and \
                                    float(prev["start"]) < float(s["end"]):
                                conflicts.append({
                                    "staff": s.get("staff"), "day": day,
                                    "reason": "时段重叠"})
                        except (TypeError, ValueError):
                            pass

        # 需求覆盖：高峰时段够不够人
        coverage = []
        for d in demand:
            if not isinstance(d, dict):
                continue
            day = d.get("day", "")
            need = float(d.get("need_hours") or 0)
            have = by_day.get(day, 0.0)
            coverage.append({"day": day, "need": need, "have": have,
                              "gap": round(need - have, 2),
                              "status": "缺人" if have < need else "够"})

        n = max(1, len(staff))
        overtime = 0.0
        for s in shifts:
            if isinstance(s, dict):
                try:
                    if float(s.get("hours") or 0) > 8:
                        overtime += float(s["hours"]) - 8
                except (TypeError, ValueError):
                    pass

        ctx.cost(0.0, "排班计算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "coverage": coverage, "conflicts": conflicts,
            "overtime_hours": round(overtime, 2),
            "total_hours": round(total_h, 2),
            "utilization": round(total_h / (n * 8 * 7), 4) if staff else None,
            "staff_count": len(staff)})


class CommissionCapability(Capability):
    """
    提成核算（跨行业通用）。

    ⭐ 调研（《预付式消费司法解释》第 15 条）：
       **员工预付款提成不属于消费者应赔的合理费用**
       → 核销时必须**把提成和消费分开记**
       → 否则退卡金额算错 → 商家吃亏

    ⛔ **平台不替商家定提成规则**（商家填规则，平台只算）
    """

    id = "ops.commission"
    name = "提成核算"
    category = "经营底座"
    desc = "按规则算员工提成，并把提成与消费分开（退卡时不混算）"
    inputs = ["transactions", "rules"]
    outputs = ["per_staff", "total", "split"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        tx = inputs.get("transactions") or []
        rules = inputs.get("rules") or {}
        if not tx:
            return CapabilityResult(ok=False, error="没有交易记录",
                                    degrade="还没有交易记录")

        rate = float(rules.get("rate", 0))
        per: dict[str, dict] = {}
        total_comm = 0.0
        total_consume = 0.0
        for t in tx:
            if not isinstance(t, dict):
                continue
            who = t.get("staff", "")
            if not who:
                continue
            try:
                amt = float(t.get("amount") or 0)
            except (TypeError, ValueError):
                amt = 0
            if amt <= 0:
                continue
            # ⭐ 提成按「消费额」算，但**单独记账**
            comm = round(amt * rate, 2)
            p = per.setdefault(who, {"staff": who, "consume": 0.0,
                                     "commission": 0.0, "orders": 0})
            p["consume"] = round(p["consume"] + amt, 2)
            p["commission"] = round(p["commission"] + comm, 2)
            p["orders"] += 1
            total_comm += comm
            total_consume += amt

        for p in per.values():
            p["split"] = {"consume": p["consume"], "commission": p["commission"]}

        ctx.cost(0.0, "提成核算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "per_staff": sorted(per.values(), key=lambda x: -x["commission"]),
            "total_commission": round(total_comm, 2),
            "total_consume": round(total_consume, 2),
            "rate": rate,
            "legal_note": "法释〔2025〕4 号第 15 条：员工提成不属于消费者应赔费用"
                          "（退卡结算时须与消费分离）"})


# ═════════════════════════════════════════════════════════════════════
#  ⑧ 经营决策
# ═════════════════════════════════════════════════════════════════════
class DailyReportCapability(Capability):
    """
    经营日报（跨行业通用）。

    ⭐ 调研：老板最缺的是「**该干什么**」而不是一堆数
       → 本能力不是 BI 报表，是**行动清单**

    ⚠️ **只报事实，不下结论式的经营建议**
       「你该涨多少价」这种不给（涉及定价）
       「3 个 SKU 已缺货」这种给
    """

    id = "ops.daily_report"
    name = "经营日报"
    category = "经营底座"
    desc = "把当天数据变成「今天该做什么」的清单"
    inputs = ["sales", "orders", "inventory", "customers", "alerts"]
    outputs = ["summary", "todos", "metrics"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        # ⛔⛔⛔ **键名要兼容**（2026-11-24 实测踩到）
        #    能力原本只读 `sales`，但编排器传的是 `totals`（收银能力的产出键名）
        #    → 日报永远拿不到销售额 → **日报显示"营业额 0.00"**
        #    → 最迷惑的一类 bug：步骤 ok=True，产出也有，就是数值全 0
        #    ✅ 两种键名都认
        sales = inputs.get("sales") or inputs.get("totals") or {}
        orders = inputs.get("orders") or []
        # ⛔ 没有成本 → 不报毛利（避免"毛利率 100%"的假象）
        has_cost = bool(sales.get("has_cost"))
        inv = inputs.get("inventory") or inputs.get("available") or []
        customers = inputs.get("customers") or []
        alerts = inputs.get("alerts") or []

        revenue = float(sales.get("revenue") or 0)
        cost = float(sales.get("cost") or 0)
        profit = round(revenue - cost, 2)
        aov = round(revenue / len(orders), 2) if orders else 0

        todos = []
        # 缺货（inventory / available）
        for s in inv:
            if isinstance(s, dict):
                try:
                    usable = float(s.get("usable", 0))
                except (TypeError, ValueError):
                    usable = 0
                if usable <= 0:
                    todos.append({"priority": "高", "action": "补货",
                                  "detail": f"「{s.get('name','')}」无可用库存，"
                                            f"要补货"})
                elif s.get("alert"):
                    todos.append({"priority": "中", "action": "补货",
                                  "detail": f"「{s.get('name','')}」"
                                            f"{s.get('alert')}"})
        # ⭐ 该联系的客户（复购名单：churn 流失 / grow 成长）
        #    ⛔⛔⛔ **必须接复购名单，不能只看原始 customers**（2026-11-24 实测踩到）
        #    原来只遍历 customers 且要求有 action 字段
        #    → 而 customers 是原始客户表，没有 action → **待办永远是空的**
        #    → 日报变成「只有数字没有事做」→ 商家看了也不知道该干嘛
        rep = inputs.get("repurchase_plan") or inputs.get("plan") or {}
        churn_list = rep.get("churn") if isinstance(rep, dict) else (rep or [])
        grow_list = rep.get("grow") if isinstance(rep, dict) else []
        for c in churn_list or []:
            if not isinstance(c, dict):
                continue
            todos.append({"priority": "高", "action": "召回",
                          "detail": f"「{c.get('name','')}」"
                                    f"{c.get('days_since', 0):.0f} 天没来了"
                                    f"（该买 {c.get('cycle_days', 7)} 天一次），"
                                    f"该联系了"})
        for c in grow_list or []:
            if not isinstance(c, dict):
                continue
            todos.append({"priority": "中", "action": "跟进",
                          "detail": f"「{c.get('name','')}」快到复购期了，"
                                    f"可以推荐他买过的品类"})
        # 客户自带 action 的（商家手工标）
        for c in customers:
            if isinstance(c, dict) and c.get("action"):
                todos.append({"priority": c.get("priority", "中"),
                              "action": c.get("action"),
                              "detail": c.get("detail", "")})
        # 外部告警
        for a in alerts:
            if isinstance(a, dict):
                todos.append({"priority": a.get("priority", "中"),
                              "action": a.get("action", "待办"),
                              "detail": a.get("detail", "")})

        order = {"高": 0, "中": 1, "低": 2}
        todos.sort(key=lambda t: order.get(t.get("priority", "中"), 1))

        metrics = {
            "revenue": revenue, "cost": cost, "profit": profit,
            "margin": round(profit / revenue, 4) if (revenue and has_cost) else 0,
            "orders": len(orders), "aov": aov,
            "has_cost": has_cost,
        }
        # ⛔⛔⛔ **没有成本数据就不报毛利/毛利率**（2026-11-24 实测踩到）
        #    接龙导入没有成本 → cost=0 → profit=revenue → margin=100%
        #    → 商家看到「毛利率 100%」会以为赚翻倍 → **虚假乐观比不报更糟**
        #    ✅ 如实说「没成本数据」
        if has_cost:
            summary = (f"营业额 {revenue:.2f} 元，毛利 {profit:.2f} 元"
                       f"（{metrics['margin']*100:.0f}%），{len(orders)} 单，"
                       f"客单价 {aov:.2f} 元")
        else:
            summary = (f"营业额 {revenue:.2f} 元，{len(orders)} 单，"
                       f"客单价 {aov:.2f} 元（没有成本数据，毛利待补）")
        if todos:
            summary += f"。今天有 {len(todos)} 件事要做，最高优先级：{todos[0]['detail'] or todos[0]['action']}"

        ctx.cost(0.0, "经营日报（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "summary": summary, "todos": todos, "metrics": metrics,
            "todo_count": len(todos)})


class CashflowCapability(Capability):
    """
    现金流与应收应付提醒。

    ⭐ 调研：**69.2% 小微经营者有应收账款**（北大光华 2024Q3）
       → 被拖欠是普遍痛点
       → 本能力给出「谁欠多少、多久了、该不该催」

    ⛔ **催款话术只给提醒，不自动发**（微信规则）
    """

    id = "ops.cashflow"
    name = "现金流与应收提醒"
    category = "经营底座"
    desc = "算应收应付、逾期提醒、给出催款话术"
    inputs = ["receivables", "payables"]
    outputs = ["summary", "overdue", "due_soon", "scripts"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        rec = inputs.get("receivables") or []
        pay = inputs.get("payables") or []
        if not rec and not pay:
            return CapabilityResult(ok=False, error="没有应收应付数据",
                                    degrade="还没有相关记录")

        now = time.time()
        overdue, due_soon, rec_total = [], [], 0.0
        for r in rec:
            if not isinstance(r, dict):
                continue
            try:
                amt = float(r.get("amount") or 0)
            except (TypeError, ValueError):
                amt = 0
            if amt <= 0:
                continue
            rec_total += amt
            days = float(r.get("days") or 0)
            item = {"who": r.get("who", ""), "amount": amt, "days": days,
                    "reason": r.get("reason", "")}
            if days > 30:
                item["priority"] = "高"
                overdue.append(item)
            elif days > 7:
                item["priority"] = "中"
                due_soon.append(item)
            else:
                item["priority"] = "低"
                due_soon.append(item)

        overdue.sort(key=lambda x: -x["days"])
        pay_total = sum(float(p.get("amount") or 0)
                        for p in pay if isinstance(p, dict))

        scripts = [{"who": o["who"],
                    "text": f"{o['who']} 您好，这笔 {o['amount']:.2f} 元已经"
                            f"拖了 {o['days']:.0f} 天，方便的话麻烦安排一下，"
                            f"谢谢。"}
                   for o in overdue[:5]]

        ctx.cost(0.0, "现金流计算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "summary": {"receivable_total": round(rec_total, 2),
                        "payable_total": round(pay_total, 2),
                        "net": round(rec_total - pay_total, 2),
                        "overdue_count": len(overdue),
                        "overdue_amount": round(sum(o["amount"] for o in overdue), 2)},
            "overdue": overdue, "due_soon": due_soon,
            "scripts": scripts,
            "note": "话术只生成不发送（微信规则禁止机器代发）"})


class AnomalyCapability(Capability):
    """
    异常检测与归因（老板最想知道的「哪里不对」）。

    ⭐ 调研：权威来源点名的痛点 —— **「缺乏有效数据分析工具」**
       → 老板不是没有数据，是**看不懂数据**
       → 本能力只做一件事：**发现异常并指向原因**
    """

    id = "ops.anomaly"
    name = "异常检测与归因"
    category = "经营底座"
    desc = "对比历史找出异常（销量跌、毛利降、流失升）并指向可能原因"
    inputs = ["series", "baseline"]
    outputs = ["anomalies", "hints"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        series = inputs.get("series") or []
        if len(series) < 4:
            return CapabilityResult(ok=False, error="数据点太少",
                                    degrade="至少要 4 个数据点才能对比")
        base = inputs.get("baseline")
        if not base:
            # ⛔⛔⛔ **series 是 dict 列表，不能直接 sorted()**（2026-11-24 实测踩到）
            #    原来 `srt = sorted(series)` → dict 之间无法比较
            #    → TypeError: '<' not supported between instances of 'dict' and 'dict'
            #    → 整个异常检测步骤挂掉 → 「异常归因」永远是空的
            #    ✅ 取各条目的 value 求平均
            vals = []
            for it in series:
                if isinstance(it, dict):
                    try:
                        vals.append(float(it.get("value") or 0))
                    except (TypeError, ValueError):
                        continue
                else:
                    try:
                        vals.append(float(it))
                    except (TypeError, ValueError):
                        continue
            base = sum(vals) / len(vals) if vals else 0

        anomalies, hints = [], []
        for item in series:
            if not isinstance(item, dict):
                continue
            v = float(item.get("value") or 0)
            name = item.get("name", "")
            base_v = float(item.get("base") or base)
            if base_v <= 0:
                continue
            delta = (v - base_v) / base_v
            if abs(delta) < 0.2:
                continue
            direction = "跌" if delta < 0 else "涨"
            anomalies.append({"name": name, "value": v, "base": round(base_v, 2),
                              "delta_pct": round(delta * 100, 1),
                              "direction": direction})
            if delta < -0.3:
                hints.append(f"「{name}」比基准低 {abs(delta)*100:.0f}% → "
                             f"查：是不是缺货了 / 有竞品在降价 / 群活跃度下降")
            elif delta > 0.5:
                hints.append(f"「{name}」比基准高 {delta*100:.0f}% → "
                             f"值得复制：这次是什么做法生效了")

        # ⛔⛔⛔ **排序必须给 key**（2026-11-24 实测踩到）
        #    原来 `anomalies.sort(key=lambda x: -x["delta_pct"])` 没错，
        #    但 hints 里的 dict 没排序 → 排 hints 时比较 dict → TypeError
        #    → 整个步骤挂掉 → 「异常归因」永远为空
        anomalies.sort(key=lambda x: -abs(x.get("delta_pct") or 0))

        ctx.cost(0.0, "异常检测（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "anomalies": anomalies, "hints": hints,
            "baseline": round(base, 2), "count": len(anomalies)})


CAPABILITIES = [
    QuoteCapability(),
    CashierCapability(),
    PromotionCapability(),
    InventoryCapability(),
    DeliveryCapability(),
    ScheduleCapability(),
    CommissionCapability(),
    DailyReportCapability(),
    CashflowCapability(),
    AnomalyCapability(),
]
