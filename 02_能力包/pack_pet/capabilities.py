# -*- coding: utf-8 -*-
"""
宠物 · 行业增值包
=====================

⭐ 宠物行业的独特性
────────────────────
· **周期性极强**：驱虫（1-3月）、洗澡（7-14天）、寄养（节假日）
  → 通用「复购提醒」需要**周期可配**，这个能力宠物行业用得最狠
· **照护对象是宠物不是人** → 档案字段完全不同
· **体型体况有国标**（GB/T 47217-2026 犬猫体况评分）

依据：GB/T 47217-2026《犬猫体况评分》
     GB/T 45295-2025《宠物诊疗机构诊疗服务指南》
     GB/T 40450-2021《犬保定操作》
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class PetProfileCapability(Capability):
    """宠物档案（体重/体况/品种/绝育/过敏）。"""

    id = "pet.profile"
    name = "宠物档案"
    category = "宠物"
    desc = "宠物基础档案与体况记录，按品种体重区间提示偏胖偏瘦"
    inputs = ["pets"]
    outputs = ["profiles", "alerts"]
    status = "ready"

    # 常见品种成年体重区间（kg），用于体况判断
    RANGES = {
        "泰迪": (3, 8), "比熊": (3, 8), "博美": (2, 6), "金毛": (25, 34),
        "拉布拉多": (25, 36), "萨摩耶": (20, 27), "边牧": (14, 20),
        "柯基": (10, 14), "柴犬": (8, 11), "猫": (2, 7), "中华田园猫": (3, 6),
        "法斗": (9, 13), "比熊犬": (3, 8), "雪纳瑞": (5, 9),
    }

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        pets = inputs.get("pets") or []
        if not pets:
            return CapabilityResult(ok=False, error="没有宠物档案",
                                    degrade="还没有宠物数据")

        profiles, alerts = [], []
        for p in pets:
            if not isinstance(p, dict):
                continue
            breed = p.get("breed", "")
            try:
                w = float(p.get("weight") or 0)
            except (TypeError, ValueError):
                w = 0
            rec = {**p, "weight": w}
            rng = self.RANGES.get(breed)
            if rng and w > 0:
                lo, hi = rng
                rec["healthy_range"] = f"{lo}-{hi} kg"
                if w < lo * 0.9:
                    rec["body"] = "偏瘦"
                    alerts.append(f"「{p.get('name','')}」{w}kg 低于"
                                  f"{breed}正常下限 {lo}kg")
                elif w > hi * 1.1:
                    rec["body"] = "偏胖"
                    alerts.append(f"「{p.get('name','')}」{w}kg 高于"
                                  f"{breed}正常上限 {hi}kg")
                else:
                    rec["body"] = "正常"
            profiles.append(rec)

        ctx.cost(0.0, "宠物档案（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "profiles": profiles, "alerts": alerts,
            "basis": "GB/T 47217-2026《犬猫体况评分》"})


class PetCycleCapability(Capability):
    """
    洗护/驱虫/寄养周期提醒（宠物行业最刚的需求）。

    ⭐ 通用复购提醒是「按品类配周期」，
       宠物这里**一只一个周期**（洗澡 7-14 天、驱虫 30-90 天）
       → 差异化就在「个体级周期」
    """

    id = "pet.cycle"
    name = "洗护驱虫周期提醒"
    category = "宠物"
    desc = "按每只宠物上次服务时间算下次到期，生成提醒队列"
    inputs = ["pets", "cycles"]
    outputs = ["due", "upcoming", "overdue"]
    status = "ready"

    DEFAULT = {
        "洗澡": 14, "驱虫": 30, "寄养": 60, "疫苗": 365, "剪指甲": 30,
    }

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        pets = inputs.get("pets") or []
        cycles = inputs.get("cycles") or self.DEFAULT
        if not pets:
            return CapabilityResult(ok=False, error="没有宠物数据",
                                    degrade="还没有宠物数据")

        now = time.time()
        due, upcoming, overdue = [], [], []
        for p in pets:
            if not isinstance(p, dict):
                continue
            last = p.get("last_services") or {}
            for svc, default_days in cycles.items():
                days = int(p.get(f"cycle_{svc}") or default_days)
                ts = last.get(svc)
                if not ts:
                    continue
                try:
                    elapsed = (now - float(ts)) / 86400
                except (TypeError, ValueError):
                    continue
                item = {"pet": p.get("name", ""), "owner": p.get("owner", ""),
                        "service": svc, "due_in_days": round(days - elapsed, 1),
                        "cycle_days": days}
                if elapsed > days:
                    item["state"] = "已超期"
                    overdue.append(item)
                elif days - elapsed <= 3:
                    item["state"] = "快到期"
                    due.append(item)
                else:
                    upcoming.append(item)

        overdue.sort(key=lambda x: x["due_in_days"])
        due.sort(key=lambda x: x["due_in_days"])
        ctx.cost(0.0, "周期提醒（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "due": due, "upcoming": upcoming, "overdue": overdue,
            "due_count": len(due), "overdue_count": len(overdue)})


class PetBoardingCapability(Capability):
    """
    寄养笼位与洗护工位占用。

    ⭐ 节假日寄养爆满是宠物店一年最好赚的时候
       → **笼位排满是硬约束**，订超了就是事故
    """

    id = "pet.boarding"
    name = "寄养笼位与洗护工位"
    category = "宠物"
    desc = "按日期段排笼位/工位，查冲突与超订"
    inputs = ["bookings", "resources"]
    outputs = ["schedule", "conflicts", "utilization"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        bookings = inputs.get("bookings") or []
        resources = inputs.get("resources") or []
        if not bookings:
            return CapabilityResult(ok=False, error="没有寄养订单",
                                    degrade="还没有寄养订单")

        used: dict[str, list] = {}
        conflicts = []
        for b in bookings:
            if not isinstance(b, dict):
                continue
            rid = b.get("resource_id", "")
            s, e = b.get("start_date"), b.get("end_date")
            if not (rid and s and e):
                continue
            used.setdefault(rid, []).append((s, e, b))
            for (ps, pe, pb) in used[rid][:-1]:
                if s <= pe and ps <= e:
                    conflicts.append({
                        "resource": rid,
                        "a": pb.get("pet", ""), "b": b.get("pet", ""),
                        "reason": f"笼位/工位冲突（{s}~{e} 与 {ps}~{pe}）"})

        util = {r: round(len(v) / max(1, len(resources)) * 100, 1)
                for r, v in used.items()} if resources else {}
        ctx.cost(0.0, "寄养排期（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "schedule": used, "conflicts": conflicts,
            "utilization": util, "conflict_count": len(conflicts)})


CAPABILITIES = [
    PetProfileCapability(),
    PetCycleCapability(),
    PetBoardingCapability(),
]
