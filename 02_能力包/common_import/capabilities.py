# -*- coding: utf-8 -*-
"""
能力包 · 一键导入（消除「要商家填 JSON」的障碍）
=====================================================

⭐ 为什么这个包是「跑通」的最后一块拼图
──────────────────────────────────────
2026-11-24 实测发现：商家不会填 JSON。
→ 「跑一天的经营」原本要商家从收银软件/表格复制 JSON 粘进文本框
→ **这一步会劝退 90% 的小老板** → 前面做的 74 个能力全白做

✅ 修法：**让商家用他已经有的东西**
  ① 微信群接龙文本（最常见）→ 直接粘 → 出订单
  ② Excel / CSV 文件 → 拖进来 → 出表格
  ③ 收银软件导出的列表 → 贴进来 → 出客户/订单

⛔ **全部本地解析，不联网、不上传、不花钱**
"""

from __future__ import annotations

import csv
import io
import re
import sys
from pathlib import Path

_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


# ═════════════════════════════════════════════════════════════════════
#  微信群接龙 → 订单（商家真实格式）
# ═════════════════════════════════════════════════════════════════════
# ⭐ 商家真实的接龙长这样（2026-11-24 实测各种变体）：
#    「张三 苹果2箱 牛奶1箱」      ← 一行多个商品
#    「李四：苹果1箱」
#    「王五 香蕉3斤」
#    「王小明 苹果3箱 牛奶2箱」
#    「赵六 预定扇子骨2片」
#    「孙七 要2只鸡」
#    「周八 苹果+1箱」              ← 口语 +1
#
# ⛔ 原 groupon 的 ORDER_LINE_RE 只认「商品名紧跟数量+有限单位」
#    → 单位表里没有「箱」→ 「苹果2箱」匹配不到
#    → 一行多个商品也认不全
#    → 所以这里**自己写**贴合商家真实格式的解析

_UNIT_RE = r"(箱|件|个|袋|盒|份|包|瓶|提|只|片|条|斤|公斤|千克|kg|g|斤半)"
# 商品+数量（数量在商品名后，带可选单位）
_ITEM_RE = re.compile(
    r"(?P<name>[一-龥A-Za-z][一-龥A-Za-z0-9]{0,11}?)"
    r"\s*(?:x|X|×|\*)?\s*"
    r"(?P<qty>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>" + _UNIT_RE + r")?")
# 口语 +N
_PLUS_RE = re.compile(r"(?P<name>[一-龥]{2,12}?)\s*\+\s*(?P<qty>\d+)")
# ⭐ 动词 + 数量 + 单位（**没有商品名**）：「要2只鸡」「来3箱苹果」
#    ⛔ 2026-11-24 实测踩到：原来只认「商品名+数量」
#       → 「要2只鸡」整行解析失败 → 进 unparsed → 商家看不到订单
_VERB_QTY_RE = re.compile(
    r"^(?:要|来|要|预定|预订|报|买|拿|整)+\s*(?P<qty>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>" + _UNIT_RE + r")\s*(?P<name>[一-龥A-Za-z]{1,12})?$")
# 报数动词前缀（要剥掉）
_VERB_PREFIX = re.compile(r"^(预定|预订|订|要|想要|需要|来|报|买)+")
# 买家名（行首）
_BUYER_RE = re.compile(r"^\s*([一-龥A-Za-z][一-龥A-Za-z0-9_\-]{0,11}?)\s*[:：,，]?\s+(.*)$")

# 行首黑名单（不是买家也不是订单）
_SKIP_LINE = re.compile(
    r"^(接龙|报名|今日|明天|团长|接龙开始|以上|名额|满|截止|温馨提示|请|群公告|"
    r"撤回|加入了群|邀请|领取|提示|配送|自提|地址|电话|备注|规则|说明)")

# ⛔⛔⛔ **规则句黑名单**（2026-11-24 脏数据压力测试抓到）
#    「每人限购5箱」「每人可买2箱」「限3斤以内」这类是**规则**，不是订单
#    → 原来被解析成商品「每人限购」数量5
#    → 商家看到一堆不存在的订单 → 不敢信平台了
#    ✅ 这些词出现在「商品名」位置时 → 整行不是订单
_RULE_WORDS = re.compile(
    r"(限购|可买|每人|每人限|限买|最多|最少|至少|不超过|不高于|不超|"
    r"起订|起送|满\s*\d|包邮|免运费|运费|自提|送货|上门|团长|"
    r"截止|结束|开始|报名|接龙|名额|库存|剩余|最后|抓紧|手慢无)")

# ⛔ **没有买家名 + 含规则词** → 一定不是订单
#    （真订单一定是「张三 苹果2箱」这种：有人名 + 商品 + 数量）


class GroupOrderImportCapability(Capability):
    """
    微信群接龙 / 报数文本 → 订单明细。

    ⭐ 商家的真实输入长这样：
        张三 苹果2箱 牛奶1箱
        李四 苹果1箱
        王五 香蕉3斤
        （有的还带「+1」「要2斤」这类口语）

    → 平台要能直接读懂，而不是让商家转成 JSON

    ⛔ **不确定的标出来让商家确认**（备货猜错 → 多了浪费、少了赔钱）
    """

    id = "import.group_orders"
    name = "微信接龙转订单"
    category = "一键导入"
    desc = "把微信群接龙/报数文本直接解析成订单（不确定的会标出来）"
    inputs = ["text", "products"]
    outputs = ["group_orders", "need_confirm", "unparsed", "buyers"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        text = inputs.get("text") or ""
        if not text.strip():
            return CapabilityResult(ok=False, error="没有文本",
                                    degrade="没有可解析的文本")

        known = inputs.get("products") or []
        known_names = [p.get("name", "") if isinstance(p, dict) else str(p)
                       for p in known]
        known_names = [n for n in known_names if n]

        price_map = {}
        for p in known:
            if isinstance(p, dict):
                try:
                    price_map[p.get("name", "")] = float(p.get("price") or 0)
                except (TypeError, ValueError):
                    pass

        # ⭐ **简称 → 全名匹配**（2026-11-24 实测踩到）
        #    已知商品表写「红富士苹果」，接龙里群友写「苹果」
        #    → 完全匹配不上 → 价格全是 None → 金额算不出
        #    → 商家看到一堆没价格的订单，还是得自己补
        #
        #    ✅ 做法：**后缀优先**
        #       「红富士苹果」的尾部「苹果」← 接龙里写的
        #    ⛔ 原来用 name[2:]（「红富士苹果」→「富士苹果」）→ 匹配不上
        #       而且会把 price_map 污染（简称 key 指向同价）
        for full in list(price_map.keys()):
            if len(full) > 2:
                price_map.setdefault(full[-2:], price_map[full])
                price_map.setdefault(full[-3:], price_map[full])

        orders, need_confirm, unparsed, buyers = [], [], [], set()

        for raw_line in text.split("\n"):
            line = raw_line.strip()
            if not line or _SKIP_LINE.match(line):
                continue
            # 去掉行内时间戳（群聊复制常带）
            line = re.sub(r"^\d{1,2}:\d{2}(:\d{2})?\s*", "", line).strip()

            buyer = ""
            m = _BUYER_RE.match(line)
            rest = line
            if m:
                cand = m.group(1)
                # 买家名不该是「商品+数量」的一部分
                if not re.match(r"^\d", cand) and len(cand) <= 8:
                    buyer = cand
                    rest = m.group(2)
                    buyers.add(cand)

            # ⛔⛔⛔ **规则句只在「没有买家名」时才判为规则**（2026-11-24 脏数据测试）
            #    「每人限购5箱」→ 没买家名 + 含规则词 → 不是订单 ✅
            #    「张三 库存苹果2箱」→ 有买家名 → 是订单 ✅
            #       （商品名里带"库存"两个字，不该被误伤）
            if not buyer and _RULE_WORDS.search(line):
                continue

            found = 0
            # ⓪ 「要2只鸡」：动词 + 数量 + 单位 +（可选）商品名
            vm = _VERB_QTY_RE.match(rest.strip())
            if vm:
                unit = vm.group("unit") or ""
                qty = float(vm.group("qty"))
                nm = (vm.group("name") or "").strip()
                if nm:
                    orders.append(self._mk(nm, qty, unit, buyer,
                                           price_map, known_names))
                    found += 1
            # ① 「+N」口语
            for pm in _PLUS_RE.finditer(rest):
                name = _VERB_PREFIX.sub("", pm.group("name"))
                if not name or name in ("苹果", ""):
                    pass
                if name:
                    orders.append(self._mk(name, 1.0, "", buyer, price_map,
                                           known_names))
                    found += 1
            # ② 商品+数量
            consumed = []
            for im in _ITEM_RE.finditer(rest):
                name = _VERB_PREFIX.sub("", im.group("name")).strip()
                qty = float(im.group("qty"))
                unit = im.group("unit") or ""
                # 排除明显不是商品名（纯数字、时间）
                if not name or len(name) < 2:
                    continue
                if name in ("元", "块", "折"):
                    continue
                orders.append(self._mk(name, qty, unit, buyer, price_map,
                                       known_names))
                found += 1
                consumed.append((im.start(), im.end()))

            if found == 0:
                if line and not line.startswith("接龙"):
                    unparsed.append(line)

        # 去掉「+N」被商品正则重复解析的（去重）
        seen = set()
        dedup = []
        for o in orders:
            k = (o["buyer"], o["product"], o["qty"], o["unit"])
            if k in seen:
                continue
            seen.add(k)
            dedup.append(o)
        orders = dedup

        # ⭐ **简称 → 标准名归一**（2026-11-24 实测踩到）
        #    价目表写「红富士苹果」，接龙里写「苹果」
        #    → 价格匹配上了（29.9），但名称没归一 → 被标「需确认」
        #    → 商家每次都要确认一遍 → 又一次摩擦
        #    ✅ 匹配上价格时，把商品名换成标准名
        std_name = {}
        for full in list(price_map.keys()):
            if full not in known_names:
                continue          # 只对「标准名」建简称索引
            std_name[full] = full
            if len(full) > 2:
                std_name.setdefault(full[-2:], full)
                std_name.setdefault(full[-3:], full)
        for o in orders:
            hit = std_name.get(o["product"])
            if hit and hit != o["product"]:
                o["product_std"] = hit
                o["product"] = hit

        # 真正认不出来的 → 需确认（名称可能解析错了）
        for o in orders:
            if known_names and o["product"] not in known_names:
                o["need_confirm"] = True
                need_confirm.append(o)

        ctx.cost(0.0, "接龙解析（本地规则）")
        return CapabilityResult(ok=True, outputs={
            "group_orders": orders, "need_confirm": need_confirm,
            "unparsed": unparsed, "buyers": sorted(buyers)},
            notes=[{"parsed": len(orders),
                    "need_confirm": len(need_confirm),
                    "unparsed": len(unparsed),
                    "buyers": len(buyers)}])

    @staticmethod
    def _mk(name, qty, unit, buyer, price_map, known_names):
        price = price_map.get(name)
        return {"product": name, "qty": qty, "unit": unit,
                "buyer": buyer, "price": price,
                "amount": round(float(qty or 0) * float(price or 0), 2)}


# ═════════════════════════════════════════════════════════════════════
#  Excel / CSV → 表格
# ═════════════════════════════════════════════════════════════════════
class TableImportCapability(Capability):
    """
    Excel / CSV → 结构化表格。

    ⭐ 商家从收银软件导出的是 Excel/CSV
       → 直接拖进来就行，不用改格式

    ⚠️ **不解析 xlsx 二进制**（那需要 openpyxl，会让 exe 变大）
       → 只支持 CSV（收银软件都能导出 CSV）
       → xlsx 请商家「另存为 CSV」
    """

    id = "import.table"
    name = "Excel/CSV 导入"
    category = "一键导入"
    desc = "把收银软件导出的 CSV 拖进来，自动认出表头"
    inputs = ["csv_text", "kind"]
    outputs = ["rows", "columns", "mapped"]
    status = "ready"

    ALIASES = {
        "customer": ["客户", "客户名", "姓名", "顾客", "会员", "买家", "昵称"],
        "amount": ["金额", "消费", "实收", "合计", "总额", "实付", "小计"],
        "orders": ["次数", "订单数", "笔数", "消费次数"],
        "product": ["商品", "品名", "货品", "名称", "单品"],
        "qty": ["数量", "件数", "公斤", "重量"],
        "price": ["单价", "价格"],
        "cost": ["成本", "进价", "进货价"],
        "channel": ["渠道", "支付方式", "付款方式", "来源"],
        "date": ["日期", "时间", "下单时间", "消费时间"],
        "phone": ["手机", "手机号", "电话", "联系方式"],
        "paid": ["是否付款", "已付", "支付状态", "状态"],
    }

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        raw = inputs.get("csv_text") or ""
        if not raw.strip():
            return CapabilityResult(ok=False, error="没有内容",
                                    degrade="没有可导入的表格内容")

        delim = "\t" if raw.count("\t") > raw.count(",") else ","
        try:
            reader = csv.reader(io.StringIO(raw), delimiter=delim)
            rows = [r for r in reader if any(str(c).strip() for c in r)]
        except Exception as e:
            return CapabilityResult(ok=False, error=f"表格解析失败: {e}",
                                    degrade="表格读不出来")

        if not rows:
            return CapabilityResult(ok=False, error="表格是空的",
                                    degrade="没有读到任何行")
        header = [str(c).strip() for c in rows[0]]
        body = rows[1:]

        mapping = {}
        for std, aliases in self.ALIASES.items():
            for i, h in enumerate(header):
                if h and any(a in h for a in aliases):
                    mapping[std] = i
                    break

        out_rows = []
        for r in body:
            rec = {}
            for std, idx in mapping.items():
                rec[std] = str(r[idx]).strip() if idx < len(r) else ""
            out_rows.append(rec)

        ctx.cost(0.0, "表格导入（本地解析）")
        return CapabilityResult(ok=True, outputs={
            "rows": out_rows, "columns": header,
            "mapped": mapping,
            "unmapped": [h for i, h in enumerate(header)
                          if i not in set(mapping.values())]},
            notes=[{"rows": len(out_rows), "mapped": len(mapping)}])


# ═════════════════════════════════════════════════════════════════════
#  标准化
# ═════════════════════════════════════════════════════════════════════
class NormalizeCapability(Capability):
    """
    把各类导入结果 → 平台标准格式（orders / customers / stock）。

    ⭐ 为什么要这一步：
       商家给的数据千奇百怪（表头叫法不同、数字带单位、日期格式不同）
       → 统一成一个格式，后面的能力才能直接用
       → **商家不用改自己的习惯**
    """

    id = "import.normalize"
    name = "数据标准化"
    category = "一键导入"
    desc = "把导入的表格/接龙统一成平台标准数据，自动认数字和单位"
    outputs = ["orders", "customers", "stock", "issues"]
    status = "ready"

    UNIT_ALIASES = {
        "斤": "斤", "kg": "斤", "公斤": "斤", "千克": "斤",
        "箱": "箱", "件": "件", "个": "个", "袋": "袋",
        "g": "克", "克": "克", "盒": "盒", "提": "提",
    }

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        rows = inputs.get("rows") or []
        if not rows:
            return CapabilityResult(ok=False, error="没有数据",
                                    degrade="没有可标准化的数据")

        orders, customers, stock, issues = [], [], [], []
        cust_index: dict[str, dict] = {}

        def num(v, row_no):
            if v is None or v == "":
                return None
            s = str(v).strip()
            for u, cn in self.UNIT_ALIASES.items():
                if s.endswith(u):
                    s = s[:-len(u)].strip()
                    break
            s = s.replace("¥", "").replace("￥", "").replace("元", "")
            s = s.replace(",", "").replace(" ", "")
            try:
                return float(s)
            except ValueError:
                issues.append(f"第 {row_no} 行「{v}」不是数字")
                return None

        for i, r in enumerate(rows):
            if not isinstance(r, dict):
                continue
            rn = i + 2
            if r.get("product") and (r.get("qty") or r.get("amount")):
                qty = num(r.get("qty"), rn)
                price = num(r.get("price"), rn)
                amt = num(r.get("amount"), rn)
                if amt is None and qty is not None and price is not None:
                    amt = round(qty * price, 2)
                orders.append({
                    "no": str(r.get("date", ""))[:19] or f"imp{i+1}",
                    "product": r.get("product", ""),
                    "qty": qty or 0,
                    "amount": amt or 0,
                    "cost": num(r.get("cost"), rn) or 0,
                    "channel": r.get("channel", "") or "未知",
                    "customer": r.get("customer", "") or "",
                    "paid": (str(r.get("paid", "是")).strip() not in
                             ("否", "未付", "欠", "0", "False", "false")),
                })

            name = (r.get("customer") or "").strip()
            if name:
                amt = num(r.get("amount"), rn) or 0
                c = cust_index.setdefault(name, {
                    "name": name, "amount": 0.0, "orders": 0,
                    "phone": r.get("phone", ""), "tags": [],
                    "last_buy_ts": 0})
                c["amount"] = round(c["amount"] + amt, 2)
                c["orders"] += 1
                if r.get("phone"):
                    c["phone"] = r["phone"]

        customers = list(cust_index.values())

        for r in rows:
            if isinstance(r, dict) and r.get("product") and r.get("qty"):
                q = num(r.get("qty"), i + 2)
                if q:
                    stock.append({"name": r["product"], "qty": q,
                                  "safety": 0, "locked": 0})

        ctx.cost(0.0, "数据标准化（本地解析）")
        return CapabilityResult(ok=True, outputs={
            "orders": orders, "customers": customers, "stock": stock,
            "issues": issues})


CAPABILITIES = [
    GroupOrderImportCapability(),
    TableImportCapability(),
    NormalizeCapability(),
]
