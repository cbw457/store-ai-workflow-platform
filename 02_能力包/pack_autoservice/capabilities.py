# -*- coding: utf-8 -*-
"""
汽修 / 洗车 · 行业增值包
==========================

⭐ 汽修行业的独特性
────────────────────
· **VIN 为主键**（一车一档，跟"一客一档"不同）
· **工单有工时标准**（换机油 30 分钟、刹车片 2 小时）→ 报价可算
· **配件有批次与质保** → 追溯
· ⭐ **新能源高低压安全作业**是新合规点（GB/T 47439-2026）

依据：GB/T 47439-2026《新能源汽车维修作业安全要求》
     GB/T 44510-2024《新能源汽车维修维护》
     GB 26877-2011《汽车维修业水污染物排放》
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class VehicleProfileCapability(Capability):
    """车辆档案（VIN/车型/年款/里程/保养记录）。"""

    id = "auto.vehicle_profile"
    name = "车辆档案"
    category = "汽修"
    desc = "VIN 为主键的车辆档案，记录里程与保养历史"
    inputs = ["vehicles"]
    outputs = ["profiles", "due_maintenance"]
    status = "ready"

    # 常见保养周期（公里）
    MAINT = {"机油机滤": 5000, "空滤": 10000, "空调滤": 10000,
             "电瓶": 30000, "刹车片": 30000, "轮胎": 40000}

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        vs = inputs.get("vehicles") or []
        if not vs:
            return CapabilityResult(ok=False, error="没有车辆数据",
                                    degrade="还没有车辆档案")

        profiles, due = [], []
        for v in vs:
            if not isinstance(v, dict):
                continue
            vin = v.get("vin", "")
            if not vin:
                continue
            try:
                km = float(v.get("mileage") or 0)
            except (TypeError, ValueError):
                km = 0
            last = v.get("last_maintenance") or {}
            rec = {**v, "mileage": km}
            rec["maintenance_due"] = []
            for item, cycle in self.MAINT.items():
                ts = last.get(item)
                if ts:
                    try:
                        since = km - float(ts)
                        if since >= cycle:
                            rec["maintenance_due"].append(
                                {"item": item, "since_km": round(since),
                                 "cycle_km": cycle})
                    except (TypeError, ValueError):
                        pass
                else:
                    rec["maintenance_due"].append(
                        {"item": item, "since_km": None, "cycle_km": cycle,
                         "note": "无记录"})
            profiles.append(rec)
            if rec["maintenance_due"]:
                due.append({"vin": vin, "plate": v.get("plate", ""),
                            "items": [d["item"] for d in rec["maintenance_due"]]})

        ctx.cost(0.0, "车辆档案（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "profiles": profiles, "due_maintenance": due})


class RepairQuoteCapability(Capability):
    """
    工单报价（工时 + 配件）。

    ⭐ 汽修报价的核心争议是「**凭什么这个价**」
       → 本能力把 **工时 + 工时费 + 配件 + 质保** 拆开
       → 报价透明 → 少扯皮
    """

    id = "auto.repair_quote"
    name = "工单报价"
    category = "汽修"
    desc = "按工时标准和配件价生成透明报价，含质保说明"
    inputs = ["items", "rate", "parts"]
    outputs = ["quote", "text", "warnings"]
    status = "ready"

    # 常见工时（分钟）
    HOURS = {"常规保养": 60, "更换机油机滤": 30, "更换刹车片": 120,
             "更换轮胎": 60, "四轮定位": 90, "更换电瓶": 20,
             "空调滤更换": 20, "火花塞更换": 60, "变速箱油更换": 90}

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        items = inputs.get("items") or []
        if not items:
            return CapabilityResult(ok=False, error="没有工项",
                                    degrade="报价单要至少一个工项")
        rate = float(inputs.get("rate") or 0)     # 工时费（元/小时）
        parts = inputs.get("parts") or {}

        lines, total, warnings = [], 0.0, []
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("name", "")
            minutes = float(it.get("hours", 0)) * 60
            if not minutes and name in self.HOURS:
                minutes = self.HOURS[name]
            labor = round(minutes / 60 * rate, 2) if rate else 0
            part = 0.0
            pname = it.get("part") or ""
            if pname:
                part = float(parts.get(pname, it.get("part_price") or 0))
            amount = round(labor + part, 2)
            total += amount
            lines.append({"item": name, "minutes": int(minutes),
                          "labor": labor, "part": part, "amount": amount,
                          "warranty": it.get("warranty", "6个月/1万公里")})
            if part == 0 and it.get("need_part"):
                warnings.append(f"「{name}」要换配件但没填价格")
            if minutes == 0:
                warnings.append(f"「{name}」没填工时，用了默认 0 → 补一下")

        text = ["维修报价单："]
        for l in lines:
            text.append(f"  · {l['item']}  工时 {l['minutes']/60:.1f}h "
                        f"= {l['labor']:.2f}"
                        + (f" + 配件 {l['part']:.2f}" if l["part"] else "")
                        + f"  小计 {l['amount']:.2f}")
        text.append(f"  合计：{total:.2f} 元")
        text.append("  质保：所换配件 " + "、".join(
            sorted({l["warranty"] for l in lines})) if lines else "")

        ctx.cost(0.0, "工单报价（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "quote": {"lines": lines, "total": round(total, 2)},
            "text": "\n".join(text), "warnings": warnings})


class EvSafetyCapability(Capability):
    """
    新能源车辆作业安全检查（GB/T 47439-2026）。

    ⭐ ⛔ **这是新合规点**：新能源车高压作业有专门规范
       → 不做安全检查就动手 = 重大安全隐患
       → 本能力生成**逐项检查表**
    """

    id = "auto.ev_safety"
    name = "新能源作业安全检查"
    category = "汽修"
    desc = "按GB/T 47439-2026生成新能源车高压作业前检查表"
    inputs = ["work_orders"]
    outputs = ["checklists", "blocked"]
    status = "ready"

    CHECKS = [
        "已确认车辆为新能源车型并识别高压系统范围",
        "已断开高压系统并等待放电（按厂家规定时间）",
        "已穿戴绝缘防护装备（绝缘手套/护目镜/绝缘工具）",
        "已使用绝缘支撑举升车辆（禁止仅靠千斤顶）",
        "作业区域已设置警示标识，禁止无关人员靠近",
        "已完成高压系统电压检测确认无电",
    ]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        wos = inputs.get("work_orders") or []
        if not wos:
            return CapabilityResult(ok=False, error="没有工单",
                                    degrade="还没有工单")

        checklists, blocked = [], []
        for w in wos:
            if not isinstance(w, dict):
                continue
            is_ev = bool(w.get("is_ev")) or \
                str(w.get("power_type", "")).lower() in ("ev", "electric", "混动")
            if not is_ev:
                continue
            done = set(w.get("checked") or [])
            items = [{"item": c, "done": c in done} for c in self.CHECKS]
            missing = [i["item"] for i in items if not i["done"]]
            rec = {"order": w.get("no", ""), "plate": w.get("plate", ""),
                   "items": items, "missing": missing,
                   "safe": not missing}
            checklists.append(rec)
            if missing:
                blocked.append(rec)

        ctx.cost(0.0, "安全检查（本地清单）")
        return CapabilityResult(ok=True, outputs={
            "checklists": checklists, "blocked": blocked,
            "blocked_count": len(blocked),
            "legal_basis": "GB/T 47439-2026《新能源汽车维修作业安全要求》"})


CAPABILITIES = [
    VehicleProfileCapability(),
    RepairQuoteCapability(),
    EvSafetyCapability(),
]
