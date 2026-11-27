# -*- coding: utf-8 -*-
"""
母婴 / 亲子 · 行业增值包
==========================

⭐ 母婴行业的独特性
────────────────────
· **客户是家长，但服务对象是宝宝** → 双主体档案
· **周期不可控**：辅食添加、疫苗、月龄发育 → 有明确时间表
· **内容触达有合规红线**：婴幼儿配方乳品广告有专门监管
· **组合购**：奶粉+纸尿裤+辅食 是主力品类

依据：GB/T 31771-2024《家政服务 母婴护理服务质量规范》
     GB/T 33855-2026《母婴保健服务机构通用要求》
     GB 38995-2020《婴幼儿用奶瓶和奶嘴》
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class BabyProfileCapability(Capability):
    """宝宝档案（月龄/成长曲线/过敏史/辅食记录）。"""

    id = "parenting.baby_profile"
    name = "宝宝档案"
    category = "母婴"
    desc = "宝宝档案与月龄发育对照，记录辅食与过敏"
    inputs = ["babies"]
    outputs = ["profiles", "alerts"]
    status = "ready"

    # 辅食添加参考月龄
    SOLIDS = {"米糊/高铁米粉": 6, "蛋黄": 8, "菜泥果泥": 7,
              "肉泥肝泥": 8, "鱼虾": 12, "全蛋": 12, "坚果": 12}

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        babies = inputs.get("babies") or []
        if not babies:
            return CapabilityResult(ok=False, error="没有宝宝档案",
                                    degrade="还没有宝宝数据")

        profiles, alerts = [], []
        for b in babies:
            if not isinstance(b, dict):
                continue
            born = b.get("born_at")
            months = b.get("months")
            if not months and born:
                try:
                    months = int((time.time() - float(born)) / 2592000)
                except (TypeError, ValueError):
                    months = None
            rec = {**b, "months": months}
            eaten = set(b.get("eaten") or [])
            try:
                allergy = float(b.get("allergy_count") or 0)
            except (TypeError, ValueError):
                allergy = 0
            if allergy >= 2:
                rec["allergy_alert"] = f"已记录 {allergy:.0f} 次过敏反应"
                alerts.append(f"「{b.get('name','')}」过敏 {allergy:.0f} 次，"
                              f"建议停用相关食材并咨询医生")
            if months:
                ready = [f for f, m in self.SOLIDS.items()
                         if months >= m and f not in eaten]
                rec["can_introduce"] = ready
                early = [f for f, m in self.SOLIDS.items()
                         if 0 < months < m - 1 and f not in eaten]
                if early:
                    rec["too_early"] = early
            profiles.append(rec)

        ctx.cost(0.0, "宝宝档案（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "profiles": profiles, "alerts": alerts})


class VaccineReminderCapability(Capability):
    """疫苗与体检时间表提醒。"""

    id = "parenting.vaccine"
    name = "疫苗与体检提醒"
    category = "母婴"
    desc = "按月龄生成疫苗/体检待办，标出逾期"
    inputs = ["babies", "schedule"]
    outputs = ["todos", "overdue"]
    status = "ready"

    DEFAULT = [
        {"name": "卡介苗/乙肝1", "month": 0},
        {"name": "脊灰疫苗1", "month": 2},
        {"name": "百白破1", "month": 3},
        {"name": "脊灰疫苗2", "month": 4},
        {"name": "百白破2", "month": 5},
        {"name": "百白破3", "month": 6},
        {"name": "麻腮风1", "month": 8},
        {"name": "流感疫苗", "month": 6},
        {"name": "水痘疫苗", "month": 12},
        {"name": "甲肝减毒活疫苗", "month": 18},
        {"name": "三价脊灰疫苗", "month": 18},
        {"name": "百白破4", "month": 18},
        {"name": "麻腮风2", "month": 18},
        {"name": "甲肝灭活疫苗", "month": 18},
        {"name": "五价轮状病毒", "month": 6},
        {"name": "13价肺炎", "month": 2},
    ]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        babies = inputs.get("babies") or []
        sched = inputs.get("schedule") or self.DEFAULT
        if not babies:
            return CapabilityResult(ok=False, error="没有宝宝档案",
                                    degrade="还没有宝宝数据")

        todos, overdue = [], []
        for b in babies:
            if not isinstance(b, dict):
                continue
            months = b.get("months")
            if months is None:
                continue
            done = set(b.get("vaccinated") or [])
            for s in sched:
                if s["name"] in done:
                    continue
                m = int(s.get("month", 0))
                if months >= m:
                    rec = {"baby": b.get("name", ""), "vaccine": s["name"],
                           "due_month": m, "status": "可接种"}
                    if months > m + 2:
                        rec["status"] = f"已逾期 {months-m} 个月"
                        overdue.append(rec)
                    todos.append(rec)
                elif m - months <= 1:
                    todos.append({"baby": b.get("name", ""),
                                  "vaccine": s["name"], "due_month": m,
                                  "status": "即将到期"})
        ctx.cost(0.0, "疫苗提醒（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "todos": todos, "overdue": overdue,
            "overdue_count": len(overdue)})


class ComboBundleCapability(Capability):
    """商品组合（奶粉+纸尿裤）搭配建议。"""

    id = "parenting.combo"
    name = "商品组合搭配"
    category = "母婴"
    desc = "按宝宝月龄推荐商品组合，算组合价与毛利"
    inputs = ["baby", "products"]
    outputs = ["bundles", "text"]
    status = "ready"

    STAGES = {
        0: ["NB/S码纸尿裤", "小罐奶粉", "婴儿湿巾", "护臀膏", "奶瓶(120ml)"],
        3: ["M码纸尿裤", "1段奶粉", "辅食碗勺", "口水巾", "棉柔巾"],
        6: ["L码纸尿裤", "2段奶粉", "高铁米粉", "磨牙棒", "学饮杯"],
        9: ["L码纸尿裤", "2段奶粉", "磨牙棒", "儿童餐具", "爬行垫"],
        12: ["XL码纸尿裤", "3段奶粉", "溶豆", "学步鞋", "积木玩具"],
    }

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        baby = inputs.get("baby") or {}
        prods = inputs.get("products") or []
        if not prods:
            return CapabilityResult(ok=False, error="没有商品库",
                                    degrade="还没有商品数据")
        months = int(baby.get("months") or 0)
        need = None
        for m in sorted(self.STAGES, reverse=True):
            if months >= m:
                need = self.STAGES[m]
                break
        need = need or self.STAGES[0]

        catalog = {}
        for p in prods:
            if isinstance(p, dict):
                catalog[p.get("category", "")] = p

        picked, total, cost = [], 0.0, 0.0
        for cat in need:
            p = catalog.get(cat)
            if not p:
                continue
            try:
                pr = float(p.get("price") or 0)
                c = float(p.get("cost") or 0)
            except (TypeError, ValueError):
                continue
            picked.append({"category": cat, "name": p.get("name", ""),
                           "price": pr})
            total += pr
            cost += c

        text = [f"根据宝宝 {months} 个月，Recommended 组合："]
        for p in picked:
            text.append(f"  · {p['category']}（{p['name']}） {p['price']:.2f} 元")
        text.append(f"  组合合计：{total:.2f} 元"
                    + (f"（毛利 {(total-cost)/total*100:.0f}%）" if total else ""))

        ctx.cost(0.0, "组合搭配（本地规则）")
        return CapabilityResult(ok=True, outputs={
            "bundles": picked, "total": round(total, 2),
            "text": "\n".join(text), "stage_months": months})


CAPABILITIES = [
    BabyProfileCapability(),
    VaccineReminderCapability(),
    ComboBundleCapability(),
]
