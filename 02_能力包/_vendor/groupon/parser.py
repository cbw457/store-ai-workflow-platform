# -*- coding: utf-8 -*-
"""
团购文案解析器 —— 把老板娘手打的群消息解析成结构化商品数据。

设计原则（来自「团购群运营」真实踩坑）：
1. **结构化靠正则，不靠 LLM** —— 数字（价格/限购/时间）必须 100% 可溯源，
   LLM 参与解析就一定会偶发改数字（ADR-025 的核心风险）。
2. **价格必须能对上单位** —— "7.49 元/斤" 和 "7.9" 要能区分是否含单位。
3. **商品名与报价必须成对** —— 群消息里"商品→价格"经常是多行 emoji 编号，
   按编号块切分，不要按行切。
4. **原文必须保留** —— 每个字段都要能追溯回原文片段，供人工核对。

Author: groupon module
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, asdict
from typing import Any


# ═════════════════════════════════════════════════════════════════════
# 数据结构
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Product:
    """一个团购商品。"""
    name: str                      # 商品名（规范化）
    raw_name: str = ""             # 原文里的名字
    price: float | None = None     # 单价（数字）
    unit: str = ""                 # 单位：元/斤
    moq: str = ""                  # 起订量描述：两片起订 / 整只起订
    moq_qty: float | None = None   # 起订数量（可解析时）
    moq_unit: str = ""             # 起订单位：片 / 只
    limit: str = ""                # 限购：限购30斤 / 进群专享
    limit_qty: float | None = None
    limit_unit: str = ""
    desc: str = ""                 # 卖点描述
    recipe: str = ""               # 推荐做法
    index: int = 0                 # 在原文中的序号
    source_text: str = ""          # 原文片段（追溯用）
    # ⛔ **重量换算**（元/斤 → 元/只 的桥梁）
    #    扇子骨按「片」报数，但价格是「7.49 元/斤」
    #    → 一片 ≈ 0.4 斤 → 1 只鸡 ≈ 3.5 斤
    #    → 没有这个换算，金额永远算不出来，经营分析就是瞎猜
    #    → 换算值由**老板娘提供/确认**，工具不猜
    weight_per_unit: float | None = None   # 1 个该单位 ≈ 多少斤

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GrouponPost:
    """一条完整的开团消息。"""
    brand: str = ""                # 品牌名：佳佳鲜
    owner: str = ""                # 群主/发布人：芒果姐
    title: str = ""                # 主标题
    slogan: str = ""               # 副标题/口号
    products: list[Product] = field(default_factory=list)
    order_format: str = ""         # 报数格式说明
    order_examples: list[str] = field(default_factory=list)
    deadline_raw: str = ""         # 截单时间原文
    deadline: str = ""             # 规范化截单时间
    pickup_raw: str = ""           # 取货时间原文
    pickup: str = ""               # 规范化取货时间
    pickup_weekday: str = ""       # 取货星期
    after_sales: str = ""          # 售后说明（原文有则记）
    raw_text: str = ""             # 全文

    def to_dict(self) -> dict:
        d = asdict(self)
        d["products"] = [p.to_dict() for p in self.products]
        return d


# ═════════════════════════════════════════════════════════════════════
# 工具函数
# ═════════════════════════════════════════════════════════════════════
def normalize_text(s: str) -> str:
    """
    全角→半角，统一空白，去掉零宽字符。

    ⚠️⛔⛔ **但不能碰中文标点**（2026-11-23 实测踩到）
    NFKC 归一化会把中文全角标点也一起转成半角：
      "肉量厚实，适合红烧、卤制" → "肉量厚实,适合红烧、卤制"
    → 生成的文案发到群里，标点是英文逗号，**看着像没排版过的机器输出**
    → 老客户会觉得"这团购群不专业"

    修法：先做 NFKC，再把被误伤的中文标点**还原回去**。
    """
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\u200b", "").replace("\ufeff", "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+", " ", s)

    # 还原中文标点（NFKC 的副作用）
    # ⚠️ 只还原**出现在中文字符之间**的标点 —— 避免误伤价格小数点
    #    "7.49" 的点两边是数字 → 不动
    #    "厚实，适合" 的逗号右边是中文 → 还原
    s = re.sub(r"(?<=[\u4e00-\u9fff]),", "，", s)
    s = re.sub(r",(?=[\u4e00-\u9fff])", "，", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff]);", "；", s)
    s = re.sub(r";(?=[\u4e00-\u9fff])", "；", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff]):", "：", s)
    s = re.sub(r":(?=[\u4e00-\u9fff])", "：", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff])\?", "？", s)
    s = re.sub(r"\?(?=[\u4e00-\u9fff])", "？", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff])!", "！", s)
    s = re.sub(r"!(?=[\u4e00-\u9fff])", "！", s)
    return s.strip()


EMOJI_NUM = (r"[0-9]{1,2}️?⃣|①|②|③|④|⑤|⑥|⑦|⑧|⑨|⑩|"
             # ⛔🔟 必须支持（2026-11-23 对抗审稿抓到）
             #    第 10 个商品用 🔟 很常见（1️⃣~9️⃣ 之后自然想到 🔟）
             #    → 不认 → 从第 10 个商品起块切分失效 → 商品串行/丢失
             r"\U0001F51F")

# 价格：数字 + 可选空格 + 单位（必须带单位才算"有单位"）
PRICE_RE = re.compile(
    r"(?P<price>\d+(?:\.\d+)?)\s*(?:元|块|¥|￥)?\s*"
    r"(?P<unit>元)?\s*(?P<per>/\s*(?:斤|公斤|kg|克|g|只|条|个|袋|盒|份|包|瓶|提))?",
    re.IGNORECASE)

# 带单位的完整价格行： "7.49 元/斤"  "17.9元/斤"  "39.9元/斤"
PRICE_WITH_UNIT_RE = re.compile(
    r"(?P<price>\d+(?:\.\d+)?)\s*元\s*/\s*(?P<unit>斤|公斤|kg|克|g|只|条|个|袋|盒|份|包|瓶|提|件|支|罐)")

# 无单位裸数字（"7.9"）—— 属于危险信号，必须标注
PRICE_BARE_RE = re.compile(r"(?<![\d.])(?P<price>\d{1,3}\.\d{1,2})(?![\d/%])")

MOQ_RE = re.compile(
    r"(?P<qty>\d+|[一二三四五六七八九十两])\s*(?P<unit>片|只|条|个|袋|盒|份|包|瓶|提|件|支|斤|公斤|kg)\s*"
    r"起(?:订|拍|购)")

LIMIT_QTY_RE = re.compile(
    r"限(?:购|量|订)\s*(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>斤|公斤|kg|只|条|个|袋|盒|份|包|瓶|提|件|支)?")

LIMIT_FLAG_RE = re.compile(r"(进群专享|群内专享|专享价|限量|每人限购|每人限)")

# ⛔⛔⛔ **截单时间可能写在「时间前面」**（2026-11-23 对抗审稿抓到 P2）
#    老板娘常写「⏰今晚 9 点截单」「今晚9点截止」
#    原来：DEADLINE_RE 要求"截单"后面跟时间 → 这种写法匹配不到
#    → deadline_raw = '' → **截单时间整个丢失**
#    → 更糟：PICKUP_RE 的 `(.+?)` 跨行匹配，会把取货日期填进 deadline_raw
#    → 截单时间字段里装着取货日期 → 校验器拿错误的时间做判断
DEADLINE_RE = re.compile(
    r"(?:截单(?:时间)?|截止(?:时间)?|报名截止|下单截止)\s*[:：]?\s*(?P<time>.+?)(?:\n|$)")
# 「时间 + 截单/截止」的后置写法
DEADLINE_POST_RE = re.compile(
    r"(?P<time>[^\n]{0,20}?)\s*(?:截单|截止)(?:时间)?\s*$")

PICKUP_RE = re.compile(
    r"(?:取货(?:时间)?|自提(?:时间)?|提货(?:时间)?|到店时间)\s*[:：]?\s*(?P<time>.+?)(?:\n|$)")

WEEKDAY_RE = re.compile(r"[（(]?\s*(周|星期|礼拜)\s*([一二三四五六日天])\s*[)）]?")

# ⛔⛔ **价格类标签 —— 这些不是商品名**（2026-11-23 对抗审稿抓到）
#    单商品没写【】时，第一行是「💰群内专享价：7.49 元/斤」
#    → 截断后得到 name="群内专享价" → 商品名变成价格标签 → 订单统计全废
PRICE_LABELS = {
    "群内专享价", "专享价", "团购价", "售价", "单价", "价格", "现价",
    "活动价", "开团价", "福利价", "特价", "秒杀价", "到手价",
}

# 价格标签（可能带前缀修饰）
PRICE_LABEL_RE = re.compile(
    r"^(?:群内|进群|会员|新人|限时|今日|今日)?\s*"
    r"(?:专享价|团购价|售价|单价|价格|现价|活动价|开团价|福利价|特价|"
    r"秒杀价|到手价|原价|现价)$")

CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
          "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _num(s: str) -> float | None:
    if s is None:
        return None
    s = s.strip()
    if s in CN_NUM:
        return float(CN_NUM[s])
    try:
        return float(s)
    except ValueError:
        return None


# ═════════════════════════════════════════════════════════════════════
# 商品块切分
# ═════════════════════════════════════════════════════════════════════
def split_product_blocks(text: str) -> list[tuple[str, str]]:
    """
    把开团正文按「emoji 编号」切成商品块。

    返回 [(块文本, 序号)]。
    没有编号时退回按空行/换行切分（单商品情况）。

    ⛔ 坑：不能按"行"切——描述文字经常跨行（"肉量厚实，适合红烧、卤制、烤扇子骨"
    会被折成两行），按行切会把描述和下一个商品的价格混在一起。
    """
    lines = text.split("\n")
    blocks: list[tuple[str, str]] = []
    cur: list[str] = []
    cur_idx = ""

    pat = re.compile(rf"^\s*(?P<idx>{EMOJI_NUM})\s*(?P<rest>.*)$")
    has_number = any(pat.match(ln) for ln in lines)

    # ⛔⛔⛔ **无编号 → 走「商品名锚点」聚合**（2026-11-23 对抗审稿抓到 P0）
    #    原实测：无编号时整篇文案 **0 个商品**
    #    「【纯肉扇子骨】」单独一块（名字，无价格）→ 被过滤
    #    「⚠️两片起订/💰群内专享价：7.49 元/斤/肉量厚实」另一块（无名字）→ 被过滤
    #    → 工具直接"看不见"这条文案（老板娘手打/复制旧文案/只发一个商品时全中招）
    if not has_number:
        return _split_by_name_anchor(lines)

    for ln in lines:
        m = pat.match(ln)
        if m:
            if cur and any(l.strip() for l in cur):
                blocks.append(("\n".join(cur), cur_idx))
            cur = []
            cur_idx = m.group("idx")
            cur.append(m.group("rest"))
        else:
            if cur:
                cur.append(ln)
            elif ln.strip():
                # 编号之前的内容（标题/口号）单独成块
                blocks.append((ln, ""))
    if cur and any(l.strip() for l in cur):
        blocks.append(("\n".join(cur), cur_idx))

    # 过滤掉纯装饰行块（无实质内容）
    out = []
    for b, i in blocks:
        if len(b.strip()) > 3:
            out.append((b, i))
    return out


# 商品名行的判定：整行被【】包住，或整行是纯中文名（2-14 字）
NAME_LINE_RE = re.compile(r"^\s*(?:[✅❌🔥✓\s]*)"
                           r"(?:[【\[](?P<bracket>.+?)[】\]]|"
                           r"(?P<plain>[\u4e00-\u9fff]{2,14}))"
                           r"\s*$")

# 纯价格行（不算商品名行）
PRICE_ONLY_LINE_RE = re.compile(r"^\s*[\d.]+\s*元?\s*(?:/.*)?$")


def _split_by_name_anchor(lines: list[str]) -> list[tuple[str, str]]:
    """
    无 emoji 编号时，按「商品名行」锚点聚合商品块。

    ⛔⛔⛔ 这是对抗审稿抓到的 P0：**无编号时整篇商品全丢**
    实测：「【纯肉扇子骨】/ ⚠️两片起订 / 💰群内专享价：7.49 元/斤 / 肉量厚实」
    → 原来按行切 → 名字块无价格被丢、价格块无名字被丢 → products = []

    修法：把每个商品名行当锚点，它后面到下一个锚点之间的所有行都归它。
    """
    anchors: list[int] = []
    for i, ln in enumerate(lines):
        if NAME_LINE_RE.match(ln) and not PRICE_ONLY_LINE_RE.match(ln):
            anchors.append(i)
    if not anchors:
        return []

    blocks: list[tuple[str, str]] = []
    for k, start in enumerate(anchors):
        end = anchors[k + 1] if k + 1 < len(anchors) else len(lines)
        chunk = lines[start:end]
        # 尾部区块（报数/截单/取货）不属于任何商品 → 截掉
        cut = len(chunk)
        for j, cl in enumerate(chunk):
            if re.search(r"(报数|预定格式|截单时间|取货时间|到货通知)", cl):
                cut = j
                break
        chunk = chunk[:cut]
        if any(l.strip() for l in chunk):
            blocks.append(("\n".join(chunk), str(k + 1)))
    return blocks


def extract_name(block: str) -> str:
    """
    从商品块提取商品名：优先【】内的内容，其次第一行到价格前的文本。

    ⚠️⛔⛔ **必须排除「价格标签」被当成商品名**（2026-11-23 对抗审稿抓到）
    实测：单商品、且没写【】时，第一行是「💰群内专享价：7.49 元/斤」
      → 原来按"到第一个标记符为止"截断 → 得到 name="群内专享价"
      → **商品名变成一个价格标签** → 报数匹配不到 → 订单统计全废
      → 而且这个 name 会一路写进生成的文案，群里直接出现「【群内专享价】」
    """
    m = re.search(r"[【\[](.+?)[】\]]", block)
    if m:
        return m.group(1).strip()

    first = block.split("\n")[0].strip()
    first = re.sub(r"^[^\w一-鿿]+", "", first)          # 去开头符号
    first = re.split(r"[:：]|💰|⚠️|👉|✅|⏰|📍", first)[0]  # 到第一个标记符为止
    first = first.strip()

    # ⛔ 价格类标签不是商品名
    if not first or PRICE_LABEL_RE.match(first) or first in PRICE_LABELS:
        return ""
    return first


def parse_product_block(block: str, index: int) -> Product:
    """解析单个商品块。"""
    p = Product(name="", raw_name=extract_name(block), index=index)
    p.source_text = block.strip()

    # 价格：优先带单位的
    m = PRICE_WITH_UNIT_RE.search(block)
    if m:
        p.price = float(m.group("price"))
        p.unit = "元/" + m.group("unit")
    else:
        # 退化：找 "群内专享价：7.49" 这种无单位的
        m2 = re.search(r"(?:专享价|价|单价|售价|团购价)\s*[:：]?\s*"
                       r"(?P<price>\d+(?:\.\d+)?)\s*"
                       r"(?P<unit_word>元)?\s*(?:/\s*(?P<per>[\u4e00-\u9fffA-Za-z]{1,4}))?",
                       block)
        if m2:
            p.price = float(m2.group("price"))
            # ⛔⛔⛔ **计价单位的三态必须分清**（2026-11-23 对抗审稿抓到 P1 误报）
            #    原来：unit = "元" 当"未知"的哨兵值
            #    → 但「元」**本身是合法计价单位**（按只/份卖就是 39.9 元）
            #    → checker 看到 unit == "元" → 判"没写计价单位" → 报 blocker
            #    → 实测：牛肋条 39.9 元（真实海报就是这样）→ 天天假警报
            #
            #    ✅ 正确三态：
            #       "元/斤" → 原文写了「X 元 / 斤」
            #       "元"    → 原文写了「X 元」（**合法**，按只/份计价）
            #       ""      → 原文**只写了数字**，压根没提单位（真·未知）
            per = m2.group("per")
            if per:
                p.unit = f"元/{per}"
            elif m2.group("unit_word"):
                p.unit = "元"          # 明确写了"元"，是合法计价单位
            else:
                p.unit = ""            # 真·未知

    # 起订量 —— ⛔⛔ 必须**全块搜索**，不能只看开头
    #    原来：MOQ_RE.search(block) 在整块上搜，其实能搜到；
    #    但三黄鸡那行是「⚠️整只起订，肉质细嫩」—— "整只起订" 里「整」不是数字！
    #    → 正则只认 \d|一二三...十|两 → 「整只起订」匹配不到 → 起订量丢失
    #    修法：加「整/单/全」这类无量词前缀（表示"整份"），qty 记 1
    m = MOQ_RE.search(block)
    if m:
        p.moq_qty = _num(m.group("qty"))
        p.moq_unit = m.group("unit")
        p.moq = f"{m.group('qty')}{m.group('unit')}起订"
    else:
        m = re.search(r"(整|单|全)\s*(只|条|个|袋|盒|份|包|瓶|提|件|支)\s*起(?:订|拍|购)",
                      block)
        if m:
            # ⛔⛔ group(3) 才是单位（group(2) 是中间的空格）
            #    原来写 group(2) → moq_unit 变成空串 → "整起订"（丢了"只"）
            p.moq_qty = 1.0
            p.moq_unit = m.group(2)
            p.moq = f"{m.group(1)}{m.group(2)}起订"

    # 限购 / 专享
    m = LIMIT_QTY_RE.search(block)
    if m:
        p.limit_qty = _num(m.group("qty"))
        p.limit_unit = m.group("unit") or ""
        p.limit = m.group(0)
    mf = LIMIT_FLAG_RE.search(block)
    if mf and not p.limit:
        p.limit = mf.group(0)

    # 描述 vs 推荐做法
    m = re.search(r"👉\s*推荐做法\s*[:：]?\s*(.+)", block)
    if m:
        p.recipe = m.group(1).strip()
        head = block[:m.start()]
    else:
        head = block
    # 描述 = 去掉价格行、起订行、标题后的剩余描述
    # ⛔⛔⛔ **必须清掉商品名本身和 emoji**（2026-11-23 实测踩到）
    #    原来：desc = "💢【纯肉扇子骨】 肉量厚实,适合红烧、卤制、烤扇子骨"
    #    → 输出到文案里变成「💢【纯肉扇子骨】肉量厚实...」——商品名重复出现
    #    → 而且 emoji 混在正文里，看着像乱码
    desc_lines = []
    for ln in head.split("\n"):
        s = ln.strip()
        if not s:
            continue
        # 去掉行首 emoji/装饰符
        s = re.sub(r"^[^\w一-鿿]+", "", s)
        s = s.strip()
        if not s:
            continue
        # 这行就是商品名（开头是商品名 + 后面跟描述）→ 剥掉商品名前缀
        if p.raw_name and s.startswith(p.raw_name):
            s = s[len(p.raw_name):].strip()
            # ⚠️⛔ 剥完可能留下**残缺的括号**（"【纯肉扇子骨】肉量厚实" →
            #    剥掉"纯肉扇子骨" → "】肉量厚实"）
            #    → 不清掉的话，描述里会带一个孤零零的右括号
            s = re.sub(r"^[】\]\)）】\s]+", "", s)
            if not s:
                continue
        # 如果剥完还是以【】包裹的商品名 → 跳过
        if re.fullmatch(r"[【\[].{1,12}[】\]]", s):
            continue
        if PRICE_WITH_UNIT_RE.search(s) or MOQ_RE.search(s) or LIMIT_QTY_RE.search(s):
            continue
        # ⚠️⛔ 「整只起订」这类无量词的起订表述也要剔除（2026-11-23 实测）
        #    MOQ_RE 只认「数字+单位+起订」，「整只起订」不匹配 → 残留进描述
        if re.search(r"(整|单|全)\s*(只|条|个|袋|盒|份|包|瓶|提|件|支)\s*起(订|拍|购)",
                     s):
            # 起订词可能在句首，去掉它之后保留后面的描述
            s = re.sub(r"^[⚠️\s]*(整|单|全)\s*(只|条|个|袋|盒|份|包|瓶|提|件|支)"
                       r"\s*起(订|拍|购)[，,、]?\s*", "", s)
            if not s:
                continue
        if re.search(r"(专享价|价\s*[:：])", s):
            continue
        if s.startswith("👉"):
            continue
        desc_lines.append(s)
    # 恢复中文标点
    p.desc = "，".join(desc_lines).strip()

    p.name = p.raw_name or p.name
    return p


# ═════════════════════════════════════════════════════════════════════
# 主解析入口
# ═════════════════════════════════════════════════════════════════════
def parse_groupon_text(raw: str) -> GrouponPost:
    """
    解析一条团购开团消息。
    """
    text = normalize_text(raw)
    g = GrouponPost(raw_text=text)

    lines = text.split("\n")

    # ── 标题 / 品牌 / 口号 ──
    for ln in lines[:3]:
        s = ln.strip()
        if not s:
            continue
        if not g.title:
            # "🌈佳佳鲜芒果姐今日超值开团✨"
            # ⛔ 品牌名要在「今日/超值/开团」这类**动作词**前断开，
            #    否则会把人名("芒果姐")也吞进品牌里 → 后面生成标题会带上"芒果姐"
            m = re.search(r"([\u4e00-\u9fff A-Za-z0-9·]{2,20}?)"
                          r"(今日|每日|本周|今日超值|今日特惠|今日开团|"
                          r"超值开团|今日团购|特惠开团)", s)
            if m:
                raw_brand = m.group(1).strip()
                # ⛔⛔ 先从**原始品牌串**里把称谓剥出来（"佳佳鲜芒果姐" → owner="芒果姐"）
                #    顺序不能反：先剥掉就找不到 owner 了
                # ⚠️ 称谓正则要**贪婪到词尾**：
                #    "佳佳鲜芒果姐" → 贪婪匹配到"鲜芒果姐" → brand 变成"佳佳"（丢字）
                #    → 正确做法：称谓是「1-2 个字 + 姐/嫂/哥」
                #    → "鲜芒果姐" 里 "鲜芒果" 是品牌的一部分，"姐" 前 2 字是"芒果"
                om = re.search(r"([一-鿿]{1,2}(?:姐|嫂|哥))$", raw_brand)
                if om:
                    g.owner = om.group(1)
                    g.brand = raw_brand[:om.start()].strip()
                else:
                    g.brand = raw_brand
                g.title = s
                continue
            g.title = s
            continue
        if not g.slogan and not re.search(r"(截单|取货|报数|预定)", s):
            g.slogan = s
            break

    # ── 截单 / 取货时间 ──
    # ⛔⛔⛔ **截单时间可能写在时间后面**（对抗审稿抓到 P2）
    #    「⏰今晚 9 点截单」「今晚9点截止」—— 老板娘常用这种写法
    #    原来只认"截单：时间" → 匹配不到 → deadline_raw 为空
    m = DEADLINE_RE.search(text)
    if m:
        g.deadline_raw = m.group("time").strip()
    else:
        mp = DEADLINE_POST_RE.search(text)
        if mp:
            cand = mp.group("time").strip()
            # 去掉前面可能带的 emoji 和标签
            cand = re.sub(r"^[⏰📍✅⚠️💰👉\s]+", "", cand)
            cand = re.sub(r"^(?:截单时间|截单|截止时间|截止)\s*[:：]?\s*", "", cand)
            if cand and not cand.startswith("取货"):
                g.deadline_raw = cand
    if g.deadline_raw:
        g.deadline = normalize_time(g.deadline_raw)

    # ⛔ 取货时间的正则必须**不跨行**
    #    原来 PICKUP_RE 的 `(?P<time>.+?)(?:\n|$)` 在 MULTILINE 下不跨行，
    #    但 DEADLINE_RE 匹配失败时，取货行可能被误当截单 → 已上面处理
    m = PICKUP_RE.search(text)
    if m:
        g.pickup_raw = m.group("time").strip()
        g.pickup = normalize_time(g.pickup_raw)
        wm = WEEKDAY_RE.search(g.pickup_raw)
        if wm:
            g.pickup_weekday = f"{wm.group(1)}{wm.group(2)}"

    # ── 报数格式 ──
    m = re.search(r"(?:报数|预定|下单|接龙)(?:预定)?格式\s*[:：]?\s*(.+)", text)
    if m:
        g.order_format = m.group(1).strip()
        # 提取示例："三黄鸡 1 只 / 扇子骨 2 片"
        parts = re.split(r"[/|、,，;；]", g.order_format)
        g.order_examples = [x.strip() for x in parts if x.strip()]

    # ── 商品 ──
    # 先把报数/时间等尾部区块切掉，避免污染商品解析
    body = text
    for pat in (r"✅\s*报数", r"✅\s*预定", r"报数预定格式"):
        mm = re.search(pat, body)
        if mm:
            body = body[:mm.start()]
            break

    blocks = split_product_blocks(body)
    idx = 0
    for blk, _ in blocks:
        # 跳过非商品块（标题行等）
        if PRICE_WITH_UNIT_RE.search(blk) or re.search(
                r"(专享价|团购价|售价)\s*[:：]?\s*\d", blk):
            idx += 1
            prod = parse_product_block(blk, idx)
            # ⛔⛔ **商品名解析不出来就不进列表**（2026-11-23 对抗审稿抓到）
            #    单商品无【】时，第一行是「💰群内专享价：7.49 元/斤」
            #    → 抽不出真商品名 → 之前会塞一个 name="群内专享价" 的假商品
            #    → 假商品进列表 → 报数匹配错 → 订单统计出现幽灵条目
            if not prod.name:
                idx -= 1
                continue
            g.products.append(prod)
    return g


def normalize_time(s: str) -> str:
    """
    把「今晚 9 点」「11 月 24日（周二）」规范化成可比较的文本。

    ⚠️⛔⛔ **必须用「前缀查表」，不要用一条大正则**（2026-11-23 实测连踩 3 次）
    ------------------------------------------------------------------
    坑 1：只取 hour → "今晚9点" 变成 "09:00" → **错了 12 小时**
    坑 2：一条正则同时抓「日词+时段词」→ 时段词被日词抢走
          "晚上7点" 里 "上" 先于 "晚" 匹配 → "07:00" → **又错 12 小时**
    坑 3：先剥日词再找时段 → "今晚" 的 "晚" 被一起剥掉 → "09:00"

    ✅ 正确做法：**有序前缀表**，长前缀优先匹配，每个前缀自带
       (日期偏移, 时段类型, 是否凌晨跨日)
    """
    s = normalize_text(s)
    s = re.sub(r"\s+", "", s)
    s = s.replace("：", ":")

    # ── 有序前缀表：长的放前面（"明晚" 必须先于 "明" 匹配）──
    # (前缀, 日偏移, 时段, 凌晨跨日)
    PREFIXES = [
        ("明早", +1, "am", False), ("明晚", +1, "pm", False),
        ("明上午", +1, "am", False), ("明下午", +1, "pm", False),
        ("明天", +1, "none", False), ("明日", +1, "none", False),
        ("明", +1, "none", False),
        ("今早", 0, "am", False), ("今早", 0, "am", False),
        ("今晚", 0, "pm", False), ("今夜", 0, "pm", False),
        ("今天", 0, "none", False), ("今日", 0, "none", False),
        ("今", 0, "none", False),
        # ⛔⛔⛔ **「昨晚」「昨夜」必须单独处理**（2026-11-23 对抗审稿抓到）
        #    原来：前缀表里没有"昨晚" → 匹配不到任何前缀 → period="none"
        #    → "昨晚 9 点" 变成 "今日 09:00"（**错了整整 15 小时**）
        #    → 老板娘说"昨晚9点截单"，工具认为是今天上午9点 → 判断反了
        ("昨晚", -1, "pm", False), ("昨夜", -1, "pm", False),
        ("昨天下午", -1, "pm", False), ("昨日晚", -1, "pm", False),
        ("昨天", -1, "none", False), ("昨日", -1, "none", False),
        # ⛔ "前天" 的时段也不能丢：原来 "前天中午12点" → 时段丢失 → 12点没变成12点
        ("前天中午", -2, "noon", False), ("前天下午", -2, "pm", False),
        ("前天上午", -2, "am", False), ("前天", -2, "none", False),
        # ⛔⛔⛔ **「后天」必须支持**（2026-11-23 对抗审稿抓到 P0）
        #    原来：前缀表没有"后天" → day_offset=0、period=none
        #    → "后天晚上8点" → "今日 08:00"（**日期错一天 + 时间错 12 小时**）
        ("后天中午", +2, "noon", False), ("后天下午", +2, "pm", False),
        ("后天上午", +2, "am", False), ("后天", +2, "none", False),
        ("大后天", +3, "none", False),
        ("凌晨", 0, "am", True), ("清晨", 0, "am", True),
        ("早晨", 0, "am", False), ("早上", 0, "am", False),
        ("上午", 0, "am", False),
        ("中午", 0, "noon", False), ("正午", 0, "noon", False),
        ("下午", 0, "pm", False), ("午后", 0, "pm", False),
        ("傍晚", 0, "pm", False), ("晚上", 0, "pm", False),
        ("夜里", 0, "pm", False),
    ]

    day_offset = 0
    period = "none"
    cross_day = False
    matched_prefix = ""
    rest = s

    for prefix, doff, per, cross in PREFIXES:
        if s.startswith(prefix):
            day_offset = doff
            period = per
            cross_day = cross
            matched_prefix = prefix
            rest = s[len(prefix):]
            break

    # 「今天晚上8点」「后天晚上8点」：剥掉日词后还要继续看时段
    # ⚠️⛔⛔ **后天的时段之前会丢**（2026-11-23 对抗审稿抓到 P0）
    #    "后天晚上8点" → 匹配到"后天" → period=none → "后日 08:00"
    #    → 日期对了但时间错了 12 小时 → 截单错 12 小时 → 真实漏单
    if matched_prefix in ("今天", "今日", "今", "明天", "明日", "明",
                          "后天", "前天", "昨天", "昨日", "大后天"):
        for prefix, doff, per, cross in PREFIXES:
            if rest.startswith(prefix):
                if doff:
                    day_offset = doff
                period = per
                cross_day = cross
                rest = rest[len(prefix):]
                break

    # ── 取数字 ──
    m = re.search(r"(\d{1,2})\s*[点:：]\s*(\d{1,2})?", rest)
    if not m:
        # ⚠️⛔ **中文数字时刻**（"下午两点" "中午一点"）—— 2026-11-23 实测
        #    之前只认阿拉伯数字 → "下午两点" 整个正则不匹配 → 原样返回
        #    → 截单时间没规范化 → 校验器拿不到时间
        CN_HOUR = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
                   "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
                   "十一": 11, "十二": 12}
        m = re.search(r"([一二两三四五六七八九十]{1,3})\s*[点:：]\s*"
                      r"([一二三四五六七八九十]{1,3})?", rest)
        if m and m.group(1) in CN_HOUR:
            hh = CN_HOUR[m.group(1)]
            mi = CN_HOUR.get(m.group(2), 0) if m.group(2) else 0
        else:
            # 「8点半」这类
            m = re.search(r"(\d{1,2})\s*[点:：]半", rest)
            if m:
                hh = int(m.group(1))
                mi = 30
            else:
                m = re.search(r"(\d{1,2})\s*[点:：](\d{1,2})", s)
                if not m:
                    # 日期
                    dm = re.search(r"(\d{1,2})月(\d{1,2})日?", s)
                    if dm:
                        wm = WEEKDAY_RE.search(s)
                        w = f"（{wm.group(1)}{wm.group(2)}）" if wm else ""
                        return f"{int(dm.group(1)):02d}-{int(dm.group(2)):02d}{w}"
                    return s
                hh = int(m.group(1))
                mi = int(m.group(2))
    else:
        hh = int(m.group(1))
        mi = int(m.group(2) or 0)
        if re.search(r"\d\s*[点:：]\s*半", rest):
            mi = 30

    # ── 时段 → 24 小时制 ──
    if period == "pm" and hh < 12:
        hh += 12
    elif period == "am" and hh == 12:
        hh = 0
    elif period == "noon" and hh < 12:
        hh += 12
    elif period == "none" and hh < 12 and "点" in rest:
        # 无时段词的裸时间：**不猜**，保留原值（避免猜错）
        pass

    if cross_day and 1 <= hh <= 5:
        hh += 24

    # ── 输出 ──
    if day_offset >= 2:
        day = "后日"
    elif day_offset == 1:
        day = "明日"
    elif day_offset == -1:
        day = "昨日"
    elif day_offset <= -2:
        day = "前日"
    elif hh >= 24:
        day = "明日"
    else:
        day = "今日"
    hh = hh % 24
    return f"{day} {hh:02d}:{mi:02d}"


# ═════════════════════════════════════════════════════════════════════
# 报数解析（订单收集）
# ═════════════════════════════════════════════════════════════════════
ORDER_LINE_RE = re.compile(
    r"(?P<name>[\u4e00-\u9fff A-Za-z]{2,12})\s*[:：]?\s*"
    r"(?P<qty>\d+(?:\.\d+)?)\s*(?P<unit>只|片|条|个|袋|盒|份|包|瓶|提|件|斤|公斤|kg)?",
    re.IGNORECASE)

# ⛔⛔⛔ **报数前缀动词必须剥离**（2026-11-23 对抗审稿抓到 P1）
#    群友常说「预定扇子骨2片」「订三黄鸡1只」「要2只鸡」
#    原来 ORDER_LINE_RE 的 name 是贪婪的 `[\u4e00-\u9fff A-Za-z]{2,12}`
#    → 把"预定"一起吃进商品名 → name="预定扇子骨"
#    → 匹配不上标准商品 → **全部退化成 need_confirm** → 订单统计失效
ORDER_PREFIX_VERBS = (
    "预定", "预订", "预购", "报数", "报名", "下单", "订购",
    "我要", "我想要", "给我", "需要", "想要", "来一份",
    "要", "订", "买", "拿", "加", "来", "留",
)


def strip_order_verb(name: str) -> str:
    """剥掉报数消息里的动词前缀。"""
    n = (name or "").strip()
    changed = True
    while changed:
        changed = False
        for v in ORDER_PREFIX_VERBS:
            if n.startswith(v) and len(n) > len(v):
                n = n[len(v):].strip()
                changed = True
    return n


def parse_order_lines(text: str,
                     known_products: list[Product] | None = None) -> list[dict]:
    """
    解析群成员的报数消息 → 订单条目。

    known_products 用于把简称匹配到标准商品名。
    """
    out: list[dict] = []
    text = normalize_text(text)
    for ln in text.split("\n"):
        s = ln.strip()
        if not s:
            continue
        # 排除明显的系统消息/表情
        if re.match(r"^(撤回|加入了群聊|邀请|领取|提示|以上|报名|接龙)", s):
            continue
        for m in ORDER_LINE_RE.finditer(s):
            qty = float(m.group("qty"))
            name = strip_order_verb(m.group("name").strip())
            unit = m.group("unit") or ""
            if not unit:
                continue
            # 尝试匹配标准商品名
            matched = None
            ambiguous = False
            if known_products:
                cands = [p for p in known_products
                         if p.name and (name in p.name or p.name in name)]
                if len(cands) == 1:
                    matched = cands[0]
                elif len(cands) > 1:
                    # ⛔⛔⛔ **多个候选 = 歧义，必须标待确认**（对抗审稿抓到 P2）
                    #    原来：取第一个就 break，还标 matched=True
                    #    → "腿肉3斤" → 静默算到"精品前腿肉"上
                    #    → **备货串货** → 一边缺货一边浪费
                    ambiguous = True
                    matched = cands[0]
            out.append({
                "raw_line": s,
                "raw_name": name,
                "product": matched.name if matched else name,
                "matched": bool(matched) and not ambiguous,
                "ambiguous": ambiguous,
                "qty": qty,
                "unit": unit,
            })
    return out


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
    g = parse_groupon_text(demo)
    print(json.dumps(g.to_dict(), ensure_ascii=False, indent=2))
