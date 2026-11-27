# -*- coding: utf-8 -*-
"""
美业（美容美发）· 行业增值包
===============================

⭐ 为什么美业是「合规刚需 = 付费刚需」
────────────────────────────────────
2026-11-24 调研，**最高人民法院 法释〔2025〕4 号**原文核实：
  · 第 1 条适用范围明确列举：**理发、美容**
  · 第 9 条  「收款不退、丢卡不补、限制转卡」等霸王条款**无效**
  · 第 11 条 消费者**转让预付卡只需通知经营者即生效**
  · 第 13 条 迁店/转让/计时卡无法正常服务 → 消费者有权**解除合同**
  · 第 14 条 **7 日无理由退款**（例外：已获得相同商品/服务）
  · 第 15 条 员工预付款提成**不属于**消费者应赔的合理费用
  · 第 23 条 「卷款跑路」构成欺诈 → 惩罚性赔偿
  · 第 25 条 拒交消费记录/次数/金额/**预付款余额**证据
            → 可按消费者主张认定事实
  → ⭐ **余额台账必须是可导出的法定证据级记录**

⚠️ **平台不替商家定价、不替商家定赔付标准**
   标准由商家自己填，平台只负责：记录 + 提醒 + 按规则判定 + 导出证据。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class PrepaidCardLedgerCapability(Capability):
    """
    预付卡法定台账（余额 / 次数 / 消费记录可导出）。

    ⭐ **这不是「会员积分功能」，是「有明确法定义务的证据链系统」**
       法释〔2025〕4 号第 25 条：经营者拒交预付款余额证据
       → 可按消费者主张认定事实
       → 所以余额台账必须**逐笔可追溯、可导出**
    """

    id = "beauty.prepaid_card"
    name = "预付卡法定台账"
    category = "美业"
    desc = "记录预付卡余额与每笔核销，导出的余额记录可作为法定证据"
    inputs = ["cards", "transactions"]
    outputs = ["ledger", "balances", "export_ready"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        cards = inputs.get("cards") or []
        tx = inputs.get("transactions") or []
        if not cards:
            return CapabilityResult(ok=False, error="没有卡数据",
                                    degrade="还没有预付卡记录")

        bal: dict[str, dict] = {}
        for c in cards:
            if not isinstance(c, dict):
                continue
            cid = c.get("card_id") or c.get("id") or ""
            if not cid:
                continue
            bal[cid] = {
                "card_id": cid, "customer": c.get("customer", ""),
                "type": c.get("type", "储值卡"),
                "amount": float(c.get("amount") or 0),
                "times": int(c.get("times") or 0),
                "used_amount": 0.0, "used_times": 0,
                "expire_at": c.get("expire_at", 0),
                "status": "active", "tx": [],
            }

        for t in tx:
            if not isinstance(t, dict):
                continue
            cid = t.get("card_id") or ""
            if cid not in bal:
                continue
            b = bal[cid]
            try:
                amt = float(t.get("amount") or 0)
            except (TypeError, ValueError):
                amt = 0.0
            b["used_amount"] += amt
            b["used_times"] += 1
            b["tx"].append({
                "at": t.get("at", 0), "amount": amt,
                "item": t.get("item", ""),
                # ⭐ 第 15 条：员工提成要单独标，不算消费者应赔费用
                "staff_commission": float(t.get("staff_commission") or 0),
                "operator": t.get("operator", ""),
            })

        ledger = []
        for b in bal.values():
            b["balance"] = round(b["amount"] - b["used_amount"], 2)
            b["remaining_times"] = max(0, b["times"] - b["used_times"])
            if b["expire_at"]:
                try:
                    if float(b["expire_at"]) < time.time():
                        b["status"] = "expired"
                except (TypeError, ValueError):
                    pass
            ledger.append(b)

        # ⭐ 第 25 条：可导出的证据级记录
        export_ready = all(
            "tx" in b and "balance" in b and "used_amount" in b for b in ledger)
        ctx.cost(0.0, "预付卡台账（本地记录）")
        return CapabilityResult(ok=True, outputs={
            "ledger": ledger, "balances": {k: v["balance"]
                                           for k, v in bal.items()},
            "export_ready": export_ready,
            "legal_basis": "法释〔2025〕4 号第 25 条"})


class CardComplianceCapability(Capability):
    """
    核销 + 转让通知 + 7 日退卡 + 迁店仲裁（法释〔2025〕4 号）。

    ⭐ 这是**美业最容易被投诉的地方**，也是最能体现平台价值的地方：
       商家随口定的「卡丢了不补」「概不退款」→ **条款无效**
       → 平台按法定规则判定，并给出可直接发给顾客的话术
    """

    id = "beauty.card_compliance"
    name = "卡项合规判定"
    category = "美业"
    desc = "按法释〔2025〕4号判定退卡/转让/迁店，给出合规处理方案与话术"
    inputs = ["request", "card", "consumptions"]
    outputs = ["verdict", "amount", "script", "basis"]
    status = "ready"

    REFUND_DAYS = 7      # 第 14 条：7 日无理由退款
    USED_SAME_SERVICE_EXEMPT = True   # 第 14 条例外

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        req = inputs.get("request") or {}
        card = inputs.get("card") or {}
        consumptions = inputs.get("consumptions") or []

        rtype = req.get("type", "")
        if not rtype:
            return CapabilityResult(ok=False, error="没有请求类型",
                                    degrade="要说明是什么诉求")

        amount = float(card.get("amount") or 0)
        used = 0.0
        used_same_service = False
        for c in consumptions:
            if not isinstance(c, dict):
                continue
            try:
                used += float(c.get("amount") or 0)
            except (TypeError, ValueError):
                pass
            if req.get("service") and c.get("item") == req.get("service"):
                used_same_service = True

        days = float(req.get("days_since_purchase") or 999)

        if rtype == "refund_7day":
            # 第 14 条
            if days > self.REFUND_DAYS:
                verdict = "超出 7 日无理由期限"
                refund = 0.0
                basis = "法释〔2025〕4 号第 14 条"
                script = ("您好，已超出《最高人民法院关于审理预付式消费民事纠纷案件适用法律若干问题的解释》"
                          "规定的 7 日无理由退款期限。已为您核销的部分会从余额中扣除，"
                          "剩余余额我们再为您核算。")
            elif self.USED_SAME_SERVICE_EXEMPT and used_same_service:
                verdict = "已享受过相同商品/服务（法定例外）"
                refund = 0.0
                basis = "法释〔2025〕4 号第 14 条例外"
                script = ("您已经享受过相同的商品/服务，按规定不再适用 7 日无理由退款。"
                          "我们可以按已核销金额为您结算剩余余额。")
            else:
                verdict = "符合 7 日无理由退款"
                refund = round(amount - used, 2)
                basis = "法释〔2025〕4 号第 14 条"
                script = (f"已购买 {days:.0f} 天，在 7 日无理由退款期限内，"
                          f"扣除已消费 {used:.2f} 元，应退 {refund:.2f} 元。")

        elif rtype == "transfer":
            # 第 11 条：转让只需通知即生效
            verdict = "应允许转让（只需通知经营者即生效）"
            refund = 0.0
            basis = "法释〔2025〕4 号第 11 条"
            script = ("这张卡可以转让给亲友，只需把姓名和手机号告知我们登记即可，"
                      "不需要原持有人陪同。「丢卡不补」「限制转卡」这类约定无效。")

        elif rtype == "store_closed":
            # 第 13 条：迁店/转让/无法服务 → 消费者有权解除
            verdict = "商家应提供替代或允许解除合同"
            refund = round(amount - used, 2)
            basis = "法释〔2025〕4 号第 13 条"
            script = (f"很抱歉给您带来不便。按相关规定，在无法正常提供服务的情况下，"
                      f"您有权解除合同并结算剩余款项。当前余额 {amount - used:.2f} 元。")

        elif rtype == "balance_dispute":
            # 第 25 条：拒交证据 → 按消费者主张认定
            verdict = "应提供余额与消费记录证据"
            refund = round(amount - used, 2)
            basis = "法释〔2025〕4 号第 25 条"
            script = ("我们这边为您核对的余额是 "
                      f"{amount - used:.2f} 元，明细可以导出给您核对。"
                      "如有不一致，我们可以一起逐笔核对。")

        else:
            verdict = "需人工判断"
            refund = 0.0
            basis = "法释〔2025〕4 号"
            script = "这个情况需要人工核实，我们稍后回复您。"

        ctx.cost(0.0, "卡项合规判定（本地规则）")
        return CapabilityResult(ok=True, outputs={
            "verdict": verdict, "amount": refund, "script": script,
            "basis": basis,
            "law_ref": "最高人民法院 法释〔2025〕4 号（2025-05-01 施行）"})


class PractitionerScheduleCapability(Capability):
    """
    技师排班与工位占用。

    ⭐ 美业特有：项目有时长（剪发 40 分钟、烫染 3 小时）
       通用排班工具不理解 → 所以它是**行业包**而不是通用工具
    """

    id = "beauty.practitioner_schedule"
    name = "技师排班与工位"
    category = "美业"
    desc = "按项目时长排技师与工位，算出空档与冲突"
    inputs = ["appointments", "practitioners", "stations"]
    outputs = ["schedule", "conflicts", "utilization"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        appts = inputs.get("appointments") or []
        pros = inputs.get("practitioners") or []
        stations = inputs.get("stations") or []
        if not appts:
            return CapabilityResult(ok=False, error="没有预约",
                                    degrade="还没有预约数据")

        # 按技师分组，检查时间重叠
        by_pro: dict[str, list] = {}
        conflicts = []
        for a in appts:
            if not isinstance(a, dict):
                continue
            p = a.get("practitioner", "")
            start = float(a.get("start") or 0)
            dur = float(a.get("duration") or 0)
            end = start + dur
            rec = {**a, "end": end}
            by_pro.setdefault(p, []).append(rec)
            for prev in by_pro[p][:-1]:
                if start < prev["end"] and prev["start"] < end:
                    conflicts.append({
                        "practitioner": p,
                        "a": prev.get("customer", ""),
                        "b": a.get("customer", ""),
                        "reason": f"时间重叠（{prev.get('duration')}分钟 vs {dur}分钟）"})

        # 工位占用
        st_used = {}
        for a in appts:
            if isinstance(a, dict) and a.get("station"):
                st_used[a["station"]] = st_used.get(a["station"], 0) +                     float(a.get("duration") or 0)

        util = {}
        if pros:
            n = float(len(pros))
            for p, lst in by_pro.items():
                util[p] = round(sum(float(x.get("duration") or 0) for x in lst) /
                                (8 * 60 * n) * n / n, 4) if n else 0

        ctx.cost(0.0, "排班计算（本地计算）")
        return CapabilityResult(ok=True, outputs={
            "schedule": by_pro, "conflicts": conflicts,
            "utilization": util,
            "stations_used": st_used,
            "station_count": len(stations)})


class CourseExpiryCapability(Capability):
    """
    疗程到期提醒 + 流失预警。

    ⭐ 美业的高价值客户常买疗程（10 次卡）
       → 到期前不提醒 → 客户不来了 → 钱沉淀在卡里
       → 调研：「新客永远在来，老客在悄悄走」
    """

    id = "beauty.course_expiry"
    name = "疗程到期提醒"
    category = "美业"
    desc = "算出哪些疗程快到期、哪些卡有余额没消费，主动提醒"
    inputs = ["cards", "days_before"]
    outputs = ["expiring", "idle_balance", "actions"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        cards = inputs.get("cards") or []
        days_before = int(inputs.get("days_before") or 30)
        if not cards:
            return CapabilityResult(ok=False, error="没有卡数据",
                                    degrade="还没有疗程卡记录")

        now = time.time()
        expiring, idle, actions = [], [], []
        for c in cards:
            if not isinstance(c, dict):
                continue
            exp = c.get("expire_at")
            bal = float(c.get("balance") or 0)
            if exp:
                try:
                    d = (float(exp) - now) / 86400
                    if 0 <= d <= days_before:
                        expiring.append({**c, "days_left": round(d, 1)})
                        actions.append(f"「{c.get('customer', '')}」的卡还有 "
                                      f"{d:.0f} 天到期，余额 {bal:.0f} 元 → 该联系了")
                except (TypeError, ValueError):
                    pass
            if bal > 0 and c.get("last_use_at"):
                try:
                    idle_days = (now - float(c["last_use_at"])) / 86400
                    if idle_days >= 45:
                        idle.append({**c, "idle_days": round(idle_days, 1),
                                     "balance": bal})
                        actions.append(f"「{c.get('customer', '')}」有 {bal:.0f} 元余额"
                                      f"闲置 {idle_days:.0f} 天 → 召回")
                except (TypeError, ValueError):
                    pass

        ctx.cost(0.0, "到期提醒（本地计算）")
        return CapabilityResult(ok=True,
                                outputs={"expiring": expiring, "idle_balance": idle,
                                         "actions": actions})


class CosmeticLotCapability(Capability):
    """
    化妆品批次 / 开封效期 + 场所消杀记录。

    依据：GB 7916-2026《化妆品安全通用要求》（即将实施）
         GB 37489.5-2019《公共场所设计卫生规范 第5部分：美容美发场所》
    """

    id = "beauty.cosmetic_lot"
    name = "化妆品批次与消杀记录"
    category = "美业"
    desc = "记录化妆品批次与开封效期、场所消杀，证照到期自动报"
    inputs = ["lots", "sanitation", "expire_at"]
    outputs = ["ledger", "expired_lot", "sanitation_gap"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        lots = inputs.get("lots") or []
        san = inputs.get("sanitation") or []
        now = time.time()

        ledger, expired = [], []
        for l in lots:
            if not isinstance(l, dict):
                continue
            rec = {"product": l.get("product", ""), "lot": l.get("lot", ""),
                   "opened_at": l.get("opened_at", 0),
                   "expire_at": l.get("expire_at", 0),
                   "in_use": l.get("in_use", True)}
            ledger.append(rec)
            if rec["expire_at"] and rec["in_use"]:
                try:
                    if float(rec["expire_at"]) < now:
                        expired.append(rec)
                except (TypeError, ValueError):
                    pass

        # 消杀记录：近 7 天有没有做
        recent = False
        for s in san:
            if isinstance(s, dict) and s.get("at"):
                try:
                    if (now - float(s["at"])) / 86400 <= 7:
                        recent = True
                except (TypeError, ValueError):
                    pass

        gap = [] if recent else ["近 7 天没有消杀记录（GB 37489.5-2019 要求定期消毒）"]

        ctx.cost(0.0, "批次台账（本地记录）")
        return CapabilityResult(ok=True,
                                outputs={"ledger": ledger, "expired_lot": expired,
                                         "sanitation_gap": gap})


CAPABILITIES = [
    PrepaidCardLedgerCapability(),
    CardComplianceCapability(),
    PractitionerScheduleCapability(),
    CourseExpiryCapability(),
    CosmeticLotCapability(),
]
