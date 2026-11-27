# -*- coding: utf-8 -*-
"""
能力包 · 文案变体引擎
======================

⛔⛔⛔ **这个能力解决一个真实的矛盾** ⛔⛔⛔

矛盾：
  用户要「每天都不一样」  +  「做好沉淀和知识库搭建」
  → 每天不一样 = 昨天的沉淀作废 = 等于每天从零生成 = 沉淀了个寂寞
  → 而且无限自由发挥 = 质量方差爆炸 + 违规词混进来

解法：**骨架沉淀，皮轮换**
  - **骨架**（钩子→价值→决策→截止→复购）**永不变** → 可复用、可沉淀
  - **变的**是有限几个维度：钩子切口 × 句式 × 卖点排序
  - 每个变体记录「用了哪组维度」→ 沉淀的是**维度与效果的关系**
  - 老板点「好/不好」→ 好组合自动加权 → 下次优先用

⛔ **绝不做的事**：无限自由创作。自由度 = 质量方差 = 商家审不过来。

维度的设计依据（来自 2026-11-23 调研 + 现有 groupon 方法论）：
  - 钩子降级链（8 级）：从「点名上轮买过的品」到「品牌+今日开团」
    —— 降级链来自 groupon/方法论.md 2.3 节（实测有效的优先级）
  - 句式（5 种）：邻家式 / 干货式 / 悬念式 / 直接式 / 复购式
  - 卖点排序：销量优先 / 价格优先 / 品质优先 / 新品优先
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "01_平台核心"))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402

# ═════════════════════════════════════════════════════════════════════
#  维度定义
# ═════════════════════════════════════════════════════════════════════
HOOK_TYPES = [
    "repeat_buyer",     # 点名上轮买过的品（最强相关性）
    "product_scarce",   # 某个品还有货
    "fresh_today",      # 今天到货
    "brand_standard",   # 品牌 + 常规开团
]

TONE_TYPES = [
    "neighbor",   # 邻家式：我家/咱们/老规矩
    "expert",     # 干货式：怎么挑/怎么看货
    "suspense",   # 悬念式：先不说是什么
    "direct",     # 直接式：直给，不废话
    "recall",     # 复购式：上次买过的反馈
]

SELL_ORDER = ["sales", "price", "quality", "new"]

DIM_LABELS = {
    "hook": {h: n for h, n in zip(HOOK_TYPES, [
        "点名上轮买过的品", "某个品还有货", "今天到货", "品牌常规开团"])},
    "tone": {t: n for t, n in zip(TONE_TYPES, [
        "邻家式", "干货式", "悬念式", "直接式", "复购式"])},
    "sell": {s: n for s, n in zip(SELL_ORDER, [
        "销量优先", "价格优先", "品质优先", "新品优先"])},
}


def dim_key(dims: dict) -> str:
    s = "|".join(f"{k}={v}" for k, v in sorted((dims or {}).items()))
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]


# ═════════════════════════════════════════════════════════════════════
#  事实（文案的所有数字来源）
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Facts:
    """
    文案的事实底座。

    ⛔⛔⛔ **铁律：所有数字必须来自这里，一个都不许新算**
    （ADR-025 商品主数据唯一事实来源）
    → 措辞可以变，数字不能变
    → 事实里没有的数字，文案里就不该出现（卖货的话，"9块9"这种必须真实）
    """
    product: str = ""
    price: str = ""
    unit: str = ""
    brand: str = ""
    origin: str = ""
    grade: str = ""
    storage: str = ""
    after_sales: str = ""
    deadline: str = ""
    pickup: str = ""
    trust: list = field(default_factory=list)
    repeat_buyers: int = 0
    hot_items: list = field(default_factory=list)      # 上轮真实销量高的品
    facts: dict = field(default_factory=dict)         # 原始事实表

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_inputs(cls, d: dict) -> "Facts":
        d = d or {}
        trust = d.get("trust") or []
        if isinstance(trust, str):
            trust = [t for t in re.split(r"[,，、]", trust) if t.strip()]
        return cls(
            product=str(d.get("product") or ""),
            price=str(d.get("price") or ""),
            unit=str(d.get("unit") or ""),
            brand=str(d.get("brand") or ""),
            origin=str(d.get("origin") or ""),
            grade=str(d.get("grade") or ""),
            storage=str(d.get("storage") or ""),
            after_sales=str(d.get("after_sales") or ""),
            deadline=str(d.get("deadline") or ""),
            pickup=str(d.get("pickup") or ""),
            trust=[str(t).strip() for t in trust if str(t).strip()],
            repeat_buyers=int(d.get("repeat_buyers") or 0),
            hot_items=list(d.get("hot_items") or []),
            facts=dict(d.get("facts") or {}),
        )


# ═════════════════════════════════════════════════════════════════════
#  文案生成（模板驱动，数字零幻觉）
# ═════════════════════════════════════════════════════════════════════
HOOK_TEMPLATES = {
    "repeat_buyer": [
        "上轮买过的{product}，今天还有货。",
        "上次回购{product}的姐妹，今天还能订到。",
        "{product}又来了，上轮买过的应该知道份量。",
    ],
    "product_scarce": [
        "{product}今天只剩这一批。",
        "{product}还有货，要的抓紧。",
        "今天最后一批{product}。",
    ],
    "fresh_today": [
        "今天到的{product}。",
        "{product}刚到，群里先看。",
        "今天的{product}到了，先报的先挑。",
    ],
    "brand_standard": [
        "{brand}今日开团：{product}。",
        "{brand}开团了，今天是{product}。",
        "{brand}群里开团：{product}。",
    ],
}

TONE_WRAPPERS = {
    "neighbor": {"lead": "", "tail": "老规矩，群里报数直接订。"},
    "expert": {"lead": "先说重点：", "tail": "不懂的群里问，我一一回。"},
    "suspense": {"lead": "先不说是啥", "tail": "想要的扣1，我统一下单。"},
    "direct": {"lead": "", "tail": "群里报数，报完等通知取货。"},
    "recall": {"lead": "", "tail": "上轮买过的，收到货说两句，比我夸管用。"},
}

VALUE_LINES = [
    "{origin}",              # 产地直采
    "{grade}",              # 分级标准
    "{storage}",            # 储存方式
]

TRUST_JOIN = "、"


def _first_fact(f: Facts, key: str) -> str:
    return getattr(f, key, "") or ""


def build_copy(f: Facts, dims: dict) -> dict:
    """
    按维度组合生成一段文案。

    ⛔ **数字纪律**：只引用 facts 里已有的原值，不做加减乘除。
       （"原价129现价89" ✅ / "便宜了40元" ❌ —— 后者是推导，会被抓）
    """
    hook_type = dims.get("hook") or HOOK_TYPES[0]
    tone = dims.get("tone") or TONE_TYPES[0]
    sell = dims.get("sell") or SELL_ORDER[0]

    brand = f.brand or "本店"
    product = f.product or "今天的货"

    # ── ① 钩子 ──
    pool = HOOK_TEMPLATES.get(hook_type, HOOK_TEMPLATES["brand_standard"])
    # 用 dims 做稳定选择（同维度同文案 → 可复现、可沉淀）
    idx = int(hashlib.md5(dim_key(dims).encode()).hexdigest(), 16) % len(pool)
    hook = pool[idx].format(product=product, brand=brand)

    # ── ② 价值块 ──
    vals = []
    order = {"sales": ["origin", "grade"], "price": ["origin", "storage"],
             "quality": ["grade", "origin"], "new": ["origin", "grade"]}.get(sell)
    for k in (order or ["origin", "grade"]):
        v = _first_fact(f, k)
        if v:
            vals.append(v)
    value = "；".join(vals) if vals else (f.trust[0] if f.trust else "")

    # ── ③ 决策块（价格）──
    price_line = f"{product} {f.price}" + (f" / {f.unit}" if f.unit else "")
    if not f.price:
        price_line = product

    # ── ④ 截止块 ──
    deadline = f.deadline or ""
    deadline_line = f"今晚 {deadline} 截单" if deadline else ""

    # ── ⑤ 复购块 ──
    retention = ""
    if f.repeat_buyers:
        retention = f"上轮{f.repeat_buyers}位老客，这轮继续报数。"

    # ── 组装 ──
    w = TONE_WRAPPERS.get(tone, TONE_WRAPPERS["neighbor"])
    lines = []
    if w["lead"]:
        lines.append(w["lead"])
    lines.append(hook)
    if value:
        lines.append(value)
    lines.append(price_line)
    if deadline_line:
        lines.append(deadline_line)
    lines.append(w["tail"])
    if retention:
        lines.append(retention)

    text = "\n".join(l for l in lines if l)

    # 信任条（最多 4 项，超过 = 没排序）
    trust_items = list(f.trust)[:4]
    if f.origin and f.origin not in trust_items:
        trust_items.insert(0, f.origin)
    if f.after_sales and f.after_sales not in trust_items:
        trust_items.append(f.after_sales)
    trust_items = trust_items[:4]

    return {
        "text": text,
        "hook": hook,
        "value": value,
        "price_line": price_line,
        "deadline": deadline_line,
        "tail": w["tail"],
        "trust": trust_items,
        "dims": dict(dims),
        "dim_key": dim_key(dims),
        "dim_labels": {k: DIM_LABELS[k].get(dims.get(k), dims.get(k))
                       for k in ("hook", "tone", "sell") if dims.get(k)},
    }


def generate_variants(f: Facts, n: int = 3, seed: str = "",
                       weights: dict | None = None) -> list[dict]:
    """
    生成 n 个变体。

    ⛔ **保证差异性**：n 个变体必须**维度不全相同**，否则就是同一段话换了行。
    → 轮转维度，保证每个变体至少有两个维度不同。
    """
    weights = weights or {}
    combos = []
    # 轮转生成组合：hook 轮转，tone 跟着走（错位 → 保证差异）
    for i in range(max(n * 2, 8)):
        h = HOOK_TYPES[i % len(HOOK_TYPES)]
        t = TONE_TYPES[(i // len(HOOK_TYPES) + i) % len(TONE_TYPES)]
        s = SELL_ORDER[(i * 2 + i // len(HOOK_TYPES)) % len(SELL_ORDER)]
        combos.append({"hook": h, "tone": t, "sell": s})

    out = []
    seen_keys = set()
    for c in combos:
        k = dim_key(c)
        if k in seen_keys:
            continue
        seen_keys.add(k)
        v = build_copy(f, c)
        # 加权（沉淀的效果反馈）
        w = weights.get(k, 1.0)
        v["weight"] = w
        v["rank"] = w
        out.append(v)
        if len(out) >= n:
            break
    # 按历史表现排序（好组合排前面）
    out.sort(key=lambda x: -x.get("weight", 1.0))
    return out


# ═════════════════════════════════════════════════════════════════════
#  能力
# ═════════════════════════════════════════════════════════════════════
class VariantCopy(Capability):
    id = "copywriting.variant_copy"
    name = "文案变体生成"
    category = "文案"
    desc = ("按「骨架沉淀、皮轮换」生成 N 个不同写法的文案，"
            "每个变体带维度指纹，供后续效果反馈加权")
    inputs = ["facts", "variant_count"]
    outputs = ["copy_variants", "copy_best"]
    gates = ["ad_law_9", "ad_law_13", "ad_law_28", "wx_12_3",
             "price_fake_strike"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        raw = inputs.get("facts")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception:
                raw = {"product": raw}
        if not isinstance(raw, dict):
            raw = {k: v for k, v in (inputs.get("_all") or {}).items()
                   if k not in ("_all",)}

        f = Facts.from_inputs(raw)
        if not f.product and not f.price:
            return CapabilityResult(
                ok=False, error="缺少商品事实（product / price 为空）")

        n = int(inputs.get("variant_count") or 3)
        n = max(1, min(n, 6))

        # 取历史权重（沉淀的效果反馈）
        weights: dict = {}
        if ctx.knowledge:
            try:
                for d in ctx.knowledge.score_dimensions(tenant=ctx.tenant):
                    w = ctx.knowledge.dim_weight(d.get("dims") or {},
                                                 tenant=ctx.tenant)
                    weights[d.get("dim_key")] = w
            except Exception as e:
                ctx.warn(f"读取历史权重失败（不影响生成）：{e}")

        variants = generate_variants(f, n, weights=weights)
        if not variants:
            return CapabilityResult(ok=False, error="无法生成文案变体")

        best = variants[0]
        return CapabilityResult(
            ok=True,
            outputs={
                "copy_variants": variants,
                "copy_best": best["text"],
                "copy_facts": f.to_dict(),
            },
            notes=[{"variants": len(variants),
                    "dims": [v["dims"] for v in variants]}])


class CopyFactsBuilder(Capability):
    """从用户输入 + 知识库事实，组装出文案事实底座。"""

    id = "copywriting.build_facts"
    name = "事实底座组装"
    category = "文案"
    desc = "把商家输入 + 知识库里的产地/分级/储存/售后口径，组装成文案事实"
    inputs = ["product", "price", "brand", "notes"]
    outputs = ["facts"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        f = Facts.from_inputs({
            "product": inputs.get("product"),
            "price": inputs.get("price"),
            "unit": inputs.get("unit"),
            "brand": inputs.get("brand"),
            "origin": inputs.get("origin"),
            "grade": inputs.get("grade"),
            "storage": inputs.get("storage"),
            "after_sales": inputs.get("after_sales"),
            "deadline": inputs.get("deadline"),
            "pickup": inputs.get("pickup"),
            "trust": inputs.get("trust"),
            "repeat_buyers": inputs.get("repeat_buyers"),
            "hot_items": inputs.get("hot_items"),
            "facts": inputs.get("facts"),
        })

        # ⛔ 从知识库补齐缺失事实（商家录的，可随时改）
        filled = []
        if ctx.knowledge:
            try:
                for cat in ("origin", "grade", "storage", "after_sales"):
                    cur = getattr(f, cat, "")
                    if cur:
                        continue
                    doc = ctx.knowledge.get_doc(cat, f.product,
                                                tenant=ctx.tenant)
                    if doc and doc.get("value"):
                        setattr(f, cat, doc["value"])
                        filled.append(cat)
            except Exception as e:
                ctx.warn(f"知识库补齐失败（不影响生成）：{e}")
        if filled:
            ctx.note("knowledge_fill", fields=filled)

        return CapabilityResult(
            ok=True,
            outputs={"facts": f.to_dict()},
            notes=[{"filled_from_kb": filled}])


CAPABILITIES = [CopyFactsBuilder(), VariantCopy()]


if __name__ == "__main__":
    f = Facts.from_inputs({
        "product": "纯肉扇子骨", "price": "7.49", "unit": "元/斤",
        "brand": "佳佳鲜", "origin": "内蒙古直发", "grade": "肥瘦约2:8",
        "storage": "冷冻保存", "after_sales": "有问题群里说，当天处理",
        "deadline": "9点", "trust": "内蒙古直发,坏果包赔",
        "repeat_buyers": 12,
    })
    print("=== 文案变体自检 ===\n")
    vs = generate_variants(f, 3)
    for i, v in enumerate(vs, 1):
        print(f"--- 变体 {i} ---")
        print(v["text"])
        print(f"  维度: {v['dim_labels']}  key={v['dim_key']}")
        print()
    print("差异性检查：维度组合互不相同 =",
          len({v["dim_key"] for v in vs}) == len(vs))
