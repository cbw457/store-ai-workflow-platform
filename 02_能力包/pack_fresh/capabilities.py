# -*- coding: utf-8 -*-
"""
生鲜 / 社区团购 · 行业增值包
==============================

⭐ 为什么这个行业第一个做
──────────────────────────
2026-11-24 调研（GB/T 标准库 + 行业报告）：
  · 生鲜有三套**别的行业没有**的国标直接对应字段：
    GB/T 30763-2014 农产品质量分级导则
    GB/T 42478-2023 农产品生产档案记载规范
    GB/T 29373-2012 农产品追溯要求（果蔬）
  · 已有 groupon 能力包实现了 OCR 报数解析 / 备货 / 交付 / 售后 / 复购
    → **复用度最高**，边际成本最低
  · 老板真实痛点：损耗失控、次日预订排期、分级卖相、溯源无法自证

⚠️ **本包是「插件」，不是平台代码**
   装上就多 6 个能力；不装，平台照常工作。
   → 这正是「公用工具全都有，行业包按需购买」的落地形态。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

# ⛔ 平台核心可导入
_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


# ═════════════════════════════════════════════════════════════════════
#  ① 产地分级规格（GB/T 30763-2014）
# ═════════════════════════════════════════════════════════════════════
class GradeSpecCapability(Capability):
    """
    产地分级规格管理：按等级/果径/糖度给商品定级。

    ⛔ **分级是生鲜定价的唯一合法依据**
       《明码标价和禁止价格欺诈规定》（56 号令）→ 不同等级不同价必须有依据
       → 本能力产出的分级记录，就是"这个价为什么这么定"的证据
    """

    id = "fresh.grade_spec"
    name = "生鲜分级规格"
    category = "生鲜"
    desc = "按产地/等级/果径/糖度给商品定级，产出售价依据（GB/T 30763-2014）"
    inputs = ["items"]
    outputs = ["graded", "price_basis"]
    status = "ready"

    # ⛔ 通用分级模板（具体品类标准不同，商家可改）
    DEFAULT_GRADES = [
        {"grade": "特级", "min_diameter": 80, "min_sugar": 15},
        {"grade": "一级", "min_diameter": 75, "min_sugar": 13},
        {"grade": "二级", "min_diameter": 70, "min_sugar": 11},
    ]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        items = inputs.get("items") or []
        if not items:
            return CapabilityResult(ok=False, error="没有商品",
                                    degrade="没有商品可分级")
        grades = inputs.get("grades") or self.DEFAULT_GRADES

        graded, basis = [], []
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                dia = float(it.get("diameter") or 0)
                sugar = float(it.get("sugar") or 0)
            except (TypeError, ValueError):
                dia = sugar = 0.0
            hit = None
            for g in grades:
                if dia >= float(g.get("min_diameter", 0)) and \
                        sugar >= float(g.get("min_sugar", 0)):
                    hit = g
                    break
            rec = {"name": it.get("name", ""),
                   "origin": it.get("origin", ""),
                   "diameter": dia, "sugar": sugar,
                   "grade": (hit or {}).get("grade", "等外"),
                   "batch": it.get("batch", ""),
                   "price": it.get("price", "")}
            graded.append(rec)
            if rec["price"]:
                basis.append({
                    "name": rec["name"], "grade": rec["grade"],
                    "origin": rec["origin"],
                    "basis": f"{rec['origin']} · {rec['grade']}"
                             f"（果径{rec['diameter']:.0f}mm"
                             f"/糖度{rec['sugar']:.1f}）"})

        ctx.cost(0.0, "生鲜分级（本地计算）")
        return CapabilityResult(ok=True,
                                outputs={"graded": graded, "price_basis": basis})


# ═════════════════════════════════════════════════════════════════════
#  ② 损耗率与报损归因
# ═════════════════════════════════════════════════════════════════════
class LossRateCapability(Capability):
    """
    损耗率与报损归因。

    ⭐ 生鲜最要命的数字不是营业额，是**损耗率**
       调研：老板普遍「账实不符、损耗失控」
       → 本能力回答：今天亏在哪一档、哪个环节
    """

    id = "fresh.loss_rate"
    name = "损耗率与报损归因"
    category = "生鲜"
    desc = "算损耗率并归因到「哪个等级/哪个环节/哪一天」"
    inputs = ["stock_in", "sold", "loss"]
    outputs = ["loss_rate", "attribution", "suggestion"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        stock_in = float(inputs.get("stock_in") or 0)
        sold = float(inputs.get("sold") or 0)
        loss = float(inputs.get("loss") or 0)
        if stock_in <= 0:
            return CapabilityResult(ok=False, error="没有进货量",
                                    degrade="缺少进货量，算不出损耗率")

        rate = loss / stock_in
        sold_rate = sold / stock_in if stock_in else 0
        gap = 1 - sold_rate - rate

        attribution = []
        if rate > 0.15:
            attribution.append(("损耗率偏高", "先进货再分级，或按预估量下单"))
        if gap > 0.1:
            attribution.append(("有去向不明的量", "可能是漏记销售或盘亏，需核对"))
        if rate == 0 and sold_rate < 0.8:
            attribution.append(("可能少报损", "没报损的生鲜最后还是烂在手里"))

        ctx.cost(0.0, "损耗率计算（本地计算）")
        return CapabilityResult(
            ok=True,
            outputs={
                "loss_rate": round(rate, 4),
                "loss_rate_pct": f"{rate*100:.1f}%",
                "sold_rate": round(sold_rate, 4),
                "unaccounted": round(gap, 4),
                "attribution": [{"issue": a, "advice": b}
                                for a, b in attribution],
                "suggestion": attribution[0][1] if attribution else "正常",
            })


# ═════════════════════════════════════════════════════════════════════
#  ③ 批次溯源（GB/T 29373-2012）
# ═════════════════════════════════════════════════════════════════════
class TraceabilityCapability(Capability):
    """
    批次溯源台账。

    ⭐ 生鲜最怕的一件事：**顾客问「这批是哪来的」，答不上来**
       → 溯源记录 = 售后时唯一的自证
       → 且是农残检测、市场监管检查时必查的东西
    """

    id = "fresh.traceability"
    name = "批次溯源台账"
    category = "生鲜"
    desc = "记录产地/批次/入库/售出，随时回答「这批货哪来的」（GB/T 29373-2012）"
    inputs = ["batches"]
    outputs = ["ledger", "by_batch", "expired_cert"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        batches = inputs.get("batches") or []
        if not batches:
            return CapabilityResult(ok=False, error="没有批次记录",
                                    degrade="还没有批次台账")

        ledger, by_batch, expired = [], {}, []
        now = time.time()
        for b in batches:
            if not isinstance(b, dict):
                continue
            code = b.get("batch") or b.get("code") or ""
            rec = {
                "batch": code,
                "product": b.get("product", ""),
                "origin": b.get("origin", ""),
                "supplier": b.get("supplier", ""),
                "in_at": b.get("in_at", ""),
                "qty": b.get("qty", 0),
                "sold": b.get("sold", 0),
                "cert": b.get("cert", ""),      # 农残检测报告编号
                "grade": b.get("grade", ""),
            }
            ledger.append(rec)
            if code:
                by_batch[code] = rec
            # 资质到期检查
            exp = b.get("cert_expire_at")
            if exp:
                try:
                    if float(exp) < now:
                        expired.append({"batch": code,
                                        "cert": rec["cert"],
                                        "expire_at": exp})
                except (TypeError, ValueError):
                    pass

        ctx.cost(0.0, "溯源台账（本地记录）")
        return CapabilityResult(ok=True,
                                outputs={"ledger": ledger, "by_batch": by_batch,
                                         "expired_cert": expired})


# ═════════════════════════════════════════════════════════════════════
#  ④ 次日预订 + 自提排期
# ═════════════════════════════════════════════════════════════════════
class PreorderPickupCapability(Capability):
    """
    次日预订 + 自提排期。

    ⭐ 生鲜的核心节奏：**今天订、明天取**
       → 预订量决定备货量 → 备货量决定损耗
       → 所以「预订 → 备货 → 自提」是一条链，断了就亏钱
    """

    id = "fresh.preorder_pickup"
    name = "次日预订与自提排期"
    category = "生鲜"
    desc = "把群里的预订量汇总成备货清单和次日自提排期"
    inputs = ["orders", "pickup_date"]
    outputs = ["prep_list", "pickup_schedule", "qty_by_product"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        orders = inputs.get("orders") or []
        if not orders:
            return CapabilityResult(ok=False, error="没有预订",
                                    degrade="还没有预订数据")

        qty: dict[str, float] = {}
        people: dict[str, list[str]] = {}
        for o in orders:
            if not isinstance(o, dict):
                continue
            name = o.get("name") or o.get("product") or ""
            try:
                q = float(o.get("qty") or o.get("count") or 0)
            except (TypeError, ValueError):
                q = 0
            if name:
                qty[name] = qty.get(name, 0) + q
            who = o.get("buyer") or o.get("name") or ""
            if who:
                people.setdefault(who, []).append(name)

        prep = [{"product": k, "qty": v} for k, v in
                sorted(qty.items(), key=lambda x: -x[1])]
        # 备货建议：按预订量的 1.05 备（留少量余量）
        for p in prep:
            p["suggest_qty"] = round(p["qty"] * 1.05, 2)

        date = inputs.get("pickup_date") or "次日"
        schedule = {"date": date, "slots": []}
        # 按人头排自提时段（每 2 小时一批）
        names = list(people.keys())
        per_slot = max(1, len(names) // 3) if names else 0
        idx = 0
        hour = 9
        while idx < len(names):
            batch = names[idx:idx + per_slot]
            schedule["slots"].append({
                "time": f"{hour:02d}:00–{hour+2:02d}:00",
                "customers": batch})
            idx += per_slot
            hour += 2

        ctx.cost(0.0, "备货与排期（本地计算）")
        return CapabilityResult(ok=True,
                                outputs={"prep_list": prep,
                                         "pickup_schedule": schedule,
                                         "qty_by_product": qty})


# ═════════════════════════════════════════════════════════════════════
#  ⑤ 农残检测报告归档
# ═════════════════════════════════════════════════════════════════════
class QualityCertCapability(Capability):
    """
    农残 / 检测报告归档 + 到期提醒。

    ⛔ **这是硬门槛**：市场监督管理抽查生鲜时，
       经营者需能提供**进货查验记录**（食品安全法第 53 条）
       → 报告不在手 = 说不清货从哪来的
    """

    id = "fresh.quality_cert"
    name = "检测报告归档"
    category = "生鲜"
    desc = "归档农残/检测报告并提醒到期，避免抽查时拿不出凭证"
    inputs = ["certs"]
    outputs = ["archive", "expiring", "missing"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        certs = inputs.get("certs") or []
        archive, expiring, missing = [], [], []
        now = time.time()
        for c in certs:
            if not isinstance(c, dict):
                continue
            rec = {"no": c.get("no", ""), "product": c.get("product", ""),
                   "supplier": c.get("supplier", ""),
                   "issued_at": c.get("issued_at", ""),
                   "expire_at": c.get("expire_at", 0),
                   "file": c.get("file", "")}
            archive.append(rec)
            exp = rec.get("expire_at")
            if not exp:
                missing.append(rec)
                continue
            try:
                days = (float(exp) - now) / 86400
                if days < 0:
                    expiring.append({**rec, "state": "已过期",
                                     "days": round(days, 1)})
                elif days <= 30:
                    expiring.append({**rec, "state": "30 天内到期",
                                     "days": round(days, 1)})
            except (TypeError, ValueError):
                pass

        ctx.cost(0.0, "报告归档（本地记录）")
        return CapabilityResult(ok=True,
                                outputs={"archive": archive,
                                         "expiring": expiring,
                                         "missing": missing})


# ═════════════════════════════════════════════════════════════════════
#  ⑥ 坏果赔付标准与判定
# ═════════════════════════════════════════════════════════════════════
class BadFruitClaimCapability(Capability):
    """
    坏果赔付标准与判定。

    ⭐ 调研发现：生鲜售后最耗时的不是赔钱，是**扯皮**
       → 平台给的是**赔付标准 + 判定依据 + 话术**，让老板有据可依
    ⛔ **平台不替商家定价**（赔付金额由商家自己定标准）
    """

    id = "fresh.bad_fruit_claim"
    name = "坏果赔付判定"
    category = "生鲜"
    desc = "按商家自定标准判定坏果赔付，给出依据和话术（金额由商家定）"
    inputs = ["claims", "standard"]
    outputs = ["judged", "total_amount", "script"]
    status = "ready"

    DEFAULT_STANDARD = {
        "pictures_required": True,
        "max_ratio": 0.3,          # 坏果比例 ≤30% 全额赔
        "partial_ratio": 0.1,      # 10%~30% 按比例赔
        "window_hours": 24,        # 签收后 24 小时内有效
        "price_basis": "按实付单价",
    }

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        claims = inputs.get("claims") or []
        if not claims:
            return CapabilityResult(ok=False, error="没有赔付申请",
                                    degrade="没有待判定的申请")
        std = {**self.DEFAULT_STANDARD, **(inputs.get("standard") or {})}

        judged, total = [], 0.0
        for c in claims:
            if not isinstance(c, dict):
                continue
            qty = float(c.get("qty") or 0)
            bad = float(c.get("bad_qty") or 0)
            price = float(c.get("price") or 0)
            ratio = (bad / qty) if qty else 0
            has_pic = bool(c.get("picture"))

            if ratio <= 0:
                verdict, amount = "不予赔付", 0.0
                why = "没有实际坏果"
            elif std["pictures_required"] and not has_pic:
                verdict, amount = "待补凭证", 0.0
                why = "缺照片凭证，需补"
            elif ratio <= std["partial_ratio"]:
                verdict, amount = "部分赔付", round(qty * price * ratio, 2)
                why = f"坏果率 {ratio*100:.0f}%，按比例赔"
            elif ratio <= std["max_ratio"]:
                verdict, amount = "全额赔付", round(qty * price, 2)
                why = f"坏果率 {ratio*100:.0f}%，未超过 {std['max_ratio']*100:.0f}% 上限，全额赔"
            else:
                verdict, amount = "需协商", round(qty * price * std["max_ratio"], 2)
                why = f"坏果率 {ratio*100:.0f}% 超过上限，按上限先赔，超出部分协商"
            total += amount
            judged.append({"buyer": c.get("buyer", ""), "qty": qty,
                           "bad_qty": bad, "ratio": round(ratio, 4),
                           "verdict": verdict, "amount": amount,
                           "reason": why})

        script = (f"您好，收到您的反馈。{std['price_basis']}，"
                  f"按我们的售后标准判定为：{judged[0]['verdict'] if judged else '—'}"
                  f"（{judged[0]['reason'] if judged else ''}）。")
        ctx.cost(0.0, "赔付判定（本地规则）")
        return CapabilityResult(ok=True,
                                outputs={"judged": judged,
                                         "total_amount": round(total, 2),
                                         "script": script,
                                         "standard": std})


CAPABILITIES = [
    GradeSpecCapability(),
    LossRateCapability(),
    TraceabilityCapability(),
    PreorderPickupCapability(),
    QualityCertCapability(),
    BadFruitClaimCapability(),
]
