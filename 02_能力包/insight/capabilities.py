# -*- coding: utf-8 -*-
"""
能力包 · 经营洞察
==================

⛔⛔⛔ **这个能力回答的是"真相源在哪"** ⚠️⚠️⚠️

一个常见误解：「让 AI 调研实际情况」
→ **实际销售情况不在网上，在商家自己的库里**

- 上轮哪些品真卖了、卖了多少 → `orders.sqlite`
- 谁是老客、谁在流失 → `customers.sqlite`
- 每轮经营健康度、零销品 → `ledger.sqlite`
→ 这些是**唯一真相源**。LLM 没有这些数据，联网也查不到。

所以本能力做三件事：
1. **读本地经营库**（跨轮台账）→ 真实销量、复购、零销
2. **给出依据，不给结论**（选品建议只说"依据是 X"，定价是老板的决策）
3. **外网只做窄的事**：找可验证证据（产地/分级/检测），不做"了解行情"

⛔ 复用：直接调用已验证的 groupon/cycle.py + customers.py + ledger.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402

_GROUPON = Path(r"C:\Users\cbw\Desktop\智能工作台\backend\pipeline\groupon")
DATA_DIR = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon")


class SalesInsight(Capability):
    """
    销售洞察：读本地经营库，出**带依据**的洞察。

    ⛔ **只给依据，不给结论**（同 groupon 方法论 1.3 第三条铁律）
    → 「上轮 X 品零销，因为没人报数」是依据
    → 「建议下架 X 品」是结论 → ⛔ 不给（定价/选品是老板的决策）
    """

    id = "insight.sales_context"
    name = "经营洞察（带依据）"
    category = "洞察"
    desc = ("读本地经营库（订单/客户/台账），产出带数据依据的经营上下文。"
            "⛔ 只给依据，不给结论。")
    inputs = ["product"]
    outputs = ["sales_context"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        product = inputs.get("product") or ""
        context = {"product": product, "evidence": [], "warnings": []}

        if not DATA_DIR.is_dir():
            context["warnings"].append(
                f"经营库不可用（{DATA_DIR} 不存在）→ 只能按当前输入出稿，"
                f"没有历史依据")
            return CapabilityResult(ok=True,
                                    outputs={"sales_context": context},
                                    degrade="无本地经营库")

        # ── ① 台账：跨轮健康度 ──
        try:
            import ledger as lg
            dbp = DATA_DIR / "ledger.sqlite"
            if dbp.exists():
                con = __import__("sqlite3").connect(str(dbp), timeout=10)
                con.row_factory = __import__("sqlite3").Row
                rounds = con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
                tables = [r[0] for r in rounds]
                context["tables"] = tables
                if "rounds" in tables:
                    rows = con.execute(
                        "SELECT * FROM rounds ORDER BY rowid DESC LIMIT 5"
                    ).fetchall()
                    context["recent_rounds"] = [dict(r) for r in rows]
                con.close()
        except Exception as e:
            context["warnings"].append(f"台账读取失败：{e}")

        # ── ② 客户：复购与流失 ──
        try:
            import customers as cu
            dbp = DATA_DIR / "customers.sqlite"
            if dbp.exists():
                c = cu.CustomerLibrary(dbp) if hasattr(cu, "CustomerLibrary") else None
                if c is not None:
                    try:
                        layers = c.layers() if hasattr(c, "layers") else {}
                        context["customer_layers"] = layers
                        if layers.get("churn"):
                            context["evidence"].append(
                                f"沉睡客 {len(layers['churn'])} 人"
                                f"（近 60 天无互动无下单）")
                    except Exception:
                        pass
        except Exception as e:
            context["warnings"].append(f"客户库读取失败：{e}")

        # ── ③ 选品依据 ──
        try:
            import cycle as cy
            if hasattr(cy, "selection_advice"):
                advice = cy.selection_advice()
                if advice:
                    context["selection_advice"] = advice
        except Exception as e:
            context["warnings"].append(f"选品依据读取失败：{e}")

        if not context["evidence"]:
            context["warnings"].append(
                "本地经营库还没有历史数据 → 本次出稿无历史依据，"
                "只按商家当前输入写（第一次用是正常的）")

        return CapabilityResult(ok=True,
                                outputs={"sales_context": context},
                                notes=[{"evidence": len(context["evidence"]),
                                        "warnings": len(context["warnings"])}])


class EvidenceLookup(Capability):
    """
    可验证证据查找（产地/分级/检测）。

    ⛔ **只找能写进海报的可验证锚点**：
    - 产地要具体到市/县（「山东烟台栖霞」不是「正宗」）
    - 检测报告要带编号（「SGS 抽检 2026-11 · 报告号 xxx」不是「质检合格」）
    - 冷链要有具体条件（「0–4℃ 全程冷链」不是「一个冰袋图标」）

    ⚠️ **本能力不联网**：联网检索在当前版本是人工/外部行为。
       这里提供的是**证据槽位**与**填写校验**，保证商家填的是可验证的。
    """

    id = "insight.evidence"
    name = "信任证据槽位"
    category = "洞察"
    desc = "收集可验证的信任锚点（产地/分级/检测/售后），并校验是否「有据可查」"
    inputs = ["facts"]
    outputs = ["evidence", "trust_anchors"]
    status = "ready"

    # ⛔ 空洞表述（不可验证）—— 必须替换
    VAGUE = {
        "正宗": "产地要具体到市/县，如「山东烟台栖霞」",
        "原产地直供": "写具体产地，别写「原产地直供」",
        "优质": "补客观标准，如「肥瘦比 2:8」",
        "精品": "补分级标准，无标准即虚假宣传风险",
        "特级": "补分级标准，无标准即虚假宣传风险",
        "质检合格": "写报告编号与机构，如「SGS 抽检 2026-11 · 报告号 xxx」",
        "绿色食品": "写认证编号，无编号即虚假宣传风险",
        "当日达": "写截止与到达时间，如「今日 18:00 前下单 · 明日 12:00 前送达」",
        "冷链": "写具体温区与时效，如「0–4℃ 全程冷链」",
    }

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        raw = inputs.get("facts")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                raw = {}
        raw = raw or {}

        trust = raw.get("trust") or []
        if isinstance(trust, str):
            trust = [t for t in trust.replace("，", ",").split(",") if t.strip()]
        trust = [str(t).strip() for t in trust if str(t).strip()]

        issues = []
        anchors = []
        for t in trust:
            hit = None
            for vague, why in self.VAGUE.items():
                if vague in t:
                    hit = (vague, why)
                    break
            if hit:
                issues.append(f"「{t}」→ {hit[1]}")
            else:
                anchors.append(t)

        # ⛔ 至少要有 1 个可验证锚点（产地/报告号/批次号/地址）
        has_anchor = bool(raw.get("origin")) or any(
            a for a in anchors
            if any(k in a for k in ("报告号", "编号", "批次", "直发", "现摘",
                                    "现杀", "当季", "冷链")))
        if not has_anchor:
            issues.append(
                "信任条里没有任何**可验证锚点**"
                "（产地具体名 / 报告编号 / 批次号 / 取货地址）"
                " → 全是形容词 = 虚假宣传风险")

        return CapabilityResult(
            ok=True,
            outputs={"evidence": trust,
                     "trust_anchors": anchors,
                     "evidence_issues": issues},
            notes=[{"anchors": len(anchors), "issues": len(issues)}])


CAPABILITIES = [SalesInsight(), EvidenceLookup()]


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))
    from capability import RunContext
    r = EvidenceLookup().run(RunContext(), {
        "facts": {"trust": ["正宗产地", "质检合格", "山东烟台栖霞直发"]}})
    print("可验证锚点:", r.outputs["trust_anchors"])
    print("问题:")
    for i in r.outputs["evidence_issues"]:
        print("  ·", i)
