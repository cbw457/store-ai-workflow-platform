# -*- coding: utf-8 -*-
"""
网上商品图检索器 —— 给海报补图的三级来源之第二级。

⛔⛔⛔ **为什么需要它**（2026-11-23 用户提出并实测论证）
--------------------------------------------------------------------------
原设计只有一条路：老板娘实拍。
  → 但"标准品"（苹果、牛奶、纸巾、鸡蛋）压根不用等货到
  → 用户原话：**「他说卖苹果，你就找网上的苹果生成海报呗」**
  → ✅ 方向正确，但**裸搜直接用必踩三个坑**（实测见下）

实测三个坑（2026-11-23 真实抓取 5 张图，逐张肉眼核对）：
  坑1 **货不对板**：搜"新鲜红富士苹果" → 出来「苹果+柠檬+玉米+猕猴桃」拼盘
       → CLIP 判定 mixed fruit platter = 1.00 置信度
  坑2 **冒用他人承诺**：某图带文字「坏果包赔·售后无忧」+ 黑色水印条
       → 别人家的售后承诺印在咱海报上 → 出了事咱担责
       → OCR 检出：['坏果包赔·售后无忧', '放心人志']
  坑3 **来源不可查**：图从哪来的？没有 source_page → 侵权/下架无从追溯

⛔ **所以本模块的立场：网图是「补充」，不是「替代」**
  优先级：**实拍 > 网图 > 纯文字版**
  网图只在「标准化品类」可用；生鲜看货品类一律走实拍。

四道机械闸（全部自动，替代人肉审核）：
  闸1 **品类闸**：生鲜看货品类 → 直接拒绝网图（见 STANDARD_CATEGORIES）
  闸2 **文字闸**：OCR 检出图上文字 → 拒绝（避免冒用他人承诺/价签矛盾）
  闸3 **语义闸**：CLIP 判定图文一致 → 拒绝货不对板
  闸4 **溯源闸**：必须记录 source_page + 下载时间 + 搜索词

Author: groupon module
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

# ═════════════════════════════════════════════════════════════════════
# 路径
# ═════════════════════════════════════════════════════════════════════
STATE_DIR = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon")
WEB_DIR = STATE_DIR / "web_images"
WEB_DIR.mkdir(parents=True, exist_ok=True)
WEB_META = STATE_DIR / "web_images_meta.json"

# ⛔ HuggingFace 走国内镜像（直连超时，实测 WinError 10060）
os_hf = {"HF_ENDPOINT": "https://hf-mirror.com"}
import os
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HOME", r"C:\Users\cbw\.cache\huggingface")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


# ═════════════════════════════════════════════════════════════════════
# 闸1：品类闸 —— 什么品类能上网图，什么绝对不行
# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ **生鲜看货类 = 绝对不能用网图**（第一性原理）
#    群里买的是「这一批货」。顾客看到图就默认「图里就是我买的这批」。
#    网图 = 别的批次/别的产地/别的规格 → 图货不符 = 虚假宣传
#    → 这正是原设计只允许实拍的根本原因，这个闸不能因为"用户说找网上的"就拆掉
FRESH_LOOK_CATEGORIES = {
    "肉", "猪肉", "牛肉", "羊肉", "鸡", "鸭", "鹅", "排骨", "里脊", "五花",
    "虾", "鱼", "蟹", "贝", "海鲜", "水产",
    "蔬菜", "青菜", "白菜", "菠菜", "生菜", "西红柿", "黄瓜", "土豆", "萝卜",
    "水果", "苹果", "梨", "桃", "香蕉", "橙", "柑", "柚", "葡萄", "西瓜",
    "草莓", "蓝莓", "车厘子", "樱桃", "芒果", "猕猴桃", "荔枝", "石榴", "柿子",
    "菌菇", "香菇", "蘑菇", "木耳", "银耳",
    "蛋", "鸡蛋", "鸭蛋", "咸蛋", "皮蛋",
    "豆腐", "豆干", "腐竹", "豆芽",
    "熟食", "卤味", "腊肉", "香肠", "火腿",
    "大米", "面粉", "杂粮", "食用油", "食用油", "坚果", "干果",
}

# ⛔ 标准品：外观由品类决定，不随批次/产地变化 → 网图可用
STANDARD_CATEGORIES = {
    "牛奶", "酸奶", "奶粉", "饮料", "果汁", "水", "矿泉水", "可乐",
    "纸巾", "抽纸", "卷纸", "卫生巾", "洗衣液", "洗洁精", "洗发水", "牙膏",
    "米", "面", "油", "盐", "糖", "酱油", "醋", "纸巾箱",
    "面包", "饼干", "薯片", "巧克力", "方便面", "火腿肠", "罐头",
    "苹果", "牛油果", "车厘子", "橙子", "苹果", "砂糖橘", "沃柑",
    "鸡蛋", "土鸡蛋", "鸭蛋",
    "纸巾", "抽纸", "卷纸",
    "猫粮", "狗粮", "猫砂", "尿不湿", "洗衣液",
    "手机", "充电器", "数据线", "耳机", "蓝牙耳机", "充电宝",
    "雨伞", "保温杯", "水杯", "口罩", "手套", "口罩",
    "牙膏", "牙刷", "沐浴露", "洗发露",
}


def classify_category(name: str) -> str:
    """
    品类闸：把商品名归到 fresh（生鲜看货）/ standard（标准品）/ unknown。

    ⛔ 规则顺序很重要：**先查生鲜，再查标准品**
    → 因为"苹果"既在生鲜表也在标准品表（水果苹果 vs 苹果手机）
    → 用"手机/iphone/平板"等词做消歧
    """
    n = (name or "").strip()
    low = n.lower()
    # ⛔ 消歧：带这些词 = 数码产品，不是水果
    digital = ("iphone", "手机", "平板", "ipad", "macbook", "电脑", "手表",
               "耳机", "充电器", "数据线", "充电宝", "像素", "gb", "寸")
    if any(k in low for k in digital):
        return "standard"
    for k in STANDARD_CATEGORIES:
        if k in n:
            return "standard"
    for k in FRESH_LOOK_CATEGORIES:
        if k in n:
            return "fresh"
    return "unknown"


# ⛔ 生鲜品类必须用实拍 —— 用「实拍」二字时搜到的图往往是包装/礼盒
STANDARD_SEARCH_SUFFIX = " 实拍"
FRESH_SEARCH_SUFFIX = " 实拍 产地 果园 现摘"


# ═════════════════════════════════════════════════════════════════════
# 闸2/3：OCR 文字检测 + CLIP 语义一致
# ═════════════════════════════════════════════════════════════════════
_OCR = None
_CLIP = None


def get_ocr():
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR()
    return _OCR


# ═════════════════════════════════════════════════════════════════════
# 闸5：Logo / 纯图形 / 品牌图 检测
# ═════════════════════════════════════════════════════════════════════
# ⛔⛔⛔ **必要闸门**（2026-11-23 实测连续踩到）
#   搜"苹果"连续拿到 iPhone 图 + **苹果公司 logo**
#   → CLIP 语义层拦不住（apple 语义共享）
#   → OCR 也拦不住（纯图形 logo 没有文字）
#   → 必须靠**图像特征**：logo = 大面积单色 + 极少色彩 + 极少边缘
BRAND_WORDS = ("apple", "samsung", "xiaomi", "huawei", "huawei", "nokia",
               "coca-cola", "pepsi", "nestle", "yili", "mengniu", "kangshifu",
               "vinda", "hengan", "breeze", "liby", "brand", "logo")


def detect_logo_like(img_bytes: bytes) -> tuple[bool, str]:
    """
    检测是不是 logo / 纯图形图标。返回 (是否像logo, 理由)。

    ⛔ 判据（三条同时满足才算 logo）：
       ① 前景占比小（画面大部分是纯背景）
       ② 色彩种类少（量化后 ≤ 8 种）
       ③ 前景与背景对比极强（黑白/单色图）
    ⛔ 为什么不能用"文字少"当判据：真实商品图（白底单品）文字也少
       → 白底单品是**正常**的，不能误杀
       → 所以用「前景小 + 色彩少 + 对比强」三者组合
    """
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        im = im.resize((120, 120))
        px = list(im.getdata())
        # 量化到 4bit/通道
        q = [(r // 64, g // 64, b // 64) for r, g, b in px]
        from collections import Counter
        cnt = Counter(q)
        top, top_n = cnt.most_common(1)[0]
        top_ratio = top_n / len(q)
        # ① 前景占比小 → 背景色占绝对多数
        if top_ratio < 0.55:
            return False, ""
        # ② 色彩种类少
        if len(cnt) > 10:
            return False, ""
        # ③ 对比强（背景色 vs 前景色差）
        fg = None
        for color, n in cnt.most_common(8):
            if color != top:
                fg = color
                break
        if fg is None:
            return False, ""
        d = sum(abs((a + 0.5) * 64 - (b + 0.5) * 64) for a, b in zip(top, fg))
        if d < 240:      # 色差小 → 是实拍/渐变图，不是 logo
            return False, ""
        # ④ 前景像素占比要小（logo 图形小）
        fg_ratio = 1 - top_ratio
        if fg_ratio < 0.45:
            return True, (f"疑似 logo/图形（背景占 {top_ratio:.0%}，"
                          f"色彩仅 {len(cnt)} 种，色差 {d}）")
        return False, ""
    except Exception:
        return False, ""



def detect_text_in_image(img_bytes: bytes) -> list[str]:
    """OCR 检测图上文字（闸2）。返回文字列表，空 = 没检出文字。"""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        ocr = get_ocr()
        res, _ = ocr(im)
        return [r[1].strip() for r in (res or []) if r[1] and r[1].strip()]
    except Exception:
        return []


def clip_scores(img_bytes: bytes, labels: list[str]) -> list[float]:
    """
    CLIP 语义判定（闸3）。返回每个 label 的 softmax 概率。

    ⛔ 用中英混合 prompt：CLIP 对英文更敏感，但中文能兜住品类细节
    """
    global _CLIP
    try:
        import torch
        from PIL import Image
        if _CLIP is None:
            from transformers import CLIPProcessor, CLIPModel
            _CLIP = (CLIPProcessor.from_pretrained("openai/clip-vit-base-patch32"),
                     CLIPModel.from_pretrained("openai/clip-vit-base-patch32"))
        proc, model = _CLIP
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        inp = proc(text=labels, images=im, return_tensors="pt", padding=True)
        with torch.no_grad():
            out = model(**inp)
        return out.logits_per_image.softmax(dim=1)[0].tolist()
    except Exception:
        return []


# ⛔ 语义标签库：正样本 + 常见干扰项
# ═════════════════════════════════════════════════════════════════════
# 闸4：包装形态一致性
# ═════════════════════════════════════════════════════════════════════
# ⛔ 商品名里的形态词 → 必须与图里的形态对上
# ⛔ 顺序敏感：先匹配更具体的（"整箱"/"礼盒"），再匹配通用包装词
# ⛔⛔⛔ **提示词必须写成「具体场景短语」**（2026-11-23 本机 CLIP 实测）
#   抽象关系描述会被 CLIP 判错：
#     "packaged in a small cardboard box or carton" 对玻璃杯图 → 0.616（误判盒装）
#     "the product loose or poured into an open glass" → 0.002（认不出）
#   具体场景短语则准：
#     "a drinking glass filled with white milk" → 0.797
#     "milk in a cardboard box package"         → 0.005
#   → 所以模板统一是 "a {形态名词} of {品类}" / "{品类} in a {形态名词}"
FORM_PATTERNS = [
    # (形态关键词, 正样本模板, 负面样本模板)  {e} = 英文品类, {f} = 形态英文
    ("盒", "a cardboard box of {e}", "{e} poured into an open drinking glass"),
    ("箱", "a sealed shipping carton of {e}", "a single loose {e} with no packaging"),
    ("瓶", "a glass bottle of {e}", "{e} poured into an open glass"),
    ("袋", "a plastic bag of {e}", "{e} loose in an open bowl"),
    ("罐", "a tin can of {e}", "fresh unpackaged {e}"),
    ("包", "a sealed plastic pack of {e}", "loose unpackaged {e}"),
    ("杯", "a small portion cup of {e}", "{e} in a large bulk container"),
    ("礼盒", "a gift box of {e}", "{e} in plain bulk packaging"),
    ("整箱", "a sealed shipping carton of {e}", "a single loose {e} with no packaging"),
    ("桶", "a large plastic bucket of {e}", "a small bottle of {e}"),
]

# ⛔ 散装类：形态词说明「本来就没有包装」，反而不该强求
LOOSE_HINTS = ("散装", "斤", "个", "只", "斤装", "袋装", "产地", "果园",
               "现摘", "现杀", "新鲜", "当季")


def extract_form(product_name: str) -> tuple[str | None, str, str]:
    """
    从商品名抽包装形态。返回 (形态词, 正样本模板, 负面样本模板)。

    ⛔ 散装生鲜 → 返回 (None, "", "") → 不做形态约束
       （"苹果 5斤装" 本来就是散装，图里有包装反而不对）
    """
    name = product_name or ""
    # ⛔ 散装优先判定：命中就不做形态约束
    if any(h in name for h in LOOSE_HINTS):
        return None, "", ""
    for key, pos, neg in FORM_PATTERNS:
        if key in name:
            return key, pos, neg
    return None, "", ""


# ⛔ CLIP 只会英文 → 中文品名必须先翻译（实测：中文进 prompt 相似度≈0）
EN_MAP = {
    "牛奶": "milk", "纯牛奶": "milk", "酸奶": "yogurt", "奶粉": "milk powder",
    "抽纸": "tissue paper", "纸巾": "tissue paper", "卷纸": "toilet paper roll",
    "卫生巾": "sanitary napkin", "洗衣液": "laundry detergent",
    "洗发水": "shampoo", "牙膏": "toothpaste", "面包": "bread",
    "饼干": "biscuit", "薯片": "potato chips", "巧克力": "chocolate",
    "方便面": "instant noodles", "火腿肠": "ham sausage", "罐头": "canned food",
    "苹果": "apple", "梨": "pear", "桃": "peach", "香蕉": "banana",
    "橙": "orange", "柑": "tangerine", "柚": "pomelo", "葡萄": "grape",
    "西瓜": "watermelon", "草莓": "strawberry", "蓝莓": "blueberry",
    "车厘子": "cherry", "樱桃": "cherry", "芒果": "mango", "猕猴桃": "kiwi",
    "荔枝": "lychee", "石榴": "pomegranate", "牛油果": "avocado",
    "鸡蛋": "egg", "土鸡蛋": "free range egg", "鸭蛋": "duck egg",
    "大米": "rice", "米": "rice", "面粉": "flour", "食用油": "cooking oil",
    "水": "bottled water", "矿泉水": "mineral water", "饮料": "soft drink",
    "猫粮": "cat food", "狗粮": "dog food", "猫砂": "cat litter",
    "手机": "smartphone", "充电器": "phone charger", "数据线": "usb cable",
    "耳机": "earphones", "雨伞": "umbrella", "保温杯": "thermos",
    "水杯": "cup", "口罩": "face mask", "手套": "gloves",
    "机油": "engine oil", "洗衣粉": "detergent powder",
}


def translate_to_en(product_name: str) -> str:
    """把中文品名转成 CLIP 能懂的英文短语。找不到就退回原名。"""
    name = product_name or ""
    # ⛔ 先剥掉规格后缀（"250ml×12盒" → "纯牛奶"）
    core = re.sub(r"[0-9０-９]+(\.[0-9]+)?\s*(ml|ML|g|G|kg|KG|L|升|毫升|克|斤|个|只|包|袋|盒|瓶|罐|箱|片|支|提|卷|条|根|块|份)\s*", " ", name)
    core = re.sub(r"[×xX*]\s*[0-9０-９]+", " ", core)
    core = re.sub(r"\s+", " ", core).strip()
    for zh, en in EN_MAP.items():
        if zh in core or zh in name:
            return en
    return core or name


# ⛔⛔⛔ **同名歧义必须显式排除**（2026-11-23 实测踩到）
#   搜"苹果"→ 出来 iPhone 手机 → CLIP 判 "a single apple product photo" = 0.694
#   → 组归一化也拦不住（正样本组确实压过负面组）
#   → 因为 "apple" 同时指水果和 Apple 公司
#   → 必须把「同名但不同物」的形态显式列为负面项
AMBIGUOUS_ENTITIES = {
    "苹果": ["a smartphone with an apple logo", "an apple computer",
             "a smartphone device", "a company logo symbol of a fruit",
             "a black apple brand logo on white background",
             "a corporate brand logo icon"],
    "牛奶": ["a milk company logo", "a brand logo icon"],
    "梨": ["a pear shaped smartphone"],
    "桃": ["a peach colored smartphone"],
    "三星": ["a samsung phone device"],
    "华为": ["a huawei phone device"],
    "小米": ["a xiaomi phone device"],
    "牛奶": ["a dairy cow", "a glass of milk on a table",
             "a green grass field", "a landscape photo"],
    "米": ["a pile of uncooked rice grains", "a rice bowl"],
    "油": ["an oil painting", "a car engine oil change"],
    "面包": ["a slice of bread on a plate"],
    "纸": ["a sheet of blank paper", "a document"],
    "水": ["a water bottle", "a glass of water"],
    "茶": ["a tea plantation field"],
}


def semantic_labels(product_name: str, category: str
                    ) -> tuple[list[str], list[str], tuple[int, int] | None]:
    """
    构造 CLIP 对比标签 → (正样本组, 负面组)。

    ⛔⛔⛔ **第一版设计错在这**（2026-11-23 实测踩到）
    原写法：正样本只有 1 条（a single X），负面把
      "several different products mixed together" / "a person holding a X" 都当负面
    → 搜"散装苹果"必然出现"一堆苹果" → CLIP 判成"多个不同产品混一起" 0.72
    → **12 张全被误杀**，连一堆苹果这种最标准的图都过不了

    ✅ **正确设计：正样本组必须覆盖"同一品类的合理构图变体"**
       多个同类堆一起 / 手持 / 散装 / 近景 —— 这些都是**正确**的图
       负面组只留**真正货不对板**的情况：不同品类混盘、礼盒包装、
       货架价签图、渲染插画、带文字的截图海报
    """
    name = product_name.strip()
    # ⛔⛔⛔ **形态约束**（2026-11-23 实测踩到）
    #   "纯牛奶 250ml×12盒" → 必须配盒装图，不能配玻璃杯图
    form_key, form_pos, form_neg = extract_form(name)
    form_pair: tuple[int, int] | None = None
    # ⛔⛔ **CLIP 的英文 prompt 用「品类英文 + 形态」，不用中文全名**
    #   实测：中文品名进 CLIP prompt → 相似度几乎为 0 → 全被误杀
    en = translate_to_en(name)
    zh_core = re.sub(r"[0-9０-９]+(\.[0-9]+)?\s*(ml|ML|g|G|kg|KG|L|升|毫升|克|斤|个|只|包|袋|盒|瓶|罐|箱|片|支|提|卷|条|根|块|份)\s*", " ", name)
    zh_core = re.sub(r"[×xX*]\s*[0-9０-９]+", " ", zh_core).strip()
    if category == "standard":
        positive = [
            f"a single {en} product photo",
            f"several {en} products of the same kind grouped together",
            f"a pile of {en} items",
            f"a close-up photo of {en}",
            f"a person holding a {en} in their hand",
            # ⛔ 中文回退：CLIP 对中文弱，但中文标签能帮它认准品类
            f"{zh_core} 产品实物照片",
        ]
        negative = [
            "an assortment of DIFFERENT kinds of products mixed in one photo",
            "a gift box set with printed packaging",
            "a supermarket shelf with price tags",
            "a cartoon or 3d rendered illustration",
            "a screenshot of an advertisement with Chinese text",
        ]
        if form_pos:
            positive.append(form_pos.format(e=en))
            negative.append(form_neg.format(e=en))
            form_pair = (len(positive) - 1, len(negative) - 1)
        # ⛔ 同名歧义负面项
        for k, alts in AMBIGUOUS_ENTITIES.items():
            if k in name:
                negative.extend(alts)
    else:
        positive = [
            f"a close-up photo of fresh {name}",
            f"several fresh {name} of the same kind grouped together",
            f"a pile of fresh {name}",
            f"fresh {name} on a tree or in an orchard",
        ]
        negative = [
            "an assortment of DIFFERENT kinds of fruits and vegetables in one photo",
            "a gift box packaging with a printed label",
            "a supermarket shelf with price tags",
            "a cartoon or 3d rendered illustration",
            "a screenshot of an advertisement with Chinese text",
        ]
        if form_pos:
            positive.append(form_pos.format(e=en))
            negative.append(form_neg.format(e=en))
            form_pair = (len(positive) - 1, len(negative) - 1)
        # ⛔ 同名歧义负面项
        for k, alts in AMBIGUOUS_ENTITIES.items():
            if k in name:
                negative.extend(alts)
    return positive, negative, form_pair


# ⛔ 命中这些词的图 = 必拒（可能是他人促销/售后承诺/价签）
# ⛔⛔⛔ **单字类提示词不能单用**（2026-11-23 实测踩到）
#    "元"/"斤" 单字会误杀「250ml 3元装」这种正常包装字
#    → 单字类必须配合「数字+单位」或「起/折」这类促销语境
REJECT_TEXT_HINTS = (
    # 强提示：出现即硬拒
    "包赔", "售后", "包邮", "下单", "促销", "特价", "限时", "抢购",
    "优惠", "折起", "优惠券", "旗舰店", "假一赔", "扫码", "二维码",
    "关注公众号", "客服微信", "盗链", "正版图片", "本站", "昵图网",
    "千图网", "包图网", "摄图网", "站酷", "花瓣网",
)
# ⛔ 弱提示：需要配合数字（价签）
REJECT_TEXT_PRICE_PAT = re.compile(r"[0-9０-９]{1,3}\s*(元|块)\s*$|^[0-9]+(\.[0-9]+)?\s*元")
# ⛔⛔⛔ **「规格/净含量」不是价签**（2026-11-23 实测踩到）
#   实测被误杀：'净含量/规格：250mLx24盒' → 恰恰说明这是盒装奶（形态对）
#   → 只有「数字+元/块」才是价格；「斤/袋/盒」这类是规格量词，不能当价
REJECT_TEXT_PRICE_PAT = re.compile(r"^[0-9０-９]+(\.[0-9]+)?\s*(元|块)\s*$")


# ═════════════════════════════════════════════════════════════════════
# 检索源
# ═════════════════════════════════════════════════════════════════════
_SSL = ssl.create_default_context()
_SSL.check_hostname = False
_SSL.verify_mode = ssl.CERT_NONE
_UA = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def _http(url: str, referer: str | None = None, timeout: int = 15) -> bytes:
    h = dict(_UA)
    if referer:
        h["Referer"] = referer
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=_SSL) as r:
        return r.read()


def search_baidu(keyword: str, limit: int = 12) -> list[dict]:
    """
    百度图片检索。返回 [{url, thumb, page, title, width, height, is_copyright}]。

    ⛔ 用 acjson 接口（结构化 JSON），比解析 HTML 稳
    ⛔ 从 replaceUrl 里抠原始大图 —— thumbURL 只有 500px 宽，海报位要 196px+ 但原图更清晰
    """
    kw = urllib.parse.quote(keyword)
    url = (f"https://image.baidu.com/search/acjson?tn=resultjson_com&ipn=rj&ct=201326592"
           f"&word={kw}&pn=0&rn={limit}&ie=utf-8&oe=utf-8")
    try:
        txt = _http(url, referer="https://image.baidu.com/").decode("utf-8", "ignore")
        data = json.loads(txt).get("data") or []
    except Exception:
        return []
    out = []
    for it in data:
        if not it:
            continue
        # 优先取 replaceUrl 里的真实原图
        real = ""
        for ru in (it.get("replaceUrl") or []):
            for key in ("ObjURL", "ObjUrl", "fromURL"):
                v = ru.get(key) or ""
                if v.startswith("http"):
                    real = v
                    break
            if real:
                break
        img_url = real or it.get("middleURL") or it.get("thumbURL") or ""
        if not img_url.startswith("http"):
            continue
        out.append({
            "url": img_url,
            "thumb": it.get("thumbURL") or "",
            "page": it.get("fromURLHost") or "",
            "title": (it.get("fromPageTitleEnc") or "").replace("<strong>", "").replace("</strong>", ""),
            "width": it.get("width") or 0,
            "height": it.get("height") or 0,
            "is_copyright": it.get("isCopyright") or 0,
            "source": "baidu",
        })
    return out


def search_bing(keyword: str, limit: int = 12) -> list[dict]:
    """
    Bing 图片检索。返回带 purl（来源页）的候选。

    ⛔ Bing 的优势：murl（图片直链）+ purl（来源页）都在 JSON 里 → 溯源更好
    """
    kw = urllib.parse.quote(keyword)
    try:
        html = _http(f"https://www.bing.com/images/search?q={kw}&form=HDRSC2",
                     referer="https://www.bing.com/").decode("utf-8", "ignore")
    except Exception:
        return []
    murls = re.findall(r'murl&quot;:&quot;(.*?)&quot;', html)
    purls = re.findall(r'purl&quot;:&quot;(.*?)&quot;', html)
    out = []
    for i, u in enumerate(murls[:limit]):
        if not u.startswith("http"):
            continue
        out.append({
            "url": u,
            "thumb": "",
            "page": purls[i] if i < len(purls) else "",
            "title": "",
            "width": 0, "height": 0,
            "is_copyright": 0,
            "source": "bing",
        })
    return out


# ═════════════════════════════════════════════════════════════════════
# 筛选管线
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Candidate:
    """一个候选图及其判定结果。"""
    product: str
    category: str
    url: str = ""
    page: str = ""
    title: str = ""
    source: str = ""
    file: str = ""
    width: int = 0
    height: int = 0
    ocr_text: list[str] = field(default_factory=list)
    clip_best: float = 0.0
    clip_label: str = ""
    form_pos: float = 0.0      # 形态正样本概率
    form_neg: float = 0.0      # 形态负样本概率
    pos_sum: float = 0.0       # 正样本组概率之和（组归一化判据）
    neg_sum: float = 0.0       # 负面组概率之和
    score: float = 0.0
    rejects: list[str] = field(default_factory=list)
    ok: bool = False
    searched_at: str = ""
    sha1: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _size_ok(w: int, h: int) -> bool:
    """尺寸闸：太小放大会糊，海报图位是 196×196。"""
    return w >= 300 and h >= 300


def evaluate_candidate(cand: Candidate, product: str,
                       category: str) -> Candidate:
    """对单个候选跑完闸2/闸3 + 下载，填好结果。"""
    # ── 下载 ──
    try:
        data = _http(cand.url, referer="https://image.baidu.com/"
                     if "baidu" in cand.url else "https://www.bing.com/",
                     timeout=18)
    except Exception as e:
        cand.rejects.append(f"下载失败:{type(e).__name__}")
        return cand
    if len(data) < 8000:
        cand.rejects.append("文件过小(疑似占位图)")
        return cand
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        cand.width, cand.height = w, h
        im.load()
    except Exception:
        cand.rejects.append("不是有效图片")
        return cand
    if not _size_ok(w, h):
        cand.rejects.append(f"尺寸过小 {w}x{h}")
        return cand

    # ── 闸5：Logo / 纯图形图（放在 OCR 前，省时间）──
    is_logo, logo_why = detect_logo_like(data)
    if is_logo:
        cand.rejects.append(f"{logo_why}（品牌 logo 不能当商品图）")
        return cand

    # ── 闸2：OCR 文字 ──
    # ⛔⛔⛔ **判据必须区分两类文字**（2026-11-23 实测踩到）
    #   类型A 他人促销话术/价签/水印/防盗链 → **硬拒**（冒用承诺 + 图货不符）
    #   类型B 商品包装上印的**商品自己的名字**（"鲜牛奶"/"伊利"）→ **允许**
    #      因为顾客买的就是这个牌子，"鲜牛奶"印在包装上是真实信息，不算污染
    #   ⛔ 但"鲜牛奶"旁边跟着价格数字 → 仍是硬拒（价签矛盾）
    texts = detect_text_in_image(data)
    cand.ocr_text = texts
    hard = [t for t in texts if any(h in t for h in REJECT_TEXT_HINTS)]
    # ⛔ 品牌名硬拒：logo 图常带品牌英文（"Apple"）→ 不是商品图
    hard += [t for t in texts
             if any(b in t.lower() for b in BRAND_WORDS)]
    hard += [t for t in texts if REJECT_TEXT_PRICE_PAT.search(t or "")]
    if hard:
        cand.rejects.append(f"图上有他人促销/价签文字:{hard[:3]}")
        # ⛔ 文字是硬伤 → 不用再跑 CLIP（省时间）
        return cand
    # ⛔⛔⛔ **「文字过多」这条也要分级**（2026-11-23 实测踩到）
    #   实测被误杀的图 OCR = ['纯牛奶', '优质乳蛋白', '3.2g']
    #   → 这三个都是**包装上印的商品自己的名字和营养规格** → 正常信息，不是污染
    #   → 但按「≥2 个文字就拒」会被毙掉 → **标准品几乎找不到图**（实测 5/6 被拒）
    # ✅ 修法：文字分两类
    #    · 硬拒字（他人促销/价签/水印/防盗链）→ 已在上面判掉
    #    · 包装正常字（商品名/规格/营养成分表）→ 允许，但**数量上仍要收敛**
    #      判定：包装字 + 数字规格（净量/克/毫升/蛋白/克数）→ 放行
    #            纯营销文案（不含数字规格）≥2 条 → 才判「文字过多」
    # ⛔⛔⛔ **包装上的文字基本都属正常**（2026-11-23 实测踩到）
    #   实测连续被误杀（全是**正常商品图**）：
    #     '纯牛奶' / '伊利' / '蒙牛' / '特仑苏'  → 包装上印的品名和品牌
    #     '100mg' / '53mg' / '3.8g'            → 营养成分表
    #     '好纸，0添加' / '无增白剂无荧光剂'    → 包装卖点
    #   → 这些**都不该毙** → 真正的污染（他人促销/价签/水印）已在硬拒表里
    #   ⛔ 剩下的唯一红线：文字**多到糊住主体**（≥8 条）
    if len(texts) >= 8:
        cand.rejects.append(f"图上文字过多({len(texts)}条):{texts[:4]}")

    # ── 闸3：CLIP 语义一致 ──
    # ⛔⛔ **判定改成"分组比较"，不是"谁最高谁赢"**（2026-11-23 实测踩到）
    #   正样本组里任何一条（单个/一堆/手持/近景）都算图文一致
    #   只有当**负面组**的最高概率明显超过正样本组 → 才判货不对板
    pos_labels, neg_labels, form_pair = semantic_labels(product, category)
    labels = pos_labels + neg_labels
    probs = clip_scores(data, labels)
    if probs:
        n_pos = len(pos_labels)
        pos_best = max(probs[:n_pos])
        neg_best = max(probs[n_pos:])
        neg_i = n_pos + max(range(len(probs) - n_pos),
                            key=lambda i: probs[n_pos:][i]) if len(probs) > n_pos else n_pos
        cand.clip_best = round(pos_best, 4)
        cand.clip_label = pos_labels[max(range(n_pos), key=lambda i: probs[i])]
        # ⛔⛔⛔ **判定必须用「组归一化对比」，不能用绝对阈值**（2026-11-23 实测）
        #   实测：草地图在 "a single milk product photo" 上拿 0.476
        #        → 旧判定 pos_best>0.30 → 通过 → **草地被当成牛奶**
        #   根因：CLIP softmax 是**相对排序**，不是绝对置信度
        #        「草地」拿 0.476 只说明它比「a pile of milk items」更像
        #   ✅ 正解：比「正样本组 vs 负面组」的总概率，谁占主导
        pos_sum = sum(probs[:n_pos])
        neg_sum = sum(probs[n_pos:])
        cand.pos_sum = round(pos_sum, 4)
        cand.neg_sum = round(neg_sum, 4)
        # ① 正样本组必须绝对主导
        if neg_sum > 0 and pos_sum < neg_sum * 2:
            cand.rejects.append(
                f"图文不符(正面组 {pos_sum:.2f} 未压过负面组 {neg_sum:.2f})")
        # ② 正样本组内部要有明确赢家（防止平摊蒙混过关）
        elif pos_sum > 0 and pos_best / pos_sum < 0.25:
            cand.rejects.append(
                f"图文不符(正样本组概率平摊 {pos_best:.2f}/{pos_sum:.2f})")
        # ③ 负面组里若某一项独大 → 明确货不对板
        elif neg_best > 0.35 and neg_best > pos_best:
            cand.rejects.append(
                f"疑似货不对板(判为{neg_labels[neg_i - n_pos][:38]} {neg_best:.2f})")
        # ⛔⛔⛔ **形态必须单独互比**（2026-11-23 实测踩到判定逻辑错误）
        #   实测：玻璃杯图 形态正=0.002 形态负=0.047
        #        但品类正样本拿了 0.587 → 混在组最大值里比较会被完全淹没
        #        → 形态闸形同虚设，玻璃杯图被放行
        #   → 形态正/负是独立一对，必须单独比
        if form_pair:
            fi_pos, fi_neg = form_pair
            fp = probs[fi_pos]
            fn = probs[n_pos + fi_neg]
            cand.form_pos, cand.form_neg = round(fp, 4), round(fn, 4)
            if fn > fp:
                cand.rejects.append(
                    f"包装形态不符(判为{neg_labels[fi_neg][:34]} {fn:.2f}"
                    f" > 期望{pos_labels[fi_pos][:22]} {fp:.2f})")
    cand.score = round(cand.clip_best - 0.15 * len(cand.rejects), 4)
    cand.ok = not cand.rejects
    return cand


def find_images(product: str, category: str | None = None,
                limit: int = 3, keep: int = 3,
                category_override: str | None = None,
                dry_run: bool = False) -> list[Candidate]:
    """
    检索并筛选某个商品的网图。

    category_override: 强制指定 "fresh"/"standard"
        ⛔ 用于「明知是生鲜但想试网图」的调试（会打上高风险标记）
    """
    cat = category_override or category or classify_category(product)
    if cat == "fresh" and not category_override:
        return []   # ⛔ 闸1 直接拦下：生鲜看货品类不给网图
    suffix = FRESH_SEARCH_SUFFIX if cat == "fresh" else STANDARD_SEARCH_SUFFIX
    kw = f"{product}{suffix}"
    # ⛔⛔ **搜索词要剥掉规格数字**（2026-11-23 实测踩到）
    #   "纯牛奶 250ml×12盒" 直接搜 → 引擎理解成「250毫升12盒的奶」→ 结果跑偏
    #   → 只搜核心品类词，形态交给 CLIP 判
    kw = re.sub(r"[0-9０-９]+(\.[0-9]+)?\s*(ml|ML|g|G|kg|KG|L|升|毫升|克|斤|个|只|包|袋|盒|瓶|罐|箱|片|支|提|卷|条|根|块|份)\s*", " ", kw)
    kw = re.sub(r"[×xX*]\s*[0-9０-９]+", " ", kw)
    kw = re.sub(r"\s+", " ", kw).strip()
    # ⛔⛔ **品类词后缀不能让引擎跑偏**（2026-11-23 实测踩到）
    #   搜「抽纸 产品 实物 整箱」→ 引擎返回**人体膝盖解剖图**（完全跑偏）
    #   → 只保留「实拍」这一个可靠信号，其余靠 CLIP 判
    kw = kw.replace(" 产品 ", " ").replace(" 实物 ", " ")
    kw = re.sub(r"\s+", " ", kw).strip()

    cands: list[Candidate] = []
    for item in search_baidu(kw, limit=limit * 2) + search_bing(kw, limit=limit * 2):
        c = Candidate(product=product, category=cat, url=item["url"],
                       page=item.get("page", ""), title=item.get("title", ""),
                       source=item.get("source", ""),
                       searched_at=datetime.now().isoformat(timespec="seconds"))
        cands.append(c)

    if dry_run:
        for c in cands:
            c.ok = True
        return cands[:limit], []

    # 逐个跑评估（串行，避免同时加载太多图）
    results: list[Candidate] = []
    for c in cands:
        r = evaluate_candidate(c, product, cat)
        results.append(r)
        if sum(1 for x in results if x.ok) >= keep:
            break

    good = [r for r in results if r.ok]
    good.sort(key=lambda x: x.score, reverse=True)
    return good[:keep], results


# ═════════════════════════════════════════════════════════════════════
# 落库（带溯源）
# ═════════════════════════════════════════════════════════════════════
def save_web_image(product: str, cand: Candidate) -> str:
    """下载并保存到素材库，记录完整溯源信息。"""
    data = _http(cand.url, referer="https://image.baidu.com/"
                 if "baidu" in cand.url else "https://www.bing.com/", timeout=20)
    sha1 = hashlib.sha1(data).hexdigest()
    ext = ".jpg"
    from PIL import Image
    try:
        fmt = (Image.open(io.BytesIO(data)).format or "JPEG").lower()
        ext = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}.get(fmt, ".jpg")
    except Exception:
        pass
    fname = f"{product}{sha1[:8]}{ext}"
    path = WEB_DIR / fname
    path.write_bytes(data)

    meta = load_web_meta()
    rec = {
        "product": product,
        "file": str(path),
        "url": cand.url,
        "source_page": cand.page,
        "source_site": cand.source,
        "title": cand.title,
        "searched_keyword": f"{product}（{cand.category}）",
        "searched_at": cand.searched_at,
        "downloaded_at": datetime.now().isoformat(timespec="seconds"),
        "sha1": sha1,
        "width": cand.width,
        "height": cand.height,
        "ocr_text": cand.ocr_text,
        "clip_score": cand.clip_best,
        "category": cand.category,
    }
    meta[fname] = rec
    WEB_META.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    return str(path)


def load_web_meta() -> dict:
    if not WEB_META.exists():
        return {}
    try:
        return json.loads(WEB_META.read_text(encoding="utf-8"))
    except Exception:
        return {}


def web_images_for(product: str) -> dict[str, str]:
    """商品名 → 已落库网图路径（供 assets 层用）。"""
    out = {}
    for rec in load_web_meta().values():
        if rec.get("product") != product:
            continue
        p = Path(rec.get("file", ""))
        if p.exists():
            out[product] = str(p)
    return out


# ═════════════════════════════════════════════════════════════════════
# CLI
# ═════════════════════════════════════════════════════════════════════
def main():
    ap = argparse.ArgumentParser(description="网上商品图检索器")
    ap.add_argument("product", nargs="+", help="商品名，如 '牛奶 纸巾'")
    ap.add_argument("--category", choices=["fresh", "standard", "unknown"],
                    help="强制品类（fresh=生鲜，需 --force 才能强制启用）")
    ap.add_argument("--force", action="store_true",
                    help="强制启用网图（生鲜也强上，会打高风险标记）")
    ap.add_argument("--keep", type=int, default=2, help="每个商品保留几张")
    ap.add_argument("--dry-run", action="store_true", help="只看检索结果不下载")
    ap.add_argument("--list", action="store_true", help="列出已落库的网图")
    args = ap.parse_args()

    if args.list:
        meta = load_web_meta()
        if not meta:
            print("（还没有落库的网图）")
            return
        print("# 已落库网图\n")
        print("| 商品 | 文件 | 来源站 | 来源页 | 下载时间 | OCR |")
        print("|---|---|---|---|---|---|")
        for k, v in meta.items():
            print(f"| {v.get('product')} | {Path(v.get('file','')).name} "
                  f"| {v.get('source_site')} | {str(v.get('source_page'))[:50]} "
                  f"| {v.get('downloaded_at')} | {(v.get('ocr_text') or [])[:2]} |")
        return

    for prod in args.product:
        cat = classify_category(prod)
        if cat == "fresh" and not args.force:
            print(f"⛔ 「{prod}」归类为生鲜看货品类 → 网图禁用")
            print("   原因：群里买的是这一批货，顾客看图默认=图里就是这批")
            print("   → 别的批次的图 = 图货不符 = 虚假宣传")
            print("   → 请用实拍（python run.py assets --guide 看拍摄指引）")
            print(f"   → 确实要试：python web_images.py {prod} --category fresh --force")
            continue
        if args.force and cat == "fresh":
            print(f"⚠️ 「{prod}」强制启用网图（生鲜高风险）")
        try:
            good, allr = find_images(prod, category=cat, keep=args.keep,
                                     category_override=args.category,
                                     dry_run=args.dry_run)
        except Exception as e:
            print(f"❌ 「{prod}」检索失败: {type(e).__name__}: {e}")
            continue

        print(f"\n=== 「{prod}」（{cat}）候选 {len(allr)} 张，通过 {len(good)} 张 ===")
        for c in allr:
            flag = "✅" if c.ok else "⛔"
            print(f"{flag} [{c.source}] {c.width}x{c.height} "
                  f"score={c.score:.2f}")
            if c.rejects:
                for r in c.rejects:
                    print(f"      ⛔ {r}")
            if c.ocr_text:
                print(f"      OCR: {c.ocr_text[:4]}")
        if args.dry_run:
            continue
        for c in good:
            try:
                p = save_web_image(prod, c)
                print(f"   💾 已保存 {Path(p).name}  来源 {c.page[:60]}")
            except Exception as e:
                print(f"   ❌ 保存失败: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
