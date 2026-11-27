# -*- coding: utf-8 -*-
"""
教育 / 培训 · 行业增值包
===========================

⭐ 教培行业的独特性
────────────────────
· **课时消耗与退费**是最大痛点（也是纠纷最多）
  → 法释〔2025〕4 号适用范围含"**培训**"
· **试听转化漏斗**决定生死
· **教师课酬**多寡与排课直接相关
· **出勤**需要频繁记录

依据：GB/T 42411.4-2025《非学历教育课程数据模型》
     GB/T 42411.5-2026《职业教育课程数据模型》
     法释〔2025〕4 号（适用范围含培训）
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class EnrollmentFunnelCapability(Capability):
    """试听转化漏斗分析。"""

    id = "training.funnel"
    name = "试听转化漏斗"
    category = "教育"
    desc = "分析 咨询→试听→报名 的漏斗，定位流失最大的环节"
    inputs = ["funnel"]
    outputs = ["stages", "drop_off", "actions"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        f = inputs.get("funnel") or {}
        if not f:
            return CapabilityResult(ok=False, error="没有漏斗数据",
                                    degrade="还没有转化数据")

        stages = [{"stage": "咨询", "n": int(f.get("consult", 0))},
                  {"stage": "试听", "n": int(f.get("trial", 0))},
                  {"stage": "报名", "n": int(f.get("enroll", 0))}]
        for i, s in enumerate(stages):
            if i == 0 or not stages[i-1]["n"]:
                s["rate"] = 1.0 if i == 0 else 0
                s["drop_rate"] = 0
                continue
            s["rate"] = round(s["n"] / stages[i-1]["n"], 4)
            s["drop_rate"] = round(1 - s["rate"], 4)

        actions = []
        for i in range(1, len(stages)):
            if stages[i]["drop_rate"] > 0.5:
                actions.append(
                    f"「{stages[i-1]['stage']} → {stages[i]['stage']}」"
                    f"流失 {stages[i]['drop_rate']*100:.0f}%（最大流失点）"
                    f" → 查：试听体验 / 邀约话术 / 时段安排")
        if not actions:
            actions.append("各环节转化正常")

        ctx.cost(0.0, "漏斗分析（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "stages": stages, "actions": actions,
            "overall_rate": stages[-1]["rate"] if stages else 0})


class CourseDeductionCapability(Capability):
    """
    课包核销与退费核算（法释〔2025〕4 号）。

    ⭐ 退费是教培**纠纷第一名**
       → 关键：已上多少、剩多少、**按什么标准退**
       → 平台只负责**算清楚并出证据**，退多少由商家决定
    """

    id = "training.course_deduction"
    name = "课时核销与退费核算"
    category = "教育"
    desc = "按已上课时算退费金额，核销与冻结分开记账"
    inputs = ["packages", "lessons", "refund_requests"]
    outputs = ["balances", "refunds", "warnings"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        pkgs = inputs.get("packages") or []
        lessons = inputs.get("lessons") or []
        refunds = inputs.get("refund_requests") or []
        if not pkgs:
            return CapabilityResult(ok=False, error="没有课包",
                                    degrade="还没有课包数据")

        bal: dict[str, dict] = {}
        for p in pkgs:
            if not isinstance(p, dict):
                continue
            pid = p.get("id") or ""
            if not pid:
                continue
            bal[pid] = {"id": pid, "student": p.get("student", ""),
                        "total_hours": float(p.get("hours") or 0),
                        "used_hours": 0.0, "frozen_hours": 0.0,
                        "price": float(p.get("price") or 0),
                        "discount": float(p.get("discount") or 0)}

        for l in lessons:
            if not isinstance(l, dict):
                continue
            pid = l.get("package_id") or ""
            if pid not in bal:
                continue
            h = float(l.get("hours") or 0)
            if l.get("action") == "冻结":
                bal[pid]["frozen_hours"] += h
            else:
                bal[pid]["used_hours"] += h

        results, warnings = [], []
        for r in refunds:
            if not isinstance(r, dict):
                continue
            pid = r.get("package_id") or ""
            b = bal.get(pid)
            if not b:
                warnings.append(f"找不到课包 {pid}")
                continue
            used = b["used_hours"]
            total = b["total_hours"]
            if total <= 0:
                continue
            # 按未上课时数比例退（商家可改比例）
            ratio = float(r.get("refund_ratio") or 1.0)
            unused_ratio = max(0.0, (total - used) / total)
            paid = round(b["price"] - b["discount"], 2)
            refund = round(paid * unused_ratio * ratio, 2)
            results.append({
                "student": b["student"], "package_id": pid,
                "total_hours": total, "used_hours": used,
                "unused_hours": round(total - used, 2),
                "paid": paid, "refund": refund,
                "ratio": ratio,
                "note": "按未上课时数比例退；退费标准由商家定"})

        for b in bal.values():
            b["remaining_hours"] = round(b["total_hours"] - b["used_hours"]
                                         - b["frozen_hours"], 2)
            if b["remaining_hours"] <= 0:
                warnings.append(f"「{b['student']}」课包已上完")

        ctx.cost(0.0, "退费核算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "balances": list(bal.values()), "refunds": results,
            "warnings": warnings,
            "legal_note": "法释〔2025〕4 号：预付式消费退费须提供消费记录与余额证据"})


class TeacherPayCapability(Capability):
    """教师课酬核算。"""

    id = "training.teacher_pay"
    name = "教师课酬核算"
    category = "教育"
    desc = "按课时/班型/提成算教师课酬，核对考勤"
    inputs = ["lessons", "teachers"]
    outputs = ["per_teacher", "total", "disputes"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        lessons = inputs.get("lessons") or []
        teachers = inputs.get("teachers") or []
        if not lessons:
            return CapabilityResult(ok=False, error="没有排课记录",
                                    degrade="还没有排课数据")

        rate_map = {}
        for t in teachers:
            if isinstance(t, dict):
                rate_map[t.get("name", "")] = float(t.get("rate") or 0)

        per: dict[str, dict] = {}
        disputes = []
        for l in lessons:
            if not isinstance(l, dict):
                continue
            who = l.get("teacher", "")
            if not who:
                continue
            h = float(l.get("hours") or 0)
            n = int(l.get("students") or 0)
            rate = rate_map.get(who, 0)
            base = round(h * rate, 2)
            # 按学生数的提成
            bonus_rate = float(l.get("bonus_per_student") or 0)
            bonus = round(n * bonus_rate, 2)
            rec = per.setdefault(who, {"teacher": who, "hours": 0.0,
                                       "students": 0, "base": 0.0,
                                       "bonus": 0.0, "pay": 0.0,
                                       "lessons": 0})
            rec["hours"] = round(rec["hours"] + h, 2)
            rec["students"] += n
            rec["base"] = round(rec["base"] + base, 2)
            rec["bonus"] = round(rec["bonus"] + bonus, 2)
            rec["lessons"] += 1
            rec["pay"] = round(rec["pay"] + base + bonus, 2)
            # 考勤争议
            if l.get("attended") is False:
                disputes.append({"teacher": who, "lesson": l.get("no", ""),
                                 "reason": "标记为未到课，课酬待核"})

        ctx.cost(0.0, "课酬核算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "per_teacher": sorted(per.values(), key=lambda x: -x["pay"]),
            "total": round(sum(x["pay"] for x in per.values()), 2),
            "disputes": disputes})


class AttendanceCapability(Capability):
    """出勤记录与缺勤预警。"""

    id = "training.attendance"
    name = "出勤与缺勤预警"
    category = "教育"
    desc = "按课程统计出勤，标出出勤差可能流失的学员"
    inputs = ["records", "threshold"]
    outputs = ["attendance", "at_risk", "stats"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        recs = inputs.get("records") or []
        thr = float(inputs.get("threshold") or 0.8)
        if not recs:
            return CapabilityResult(ok=False, error="没有出勤记录",
                                    degrade="还没有出勤数据")

        by: dict[str, dict] = {}
        for r in recs:
            if not isinstance(r, dict):
                continue
            s = r.get("student", "")
            if not s:
                continue
            d = by.setdefault(s, {"student": s, "present": 0, "absent": 0,
                                   "late": 0, "total": 0})
            d["total"] += 1
            st = r.get("status", "出勤")
            if st == "出勤":
                d["present"] += 1
            elif st == "迟到":
                d["late"] += 1
            else:
                d["absent"] += 1

        attendance, at_risk = [], []
        for s, d in by.items():
            if d["total"] == 0:
                continue
            rate = (d["present"] + d["late"] * 0.5) / d["total"]
            rec = {**d, "rate": round(rate, 4)}
            attendance.append(rec)
            if rate < thr:
                at_risk.append(rec)

        attendance.sort(key=lambda x: x["rate"])
        ctx.cost(0.0, "出勤统计（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "attendance": attendance, "at_risk": at_risk,
            "stats": {"students": len(by),
                      "avg_rate": round(sum(a["rate"] for a in attendance)
                                        / len(attendance), 4) if attendance else 0,
                      "at_risk_count": len(at_risk)}})


CAPABILITIES = [
    EnrollmentFunnelCapability(),
    CourseDeductionCapability(),
    TeacherPayCapability(),
    AttendanceCapability(),
]
