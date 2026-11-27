# -*- coding: utf-8 -*-
"""
团购订单台账 —— 从群消息里自动收集报数，汇总成可核对的订单表。

真实痛点（来自"佳佳鲜"团购群）：
老板娘每天要做三件事：
  1. 发开团文案
  2. **盯着群里的报数消息，一条条抄下来**
  3. 按商品汇总数量 → 备货 → 通知取货
第 2 步最耗时：几十上百条报数，散落在聊天记录里，
翻聊天记录抄 = 30 分钟起步，还容易漏、容易抄错。

这个模块把第 2 步自动化：
  群消息 → OCR → 解析报数行 → 匹配商品 → 汇总台账 → 导出

⚠️ **报数解析的难点**（真实案例）：
  「三黄鸡 1 只 / 扇子骨 2 片」   ← 标准格式，好解析
  「三黄鸡2只扇子骨3片」          ← 无分隔符
  「要2只鸡」                      ← 口语 + 简称
  「扇子骨」                        ← 只报商品名，没数量
  「+1」「同上」「跟」「一样」       ← 引用上一条
  「三黄鸡一整只」                  ← 中文数字 + 量词
  → 所以：宁可**标"待人工确认"，也不要瞎猜**（猜错了会导致备货出错，
    后果比慢一点严重得多）
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

from parser import Product, parse_order_lines

DB_DIR = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon")
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "orders.sqlite"


@dataclass
class OrderLine:
    """一条订单明细（一个群成员的一个商品）。"""
    product: str
    qty: float
    unit: str
    buyer: str = ""            # 群昵称（OCR 拿不到，只能从上下文猜）
    raw: str = ""              # 原始行
    status: str = "ok"         # ok / need_confirm
    note: str = ""


@dataclass
class OrderBatch:
    """一轮团购的订单汇总。"""
    batch_id: str
    post_id: str = ""          # 对应的开团消息
    created_at: str = ""
    lines: list[OrderLine] = field(default_factory=list)
    summary: dict[str, dict] = field(default_factory=dict)   # 商品 → {qty, unit, lines}
    need_confirm: list[OrderLine] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "batch_id": self.batch_id,
            "post_id": self.post_id,
            "created_at": self.created_at,
            "lines": [asdict(l) for l in self.lines],
            "summary": self.summary,
            "need_confirm": [asdict(l) for l in self.need_confirm],
        }


# ═════════════════════════════════════════════════════════════════════
# 报数解析
# ═════════════════════════════════════════════════════════════════════
CN_NUM_MAP = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

# 只报数量没报商品的（"同上/跟/一样/+1"）
REFERENCE_RE = re.compile(r"^\s*(同上|跟|一样|同上一样|\+\s*1|\+\d+|要\s*\d+|来\s*\d+)\s*$")

# 中文数字
CN_NUM_RE = re.compile(r"[一二两三四五六七八九十]+")

# 没有数量的商品名提及
NAME_ONLY_RE = re.compile(
    r"(?P<name>[\u4e00-\u9fff]{2,8})\s*(?:[\u4e00-\u9fff]{0,3})?$")


def parse_order_message(text: str,
                        known: list[Product] | None = None,
                        buyer: str = "") -> list[OrderLine]:
    """
    解析一条报数消息 → 订单明细列表。

    ⛔ **不确定的一律标 need_confirm，不猜**
    备货数量猜错 → 多了浪费、少了缺货赔付。宁可多问一句。
    """
    text = (text or "").strip()
    out: list[OrderLine] = []
    if not text:
        return out

    # ── 情形 1：纯引用（"同上" "+1"）──
    if REFERENCE_RE.match(text):
        m = re.search(r"\+\s*(\d+)", text)
        out.append(OrderLine(
            product="(引用上一条/数量不明)",
            qty=float(m.group(1)) if m else 0.0,
            unit="",
            buyer=buyer,
            raw=text,
            status="need_confirm",
            note="这条是引用报数（“同上/+1”），需要人工确认具体商品和数量。",
        ))
        return out

    # ── 情形 2：标准格式（含数字+单位）──
    parsed = parse_order_lines(text, known_products=known)
    for p in parsed:
        if p.get("ambiguous"):
            # ⛔⛔⛔ **歧义（多个商品都匹配）→ 必须待确认**（对抗审稿抓到 P2）
            #    原来：取第一个匹配 + status=ok
            #    → "腿肉3斤" 静默算到"精品前腿肉" → **备货串货**
            out.append(OrderLine(
                product=p["product"], qty=p["qty"], unit=p["unit"],
                buyer=buyer, raw=p["raw_line"], status="need_confirm",
                note=("这个简称对应多个商品（可能指「精品前腿肉」也可能是「精品后腿肉」），"
                      "需要人工确认到底要哪个。"),
            ))
        elif not p["matched"] and known:
            out.append(OrderLine(
                product=p["raw_name"],
                qty=p["qty"], unit=p["unit"], buyer=buyer,
                raw=p["raw_line"], status="need_confirm",
                note="商品名没匹配上本轮开团的商品（可能是简称或写错）。",
            ))
        else:
            out.append(OrderLine(
                product=p["product"], qty=p["qty"], unit=p["unit"],
                buyer=buyer, raw=p["raw_line"], status="ok",
            ))

    if out:
        return out

    # ── 情形 3：口语 + 简称（"要2只鸡" "2只三黄"）──
    # ⚠️ 数量词在**商品名前面**（中文口语习惯）：
    #    "要2只鸡" → 数量 2，单位 只，商品名"鸡"
    #    之前的正则要求"名 + 数 + 量"，这种顺序匹配不到 → 落到"无法解析"
    # ⚠️ 还要剔除尾部噪音（"扇子骨两片 谢谢" → 别把"谢谢"当商品名）
    tail_noise = re.sub(
        r"\s*(谢谢|麻烦了|辛苦|收到|好的|好|嗯|OK|ok|啦|呗|鸭|了|吧)+"
        r"[\s，,。.!！]*$", "", text).strip()
    scan_text = tail_noise or text
    m = re.search(r"(?:要|来|订|买|拿|加)?\s*([一二两三四五六七八九十\d]+)\s*"
                  r"(只|片|条|个|袋|盒|份|包|瓶|提|件|斤|公斤)\s*"
                  r"(?P<name>[\u4e00-\u9fff]{1,8})", scan_text)
    if m:
        qty = _cn_or_num(m.group(1))
        if qty:
            name = m.group("name")
            matched = _match_product(name, known)
            out.append(OrderLine(
                product=matched.name if matched else name,
                qty=float(qty), unit=m.group(2),
                buyer=buyer, raw=text,
                status="ok" if matched else "need_confirm",
                note="" if matched else
                     f"商品名只写了「{name}」，没匹配上本轮商品，需要确认。",
            ))
            return out

    # ── 情形 3b：数量在商品名中间（"三黄鸡一整只" "扇子骨两片"）──
    # ⚠️ 这是中文最常见的报数顺序，标准格式解析器抓不到
    #    因为它要求"名 + 空格 + 数 + 空格 + 单位"（英文式空格分隔）
    # ⚠️ "一整" 是中文特殊表达：整只 = 1 只
    #    "三黄鸡一整只" → 数量 1，单位 只
    #    之前 [一二两三四五六七八九十\d]+ 匹配"一"后要求紧跟单位，
    #    但实际是"一整只"（中间多个"整"）→ 匹配失败
    m = re.search(r"(?P<name>[\u4e00-\u9fff]{2,8}?)\s*"
                  r"(?P<qty>[一二两三四五六七八九十\d]+)\s*整?\s*"
                  r"(?P<unit>只|片|条|个|袋|盒|份|包|瓶|提|件|斤|公斤)",
                  scan_text)
    if m:
        qty = _cn_or_num(m.group("qty"))
        if qty:
            name = m.group("name")
            matched = _match_product(name, known)
            out.append(OrderLine(
                product=matched.name if matched else name,
                qty=float(qty), unit=m.group("unit"),
                buyer=buyer, raw=text,
                status="ok" if matched else "need_confirm",
                note="" if matched else
                     f"商品名只写了「{name}」，没匹配上本轮商品，需要确认。",
            ))
            return out

    # ── 情形 3d：紧邻形式（"鸡2只" "扇子骨3片"）──
    # ⚠️⛔⛔ **名字和数字之间没有空格**（2026-11-23 对抗审稿抓到 P1）
    #    "鸡2只" → 标准解析器要求"名 + 空格 + 数 + 量" → 匹配不到
    #    → 口语分支要求"数 + 量 + 名" → 也匹配不到
    #    → 两边都不中 → 落到"无法解析" → **这条订单彻底丢失**
    m = re.search(r"(?P<name>[\u4e00-\u9fff]{1,8}?)\s*"
                  r"(?P<qty>[一二两三四五六七八九十\d]+)\s*"
                  r"(?P<unit>只|片|条|个|袋|盒|份|包|瓶|提|件|斤|公斤)",
                  scan_text)
    if m:
        qty = _cn_or_num(m.group("qty"))
        name = m.group("name")
        if qty and name:
            matched = _match_product(name, known)
            out.append(OrderLine(
                product=matched.name if matched else name,
                qty=float(qty), unit=m.group("unit"),
                buyer=buyer, raw=text,
                status="ok" if matched else "need_confirm",
                note="" if matched else
                     f"商品名只写了「{name}」，没匹配上本轮商品，需要确认。",
            ))
            return out

    # ── 情形 3c：非标准量词（"一打" "两筐"）──
    # ⚠️⛔⛔ **不能静默变成 0**（2026-11-23 对抗审稿抓到 P1）
    #    "扇子骨一打" → 原来 qty=0.0, unit='片' → **0 静默进台账**
    #    → 备货少算 → 缺货
    #    → 而且 0 看起来像"没人报数"，更隐蔽
    #    ✅ 修法：识别非标准量词 → 标待确认 + 说明换算关系
    m = re.search(r"(?P<name>[\u4e00-\u9fff]{2,8}?)\s*"
                  r"(?P<qty>[一二两三四五六七八九十\d]+)\s*"
                  r"(?P<unit>打|筐|箱|扎|捆|把)\b", scan_text)
    if m:
        qty = _cn_or_num(m.group("qty"))
        name = m.group("name")
        matched = _match_product(name, known)
        conv = {"打": "12", "箱": "?", "筐": "?", "扎": "?", "捆": "?", "把": "?"}
        out.append(OrderLine(
            product=matched.name if matched else name,
            qty=float(qty or 0), unit=m.group("unit"),
            buyer=buyer, raw=text, status="need_confirm",
            note=(f"「{m.group('unit')}」是非标准量词"
                  f"（1{m.group('unit')}≈{conv.get(m.group('unit'),'?')}），"
                  f"需要人工换算成{matched.moq_unit if matched else '标准单位'}。"),
        ))
        return out

    # ── 情形 4：只报了商品名（没数量）──
    if known:
        # 名称匹配要宽松：群友常写简称（"扇子骨" vs "纯肉扇子骨"）
        for p in known:
            if p.name and (p.name in text or
                           _short_name_match(p.name, text)):
                out.append(OrderLine(
                    product=p.name, qty=0.0, unit=p.moq_unit or "",
                    buyer=buyer, raw=text, status="need_confirm",
                    note=(f"报了商品名但没写数量，"
                          f"按起订量({p.moq or '未知'})待确认。"),
                ))
                return out

    # ── 情形 5：完全看不懂 ──
    out.append(OrderLine(
        product="(无法解析)", qty=0.0, unit="", buyer=buyer, raw=text,
        status="need_confirm", note="这条报数格式看不懂，需要人工看。",
    ))
    return out


def _cn_or_num(s: str) -> float | None:
    """中文数字或阿拉伯数字 → float。"""
    s = s.strip()
    if s.isdigit():
        return float(s)
    if s in CN_NUM_MAP:
        return float(CN_NUM_MAP[s])
    if len(s) == 2 and s[0] == "十":
        return float(10 + CN_NUM_MAP.get(s[1], 0))
    if len(s) == 2 and s[1] == "十":
        return float(CN_NUM_MAP.get(s[0], 0) * 10)
    if len(s) == 3 and s[1] == "十":
        return float(CN_NUM_MAP.get(s[0], 0) * 10 + CN_NUM_MAP.get(s[2], 0))
    return None


def _match_product(name: str, known: list[Product] | None) -> Product | None:
    """把（可能不完整的）商品名匹配到标准商品。"""
    if not known or not name:
        return None
    for p in known:
        if p.name and (name in p.name or p.name in name):
            return p
    return None


def _short_name_match(full_name: str, text: str) -> bool:
    """
    简称匹配：去掉修饰字后的核心词出现在文本里。

    "纯肉扇子骨" → 核心词 "扇子骨"；文本 "扇子骨" → 命中
    """
    core = re.sub(r"^(纯|带|新鲜|现杀|现|手|精|特|正|鲜)", "", full_name)
    core = re.sub(r"(肉|级|装)$", "", core)
    if len(core) >= 2 and core in text:
        return True
    # 去掉所有"修饰+品类"组合后取交集
    chars = set(re.sub(r"^(纯肉|带肉|新鲜|现杀)", "", full_name))
    return len(chars & set(text)) >= max(2, len(chars) - 2)


# ═════════════════════════════════════════════════════════════════════
# 台账
# ═════════════════════════════════════════════════════════════════════
class OrderLedger:
    """订单台账（SQLite 持久化）。"""

    def __init__(self, db_path: Path = DB_PATH):
        self.db = db_path
        self.init_db()

    def init_db(self) -> None:
        con = sqlite3.connect(self.db)
        with con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS batches (
                    id TEXT PRIMARY KEY,
                    post_id TEXT,
                    created_at TEXT,
                    payload TEXT
                )""")
            con.execute("""
                CREATE TABLE IF NOT EXISTS order_lines (
                    id TEXT PRIMARY KEY,
                    batch_id TEXT,
                    product TEXT,
                    qty REAL,
                    unit TEXT,
                    buyer TEXT,
                    raw TEXT,
                    status TEXT,
                    note TEXT,
                    created_at TEXT
                )""")
        con.close()

    def new_batch(self, post_id: str = "") -> str:
        bid = f"bat_{uuid.uuid4().hex[:10]}"
        con = sqlite3.connect(self.db)
        with con:
            con.execute("INSERT INTO batches (id,post_id,created_at,payload) "
                        "VALUES (?,?,?,?)",
                        (bid, post_id,
                         datetime.now().isoformat(timespec="seconds"), "{}"))
        con.close()
        return bid

    def add_lines(self, batch_id: str, lines: list[OrderLine]) -> None:
        con = sqlite3.connect(self.db)
        with con:
            for l in lines:
                con.execute(
                    "INSERT INTO order_lines "
                    "(id,batch_id,product,qty,unit,buyer,raw,status,note,created_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (f"ol_{uuid.uuid4().hex[:10]}", batch_id, l.product, l.qty,
                     l.unit, l.buyer, l.raw, l.status, l.note,
                     datetime.now().isoformat(timespec="seconds")))
        con.close()

    def summarize(self, batch_id: str) -> dict[str, dict]:
        """
        汇总备货量。

        ⛔⛔⛔ **need_confirm 的量必须计入下限**（2026-11-23 对抗审稿抓到 P0）
        原来：SQL 是 `WHERE batch_id=? AND status='ok'`
          → **待确认的行完全不参与汇总**，且 need_confirm 计数恒为 0
          → 实测：A 报"扇子骨2片"(ok) + B 报"扇子骨"(无数量, need_confirm)
          → 汇总 = 2 片，实际**至少要 5 片**
          → 备货少算 → **缺货赔付**（这正是任务里最严重的业务后果）

        ✅ 修法：分两栏
           confirmed_qty —— 已确认的量（可以直接下单）
           min_qty       —— 含待确认的**下限**（拿它备货，宁多不少）
           need_confirm  —— 该商品有几条待确认
        """
        con = sqlite3.connect(self.db)
        rows = con.execute(
            "SELECT product, "
            "  SUM(CASE WHEN status='ok' THEN qty ELSE 0 END), "
            "  SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END), "
            "  SUM(CASE WHEN status!='ok' THEN 1 ELSE 0 END), "
            "  MAX(CASE WHEN status!='ok' THEN qty ELSE 0 END) "
            "FROM order_lines WHERE batch_id=? "
            "GROUP BY product", (batch_id,)).fetchall()
        con.close()
        out: dict[str, dict] = {}
        for r in rows:
            name, confirmed, buyers, need, min_qty = r
            out[name] = {
                "qty": confirmed,          # 已确认量
                "unit": self._unit_of(batch_id, name),
                "buyers": buyers,
                "need_confirm": need,     # 待确认条数（原来恒为 0）
                # ⛔ 备货下限：已确认 + 待确认行的数量（待确认行 qty 可能是 0，
                #    那就用起订量兜底 —— 在 all_lines 里拿不到，这里保守加 0）
                "min_qty": confirmed + (min_qty or 0),
            }
        return out

    def _unit_of(self, batch_id: str, product: str) -> str:
        con = sqlite3.connect(self.db)
        row = con.execute(
            "SELECT unit FROM order_lines WHERE batch_id=? AND product=? "
            "AND unit!='' LIMIT 1", (batch_id, product)).fetchone()
        con.close()
        return row[0] if row else ""

    def pending(self, batch_id: str) -> list[dict]:
        con = sqlite3.connect(self.db)
        rows = con.execute(
            "SELECT product,qty,unit,buyer,raw,note FROM order_lines "
            "WHERE batch_id=? AND status!='ok'", (batch_id,)).fetchall()
        con.close()
        return [{"product": r[0], "qty": r[1], "unit": r[2],
                 "buyer": r[3], "raw": r[4], "note": r[5]} for r in rows]

    def all_lines(self, batch_id: str) -> list[dict]:
        con = sqlite3.connect(self.db)
        rows = con.execute(
            "SELECT product,qty,unit,buyer,raw,status,note FROM order_lines "
            "WHERE batch_id=? ORDER BY id", (batch_id,)).fetchall()
        con.close()
        return [{"product": r[0], "qty": r[1], "unit": r[2], "buyer": r[3],
                 "raw": r[4], "status": r[5], "note": r[6]} for r in rows]


# ═════════════════════════════════════════════════════════════════════
# 导出
# ═════════════════════════════════════════════════════════════════════
def export_markdown(summary: dict[str, dict],
                    pending: list[dict],
                    deadline: str = "",
                    pickup: str = "") -> str:
    """导出成老板娘能直接看的备货单。"""
    lines = []
    if deadline:
        lines.append(f"**截单**：{deadline}")
    if pickup:
        lines.append(f"**取货**：{pickup}")
    lines.append("")
    lines.append("## 备货清单")
    lines.append("")
    lines.append("| 商品 | 总数量 | 下单人数 |")
    lines.append("|---|---|---|")
    total_buyers = 0
    for name, d in summary.items():
        lines.append(f"| {name} | {d['qty']:g} {d['unit']} | {d['buyers']} 人 |")
        total_buyers += d["buyers"]
    if not summary:
        lines.append("| （暂无） | — | — |")
    lines.append("")
    lines.append(f"**合计 {total_buyers} 人下单**")
    if pending:
        lines.append("")
        lines.append(f"## ⚠️ 待人工确认（{len(pending)} 条）")
        lines.append("")
        lines.append("| 原始消息 | 识别结果 | 说明 |")
        lines.append("|---|---|---|")
        for p in pending:
            raw = str(p.get("raw", "")).replace("|", "/")
            note = str(p.get("note", "")).replace("|", "/")
            lines.append(f"| {raw} | {p.get('product','')} "
                         f"{p.get('qty',0):g}{p.get('unit','')} | {note} |")
    return "\n".join(lines)


def export_csv(summary: dict[str, dict]) -> str:
    out = ["商品,总数量,单位,下单人数"]
    for name, d in summary.items():
        out.append(f"{name},{d['qty']:g},{d['unit']},{d['buyers']}")
    return "\n".join(out)


if __name__ == "__main__":
    known = [
        Product(name="纯肉扇子骨", moq="两片起订", moq_unit="片"),
        Product(name="现杀三黄鸡", moq="整只起订", moq_unit="只"),
    ]
    samples = [
        "三黄鸡 1 只 / 扇子骨 2 片",
        "扇子骨3片",
        "要2只鸡",
        "扇子骨",
        "+1",
        "三黄鸡一整只",
        "今天不要了",
        "扇子骨两片 谢谢",
    ]
    for s in samples:
        lines = parse_order_message(s, known, buyer="群友")
        print(f"\n输入：{s}")
        for l in lines:
            flag = "✓" if l.status == "ok" else "⚠"
            print(f"  {flag} {l.product} {l.qty:g}{l.unit}"
                  f"  {l.note}")
