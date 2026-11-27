# -*- coding: utf-8 -*-
"""
能力包 · 合规预检
==================

把闸门的机器判定结果，翻译成**商家能看懂、能照着改**的话。

⛔⛔⛔ **为什么闸门和预检要分成两层**
------------------------------------------------------------------------
- 闸门（gates.py）= **判定**：确定性、可单测、机器说了算
- 预检（本文件）  = **翻译**：把"命中 ad_law_9"变成"第 3 行『国家级认证』违反《广告法》第九条，改成『产地直采认证』"

⛔ **为什么预检要独立成一个能力**（而不是塞进闸门）：
1. 闸门是**平台级**的，所有智能体共用 → 改闸门 = 影响所有智能体
2. 预检是**产物级**的，可以按智能体定制（生鲜要提醒"图货不符"，餐饮要提醒"功效宣称"）
3. 闸门返回的是**结构化命中**；预检负责**呈现 + 给出改法**

本能力还会做**闸门之外的补充检查**：
- 数字溯源：文案里出现的数字是否都在事实表里（防止编价格）
- 图货一致：海报用的照片是否与商品名匹配（防"牛肋条的图配纯肉扇子骨的价格"）
- 频控提示：本周生成次数
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


# ═════════════════════════════════════════════════════════════════════
#  数字溯源
# ═════════════════════════════════════════════════════════════════════
_TRIVIAL_NUMBERS = {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "0",
                     "20", "30", "40", "50", "60", "80", "90", "100", "24",
                     "12", "15", "20", "30", "60", "120", "180", "365"}


def check_number_trace(text: str, facts: dict) -> list[str]:
    """
    ⛔ **数字溯源**：文案里的数字必须能在事实表里找到。

    为什么重要（ADR-025 商品主数据唯一事实来源）：
    「原价129 现价89」→ 便宜了40（推导值）→ 事实表里没有 40
    → 闸门会判"数字未在商品事实表中" → 打回 → 而且重试也修不好

    ⚠️ 只提示不拦截 —— 因为日期、序号、数量词是正常的。
    """
    if not text:
        return []
    known = set()
    for v in (facts or {}).values():
        if isinstance(v, (int, float)):
            known.add(str(v))
        elif isinstance(v, str):
            known |= set(re.findall(r"\d+(?:\.\d+)?", v))
        elif isinstance(v, list):
            for it in v:
                if isinstance(it, (int, float)):
                    known.add(str(it))
                elif isinstance(it, str):
                    known |= set(re.findall(r"\d+(?:\.\d+)?", it))
    if not known:
        return []
    used = set(re.findall(r"\d+(?:\.\d+)?", text))
    unknown = sorted(u for u in used
                     if u not in known and u not in _TRIVIAL_NUMBERS
                     and not re.match(r"^(19|20)\d{2}$", u))
    if not unknown:
        return []
    return [f"文案里出现事实表中没有的数字：{', '.join(unknown[:8])}"
            f" → 请确认是不是编的（价格/规格必须与商品事实一致）"]


# ═════════════════════════════════════════════════════════════════════
#  报告生成
# ═════════════════════════════════════════════════════════════════════
def _level(sev: str) -> str:
    return {"block": "🔴 必须改", "warn": "🟡 建议改"}.get(sev, "ℹ️ 提示")


def build_report(gate_result: dict, extra_checks: list[str],
                 facts: dict, outputs: dict) -> dict:
    hits = (gate_result or {}).get("hits") or []
    blocks = [h for h in hits if h.get("severity") == "block"]
    warns = [h for h in hits if h.get("severity") == "warn"]

    lines = []
    if blocks:
        lines.append(f"🔴 有 {len(blocks)} 处违规，必须改完才能发：\n")
        for i, h in enumerate(blocks, 1):
            where = f"（{h.get('position')}）" if h.get("position") else ""
            lines.append(f"  {i}. {_level(h['severity'])} {where}")
            lines.append(f"     命中：{h.get('text')}")
            lines.append(f"     依据：{h.get('law')}")
            lines.append(f"     原因：{h.get('reason')}")
            if h.get("suggestion"):
                lines.append(f"     改法：{h.get('suggestion')}")
            lines.append("")
    if warns:
        lines.append(f"🟡 {len(warns)} 处建议留意：\n")
        for i, h in enumerate(warns, 1):
            where = f"（{h.get('position')}）" if h.get("position") else ""
            lines.append(f"  {i}. {where}{h.get('text')}")
            lines.append(f"     {h.get('reason')}")
            if h.get("suggestion"):
                lines.append(f"     改法：{h.get('suggestion')}")
            lines.append("")
    if extra_checks:
        lines.append("ℹ️ 另外提醒：\n")
        for c in extra_checks:
            lines.append(f"  · {c}")
        lines.append("")

    if not blocks and not warns and not extra_checks:
        lines.append("✅ 未发现合规问题，可以发。\n")
        lines.append("（提醒：本工具只做机器可判的规则检查，不替代你的判断。"
                     "涉及赔付/食安/资质的内容请自行确认。）")

    return {
        "passed": not blocks,
        "block_count": len(blocks),
        "warn_count": len(warns),
        "text": "\n".join(lines),
        "hits": hits,
        "extra_checks": extra_checks,
        "checked_gates": (gate_result or {}).get("checked") or [],
        "disclaimer": ("本报告基于《广告法》《明码标价和禁止价格欺诈规定》"
                       "《微信外部链接内容管理规范》《微信个人账号使用规范》"
                       "《人工智能生成合成内容标识办法》的**机器可判规则**，"
                       "不替代商家的最终判断。"),
    }


# ═════════════════════════════════════════════════════════════════════
#  能力
# ═════════════════════════════════════════════════════════════════════
class Preflight(Capability):
    id = "compliance.preflight"
    name = "合规预检报告"
    category = "合规"
    desc = ("把闸门判定翻译成商家能看懂的话，并补充数字溯源、"
            "图货一致、频控三类检查")
    inputs = ["copy_variants", "poster_text", "facts", "poster"]
    outputs = ["compliance_report"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        raw_facts = inputs.get("facts")
        if isinstance(raw_facts, str):
            try:
                raw_facts = json.loads(raw_facts)
            except Exception:
                raw_facts = {}
        raw_facts = raw_facts or {}

        # ── 收集要检查的文本 ──
        texts: dict[str, str] = {}
        variants = inputs.get("copy_variants")
        if isinstance(variants, list):
            parts = []
            for v in variants:
                if isinstance(v, dict):
                    parts.append(str(v.get("text") or ""))
                elif isinstance(v, str):
                    parts.append(v)
            if parts:
                texts["copy"] = "\n".join(parts)
        elif isinstance(variants, str):
            texts["copy"] = variants
        pt = inputs.get("poster_text")
        if isinstance(pt, str) and pt.strip():
            texts["poster"] = pt

        # ── 跑闸门 ──
        from gates import GateRegistry
        gctx = {
            "sent_this_week": ctx.inputs.get("sent_this_week", 0) or 0,
            "weekly_limit": ctx.inputs.get("weekly_limit", 3) or 3,
        }
        poster = inputs.get("poster")
        if isinstance(poster, dict):
            gctx["has_ai_image"] = bool(poster.get("has_ai_image"))

        gates = getattr(ctx, "_gates", None)
        if gates is None:
            gates = GateRegistry()
        gr = gates.run(texts, None, ctx=gctx)

        # ── 补充检查 ──
        extra: list[str] = []
        # ① 数字溯源
        num_hits = check_number_trace(texts.get("copy", ""), raw_facts)
        extra += num_hits
        # ② 图货一致
        if isinstance(poster, dict):
            photo = poster.get("photo") or ""
            product = poster.get("product") or ""
            if photo and product:
                stem = Path(photo).stem
                # 去掉后缀哈希再比
                base = re.sub(r"[0-9a-f]{6,}$", "", stem).strip()
                if base and product not in base and base not in product:
                    extra.append(
                        f"⚠️ 照片文件名「{stem}」与商品「{product}」对不上"
                        f" → 请人工确认这张图确实是「{product}」，"
                        f"否则就是**图货不符**（虚假宣传）")
            # ③ AI 图标识
            if poster.get("has_ai_image") and not poster.get("ai_label"):
                extra.append(
                    "⚠️ 海报用了 AI 生成背景但未加「AI 示意图」角标"
                    "（《人工智能生成合成内容标识办法》第四条）")
        # ④ 频控
        sent = gctx.get("sent_this_week", 0)
        limit = gctx.get("weekly_limit", 3)
        if sent >= limit:
            extra.append(
                f"ℹ️ 本周已生成 {sent} 次（建议上限 {limit} 次）。"
                f"微信禁止「批量或高频次发送的机器生成内容」，"
                f"建议改成互动/服务类内容")

        report = build_report(gr.to_dict(), extra, raw_facts, inputs)
        return CapabilityResult(
            ok=True,
            outputs={"compliance_report": report},
            notes=[{"blocks": report["block_count"],
                    "warns": report["warn_count"]}])


CAPABILITIES = [Preflight()]


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))
    from gates import GateRegistry

    g = GateRegistry()
    gr = g.run({"copy": "全场最低价，比超市便宜一半，全天开团"}, None)
    rep = build_report(gr.to_dict(),
                        check_number_trace("卖 19.9 元", {"price": "19.9"}),
                        {"price": "19.9"}, {})
    print(rep["text"])
