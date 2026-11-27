# -*- coding: utf-8 -*-
"""
社群内容编排 —— 一个团购周期里，群内该发哪几条消息、各自干什么。

⛔⛔⛔ **第一性原理：一条群消息为什么会被读？**（2026-11-23 重构）
--------------------------------------------------------------------------
微信群里，用户平均每几分钟就有一条新消息推上来。
她的注意力窗口是 **1-2 秒**。所以每条消息必须**独占一个目的**：

  · 一条消息说两件事 → 两件事都说不清
  · 一条消息不紧急 → 会被顶上去，她永远看不到
  · 一条消息不相关 → 她会觉得"这个群在打广告" → 屏蔽

**关键洞察：内容不是越多越好，是节奏要对。**

一个团购周期（假设周开 2-3 轮）的消息序列：

  ┌────────────────────────────────────────────────────────┐
  │ T-1天  预告      「明天有一批 XX，冷链到，群里的先留」   │
  │         ↑ 作用：把"明天"这个预期种下 → 明早她会在       │
  │                                                     │
  │ T0 早  开团      正式开团消息（钩子→价值→商品→怎么买）  │
  │         ↑ 作用：唯一一条"信息密度最高"的消息             │
  │         ↑ **它是主角，其它消息都是配角**                 │
  │                                                     │
  │ T0 晚  催单      「还有 XX 没报，晚上 9 点收」          │
  │         ↑ 作用：**补报率**（这是真实漏单的主因）        │
  │         ↑ ⚠️ 只发一次，发多了像求人的                   │
  │                                                     │
  │ T1 早  取货通知   「今天取货，报名字对单」               │
  │         ↑ 作用：降低取货摩擦 + 收集品质反馈             │
  │                                                     │
  │ T1 晚  收摊播报   「这轮 X 单已收齐，Y 还在路上」        │
  │         ↑ 作用：**兑现承诺**（说到做到 → 信任）         │
  │         ↑ 作用：给没抢到的人一个"下一轮我早知道"       │
  │                                                     │
  │ T2+   售后/召回   按需                                │
  └────────────────────────────────────────────────────────┘

⛔ **原来的做法（对照）**
  老板娘一周就发一条开团消息，然后**盯着群等报数**。
  → 漏单（没催）
  → 报数的人被淹没（一条消息里塞 9 个商品格式）
  → 没取货的不知道要取（没通知）
  → 没兑现"说到做到"的体验（没收摊播报）

Author: groupon module
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, date, timedelta
from pathlib import Path

from parser import GrouponPost, Product


# ═════════════════════════════════════════════════════════════════════
# 消息类型
# ═════════════════════════════════════════════════════════════════════
@dataclass
class GroupMessage:
    """一条群消息。"""
    kind: str            # teaser / launch / nudge / pickup / closing / recall
    title: str           # 内部标识（给人看的）
    text: str            # 实际发出去的内容
    send_at: str = ""    # 建议发送时间
    purpose: str = ""    # 这条消息的唯一目的（用于自检）
    cta: str = ""        # 这条消息要的唯一动作

    def to_dict(self) -> dict:
        return asdict(self)


# ═════════════════════════════════════════════════════════════════════
# 各类型消息生成
# ═════════════════════════════════════════════════════════════════════
def build_teaser(post: GrouponPost, tomorrow_items: list[str],
                 brand: str = "",
                 open_date: date | None = None) -> GroupMessage:
    """
    预告（开团前一天）。

    ⛔ **预告的唯一目的是"让明天的开团有心理准备"**
    → 不是提前把价格全说了（说了就没人等正式消息）
    → 只给"品类 + 时间"，吊胃口
    """
    brand = brand or post.brand or ""
    items = "、".join(tomorrow_items[:2]) if tomorrow_items else "新鲜货"
    return GroupMessage(
        kind="teaser",
        title="预告",
        purpose="让她知道明天有货 → 明早会留意群消息",
        cta="明天早上来看看",
        text=(f"🌙 明天（{_next_day_label(open_date)}）有一批{items}到\n"
              f"{brand}的货，每次到货群里先说一声 —— 想要的姐妹提前惦记着\n"
              f"明天上午 10 点开团"),
    )


def build_launch(post: GrouponPost, copy: str,
                 brand: str = "") -> GroupMessage:
    """开团主消息。"""
    return GroupMessage(
        kind="launch",
        title="开团",
        purpose="唯一的信息密度最高的消息 —— 商品+价格+怎么买",
        cta="照着格式报数",
        text=copy,
    )


def build_nudge(post: GrouponPost, pending_names: list[str],
                 deadline_raw: str = "") -> GroupMessage:
    """
    催单（截单前）。

    ⛔⛔⛔ **催单是补报率最高的动作**（第一性原理）
    漏单的主因不是"不想买"，是"忘了报"或"不知道要报"
    → 所以催单要**具体**：谁还没报 + 报什么
    → ⚠️ 但**不能点名催**（催了没报的人会被架在群里难堪）
    → ✅ 用"还剩 XX 没报"这种**群体口径**

    ⛔ **只发一次**。发两次以上就变成求人，群友会反感。
    """
    brand = post.brand or ""
    deadline = deadline_raw or post.deadline_raw or "今晚"
    # ⭐ 调研原文：截单提醒**只说三件事**——还剩多久、已报多少、怎么报
    #   "只说三件事"= 信息越少越容易被读完 → 提高转化
    # ⛔ **但报数格式必须再复述一遍**（易客来原文："反复向用户宣导报数规则"）
    #   → 因为群友可能已经滚上去了，看不到原消息
    fmt = " / ".join(f"{p.name} {int(p.moq_qty or 1)}{p.moq_unit or '份'}"
                     for p in post.products[:3])
    if pending_names:
        left = "、".join(pending_names[:3])
        body = (f"⏰ {deadline} 截单提醒\n"
                f"还有 {left} 没报数（其他没报的姐妹也记得报一下）\n"
                f"报数这样写：{fmt}")
    else:
        body = (f"⏰ {deadline} 截单提醒\n"
                f"还没报的抓紧\n"
                f"报数这样写：{fmt}")
    return GroupMessage(
        kind="nudge",
        title="催单",
        purpose="把没报的人拉回来 → 补报率（不点名，避免让人难堪）",
        cta="现在报数",
        text=body,
    )


def build_pickup_notice(post: GrouponPost, place: str = "",
                        brand: str = "",
                        pay_first: bool = False) -> GroupMessage:
    """
    取货通知。

    ⭐⭐⭐ **「满意再付款」是生鲜场景降低决策风险的强设计**（2026-11-23 调研新增）
    易客来原文："在群内报数预订，第二天下午五六点，群通知取货，
      用户到店，**满意再付款**，超时未取则做正常售卖。"
    → 对老板娘的好处：**先不收钱** → 不用垫资、不会收不到钱
    → 对群友的好处：看到货满意了再付 → 决策风险降到零
    ⛔ 但**只在她真能垫资、且坏件率可控时**才用
    ⛔ 也**别默认用**——先问她一句，她可能更习惯先收钱

    ⛔ **售后要"当天说"且给出具体动作**（调研：售后要快、准、有具体动作）
    """
    brand = brand or post.brand or ""
    where = place or "群里通知的地点"
    lines = [
        f"📦 {brand}这批货到了，今天可以取",
        f"⏰ 取货时间：{post.pickup_raw}",
        f"📍 地点：{where}",
        "",
    ]
    if pay_first:
        lines.append("💰 **满意再付款** —— 现场看着货，没问题再给钱")
        lines.append("   （超时没来取的，就当正常售卖啦，抱歉）")
        lines.append("")
    lines += [
        "取货时请报**报数时用的名字**，我们要对单发货",
        "",
        "有问题（少给/坏了/不新鲜）**当天在群里说**，我们当天处理",
        "　　格式：楼栋房号 + 买了什么 + 团购截图",
        "",
        "🙏 感谢大家一起把这批货吃完",
    ]
    return GroupMessage(
        kind="pickup",
        title="取货通知",
        purpose="降低取货摩擦 + 收品质反馈 + 兑现承诺",
        cta="取货时报名字",
        text="\n".join(lines),
    )


def build_closing(post: GrouponPost, sold: dict[str, float],
                  total_orders: int, brand: str = "",
                  ask_photo: bool = True) -> GroupMessage:
    """
    收摊播报（取货当天晚上）。

    ⛔⛔⛔ **收摊播报的作用被严重低估**（第一性原理 + 调研印证）
    1. **兑现承诺**：说了今晚 9 点截单，就真的 9 点截 → 建立"说到做到"的人设
    2. **给没抢到的人一个钩子**："这轮 xx 卖完了，下次同类我提前说"
    3. **展示热闹**：群里有人在买 → 新群友会觉得"这个群是活的"
    → 成本 = 1 分钟打字，收益 = 复购 + 信任

    ⭐ **加晒单引导**（2026-11-23 调研新增，证据强）
    《3个社群团购微信群发布产品话术小妙招》原文：
      "用返现券/红包鼓励客户主动发截图，**比群主自己发更有说服力**"
    → 群友的晒单 = 真实的社会认同 → 下一轮转化直接受益
    → ⛔ 但**不要强迫**（"发图返5块"会让人觉得被收买）
    → ✅ 用"晒单有小惊喜"的软性说法

    ⛔ **不公布具体谁买了多少**（保护隐私，也避免攀比）
    """
    brand = brand or post.brand or ""
    if sold:
        items = "、".join(f"{k} {v:g}" for k, v in list(sold.items())[:3])
        body = (f"🌙 这轮收摊啦，共 {total_orders} 单\n"
                f"卖得最好的是：{items}\n"
                f"\n"
                f"下一轮同类货我提前在群里说一声，想留的姐妹扣个 1")
    else:
        body = (f"🌙 这轮收摊啦\n"
                f"下一轮同类货我提前在群里说一声，想留的姐妹扣个 1")
    if ask_photo:
        body += ("\n\n"
                 "📸 这轮收到货觉得好的，晒个单呗（有小惊喜）\n"
                 "—— 你的图比我说一百句都管用")
    return GroupMessage(
        kind="closing",
        title="收摊播报",
        purpose="兑现承诺 + 给下轮埋钩子 + 展示群是活的 + 收集晒单",
        cta="扣 1 预约下轮 / 晒个单",
        text=body,
    )


def build_recall(target: str, fav: list[str],
                 new_item: str = "") -> GroupMessage:
    """
    召回（针对流失预警客户，私聊用）。

    ⛔ **私聊话术不能像广告**
    → 提到他上次买的东西 → 才有"哦你还记得我"的感觉
    → 一上来就"我们上新了" → 拉黑
    """
    if fav:
        head = f"姐，上次你买的{fav[0]}还有印象不？"
    else:
        head = "好久没见你下单啦～"
    if new_item:
        tail = f"这轮有{new_item}，要不要给你留一份？"
    else:
        tail = "这轮有新品，要不要给你留一份？"
    return GroupMessage(
        kind="recall",
        title="召回",
        purpose="把老客拉回来（召回成本最低的一批人）",
        cta="回复要不要留",
        text=f"{head}\n{tail}",
    )


# ═════════════════════════════════════════════════════════════════════
# 编排：生成一轮完整消息序列
# ═════════════════════════════════════════════════════════════════════
def build_message_sequence(post: GrouponPost,
                           copy: str,
                           sold: dict[str, float] | None = None,
                           total_orders: int = 0,
                           pickup_place: str = "",
                           tomorrow_items: list[str] | None = None,
                           brand: str = "",
                           open_date: date | None = None,
                           pay_first: bool = False,
                           ask_photo: bool = True) -> list[GroupMessage]:
    """
    生成一轮完整的消息序列（时间轴）。

    ⛔ **顺序不是随便定的，是按"她的心理路径"排的**
    预告(预期) → 开团(行动) → 催单(补漏) → 取货(兑现) → 收摊(沉淀)
    """
    sold = sold or {}
    msgs = []

    open_date = open_date or date.today()
    if tomorrow_items:
        msgs.append(build_teaser(post, tomorrow_items, brand, open_date))

    msgs.append(build_launch(post, copy, brand))
    msgs.append(build_nudge(post, [], post.deadline_raw))
    msgs.append(build_pickup_notice(post, pickup_place, brand, pay_first))
    msgs.append(build_closing(post, sold, total_orders, brand, ask_photo))

    # 给每条打上建议发送时间
    base = datetime.now()
    offsets = {"teaser": -1, "launch": 0, "nudge": 0, "pickup": 1, "closing": 1}
    for m in msgs:
        off = offsets.get(m.kind, 0)
        d = base + timedelta(days=off)
        if m.kind == "launch":
            m.send_at = d.replace(hour=10, minute=0).strftime("%m-%d 10:00")
        elif m.kind == "nudge":
            m.send_at = d.replace(hour=19, minute=0).strftime("%m-%d 19:00")
        elif m.kind == "pickup":
            m.send_at = d.replace(hour=9, minute=0).strftime("%m-%d 09:00")
        elif m.kind == "closing":
            m.send_at = d.replace(hour=21, minute=0).strftime("%m-%d 21:00")
        else:
            m.send_at = d.replace(hour=20, minute=0).strftime("%m-%d 20:00")
    return msgs


def _next_day_label(base: date | None = None) -> str:
    """
    ⛔⛔⛔ **预告的日期必须和实际开团日对齐**（2026-11-23 实测踩到）
    原来：一律用"今天+1天"
      → 但排期是从"开团那天"往前推的
      → 实际开团是 11-23，预告却说"明天 11月24日" → **日期错一天**
      → 群友 11-24 来等货，白跑一趟
    ✅ 修法：预告的日期 = 开团日 + 1（预告的是**下一轮**）
       或由调用方显式传入 open_date
    """
    n = (base or date.today()) + timedelta(days=1)
    return f"{n.month}月{n.day}日"


def render_schedule(msgs: list[GroupMessage]) -> str:
    """渲染成一张"群消息日历"，老板娘照着发就行。"""
    L = ["# 本轮群消息排期", ""]
    L.append("| 时间 | 类型 | 目的 | 内容 |")
    L.append("|---|---|---|---|")
    for m in msgs:
        preview = m.text.replace("\n", "<br>")[:120]
        L.append(f"| {m.send_at} | {m.title} | {m.purpose} | {preview} |")
    L.append("")
    L.append("## 逐条全文")
    L.append("")
    for m in msgs:
        L.append(f"### 【{m.title}】{m.send_at}")
        L.append(f"*目的：{m.purpose}*")
        L.append(f"*要她做的唯一动作：{m.cta}*")
        L.append("")
        L.append("```")
        L.append(m.text)
        L.append("```")
        L.append("")
    return "\n".join(L)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, r"C:\Users\cbw\Desktop\智能工作台\backend\pipeline\groupon")
    from parser import parse_groupon_text
    from copy_engine import CopyContext, generate_copy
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
    p = parse_groupon_text(demo)
    ctx = CopyContext(brand="佳佳鲜", repeat_buyers=12,
                      top_favorites=["纯肉扇子骨"],
                      after_sales="收到当天检查，有问题群里说，当天处理",
                      pickup_place="自提点")
    copy = generate_copy(p, ctx)
    msgs = build_message_sequence(
        p, copy, sold={"纯肉扇子骨": 7, "现杀三黄鸡": 7}, total_orders=11,
        pickup_place="自提点", tomorrow_items=["扇子骨", "三黄鸡"])
    out = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon\群消息排期.md")
    out.write_text(render_schedule(msgs), encoding="utf-8")
    print(render_schedule(msgs))
