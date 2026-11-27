# -*- coding: utf-8 -*-
"""
编排器（Orchestrator）
=======================

跑一个智能体的完整流程：读 YAML → 逐步调能力 → 过闸门 → 记账 → 落台账。

⛔⛔⛔ **三条铁律**
------------------------------------------------------------------------
1. **编排器不认识任何具体能力**
   → 它只做「取能力 → 传参 → 收产出 → 记一笔」
   → 加能力不改编排器（这是「能力包」架构的全部意义）

2. **每一步都有证据**
   → 成功的记录产出、耗时、成本
   → 失败的记录错误、降级说明
   → **不允许"静默跳过"**（静默跳过 = 无法排查 = 平台不可信）

3. **闸门在最后统一跑**
   → 因为闸门要检查**所有**产出（文案 + 海报文字）
   → 单步跑闸门只能看到局部，容易漏
   → 但每步能力内部可以提前 block（严重违规直接不出）

4. **人工确认是最后一道**
   → 跑完 → 产物进入「待确认」→ 老板点采纳 → 才入库、才进知识库
"""

from __future__ import annotations

import json
import time
import traceback
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from capability import CapabilityRegistry, RunContext, CapabilityResult
from entitlements import capability_entitlement
from agent_registry import AgentRegistry, AgentCard
from gates import GateRegistry


# ═════════════════════════════════════════════════════════════════════
#  运行记录
# ═════════════════════════════════════════════════════════════════════
@dataclass
class StepRecord:
    step_id: str
    capability: str
    ok: bool = False
    started_at: float = 0.0
    duration: float = 0.0
    outputs: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    degrade: str = ""
    error: str = ""
    skipped: bool = False
    skip_reason: str = ""


@dataclass
class RunRecord:
    run_id: str
    agent_id: str
    tenant: str = "default"
    status: str = "running"      # running / done / blocked / failed
    started_at: float = field(default_factory=time.time)
    finished_at: float = 0.0
    inputs: dict = field(default_factory=dict)
    steps: list[StepRecord] = field(default_factory=list)
    outputs: dict = field(default_factory=dict)
    gate_result: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    cost_yuan: float = 0.0
    # ⭐ 需要升级的权益 key（付费墙拦截时设置）
    upgrade_required: str = ""
    error: str = ""
    confirmed: bool = False
    # ⭐⭐⭐ **service_id**（P1 技能热度看板的数据源）
    #   → 落进 payload → 运营能按「服务」而不是「智能体」看热度
    #   → 因为多个服务可能跑同一个智能体
    service_id: str = ""

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id, "agent_id": self.agent_id,
            "tenant": self.tenant, "status": self.status,
            "started_at": self.started_at, "finished_at": self.finished_at,
            "duration": (self.finished_at or time.time()) - self.started_at,
            "inputs": self.inputs,
            "steps": [asdict(s) for s in self.steps],
            "outputs": self.outputs, "gate_result": self.gate_result,
            "notes": self.notes, "cost_yuan": round(self.cost_yuan, 4),
            "error": self.error, "confirmed": self.confirmed,
            # ⭐ service_id 必须进 payload → 技能热度按服务聚合的数据源
            "service_id": self.service_id,
        }


# ═════════════════════════════════════════════════════════════════════
#  编排器
# ═════════════════════════════════════════════════════════════════════
class Orchestrator:
    def __init__(self, caps: CapabilityRegistry, agents: AgentRegistry,
                 gates: GateRegistry, ledger=None, knowledge=None,
                 entitlement=None):
        # ⭐ 权益引擎（付费墙）。为 None 时**不做任何拦截**
        #   （单元测试和内部调用可以不传）
        self.entitlement = entitlement
        self.caps = caps
        self.agents = agents
        self.gates = gates
        self.ledger = ledger
        self.knowledge = knowledge
        # ⭐ 遥测（可选）。为 None 时不影响任何行为
        self.telemetry = None

    def _track(self, kind: str, name: str, ok: bool = True,
               detail: str = "", duration: float = 0.0, tenant: str = "default",
               meta: dict | None = None):
        """记一条遥测事件。**永不抛异常**。"""
        if self.telemetry is None:
            return
        try:
            self.telemetry.track(kind, name, tenant=tenant, ok=ok,
                                 detail=detail, duration=duration,
                                 meta=meta or {})
        except Exception:
            pass

    # ── 主入口 ──
    def run(self, agent_id: str, inputs: dict, tenant: str = "default",
            opts: dict | None = None) -> RunRecord:
        opts = opts or {}
        card = self.agents.get(agent_id)
        if card is None:
            self._record_rejection(tenant, agent_id, "unknown_agent",
                                   f"未知智能体: {agent_id}")
            raise KeyError(f"未知智能体: {agent_id}")
        if card.status == "invalid":
            self._record_rejection(tenant, agent_id, "invalid_card",
                                   f"配置有误: {card.issues}")
            raise ValueError(f"智能体 {agent_id} 配置有误: {card.issues}")

        # ⛔⛔⛔ **冻结的租户：拒绝执行**（2026-11-24 验收要求）
        #    冻结 = 平台方完全切断该账号
        #    → 智能体不跑、额度不扣、模型不调
        #    → 必须在这里拦（唯一的执行入口），不能只在 UI 上藏按钮
        if self.entitlement is not None and \
                getattr(self.entitlement, "is_frozen", None) and \
                self.entitlement.is_frozen(tenant):
            reason = ""
            try:
                reason = self.entitlement.store.get(tenant).freeze_reason
            except Exception:
                pass
            self._record_rejection(
                tenant, agent_id, "frozen",
                f"账号已冻结：{reason or '平台方已冻结该账号'}")
            raise PermissionError(
                f"账号已冻结：{reason or '平台方已冻结该账号'}")

        run_id = f"run_{uuid.uuid4().hex[:12]}"
        rec = RunRecord(run_id=run_id, agent_id=agent_id, tenant=tenant,
                        inputs=dict(inputs or {}),
                        # ⭐ service_id 落台账（P1 热度看板按服务聚合）
                        service_id=str(opts.get("service_id") or ""))

        ctx = RunContext(
            run_id=run_id, agent_id=agent_id, tenant=tenant,
            inputs=dict(inputs or {}), knowledge=self.knowledge,
            ledger=self.ledger, opts=dict(opts or {}),
        )

        # ── 逐步执行 ──
        for _step_idx, spec in enumerate(card.pipeline):
            sr = StepRecord(step_id=spec.id, capability=spec.capability)
            rec.steps.append(sr)

            cap = self.caps.get(spec.capability)
            if cap is None:
                sr.skipped = True
                sr.skip_reason = f"能力未注册: {spec.capability}"
                rec.notes.append({"level": "warn",
                                  "step": spec.id, "msg": sr.skip_reason})
                if not spec.optional:
                    rec.status = "failed"
                    rec.error = sr.skip_reason
                    break
                continue

            # ── 权益拦截（付费墙的真正落地点）──
            # ⛔⛔⛔ **必须在这里拦，不能只在 UI 上藏按钮**
            #    只在 UI 藏 → 用户换个姿势（直接调 API / 老界面）就绕过去了
            #    在这里拦 → 无论从哪进来都绕不过
            if self.entitlement:
                feat = capability_entitlement(spec.capability)
                if feat and not self.entitlement.can(feat, tenant):
                    sr.skipped = True
                    sr.skip_reason = (
                        f"「{cap.name}」是高级功能，当前档位"
                        f"（{self.entitlement.plan_of(tenant)}）未解锁")
                    rec.notes.append({"level": "info", "step": spec.id,
                                      "msg": sr.skip_reason, "feature": feat,
                                      "upgrade": True})
                    # ⭐ 付费墙埋点（2026-11-25）
                    #   ⛔ **每一个真实拦截都要落一条**（不是只记非 optional）
                    try:
                        from paywall_log import log_paywall
                        log_paywall(tenant, feature=feat,
                                    source="orchestrator",
                                    detail=f"step={spec.id} · "
                                           f"optional={spec.optional}")
                    except Exception:
                        pass
                    if not spec.optional:
                        rec.status = "blocked"
                        rec.error = sr.skip_reason
                        rec.upgrade_required = feat
                        break
                    continue

            # ── 配额拦截（生成次数）──
            # ⛔⛔⛔ **一次运行只扣 1 次**（2026-11-24 实测踩到）
            #    原来写 `not spec.optional` → **每个步骤都扣一次**
            #    groupon 有 5 个步骤 → 跑一次扣 5 次
            #    → 商家额度被悄悄吃掉 5 倍 → 免费版 60 次只能跑 12 次
            #    ⛔ 这是"商家不知道自己被多扣了"的那种坑
            #    ✅ 正确：只在这条流水线的**第一个步骤**扣
            if self.entitlement and not spec.optional and _step_idx == 0:
                if not self.entitlement.consume("quota.runs_month", 1, tenant):
                    rem = self.entitlement.remaining("quota.runs_month", tenant)
                    sr.skipped = True
                    sr.skip_reason = (
                        f"本月生成次数已用完（剩余 {rem} 次）。"
                        f"升级档位可提高额度，或下个计费周期自动恢复。")
                    rec.notes.append({"level": "info", "step": spec.id,
                                      "msg": sr.skip_reason, "upgrade": True})
                    rec.status = "blocked"
                    rec.error = sr.skip_reason
                    rec.upgrade_required = "quota.runs_month"
                    # ⭐ 付费墙埋点（配额耗尽也是拦截）
                    try:
                        from paywall_log import log_paywall
                        log_paywall(tenant, feature="quota.runs_month",
                                    source="orchestrator",
                                    detail=f"step={spec.id} · 剩余 {rem}")
                    except Exception:
                        pass
                    break

            # 组装这一步的入参
            step_inputs = self._collect_inputs(spec, ctx)
            missing = [k for k, v in step_inputs.items()
                       if v is None and k in spec.inputs]
            if missing:
                # 入参缺失：交给能力自己决定（有的能力能自己兜底）
                rec.notes.append({"level": "warn", "step": spec.id,
                                  "msg": f"入参缺失: {missing}"})

            sr.started_at = time.time()
            try:
                res = cap.run(ctx, step_inputs)
            except Exception as e:
                sr.duration = time.time() - sr.started_at
                sr.ok = False
                sr.error = f"{type(e).__name__}: {e}"
                rec.notes.append({"level": "error", "step": spec.id,
                                  "msg": sr.error,
                                  "trace": traceback.format_exc(limit=3)})
                if not spec.optional:
                    rec.status = "failed"
                    rec.error = sr.error
                    break
                continue

            sr.duration = time.time() - sr.started_at
            sr.ok = bool(res.ok)
            sr.outputs = dict(res.outputs or {})
            sr.notes = list(res.notes or [])
            sr.degrade = res.degrade or ""
            sr.error = res.error or ""

            # 产出写进 ctx，供后续步骤取用
            ctx.steps[spec.id] = dict(res.outputs or {})

            if res.degrade:
                rec.notes.append({"level": "degrade", "step": spec.id,
                                  "msg": res.degrade})

            # 成本累计
            for n in ctx.notes:
                if n.get("kind") == "cost":
                    rec.cost_yuan += float(n.get("yuan", 0) or 0)

            # ⭐ **步骤级埋点**（2026-11-24）
            #    监控终端要能实时看到「哪个环节失败/慢」
            self._track(
                "step", f"{spec.id}", ok=bool(sr.ok),
                detail=(sr.error or sr.degrade or "")[:400],
                duration=float(sr.duration or 0), tenant=tenant,
                meta={"agent": agent_id, "capability": spec.capability,
                      "skip_reason": sr.skip_reason or ""})

            # 能力内部提前 block（严重违规直接不出产物）
            if res.blocked:
                rec.status = "blocked"
                rec.error = res.block_reason or "能力内部合规拦截"
                sr.ok = False
                break

            if not res.ok and not spec.optional:
                rec.status = "failed"
                rec.error = res.error or f"步骤 {spec.id} 失败"
                break

        # ── 汇总产出 ──
        rec.outputs = self._collect_outputs(card, ctx)

        # ── 闸门（最后统一跑）──
        if rec.status in ("running", "done"):
            gate_texts = self._gate_texts(rec.outputs)
            gr = self.gates.run(gate_texts, card.gates or None,
                                ctx=self._gate_ctx(ctx, rec))
            rec.gate_result = gr.to_dict()
            if not gr.passed:
                rec.status = "blocked"
                rec.error = f"合规闸门拦截：{len(gr.hits)} 处"
            else:
                rec.status = "done"

        rec.finished_at = time.time()
        rec.notes = ctx.notes

        # ── 落台账 ──
        if self.ledger:
            try:
                self.ledger.save_run(rec)
            except Exception as e:
                rec.notes.append({"level": "warn", "msg": f"台账写入失败: {e}"})

        # ⭐ **运行级埋点**（监控终端的「谁在用、用什么、成功了没」）
        #    ⛔ RunRecord **没有 duration 字段**（只有 started_at / finished_at）
        #    → 原来写 rec.duration → AttributeError → 整个智能体崩
        #    → 这类 bug 是「加埋点时引入的」，加完必须跑全量回归
        _dur = 0.0
        try:
            _dur = float((rec.finished_at or 0) - (rec.started_at or 0))
            if _dur <= 0:
                _dur = float(sum(x.duration or 0 for x in rec.steps))
        except Exception:
            _dur = 0.0
        self._track(
            "run", agent_id, ok=(rec.status == "done"),
            detail=(rec.error or rec.upgrade_required or "")[:400],
            duration=_dur, tenant=tenant,
            meta={"status": rec.status, "cost": rec.cost_yuan,
                  "steps": len(rec.steps),
                  "failed_steps": sum(1 for x in rec.steps if not x.ok),
                  "blocked": rec.status == "blocked"})

        return rec

    # ── 拒绝台账（2026-11-25 验收质询）────────────────────────
    def _record_rejection(self, tenant: str, agent_id: str,
                          reason_code: str, detail: str) -> None:
        """
        把「**被拒绝的调用**」也写进台账。

        ⛔⛔⛔ **为什么必须有这个**（验收质询实测发现）
           原来 save_run() 在 run() 的**最末尾**（第 305 行）
           → 任何**提前 raise** 的路径都跳过落账
           → 落空的 3 条路径：
             ① 冻结 → PermissionError（**欠费/违规停服的证据没了**）
             ② 未知智能体 → KeyError
             ③ 配置有误 → ValueError
           → 后果：商家被冻结后反复调用 → **台账里一条记录都没有**
           → 纠纷时平台方拿不出「他被拒了多少次」的证据
           → 这正是验收问的「有没有旁路漏掉拒绝记录」→ **答案是：原来有**

        ✅ 修法：拒绝也落一条 status='rejected' 的记录
           → 台账 = 「所有尝试」而非「只有成功的」
        """
        if not self.ledger:
            return
        try:
            rec = RunRecord(agent_id=agent_id, tenant=tenant,
                            status="rejected")
            rec.error = f"[{reason_code}] {detail}"[:500]
            rec.finished_at = time.time()
            rec.notes = [{"level": "reject", "step": reason_code,
                          "msg": detail[:400]}]
            self.ledger.save_run(rec)
        except Exception:
            # ⛔ 落账失败不能反过来炸掉主流程（拒绝本身已经发生）
            pass

    # ── 入参组装 ──
    def _collect_inputs(self, spec, ctx: RunContext) -> dict:
        """这一步能拿到的所有变量：用户输入 + 前序步骤产出。"""
        out = dict(ctx.inputs)
        for step_id, outputs in ctx.steps.items():
            out.update(outputs)
        # 只保留这一步声明需要的（但也带上全部，方便能力自取）
        picked = {k: out.get(k) for k in spec.inputs} if spec.inputs else {}
        # 全量也给（能力可以自取额外字段）
        picked["_all"] = out
        return picked

    # ── 产出汇总 ──
    def _collect_outputs(self, card: AgentCard, ctx: RunContext) -> dict:
        all_out = dict(ctx.inputs)
        for outputs in ctx.steps.values():
            all_out.update(outputs)
        if card.outputs:
            return {k: all_out.get(k) for k in card.outputs}
        return all_out

    # ── 闸门要检查的文本 ──
    def _gate_texts(self, outputs: dict) -> dict:
        """从产出里抽出「要检查的文本」。

        ⛔ 只抽**会发给商家/顾客的文字**：
           海报图片本身不查（图片里的字是图层叠加的，会被单独抽出来）
           结构化数据（价格表、事实卡）也要查 —— 里面可能有违规表述
        """
        texts: dict[str, str] = {}
        for key, val in (outputs or {}).items():
            if isinstance(val, str) and val.strip():
                texts[key] = val
            elif isinstance(val, list):
                parts = []
                for it in val:
                    if isinstance(it, str):
                        parts.append(it)
                    elif isinstance(it, dict):
                        for f in ("text", "body", "hook", "cta",
                                  "interaction", "note", "title", "claim"):
                            if isinstance(it.get(f), str):
                                parts.append(it[f])
                if parts:
                    texts[key] = "\n".join(parts)
            elif isinstance(val, dict):
                parts = []
                for f in ("text", "body", "hook", "cta", "note", "title",
                          "ocr_text", "deadline", "pickup", "brand",
                          "subtitle", "trust", "notice"):
                    v = val.get(f)
                    if isinstance(v, str):
                        parts.append(v)
                    elif isinstance(v, list):
                        parts.extend([x for x in v if isinstance(x, str)])
                if parts:
                    texts[key] = "\n".join(parts)
        return texts

    def _gate_ctx(self, ctx: RunContext, rec: RunRecord) -> dict:
        c = {"sent_this_week": ctx.inputs.get("sent_this_week", 0) or 0,
             "weekly_limit": ctx.inputs.get("weekly_limit", 3) or 3}
        poster = rec.outputs.get("poster")
        if isinstance(poster, dict):
            c["has_ai_image"] = bool(poster.get("has_ai_image"))
        return c
