# -*- coding: utf-8 -*-
"""
健身 / 瑜伽 · 行业增值包
==========================

⭐ 为什么健身是高付费意愿行业
────────────────────────────
· 客单价高（年卡几千到几万）、复购强（课包有剩余次数）
· **同受法释〔2025〕4 号约束**（适用范围含"健身"）
  → 和美业一样是「合规刚需」
· 调研：健身教练的痛点集中在**排班、课时包、器材安全**

依据：GB/T 34289-2017《健身器材和健身场所安全标志和标签》
     GB/T 22185-2026《体育场馆公共安全通用要求》
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class ClassBookingCapability(Capability):
    """
    团课容量与候补。

    ⭐ 团课是健身房的核心产品：
       满员了 → 候补名单 → 有人退课 → 谁补上
       → 这套逻辑通用 SaaS 做不了（它们做的是私教预约）
    """

    id = "fitness.class_booking"
    name = "团课容量与候补"
    category = "健身"
    desc = "管理团课满员/候补，自动排出补位顺序"
    inputs = ["classes", "bookings"]
    outputs = ["classes_state", "waitlist", "fill_rate"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        classes = inputs.get("classes") or []
        bookings = inputs.get("bookings") or []
        if not classes:
            return CapabilityResult(ok=False, error="没有课程",
                                    degrade="还没有团课排期")

        by_class: dict[str, list] = {}
        for b in bookings:
            if not isinstance(b, dict):
                continue
            by_class.setdefault(b.get("class_id", ""), []).append(b)

        state, waitlist = [], []
        for c in classes:
            if not isinstance(c, dict):
                continue
            cid = c.get("id", "")
            cap = int(c.get("capacity") or 0)
            bs = by_class.get(cid, [])
            confirmed = [b for b in bs if b.get("status") != "候补"]
            waiting = [b for b in bs if b.get("status") == "候补"]
            # 有退课 → 自动补位
            for b in list(waiting):
                if len(confirmed) < cap:
                    confirmed.append(b)
                    waiting.remove(b)
                    b["promoted"] = True
            rec = {"class": c.get("name", ""), "id": cid, "capacity": cap,
                   "confirmed": len(confirmed), "waitlist": len(waiting),
                   "fill_rate": round(len(confirmed) / cap, 3) if cap else 0,
                   "at": c.get("at", "")}
            if cap and len(confirmed) >= cap:
                rec["status"] = "已满"
            elif waiting:
                rec["status"] = "可候补"
            else:
                rec["status"] = "可报名"
            state.append(rec)
            if waiting:
                waitlist.append({"class": c.get("name", ""),
                                 "members": [w.get("name", "") for w in waiting]})

        # 满班率低的课 → 建议加宣传/换时间
        low = [s for s in state if s["fill_rate"] < 0.4]
        ctx.cost(0.0, "团课管理（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "classes_state": state, "waitlist": waitlist,
            "low_fill": [{"class": s["class"], "fill_rate": s["fill_rate"]}
                         for s in low],
            "avg_fill_rate": round(sum(s["fill_rate"] for s in state)
                                   / len(state), 3) if state else 0})


class SessionPackCapability(Capability):
    """
    课包/次卡核销与冻结（法释〔2025〕4 号合规）。

    ⭐ 关键：**冻结 vs 核销**
       会员请假要冻结课时（不消耗）→ 这是健身房最常被投诉的点
       → 平台把「冻结/解冻/核销」分开记
    """

    id = "fitness.session_pack"
    name = "课包核销与冻结"
    category = "健身"
    desc = "课包余额、冻结/解冻、核销分开记账（合规要求）"
    inputs = ["packs", "transactions"]
    outputs = ["balances", "frozen", "history", "warnings"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        packs = inputs.get("packs") or []
        tx = inputs.get("transactions") or []
        if not packs:
            return CapabilityResult(ok=False, error="没有课包",
                                    degrade="还没有课包数据")

        bal: dict[str, dict] = {}
        for p in packs:
            if not isinstance(p, dict):
                continue
            pid = p.get("id") or p.get("card_id") or ""
            if not pid:
                continue
            bal[pid] = {"id": pid, "customer": p.get("customer", ""),
                        "type": p.get("type", "次卡"),
                        "total": int(p.get("times") or 0),
                        "used": 0, "frozen": 0,
                        "expire_at": p.get("expire_at", 0),
                        "history": []}

        warnings = []
        for t in tx:
            if not isinstance(t, dict):
                continue
            pid = t.get("pack_id") or ""
            if pid not in bal:
                continue
            b = bal[pid]
            act = t.get("action", "核销")
            n = int(t.get("count", 1))
            if act == "核销":
                if b["used"] + b["frozen"] + n > b["total"]:
                    warnings.append(f"「{b['customer']}」课包不够扣"
                                    f"（总 {b['total']}，已用 {b['used']}，"
                                    f"冻结 {b['frozen']}）")
                b["used"] += n
            elif act == "冻结":
                b["frozen"] += n
            elif act == "解冻":
                b["frozen"] = max(0, b["frozen"] - n)
            b["history"].append({"at": t.get("at", 0), "action": act,
                                 "count": n, "note": t.get("note", "")})

        now = time.time()
        for b in bal.values():
            b["remaining"] = b["total"] - b["used"] - b["frozen"]
            b["usable"] = b["total"] - b["used"]
            if b["expire_at"]:
                try:
                    d = (float(b["expire_at"]) - now) / 86400
                    b["days_left"] = round(d, 1)
                    if d < 0 and b["usable"] > 0:
                        warnings.append(f"「{b['customer']}」课包已过期"
                                        f"但还剩 {b['usable']} 次 → 退费或协商")
                    elif 0 <= d <= 30 and b["usable"] > 0:
                        warnings.append(f"「{b['customer']}」课包 {d:.0f} 天后过期，"
                                        f"还剩 {b['usable']} 次 → 提醒续卡")
                except (TypeError, ValueError):
                    pass

        ctx.cost(0.0, "课包核算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "balances": list(bal.values()), "warnings": warnings,
            "history": {k: v["history"] for k, v in bal.items()}})


class EquipmentCheckCapability(Capability):
    """
    器械安全巡检（GB/T 34289-2017）。

    ⭐ 健身店的**一次器械事故 = 直接关门**
       → 巡检记录是免责证据
    """

    id = "fitness.equipment_check"
    name = "器械安全巡检"
    category = "健身"
    desc = "按周期生成器械巡检表，记录问题与整改，缺失会报"
    inputs = ["equipment", "records", "cycle_days"]
    outputs = ["due", "issues", "records_needed"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        eq = inputs.get("equipment") or []
        recs = inputs.get("records") or []
        cycle = int(inputs.get("cycle_days") or 30)
        if not eq:
            return CapabilityResult(ok=False, error="没有器械台账",
                                    degrade="还没有器械清单")

        last: dict[str, float] = {}
        issues = []
        for r in recs:
            if not isinstance(r, dict):
                continue
            eid = r.get("equipment_id", "")
            ts = float(r.get("at") or 0)
            if eid and ts >= last.get(eid, 0):
                last[eid] = ts
            if r.get("issue"):
                issues.append({"equipment": r.get("name", ""),
                               "issue": r.get("issue"),
                               "fixed": bool(r.get("fixed"))})

        now = time.time()
        due, missing = [], []
        for e in eq:
            if not isinstance(e, dict):
                continue
            eid = e.get("id", "")
            name = e.get("name", "")
            ts = last.get(eid, 0)
            days = (now - ts) / 86400 if ts else 999
            rec = {"id": eid, "name": name,
                   "days_since_check": round(days, 1) if ts else None,
                   "last_check": ts}
            if not ts or days >= cycle:
                rec["action"] = "该巡检了"
                due.append(rec)
                if not ts:
                    missing.append(name)
            else:
                rec["action"] = "正常"
            due.append(rec)

        unresolved = [i for i in issues if not i["fixed"]]
        ctx.cost(0.0, "器械巡检（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "equipment": due, "issues": issues,
            "unresolved": unresolved,
            "records_needed": missing,
            "legal_basis": "GB/T 34289-2017《健身器材和健身场所安全标志和标签》"})


class BodyAssessmentCapability(Capability):
    """
    体测档案与目标追踪。

    ⭐ 私教销售的核心：**用体测变化证明效果**
       → 数据散在微信里 → 说服力弱
    """

    id = "fitness.body_assessment"
    name = "体测档案与目标追踪"
    category = "健身"
    desc = "记录体测数据，追踪目标进度，生成对比报告"
    inputs = ["records", "targets"]
    outputs = ["history", "progress", "report"]
    status = "ready"

    FIELDS = [("weight", "体重 kg"), ("body_fat", "体脂率 %"),
              ("muscle", "肌肉量 kg"), ("waist", "腰围 cm")]

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        recs = inputs.get("records") or []
        targets = inputs.get("targets") or {}
        if not recs:
            return CapabilityResult(ok=False, error="没有体测记录",
                                    degrade="还没有体测数据")

        recs_sorted = sorted(
            [r for r in recs if isinstance(r, dict)],
            key=lambda r: float(r.get("at") or 0))
        latest = recs_sorted[-1]
        first = recs_sorted[0]

        progress = []
        for key, label in self.FIELDS:
            try:
                v0 = float(first.get(key) or 0)
                v1 = float(latest.get(key) or 0)
            except (TypeError, ValueError):
                continue
            if not v0 or not v1:
                continue
            tgt = targets.get(key)
            diff = round(v1 - v0, 2)
            item = {"field": label, "start": v0, "now": v1, "delta": diff}
            if tgt:
                try:
                    tf = float(tgt)
                    item["target"] = tf
                    span = tf - v0
                    item["progress_pct"] = round((v1 - v0) / span * 100, 1) \
                        if span else None
                    item["reached"] = (v1 >= tf) if tf > v0 else (v1 <= tf)
                except (TypeError, ValueError):
                    pass
            progress.append(item)

        lines = [f"{latest.get('name', '')} 的体测变化："]
        for p in progress:
            s = f"{p['field']} {p['start']} → {p['now']}（{p['delta']:+}）"
            if p.get("progress_pct") is not None:
                s += f"，目标进度 {p['progress_pct']:.0f}%"
                if p.get("reached"):
                    s += " ✅ 已达标"
            lines.append(s)

        ctx.cost(0.0, "体测追踪（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "history": recs_sorted, "progress": progress,
            "report": "\n".join(lines)})


CAPABILITIES = [
    ClassBookingCapability(),
    SessionPackCapability(),
    EquipmentCheckCapability(),
    BodyAssessmentCapability(),
]
