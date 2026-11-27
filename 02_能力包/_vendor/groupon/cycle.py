# -*- coding: utf-8 -*-
"""
经营循环编排 —— 一轮团购的完整生命周期。

⛔ **这是"一整套服务"的骨架**（2026-11-23 第一性原理重构）
--------------------------------------------------------------------------
经营一个团购群，一次循环是 7 步：

  ① 选品   —— 卖什么？（依据：历史销量、品类偏好、零销淘汰）
  ② 出稿   —— 怎么说？（依据：校验器 + 补齐缺失项）
  ③ 收单   —— 谁要买？（依据：群消息采集 + 报数解析）
  ④ 备货   —— 要备多少？（依据：报数汇总 + 待确认下限）
  ⑤ 交付   —— 怎么通知？（依据：取货时间 + 通知模板）
  ⑥ 售后   —— 出问题怎么办？（依据：售后口径 + 待处理清单）
  ⑦ 复购   —— 下次还来吗？（依据：客户分层 + 召回清单）

原来我只做了 ②③④（文案工具），**漏掉了 ①⑤⑥⑦ —— 而 ①⑦ 才是生意本身**。

本模块把 7 步串成可执行的一条链，每步的产出喂给下一步。

Author: groupon module
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, date, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

from checker import GrouponChecker, format_issues
from copy_engine import CopyContext, generate_copy
from message_plan import (build_message_sequence, render_schedule,
                          build_nudge, build_pickup_notice, build_closing)
from customers import (CustomerBase, churn_report, category_preference,
                       top_products)
from ledger import (BusinessLedger, RoundLedger, compare_rounds,
                    diagnose_round, round_report, business_digest)
from orders import OrderLedger, export_markdown, parse_order_message
from parser import parse_groupon_text, Product

DATA = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon")
DATA.mkdir(parents=True, exist_ok=True)

# ⛔ **重量换算表**（元/斤 → 元/只 的桥梁）
#    文件里是 {"商品名": 每单位多少斤}，由老板娘确认后维护
#    工具**不猜**这个值 —— 猜错了金额全错，经营决策全错
WEIGHT_FILE = DATA / "weight_conversions.json"


def load_weight_conversions() -> dict[str, float]:
    if not WEIGHT_FILE.exists():
        return {}
    try:
        raw = json.loads(WEIGHT_FILE.read_text(encoding="utf-8"))
        return {k: float(v) for k, v in raw.items()}
    except Exception:
        return {}


def save_weight_conversions(d: dict[str, float]) -> None:
    WEIGHT_FILE.write_text(
        json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


# ═════════════════════════════════════════════════════════════════════
# ① 选品建议
# ═════════════════════════════════════════════════════════════════════
def selection_advice(ledger: BusinessLedger,
                      customers: CustomerBase,
                      candidate_items: list[dict] | None = None,
                      now: date | None = None) -> dict:
    """
    选品建议 —— 只给**依据**，不给"你该卖什么"的结论。

    ⛔ **选品必须基于真实销售数据，不是拍脑袋**
    ⛔ **不碰定价**（用户红线）—— 这里只输出「历史卖得动的品类」和「连续零销的品」，
       最终卖什么、卖多少钱是老板娘的决策

    输出三块：
      1. 热销品类 —— 这群人实际爱买什么（品类偏好）
      2. 零销淘汰 —— 连续 2 轮没动的品，建议撤（省位置 = 提转化）
      3. 缺货预警 —— 卖得最好的品，历史上是不是经常不够（可以加量）
    """
    now = now or date.today()
    rounds = ledger.rounds()
    buyers = customers.all_buyers()
    advice: dict = {"hot_categories": {}, "zero_sellers": [],
                    "sold_out_hot": [], "notes": []}

    # 1. 品类偏好
    pref = category_preference(buyers)
    for cat, items in pref.items():
        qty = sum(b.items.get(i, 0) for b in buyers for i in items)
        advice["hot_categories"][cat] = {"items": items[:8],
                                         "total_qty": round(qty, 2)}
    advice["hot_categories"] = dict(
        sorted(advice["hot_categories"].items(),
               key=lambda kv: -kv[1]["total_qty"]))

    # 2. 连续零销
    if len(rounds) >= 2:
        last2 = rounds[-2:]
        sold_by_name = {}
        for r in last2:
            for i in r.items:
                sold_by_name.setdefault(i.get("name", ""), []).append(
                    i.get("sold", 0) or 0)
        advice["zero_sellers"] = [n for n, qs in sold_by_name.items()
                                   if all((q or 0) == 0 for q in qs)]

    # 3. 缺货预警（卖得动但数量贴着上限的品）
    for r in rounds:
        for i in r.items:
            lim = i.get("limit") or ""
            sold = i.get("sold", 0) or 0
            m = __import__("re").search(r"(\d+)\s*斤", str(lim))
            if m and sold >= float(m.group(1)) * 0.9:
                advice["sold_out_hot"].append(
                    {"name": i.get("name"), "round": r.round_no,
                     "sold": sold, "limit": lim})
    advice["sold_out_hot"] = advice["sold_out_hot"][:8]

    if not rounds:
        advice["notes"].append("还没有历史轮次，先跑一轮积累数据。")
    return advice


# ═════════════════════════════════════════════════════════════════════
# ⑤ 交付通知
# ═════════════════════════════════════════════════════════════════════
def pickup_notice(post_dict: dict, round_no: int = 0) -> str:
    """
    取货通知文案。

    ⛔ **交付环节最常见的坑是"没人知道要取"**
    → 群里发一条明确的「时间 + 地点 + 凭证 + 找不到人找谁」
    → 而不是让群友自己翻聊天记录
    """
    pickup = post_dict.get("pickup_raw") or "（待确认）"
    deadline = post_dict.get("deadline_raw") or ""
    brand = post_dict.get("brand") or "本店"
    L = []
    L.append(f"📦 {brand} 第{round_no}轮团购 · 取货通知")
    L.append("")
    L.append(f"⏰ 截单时间：{deadline}")
    L.append(f"📍 取货时间：{pickup}")
    L.append("")
    L.append("✅ 取货时请报**报数时用的名字**，我们要对单发货")
    L.append("")
    L.append("⚠️ 有问题（少给/坏了/不新鲜）**当天在群里说**，我们当天处理")
    L.append("   —— 过了再提，我们会很难处理，抱歉")
    L.append("")
    L.append("🙏 感谢大家这轮的支持，下次开团见！")
    return "\n".join(L)


# ═════════════════════════════════════════════════════════════════════
# ⑥ 售后
# ═════════════════════════════════════════════════════════════════════
def after_sales_todo(post_dict: dict, order_lines: list[dict]) -> list[dict]:
    """
    售后待办 —— 把"出了事要处理什么"提前列出来。

    ⛔ **生鲜团购的售后是**必然发生**的，不是意外**
    → 所以售后不是"出事了再想"，而是**每轮固定流程**
    → 每天最后 10 分钟检查一遍待办
    """
    todo = []
    # 1. 待确认的报数（这些必须人工问清楚）
    pending = [l for l in order_lines if l.get("status") != "ok"]
    if pending:
        todo.append({
            "type": "确认报数",
            "count": len(pending),
            "why": "这些报数没解析出确切数量，备货量可能算少",
            "action": "挨个私聊问清楚（不要在群里公开问，会让人尴尬）",
            "items": pending[:10],
        })
    # 2. 报了没取的（取货日过后仍未核销）
    todo.append({
        "type": "核销取货",
        "count": 0,
        "why": "报数了但没来取 = 货砸手里 = 真金白银的损失",
        "action": "取货日当天晚上对一遍账，没取的打电话问一句",
        "items": [],
    })
    # 3. 品质问题
    todo.append({
        "type": "品质反馈",
        "count": 0,
        "why": "生鲜坏件是必然的，拖着不处理口碑就没了",
        "action": "当天反馈当天处理，别拖到第二天",
        "items": [],
    })
    return todo


# ═════════════════════════════════════════════════════════════════════
# ⑦ 复购运营
# ═════════════════════════════════════════════════════════════════════
def repurchase_plan(customers: CustomerBase,
                     now: date | None = None) -> dict:
    """
    复购计划 —— 经营里最值钱、也最没人做的部分。

    ⛔ **群里 60-70% 的单来自老客**
    → 但绝大多数团购群**只顾着拉新、忘了留老客**
    → 老客不来的原因通常不是"不满意"，是"**忘了/没被想起**"
    → 所以要做的是：**在他可能想起来的那一刻提醒他**

    输出三类触达名单：
      1. 核心客 —— 提前告知（新品预告、限量预留）
      2. 成长客 —— 精准推荐（推他买过的品类）
      3. 流失预警 —— 主动召回（这批人召回成本最低、成功率最高）
    """
    now = now or date.today()
    buyers = customers.all_buyers()
    plans = {"核心客": [], "成长客": [], "流失预警": [], "沉睡客": []}
    pref = category_preference(buyers)
    top = top_products(buyers, 5)

    for b in buyers:
        ins = customers.segment(b, now)
        fav = sorted(b.items.items(), key=lambda kv: -kv[1])[:3]
        fav_names = [n for n, _ in fav]
        cat = None
        for c, its in pref.items():
            if any(n in its for n in fav_names):
                cat = c
                break
        plans.setdefault(ins.segment, []).append({
            "buyer_id": b.buyer_id,
            "orders": b.orders,
            "amount": round(b.total_amount, 2),
            "last_seen": b.last_seen,
            "favorites": fav_names,
            "category": cat,
            "why": ins.why,
            "action": ins.action,
        })

    # 排序：核心客按金额、流失预警按金额（贵的先救）
    plans["核心客"].sort(key=lambda x: -x["amount"])
    plans["流失预警"].sort(key=lambda x: -x["amount"])
    plans["成长客"].sort(key=lambda x: -x["orders"])

    return {
        "plans": plans,
        "summary": {
            "核心客": len(plans["核心客"]),
            "成长客": len(plans["成长客"]),
            "流失预警": len(plans["流失预警"]),
            "沉睡客": len(plans["沉睡客"]),
        },
        "hot_items": [n for n, _ in top],
    }


def recall_message(plan_item: dict, next_items: list[str] | None = None) -> str:
    """
    召回话术 —— 给"流失预警"客户私聊用。

    ⛔ **话术不能像广告**
    → 群里私聊要像"熟人问一句"，不是"商家推销"
    → 提到他上次买的东西 → 才有"哦你还记得我"的感觉
    """
    fav = plan_item.get("favorites") or []
    last = (plan_item.get("last_seen") or "")[:10]
    name = plan_item.get("buyer_id", "")
    L = []
    if fav:
        L.append(f"姐/哥，上次你买的{fav[0]}还合口味吗？")
    else:
        L.append("好久没见你下单啦～")
    if next_items:
        L.append(f"这轮有{next_items[0]}，要不要给你留一份？")
    else:
        L.append(f"这轮有新品，要我给你留一份吗？")
    L.append(f"（{last} 那单）")
    return "\n".join(L)


# ═════════════════════════════════════════════════════════════════════
# 完整一轮
# ═════════════════════════════════════════════════════════════════════
@dataclass
class CycleResult:
    batch_id: str = ""
    post: dict = field(default_factory=dict)
    issues: list[dict] = field(default_factory=list)
    optimized_copy: str = ""
    order_summary: dict = field(default_factory=dict)
    pending: list[dict] = field(default_factory=list)
    ledger: dict = field(default_factory=dict)
    diagnosis: list[dict] = field(default_factory=list)
    report: str = ""
    files: dict = field(default_factory=dict)
    customer_count: int = 0
    message_schedule: str = ""      # 群消息排期
    messages: list[dict] = field(default_factory=list)


def run_cycle(raw_text: str,
              poster_items: list[dict] | None = None,
              order_messages: list[str] | None = None,
              save: bool = True,
              # ── v2 经营上下文（来自 customers / 商品主数据 / 人工录入）──
              repeat_buyers: int = 0,
              top_favorites: list[str] | None = None,
              reserved_for_repeats: bool = False,
              origins: dict[str, str] | None = None,
              standards: dict[str, str] | None = None,
              storages: dict[str, str] | None = None,
              trust_items: list[str] | None = None,
              after_sales: str = "",
              pickup_place: str = "",
              next_hint: str = "",
              last_picks: list[str] | None = None) -> CycleResult:
    """
    跑完一整轮经营循环。

    order_messages: 群友的报数消息列表（从采集器来）
    """
    res = CycleResult()
    top_favorites = top_favorites or []
    origins = origins or {}
    standards = standards or {}
    storages = storages or {}
    trust_items = trust_items or []
    last_picks = last_picks or []

    # ── ② 出稿：解析 + 校验 + 优化 ──
    post = parse_groupon_text(raw_text)

    # 灌入重量换算值（金额折算用）
    conv = load_weight_conversions()
    for p in post.products:
        if p.name in conv:
            p.weight_per_unit = conv[p.name]

    # ⛔⛔⛔ **自动取经营上下文**（第一性原理重构，2026-11-23）
    #    原来：这些要人工每次传 → 实际永远传不了 → 新引擎等于白做
    #    ✅ 现在：从客户库 + 台账自动取
    #       · 上轮买过的人（→ 老客钩子）
    #       · 上轮卖得动的品（→ 钩子 + 海报主打 + 选品）
    #       · 上轮的成交额（→ 客单价）
    if repeat_buyers == 0 or not last_picks:
        try:
            cust = CustomerBase()
            buyers = cust.all_buyers()
            if buyers and repeat_buyers == 0:
                repeat_buyers = len(buyers)
            if buyers and not top_favorites:
                top_favorites = [n for n, _ in top_products(buyers, 3)]
        except Exception:
            pass
    # ⛔⛔⛔ **自动从素材库取信任素材**（2026-11-23）
    #    产地/分级/储存/信任条 → 文案和海报自动带上
    #    不手工传 → 实际永远传不了 → 信任区块永远是空的
    if not origins or not trust_items:
        try:
            from assets import AssetLibrary
            lib = AssetLibrary()
            lib.scan_photos()
            if not origins:
                origins = lib.origins()
            if not standards:
                standards = lib.standards()
            if not storages:
                storages = lib.storages()
            if not trust_items:
                trust_items = lib.trust_items()
        except Exception:
            pass

    if not last_picks:
        try:
            biz0 = BusinessLedger()
            rs = biz0.rounds()
            if rs:
                last_picks = [i.get("name", "") for i in rs[-1].items
                              if (i.get("sold", 0) or 0) > 0][:3]
        except Exception:
            pass
    checker = GrouponChecker()
    issues = checker.check(post, poster_items=poster_items)
    res.post = post.to_dict()
    res.issues = [i.to_dict() for i in issues]

    # ⛔⛔⛔ **用 v2 文案引擎**（第一性原理重构，2026-11-23）
    #    原来用旧的 optimize_copy —— 只有"结构化重组 + 补缺失项"
    #    → 没有钩子、没有价值锚点、没有复购钩子、报数格式是 9 个平铺
    #    → 结果：群友看到的是"一张货单"，不是"一条想回应的消息"
    ctx = CopyContext(
        brand=post.brand,
        repeat_buyers=repeat_buyers,
        top_favorites=top_favorites,
        reserved_for_repeats=reserved_for_repeats,
        origin=origins,
        standard=standards,
        storage=storages,
        trust_text="　".join(trust_items),
        after_sales=after_sales,
        pickup_place=pickup_place,
        next_round_hint=next_hint,
        last_round_picks=last_picks,
    )
    res.optimized_copy = generate_copy(post, ctx)

    # ── ③ 收单：解析报数 ──
    ledger = OrderLedger()
    bid = ledger.new_batch()
    res.batch_id = bid
    known = post.products
    all_lines: list = []
    for msg in (order_messages or []):
        lines = parse_order_message(msg, known=known)
        ledger.add_lines(bid, lines)
        all_lines.extend(lines)
    res.order_summary = ledger.summarize(bid)
    res.pending = ledger.pending(bid)

    # ── 客户资产入库（⛔ 断链修复：原来报数没进客户库 → 客户结构永远 0）──
    # ⛔⛔⛔ **客户库是复购运营的基础**
    #    没有它 → 算不出谁在流失 → 做不了召回 → 群会慢慢死
    #    而"谁在流失"是经营里最值钱的信息
    cust = CustomerBase()
    for idx, msg in enumerate(order_messages or []):
        lines = [l for l in all_lines
                 if l.raw == msg] or []
        ok_lines = [l for l in lines if l.status == "ok"]
        if not ok_lines:
            continue
        items_map: dict[str, float] = {}
        for l in ok_lines:
            items_map[l.product] = items_map.get(l.product, 0) + l.qty
        amount = sum(
            (next((p.price for p in post.products if p.name == k), 0) or 0)
            * items_map.get(k, 0)
            for k in items_map
            if next((p.weight_per_unit or 1.0 for p in post.products
                     if p.name == k), 1.0) == 1.0
        )
        # buyer_id：会话指纹（本轮内同一人算一人）
        buyer_id = f"B{hash(msg) % 100000:05d}"
        # ⛔⛔⛔ **走概率合并**（跨轮把同一个人认出来）
        #    不合并 → 复购率永远 0 → 流失预警算不出来 → 召回名单是空的
        cust.merge_probable(buyer_id, bid, amount=amount, items=items_map)
    res.customer_count = len(cust.all_buyers())

    # ── ④ 备货：写入经营台账 ──
    biz = BusinessLedger()
    items = []
    for p in post.products:
        d = res.order_summary.get(p.name, {})
        items.append({
            "name": p.name, "price": p.price, "unit": p.unit,
            "moq": p.moq, "limit": p.limit,
            "sold": d.get("qty", 0), "sold_unit": d.get("unit", ""),
            "need_confirm": d.get("need_confirm", 0),
        })

    # ⛔⛔⛔ **计价单位 ≠ 报数单位**（2026-11-23 第一性原理重构时发现）
    #    商品定价是「7.49 元/斤」，但鸡实际是**按只卖**（"整只起订"）
    #    报数单位是「只」，计价单位是「元/斤」
    #    → 按 单价 × 报数数量 = 7.49 × 7只 = 52 元
    #    → 但一只鸡 3-4 斤 → 真实 22-30 元/只 → **低估 60%**
    #
    #    ✅ 判据：**当报数单位不是「斤/公斤」时，金额不可估**
    #       （因为单价是按重量报的，数量是按个数报的，量纲不匹配）
    def _priceable(name: str, sold_unit: str) -> bool:
        return sold_unit in ("斤", "公斤", "kg", "g", "克")

    amount = 0.0
    unestimated = []
    for k, v in res.order_summary.items():
        if k.startswith("("):        # 非商品名（解析失败/引用）→ 不参与
            continue
        it = next((i for i in items if i["name"] == k), None)
        if not it:
            continue
        if _priceable(k, v.get("unit", "")):
            amount += v.get("qty", 0) * (it.get("price") or 0)
            continue
        # ⛔⛔⛔ **报数单位是「只/片」时，靠「重量换算表」折算**（2026-11-23）
        #    没有换算值 → 不能算（宁可不算，不要错算）
        #    换算值来自 weight_conversions.json（老板娘确认过的）
        prod = next((p for p in post.products if p.name == k), None)
        w = (prod.weight_per_unit if prod else None)
        if w and (it.get("price") is not None):
            jin = v.get("qty", 0) * w
            amount += jin * it["price"]
            it["estimated_amount"] = round(jin * it["price"], 2)
            it["weight_used"] = w
        else:
            unestimated.append(k)
    r = RoundLedger(
        batch_id=bid,
        post_id=hash(raw_text) & 0xFFFFFFFF,
        brand=post.brand,
        date=datetime.now().date().isoformat(),
        deadline=post.deadline_raw,
        pickup=post.pickup_raw,
        items=items,
        order_count=sum(1 for _ in (order_messages or [])),
        buyer_count=len(order_messages or []),
        # ⛔ 金额计算见上方 _priceable 判据：
        #    **报数单位是「只/片」时，单价（元/斤）× 数量没有意义**
        #    → 不估，标进 estimated_items，等人工按重量折算
        amount=amount,
        estimated_items=unestimated,
        issues=res.issues,
        copy_used=res.optimized_copy,
    )
    biz.save(r)
    res.ledger = r.to_dict()

    # ── 诊断 ──
    res.diagnosis = diagnose_round(r)
    res.report = round_report(r, res.diagnosis)

    # ── 群消息排期（v2 新增）──
    try:
        msgs = build_message_sequence(
            post, res.optimized_copy,
            sold={k: v.get("qty", 0) for k, v in res.order_summary.items()},
            total_orders=r.buyer_count,
            pickup_place=pickup_place,
            brand=post.brand)
        res.message_schedule = render_schedule(msgs)
        res.messages = [m.to_dict() for m in msgs]
    except Exception as e:
        res.message_schedule = f"（生成失败：{e}）"

    # ── 存文件 ──
    if save:
        base = DATA / f"round_{r.round_no:03d}"
        files = {
            "report": base.with_suffix(".md"),
            "copy": DATA / "待发送文案.md",
            "orders": base.with_suffix(".orders.md"),
            "schedule": base.with_suffix(".schedule.md"),
        }
        files["report"].write_text(res.report, encoding="utf-8")
        files["copy"].write_text(res.optimized_copy, encoding="utf-8")
        files["orders"].write_text(
            export_markdown(res.order_summary, res.pending,
                            deadline=post.deadline_raw,
                            pickup=post.pickup_raw), encoding="utf-8")
        files["schedule"].write_text(res.message_schedule, encoding="utf-8")
        res.files = {k: str(v) for k, v in files.items()}

    return res


def full_digest() -> str:
    """经营总览（跨轮）。"""
    biz = BusinessLedger()
    cust = CustomerBase()
    return business_digest(biz.rounds(), churn_report(cust))
