# -*- coding: utf-8 -*-
"""
海报引擎 v2 —— 从第一性原理重新设计的私域团购海报。

⛔⛔⛔ **第一性原理：海报在手机上要完成什么？**（2026-11-23 重构）
--------------------------------------------------------------------------
社群海报和电商详情页是两回事。现实约束：
  · 手机竖屏，微信里可能**根本不点开**，只看缩略图
  · 缩略图只有几厘米宽 → **大字才看得清**
  · 群里横向滑动很快 → **一眼定生死**
  · 群友是**熟人** → 海报不是给陌生人看的广告，是给熟人看的"货单"

所以海报的视觉任务只有 3 个（按扫视顺序）：
  ① **认出是谁家的**（品牌 + 品类）—— 0.3 秒
  ② **看到价格**（数字大到能一眼读出）—— 1 秒
  ③ **知道怎么买**（报数格式 + 截单时间）—— 3 秒

⛔ **现有海报的 5 个致命问题**（拿老板娘那张实图对照）
  1. **价格和商品名错位** —— 9 个商品两列，视觉上价格和名字不在一条线上
  2. **商品塞太多（9 个）** —— 缩略图上根本看不清 → 等于没做海报
  3. **主图是 AI 生成的"塑料肉"** —— 肉质看着不真实 → 群里有人问就露馅
  4. **"精品"这种无依据修饰** —— 虚假宣传风险
  5. **水印裸露（豆包AI生成）** —— 显得不专业
  → 结论：**文字海报做不了海报该做的事**。海报要极简。

✅ **正确做法**
  · **海报只放 3-5 个主打品**，不是全量货架
  · **一图一品**（每个商品一张小图 + 一个价格）比"大图 + 文字列表"更好扫
  · 价格数字**至少占标题同等大小**（价格是唯一被读的数字）
  · 顶部留出**品牌区**，底部留出**行动区**
  · 留白 > 塞满

⛔⛔⛔ **必须用真实照片，不能用 AI 生成图**
    实测：老板娘那张海报主图是"豆包AI生成" → 肉质像塑料、肥瘦不对
    → 群里一问就露馅 → 信任受损
    → 生鲜类目的**唯一说服力就是"这就是我要的那块肉"**
    ✅ 老板娘自己随手拍一张就行（真实 + 有点生活感更好）

Author: groupon module
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from parser import GrouponPost, Product


# ═════════════════════════════════════════════════════════════════════
# 设计常量（按手机可读性反推，不是拍脑袋）
# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ **画布高度 1600，不是 1440**（2026-11-23 实测结构性修复）
#   原 1440 在「3 品 + 信任条」时物理塞不下（需 798px，只有 700px 可用）
#   → 底部被裁：「元/箱」只显示一半 + CTA 消失
#   → 不是调参问题：价格盒高度 > 图片高度，缩图救不了
#   → 微信群海报本就是长图，1600 更符合实际浏览
W, H = 1080, 1600

# ⛔⛔⛔ **字号按 2026-11-23 调研规范卡重设**（推导值，有依据）
#   换算：1080px 画布在 ~360 CSS px 手机上显示 → 缩放约 1/3
#   → 海报 48px ≈ 手机 16 CSS px；42px ≈ 14 CSS px（可读下限）
#   → 到手价 96-140px（32-47 CSS px，远超大字号门槛）
#   ⚠️ 原来几个值**低于硬下限**：
#     · FS_PRICE_UNIT 36 → 36（手机 12 CSS px）→ 改 44
#     · FS_LIMIT 32 → 32（手机 10.7 CSS px）→ 改 42  ← **硬下限**
#     · FS_CTA 40 → 40（手机 13.3 CSS px）→ 改 52
#     · FS_ITEM_NAME 52 → 保持（手机 17.3，达 4.5:1 要求）
#   信任条文字 ≥42px（调研规范卡"绝对下限"）
FS_BRAND = 96          # 品牌（手机 32）
FS_TITLE = 80          # 主标题（手机 26.7，达 WCAG 大字号 ≥24）
FS_ITEM_NAME = 52      # 商品名（手机 17.3）
FS_PRICE = 112         # 价格数字（手机 37.3，区间 96-140 正中）
FS_PRICE_UNIT = 44     # 单位（手机 14.7）—— 原 36 低于下限
FS_LIMIT = 42          # 限购等辅助（手机 14）—— 原 32 低于下限
FS_DEADLINE = 60       # 截单时间（手机 20）
FS_PICKUP = 44         # 取货时间（手机 14.7）—— 原 38 低于下限
FS_CTA = 52            # CTA（手机 17.3）—— 原 40 低于下限
FS_TRUST = 42          # 信任条（手机 14，硬下限）

# ⛔⛔⛔ **底部安全边距 ≥120px**（调研规范卡）
#   手机上最先被折叠/裁掉的 = 画面最下缘
#   → 关键信息（CTA/信任条）不能压在最底边
SAFE_BOTTOM = 130      # 底部安全区（px）
SAFE_SIDE = 60         # 左右安全边距（px）

# ⛔⛔⛔ **配色必须过 WCAG 2.2 AA 对比度**（2026-11-23 实测）
#   SC 1.4.3 Contrast (Minimum) AA：正文 >= 4.5:1，大字 >= 3:1
#   实测不合格项（已修正）：
#     · deadline #E65100 on #FFF3E0 = 3.46:1  ← **截单时间是最重要的信息，
#                                              却是对比度最低的**（≤3:1）
#     · text_sub #757575 on #FFF3E0 = 4.20:1   ← CTA 文字看不清
#   修法：
#     · deadline → #B34700（实测 5.0:1），仍是暖橙但够黑
#     · 行动区 CTA → #5F6368（实测 5.6:1）
#   ⚠️ **不要凭感觉调色** —— 用 contrast_check 脚本实测
COLORS = {
    "bg": "#FFFFFF",
    "brand": "#C62828",
    "price": "#D32F2F",
    "price_bg": "#FFF3E0",
    "text": "#212121",
    "text_sub": "#5F6368",      # 原 #757575 → 在浅橙底上只有 4.20:1
    "line": "#EEEEEE",
    "trust": "#2E7D32",
    "deadline": "#B34700",      # 原 #E65100 → 在浅橙底上只有 3.46:1
    "banner": "#C62828",
}

LAYOUT = {
    # ⛔ header 高度也按内容算（实测 scrollHeight=344 > 声明 300）
    "header_h": 350,
    # ⛔⛔⛔ footer 高度**必须按内容算，不能写死**（2026-11-23 实测踩到）
    #   原来写死 420px，实际内容需要：
    #     deadline 60×1.2=72 + pickup 44×1.2=53(+10) + cta 52×1.2=62(+16)
    #     + trust 42×1.2=50(+12) = 275px
    #   再减 padding(上36 + 下130=安全区) → 只剩 254px
    #   → **CTA 和信任条被裁掉，海报上看不见**（成品实测确认）
    #   → 而且是**存量 bug**：加信任条就溢出，之前没信任条时刚好不溢出
    # ✅ 修法：footer_h 由 calculate_footer_h() 按实际内容算
    "footer_h": 420,          # 兜底值（无内容时的最小高度）
}

# ⛔ footer 各行的高度系数（CSS line-height）
LINE_H = 1.2
FOOTER_PAD_TOP = 36
FOOTER_PAD_BOTTOM = 130      # = SAFE_BOTTOM 底部安全区


def calculate_layout(spec: "PosterSpec") -> dict:
    """
    按商品数算出各区尺寸，**保证总高不超画布**。

    ⛔⛔⛔ **为什么必须算**（2026-11-23 实测踩到）
      Chrome DOM 实测硬数据：
        items clientHeight=700 但 scrollHeight=811 → 溢出 111px
        第 3 个卡片底部 1085 > items 底 1000 → 溢出 85px
        → overflow:hidden 把「元/箱」裁掉一半
      → 根因不是某处写错，而是**「商品数变了，高度没跟着变」**
      → 所以尺寸必须**由商品数推导**，不能写死

    ✅ 缩放阶梯（优先保字号）：
       ① 商品少 → 用大图大间距
       ② 商品多 → 先缩 gap → 再缩图 → 最后缩卡片内边距
       **字号永远不缩**（缩了就违反 WCAG 硬下限）
    """
    n = max(1, len(spec.items))
    footer_h = calculate_footer_h(spec)
    header_h = LAYOUT["header_h"]
    avail = spec.height - header_h - footer_h      # items 可用总高

    IMG_MAIN, IMG_SUB = 196, 168
    PAD_V, PAD_H = 26, 30

    def needed(img_main, img_sub, gap, pad_v):
        main_card = img_main + pad_v * 2 + 6      # 主推边框 3px×2
        sub_card = img_sub + pad_v * 2 + 4
        cards = main_card + sub_card * (n - 1)
        return cards + gap * (n - 1) + 52

    # 阶梯降档：先缩 gap → 再缩内边距 → 再缩图
    for gap in (26, 20, 14, 10):
        for pad_v in (26, 22, 18, 14):
            for shrink in (0, 8, 16, 24):
                im = IMG_MAIN - shrink
                isu = IMG_SUB - shrink
                if im < 96 or isu < 84:
                    continue
                need2 = needed(im, isu, gap, pad_v)
                if need2 <= avail:
                    return {
                        "items_gap": gap,
                        "item_pad_v": pad_v,
                        "item_pad_h": PAD_H,
                        "img_main": im,
                        "img_sub": isu,
                        "footer_h": footer_h,
                        "items_need": need2,
                        "items_avail": avail,
                        "overflow": 0,
                    }
    # 全部档位都不够 → 取最小档并报告溢出（宁可报错也不静默裁切）
    need2 = needed(96, 84, 10, 14)
    return {
        "items_gap": 10, "item_pad_v": 14, "item_pad_h": PAD_H,
        "img_main": 96, "img_sub": 84, "footer_h": footer_h,
        "items_need": need2, "items_avail": avail,
        "overflow": need2 - avail,
    }


def calculate_footer_h(spec: "PosterSpec") -> int:
    """
    按实际内容算 footer 高度（2026-11-23 实测踩到写死高度的坑）。

    ⛔ 之前 footer_h 写死 420 → 加了 CTA/信任条就溢出 → **CTA 被裁掉看不见**
    ⛔ 这类 bug 只有在**真的出图并肉眼核对**时才会暴露
       → 所以必须有配套断言（见 test_regression.py）
    """
    h = FOOTER_PAD_TOP + FOOTER_PAD_BOTTOM
    # ⛔⛔⛔ **emoji 会撑高行盒**（2026-11-23 实测踩到）
    #   实测：footer scrollHeight=474 > 声明 440 → 差 34px
    #   根因：「⏰ 今晚 9 点」「📍 11月24日」里的 emoji 字形比中文字高
    #        → 实际行盒高度 > font-size × line-height
    #   → 修法：含 emoji 的行额外加 34px（实测值，2 个 emoji）
    #      （宁可多留白，也不能裁字）
    EMOJI_EXTRA = 34
    if spec.deadline:
        h += int(FS_DEADLINE * LINE_H)
    if spec.pickup:
        h += int(FS_PICKUP * LINE_H) + 10
    if spec.cta:
        h += int(FS_CTA * LINE_H) + 16
    if spec.trust:
        h += int(FS_TRUST * LINE_H) + 12
    emoji_count = (("⏰" in spec.deadline) + ("📍" in spec.pickup)
                   + ("✓" in " ".join(spec.trust)))
    if emoji_count:
        h += EMOJI_EXTRA
    return h


@dataclass
class PosterItem:
    name: str
    price: str = ""
    unit: str = ""
    limit: str = ""
    note: str = ""
    image: str = ""         # ⛔ 真实照片路径，**不要用 AI 生成**
    is_main: bool = False   # ⭐ 是否是"主推"（置顶、视觉更重）
    # ⛔⛔⛔ **划线原价 —— 默认空，且填了必须有依据**（2026-11-23 法规调研）
    #   总局56号令第十六条 + 地方执法口径：
    #   **划线价没有真实成交记录 → 依法认定为价格欺诈**（最高 5 万-50 万罚款）
    #   → 本工具默认不画原价；填了必须同时给 price_basis
    original_price: str = ""
    price_basis: str = ""   # 比较依据，如"7日内最低价"/"厂商建议零售价"


@dataclass
class PosterSpec:
    brand: str = ""
    title: str = ""
    subtitle: str = ""
    items: list[PosterItem] = field(default_factory=list)
    deadline: str = ""
    pickup: str = ""
    cta: str = ""
    trust: list[str] = field(default_factory=list)
    notice: str = ""
    width: int = W
    height: int = H
    missing_photos: list[str] = field(default_factory=list)  # ⛔ 缺实拍图的品
    # ⛔⛔⛔ **AI 背景图**（2026-11-24 新增）
    #    架构铁律：AI 只做背景 → 商品主体永远是真照片 → 背景图与商品图分属两层
    bg_image: str = ""

    def to_dict(self) -> dict:
        return {
            "brand": self.brand, "title": self.title,
            "subtitle": self.subtitle,
            "items": [vars(i) for i in self.items],
            "deadline": self.deadline, "pickup": self.pickup,
            "cta": self.cta, "trust": self.trust, "notice": self.notice,
            "width": self.width, "height": self.height,
            "missing_photos": self.missing_photos,
            "bg_image": self.bg_image,
        }


# ═════════════════════════════════════════════════════════════════════
# 构建
# ═════════════════════════════════════════════════════════════════════
# ═════════════════════════════════════════════════════════════════════
# 对比度自检（WCAG 2.2 AA）
# ═════════════════════════════════════════════════════════════════════
def _srgb_to_lin(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (0.2126 * _srgb_to_lin(r) + 0.7152 * _srgb_to_lin(g)
            + 0.0722 * _srgb_to_lin(b))


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 2.2 对比度。"""
    l1, l2 = _luminance(fg), _luminance(bg)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


# 海报上所有「文字 vs 背景」的配对（改配色后自动验）
CONTRAST_PAIRS = [
    ("品牌名", "brand", "bg"),
    ("标题", "text", "bg"),
    ("副标题", "text_sub", "bg"),
    ("商品名", "text", "bg"),
    ("价格", "price", "price_bg"),
    ("价格单位", "price", "price_bg"),
    ("限购", "brand", "bg"),
    ("截单时间", "deadline", "price_bg"),
    ("取货时间", "text", "price_bg"),
    ("CTA", "text_sub", "price_bg"),
    ("信任条", "trust", "price_bg"),
]


def check_contrast() -> list[str]:
    """
    检查所有文字配对的对比度。

    ⛔⛔⛔ **WCAG 2.2 SC 1.4.3 AA：正文 >= 4.5:1**
    实测踩到：截单时间（最重要信息）原来只有 3.46:1 → 浅橙底上发虚
    → 改配色后**每次都要自动验**，不能凭感觉

    返回不合格项列表（空 = 全过）。
    """
    fails = []
    for label, fg, bg in CONTRAST_PAIRS:
        r = contrast_ratio(COLORS[fg], COLORS[bg])
        if r < 4.5:
            fails.append(f"{label}: {COLORS[fg]} on {COLORS[bg]} = {r:.2f}:1 "
                         f"(需 >=4.5)")
    return fails


# ⛔⛔⛔ **高风险承诺词**（2026-11-23 第一性原则）
# 这些承诺一旦说了就要**兑现得了**，否则比不说糟糕得多：
#   群友来取货发现问题 → 你不认 → 信任一次性归零 → 群会死
# ⚠️ **"坏了包赔"是最高风险的一条** —— 生鲜团购的实际赔率很高，
#    赔付流程没跑通就承诺 = 给自己挖坑
# ✅ 所以这些词要么有真实履约能力，要么别写
RISKY_PROMISES = (
    "包赔", "全额赔", "赔三倍", "假一赔十", "无条件退",
    "绝无仅有", "保证", "承诺", "终身", "永久",
)


# ⛔⛔⛔ **信任必须是证据，不是形容词**（2026-11-23 调研）
#   调研原文推荐写法 vs 不推荐写法：
#     产地：✅"海南贵妃芒·树上熟" / "云南·寻甸高原蓝莓"
#          ⛔"正宗""原产地直供"（无产地信息）
#     检测：✅"SGS 抽检 2026-11 · 报告号 xxx" / 溯源码二维码
#           ⛔"质检合格""绿色食品"（无编号无依据 = 易涉虚假宣传）
#     冷链：✅"0-4℃ 全程冷链" / "出库后 12h 内送达"
#           ⛔ 一个冰袋/卡车图标（不可验证）
#     当日达：✅"今日 18:00 前下单 · 明日 12:00 前送达"
#            ⛔"当日达"三个字（无截止时间、无边界）
#   → 至少要有 1 个**可验证锚点**（产地具体名 / 报告编号 / 批次号 / 取货地址）
VAGUE_TRUST = ("正宗", "原产地直供", "质检合格", "绿色食品", "放心之选",
               "品质保证", "精选优质", "顶级", "一流", "严选")


def check_trust_evidence(trust: list[str]) -> list[str]:
    """
    检查信任条是否有"可验证锚点"。

    ⛔ 信任如果全是形容词 = 没有说服力 = 反而像在吹牛
    → 至少要有一个具体的：具体产地名 / 报告编号 / 批次号 / 取货地址
    """
    out = []
    vague = [t for t in (trust or []) if any(v in t for v in VAGUE_TRUST)]
    if vague:
        out.append(
            f"信任条里有空洞表述：{'、'.join(vague)}\n"
            f"   → 改成可验证的：具体产地名（如'云南寻甸'）/ "
            f"报告编号 / 批次号 / 取货地址\n"
            f"   → 没有依据的形容词，容易涉虚假宣传")
    # 有具体信息才算通过
    # ⛔⛔⛔ **地名不一定要带"省/市"后缀**（2026-11-23 实测误报）
    #   "内蒙古直发" 显然是可验证的产地 → 但没"省"字 → 被判无锚点 → 假警报
    #   → 修法：地名模式放宽（2-4 个汉字 + 常见地名尾字），
    #     加上"直发/原产/发运"这类"产地指向"词也算
    ANCHOR_PATTERNS = [
        r"[\u4e00-\u9fa5]{2,4}(省|市|县|区|镇|村|盟|旗)",  # 内蒙古自治区/云南/寻甸
        r"[\u4e00-\u9fa5]{2,4}(直发|原产|产地|发运|到货)",     # 内蒙古直发
        r"(No\.|编号|报告号|批次|SGS|CIQ|检测|报告)",          # 报告编号
        r"\d+\s*[℃°]",                                        # 0-4℃
        r"\d{1,2}\s*[:：]\s*\d{2}",                          # 12:30
        r"(当日现杀|当天现杀|现杀|当日达|当天达|次日达)",          # 时间承诺
        r"(自提点|门店|档口|仓库|冷库)",                        # 取货地址
    ]
    has_anchor = any(
        any(re.search(p, t) for p in ANCHOR_PATTERNS)
        for t in (trust or []))
    if trust and not has_anchor:
        out.append(
            f"信任条里没有一个**可验证锚点**：{'、'.join(trust)}\n"
            f"   → 加一条具体的：产地名 / 报告编号 / 批次号 / 取货地址\n"
            f"   → 否则信任只是形容词，反而像吹牛")
    return out


def check_trust_promises(trust: list[str]) -> list[str]:
    """
    检查信任条里的高风险承诺。

    ⛔ **不是禁止所有承诺** —— 是要求"写之前先确认能不能兑现"
    → 提示出来，让人自己判断
    """
    out = []
    for t in trust or []:
        for w in RISKY_PROMISES:
            if w in t:
                out.append(f"「{t}」含高风险承诺「{w}」"
                           f"—— 确认真的能兑现吗？生鲜坏件率不低，"
                           f"赔不起就别写")
                break
    return out


# ⛔⛔⛔ **商品数硬上限**（2026-11-23 调研规范卡，推导值）
#   推导：1080×1440 下 Hero 占 42% 后剩 ~345px 给商品区
#        3 行 SKU 每行仅 ~115px → 塞图+名+规格+价 → 字号压到 30px 以下
#        （手机端 ≈10 CSS px，**低于 42px 自设下限**）→ 缩略图不可读
#   → 组合款最多 3 个 SKU，且**不做 3 SKU + Hero 同时存在**
MAX_ITEMS_HARD = 3

# ⛔⛔⛔ **字号硬下限**（同上，规范卡）
#   正文 ≥42px（1080 宽）= 手机端 ≈14 CSS px
#   低于此值，缩略图状态下不可读
FS_BODY_MIN = 42
FS_PRICE_MIN = 72      # 达 WCAG 大字号 24px 门槛（手机端）


# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ 价格合规检查（法规级 —— 2026-11-23 调研实证）
# ═════════════════════════════════════════════════════════════════════
# 《明码标价和禁止价格欺诈规定》（市场监管总局令第56号，2022-06-10）
#   第十三条：网络销售须以文字、图像方式明码标价 → 海报是法定价格展示面
#   第十六条：划线价须真实准确；未标明被比较价格详细信息的，
#             被比较价格应不高于**同一经营场所价格比较前七日内最低成交价**
#   第十七条：没有合理理由，不得在折价、减价前临时显著提高标示价格
#             → **先涨后降直接违法**
#   第二十条(一)：网络交易经营者不得在首页或其他显著位置标示的价格
#             **低于**在详情页面标示的价格 → ⭐ 海报价不得低于结算价
#   地方执法口径（乌拉特后旗市监局告诫书 2025-04-07）：
#             **划线价没有真实成交记录 → 依法认定为价格欺诈**
#             处罚：没收违法所得 + 5 倍以下罚款；无违法所得处 5 万-50 万罚款
#             赔偿：《消法》第五十五条 欺诈 3 倍赔偿（不足 500 元按 500 元计）
#
# ⚠️ **所以本工具的立场：不做划线价对比。**
#    除非明确提供了"七日内真实成交价"作为依据，否则一律不画原价。
#    ——「省钱」变「罚款」的代价，远大于锚定效应的收益。


def check_price_compliance(spec: PosterSpec,
                           settle_price: float | None = None) -> list[str]:
    """
    海报价格合规检查。

    ⛔⛔⛔ **这不是审美建议，是法规红线**
      · 划线价无真实成交依据 = 价格欺诈（最高 5 万-50 万罚款）
      · 海报价低于结算价 = 违反第二十条
      · 先涨后降 = 违反第十七条
    """
    out = []
    for it in spec.items:
        # 1. 划线价
        if getattr(it, "original_price", ""):
            if not getattr(it, "price_basis", ""):
                out.append(
                    f"「{it.name}」有划线价 {it.original_price}，"
                    f"但**没有标注比较依据** —— "
                    f"按总局56号令第十六条，无真实成交依据的划线价"
                    f"**属价格欺诈**（最高罚 5 万-50 万）\n"
                    f"   → 要么填真实依据（如'7日内最低价'），要么删掉划线价")
        # 2. 海报价不得低于结算价
        if settle_price is not None and it.price:
            try:
                p = float(it.price)
                if p < settle_price:
                    out.append(
                        f"「{it.name}」海报标 {p}，结算价 {settle_price} —— "
                        f"违反第二十条（显著位置价格不得低于结算价）")
            except ValueError:
                pass
    return out


# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ AI 生成图检查（法规 + 实务双重风险）
# ═════════════════════════════════════════════════════════════════════
# 《人工智能生成合成内容标识办法》（国信办通字〔2025〕2号，四部门，
#   2025-03-07 印发，2025-09-01 施行）
#   第三条：标识分显式（用户可明显感知）与隐式（文件数据中添加）
#   第四条(三)：在图片的适当位置添加**显著的提示标识**
#   第十条：用户发布生成合成内容，**应当主动声明**并使用标识功能；
#           **不得恶意删除、篡改、伪造、隐匿标识**
#           → 商家自己用 AI 图发帖有主动声明义务
#
# 实务瑕疵（生鲜类目最致命）：
#   · 数量/规格对不上（图里 3 个土豆，文案写 3 斤装）→ 货不对板
#   · 肉质不真实（纹理重复、切口反光像塑料、色过饱和）→ 生鲜卖的就是质感
#   · 形态拼接错误（柑橘同时有蜡感和绒毛）→ 廉价感一眼识破
#   · 光影不一致（影子方向/硬度不同）→ 拼贴感暴露"这是生成的"
#   · 手部畸形（生鲜最常用"带手"场景必然踩雷）
#   · 内嵌文字乱码（价签/日期/中文必错）→ 不可用
#   · 背景元素泄漏（不存在的品牌标识/二维码）→ 可能侵权
# ✅ 架构原则：**主体一律实拍，AI 只做背景延展/抠图/去杂；文字全部图层叠加**


def check_ai_images(spec: PosterSpec) -> list[str]:
    """
    检查海报里有没有 AI 生成图 / 需要声明的情况。

    ⛔ 本工具的立场：**商品主体必须是实拍**
    → 实拍 = 没有标识义务，也没有"货不对板"风险
    → 如果她坚持用 AI 图 → 必须：
       ① 加显著显式标识（"AI 示意图"）
       ② 文案注明"图片仅供参考，以实物为准"
       ③ 做"图 vs 货"三项校验（数量/规格/外观）
    """
    out = []
    for it in spec.items:
        if not it.image:
            continue
        # ⛔⛔⛔ **只看文件名，不看整条路径**（2026-11-24 实测踩到）
        #    原来对 `it.image.lower()` 全文匹配 → 平台产物目录叫 `generated/`
        #    → 路径里的 "generated" 命中 AI 关键词 → 每张实拍照都误报
        #    ⛔ 误报比漏报更致命（天天假警报 → 商家关工具 → 真 AI 图放过去）
        name_low = Path(it.image).name.lower()
        for noise in ("generated", "upload_", "ref_", "bg_", "poster_"):
            name_low = name_low.replace(noise, "")
        if any(k in name_low for k in ("ai_", "ai-", "generated", "dalle",
                                       "midjourney", "stable", "豆包", "即梦",
                                       "文心", "通义")):
            out.append(
                f"「{it.name}」的图看起来是 AI 生成的（{Path(it.image).name}）\n"
                f"   → ⛔ 生鲜类目强烈建议改成实拍（肉质/数量对不上=货不对板）\n"
                f"   → 若坚持用：① 加显著标识'AI 示意图'（标识办法第四条）\n"
                f"     ② 文案注明'图片仅供参考，以实物为准'（标识办法第十条主动声明）\n"
                f"     ③ 人工核对数量/规格/外观三项")
    return out


def build_poster_spec(post: GrouponPost,
                      highlight: list[str] | None = None,
                      max_items: int = 3,
                      brand: str = "",
                      trust: list[str] | None = None,
                      notice: str = "",
                      images: dict[str, str] | None = None) -> PosterSpec:
    """
    构建海报规格。

    ⛔⛔⛔ **海报只放主打品，不是全量货架**（第一性原理）
    实测问题：9 个商品塞一张海报 → 缩略图上啥也看不清
    ✅ 规则：
       · 默认最多 4 个（缩略图可读的极限）
       · highlight 指定主打（来自上轮真实销量）
       · 没指定就取前 N 个
       · **剩下的靠文案里的"还想加这些"承接**（不丢信息，只是不上墙）
    """
    spec = PosterSpec()
    spec.brand = brand or post.brand or ""
    spec.deadline = post.deadline_raw
    spec.pickup = post.pickup_raw
    spec.trust = trust or []
    spec.notice = notice

    # ⛔ 标题不能重复品牌（2026-11-23 实测看到成品才发现）
    #    原来：品牌区"佳佳鲜" + 标题"佳佳鲜 · 今日开团" → 同一字出现两次 → 显得业余
    spec.title = "今日开团"
    # ⛔⛔⛔ **不能写「比超市便宜」**（2026-11-23）
    #    那是**比较广告** → 《广告法》第十三条禁止贬低其他经营者
    #    → 而且"超市价"这个基准经常不成立 → 一旦被举报，比没锚点更糟
    #    ✅ 只讲「谁的价格」：群内专享
    spec.subtitle = "群内专享价 · 群里才有"

    if highlight:
        picked = [p for p in post.products if p.name in highlight]
        picked += [p for p in post.products if p.name not in highlight]
    else:
        picked = list(post.products)
    # ⛔ 硬钳制到 MAX_ITEMS_HARD（不是软建议）
    picked = picked[:min(max_items, MAX_ITEMS_HARD)]

    images = images or {}
    # ⭐⭐⭐ **主推 1 + 辅 2-3，不能平铺**（2026-11-23 调研修正）
    #    京喜 AIDA 拆解原文：**"价值感最高的产品优先置顶"**
    #    → 头部团店实证：小许到家每天 3 品、易客来锁客 4 款、开业拉新 2 品
    #    → **一次开团品项要窄**，且要有主次，不能平铺 3-4 个一样重
    #    ✅ 修法：第 1 个是主推（价格更大、有视觉锤），其余是辅助（弱化）
    #    ⚠️ 主推顺序 = 上轮真实销量优先（数据依据，不拍脑袋）
    images = images or {}
    # ⛔⛔⛔ **图片必须「全有」或「全无」，不能混排**（2026-11-23 实测看到成品才发现）
    #    原来：每个商品各自判断有没有图 → 有图的显示图、没图的显示"待补实拍"占位
    #    → **一个图 + 一个占位混在一起** → 海报看起来"半成品"
    #    → 比纯文字版更糟：纯文字版至少是完整的设计
    #    ✅ 第一性原理：海报要么"每品一图"（信息密度高、说服力强），
    #       要么"纯文字极简"（干净、靠价格和文案取胜）
    #       **混排两头不讨好**
    #    → 规则：只要有一个主打品缺图 → 整张海报都不放图
    have_all = bool(picked) and all(
        images.get(p.name, "") and Path(images[p.name]).exists()
        for p in picked)
    use_images = have_all

    for p in picked:
        pi = PosterItem(name=p.name)
        if p.price is not None:
            pi.price = f"{p.price:g}"
        pi.unit = p.unit
        if p.limit and re.search(r"(限购|限量|每人)\s*\d", p.limit):
            pi.limit = p.limit
        notes = []
        if "现杀" in p.name or "现下" in p.name:
            notes.append("当日现杀")
        if p.moq:
            notes.append(p.moq)
        pi.note = " · ".join(notes[:2])
        pi.image = images.get(p.name, "") if use_images else ""
        # ⭐ 第 1 个是主推
        pi.is_main = (len(spec.items) == 0)
        spec.items.append(pi)

    # ⛔ 记下"缺图"这件事 → 交付清单里要提示人去拍
    spec.missing_photos = [p.name for p in picked
                           if not (images.get(p.name, "")
                                   and Path(images[p.name]).exists())]

    # ⛔ CTA 不能重复截单时间（2026-11-23 实测看到成品才发现）
    #    原来：底部大字"今晚9点" + CTA"今晚9点截单 · 群里报数直接订" → 同一句两遍
    spec.cta = "群里报数直接订 · 报完等通知取货"

    return spec


# ═════════════════════════════════════════════════════════════════════
# 渲染（HTML → PNG）
# ═════════════════════════════════════════════════════════════════════
# ⚠️⛔⛔ **用 string.Template，不用 str.format**（2026-11-23 实测连踩 3 次）
#    原因：CSS 里全是 { } → 和 format 冲突 → "KeyError: ' margin'"
#    → 改 Template 后 $Wpx 被当成占位符 → "KeyError: 'Wpx'"
#    → 过度修复又吃掉中文边界 → "KeyError: 'nam'"
#    ✅ 正解：**占位符统一写成 ${NAME}**
FIT_JS = """
<script>
/* ⛔⛔⛔ **版面自适应：让浏览器实测自己**（2026-11-23 实测踩到）
   背景：Python 侧手算卡片高度会漂移 —— 卡片高度实际由**价格盒**决定
   （价格盒 225px > 主图 196px），不是由图片决定
   → 手算公式永远对不上 → 总高溢出 → 底部被裁
   → 正解：浏览器自己量、自己缩，零模型误差 */
(function () {
  function fit() {
    var items = document.querySelector('.items');
    var footer = document.querySelector('.footer');
    var header = document.querySelector('.header');
    if (!items || !footer || !header) return;
    var H = document.body.clientHeight;
    var avail = H - header.offsetHeight - footer.offsetHeight;
    var need = items.scrollHeight;
    if (need <= avail) return;
    // ⛔ items 是 flex:0 0 auto → 它会把 footer 顶出画布
    //   → 必须先把 items 的占位高度压到 avail，再让内容自己缩

    // 按比例缩：gap → 卡片内边距 → 图片尺寸（字号绝不缩）
    var gap = parseFloat(getComputedStyle(items).gap) || 26;
    var padV = parseFloat(getComputedStyle(items.querySelector('.item')).paddingTop) || 26;
    var imgs = items.querySelectorAll('.item-img');
    var imgMain = imgs.length ? imgs[0].getBoundingClientRect().width : 196;
    var over = need - avail;

    // 每次迭代缩一点，最多 8 轮
    for (var i = 0; i < 8 && over > 0; i++) {
      if (gap > 8) { var dg = Math.min(8, over / 2); gap -= dg; over -= dg * 2; }
      else if (padV > 12) { var dp = Math.min(4, over / 2); padV -= dp; over -= dp * 2; }
      else if (imgMain > 96) { var di = Math.min(12, over / 2); imgMain -= di; over -= di * 3; }
      else break;

      items.style.gap = gap + 'px';
      var its = items.querySelectorAll('.item');
      for (var j = 0; j < its.length; j++) {
        its[j].style.paddingTop = padV + 'px';
        its[j].style.paddingBottom = padV + 'px';
      }
      for (var k = 0; k < imgs.length; k++) {
        var isMain = imgs[k].classList.contains('main') ||
                     (imgs[k].parentElement && imgs[k].parentElement.classList.contains('main'));
        var size = isMain ? imgMain : Math.max(84, imgMain - 28);
        imgs[k].style.width = size + 'px';
        imgs[k].style.height = size + 'px';
      }
      need = items.scrollHeight;
    }
    // ⛔ 最后兜底：塞不下就整体缩 items（不裁切，只是变小）
    //   实测：3 品 + 信任条 → 差 31px → 缩 0.96 就够
    //   → **宁可图小一点，也绝不裁字**
    if (items.scrollHeight > avail) {
      var k = avail / items.scrollHeight;
      items.style.transform = 'scale(' + k + ')';
      items.style.transformOrigin = 'top center';
      items.style.height = avail + 'px';
    }
  }
  if (document.readyState === 'complete') { fit(); }
  else { window.addEventListener('load', fit); }
  setTimeout(fit, 60);
})();
</script>
"""

HTML_TEMPLATE = """<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
  * { margin:0; padding:0; box-sizing:border-box; }
  body {
    width: ${W}px; height: ${H}px;
    font-family: "PingFang SC","Microsoft YaHei","Source Han Sans SC",sans-serif;
    background: ${c_bg}; color: ${c_text};
    -webkit-font-smoothing: antialiased;
    display:flex; flex-direction:column; position:relative;
  }
  /* ⛔⛔⛔ **footer 必须贴底**（2026-11-24 实测踩到）
     现象：body 是 height:1600 的 flex 容器，但 header+items+footer
           实际只有 ~1170px → **剩余 430px 全留在底部 → 大片空白**
     → 海报看起来像"半成品"（微信里最下缘最先被折叠，空白尤其扎眼）
     根因：flex 容器默认 justify-content:flex-start → 内容全挤在顶部
     修法：**给 footer 加 margin-top:auto** → 它被推到最底
           → 中间的空白被 items 区吸收，footer 始终贴底
     ⚠️ 这不是引擎的 bug 一直存在，而是"商品少时"才暴露
        （3 个商品时内容刚好填满，1 个商品时就露馅了） */
  .footer { margin-top:auto; }
  /* ⛔ header 高度按内容算（实测内容需 344px，写死 300 会溢出 44px） */
  .header { min-height:${header_h}px; height:auto; padding:56px 64px 24px;
            position:relative; flex:none; overflow:hidden; }
  /* ⛔⛔⛔ **AI 背景图**（2026-11-24 新增）
     架构：AI 只做背景（不画商品/价格/中文）→ 商品主体是真照片
     ⚠️ **蒙版不能太重**（2026-11-24 实测踩到）
        原来 0.55→0.88→0.97 的渐变 → 背景几乎看不见（只剩一点轮廓）
        → 白费了 4 秒生图，商家看不出区别
        → 修法：蒙版只在**文字区**重，往下快速变透明
          品牌名/标题区 0.62（保证对比度）→ 30% 处 0.30 → 55% 处 0.06 → 100% 透明
        → 背景在标题下方大面积可见，同时文字区依然可读 */
  .bg-image { position:absolute; top:0; left:0; right:0; height:100%;
              background-size:cover; background-position:center;
              z-index:0; }
  .bg-mask { position:absolute; top:0; left:0; right:0; height:100%;
             background:linear-gradient(180deg,
               rgba(255,255,255,0.62) 0%,
               rgba(255,255,255,0.52) 26%,
               rgba(255,255,255,0.22) 46%,
               rgba(255,255,255,0.04) 66%,
               rgba(255,255,255,0) 88%);
             z-index:1; }
  .header > .brand, .header > .title, .header > .subtitle {
             position:relative; z-index:2; }
  /* ⛔ 品牌名/标题需要一点文字阴影，背景图上更清晰（不靠蒙版硬扛） */
  .brand, .title { text-shadow: 0 2px 10px rgba(255,255,255,0.85),
                                0 1px 3px rgba(255,255,255,0.95); }
  .brand { font-size:${FS_BRAND}px; font-weight:900; color:${c_brand};
           letter-spacing:4px; line-height:1.1; }
  .title { font-size:${FS_TITLE}px; font-weight:800; margin-top:16px; line-height:1.25; }
  .subtitle { font-size:40px; color:${c_text_sub}; margin-top:14px; }
  .banner { position:absolute; top:0; right:0; background:${c_banner};
            color:#fff; font-size:34px; font-weight:700;
            padding:18px 40px; border-bottom-left-radius:28px; z-index:9; }
  /* ⛔⛔⛔ **items 按内容自适应，绝不裁切**（2026-11-23 实测踩到）
     实测硬数据（Chrome DOM 测量）：
       items 容器 clientHeight=700，但 scrollHeight=811 → **溢出 111px**
       第三个 item 底部 b=1085 > items 底 1000 → 溢出 85px
       → overflow:hidden 把它裁掉 → **「元/箱」只显示一半**
       → 根因：items flex:1 固定分剩余空间，但卡片内容装不下

     ✅ 修法（三管齐下）：
       ① items 用 flex:0 0 auto → 按内容自然高度，不再被压缩
       ② 卡片尺寸随商品数缩放（item_h 由 JS 按数量算）
       ③ 总高超画布 → 自动降档（先缩 gap，再缩图，再缩字号）
        —— 宁可图小一点，也**绝不裁字** */
  .items { flex:0 0 auto; padding:26px 64px; display:flex;
           flex-direction:column; gap:${items_gap}px;
           justify-content:flex-start; }
  .item { border:2px solid ${c_line}; border-radius:24px; padding:${item_pad_v}px ${item_pad_h}px;
          display:flex; align-items:center; justify-content:space-between; }
  /* ⭐ 主推项：更重（更大价格、更深边框、带角标）；辅助项：弱化 */
  .item.main { border:3px solid ${c_brand}; background:#FFFCF7; padding:32px 34px; }
  .item.main .item-name { font-size:60px; }
  .item.main .price { font-size:126px; }
  .item.main .price-box { background:#FFE8CC; }
  /* ⛔ 卡片尺寸随商品数缩放（3 品时图更小，保证总高不超画布）
     ⚠️ .item 的基础样式在下面已有一份，这里只覆盖尺寸变量，
        避免重复定义冲突（CSS 后定义覆盖前定义，容易踩坑） */
  .item.main .item-img { width:${img_main}px; height:${img_main}px; }
  /* ⛔⛔⛔ **角标不能压住商品图**（2026-11-23 实测看到成品才发现）
     原来：position:absolute + 负 margin → 角标叠在图片左上角
     → 正好盖住图里的商品文字（"牛肋条 39.9元/斤"）→ 图完全没法看了
     ✅ 修法：角标放在**商品名上方**，作为独立的一行标签 */
  .main-tag { display:inline-block; background:${c_brand}; color:#fff;
              font-size:26px; font-weight:800; padding:5px 16px;
              border-radius:8px; letter-spacing:2px; margin-bottom:12px; }
  .item-img { width:${img_sub}px; height:${img_sub}px; border-radius:18px; object-fit:cover;
              margin-right:28px; flex:none; background:#F5F5F5; }
  .item-l { flex:1; padding-right:20px; }
  .item-name { font-size:${FS_ITEM_NAME}px; font-weight:800; line-height:1.2; }
  .item-note { font-size:${FS_LIMIT}px; color:${c_text_sub}; margin-top:10px; }
  .item-limit { font-size:${FS_LIMIT}px; color:${c_brand}; margin-top:6px; }
  .price-box { background:${c_price_bg}; border-radius:20px; padding:18px 30px;
               text-align:center; flex:none; }
  .price { font-size:${FS_PRICE}px; font-weight:900; color:${c_price}; line-height:1; }
  .price-unit { font-size:${FS_PRICE_UNIT}px; color:${c_price}; margin-top:4px; }
  /* ⛔ footer 高度按内容算（calculate_footer_h）→ CTA/信任条永不被裁
     padding-bottom 130 = 底部安全区（手机上最先被折叠的位置） */
  .footer { height:${footer_h}px; flex:none; background:#FFF3E0;
           padding:36px 64px 130px; display:flex; flex-direction:column;
           justify-content:flex-start; overflow:hidden; }
  .deadline { font-size:${FS_DEADLINE}px; font-weight:900; color:${c_deadline}; }
  /* ⛔⛔⛔ **字号全部按规范卡提到硬下限以上**（2026-11-23 调研）
     原：pickup 38px / trust 32px → **都低于 42px 硬下限**
     → 手机端只有 12.7 / 10.7 CSS px → 缩略图不可读
     ✅ 修法：pickup 44px（取货时间也是第二重要信息）、trust 42px（硬下限） */
  .pickup { font-size:44px; color:${c_text}; margin-top:10px; }
  .cta { font-size:${FS_CTA}px; color:${c_text_sub}; margin-top:16px; }
  .trust { font-size:${FS_TRUST}px; color:${c_trust}; margin-top:12px; }
  /* ⛔ 底部安全区：手机上最先被裁掉的就是画面最下缘
     → footer 的 padding-bottom 留 SAFE_BOTTOM（已在上面）*/
  .notice { position:absolute; bottom:14px; right:22px; font-size:22px; color:#BBBBBB; }
</style></head>
<body>
  <div class="banner">群内专享</div>
  <div class="header">
    ${bg_html}
    <div class="brand">${brand}</div>
    <div class="title">${title}</div>
    <div class="subtitle">${subtitle}</div>
  </div>
  <div class="items">
${items_html}
  </div>
  <div class="footer">
    <div class="deadline">⏰ ${deadline}</div>
    <div class="pickup">📍 ${pickup}</div>
    <div class="cta">${cta}</div>
${trust_html}
  </div>
  <div class="notice">${notice}</div>
${fit_js}
</body></html>
"""

ITEM_HTML = """    <div class="item${main_cls}">
${img_html}
      <div class="item-l">
${tag_html}        <div class="item-name">${name}</div>
${note_html}${limit_html}
      </div>
      <div class="price-box">
        <div class="price">${price}</div>
        <div class="price-unit">${unit}</div>
      </div>
    </div>"""


def check_layout() -> list[str]:
    """
    版面体检。

    ⛔⛔⛔ **底部安全区**（2026-11-23 调研规范卡）
      底部 ≥120px → 关键信息不能压在画面最下缘
      （手机上最先被折叠/裁掉的就是那里）

    ⛔ **总高不能超画布** → 否则底部被裁 = 信任条/CTA 直接没了
    """
    out = []
    if SAFE_BOTTOM < 120:
        out.append(f"底部安全区 {SAFE_BOTTOM}px < 120px")
    total = LAYOUT["header_h"] + LAYOUT["footer_h"]
    if total >= H:
        out.append(f"header+footer = {total}px 超过画布 {H}px")
    # ⛔⛔⛔ **footer 内容高度必须真的塞得下**（2026-11-23 实测踩到）
    #   写死高度 → 加 CTA/信任条就溢出 → **CTA 被裁掉，海报上根本看不见**
    #   → 这条断言是这类 bug 的唯一防线
    #   ⚠️ 不能拿「固定最大值」比 —— 那会在**没有信任条时也误报**
    #   → 必须按 spec 的真实内容算 → 见 calculate_footer_h
    #   （check_layout 没有 spec 时，只做「最坏情况能否塞下」的静态检查）
    #
    # ⛔⛔⛔ **2026-11-24 修正：这个静态检查是误报，删掉**
    #   原来拿最坏情况 474px 去比 LAYOUT["footer_h"]=420（兜底值）
    #   → 每次渲染都报"会被裁掉"，但渲染时用的是 calculate_footer_h(spec)
    #   → 实际 footer_h=474，内容刚好塞下 → **虚惊一场，还污染日志**
    #   真正的防线在 calculate_footer_h + render_html 里的 _need 兜底
    #   → 保留「画布装不装得下」的检查，那条是真问题
    worst = FOOTER_PAD_TOP + FOOTER_PAD_BOTTOM + 34   # +emoji 修正
    worst += int(FS_DEADLINE * LINE_H)
    worst += int(FS_PICKUP * LINE_H) + 10
    worst += int(FS_CTA * LINE_H) + 16
    worst += int(FS_TRUST * LINE_H) + 12
    if worst >= H:
        out.append(f"footer 最坏情况 {worst}px >= 画布 {H}px → 装不下，"
                   f"必须减少 footer 内容（去掉信任条或缩短文案）")
    # 字号硬下限
    for name, val, floor in (("单位", FS_PRICE_UNIT, 42), ("限购", FS_LIMIT, 42),
                              ("CTA", FS_CTA, 42), ("信任条", FS_TRUST, 42)):
        if val < floor:
            out.append(f"{name}字号 {val}px < 硬下限 {floor}px（手机端不可读）")
    if FS_PRICE < 72:
        out.append(f"价格字号 {FS_PRICE}px < 72px（达不到 WCAG 大字号门槛）")
    return out


def render_html(spec: PosterSpec, strict: bool = False) -> str:
    """
    渲染成 HTML。

    ⛔ **渲染前自动跑对比度自检**
    不达标 → 警告（strict=True 则抛异常）
    → 防止"改了配色忘了验"导致海报发出去字看不清
    """
    from string import Template
    fails = check_contrast()
    if fails:
        msg = ("⛔ 海报配色未过 WCAG AA：\n  " + "\n  ".join(fails))
        if strict:
            raise ValueError(msg)
        print(msg, file=sys.stderr)

    # ⛔⛔⛔ 价格合规（法规级）+ AI 图检查
    layout_issues = check_layout()
    for msg in layout_issues:
        print(f"⛔ 版面：{msg}", file=sys.stderr)

    price_issues = check_price_compliance(spec)
    ai_issues = check_ai_images(spec)
    trust_issues = check_trust_evidence(spec.trust)
    for msg in price_issues + ai_issues + trust_issues:
        print(f"⛔ {msg}", file=sys.stderr)
    items_html = []
    for i in spec.items:
        note_html = (f'        <div class="item-note">{i.note}</div>\n'
                     if i.note else "")
        limit_html = (f'        <div class="item-limit">{i.limit}</div>\n'
                      if i.limit else "")
        # ⛔ 有图才渲染图位；没图时**整张卡片不占位**（纯文字版）
        #    ⛔ 绝不填 AI 图（生鲜类目会露馅）
        if i.image and Path(i.image).exists():
            src = Path(i.image).resolve().as_uri()
            img_html = f'      <img class="item-img" src="{src}" />\n'
        else:
            img_html = ""
        # ⭐ 主推项加类名 + 角标（价值最高的产品置顶，京喜 AIDA 实证）
        main_cls = " main" if i.is_main else ""
        tag_html = ('        <div class="main-tag">主推</div>\n'
                    if i.is_main else "")
        # ⛔ 角标在 item-l 内部（不压图），缩进对齐 item-name
        items_html.append(Template(ITEM_HTML).substitute(
            name=i.name, note_html=note_html, limit_html=limit_html,
            img_html=img_html, main_cls=main_cls, tag_html=tag_html,
            price=i.price or "—", unit=i.unit or ""))

    trust_html = ""
    if spec.trust:
        trust_html = ('    <div class="trust">'
                      + "　".join(f"✓ {t}" for t in spec.trust[:3])
                      + "</div>")

    # ⛔⛔⛔ **版面按商品数自适应**（2026-11-23 实测踩到）
    #   写死高度 → 商品数一变就溢出 → 「元/箱」被裁掉一半 / CTA 消失
    lay = calculate_layout(spec)
    footer_h = lay["footer_h"]
    if lay["overflow"] > 0:
        print(f"⛔ 版面：商品 {len(spec.items)} 个，最小档仍溢出 "
              f"{lay['overflow']}px → 底部会被裁，请减少商品数",
              file=sys.stderr)
    # ⛔⛔⛔ **footer 真实内容校验**（2026-11-23 实测踩到）
    #   footer 内容溢出 → CTA 被裁 → 海报上看不见（成品实测确认）
    #   → 渲染前算一遍，不通过就**加高 footer**（宁可多留白）
    _need = (FOOTER_PAD_TOP + FOOTER_PAD_BOTTOM + 34
             + int(FS_DEADLINE * LINE_H)
             + (int(FS_PICKUP * LINE_H) + 10 if spec.pickup else 0)
             + (int(FS_CTA * LINE_H) + 16 if spec.cta else 0)
             + (int(FS_TRUST * LINE_H) + 12 if spec.trust else 0))
    if _need > footer_h:
        footer_h = _need
        lay["footer_h"] = footer_h

    # ⛔⛔⛔ **AI 背景图图层**（2026-11-24 新增）
    #    背景图 + 白色渐变蒙版 → 品牌名/标题保持可读（WCAG AA）
    bg_html = ""
    if spec.bg_image and Path(spec.bg_image).exists():
        try:
            bg_src = Path(spec.bg_image).resolve().as_uri()
            bg_html = (f'    <div class="bg-image" style="background-image:url(\'{bg_src}\');"></div>\n'
                       f'    <div class="bg-mask"></div>\n')
        except Exception:
            bg_html = ""

    return Template(HTML_TEMPLATE).substitute(
        W=spec.width, H=spec.height,
        c_bg=COLORS["bg"], c_brand=COLORS["brand"], c_price=COLORS["price"],
        c_price_bg=COLORS["price_bg"], c_text=COLORS["text"],
        c_text_sub=COLORS["text_sub"], c_line=COLORS["line"],
        c_trust=COLORS["trust"], c_deadline=COLORS["deadline"],
        c_banner=COLORS["banner"],
        FS_BRAND=FS_BRAND, FS_TITLE=FS_TITLE, FS_ITEM_NAME=FS_ITEM_NAME,
        FS_PRICE=FS_PRICE, FS_PRICE_UNIT=FS_PRICE_UNIT, FS_LIMIT=FS_LIMIT,
        FS_DEADLINE=FS_DEADLINE, FS_CTA=FS_CTA, FS_TRUST=FS_TRUST,
        SAFE_BOTTOM=SAFE_BOTTOM,
        header_h=LAYOUT["header_h"], footer_h=footer_h,
        items_gap=lay["items_gap"], item_pad_v=lay["item_pad_v"],
        item_pad_h=lay["item_pad_h"],
        img_main=lay["img_main"], img_sub=lay["img_sub"],
        brand=spec.brand, title=spec.title, subtitle=spec.subtitle,
        bg_html=bg_html,
        items_html="\n".join(items_html),
        deadline=spec.deadline, pickup=spec.pickup, cta=spec.cta,
        trust_html=trust_html, notice=spec.notice,
        fit_js=FIT_JS,
    )


def render_png(spec: PosterSpec, out_path: Path) -> Path:
    """渲染成 PNG（Chrome headless）。"""
    import subprocess
    import tempfile

    html = render_html(spec)
    tmp_html = Path(tempfile.gettempdir()) / "groupon_poster.html"
    tmp_html.write_text(html, encoding="utf-8")

    chrome = _find_chrome()
    if not chrome:
        raise RuntimeError("找不到 Chrome，无法渲染海报")
    cmd = [
        chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
        f"--window-size={spec.width},{spec.height}",
        f"--screenshot={out_path}",
        "--default-background-color=FFFFFFFF",
        # ⛔⛔⛔ **必须给 JS 时间跑完**（2026-11-23 实测踩到）
        #    没有这个参数 → 截图时自适应 JS 还没执行 → 拿到的是未调整的版
        #    → 底部照样被裁（截图快于 JS）
        "--virtual-time-budget=4000",
        tmp_html.as_uri(),
    ]
    subprocess.run(cmd, capture_output=True, timeout=60)
    if not out_path.exists():
        raise RuntimeError("Chrome 截图失败")
    return out_path


def _find_chrome() -> str | None:
    import glob
    cands = []
    for pat in [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]:
        cands += glob.glob(pat)
    return cands[0] if cands else None


if __name__ == "__main__":
    import sys
    sys.path.insert(0, r"C:\Users\cbw\Desktop\智能工作台\backend\pipeline\groupon")
    from parser import parse_groupon_text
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
    spec = build_poster_spec(
        p, highlight=["纯肉扇子骨", "现杀三黄鸡"], max_items=4,
        brand="佳佳鲜",
        # ⛔⛔⛔ **DEMO 里也不能出现高风险承诺**（2026-11-23 实测发现）
        #   原来这里写的是"坏了包赔" —— 恰恰是我自己在 check_trust_promises
        #   里警告的高风险承诺 → **代码示范了一个自己都说不该写的做法**
        #   → 更糟：DEMO 输出会被当成推荐用法
        #   ✅ 改成低风险且可验证的表述
        trust=["内蒙古直发", "当日现杀", "坏了当天处理"])
    out = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon\poster_v2.html")
    out.write_text(render_html(spec), encoding="utf-8")
    print(f"HTML: {out}")
    try:
        png = render_png(spec, out.with_suffix(".png"))
        print(f"PNG: {png}")
    except Exception as e:
        print(f"PNG 失败（HTML 可用）：{e}")
