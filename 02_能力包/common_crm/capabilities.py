# -*- coding: utf-8 -*-
"""
能力包 · 客户资产与风控（跨行业通用）
========================================

⭐ 补 2026-11-24 盘点的另外 2 个环节
──────────────────────────────────────
⑤ **客户资产**：客户档案 / 标签体系 / 合并去重 / 离职交接
⑦ **风控合规**：客诉分级 / 售后工单 / 资质到期提醒

调研依据：
  · 「客户资料散在员工个人微信里」→ 员工离职带走客户
  · 「线上线下会员不打通」→ 同一自然人被重复计数
  · 「骚扰式营销」争议 → 触达与隐私的平衡
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class CustomerProfileCapability(Capability):
    """
    统一客户档案（One ID）+ 标签体系。

    ⭐ 调研：商家普遍「客户资料散在员工个人微信里」
       → 员工离职 = 客户全丢
       → 平台化后数据在**商家自己的电脑**，员工带不走

    ⚠️ **不做跨平台自动打通**（那需要商家授权第三方数据）
       → 这里只做**本地统一档案 + 手工/规则合并**
    """

    id = "crm.profile"
    name = "客户档案"
    category = "客户资产"
    desc = "统一客户档案：基本信息、标签、价值、来源，合并重复客户"
    inputs = ["customers", "merge_by"]
    outputs = ["profiles", "merged", "stats"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        raw = inputs.get("customers") or []
        if not raw:
            return CapabilityResult(ok=False, error="没有客户数据",
                                    degrade="还没有客户数据")
        merge_by = inputs.get("merge_by") or ["phone"]

        # ── 合并去重 ──
        buckets: dict[str, dict] = {}
        merged = []
        for c in raw:
            if not isinstance(c, dict):
                continue
            keys = []
            for f in merge_by:
                v = str(c.get(f) or "").strip()
                if v:
                    keys.append(f"{f}={v}")
            if not keys:
                merged.append({"name": c.get("name", ""),
                               "reason": "缺少用于合并的标识字段"})
                continue
            k = "|".join(sorted(keys))
            if k in buckets:
                old = buckets[k]
                old["orders"] = old.get("orders", 0) + c.get("orders", 0)
                old["amount"] = round(old.get("amount", 0) + c.get("amount", 0), 2)
                # 标签取并集
                tags = set(old.get("tags", [])) | set(c.get("tags", []))
                old["tags"] = sorted(tags)
                old["sources"] = sorted(set(old.get("sources", []))
                                        | {c.get("source", "")})
                merged.append({"name": c.get("name", ""), "merged_into": old["name"],
                               "key": k})
            else:
                buckets[k] = {
                    "name": c.get("name", ""),
                    "phone": c.get("phone", ""),
                    "orders": c.get("orders", 0),
                    "amount": round(c.get("amount", 0), 2),
                    "tags": sorted(set(c.get("tags", []))),
                    "sources": [c.get("source", "")] if c.get("source") else [],
                    "last_buy_at": c.get("last_buy_at", 0),
                    "owner": c.get("owner", ""),
                    "birthday": c.get("birthday", ""),
                }

        profiles = list(buckets.values())
        for p in profiles:
            p["tags"] = sorted(set(p.get("tags", [])))
            p["sources"] = sorted(set(s for s in p.get("sources", []) if s))

        stats = {
            "raw": len(raw), "unique": len(profiles),
            "merged": len([m for m in merged if "merged_into" in m]),
            "no_key": len([m for m in merged if "merged_into" not in m]),
        }
        ctx.cost(0.0, "客户档案（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "profiles": profiles, "merged": merged, "stats": stats})


class TagEngineCapability(Capability):
    """
    标签体系引擎（手工标签 + 行为自动标签 + 来源可追溯）。

    ⭐ 调研：商家「不知道怎么给客户分类」
       → 本能力让商家**用规则自动打标**，而不是凭感觉
       → 且**每个自动标签都记录依据**（可解释、可审计）
    """

    id = "crm.tags"
    name = "标签引擎"
    category = "客户资产"
    desc = "按规则自动给客户打标，每个标签都带依据可追溯"
    inputs = ["customers", "rules"]
    outputs = ["tagged", "rule_stats"]
    status = "ready"

    # ⭐ 通用规则（跨行业适用），商家可在界面上改
    DEFAULT_RULES = [
        {"tag": "高价值", "when": "amount>=1000", "why": "累计消费满 1000"},
        {"tag": "活跃", "when": "days_since<=30", "why": "近 30 天有购买"},
        {"tag": "沉睡", "when": "days_since>60", "why": "超过 60 天没买"},
        {"tag": "高频", "when": "orders>=5", "why": "累计下单 5 次以上"},
        {"tag": "新客", "when": "orders<=1", "why": "只买过 1 次"},
        {"tag": "价格敏感", "when": "avg_discount>=0.3", "why": "平均折扣超过 30%"},
        {"tag": "只买单一品类", "when": "single_category", "why": "只买过一个品类"},
    ]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        custs = inputs.get("customers") or []
        if not custs:
            return CapabilityResult(ok=False, error="没有客户数据",
                                    degrade="还没有客户数据")
        rules = inputs.get("rules") or self.DEFAULT_RULES

        tagged = []
        stat: dict[str, int] = {}
        for c in custs:
            if not isinstance(c, dict):
                continue
            tags = set(c.get("tags", []))
            reasons = []
            try:
                amount = float(c.get("amount") or 0)
                orders = int(c.get("orders") or 0)
            except (TypeError, ValueError):
                amount, orders = 0.0, 0
            days = float(c.get("days_since") or 0)
            disc = float(c.get("avg_discount") or 0)
            cats = c.get("categories") or []

            for r in rules:
                if not isinstance(r, dict):
                    continue
                cond = str(r.get("when", ""))
                hit = False
                if cond.startswith("amount>="):
                    hit = amount >= float(cond.split(">=")[1])
                elif cond.startswith("orders>="):
                    hit = orders >= int(cond.split(">=")[1])
                elif cond.startswith("orders<="):
                    hit = orders <= int(cond.split("<=")[1])
                elif cond.startswith("days_since<="):
                    hit = days <= float(cond.split("<=")[1])
                elif cond.startswith("days_since>"):
                    hit = days > float(cond.split(">")[1])
                elif cond.startswith("avg_discount>="):
                    hit = disc >= float(cond.split(">=")[1])
                elif cond == "single_category":
                    hit = len(set(cats)) == 1 and bool(cats)
                if hit:
                    tags.add(r.get("tag", ""))
                    reasons.append({"tag": r.get("tag", ""),
                                    "why": r.get("why", cond)})
                    stat[r.get("tag", "")] = stat.get(r.get("tag", ""), 0) + 1

            tagged.append({"name": c.get("name", ""),
                          "tags": sorted(t for t in tags if t),
                          "reasons": reasons})

        ctx.cost(0.0, "标签引擎（本地规则）")
        return CapabilityResult(ok=True, outputs={
            "tagged": tagged, "rule_stats": stat,
            "rule_count": len(rules)})


class ComplaintCapability(Capability):
    """
    客诉分级 + 售后工单 + 时效提醒。

    ⭐ 调研：售后最耗时的不是赔钱，是**扯皮**
       → 分级 + 时效 + 话术，让老板按规矩办

    ⛔ **赔付标准由商家自己定**，平台只按标准判 + 出话术
    """

    id = "risk.complaint"
    name = "客诉分级与售后工单"
    category = "风控合规"
    desc = "客诉按严重度分级、按标准判责、跟踪处理时效"
    inputs = ["complaints", "standards"]
    outputs = ["tickets", "stats", "overdue", "scripts"]
    status = "ready"

    DEFAULT_LEVELS = [
        {"level": "A-重大", "keywords": ["食物中毒", "过敏", "受伤", "欺诈", "假货"],
         "sla_hours": 2, "note": "立刻上报 + 保留证据"},
        {"level": "B-一般", "keywords": ["不新鲜", "坏了", "缺货", "没按时", "态度"],
         "sla_hours": 24, "note": "当天处理"},
        {"level": "C-咨询", "keywords": ["怎么", "在哪", "能不能", "有没有"],
         "sla_hours": 72, "note": "常规回复"},
    ]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        comps = inputs.get("complaints") or []
        if not comps:
            return CapabilityResult(ok=False, error="没有客诉",
                                    degrade="没有客诉记录")
        levels = inputs.get("standards") or self.DEFAULT_LEVELS
        now = time.time()

        tickets, overdue, scripts = [], [], []
        stat: dict[str, int] = {}
        for c in comps:
            if not isinstance(c, dict):
                continue
            text = str(c.get("text", ""))
            level = None
            for lv in levels:
                if any(k in text for k in lv.get("keywords", [])):
                    level = lv
                    break
            if not level:
                level = levels[-1] if levels else {"level": "C", "sla_hours": 72,
                                                  "note": ""}
            created = float(c.get("created_at") or now)
            age_h = (now - created) / 3600
            sla = float(level.get("sla_hours", 72))
            state = c.get("state", "待处理")
            rec = {"customer": c.get("customer", ""), "text": text[:80],
                   "level": level.get("level", ""), "sla_hours": sla,
                   "age_hours": round(age_h, 1),
                   "state": state, "note": level.get("note", "")}
            if state != "已解决" and age_h > sla:
                rec["overdue"] = True
                overdue.append(rec)
            tickets.append(rec)
            stat[rec["level"]] = stat.get(rec["level"], 0) + 1
            scripts.append({"customer": rec["customer"],
                            "level": rec["level"],
                            "text": f"{rec['customer']} 您好，关于您反馈的问题，"
                                    f"我们已记录并在 {sla:.0f} 小时内处理。"
                                    f"给您带来不便非常抱歉。"})

        ctx.cost(0.0, "客诉分级（本地规则）")
        return CapabilityResult(ok=True, outputs={
            "tickets": tickets, "stats": stat,
            # ⛔ 键名与其它能力保持区分（cashflow 也用 overdue）
            "overdue_complaints": overdue, "complaint_scripts": scripts,
            "overdue_count": len(overdue)})


class QualificationCapability(Capability):
    """
    证照与资质到期提醒。

    ⭐ 调研：证照过期被查封是硬风险
       → 而且商家普遍「不知道自己有什么证、什么时候到期」
       → 尤其《食品安全法》第 53 条的进货查验记录

    ⚠️ 只提醒，不替代真正的证照管理系统
    """

    id = "risk.qualification"
    name = "证照与资质到期提醒"
    category = "风控合规"
    desc = "跟踪营业执照/食品许可/健康证等到期日，到期前提醒"
    inputs = ["qualifications", "days_before"]
    outputs = ["expiring", "expired", "checklist"]
    status = "ready"

    COMMON = [
        {"name": "营业执照", "holder": "商家", "renewable": True},
        {"name": "食品经营许可证", "holder": "商家", "renewable": True},
        {"name": "从业人员健康证", "holder": "员工", "renewable": True},
        {"name": "进货查验记录", "holder": "商家", "renewable": False,
         "note": "《食品安全法》第 53 条"},
    ]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        quals = inputs.get("qualifications") or []
        days = int(inputs.get("days_before") or 30)
        now = time.time()

        expiring, expired, checklist = [], [], []
        seen = set()
        for q in quals:
            if not isinstance(q, dict):
                continue
            name = q.get("name", "")
            seen.add(name)
            exp = q.get("expire_at")
            if not exp:
                continue
            try:
                d = (float(exp) - now) / 86400
            except (TypeError, ValueError):
                continue
            item = {**q, "days_left": round(d, 1)}
            if d < 0:
                item["state"] = "已过期"
                expired.append(item)
            elif d <= days:
                item["state"] = f"{days} 天内到期"
                expiring.append(item)

        # 常见证照清单（缺哪些）
        for c in self.COMMON:
            if c["name"] not in seen:
                checklist.append({"name": c["name"], "holder": c["holder"],
                                  "note": c.get("note", ""),
                                  "state": "未登记"})

        ctx.cost(0.0, "资质提醒（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "expiring": expiring, "expired": expired,
            "checklist": checklist,
            "count": len(expiring) + len(expired)})


class HandoverCapability(Capability):
    """
    员工离职交接清单（客户资产保护）。

    ⭐ 调研：「客户在个人微信里，员工离职带走」是反复出现的现象
       → 本能力把**交接变成一个可检查的清单**
       → 交接完才算完

    ⚠️ 只做清单和核对，不做强制锁功能
       （锁功能容易引起员工抵触，反而更糟）
    """

    id = "crm.handover"
    name = "离职交接清单"
    category = "客户资产"
    desc = "员工离职时核对其名下客户、未结订单、预付余额是否交接完"
    inputs = ["staff", "customers", "orders"]
    outputs = ["checklist", "pending"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        staff = inputs.get("staff") or []
        if not staff:
            return CapabilityResult(ok=False, error="没有员工信息",
                                    degrade="还没有员工名册")
        custs = [c for c in (inputs.get("customers") or [])
                 if isinstance(c, dict)]
        orders = [o for o in (inputs.get("orders") or [])
                  if isinstance(o, dict)]

        checklist, pending = [], []
        for s in staff:
            if not isinstance(s, dict):
                continue
            name = s.get("name", "")
            mine_c = [c for c in custs if c.get("owner") == name]
            mine_o = [o for o in orders if o.get("owner") == name]
            # 预付余额（卡项）
            balance = 0.0
            for c in mine_c:
                try:
                    balance += float(c.get("balance") or 0)
                except (TypeError, ValueError):
                    pass
            items = [
                {"item": "名下客户", "count": len(mine_c),
                 "need": bool(mine_c)},
                {"item": "未结订单", "count": len(mine_o),
                 "need": bool(mine_o)},
                {"item": "客户预付余额", "amount": round(balance, 2),
                 "need": balance > 0},
            ]
            rec = {"staff": name, "items": items,
                   "total_customers": len(mine_c),
                   "total_orders": len(mine_o),
                   "balance": round(balance, 2)}
            todo = [i for i in items if i["need"]]
            if todo:
                rec["pending"] = todo
                pending.append(rec)
            checklist.append(rec)

        ctx.cost(0.0, "离职交接（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "checklist": checklist, "pending": pending,
            "pending_count": len(pending)})


CAPABILITIES = [
    CustomerProfileCapability(),
    TagEngineCapability(),
    ComplaintCapability(),
    QualificationCapability(),
    HandoverCapability(),
]
