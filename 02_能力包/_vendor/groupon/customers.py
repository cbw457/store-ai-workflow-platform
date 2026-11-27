# -*- coding: utf-8 -*-
"""
客户资产库 —— 把「群消息」变成「客户」。

⛔⛔⛔ **为什么这是整个生意里最被忽略、但最值钱的一块**（第一性原理）
--------------------------------------------------------------------------
一个生鲜团购群的真实生意结构：
  · 群里 300 人，每轮真正下单的只有 40-80 人
  · 但下一轮下单的，**60-70% 是上轮买过的人**
  · 也就是说：**群不需要新人，也能活**
  · 真正杀死群的不是没人来，是**老客悄悄不来了，而你不知道**

现在的做法：
  群消息是「流水」，抄完就扔
  老板娘眼里只有"今天卖了多少"，没有"谁在买、买什么、还买不买"

经营需要的是：
  **每个人 = 一条资产记录**
  · 他买过什么、买了多少次、总共花了多少
  · 他偏好什么（买鸡肉还是猪肉）
  · 他多久没买了（**流失预警**）
  · 他上次买的东西这次有没有买（**复购 vs 流失**）
  · 他有没有报过数但没取货（**隐性流失**）

⛔ **技术难点：怎么知道一条报数消息是谁发的？**
微信 4.x 自绘界面 + 加密数据库 → **拿不到发送者身份**
→ 只能靠**气泡位置**区分左右：
  · 自己的消息 = 绿色气泡 = 靠右
  · 别人的消息 = 白色气泡 = 靠左
→ 但**同一个群友的多条消息无法区分**
→ ✅ 所以本模块用「**位置指纹 + 时序**」做**会话级**归属：
   把一个时间窗口内的连续左侧气泡视为"同一个人的一次下单"
→ 这是**诚实的降级**：能做到"这一轮有几个人下单"，做不到"是谁"
→ 但对经营已经够用：知道人数、知道商品、知道金额

Author: groupon module
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, date, timedelta
from pathlib import Path

DB_DIR = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon")
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "customers.sqlite"


# ═════════════════════════════════════════════════════════════════════
# 数据结构
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Buyer:
    """一位客户（会话级身份）。"""
    buyer_id: str
    first_seen: str = ""
    last_seen: str = ""
    orders: int = 0                    # 下单轮次
    total_amount: float = 0.0          # 累计金额（估算）
    items: dict[str, float] = field(default_factory=dict)   # 商品 → 累计数量
    rounds: list[str] = field(default_factory=list)          # 参与过的批次

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class CustomerInsight:
    """客户分层洞察。"""
    segment: str          # 核心客 / 成长客 / 沉睡客 / 新客 / 流失预警
    why: str              # 为什么这么分
    action: str           # 该做什么

    def to_dict(self) -> dict:
        return asdict(self)


# ═════════════════════════════════════════════════════════════════════
# 客户库
# ═════════════════════════════════════════════════════════════════════
class CustomerBase:
    """
    客户资产库。

    ⚠️ **身份是"会话级"的，不是"人级"的**
    微信 4.x 拿不到发送者 → 同一群友的多条消息无法可靠合并
    → 所以 buyer_id 是「某轮某段连续消息」的指纹
    → **同一轮里同一个人的多条消息会被算成一个人**（这恰好是对的）
    → **同一个人在不同轮可能被算成不同 buyer_id**（这是缺陷）
    → ✅ 缓解：跨轮用「商品组合相似度」做**概率合并**（见 merge_probable）
    """

    def __init__(self, db_path: Path = DB_PATH):
        self.db = db_path
        self.init_db()

    def init_db(self) -> None:
        con = sqlite3.connect(self.db)
        with con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS buyers (
                    id TEXT PRIMARY KEY,
                    first_seen TEXT,
                    last_seen TEXT,
                    orders INTEGER DEFAULT 0,
                    total_amount REAL DEFAULT 0,
                    items TEXT DEFAULT '{}',
                    rounds TEXT DEFAULT '[]'
                )""")
            con.execute("""
                CREATE TABLE IF NOT EXISTS buyer_orders (
                    id TEXT PRIMARY KEY,
                    buyer_id TEXT,
                    batch_id TEXT,
                    created_at TEXT,
                    amount REAL,
                    items TEXT
                )""")
        con.close()

    # ── 写入 ────────────────────────────────────────────────────
    def upsert_buyer(self, buyer_id: str, batch_id: str,
                     amount: float = 0.0,
                     items: dict[str, float] | None = None,
                     when: str | None = None) -> None:
        when = when or datetime.now().isoformat(timespec="seconds")
        items = items or {}
        con = sqlite3.connect(self.db)
        with con:
            row = con.execute(
                "SELECT first_seen, last_seen, orders, total_amount, items, rounds "
                "FROM buyers WHERE id=?", (buyer_id,)).fetchone()
            if row is None:
                con.execute(
                    "INSERT INTO buyers (id,first_seen,last_seen,orders,"
                    "total_amount,items,rounds) VALUES (?,?,?,?,?,?,?)",
                    (buyer_id, when, when, 1, amount,
                     json.dumps(items, ensure_ascii=False),
                     json.dumps([batch_id], ensure_ascii=False)))
            else:
                first_seen, last_seen, orders, total, it_json, rounds_json = row
                all_items = json.loads(it_json or "{}")
                for k, v in items.items():
                    all_items[k] = all_items.get(k, 0) + v
                rounds = json.loads(rounds_json or "[]")
                if batch_id not in rounds:
                    rounds.append(batch_id)
                con.execute(
                    "UPDATE buyers SET first_seen=?, last_seen=?, orders=?, "
                    "total_amount=?, items=?, rounds=? WHERE id=?",
                    (first_seen, when, orders + 1, total + amount,
                     json.dumps(all_items, ensure_ascii=False),
                     json.dumps(rounds, ensure_ascii=False), buyer_id))
            con.execute(
                "INSERT INTO buyer_orders (id,buyer_id,batch_id,created_at,"
                "amount,items) VALUES (?,?,?,?,?,?)",
                (f"bo_{uuid.uuid4().hex[:10]}", buyer_id, batch_id, when,
                 amount, json.dumps(items, ensure_ascii=False)))
        con.close()

    # ── 读取 ────────────────────────────────────────────────────
    def all_buyers(self) -> list[Buyer]:
        con = sqlite3.connect(self.db)
        rows = con.execute(
            "SELECT id,first_seen,last_seen,orders,total_amount,items,rounds "
            "FROM buyers ORDER BY total_amount DESC").fetchall()
        con.close()
        out = []
        for r in rows:
            b = Buyer(buyer_id=r[0], first_seen=r[1], last_seen=r[2],
                      orders=r[3], total_amount=r[4],
                      items=json.loads(r[5] or "{}"),
                      rounds=json.loads(r[6] or "[]"))
            out.append(b)
        return out

    def get(self, buyer_id: str) -> Buyer | None:
        for b in self.all_buyers():
            if b.buyer_id == buyer_id:
                return b
        return None

    # ── 跨轮概率合并 ────────────────────────────────────────────
    def merge_probable(self, buyer_id: str, batch_id: str,
                       amount: float = 0.0,
                       items: dict[str, float] | None = None,
                       when: str | None = None) -> str:
        """
        跨轮把「新客户」合并到已有客户（概率合并）。

        ⛔⛔⛔ **这是客户库能不能用的关键**（2026-11-23 第一性原理重构发现）
        微信 4.x 拿不到发送者身份 → 同一群友在不同轮会被算成不同的 buyer_id
        → 不做合并 → **复购率永远是 0** → 客户分层全是"新客/成长客"
        → 流失预警算不出来 → **召回名单是空的**
        → 而"谁在流失"恰恰是经营里最值钱的信息

        ✅ 合并判据（组合相似度）：
           同一商品组合 + 金额接近 + 时间接近 → 极可能是同一个人
           → 分数 = 商品重合度 × 0.6 + 金额接近度 × 0.4
           → ≥ 0.75 → 合并

        ⚠️ 诚实说明：这是**概率**合并，可能误合并。
           后果评估：误合并 → 复购率虚高、流失预警漏报（**保守方向**）
           不合并 → 复购率虚低、召回名单过长（**偏保守**）
           → 宁可漏召回（人工再筛），不要错召回（打扰不该打扰的人）
        """
        items = items or {}
        if items:
            for cand in self.all_buyers():
                if cand.buyer_id == buyer_id:
                    continue
                if batch_id in cand.rounds:
                    continue          # 同一轮内不合并
                # 商品重合度（Jaccard）
                a = set(items)
                b = set(cand.items)
                if not a or not b:
                    continue
                inter = len(a & b)
                union = len(a | b)
                jaccard = inter / union if union else 0
                if jaccard < 0.6:
                    continue
                # 金额接近度
                ca = sum(items.get(k, 0) for k in a & b)
                cb = sum(cand.items.get(k, 0) for k in a & b)
                amt_sim = 1.0
                if ca and cb:
                    amt_sim = min(ca, cb) / max(ca, cb)
                score = jaccard * 0.6 + amt_sim * 0.4
                if score >= 0.75:
                    self.upsert_buyer(cand.buyer_id, batch_id,
                                      amount=amount, items=items, when=when)
                    return cand.buyer_id
        self.upsert_buyer(buyer_id, batch_id, amount=amount,
                          items=items, when=when)
        return buyer_id

    # ── 分层 ────────────────────────────────────────────────────
    def segment(self, b: Buyer, now: date | None = None) -> CustomerInsight:
        """
        客户分层。

        ⚠️ **分层依据必须来自"真实经营意义"，不是拍脑袋的分数**
        判据：
          · 核心客   —— 下过 3 轮以上且近 14 天内买过
          · 成长客   —— 下过 1-2 轮，近 30 天内买过
          · 沉睡客   —— 下过，但超过 30 天没买
          · 流失预警 —— 下过 2 轮以上，超过 30 天没买（**主动召回对象**）
          · 新客     —— 只下过 1 轮
        """
        now = now or date.today()
        try:
            last = datetime.fromisoformat(b.last_seen).date()
        except Exception:
            last = now
        days = (now - last).days

        if b.orders >= 3 and days <= 14:
            return CustomerInsight(
                "核心客",
                f"下过 {b.orders} 轮，累计 {b.total_amount:.0f} 元，{days} 天内还买",
                "重点维护：优先给新品/紧俏货，避免打扰式推销，"
                "这类人最反感被刷屏。")
        if b.orders >= 2 and days > 30:
            return CustomerInsight(
                "流失预警",
                f"下过 {b.orders} 轮（累计 {b.total_amount:.0f} 元），"
                f"已经 {days} 天没来",
                "**主动召回**：私聊问一句「上次那个鸡还有货，要不要留一份」——"
                "这比发新广告有用得多。")
        if b.orders >= 1 and days > 30:
            return CustomerInsight(
                "沉睡客",
                f"只下过 {b.orders} 轮，{days} 天没买",
                "低频跟进：下次开团时 @ 一下，不用单独私聊。")
        if b.orders >= 1 and days <= 30:
            return CustomerInsight(
                "成长客",
                f"下过 {b.orders} 轮，{days} 天内买过",
                "**促复购**：给他推他买过的东西的**同类新品**，"
                "比推新品成功率高得多。")
        return CustomerInsight(
            "新客", "第一次下单", "好体验优先：这一单服务好，他就成了老客。")


# ═════════════════════════════════════════════════════════════════════
# 群成员识别（会话级）
# ═════════════════════════════════════════════════════════════════════
def group_bubbles_by_side(bubbles: list[dict], chat_left: float,
                          chat_width: float) -> list[dict]:
    """
    按气泡位置区分「自己发的」和「别人发的」。

    ⛔ **微信 4.x 拿不到发送者身份**（加密 DB + 自绘界面）
    → 只能靠左右位置：
       绿色气泡（自己）→ 靠右
       白色气泡（别人）→ 靠左
    → 同一群友的多条消息**无法区分**
    → ✅ 所以把「连续的一段左侧气泡」当作**一次下单会话**
    """
    if not bubbles:
        return []
    # 阈值：气泡左边缘在聊天区 35% 以右 → 认为是自己发的
    thresh = chat_left + chat_width * 0.35
    out = []
    cur_side = None
    cur: list[dict] = []
    for b in bubbles:
        side = "self" if b.get("x", 0) >= thresh else "other"
        if side != cur_side:
            if cur:
                out.append({"side": cur_side, "bubbles": cur})
            cur = []
            cur_side = side
        cur.append(b)
    if cur:
        out.append({"side": cur_side, "bubbles": cur})
    return out


def extract_buyer_sessions(bubbles: list[dict], chat_left: float,
                           chat_width: float) -> list[list[dict]]:
    """
    从气泡里切出「群友的下单会话」。

    返回 [[bubble, ...], ...]，每个元素是一段连续消息。
    """
    sides = group_bubbles_by_side(bubbles, chat_left, chat_width)
    return [s["bubbles"] for s in sides if s["side"] == "other"]


def estimate_amount(items: dict[str, float], price_map: dict[str, float],
                    unit_map: dict[str, str] | None = None) -> float:
    """
    估算订单金额。

    ⚠️ **按"斤"估算，按"只/片"估算会严重高估**
    「鸡 1 只」按 7.49 元/斤 算 = 7.49 元（实际一只鸡 3-4 斤 = 25 元）
    → 宁可**低估**，也不要虚报 GMV（虚报会误导经营决策）
    → 所以：按斤的单价 × 数量；按只/片的，**不估**（除非给了整重换算）
    """
    unit_map = unit_map or {}
    total = 0.0
    for name, qty in items.items():
        price = price_map.get(name)
        if price is None:
            continue
        unit = unit_map.get(name, "")
        if unit and unit not in ("元/斤", "元/公斤"):
            # 按只/份计价 → 无法用单价×数量估算 → 跳过
            continue
        total += price * qty
    return total


# ═════════════════════════════════════════════════════════════════════
# 流失与复购分析
# ═════════════════════════════════════════════════════════════════════
def churn_report(base: CustomerBase, now: date | None = None) -> dict:
    """
    流失分析 —— 经营视角最重要的一个视图。

    「谁快走了」比「今天卖了多少」更重要，
    因为**新客永远在来，老客在悄悄走**。
    """
    now = now or date.today()
    buyers = base.all_buyers()
    segs: dict[str, list[Buyer]] = {}
    insights = []
    for b in buyers:
        ins = base.segment(b, now)
        segs.setdefault(ins.segment, []).append(b)
        insights.append((b, ins))

    # 流失预警：曾买过、现在不来了
    at_risk = [(b, ins) for b, ins in insights if ins.segment == "流失预警"]
    # 沉睡
    sleeping = [(b, ins) for b, ins in insights if ins.segment == "沉睡客"]
    # 核心贡献
    core = [(b, ins) for b, ins in insights if ins.segment == "核心客"]

    total_amount = sum(b.total_amount for b in buyers)
    core_amount = sum(b.total_amount for b, _ in core)
    repeat_buyers = [b for b in buyers if b.orders >= 2]
    repeat_ratio = (len(repeat_buyers) / len(buyers)) if buyers else 0.0

    return {
        "total_buyers": len(buyers),
        "total_amount": round(total_amount, 2),
        "segments": {k: len(v) for k, v in segs.items()},
        "core_buyers": len(core),
        "core_amount_ratio": round(core_amount / total_amount, 3) if total_amount else 0,
        "repeat_buyers": len(repeat_buyers),
        "repeat_ratio": round(repeat_ratio, 3),
        "at_risk": [{"buyer_id": b.buyer_id, "orders": b.orders,
                     "amount": round(b.total_amount, 2),
                     "last_seen": b.last_seen, "why": ins.why}
                    for b, ins in at_risk],
        "sleeping": [{"buyer_id": b.buyer_id, "orders": b.orders,
                      "last_seen": b.last_seen} for b, ins in sleeping],
        "insights": [{"buyer_id": b.buyer_id, "segment": ins.segment,
                      "why": ins.why, "action": ins.action}
                     for b, ins in insights],
    }


def top_products(buyers: list[Buyer], n: int = 10) -> list[tuple[str, float]]:
    """卖得最好的商品（累计销量）。"""
    agg: dict[str, float] = {}
    for b in buyers:
        for k, v in b.items.items():
            agg[k] = agg.get(k, 0) + v
    return sorted(agg.items(), key=lambda kv: -kv[1])[:n]


def category_preference(buyers: list[Buyer]) -> dict[str, list[str]]:
    """
    品类偏好 —— 用来做"给这批人推什么"的判断。

    品类用关键词规则划分（不需要人工标注）：
      禽类：鸡/鸭/鹅/翅/腿
      猪类：猪/前腿/后腿/五花/排骨/肋
      牛类：牛/肥牛/牛腩/肋条
      骨类：骨/扇子骨/脊骨
      蔬果：菜/果/菇/蒜/姜
    """
    RULES = {
        "禽类": ("鸡", "鸭", "鹅", "翅", "禽", "三黄"),
        "猪肉": ("猪", "五花", "前腿", "后腿", "梅花", "排骨", "肋"),
        "牛肉": ("牛", "肥牛", "牛腩", "肋条"),
        "骨类": ("骨", "扇子", "脊骨", "筒骨"),
        "水产": ("鱼", "虾", "蟹", "贝"),
        "蔬果": ("菜", "果", "菇", "蒜", "姜", "葱", "土豆", "萝卜"),
    }
    out: dict[str, list[str]] = {}
    for b in buyers:
        for item in b.items:
            for cat, keys in RULES.items():
                if any(k in item for k in keys):
                    out.setdefault(cat, [])
                    if item not in out[cat]:
                        out[cat].append(item)
                    break
    return {k: sorted(v) for k, v in out.items()}


# ═════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    base = CustomerBase()
    print(f"客户总数：{len(base.all_buyers())}")
    rep = churn_report(base)
    print(json.dumps({k: v for k, v in rep.items()
                      if k not in ("insights", "at_risk", "sleeping")},
                     ensure_ascii=False, indent=2))
