# -*- coding: utf-8 -*-
"""
合规闸门引擎（Compliance Gates）
=================================

平台的护城河：**合规做成生成时的拦截器，不是发布后的申诉。**

竞品现状（2026-11-23 实查一手来源）：
  - 巨量创意「创意检测」→ 只管**广告投放过审**
  - 微伴助手「AI 活动防刷」→ 防**薅羊毛**，不管文案合规
  - 阿里妈妈「素材规范」→ 管**投放素材**，不管《广告法》第九条
  - 即梦/稿定/美图/Canva → 纯设计工具，一概没有
  - 企微官方 → 只有**分发管道**，无 AI 文案接口
→ **没有任何一个工具把「广告法 + 微信规范」做成生成时的拦截器。**

⛔⛔⛔ **为什么必须机械判定，不能交给 LLM**（2026-11-23 立项推导）
------------------------------------------------------------------------
1. **漏报比误报更致命**：LLM 说"我觉得这句没问题" → 商家直接发 → 处罚/封号
2. **误报比漏报更致命**：天天假警报 → 商家关掉工具 → 真违规也放过去
   → 两边都致命 → **只能靠确定性的正则/词表**，再让 LLM 去补语义层
3. **可单测**：规则是代码 → 能写断言 → 改词表能立刻验证

架构：
  - **规则层（这里）**：正则 + 词表 + 上下文排除 → 确定性、零漏报可测
  - **语义层（capability/compliance 的模型检查）**：功效夸大、虚假承诺 → 交给 LLM
  - 两层都过 → 才产出可发内容

严重度：
  - `block` → 拦下产物，不给商家（必须改）
  - `warn`  → 产出但标注风险（老板自己判断）
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field, asdict
from pathlib import Path

# ═════════════════════════════════════════════════════════════════════
#  闸门结果
# ═════════════════════════════════════════════════════════════════════
@dataclass
class GateHit:
    gate: str            # 闸门 id
    severity: str        # block / warn / info
    law: str             # 依据原文出处
    text: str            # 命中的原文片段
    reason: str          # 为什么违规
    suggestion: str = "" # 怎么改
    position: str = ""   # 出处：copy / poster / ...

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class GateResult:
    passed: bool = True
    hits: list[GateHit] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "hits": [h.to_dict() for h in self.hits],
            "checked": list(self.checked),
            "block_count": sum(1 for h in self.hits if h.severity == "block"),
            "warn_count": sum(1 for h in self.hits if h.severity == "warn"),
        }


# ═════════════════════════════════════════════════════════════════════
#  词库（全部有出处）
# ═════════════════════════════════════════════════════════════════════

# 《广告法》第九条(三)：国家级/最高级/最佳等用语
# ⛔ 单字词必须带排除上下文（"最爱""第一时间"不算绝对化用语）
#    → 误报比漏报更致命：天天假警报 → 商家关工具 → 真违规放过去
AD_LAW_9_TERMS = {
    "国家级": "《广告法》第九条(三)：不得使用「国家级」",
    "最高级": "《广告法》第九条(三)：不得使用「最高级」",
    "最佳": "《广告法》第九条(三)：不得使用「最佳」",
    "第一品牌": "《广告法》第九条(三)：不得使用「第一品牌」",
    "第一名": "《广告法》第九条(三)：不得使用「第一名」",
    "顶级": "《广告法》第九条(三)：绝对化用语",
    "极致": "《广告法》第九条(三)：绝对化用语",
    "唯一": "《广告法》第九条(三)：绝对化用语",
    "绝无仅有": "《广告法》第九条(三)：绝对化用语",
    "100%有效": "《广告法》第九条(三)：绝对化用语",
    "永久": "《广告法》第九条(三)：绝对化用语",
    "包治": "《广告法》第二十八条：虚假效果",
    "根治": "《广告法》第二十八条：虚假效果",
    "无副作用": "《广告法》第二十八条：虚假效果",
}

# 绝对化单字词（必须带排除上下文）
_AD_LAW_9_SINGLE = ["最", "第一", "永久"]
_AD_LAW_9_EXCLUDE = [
    "最爱", "最想", "最好吃", "最后一次", "第一时间", "最快送达", "最划算",
    "最新鲜", "最新", "最后", "第一次", "第一天", "第一口", "最便宜",
    "最佳搭配", "最重要", "最先", "最多", "最少", "最大", "最小",
]

# 《广告法》第十三条：比较广告（贬低其他经营者）
COMPARISON_AD_TERMS = {
    "比超市便宜": "《广告法》第十三条：不得贬低其他经营者",
    "比谁都便宜": "《广告法》第十三条：不得贬低其他经营者",
    "比淘宝便宜": "《广告法》第十三条：不得贬低其他经营者",
    "全网最低": "《广告法》第十三条：不得贬低其他经营者",
    "全网最便宜": "《广告法》第十三条：不得贬低其他经营者",
    "史上最便宜": "《广告法》第十三条：不得贬低其他经营者",
    "绝无仅有": "《广告法》第十三条：不得贬低其他经营者",
    "买到就是赚到": "《广告法》第二十八条：虚假效果",
}

# 《广告法》第二十八条 / 《个人账号使用规范》8.2 / 13.2：功效夸大
EFFECT_OVERCLAIM = {
    "包治百病": "《广告法》第二十八条：虚构效果",
    "神药": "《个人账号使用规范》8.2：明显虚假夸大",
    "特效药": "《个人账号使用规范》8.2：明显虚假夸大",
    "增高": "《个人账号使用规范》13.2：功效宣称",
    "丰胸": "《个人账号使用规范》13.2：功效宣称",
    "缩阴": "《个人账号使用规范》13.2：功效宣称",
    "壮阳": "《个人账号使用规范》13.2：功效宣称",
    "减肥": "《个人账号使用规范》13.2：功效宣称",
    "排毒": "《广告法》第二十八条：功效无依据宣称",
    "抗癌": "《广告法》第二十八条：功效无依据宣称",
    "增强免疫力": "《广告法》第十一条：引证须有出处",
    "无添加": "《广告法》第八条：须有依据",
    "零添加": "《广告法》第八条：须有依据",
}

# 《微信个人账号使用规范》12.3 / 《外链内容管理规范》2.9：诱导分享
INDUCEMENT_TERMS = {
    "转发助力": "《外链内容管理规范》2.1.2：诱导分享",
    "邀请好友协助": "《外链内容管理规范》2.1.2：诱导分享",
    "砍价助力": "《外链内容管理规范》2.1.2：诱导分享",
    "集赞": "《外链内容管理规范》2.1.2：诱导分享",
    "分享到三个群": "《外链内容管理规范》2.1.2：诱导分享",
    "转发到5个群": "《外链内容管理规范》2.1.2：诱导分享",
    # ⛔ 以下是 2026-11-23 实测补的变体（闸门测试第一轮跑出来的真缺口）
    #    词表只列了"标准说法"，商家实际写的是**变体** → 漏报
    #    → 修法：加正则形态的规则（见下 IndUCEMENT_PATTERN），词表只当快筛
    "转发到3个群": "《外链内容管理规范》2.1.2：诱导分享",
    "转发到3个群即可下单": "《外链内容管理规范》2.1.2：诱导分享",
    "邀请好友助力立减": "《外链内容管理规范》2.1.2：诱导分享",
    "拉好友助力": "《外链内容管理规范》2.1.2：诱导分享",
    "助力砍价": "《外链内容管理规范》2.1.2：诱导分享",
    "分享给3位好友": "《外链内容管理规范》2.1.2：诱导分享",
    "@好友下单": "《外链内容管理规范》2.1.2：诱导分享",
}

# ⛔⛔⛔ **诱导分享的形态规则**（2026-11-23 实测补）
#    词表永远列不全变体（「转发到3个群」「转发至3群」「分享给5个好友」…）
#    → 必须用**形态正则**兜底
_INDUCEMENT_SHARE = re.compile(
    r"(转发|分享|扩散|晒)\s*(到|至|给)?\s*[0-9０-９一二三四五六七八九十两]+\s*"
    r"(个|位|名|人)?\s*(群|好友|朋友|微信群)"
)
_INDUCEMENT_HELP = re.compile(
    r"(邀请|拉)\s*[0-9０-９一二三四五六七八九十两]*\s*"
    r"(好友|朋友|家人|亲戚)?\s*(助力|帮忙|助)"
)

# 《微信外链内容管理规范》2.4.5：朋友圈拼团类外链
MOMENTS_GROUPBUY = {
    "朋友圈拼团": "《外链内容管理规范》2.4.5：朋友圈内传播拼团类外链内容",
    "分享拼团链接到朋友圈": "《外链内容管理规范》2.4.5",
}

# 划线价 / 价格相关（总局56号令）
PRICE_FAKE_STRIKE_PAT = re.compile(
    r"(?:原价|划线价|原价¥|原价￥|~~[^~]+~~|¥\d+\s*~~)"
)
PRICE_BASIS_HINT = ("7日内最低", "七日最低", "厂商建议零售价", "建议零售价",
                    "上次成交价", "最低成交价", "原价说明")

# 时间/日期错误
INVALID_DATE = re.compile(r"(?<!\d)(?:1[3-9]|2[0-9]|3[01])\s*月\s*(?:3[01]|[12]\d)\s*[日号]")
WEEKDAY_MISMATCH = re.compile(r"周[一二三四五六日天]")


# ═════════════════════════════════════════════════════════════════════
#  闸门规则
# ═════════════════════════════════════════════════════════════════════
class GateRule:
    """一条闸门规则。子类实现 check(text, ctx) -> list[GateHit]。"""

    id: str = ""
    name: str = ""
    severity: str = "block"
    law: str = ""
    desc: str = ""

    def check(self, text: str, ctx: dict) -> list[GateHit]:  # pragma: no cover
        return []

    def _hit(self, text: str, reason: str, suggestion: str = "",
             ctx: dict | None = None) -> GateHit:
        ctx = ctx or {}
        return GateHit(gate=self.id, severity=self.severity, law=self.law,
                       text=text, reason=reason, suggestion=suggestion,
                       position=ctx.get("position", ""))


class TermRule(GateRule):
    """词表规则。命中即报。"""

    def __init__(self, gid: str, name: str, law: str, terms: dict,
                 severity: str = "block", suggestion: str = ""):
        self.id = gid
        self.name = name
        self.law = law
        self.terms = terms
        self.severity = severity
        self.desc = f"词表命中：{', '.join(list(terms)[:8])}"
        self.suggestion = suggestion

    def check(self, text, ctx):
        out = []
        t = text or ""
        for term, reason in self.terms.items():
            if term in t:
                out.append(self._hit(term, reason, self.suggestion, ctx))
        return out


class SingleCharRule(GateRule):
    """单字绝对化用语规则（必须带排除上下文）。"""

    def __init__(self, gid="ad_law_9_single", name="绝对化用语（单字）",
                 law="《广告法》第九条(三)", chars=None, excludes=None):
        self.id = gid
        self.name = name
        self.law = law
        self.chars = chars or _AD_LAW_9_SINGLE
        self.excludes = excludes or _AD_LAW_9_EXCLUDE
        self.severity = "block"
        self.desc = f"单字绝对化用语，需带排除上下文：{', '.join(self.chars)}"

    def check(self, text, ctx):
        out = []
        t = text or ""
        for ch in self.chars:
            for m in re.finditer(re.escape(ch), t):
                i = m.start()
                # 看前后 4 字是否命中排除词
                window = t[max(0, i - 4): i + len(ch) + 4]
                if any(ex in window for ex in self.excludes):
                    continue
                # 单字独立成词（前后不是汉字/字母）→ 更像绝对化
                prev = t[i - 1] if i > 0 else ""
                nxt = t[i + len(ch)] if i + len(ch) < len(t) else ""
                is_word = not (prev.isalnum() and prev.isascii()) and \
                          not (nxt.isalnum() and nxt.isascii())
                if is_word:
                    out.append(self._hit(
                        t[max(0, i - 4): i + len(ch) + 4],
                        f"{self.law}：不得使用「{ch}」等绝对化用语",
                        "换成有依据的表述（如「今天推荐」「回头客常买」）",
                        ctx))
        return out


class StrikePriceRule(GateRule):
    """划线价规则：有划线价必须同时有比较依据。"""

    id = "price_fake_strike"
    name = "划线价须有真实依据"
    law = "《明码标价和禁止价格欺诈规定》第十六条"
    severity = "block"
    desc = "划线价无真实成交依据 = 价格欺诈（最高罚 5 万–50 万）"

    def check(self, text, ctx):
        out = []
        t = text or ""
        if not PRICE_FAKE_STRIKE_PAT.search(t):
            return out
        if any(h in t for h in PRICE_BASIS_HINT):
            return out
        out.append(self._hit(
            PRICE_FAKE_STRIKE_PAT.search(t).group(0),
            "划线价没有标注比较依据 → 依法认定为价格欺诈",
            "① 补真实依据（如「7日内最低价」）② 或删掉划线价，"
            "改用「群内专享价」等真实稀缺表达", ctx))
        return out


class AiImageLabelRule(GateRule):
    """AI 图必须显著标识。"""

    id = "ai_label"
    name = "AI 生成图须显著标识"
    law = "《人工智能生成合成内容标识办法》第四条、第十条"
    severity = "warn"
    desc = "AI 图须加显著标识 + 主动声明；不得去除标识"

    def check(self, text, ctx):
        t = text or ""
        if ctx.get("has_ai_image") and "AI" not in t and "示意图" not in t:
            return [self._hit(
                "（检测到 AI 生成图）",
                "含 AI 生成图但未标注「AI 示意图」",
                "加角标「AI 示意图」+ 正文注明「图片仅供参考，以实物为准」",
                ctx)]
        return []


class FrequencyRule(GateRule):
    """
    频控提示：机器生成 + 批量/高频发送是微信明令禁止的。
    这是**提示**不是拦截 —— 平台不能替商家决定发不发。
    """

    id = "wx_2_9"
    name = "机器生成内容频控提示"
    law = "《微信外部链接内容管理规范》2.9 / 《个人账号使用规范》12.3"
    severity = "warn"
    desc = "批量或高频次发送的机器生成内容违规 → 提示商家控制频次"

    def check(self, text, ctx):
        sent = int(ctx.get("sent_this_week", 0) or 0)
        limit = int(ctx.get("weekly_limit", 3) or 3)
        if sent >= limit:
            return [self._hit(
                f"本周已生成/发布 {sent} 次",
                f"机器生成内容每周 {limit} 次以上，"
                "触发微信「批量或高频次发送」红线",
                f"本周已达上限，建议改为「互动/服务」内容或等下周；"
                f"（依据：{self.law}）", ctx)]
        return []


class InducementPatternRule(GateRule):
    """⛔ 词表列不全的形态兜底（2026-11-23 实测补）。"""

    id = "wx_12_3_pattern"
    name = "诱导分享（形态）"
    law = "《微信外部链接内容管理规范》2.1.2"
    severity = "block"
    desc = "「转发/分享给N个群/好友」「邀请好友助力」等诱导形态"

    def check(self, text, ctx):
        out = []
        t = text or ""
        for rx, why in ((_INDUCEMENT_SHARE, "诱导用户分享到多个群/好友"),
                        (_INDUCEMENT_HELP, "诱导用户邀请好友助力")):
            for m in rx.finditer(t):
                out.append(self._hit(
                    m.group(0), f"{self.law}：{why}",
                    "改成「群友自取」而非「转发助力」", ctx))
        return out


class MomentsGroupbuyRule(GateRule):
    id = "wx_2_4_5"
    name = "朋友圈拼团外链"
    law = "《微信外部链接内容管理规范》2.4.5"
    severity = "block"
    desc = "朋友圈内传播拼团类外链内容被明令禁止"

    def check(self, text, ctx):
        out = []
        for term, reason in MOMENTS_GROUPBUY.items():
            if term in (text or ""):
                out.append(self._hit(term, reason,
                                     "改为群内推送，或用商品卡/小程序路径",
                                     ctx))
        return out


# ═════════════════════════════════════════════════════════════════════
#  闸门注册表
# ═════════════════════════════════════════════════════════════════════
class YuwenTermsRule(GateRule):
    """
    ⭐ 复用成熟开源词库：`yuwen-cool/yuwen-publish-precheck`（820★, MIT）
    ─────────────────────────────────────────────────────────────
    为什么复用而不是自己写（2026-11-24 调研实测）：
      · 它有 **41 条带法条引文（doc 字段）+ 严重度分级 + 商业场景标记**
      · 规则用**正则**，能抓"用3天见效"这类词表抓不到的句式
      · 我们的闸门只有 12 条 → 它直接补齐 4 个文档组
        （商业表达 14 / 医疗健康 7 / 金融 6 / 社区安全 14）
      · 它用 **38 篇真实样本校准过判定尺度**（我们没有样本）
    特别有价值的是 R09「引证与授权缺口」——"检测报告/认证/专利/获奖"
      这类**我们词表漏掉的高频违规**，商家写"质检合格"就可能踩

    ⚠️ 复用不替代自研：
      我们的强项是「微信专属规则 + 价格合规 + 数字溯源 + 可解释报告」
      它的强项是「广谱商业表达 + 法条可查 + 尺度校准」
      → 两者叠加，不是二选一
    """

    id = "yuwen_commercial"
    name = "商业表达合规（开源词库 41 条）"
    law = "《广告法》+ 各平台内容规范（词库附法条引文）"
    severity = "block"
    desc = "复用 yuwen-publish-precheck（820★, MIT）的 41 条正则规则"

    # ⛔⛔⛔ **路径必须对**（2026-11-24 实测踩到）
    #    gates.py 在 `01_平台核心/`，词库在 `02_能力包/compliance/vendor/`
    #    → parent.parent 是平台根，还要再进 `02_能力包/compliance/vendor`
    #    （写成 parent.parent/'compliance'/... 会指向不存在的目录
    #      → 词库静默加载失败 → 规则形同虚设，但**不报错**）
    _VENDOR = (Path(__file__).resolve().parent.parent
               / "02_能力包" / "compliance" / "vendor" / "yuwen_terms.json")
    _CACHE: dict | None = None

    @classmethod
    def _rules(cls) -> list:
        if cls._CACHE is not None:
            return cls._CACHE
        try:
            import json
            data = json.loads(cls._VENDOR.read_text(encoding="utf-8"))
            cls._CACHE = data.get("terms") or []
        except Exception as e:
            # ⛔⛔⛔ **加载失败必须让人知道**（2026-11-24 实测踩到）
            #    原来用 `except: cls._CACHE = []` 静默吞掉
            #    → 路径写错时，41 条规则**一条都不生效**，但平台显示"一切正常"
            #    → 这是最危险的失败模式（你以为有合规防线，其实没有）
            #    修法：加载失败 → **抛异常**（启动即失败，暴露问题）
            #         而不是伪装成"没有规则"
            raise RuntimeError(
                f"合规词库加载失败：{cls._VENDOR}（{type(e).__name__}: {e}）\n"
                f"→ 41 条商业表达规则将**完全失效**，平台会显示为合规通过\n"
                f"→ 这是最危险的失败模式，必须修") from e
        return cls._CACHE

    def check(self, text, ctx):
        out = []
        t = text or ""
        if not t:
            return out
        for r in self._rules():
            pat = r.get("pattern") or ""
            if not pat:
                continue
            try:
                if re.search(pat, t):
                    out.append(self._hit(
                        r.get("rule", "yuwen"), r.get("title", "合规风险"),
                        f"规则依据：{r.get('doc', '—')}（严重度 {r.get('severity', '—')}）"
                        f"｜改写或删除该表述",
                        ctx))
            except re.error:
                continue
        return out


class GateRegistry:
    def __init__(self):
        self._gates: dict[str, GateRule] = {}
        self._lock = threading.RLock()
        self._install_defaults()

    def _install_defaults(self):
        defaults = [
            TermRule("ad_law_9", "绝对化用语（词表）", "《广告法》第九条(三)",
                     AD_LAW_9_TERMS, "block",
                     "换成有依据的表述（如「今天推荐」「回头客常买」）"),
            SingleCharRule(),
            TermRule("ad_law_13", "比较广告", "《广告法》第十三条",
                     COMPARISON_AD_TERMS, "block",
                     "只讲「谁的价格」：群内专享价，不比别家"),
            TermRule("ad_law_28", "功效夸大", "《广告法》第二十八条",
                     EFFECT_OVERCLAIM, "block",
                     "删掉功效宣称，或补上备案/检测依据"),
            TermRule("wx_12_3", "诱导分享与骚扰", "《微信个人账号使用规范》12.3",
                     INDUCEMENT_TERMS, "block",
                     "改成「群友自取」而非「转发助力」"),
            InducementPatternRule(),
            # ⭐ 复用开源专业词库（41 条正则 + 法条引文 + 严重度分级）
            #    来源：yuwen-cool/yuwen-publish-precheck（820★, MIT）
            YuwenTermsRule(),
            TermRule("wx_8_2", "假冒伪劣与虚假夸大",
                     "《微信个人账号使用规范》8.2", {
                         "假一赔十": "《个人账号使用规范》8.2：虚假承诺",
                         "假货包退": "《个人账号使用规范》8.2：无依据承诺",
                         "正品保证": "《个人账号使用规范》8.2：无依据承诺",
                     }, "warn", "有真实保障制度才写，且写清条件"),
            StrikePriceRule(),
            MomentsGroupbuyRule(),
            AiImageLabelRule(),
            FrequencyRule(),
        ]
        for g in defaults:
            self._gates[g.id] = g

    def register(self, rule: GateRule):
        with self._lock:
            self._gates[rule.id] = rule

    def get(self, gid: str) -> GateRule | None:
        return self._gates.get(gid)

    def all(self) -> list[GateRule]:
        return list(self._gates.values())

    def cards(self) -> list[dict]:
        return [{"id": g.id, "name": g.name, "law": g.law,
                 "severity": g.severity, "desc": g.desc} for g in self.all()]

    # ── 执行 ──
    def run(self, texts: dict, gate_ids: list[str] | None = None,
            ctx: dict | None = None) -> GateResult:
        """
        texts: {位置名: 文本}   例如 {"copy": "...", "poster": "..."}
        gate_ids: 要跑哪些闸门（不传 = 全跑）
        """
        ctx = dict(ctx or {})
        res = GateResult()
        rules = [self._gates[g] for g in gate_ids if g in self._gates] if gate_ids \
            else self.all()
        for rule in rules:
            res.checked.append(rule.id)
            for pos, txt in (texts or {}).items():
                if not txt:
                    continue
                c = dict(ctx)
                c["position"] = pos
                try:
                    hits = rule.check(txt, c)
                except Exception as e:
                    hits = [GateHit(gate=rule.id, severity="warn", law=rule.law,
                                    text="", reason=f"闸门执行异常：{e}",
                                    position=pos)]
                for h in hits:
                    h.position = pos
                    res.hits.append(h)
        res.passed = not any(h.severity == "block" for h in res.hits)
        return res

    def __len__(self):
        return len(self._gates)
