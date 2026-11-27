# -*- coding: utf-8 -*-
"""
经营台账 —— 一轮团购 = 一本账。

⛔ **为什么要有"台账"而不是"订单表"**（第一性原理）
--------------------------------------------------------------------------
订单表回答"谁买了什么"，但经营要回答的是：
  · 这一轮卖了多少货、多少钱
  · 哪些商品卖爆了、哪些压货了
  · 报了多少单、实际收了多少、缺了多少
  · 拉了多少新人、留住了多少老客
  · **这一轮比上一轮好还是差**

→ 所以台账是**一轮一行的经营快照**，横向可比、纵向可追。
→ 它是老板娘的"周会材料"和"下次选品依据"。

Author: groupon module
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, date
from pathlib import Path

from customers import CustomerBase, churn_report, top_products
from orders import OrderLedger

DB_DIR = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon")
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "ledger.sqlite"


@dataclass
class RoundLedger:
    """一轮团购的经营快照。"""
    batch_id: str
    round_no: int = 0                 # 第几轮
    post_id: str = ""                 # 对应的开团消息指纹
    brand: str = ""
    date: str = ""                    # 开团日期
    deadline: str = ""                # 截单时间
    pickup: str = ""                  # 取货时间
    items: list[dict] = field(default_factory=list)   # 本轮商品（价/量/售出）
    order_count: int = 0              # 报数条数
    buyer_count: int = 0              # 下单人数（会话级）
    amount: float = 0.0               # 估算销售额（只含按斤计价的）
    estimated_items: list[str] = field(default_factory=list)  # 按只/片计价、金额未估的
    issues: list[dict] = field(default_factory=list)  # 本轮文案问题
    copy_used: str = ""               # 实际发出的文案
    created_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class BusinessLedger:
    """经营台账（SQLite）。"""

    def __init__(self, db_path: Path = DB_PATH):
        self.db = db_path
        self.init_db()

    def init_db(self) -> None:
        con = sqlite3.connect(self.db)
        with con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS rounds (
                    id TEXT PRIMARY KEY,
                    round_no INTEGER,
                    post_id TEXT,
                    brand TEXT,
                    date TEXT,
                    deadline TEXT,
                    pickup TEXT,
                    items TEXT,
                    order_count INTEGER,
                    buyer_count INTEGER,
                    amount REAL,
                    estimated_items TEXT DEFAULT '[]',
                    issues TEXT,
                    copy_used TEXT,
                    created_at TEXT
                )""")
        con.close()

    # ── 写入 ────────────────────────────────────────────────────
    def save(self, r: RoundLedger) -> RoundLedger:
        if not r.created_at:
            r.created_at = datetime.now().isoformat(timespec="seconds")
        if not r.round_no:
            con = sqlite3.connect(self.db)
            n = con.execute("SELECT COUNT(*) FROM rounds").fetchone()[0]
            con.close()
            r.round_no = n + 1
        con = sqlite3.connect(self.db)
        with con:
            con.execute(
                "INSERT OR REPLACE INTO rounds "
                "(id,round_no,post_id,brand,date,deadline,pickup,items,"
                " order_count,buyer_count,amount,estimated_items,issues,"
                "copy_used,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r.batch_id, r.round_no, r.post_id, r.brand, r.date,
                 r.deadline, r.pickup,
                 json.dumps(r.items, ensure_ascii=False),
                 r.order_count, r.buyer_count, r.amount,
                 json.dumps(r.estimated_items, ensure_ascii=False),
                 json.dumps(r.issues, ensure_ascii=False),
                 r.copy_used, r.created_at))
        con.close()
        return r

    # ── 读取 ────────────────────────────────────────────────────
    def rounds(self) -> list[RoundLedger]:
        con = sqlite3.connect(self.db)
        rows = con.execute(
            "SELECT id,round_no,post_id,brand,date,deadline,pickup,items,"
            "order_count,buyer_count,amount,estimated_items,issues,"
            "copy_used,created_at FROM rounds ORDER BY round_no").fetchall()
        con.close()
        out = []
        for r in rows:
            out.append(RoundLedger(
                batch_id=r[0], round_no=r[1], post_id=r[2], brand=r[3],
                date=r[4], deadline=r[5], pickup=r[6],
                items=json.loads(r[7] or "[]"),
                order_count=r[8], buyer_count=r[9], amount=r[10],
                estimated_items=json.loads(r[11] or "[]"),
                issues=json.loads(r[12] or "[]"),
                copy_used=r[13], created_at=r[14]))
        return out

    def latest(self) -> RoundLedger | None:
        rs = self.rounds()
        return rs[-1] if rs else None


# ═════════════════════════════════════════════════════════════════════
# 对比与诊断
# ═════════════════════════════════════════════════════════════════════
def compare_rounds(a: RoundLedger, b: RoundLedger) -> dict:
    """
    两轮对比 —— 回答"这一轮比上一轮好还是差，好在哪"。

    ⛔ **对比要给「差在哪」的定位，不只是数字**
    只给 GMV 涨了 12% 没用，老板娘要知道**为什么涨、为什么跌**。
    """
    out = {
        "amount": {"prev": round(a.amount, 2), "curr": round(b.amount, 2),
                   "delta": round(b.amount - a.amount, 2),
                   "pct": round((b.amount - a.amount) / a.amount, 3)
                   if a.amount else None},
        "buyers": {"prev": a.buyer_count, "curr": b.buyer_count,
                   "delta": b.buyer_count - a.buyer_count},
        "orders": {"prev": a.order_count, "curr": b.order_count,
                   "delta": b.order_count - a.order_count},
    }
    # 商品维度：新增 / 消失 / 变化
    def m(items):
        return {i.get("name", ""): i for i in items}
    ma, mb = m(a.items), m(b.items)
    added = [k for k in mb if k not in ma]
    removed = [k for k in ma if k not in mb]
    changed = []
    for k in set(ma) & set(mb):
        qa = ma[k].get("sold", 0) or 0
        qb = mb[k].get("sold", 0) or 0
        if qa != qb:
            changed.append({"name": k, "prev": qa, "curr": qb,
                            "delta": round(qb - qa, 2)})
    out["items"] = {"added": added, "removed": removed,
                    "changed": sorted(changed, key=lambda x: -abs(x["delta"]))}
    return out


def diagnose_round(r: RoundLedger) -> list[dict]:
    """
    单轮诊断 —— 找出这一轮的经营问题。

    ⛔ **诊断必须指向"下一步做什么"，不是"哪里不好看"**
    """
    out = []
    # 1. 文案问题
    blockers = [i for i in r.issues if i.get("level") == "blocker"]
    if blockers:
        out.append({
            "severity": "high",
            "issue": f"文案有 {len(blockers)} 个严重问题",
            "detail": "；".join(i.get("title", "") for i in blockers[:3]),
            "action": "发之前先把这些问题改掉 —— 价格/日期写错一次，"
                      "赔的钱比一天赚的多。",
        })
    # 2. 报数格式覆盖
    if r.order_count == 0 and r.buyer_count == 0:
        out.append({
            "severity": "high",
            "issue": "这一轮没有任何报数记录",
            "detail": "可能是群友没看到，也可能是工具没采集到",
            "action": "先确认采集窗口是否开着、微信是否切到群里。",
        })
    # 3. 单品集中度
    sold = [(i.get("name", ""), i.get("sold", 0) or 0) for i in r.items]
    sold = [(n, q) for n, q in sold if q > 0]
    if sold:
        total_q = sum(q for _, q in sold)
        top_n, top_q = max(sold, key=lambda x: x[1])
        ratio = top_q / total_q if total_q else 0
        if ratio > 0.6 and len(sold) > 1:
            out.append({
                "severity": "medium",
                "issue": f"「{top_n}」占了 {ratio:.0%} 的量",
                "detail": f"共 {len(sold)} 个商品有销量，其余基本没动",
                "action": "下次可以把没动的商品撤下来，把位置留给卖得动的，"
                          "群里消息短了转化反而高。",
            })
    # 3.5 缺重量换算 → 金额算不出
    if r.estimated_items:
        out.append({
            "severity": "medium",
            "issue": f"{len(r.estimated_items)} 个商品缺重量换算，金额算不出",
            "detail": "、".join(r.estimated_items[:6]),
            "action": ("这些是按「只/片」报的，但价格是按「斤」写的。"
                       "补一个换算（一只/一片大概几斤），金额和客单价才能算出来"
                       "—— 否则经营数据只能看个大概。"),
        })

    # 4. 零销量商品
    dead = [i.get("name", "") for i in r.items
            if not (i.get("sold", 0) or 0)]
    if dead and len(dead) >= 2:
        out.append({
            "severity": "medium",
            "issue": f"{len(dead)} 个商品一单都没卖",
            "detail": "、".join(dead[:5]),
            "action": "这几款要么价格没打透，要么本来就不是群友要的。"
                      "连续两轮零销就该停掉，别占位置。",
        })
    # 5. 客单过低
    # ⚠️⛔ **有未估金额时不能下这个结论**（2026-11-23 实测踩到）
    #    "鸡 7 只" 没估钱 → 客单价算成 9.53 元 → 误判"客单价太低，要涨价"
    #    → 实际真实客单约 15-18 元 → **错误决策**
    if r.buyer_count and r.amount > 0 and not r.estimated_items:
        aov = r.amount / r.buyer_count
        if aov < 30:
            out.append({
                "severity": "medium",
                "issue": f"客单价只有 {aov:.0f} 元",
                "detail": "平均每单金额偏低",
                "action": "试试「凑单」：报 2 件以上送小菜/给下次返券，"
                          "比直接涨价容易做。",
            })
    return out


# ═════════════════════════════════════════════════════════════════════
# 报告
# ═════════════════════════════════════════════════════════════════════
def round_report(r: RoundLedger, diag: list[dict] | None = None) -> str:
    """单轮经营报告（Markdown）。"""
    L = []
    L.append(f"# 第 {r.round_no} 轮经营报告 · {r.date or r.created_at[:10]}")
    L.append("")
    L.append("## 一、本轮结果")
    L.append("")
    L.append(f"- **下单人数**：{r.buyer_count} 人")
    L.append(f"- **报数条数**：{r.order_count} 条")
    L.append(f"- **估算销售额**：{r.amount:.2f} 元"
             + ("（**仅含按斤计价的商品**）" if r.estimated_items else ""))
    if r.estimated_items:
        L.append(f"  - ⚠️ 以下按「只/片」计价，金额未估（需人工折算）："
                 f"{'、'.join(r.estimated_items)}")
        L.append(f"  - 所以**客单价和销售额都偏低**，别拿它做涨价决策")
    if r.buyer_count and r.amount:
        L.append(f"- **客单价**：{r.amount / r.buyer_count:.2f} 元"
                 + ("（偏低，见上）" if r.estimated_items else ""))
    elif r.buyer_count:
        L.append("- **客单价**：算不出（缺重量换算，见上）")
    L.append("")
    if r.items:
        L.append("### 商品明细")
        L.append("")
        L.append("| 商品 | 单价 | 已报数量 |")
        L.append("|---|---|---|")
        for i in r.items:
            L.append(f"| {i.get('name','')} | {i.get('price','')} {i.get('unit','')} "
                     f"| {i.get('sold', 0):g} {i.get('sold_unit','')} |")
        L.append("")
    if diag:
        L.append("## 二、诊断与下一步")
        L.append("")
        for d in diag:
            icon = {"high": "🔴", "medium": "🟠", "low": "🟡"}.get(
                d.get("severity"), "🟡")
            L.append(f"### {icon} {d['issue']}")
            L.append(f"- 详情：{d['detail']}")
            L.append(f"- **下一步**：{d['action']}")
            L.append("")
    return "\n".join(L)


def business_digest(rounds: list[RoundLedger],
                    churn: dict | None = None) -> str:
    """经营总览（多轮）。"""
    L = []
    L.append("# 团购群经营总览")
    L.append("")
    if not rounds:
        L.append("（还没有数据）")
        return "\n".join(L)

    total_amt = sum(r.amount for r in rounds)
    total_buyers = sum(r.buyer_count for r in rounds)
    L.append(f"- **累计轮次**：{len(rounds)} 轮")
    L.append(f"- **累计估算销售额**：{total_amt:.2f} 元")
    L.append(f"- **累计下单人次**：{total_buyers}")
    if total_buyers:
        L.append(f"- **平均客单价**：{total_amt / total_buyers:.2f} 元")
    L.append("")

    L.append("## 逐轮趋势")
    L.append("")
    L.append("| 轮次 | 日期 | 下单人数 | 报数 | 销售额 | 文案问题 |")
    L.append("|---|---|---|---|---|---|")
    for r in rounds:
        blockers = len([i for i in r.issues if i.get("level") == "blocker"])
        L.append(f"| {r.round_no} | {r.date or r.created_at[:10]} "
                 f"| {r.buyer_count} | {r.order_count} | {r.amount:.2f} "
                 f"| {blockers} 个严重 |")
    L.append("")

    if churn:
        L.append("## 客户结构")
        L.append("")
        L.append(f"- 客户总数：**{churn['total_buyers']}**")
        L.append(f"- 核心客贡献占比：**{churn['core_amount_ratio']:.0%}**")
        L.append(f"- 复购率：**{churn['repeat_ratio']:.0%}**")
        L.append("")
        L.append("> ⚠️ 客户身份是**概率合并**的（微信 4.x 拿不到发送者），"
                 "复购率会**偏低**——宁可少召回，不要打扰错人。")
        L.append("")
        L.append("| 分层 | 人数 |")
        L.append("|---|---|")
        for k, v in churn.get("segments", {}).items():
            L.append(f"| {k} | {v} |")
        L.append("")
        if churn.get("at_risk"):
            L.append(f"### 🔴 流失预警（{len(churn['at_risk'])} 人）")
            L.append("")
            for a in churn["at_risk"][:10]:
                L.append(f"- {a['buyer_id']}（买过 {a['orders']} 轮，"
                         f"{a['amount']:.0f} 元，{a['last_seen'][:10]}）")
            L.append("")
    return "\n".join(L)


if __name__ == "__main__":
    led = BusinessLedger()
    rs = led.rounds()
    print(f"台账轮次：{len(rs)}")
    if rs:
        print(round_report(rs[-1], diagnose_round(rs[-1])))
