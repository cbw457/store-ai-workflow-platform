# -*- coding: utf-8 -*-
"""
团购文案校验器 —— 找出「她每天在犯但自己看不见」的问题。

这个模块是整个工具的**核心价值**：不是帮老板娘写得更好看，
而是**在她发出去之前，把会导致客诉/漏单/纠纷的问题拦下来**。

问题类型（全部来自真实案例）：
  A. 数字冲突 —— 文字里的价格/数量与海报/报数格式对不上（🔴 客诉级）
  B. 时间矛盾 —— 取货日期与星期对不上、截单早于当前（🔴 客诉级）
  C. 覆盖不全 —— 海报有 N 个商品，报数格式只覆盖 M 个（M<N → 漏单）
  D. 虚假宣传 —— 绝对化用语、"精品"类无依据修饰（🟠 平台处罚风险）
  E. 交易缺失 —— 无售后/退换/储存/产地说明（🟠 售后纠纷）
  F. 表达缺失 —— 报数格式不清晰、单位不统一、缺 CTA

每条问题都带：等级、证据（原文片段）、为什么危险、怎么改。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from parser import GrouponPost, Product, normalize_time


LEVEL_BLOCK = "blocker"     # 🔴 必须改，不改会出事
LEVEL_WARN = "warn"         # 🟠 应该改
LEVEL_INFO = "info"         # 🟡 可以改

LEVEL_ORDER = {LEVEL_BLOCK: 0, LEVEL_WARN: 1, LEVEL_INFO: 2}

LEVEL_CN = {LEVEL_BLOCK: "🔴 严重", LEVEL_WARN: "🟠 警告", LEVEL_INFO: "🟡 建议"}


@dataclass
class Issue:
    code: str
    level: str
    title: str
    why: str                    # 为什么危险
    evidence: str = ""          # 证据（原文片段）
    fix: str = ""               # 怎么改
    where: str = ""             # 位置（哪个商品/哪个区块）

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "level": self.level,
            "level_cn": LEVEL_CN.get(self.level, self.level),
            "title": self.title,
            "why": self.why,
            "evidence": self.evidence,
            "fix": self.fix,
            "where": self.where,
        }


# ═════════════════════════════════════════════════════════════════════
# 词表
# ═════════════════════════════════════════════════════════════════════
# 绝对化用语 —— 广告法高危
# ⚠️⛔⛔ **单字词必须带排除上下文**（2026-11-23 实测踩到）
#    "最" 单字做子串匹配 → "我最爱吃" "最后一档" "最晚取货" 全部误报
#    "第一" → "第一时间抢购" 误报
#    → 误报比漏报更致命：老板娘天天看到假警报 → 直接关掉工具 → 漏报就真出事了
#    做法：单字词配"排除词"；多字词（"最好""第一品牌"）可以直接匹配
ABSOLUTE_WORDS = [
    # 多字词 —— 本身就有明确违法含义，直接匹配
    "国家级", "世界级", "销量第一", "绝无仅有", "史无前例",
    "全网最低", "历史最低", "买贵退差", "最好", "最佳", "最优",
    "最强", "独家", "第一品牌", "顶级", "极致", "排名第一",
    # ⛔⛔⛔ **比较广告（2026-11-23 加）**——《广告法》第十三条
    #    不得贬低其他经营者 → "比超市便宜""比谁都便宜"都是违法比较
    "比超市便宜", "比菜场便宜", "比菜市场便宜", "比网上便宜",
    "比双十一便宜", "比某宝便宜", "比谁都便宜", "比别家便宜",
]

# 单字/双字词 —— 需要排除常见正常搭配
# ⚠️⛔⛔ **排除词不能包含「违规词本身」**（2026-11-23 对抗审稿抓到 P0 漏检）
#    原来："最" 的排除词含「最低价」、"第一" 的排除词含「第一名」
#    → "本店最低价" → 挖掉"最低价" → "最"没命中 → **漏检**
#    → "第一名" → 挖掉"第一名" → "第一"没命中 → **漏检**
#    → 讽刺的是："全网最低"能命中（多字词），单字形态反而漏了
#    ✅ 修法：排除词只放**正常语义**的搭配，且不能包含被查词本身
ABSOLUTE_SINGLE = {
    "最": ["最爱", "最后", "最晚", "最快", "最新", "最大", "最小",
           "最高", "最终", "最多", "最少", "最佳选择", "最近", "最初",
           "最初始", "最后一天"],
    "第一": ["第一时间", "第一次", "第一口", "第一时间联系", "第一时间回"],
}

# 无依据修饰（"精品"如果没有分级标准支撑 → 虚假宣传风险）
UNSUPPORTED_MODIFIERS = ["精品", "优质", "特级", "极品", "顶级", "高级"]

# 售后/交易必备项
REQUIRED_INFO = {
    "售后说明": r"(售后|退换|退款|坏了|变质|不满意|包赔|赔付|坏包|无理由)",
    "储存方式": r"(储存|冷藏|冷冻|保存|解冻|冷藏保存|冷冻保存)",
    "产地来源": r"(产地|原产地|来自|厂家|牧场|基地|哪里)",
    "到货通知": r"(到货|送达|领取通知|取货凭证|签收)",
    "运费说明": r"(运费|自提|送货|包邮|配送)",
}


def _contains_any(text: str, words: list[str]) -> list[str]:
    hits = []
    for w in words:
        if w in text:
            hits.append(w)
    return hits


def _find_absolute_words(text: str) -> list[str]:
    """
    找绝对化用语，**带排除上下文**。

    ⚠️⛔⛔ **误报比漏报更致命**（2026-11-23 实测踩到）
    "我最爱吃这个" / "最后一档" / "最晚取货" / "第一时间抢购"
    → 单字子串匹配全部误报
    → 老板娘天天看到假警报 → 关掉工具 → **漏报就真出事**
    → 所以单字词必须排除常见正常搭配
    """
    hits = _contains_any(text, ABSOLUTE_WORDS)
    for word, excludes in ABSOLUTE_SINGLE.items():
        if word not in text:
            continue
        # 把所有排除搭配的位置挖掉，再看还剩不剩这个字
        rest = text
        for ex in excludes:
            rest = rest.replace(ex, "")
        if word in rest:
            hits.append(word)
    return hits


# 商品名修饰词 —— 匹配时忽略（"纯肉扇子骨" vs "带肉扇子骨" 的"纯"/"带"是描述修饰）
_NAME_NOISE = {"纯", "带", "肉", "精品", "优质", "新鲜", "现杀", "现", "鲜",
               "手", "工", "特", "级", "装", "份", "真空", "免洗", "即食"}


def _name_tokens(name: str) -> set[str]:
    """把商品名拆成实词集合（去掉修饰噪声字）。"""
    return {ch for ch in name if ch not in _NAME_NOISE and not ch.isspace()}


def _fuzzy_match_product(name: str,
                          poster_items: list[dict]) -> dict | None:
    """
    模糊匹配商品名。

    ⛔⛔ 为什么必须有（2026-11-23 实测）：
    文字「纯肉扇子骨」vs 海报「带肉扇子骨」—— 是同一个货，
    但价格 7.49 vs 7.9 **冲突**。
    精确匹配失败 → 冲突漏检 → 这正是校验器最该抓的东西。

    判据：去噪后实词集合有 ≥2 个相同字，且长度差 ≤2 → 认为是同一商品。

    ⚠️⛔⛔ **但必须加「末位字必须相同」的约束**（2026-11-23 回归测试抓到）
    实测误配：「牛肋排」被配到「牛肋条」
      → 去噪后 {牛,肋,排} vs {牛,肋,条} → 共有 2 字 → 阈值通过 → 误配！
      → 但"肋排"和"肋条"是**完全不同的部位**，价差 24 元/斤
      → 误报"价格冲突" = 天天假警报 → 老板娘关掉工具 → 真冲突也拦不住

    修法：**末尾实词字必须相同**（扇子骨的"骨"、肋条的"条"）
    → 「纯肉扇子骨」vs「带肉扇子骨」：末字都是"骨" → 仍匹配 ✓
    → 「牛肋排」vs「牛肋条」：末字"排"≠"条" → 拒绝 ✓
    """
    if not name:
        return None
    mine = _name_tokens(name)
    if len(mine) < 2:
        return None
    best = None
    best_score = 0
    for it in poster_items:
        nm = str(it.get("name", "")).strip()
        if not nm:
            continue
        if abs(len(nm) - len(name)) > 2:
            continue
        theirs = _name_tokens(nm)
        common = len(mine & theirs)
        if common < 2:
            continue
        # ⛔ 末位实词字必须一致（部位词不能错配）
        my_last = _last_token(name)
        it_last = _last_token(nm)
        if my_last and it_last and my_last != it_last:
            continue
        if common > best_score:
            best_score = common
            best = it
    return best if best_score >= 2 else None


def _last_token(name: str) -> str:
    """取名称末尾的"实词字"（去掉修饰尾字如"级""装"）。"""
    s = re.sub(r"(级|装|礼盒|盒)$", "", name.strip())
    return s[-1] if s else ""


# ═════════════════════════════════════════════════════════════════════
# 时间比较（截单/取货 是否已过去）
# ═════════════════════════════════════════════════════════════════════
def _now_cn() -> str:
    """当前时间 → 和 normalize_time 同样的格式（今日 HH:MM）。"""
    import datetime
    n = datetime.datetime.now()
    return f"今日 {n.hour:02d}:{n.minute:02d}"


def _parse_cn_dt(s: str) -> tuple[int, int] | None:
    """
    把规范化的时间文本转成可比较的 (日偏移, 分钟数)。

    支持：
      "今日 21:00" / "明日 08:30" / "昨日 23:00"
    """
    m = re.match(r"(今日|明日|昨日|前日|后日)\s*(\d{1,2}):(\d{2})",
                 (s or "").strip())
    if not m:
        # ⛔⛔⛔ **必须支持 ISO 格式**（2026-11-23 对抗审稿抓到 P1）
        #    原来：只认中文格式 → "2026-11-23 18:00:00" 静默返回 None
        #    → 截单过期检查**完全不触发** → 还以为"没过期"
        #    ✅ 修法：ISO / 带空格的通用格式都解析
        import datetime as _dt
        raw = (s or "").strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%dT%H:%M", "%Y/%m/%d %H:%M"):
            try:
                d = _dt.datetime.strptime(raw, fmt)
            except ValueError:
                continue
            n = _dt.datetime.now()
            delta = (d.date() - n.date()).days
            return delta, d.hour * 60 + d.minute
        # 纯 "HH:MM" → 当天
        m2 = re.match(r"^(\d{1,2}):(\d{2})$", raw)
        if m2:
            return 0, int(m2.group(1)) * 60 + int(m2.group(2))
        return None
    day = {"今日": 0, "明日": 1, "昨日": -1, "前日": -2, "后日": 2}[m.group(1)]
    hh = int(m.group(2))
    mi = int(m.group(3))
    return day, hh * 60 + mi


def _deadline_passed(deadline: str, now: str) -> bool | None:
    """截单时间是否已过。无法判断时返回 None（不误报）。"""
    d = _parse_cn_dt(deadline)
    n = _parse_cn_dt(now)
    if not d or not n:
        return None
    day_off, mins = d
    now_off, now_mins = n
    return (day_off, mins) < (now_off, now_mins)


def _pickup_passed(pickup: str, now: str) -> bool | None:
    """
    取货日期是否已过。

    pickup 格式 "11-24（周二）" 或 "12-31"。
    比较到**当天结束**（取货日当天去拿货不算过期）。
    """
    m = re.match(r"(\d{1,2})-(\d{1,2})", (pickup or "").strip())
    if not m:
        return None
    mon, day = int(m.group(1)), int(m.group(2))
    import datetime
    today = datetime.date.today()
    try:
        d = datetime.date(today.year, mon, day)
    except ValueError:
        return None
    # 跨年：12 月的取货 vs 现在是 1 月 → 取货在下一年
    if d < today - datetime.timedelta(days=180):
        try:
            d = datetime.date(today.year + 1, mon, day)
        except ValueError:
            return None
    # 取货日当天不算过期（当天 23:59 之前都算还能取）
    return d < today


# ═════════════════════════════════════════════════════════════════════
# 校验器
# ═════════════════════════════════════════════════════════════════════
class GrouponChecker:
    """
    团购文案校验器。

    用法：
        post = parse_groupon_text(raw)
        issues = GrouponChecker().check(post, poster_items=[...])
    """

    def check(self, post: GrouponPost,
              poster_items: list[dict] | None = None,
              current_time: str | None = None) -> list[Issue]:
        """
        poster_items: 从海报 OCR 出来的商品列表，
                     每项形如 {"name": "带肉扇子骨", "price": 7.9,
                               "unit": "元/斤", "limit": "进群专享"}
        """
        issues: list[Issue] = []
        issues += self._check_price_consistency(post, poster_items)
        issues += self._check_time_consistency(post, current_time)
        issues += self._check_coverage(post, poster_items)
        issues += self._check_compliance(post, poster_items)
        issues += self._check_comparative_ad(post)
        issues += self._check_required_info(post)
        issues += self._check_expression(post)

        # 按严重度排序
        issues.sort(key=lambda i: LEVEL_ORDER.get(i.level, 9))
        return issues

    # ── A. 数字冲突 ────────────────────────────────────────────
    def _check_price_consistency(self, post: GrouponPost,
                                 poster_items: list[dict] | None) -> list[Issue]:
        out: list[Issue] = []
        if not poster_items:
            return out

        for p in post.products:
            if p.price is None:
                continue
            # 在海报里找同名/近似名商品
            # ⛔⛔ **必须做模糊匹配**（2026-11-23 实测踩到）
            #    真实案例：文字写「纯肉扇子骨」，海报写「带肉扇子骨」
            #    → 精确匹配失败 → **价格冲突被漏检** → 客诉拦不住
            #    做法：先精确/包含匹配，再退到「共有 2 字以上实词」的相似匹配
            hit = None
            for it in poster_items:
                nm = str(it.get("name", "")).strip()
                if not nm:
                    continue
                if p.name == nm or p.name in nm or nm in p.name:
                    hit = it
                    break
            if not hit:
                hit = _fuzzy_match_product(p.name, poster_items)
            if not hit:
                continue
            pp = hit.get("price")
            if pp is None:
                continue
            try:
                pp = float(pp)
            except (TypeError, ValueError):
                continue
            if abs(pp - p.price) > 0.001:
                out.append(Issue(
                    code="PRICE_CONFLICT",
                    level=LEVEL_BLOCK,
                    title=f"「{p.name}」价格与海报不一致",
                    why=(f"文字里写 {p.price} 元/斤，海报上写 {pp} 元/斤。"
                         f"群成员看到海报和文字对不上，会按低的那个理解或直接投诉。"
                         f"差价 {abs(pp - p.price):.2f} 元/斤，10 斤就是 "
                         f"{abs(pp - p.price) * 10:.0f} 元。"),
                    evidence=f"文字：{p.price} 元/斤 ｜ 海报：{pp} 元/斤",
                    fix=f"统一成同一个数（建议 {p.price} 或 {pp} 均可），"
                        f"并把海报改掉。",
                    where=p.name,
                ))
        return out

    # ── B. 时间矛盾 ────────────────────────────────────────────
    def _check_time_consistency(self, post: GrouponPost,
                                current_time: str | None) -> list[Issue]:
        out: list[Issue] = []

        # 截单时间缺失
        if not post.deadline_raw:
            out.append(Issue(
                code="NO_DEADLINE",
                level=LEVEL_BLOCK,
                title="没有截单时间",
                why="没有明确截止点，群友会一直拖到很晚才下单，"
                    "你只能一直在线等，最后收单收不全。",
                fix="加一行「⏰截单时间：今晚 X 点」。",
                where="截单区块",
            ))

        # ⛔⛔⛔ **截单时间是否已经过去**（2026-11-23 对抗审稿抓到）
        #    原来：`current_time` 参数**收了但从来没用** → 形同虚设
        #    → 老板娘半夜复制昨天的文案重发 → 截单时间写着"今晚9点"，
        #      但实际是凌晨 → 群友以为还能下单 → 下了单你却已经收摊
        #    → 这正是最典型的"工具该拦但没拦"
        now = current_time or _now_cn()
        if post.deadline:
            passed = _deadline_passed(post.deadline, now)
            if passed is True:
                out.append(Issue(
                    code="DEADLINE_PASSED",
                    level=LEVEL_BLOCK,
                    title="截单时间已经过了",
                    why=(f"截单时间是「{post.deadline_raw}」，"
                         f"但现在已经是 {now}。群友看到这条会以为还能下单，"
                         f"下了单你却已经收摊 —— 这是最容易被投诉的情况。"),
                    evidence=f"截单：{post.deadline_raw} ｜ 现在：{now}",
                    fix="把截单时间改成还没到的时刻，"
                        "或者撤掉这条消息、重新发一轮。",
                    where="截单区块",
                ))

        # 取货日期是否已经过去
        if post.pickup:
            pickup_passed = _pickup_passed(post.pickup, now)
            if pickup_passed is True:
                out.append(Issue(
                    code="PICKUP_PASSED",
                    level=LEVEL_BLOCK,
                    title="取货日期已经过了",
                    why=(f"取货时间「{post.pickup_raw}」已经过去了。"
                         f"这条文案发出去，群友按旧日期来取货会白跑一趟。"),
                    evidence=f"取货：{post.pickup_raw} ｜ 现在：{now}",
                    fix="更新成新的取货日期。",
                    where="取货区块",
                ))

        # 取货日期 vs 星期
        if post.pickup_raw and post.pickup_weekday:
            m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日?", post.pickup_raw)
            if m:
                mon, day = int(m.group(1)), int(m.group(2))
                wd_map = {"一": 0, "二": 1, "三": 2, "四": 3,
                          "五": 4, "六": 5, "日": 6, "天": 6}
                wch = post.pickup_weekday[-1]
                if wch in wd_map:
                    import datetime
                    y = datetime.date.today().year
                    d = None
                    try:
                        d = datetime.date(y, mon, day)
                    except ValueError:
                        # ⛔⛔⛔ **非法日期必须报警**（2026-11-23 对抗审稿抓到 P2 漏检）
                        #    原来：`except ValueError: pass` → 静默吞掉
                        #    → "2 月 30日"（根本不存在）→ 无报警
                        #    → 群友问"几号取货" → 老板娘自己都答不上来
                        #    → 这比星期写错更严重
                        out.append(Issue(
                            code="INVALID_PICKUP_DATE",
                            level=LEVEL_BLOCK,
                            title=f"取货日期不存在：{post.pickup_raw}",
                            why=(f"{mon} 月 {day} 日这个日期根本不存在"
                                 f"（{y} 年）。群友问起来没人能答，"
                                 f"而且这通常意味着日期是抄错的。"),
                            evidence=post.pickup_raw,
                            fix="改成真实存在的日期。",
                            where="取货区块",
                        ))
                    if d is not None:
                        # Python: Monday=0；中文周几 周一=1
                        real = d.isoweekday()   # 1=周一 ... 7=周日
                        claimed = wd_map[wch] + 1  # 周一=1 ... 周日=7
                        if real != claimed:
                            real_cn = "一二三四五六日"[real - 1]
                            out.append(Issue(
                                code="WEEKDAY_MISMATCH",
                                level=LEVEL_BLOCK,
                                title=f"取货日期与星期对不上（{post.pickup_raw}）",
                                why=(f"{mon} 月 {day} 日实际是周{real_cn}，"
                                     f"文案写的是{post.pickup_weekday}。"
                                     f"群友按星期来安排时间，会白跑一趟 —— "
                                     f"这是最容易引发集体投诉的类型。"),
                                evidence=post.pickup_raw,
                                fix=f"改成「{mon} 月 {day} 日（周{real_cn}）」，"
                                    f"或换一个真正是周{post.pickup_weekday[-1]}的日期。",
                                where="取货区块",
                            ))

        return out

    # ── C. 覆盖不全 ────────────────────────────────────────────
    def _check_coverage(self, post: GrouponPost,
                        poster_items: list[dict] | None) -> list[Issue]:
        out: list[Issue] = []
        if not poster_items:
            return out

        # 海报商品名集合
        poster_names = [str(it.get("name", "")).strip() for it in poster_items
                        if str(it.get("name", "")).strip()]
        text_names = [p.name for p in post.products if p.name]

        # ⛔⛔⛔ **必须把「报数格式里已覆盖的商品」也算进去**（对抗审稿抓到 P1 误报）
        #    原来：只比对 poster_names vs text_names
        #    → 报数格式写「扇子骨 2 片」，文字商品叫「纯肉扇子骨」，
        #      海报叫「带肉扇子骨」→ 报"带肉扇子骨没报数格式"
        #    → 但它**明明就在报数格式里** → 假警报
        #    → 9 个海报商品全被报缺失 → 老板娘直接关掉工具
        covered_names = list(text_names)
        for ex in post.order_examples:
            nm = re.split(r"\s+", ex.strip())[0] if ex.strip() else ""
            if nm:
                covered_names.append(nm)
        missing = [n for n in poster_names if not any(
            n in t or t in n for t in covered_names)]

        if missing:
            out.append(Issue(
                code="POSTER_ITEMS_NOT_IN_TEXT",
                level=LEVEL_BLOCK,
                title=f"海报上 {len(missing)} 个商品在文字里没有报数格式",
                why=(f"海报列了 {len(poster_names)} 个商品，文字只给了 "
                     f"{len(text_names)} 个的报数格式。群友看到海报上的其他商品，"
                     f"不知道该怎么报数 —— 要么不报（漏单），要么乱报（你无法统计）。"),
                evidence="、".join(missing[:8])
                        + ("…" if len(missing) > 8 else ""),
                fix=("把每个海报商品都补进报数格式，例如「"
                     + " / ".join(f"{n} X" for n in missing[:5])
                     + ("…" if len(missing) > 5 else "")
                     + "」。或者：文字只留主打商品，海报改成与文字一致。"),
                where="报数格式",
            ))

        # 报数格式里的商品名是否都能对上商品
        for ex in post.order_examples:
            nm = re.split(r"\s+", ex.strip())[0] if ex.strip() else ""
            if nm and text_names and not any(
                    nm in t or t in nm for t in text_names):
                out.append(Issue(
                    code="ORDER_FORMAT_UNKNOWN_ITEM",
                    level=LEVEL_WARN,
                    title=f"报数格式里的「{nm}」在商品列表里找不到",
                    why="群友按这个格式报数，你统计时无法对应到商品，"
                        "分拣时会出错。",
                    evidence=ex,
                    fix=f"统一叫法：商品列表里叫「{nm}」还是别的名字？"
                        f"两处保持一致。",
                    where="报数格式",
                ))
        return out

    # ── D. 虚假宣传 ────────────────────────────────────────────
    def _check_compliance(self, post: GrouponPost,
                          poster_items: list[dict] | None = None) -> list[Issue]:
        out: list[Issue] = []
        # 只查文字部分（商品块 + 标题 + 口号），不含报数格式
        scope = post.title + " " + post.slogan
        for p in post.products:
            scope += " " + p.raw_name + " " + p.desc + " " + p.recipe

        hits = _find_absolute_words(scope)
        if hits:
            out.append(Issue(
                code="ABSOLUTE_WORD",
                level=LEVEL_BLOCK,
                title=f"出现绝对化用语：{'、'.join(hits)}",
                why=("《广告法》第九条禁止使用绝对化用语。"
                     "微信群虽然不是公开广告，但「最」「第一」这类词一旦被截图"
                     "发到小红书/12315，是可以直接投诉的。"
                     "而且你没法举证「最」到底指什么。"),
                evidence="、".join(hits),
                fix=("换个说法：「最」→ 「今天推荐」「回头客常买」；"
                     "「第一」→ 删掉；「全网最低」→ 「群内专享价」。"),
                where="正文",
            ))

        mod = _contains_any(scope, UNSUPPORTED_MODIFIERS)
        if mod:
            out.append(Issue(
                code="UNSUPPORTED_MODIFIER",
                level=LEVEL_WARN,
                title=f"出现无依据修饰词：{'、'.join(mod)}",
                why=("「精品/优质」需要有明确分级标准（肥瘦比、等级、产地）才站得住。"
                     "没有标准就宣称，属于虚假宣传；"
                     "有纠纷时拿不出依据。"),
                evidence="、".join(mod),
                fix=("要么补上依据（如「精品前腿肉」→「前腿肉，肥瘦约 2:8」），"
                     "要么改成中性描述（去掉「精品」）。"),
                where="正文",
            ))

        # ⛔⛔⛔ **海报上的合规词也要查**（2026-11-23 实测补上）
        #    真实案例：海报上 6 个商品写「精品前腿肉/精品梅花肉/精品中排…」
        #    → 文案里没有「精品」，但**海报上有** → 漏检
        #    → 而海报才是群友实际看到的那张图（更可能被截图举报）
        if poster_items:
            poster_scope = " ".join(
                f"{it.get('name','')} {it.get('limit','')}"
                for it in poster_items)
            pmod = _contains_any(poster_scope, UNSUPPORTED_MODIFIERS)
            if pmod:
                out.append(Issue(
                    code="UNSUPPORTED_MODIFIER_POSTER",
                    level=LEVEL_WARN,
                    title=f"海报上有无依据修饰词：{'、'.join(pmod)}",
                    why=("海报上的「精品」同样需要分级标准支撑。"
                         "群友截图发到群里/小红书时，海报比文字传播得更广，"
                         "风险更高。"),
                    evidence="、".join(pmod),
                    fix=("给商品补上客观标准（如「肥瘦比约 2:8」「精选肋条段」），"
                         "或去掉「精品」改成中性描述。"),
                    where="海报",
                ))

            # ⛔⛔⛔ **海报上的绝对化用语也要查**（2026-11-23 对抗审稿抓到 P0 漏检）
            #    原来：对海报只跑 UNSUPPORTED_MODIFIERS，**从不跑 _find_absolute_words**
            #    → 海报写「销量第一精品前腿肉」→ 完全无报警
            #    → 而海报才是群友实际看到的那张图（更可能被截图举报）
            pabs = _find_absolute_words(poster_scope)
            if pabs:
                out.append(Issue(
                    code="ABSOLUTE_WORD_POSTER",
                    level=LEVEL_BLOCK,
                    title=f"海报上有绝对化用语：{'、'.join(pabs)}",
                    why=("《广告法》第九条禁止绝对化用语。"
                         "海报比文字传播得更广（群友会截图发小红书），"
                         "风险更高，而且海报一旦发出去就是既成事实。"),
                    evidence="、".join(pabs),
                    fix=("删掉或改写：「第一」→ 删掉；「最」→ 「今天推荐」；"
                         "「全网最低」→ 「群内专享价」。"),
                    where="海报",
                ))

            # ⛔⛔⛔ **限购只在海报上** —— 必须真正生效（2026-11-23 对抗审稿抓到 P0 漏检）
            #    原来：`not any(p.limit for p in post.products)` —— 但 p.limit 会被
            #    LIMIT_FLAG_RE 填成"群内专享"（那是**价格标签**，不是限购数字）
            #    → any() 恒为 True → **整个检查永远被跳过**
            #    → 海报上"限购30斤"这类**真实限购**一条都没提示
            #    → 群友按不限购下单 → 超量 → 你只能自己兜着
            poster_limits = [str(it.get("limit", "")) for it in poster_items
                             if str(it.get("limit", ""))]
            # 只认**带数量**的限购（"限购30斤"），"进群专享"不算限购
            real_limits = [l for l in poster_limits
                           if re.search(r"(限购|限量|每人)\s*\d", l)]
            text_has_limit = any(
                p.limit and re.search(r"(限购|限量|每人)\s*\d", p.limit)
                for p in post.products)
            if real_limits and not text_has_limit:
                out.append(Issue(
                    code="LIMIT_ONLY_IN_POSTER",
                    level=LEVEL_WARN,
                    title="限购数量只在海报上，文字里没有",
                    why=("群友按文字理解不限购、按海报被限制，会觉得被套路。"
                         "而且限购超了你要手工核单，报数也统计不出来。"
                         "**这条之前因为判断条件写错而永远不触发** —— "
                         "因为文字里的「群内专享」被误当成有限购。"),
                    evidence="、".join(sorted(set(real_limits))[:5]),
                    fix="把限购口径写进文字（如「每人限购 30 斤」）。",
                    where="海报 / 正文",
                ))
        return out

    # ── E2. 比较广告 ────────────────────────────────────────────
    # ⛔⛔⛔ **比较广告是硬红线**（2026-11-23 第一性原则）
    # 《广告法》第十三条：广告不得贬低其他经营者
    # 「比超市便宜」= 拿超市当靶子 → 违法 + 而且基准常不成立
    # ✅ 替代：只讲「谁的价格」（群内专享），不讲「比谁便宜」
    def _check_comparative_ad(self, post: GrouponPost) -> list[Issue]:
        out: list[Issue] = []
        compare_words = ("比超市便宜", "比菜场便宜", "比菜市场便宜",
                         "比网上便宜", "比双十一便宜", "比某宝便宜",
                         "比谁都便宜", "比别家便宜")
        cmp_hits = [w for w in compare_words if w in post.raw_text]
        if cmp_hits:
            out.append(Issue(
                code="COMPARATIVE_AD",
                level=LEVEL_BLOCK,
                title=f"出现比较广告用语：{'、'.join(cmp_hits)}",
                why=("《广告法》第十三条规定广告不得贬低其他经营者。"
                     "「比超市便宜」是拿超市当靶子 —— 超市也不一定这个价，"
                     "基准站不住。而且群里有人截图发出去，就是一次公开投诉。"),
                evidence="、".join(cmp_hits),
                fix="只讲「谁的价格」：换成「群内专享价，群里才有」。",
                where="正文",
            ))
        return out

    # ── E. 必备信息缺失 ────────────────────────────────────────
    def _check_required_info(self, post: GrouponPost) -> list[Issue]:
        out: list[Issue] = []
        scope = post.raw_text

        for label, pat in REQUIRED_INFO.items():
            if not re.search(pat, scope):
                sev = LEVEL_BLOCK if label == "售后说明" else LEVEL_WARN
                why = {
                    "售后说明": ("群里卖生鲜，坏件/变质是必然发生的。"
                                "没有售后口径，买家会直接来找你扯皮，"
                                "而且你每次都得重新回答一遍。"),
                    "储存方式": ("生鲜到家不知道放哪，冻坏了的账最后算你的。"),
                    "产地来源": ("产地是生鲜团购的核心信任点，也是复购理由。"
                                "顾客买的是产地，不只是低价。"),
                    "到货通知": ("取货当天没人通知，人就白等一趟。"),
                    "运费说明": ("自提还是配送、有没有运费，说清楚能省掉一半重复问答。"),
                }.get(label, "信息不完整会引发重复问答。")
                out.append(Issue(
                    code=f"MISSING_{label}",
                    level=sev,
                    title=f"缺少{label}",
                    why=why,
                    fix=({
                        "售后说明": "加一行「有问题随时群里说，当天反馈、当天处理」。",
                        "储存方式": "加一行「到手冷冻保存/冷藏 2 天内食用」。",
                        "产地来源": "给每个商品补产地（如「内蒙古/云南/本地」）。",
                        "到货通知": "加一行「取货当天上午群内通知」。",
                        "运费说明": "加一行「自提免运费 / 满 X 斤送货」。",
                    }.get(label, "补上这一项。")),
                    where="正文",
                ))
        return out

    # ── F. 表达问题 ────────────────────────────────────────────
    def _check_expression(self, post: GrouponPost) -> list[Issue]:
        out: list[Issue] = []

        # 价格单位不统一
        # ⚠️⛔⛔ **判据必须是「unit 为空」，不能是「unit == '元'」**
        #    （2026-11-23 对抗审稿抓到 P1 误报）
        #    "元" 是**合法计价单位**（按只/份卖）→ 判成"缺单位" → 天天假警报
        #    unit 为空才代表"原文没写计价单位"
        bare = [p for p in post.products if not p.unit and p.price is not None]
        # ⚠️ 注意：unit 现在是 "" 表示"原文没写计价单位"（已改掉哨兵值"元"）
        if bare:
            out.append(Issue(
                code="PRICE_UNIT_MISSING",
                level=LEVEL_BLOCK,
                title="有商品没写计价单位",
                why=("「7.49 元/斤」和「7.49 元」是完全不同的两件事。"
                     "少了单位，群友按「只」还是按「斤」理解都可能——"
                     "结算时必然扯皮。"),
                evidence="、".join(p.name for p in bare),
                fix="给每个商品补上单位（斤/只/条/袋…）。",
                where="价格",
            ))

        # 报数格式不清晰
        if post.order_format and not post.order_examples:
            out.append(Issue(
                code="ORDER_FORMAT_UNCLEAR",
                level=LEVEL_WARN,
                title="报数格式不好解析",
                why="群友看懂了就会报，看不懂就不报或乱报。",
                fix="写成「商品名 + 空格 + 数字 + 单位」，用 / 分隔多个商品。",
                where="报数格式",
            ))

        # 缺 CTA
        if not re.search(r"(报数|预定|接龙|回复|扣1|下单)", post.raw_text):
            out.append(Issue(
                code="NO_CTA",
                level=LEVEL_WARN,
                title="没有明确告诉群友怎么下单",
                why="看完不知道要干什么，转化直接归零。",
                fix="结尾加一行「✅报数格式：xxx」。",
                where="结尾",
            ))

        # 商品数量少 + 描述太长（可读性）
        if len(post.products) >= 6:
            out.append(Issue(
                code="TOO_MANY_ITEMS",
                level=LEVEL_INFO,
                title=f"一次上 {len(post.products)} 个商品",
                why="群里消息太长会被折叠，一半人根本看不到后半段。"
                    "而且商品越多，越容易忘记哪些是主打。",
                fix="拆成 2-3 条发：主推 2-3 个 + 「更多看海报」。",
                where="整体",
            ))
        return out


def format_issues(issues: list[Issue]) -> str:
    """把问题列表渲染成给人看的报告。"""
    if not issues:
        return "✅ 未发现问题。"
    lines = []
    cur = None
    for i in issues:
        if i.level != cur:
            cur = i.level
            lines.append(f"\n### {LEVEL_CN.get(cur, cur)}")
        lines.append(f"\n**{i.title}**")
        lines.append(f"- 位置：{i.where}")
        if i.evidence:
            lines.append(f"- 证据：`{i.evidence}`")
        lines.append(f"- 为什么要紧：{i.why}")
        if i.fix:
            lines.append(f"- 怎么改：{i.fix}")
    return "\n".join(lines)


if __name__ == "__main__":
    import json
    from parser import parse_groupon_text

    raw = """🌈佳佳鲜芒果姐今日超值开团✨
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

    poster = [
        {"name": "精品前腿肉", "price": 6.5},
        {"name": "瘦白条鸭", "price": 7.9},
        {"name": "精品梅花肉", "price": 8.9},
        {"name": "精品中排", "price": 17.9},
        {"name": "精品后腿肉", "price": 8.9},
        {"name": "新鲜肋排", "price": 25.9},
        {"name": "带肉扇子骨", "price": 7.9},
        {"name": "牛肋条", "price": 39.9},
        {"name": "现下脊骨", "price": 5.9},
    ]

    post = parse_groupon_text(raw)
    print(json.dumps(post.to_dict(), ensure_ascii=False, indent=2)[:1200])
    print("\n" + "=" * 60)
    issues = GrouponChecker().check(post, poster_items=poster)
    print(format_issues(issues))
    print("\n共", len(issues), "个问题")
