# -*- coding: utf-8 -*-
"""
文案引擎 v2 —— 从第一性原理重新设计的私域社群文案生成。

⛔⛔⛔ **第一性原理：一条团购消息要完成什么？**（2026-11-23 重构）
--------------------------------------------------------------------------
社群消息和"广告"是两回事。群里的人：
  · 是在**刷手机**，不是来看广告的 → 前 2 秒决定生死
  · 是**熟人和熟人的群**，不是公域流量 → 不需要教育，需要**被提醒**
  · 是**要被记住的** → 明天群里再发一次，她得知道"还是那个芒果姐"

所以一条消息要完成 5 件事（按人的心理顺序，不是按信息种类）：

  ① **3 秒内让她知道"这是给我的"** → 钩子
     不是"今日开团"，是"上次买过扇子骨的姐，这轮还给你留了"
     → 大厂的做法：群专享/你的专属/老客价/你上次买的
     → **本轮没有老客数据时降级用**：品牌+人称+利益点

  ② **让她知道"值不值"** → 价值锚点
     关键不是"7.49 元"，是"**平时买不到/别人买不到**"
     → 大厂的做法：原价锚点、产地直采、限量、群专享
     → ⛔ 绝不用虚假锚点（编造原价 = 违法）

  ③ **让她知道"怎么买"** → 决策路径
     这是社区团购**最常被搞砸的一步**
     → 商品多时必须给"抄作业"路径：默认组合 + 单品可选
     → 不是让人从 9 个商品里选，是让人在 2 个选项里选

  ④ **让她知道"什么时候必须决定"** → 稀缺性/截止
     ⛔ 但**不能编造稀缺**（虚假库存 = 违法）
     → 真实稀缺：截单时间、真实限购、当日现杀、真实限量

  ⑤ **让她"下次还来"** → 复购钩子
     最容易被忽略，但复购才是生意的命脉
     → 预告下一轮、给"下次开团我第一个告诉你"的特权感
     → 埋"记住我"的锚点（下轮叫你）

⛔ **现有 optimize_copy 的问题（第一性原理对照）**
  · 钩子只有"今日超值开团" → 没有"这是给我的"
  · 没有价值锚点（原价对比、产地、为什么便宜）
  · 报数格式把 9 个商品平铺 → **让人从 9 个里选 = 决策瘫痪**
  · 没有稀缺性表达
  · 完全没提复购
  · 分隔线"——————————"是装饰，不承载信息

Author: groupon module
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from parser import GrouponPost, Product


# ═════════════════════════════════════════════════════════════════════
# 文案骨架配置
# ═════════════════════════════════════════════════════════════════════
@dataclass
class CopyContext:
    """
    文案生成的上下文。

    ⛔ **每个字段都可缺省，缺了就降级，不瞎编**
    """
    brand: str = ""
    owner: str = ""              # 群主/老板娘称呼
    # 老客洞察（来自 customers 模块）
    repeat_buyers: int = 0        # 上轮买过的人数
    reserved_for_repeats: bool = False   # ⛔ 是否**真的**给老客留了货
    top_favorites: list[str] = field(default_factory=list)   # 上轮买得最多的
    # 信任素材（来自商品主数据，ADR-025 的事实卡）
    origin: dict[str, str] = field(default_factory=dict)     # 商品 → 产地
    standard: dict[str, str] = field(default_factory=dict)   # 商品 → 分级标准
    storage: dict[str, str] = field(default_factory=dict)    # 商品 → 储存方式
    trust_text: str = ""       # ⛔ 信任条（客观可核验的承诺，如"坏了包赔"）
    # 运营信息
    after_sales: str = ""        # 售后口径
    pickup_place: str = ""       # 取货地点
    next_round_hint: str = ""    # 下轮预告
    # 历史锚点（新一轮要回应上一轮）
    last_round_date: str = ""    # 上轮开团日期
    last_round_picks: list[str] = field(default_factory=list)  # 上轮卖得动的品
    # 合规
    allow_anchor_price: bool = False   # 是否允许显示原价（有据才允许）


@dataclass
class CopyBlock:
    """文案的一个区块。"""
    kind: str        # hook / value / items / cta / trust / deadline / retention
    text: str
    meta: dict = field(default_factory=dict)


# ═════════════════════════════════════════════════════════════════════
# ① 钩子 —— 3 秒内让她知道"这是给我的"
# ═════════════════════════════════════════════════════════════════════
def build_hook(post: GrouponPost, ctx: CopyContext) -> str:
    """
    生成钩子。

    ⛔ **钩子的第一性原理是"相关性"，不是"热情"**
    → "今日超值开团"是**给所有人看的广播**，刷到就划走
    → "上轮买过扇子骨的姐，这轮还有"是**给你的**，她会停下来

    降级链（从强到弱）：
      1. 有老客数据 → 点名上轮买过的品
      2. 有品牌+称呼 → 品牌 + 利益点
      3. 都没有 → 品牌 + 今日开团（最低限度）
    """
    brand = ctx.brand or post.brand or ""
    fav = ctx.top_favorites[:1]

    # 1. 老客专属（最强）
    # ⛔⛔⛔ **不能承诺没兑现的事**（2026-11-23 第一性原理）
    #    原来："上轮买过的老客价，我直接给你留了"
    #    → 如果她实际上没留 → 群友来了没货 → **信任一次性归零**
    #    → 这比不写钩子糟糕得多
    #    ✅ 只有真的留货了才这么写（ctx.reserved_for_repeats=True）
    if fav and ctx.repeat_buyers > 0:
        head = f"{brand}｜{fav[0]} 今天还有货"
        if ctx.reserved_for_repeats:
            tail = "上轮买过的，我给你留了"
        else:
            tail = "上轮买过这类的，这轮还有"
        return f"{head}\n{tail}"

    # 2. 品牌 + 人称 + 利益
    if brand:
        return f"{brand}｜今天这批是群里专享"

    return "今天这批是群里专享"


# ═════════════════════════════════════════════════════════════════════
# ② 价值锚点 —— 让她知道"值不值"
# ═════════════════════════════════════════════════════════════════════
def build_value_block(post: GrouponPost, ctx: CopyContext) -> str:
    """
    生成价值锚点。

    ⛔⛔⛔ **锚点必须是真的**（这是法律红线，也是信任红线）
    虚假原价 = 违反广告法 + 一旦被群友截图发小红书 = 事故

    ✅ 可以用的真实锚点：
      · 产地直采（要真有产地信息）
      · 分级标准（肥瘦比、等级）
      · 当日现杀 / 当天到货（要真的是）
      · 群内专享（本身就是一种稀缺）
      · 真实限量（真实限购）

    ⛔ 不可用：虚构原价、虚构"全网最低"、虚构销量
    """
    L: list[str] = []
    # 产地（只写有的）—— ⛔ 不含 trust_text（那是"承诺"，属于信任区）
    origins = []
    for p in post.products:
        o = ctx.origin.get(p.name)
        if o and o not in origins:
            origins.append(o)
    if origins:
        L.append(f"📍{'、'.join(origins[:2])} 直发")

    # 分级标准
    stds = []
    for p in post.products:
        s = ctx.standard.get(p.name)
        if s and s not in stds:
            stds.append(s)
    if stds:
        L.append(f"📋{'、'.join(stds[:2])}")

    # 当日属性
    for p in post.products:
        if "现杀" in p.name or "现下" in p.name:
            L.append("🐔当日现杀，不是冻货")
            break

    if not L:
        L.append("💰群内专享价，群里才有这个价")

    return "\n".join(L)


# ⛔⛔⛔ **禁止的比较广告用语**（2026-11-23 第一性原则）
# 「比超市便宜」「比菜场便宜」= **比较广告**
#   → 《广告法》第十三条：广告不得贬低其他经营者
#   → 而且"超市多少钱"这个基准经常不成立（超市也不一定这个价）
#   → 一旦被截图举报，比"没有价格锚点"糟糕得多
# ✅ 替代说法：只讲「谁的价格」（群内专享）、不讲「比谁便宜」
FORBIDDEN_COMPARE = (
    "比超市便宜", "比菜场便宜", "比菜市场便宜", "比网上便宜",
    "比双十一便宜", "比某宝便宜", "全网最低", "比谁都便宜",
    "比别家便宜", "最便宜",
)


# ═════════════════════════════════════════════════════════════════════
# ③ 决策路径 —— 让她知道"怎么买"
# ═════════════════════════════════════════════════════════════════════
def build_items_block(post: GrouponPost, ctx: CopyContext) -> str:
    """
    生成商品区块 + 报数路径。

    ⛔⛔⛔ **社区团购最常被搞砸的一步：让人做太多决策**
    实测：海报 9 个商品 + 文字平铺 9 个报数格式
      → 群友看到 9 个选项 → **选择瘫痪** → 干脆不报
      → 最后只有 2 个商品有单，另外 7 个零销

    ✅ 头部玩家的做法：**给默认答案**
      · 1 个"推荐组合"（照抄就能下单）
      · 其余商品给"加购"选项
      · 分档：**今天买什么 / 还想加什么**

    ⛔ 但商品少（≤3）时不该硬套模板 → 平铺更好
    """
    L: list[str] = []
    products = post.products
    if not products:
        return ""

    if len(products) <= 3:
        # 少而精：平铺，每个都写清怎么报
        for i, p in enumerate(products, 1):
            L.append("")
            L.append(f"{i}️⃣【{p.name}】")
            if p.moq:
                L.append(f"⚠️{p.moq}")
            price = f"{p.price:g}" if p.price is not None else "价格待定"
            unit = p.unit if p.unit else ""
            L.append(f"💰{price} {unit}".rstrip())
            if p.desc:
                L.append(p.desc)
            if p.recipe:
                L.append(f"👉{p.recipe}")
        return "\n".join(L)

    # 多商品：**分档 + 给默认组合**
    # 默认组合 = 上轮卖得动的（真实数据），没有就用前两个
    favs = ctx.last_round_picks[:2]
    if not favs:
        favs = [p.name for p in products[:2]]
    main = [p for p in products if p.name in favs]
    others = [p for p in products if p.name not in favs]

    L.append("")
    L.append("【今天买这些】照抄就行 👇")
    for p in main:
        price = f"{p.price:g}" if p.price is not None else "价格待定"
        unit = p.unit if p.unit else ""
        L.append(f"· {p.name}　{price} {unit}".rstrip())
        if p.desc:
            L.append(f"　{p.desc}")

    if others:
        L.append("")
        L.append("【还想加这些】（在后面报就行）")
        for p in others:
            price = f"{p.price:g}" if p.price is not None else "价格待定"
            unit = p.unit if p.unit else ""
            L.append(f"· {p.name}　{price} {unit}".rstrip())

    return "\n".join(L)


# ═════════════════════════════════════════════════════════════════════
# ④ 报数格式 —— 决策路径的落地
# ═════════════════════════════════════════════════════════════════════
def build_order_format(post: GrouponPost, ctx: CopyContext) -> str:
    """
    生成报数格式。

    ⛔⛔⛔ **报数格式必须给"能直接抄的模板"，不能只列商品名**
    原来的写法：「✅报数预定格式：三黄鸡 1 只 / 扇子骨 2 片」
      → 群友还要自己算「要 2 片扇子骨该写几」→ 报错数 → 漏单
    ✅ 正确写法：给**带数量的完整示例**
       「直接照抄这条改数字：鸡 1 只 / 扇子骨 2 片」
       「例：鸡 1 只 + 扇子骨 2 片」

    ⛔ 也要处理"起订量" —— 两片起订的，报 1 片是不行的
    """
    if not post.products:
        return ""
    parts = []
    for p in post.products:
        u = p.moq_unit or "份"
        n = 1
        if p.moq_qty and p.moq_qty > 1:
            n = int(p.moq_qty)
        parts.append(f"{p.name} {n}{u}")
    if not parts:
        return ""

    # ⛔⛔⛔ **必须区分「组合」和「单选」**（2026-11-23 实测踩到）
    #    原文的报数格式是"三黄鸡 1 只 / 扇子骨 2 片"
    #    → 这里的 "/" 表示**各报各的**（要鸡报鸡，要骨头报骨头）
    #    → 但如果拼成"纯肉扇子骨 2片 + 现杀三黄鸡 1只" → 读起来像**两个都要**
    #    → 群友会以为要买齐 → 或者干脆只报一个 → **我们备货就错了**
    #    ✅ 正确写法：用「或」明确二选一，再给一个组合示例
    L = []
    if len(parts) >= 2:
        L.append("✅ 报数（**照着抄，把数字改成你要的**）：")
        L.append(f"　　{parts[0]}　或　{parts[1]}")
        if len(parts) > 2:
            L.append(f"　　（{parts[2]} 等，要加就接在后面）")
        L.append(f"　　例：{parts[0]} + {parts[1]}")
    else:
        L.append("✅ 报数（**照着抄，把数字改成你要的**）：")
        L.append(f"　　{parts[0]}")
    # 起订提醒
    moqs = [f"{p.name}至少{p.moq_qty:g}{p.moq_unit}"
            for p in post.products
            if p.moq_qty and p.moq_qty > 1]
    if moqs:
        L.append(f"⚠️ {'；'.join(moqs)}")
    return "\n".join(L)


# ═════════════════════════════════════════════════════════════════════
# ⑤ 截止 + 稀缺（真实）
# ═════════════════════════════════════════════════════════════════════
def build_deadline_block(post: GrouponPost, ctx: CopyContext) -> str:
    """
    生成截止/取货区块。

    ⛔⛔⛔ **截单时间是第一重要信息，取货时间是第二重要**（2026-11-23 调研原文）
    《疫情时代，魔都最强团长上手指南》原文：
      "群发开团消息时，务必在显著位置提示大家截单时间，
       这一单买的是什么，这对用户来说是第一重要的信息
       （第二重要是什么时间怎么取货）。"
    → 所以这两项必须**各自独立成行、位置显著**

    ⛔⛔⛔ **而且必须在正文文字里出现，不能只存在于海报图里**（调研修正）
    天空岛原文："推送首条文案时先发图片再发文字，
      呈现在用户面前的是缩略文字，文字要直接说明社群主题。"
    → 群友**可能根本不点开海报**（只看到缩略图）
    → 只在图里的信息 = 对一部分人等于不存在
    → ✅ 所以文案里必须复述：截单时间、取货时间、怎么报数

    ⛔ **稀缺性必须是真的**
    → 真实稀缺：截单时间（客观）、真实限购、当日现杀
    → 虚假稀缺（"仅剩10份"编出来）= 违法 + 一旦被识破，信任归零
    """
    L = []
    if post.deadline_raw:
        # ⛔⛔⛔ **不能重复加"今晚"**（2026-11-23 实测踩到）
        #    原文已经是"今晚 9 点" → 再加"今晚" → "今晚 今晚 9 点 截单"
        #    → 看起来像机器写的 → 群里发出去很尴尬
        dl = post.deadline_raw
        if not re.search(r"(今晚|今早|明天|明晚|点|分|:[0-9])", dl):
            dl = f"今天 {dl}"
        L.append(f"⏰ {dl} 截单，晚了就等下一轮")
    if post.pickup_raw:
        place = f"，{ctx.pickup_place}" if ctx.pickup_place else ""
        L.append(f"📍 {post.pickup_raw} 取货{place}")
    # 真实限购
    limits = []
    for p in post.products:
        if p.limit and re.search(r"(限购|限量|每人)\s*\d", p.limit):
            limits.append(f"{p.name} {p.limit}")
    if limits:
        L.append(f"📌 {'；'.join(limits[:3])}")
    return "\n".join(L)


# ═════════════════════════════════════════════════════════════════════
# ⑥ 信任 + 售后
# ═════════════════════════════════════════════════════════════════════
def build_trust_block(post: GrouponPost, ctx: CopyContext) -> str:
    """
    信任与售后区块。

    ⛔ **信任条必须是她真的能做到的承诺**
    "坏了包赔" 她做不到 → 说了不兑现 → 信任归零（比不说更糟）
    "内蒙古直发" 要真有产地 → 否则虚假宣传
    """
    L = []
    if ctx.trust_text:
        L.append(f"✓ {ctx.trust_text}")
    if ctx.after_sales:
        L.append(f"🛡️ {ctx.after_sales}")
    storages = []
    for p in post.products:
        s = ctx.storage.get(p.name)
        if s and s not in storages:
            storages.append(s)
    if storages:
        L.append(f"🧊 {'；'.join(storages[:2])}")
    return "\n".join(L)


# ═════════════════════════════════════════════════════════════════════
# ⑦ 复购钩子
# ═════════════════════════════════════════════════════════════════════
def build_retention_block(post: GrouponPost, ctx: CopyContext) -> str:
    """
    复购钩子。

    ⛔⛔⛔ **这是最容易被忽略、但决定生意生死的部分**
    社区团购群里 60-70% 的单来自老客
    → 每条开团消息都是**一次把老客拉回来的机会**
    → 而"下轮叫你"这句话的成本几乎为零，效果极大

    三种钩子（按强度）：
      1. 预告下轮有新品（最强，但需要真有新品）
      2. 上轮回顾（"上轮你买的 X 没了，这轮补上了"）
      3. 特权承诺（"下轮第一时间通知你"）
    """
    L = []
    if ctx.next_round_hint:
        L.append(f"📌 {ctx.next_round_hint}")
    elif ctx.last_round_picks:
        L.append(f"📌 上轮卖得最快的 {'、'.join(ctx.last_round_picks[:2])}，这轮还有")
    if ctx.repeat_buyers:
        L.append(f"🙏 老客的价我不会随便放，需要的我提前给你留")
    return "\n".join(L)


# ═════════════════════════════════════════════════════════════════════
# 组合
# ═════════════════════════════════════════════════════════════════════
def check_copy_completeness(text: str, post: GrouponPost | None = None) -> list[str]:
    """
    文案完整性检查（发出前最后一道）。

    ⛔⛔⛔ **关键交易信息必须在正文，不能只存在于海报图里**（2026-11-23 调研修正）
    天空岛原文："推送首条文案时先发图片再发文字，呈现在用户面前的是缩略文字"
    → 群友可能**根本不点开海报** → 只在图里的信息 = 对一部分人等于不存在
    → 必须检查：截单时间、取货时间、报数方法，三样都得在正文里

    ⛔ 调研原文还指出：截单时间是**第一重要**信息，取货时间是第二
    → 所以这两项缺一不可
    """
    out = []
    if "截单" not in text and "截止" not in text:
        out.append("正文里没有截单时间 —— 群友不点开海报就不知道什么时候下单")
    if post is not None and post.pickup_raw:
        # 取货：允许日期或"取货"字样
        if "取货" not in text and "自提" not in text:
            out.append("正文里没有取货时间/地点 —— 群友不点开海报就不知道什么时候来拿")
    if "报数" not in text and "扣1" not in text and "扣 1" not in text:
        out.append("正文里没有报数方法 —— 群友不知道怎么下单")
    return out


def check_compliance(text: str) -> list[str]:
    """
    文案合规自检（发出前的最后一道机械闸）。

    ⛔ **这些是硬红线，不是建议**
    违反的后果：虚假宣传 → 罚款 + 下架；被举报 → 群友截图发小红书 → 口碑受损
    """
    hits = []
    for w in FORBIDDEN_COMPARE:
        if w in text:
            hits.append(f"比较广告用语「{w}」")
    for w in ("最", "第一", "国家级", "顶级", "极致", "绝无仅有",
              "史无前例", "独家"):
        if w in text:
            hits.append(f"绝对化用语「{w}」")
    for w in ("精品", "优质", "特级", "极品"):
        if w in text:
            hits.append(f"无依据修饰词「{w}」（需有分级标准支撑）")
    return hits


def generate_copy(post: GrouponPost, ctx: CopyContext | None = None) -> str:
    """
    生成完整的私域社群文案。

    ⛔ **数字全部来自 post（结构化事实），一个都不许新算**
    → 措辞可以变，数字不能变（ADR-025）
    """
    ctx = ctx or CopyContext()
    parts: list[str] = []

    # ① 钩子
    parts.append(build_hook(post, ctx))
    parts.append("")

    # ② 价值锚点
    parts.append(build_value_block(post, ctx))
    parts.append("")

    # ③ 商品
    items = build_items_block(post, ctx)
    if items:
        parts.append(items.strip())
        parts.append("")

    # ④ 报数格式
    of = build_order_format(post, ctx)
    if of:
        parts.append(of)
        parts.append("")

    # ⑤ 截止
    dl = build_deadline_block(post, ctx)
    if dl:
        parts.append(dl)
        parts.append("")

    # ⑥ 信任
    tb = build_trust_block(post, ctx)
    if tb:
        parts.append(tb)
        parts.append("")

    # ⑦ 复购
    rb = build_retention_block(post, ctx)
    if rb:
        parts.append(rb)

    return "\n".join(parts).strip()


if __name__ == "__main__":
    import json, sys
    demo = """🌈佳佳鲜芒果姐今日超值开团✨
——————————
1️⃣💢【纯肉扇子骨】
⚠️两片起订
💰群内专享价：7.49 元/斤
肉量厚实，适合红烧、卤制、烤扇子骨

2️⃣💢【现杀三黄鸡】
⚠️整只起订，肉质细嫩，新鲜现杀
💰群内专享价：7.49元/斤
👉推荐做法：清炖鸡汤、红烧鸡块、白切鸡，肉嫩汤鲜，老少皆宜


✅报数预定格式：三黄鸡 1 只 / 扇子骨 2 片
⏰截单时间：今晚 9 点
📍取货时间：11 月 24日（周二）"""
    sys.path.insert(0, r"C:\Users\cbw\Desktop\智能工作台\backend\pipeline\groupon")
    from parser import parse_groupon_text
    p = parse_groupon_text(demo)
    ctx = CopyContext(
        brand="佳佳鲜", owner="芒果姐",
        repeat_buyers=12, top_favorites=["纯肉扇子骨"],
        origin={"纯肉扇子骨": "内蒙古"},
        after_sales="收到当天检查，有问题群里说，当天处理",
        pickup_place="自提点",
        next_round_hint="下轮有土鸡蛋",
        last_round_picks=["纯肉扇子骨", "现杀三黄鸡"],
    )
    print(generate_copy(p, ctx))
