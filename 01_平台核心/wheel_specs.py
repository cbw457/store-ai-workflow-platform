# -*- coding: utf-8 -*-
"""
42 套商家工作流轮子 · 规格库（2026-11-26 阶段三）
====================================================

⭐ **本文件是「轮子清单」的机器可读版**
  任务书给的 42 套清单（营销7 / 客诉5 / 门店运营5 / 美业5 / 餐饮5 /
  零售4 / 文档通用5 / 多媒体3 / 定时通用3）在此**逐条结构化**：
  每条含：场景 / 行业挂载 / 入参 / 节点链 / 提示词 / cron / 溯源

⛔⛔⛔ **溯源分级（本文件的核心诚实性约束）**
──────────────────────────────────────────────────────────────
  · `community_import`（开源社区导入）
      → 该轮子**整体**来自社区导出的完整模板
      → 必须有真实 URL + 真实文件
  · `preset_template`（模板预制兜底）
      → 社区**没有**匹配该业务场景的现成完整链路
      → 用社区模板的**结构骨架 + 提示词工程范式**自建
      → 必须写清 `source`（自建 + 参考了哪个社区仓库）

  ⛔ **不允许把预制模板标成社区导入**（造假溯源 = 最严重的违规）
  ⛔ 每条 `community_ref` 字段 = 参考的社区模板**真实文件**
     → 用于抽取结构骨架与提示词写法
     → 但**不等于**该轮子整体来自该模板 → 所以是 preset_template

⭐ **入参统一三段式**
  每个必填入参都有：
    key      程序标识
    label    商家看到的名字
    prompt   缺参时追问的话术（商家能直接看懂）
"""

from __future__ import annotations

# ═════════════════════════════════════════════════════════════════════
#  场景常量（与 workflow_guard.SCENES 对齐）
# ═════════════════════════════════════════════════════════════════════
SC = {
    "marketing":  "营销获客",
    "aftersale":  "客诉回访",
    "store_ops":  "门店运营",
    "media":      "多媒体",
    "document":   "文档处理",
    "automation": "定时自动化",
}

# 行业包
BEAUTY, CATERING, RETAIL, ALL = "beauty", "catering", "retail", "all"

#: ⭐⭐⭐ **新增行业包（阶段三 · 2026-11-27）**
#:   决策层裁决的行业包示例覆盖到 教培/汽修/宠物/母婴/药店/美甲
#:   → 原有只有 美业/餐饮/零售 三个 → 补齐缺口
EDU, AUTO, PET, BABY, FITNESS, HOME = ("education", "auto_repair", "pet",
                                       "baby", "fitness", "housekeeping")

# ══════════════════════════════════════════════════════════════════════
#  轮子分类体系（2026-11-27 决策层裁决 · 入库强制标签）
# ══════════════════════════════════════════════════════════════════════
#: ⭐ **两个池子**
#:   public   公共池轮子 —— 全行业通用，绝大多数实体商家都能用，不限行业
#:   industry 行业包轮子 —— 强绑定特定行业专属流程/术语/合规，锦上添花
SCOPE_PUBLIC = "public"
SCOPE_INDUSTRY = "industry"
VALID_SCOPES = (SCOPE_PUBLIC, SCOPE_INDUSTRY)

#: ⭐ **行业标签枚举**（入库强制字段 industry_tag 的合法取值）
INDUSTRY_TAGS = (
    "通用", "美业", "餐饮", "零售", "教培", "汽修", "宠物",
    "母婴", "健身", "家政", "其他",
)

#: ⭐ **行业代码 → 中文标签** 映射（industries 用代码，industry_tag 用中文）
INDUSTRY_CODE_TO_TAG = {
    ALL: "通用",
    BEAUTY: "美业",
    CATERING: "餐饮",
    RETAIL: "零售",
    # ── 阶段三新增行业（2026-11-27）──
    EDU: "教培",
    "tutor": "教培",
    "training": "教培",
    AUTO: "汽修",
    "car": "汽修",
    "auto": "汽修",
    PET: "宠物",
    BABY: "母婴",
    "maternity": "母婴",
    FITNESS: "健身",
    "gym": "健身",
    HOME: "家政",
    "cleaning": "家政",
}

#: ⭐ **标准 note 文案**（入库强制字段 note）
SCOPE_NOTES = {
    SCOPE_PUBLIC: "【公共池】全商家可用",
    SCOPE_INDUSTRY: "【行业包】行业专属，锦上添花",
}


def derive_scope(industries) -> str:
    """
    ⭐ **按 industries 自动推导归属池**（存量轮子免手改）

    判定规则（与决策层裁决一致）：
      · industries 只有 `all`（全行业挂载）→ **public**（公共池）
      · industries 含具体行业 → **industry**（行业包）
    """
    inds = [str(i) for i in (industries or [])]
    if not inds or all(i == ALL for i in inds):
        return SCOPE_PUBLIC
    return SCOPE_INDUSTRY


def derive_industry_tag(industries, scope=None) -> str:
    """
    ⭐ **按 industries 自动推导行业标签**（存量轮子免手改）

      · 公共池 → 「通用」
      · 行业包 → 取第一个具体行业对应的中文标签（未知行业 → 「其他」）
    """
    inds = [str(i) for i in (industries or [])]
    _sc = scope or derive_scope(inds)
    if _sc == SCOPE_PUBLIC:
        return "通用"
    for i in inds:
        if i == ALL:
            continue
        tag = INDUSTRY_CODE_TO_TAG.get(i)
        if tag:
            return tag
    return "其他"


def build_scope_fields(industries, scope=None, industry_tag=None, note=None) -> dict:
    """
    ⭐ **生成入库强制分类字段**（scope / industry_tag / scope_note）

    ⛔ 显式传入的值优先；缺省则按 industries 推导。
    ⛔ scope 为 industry 但 industry_tag 缺失 → 强制「其他」（不猜）。
    ⛔ **字段名是 scope_note 不是 note** —— `note` 是存量语义
       （模板/节点备注，转换器在用），不能占用。
    """
    _sc = str(scope) if scope else derive_scope(industries)
    if _sc not in VALID_SCOPES:
        _sc = derive_scope(industries)
    if industry_tag:
        _tag = str(industry_tag)
    elif _sc == SCOPE_PUBLIC:
        _tag = "通用"
    else:
        _tag = derive_industry_tag(industries, _sc)
    if _tag not in INDUSTRY_TAGS:
        _tag = "其他"
    _note = str(note) if note else SCOPE_NOTES.get(_sc, "")
    return {"scope": _sc, "industry_tag": _tag, "scope_note": _note}


def _slot(key, label, prompt, typ="text", required=True):
    return {"key": key, "label": label, "type": typ,
            "required": required, "prompt": prompt}


def _n(nid, ntype, label, **kw):
    d = {"id": nid, "type": ntype, "label": label}
    d.update(kw)
    return d


def _e(*pairs):
    return [{"from": a, "to": b} for a, b in pairs]


# ═════════════════════════════════════════════════════════════════════
#  社区参考源（真实可验证的公开仓库）
# ═════════════════════════════════════════════════════════════════════
# ⛔ 这些是**真实存在的公开仓库**，阶段三实际下载过
COMMUNITY_REFS = {
    "flowise_chatgpt_clone": {
        "repo": "jdev-king/general-flowise-agents",
        "path": "ChatGPT Clone/ChatGPT Clone Chatflow.json",
        "url": "https://github.com/jdev-king/general-flowise-agents",
        "note": "通用对话链（参数采集 → LLM → 条件 → 输出）",
    },
    "flowise_content_creation": {
        "repo": "jdev-king/general-flowise-agents",
        "path": "Content Creation Team/Content Creation Team Agents.json",
        "url": "https://github.com/jdev-king/general-flowise-agents",
        "note": "内容创作多智能体链（策划→撰写→配图）",
    },
    "flowise_customer_support": {
        "repo": "jdev-king/general-flowise-agents",
        "path": "Customer Support/Customer Support Agent Chatflow.json",
        "url": "https://github.com/jdev-king/general-flowise-agents",
        "note": "客服应答链（意图识别→知识检索→话术生成）",
    },
    "flowise_invoice_analyzer": {
        "repo": "jdev-king/general-flowise-agents",
        "path": "Invoice Analyzer/Invoice Analyzer Chatflow.json",
        "url": "https://github.com/jdev-king/general-flowise-agents",
        "note": "票据/清单结构化提取链",
    },
    "flowise_research_agent": {
        "repo": "jdev-king/general-flowise-agents",
        "path": "Research Agent/Research Agent Chatflow.json",
        "url": "https://github.com/jdev-king/general-flowise-agents",
        "note": "检索→归纳→成稿链",
    },
    "dify_asr": {
        "repo": "aircrushin/awesome-dify-workflow",
        "path": "DSLs/ASR_Transcribe.yml",
        "url": "https://github.com/aircrushin/awesome-dify-workflow",
        "note": "录音转写 + 摘要链",
    },
    "dify_file_read": {
        "repo": "aircrushin/awesome-dify-workflow",
        "path": "DSLs/File_read.yml",
        "url": "https://github.com/aircrushin/awesome-dify-workflow",
        "note": "长文本读取→分块→提炼",
    },
    "dify_seo_slug": {
        "repo": "aircrushin/awesome-dify-workflow",
        "path": "DSLs/SEO Slug Generator.yml",
        "url": "https://github.com/aircrushin/awesome-dify-workflow",
        "note": "结构化改写（短文本多版本输出范式）",
    },
    "dify_lang_check": {
        "repo": "aircrushin/awesome-dify-workflow",
        "path": "DSLs/LanguageConsistencyChecker.yml",
        "url": "https://github.com/aircrushin/awesome-dify-workflow",
        "note": "合规/一致性检查节点范式",
    },
    "dify_artifact": {
        "repo": "aircrushin/awesome-dify-workflow",
        "path": "DSLs/Artifact.yml",
        "url": "https://github.com/aircrushin/awesome-dify-workflow",
        "note": "产出物组装节点范式",
    },
    "dify_guardrails": {
        "repo": "aircrushin/awesome-dify-workflow",
        "path": "DSLs/apply_guardrails.yml",
        "url": "https://github.com/aircrushin/awesome-dify-workflow",
        "note": "输出合规过滤节点范式",
    },
}


# ═════════════════════════════════════════════════════════════════════
#  ⭐ 42 套轮子规格
# ═════════════════════════════════════════════════════════════════════
WHEELS: list[dict] = []



# ═════════════════════════════════════════════════════════════════════
#  ⭐ 分支条件改造映射表（2026-11-26 任务1）
# ═════════════════════════════════════════════════════════════════════
#: ⭐ **只有这 5 套走「真实条件动态求值」**
#:   条件从语义占位（`rating >= 4`）改成**平台变量引用**（`{{rating}} >= 4`）
#:   → 商家给什么值，就走哪条分支；没命中走默认兜底
#:
#: ⛔ **未列出的轮子一律不动**（含 `cs_store_faq`：
#:    它的条件依赖上游 LLM 输出的「置信度」字段，
#:    引擎当前只输出 text/model → 取不到结构化置信度 → 保持原样最安全）
BRANCH_PLANS: dict[str, dict] = {
    # ★ 任务书优先项①：差评回复分档
    "cs_bad_review_reply": {
        "conditions": {"轻度": "{{rating}} >= 4",
                       "中度": "{{rating}} == 3",
                       "重度": "{{rating}} <= 2"},
        "default": "重度",
    },
    # ★ 任务书优先项②：活动阶段流转
    "mkt_campaign_sequence": {
        "conditions": {"预热": "{{stage}} == 预热",
                       "追单": "{{stage}} == 追单",
                       "收尾": "{{stage}} == 收尾"},
        "default": "收尾",
        "new_slots": [{"key": "stage", "label": "活动阶段", "type": "text",
                       "required": True,
                       "prompt": "这次要走哪个阶段？（预热 / 追单 / 收尾）"}],
    },
    # ★ 任务书优先项③：客群等级分流
    "mkt_group_welcome": {
        "conditions": {"新客": "{{customer_type}} == 新客",
                       "老客": "{{customer_type}} == 老客",
                       "会员": "{{customer_type}} == 会员"},
        "default": "会员",
    },
    # 回访阶段分流
    "cs_visit_sop": {
        "conditions": {"新客": "{{stage}} == 新客回访",
                       "项目后": "{{stage}} == 项目后回访",
                       "召回": "{{stage}} == 流失召回"},
        "default": "召回",
    },
    # 上新/清仓分流
    "retail_season_clearance": {
        "conditions": {"上新": "{{action}} == 上新",
                       "清仓": "{{action}} == 清仓"},
        "default": "清仓",
    },
}


def _apply_branch_plan(wid, slots, nodes, edges):
    """
    ⭐ **把「分支条件改造计划」应用到规格**

    改的只有 4 处（其余一律不动）：
      ① 分支条件 → 平台变量引用
      ② 分支补稳定 id（= 下游节点 id）
      ③ 末条命中分支补 `is_default`（默认兜底，E087 要求）
      ④ 分支出边补 `source_handle`（= 分支 id）→ 路由能区分出口

    ⛔ **不改**：节点结构 / 提示词 / 溯源 / 行业挂载 / 场景 / 标签
    """
    plan = BRANCH_PLANS.get(wid)
    if not plan:
        return slots, nodes, edges
    # ① 补入参（条件引用的变量必须有定义，否则 E086 拒收）
    _have = {str(s.get("key")) for s in (slots or [])}
    for ns in (plan.get("new_slots") or []):
        if ns["key"] not in _have:
            slots = list(slots or []) + [dict(ns)]
            _have.add(ns["key"])
    # ②③ 分支条件 + id + is_default
    _target_by = {}
    for _n in (nodes or []):
        if str(_n.get("type")) != "branch":
            continue
        for _br in (_n.get("branches") or []):
            _bn = str(_br.get("name") or "")
            if _bn in (plan.get("conditions") or {}):
                _br["condition"] = plan["conditions"][_bn]
            _bid = str(_br.get("value") or "").strip() or _bn
            _br["id"] = _bid
            if _bn == plan.get("default"):
                _br["is_default"] = True
            else:
                _br.pop("is_default", None)
            if _br.get("value"):
                _target_by[str(_br["value"])] = _bid
    # ④ 出边补 source_handle
    for _e in (edges or []):
        _to = str(_e.get("to") or "")
        if _to in _target_by:
            _e["source_handle"] = _target_by[_to]
    return slots, nodes, edges


def _w(wid, name, scene, industries, slots, nodes, edges,
       prov_type="preset_template", prov_ref=None, prov_source=None,
       prov_url="", tags=None, desc="", cron=None, version="1.0.0",
       scope=None, industry_tag=None, note=None):
    """
    注册一条轮子规格。

    ⭐⭐⭐ **轮子分类（2026-11-27 决策层裁决 · 入库强制标签）**
       `scope`         public（公共池）/ industry（行业包）
       `industry_tag`  通用 / 美业 / 餐饮 / 零售 / 教培 / 汽修 / 宠物 / 母婴 /
                      健身 / 家政 / 其他
       `note`          【公共池】全商家可用；【行业包】行业专属，锦上添花

    ⛔ **默认值策略（存量兼容）**
       未显式指定时：
         · `scope`        → 依据 industries 自动推导
                           （industries 只有 all → public；含具体行业 → industry）
         · `industry_tag` → 依据 industries 自动推导（all → 通用；否则取第一个具体行业）
         · `note`         → 按 scope 自动生成标准文案
       → **存量 77 个轮子不用手改**，但入库后字段齐全、守卫可校验。
    """
    ref = COMMUNITY_REFS.get(prov_ref or "", {})
    if prov_type == "community_import":
        # ⛔ 社区导入 → 必须有真实 URL
        source = prov_source or ref.get("repo", "")
        url = prov_url or ref.get("url", "")
    else:
        # 预制兜底 → 来源写清楚"自建 + 参考了哪个仓库"
        source = prov_source or (
            f"平台自建（结构与提示词范式参考 {ref.get('repo', '社区模板')}）"
            if ref else "平台自建")
        url = prov_url or ref.get("url", "")
    # ⭐ **分支条件改造**（2026-11-26 任务1）
    #   → 只改 5 套预制规格的分支条件表达式（语义占位 → {{变量}}）
    #   → 未列出的轮子（含 25 个社区轮子）**完全不动**
    slots, nodes, edges = _apply_branch_plan(wid, slots, nodes, edges)
    # ⛔ **规格本身就必须合规**（不依赖入库脚本补全）
    #   → cron 节点必须 inline=False（独立调度，待机零 LLM token）
    #   → 每条 cron 必须有 cron 表达式与时区
    for _n in nodes:
        if _n.get("type") == "cron":
            _n["inline"] = False
            _n.setdefault("cron", "0 9 * * *")
            _n.setdefault("timezone", "Asia/Shanghai")

    # ⭐⭐⭐ **分类字段（入库强制标签 · 2026-11-27）**
    #   scope / industry_tag / note 写进 provenance 区块
    #   → 与溯源标记同处一地 → 守卫可统一校验 → 入库产物/后台/台账都能读到
    _scope_fields = build_scope_fields(industries, scope, industry_tag, note)

    WHEELS.append({
        "id": wid,
        "name": name,
        "scene": scene,
        "industries": industries,
        "version": version,
        "desc": desc or name,
        "tags": tags or [],
        "slots": slots,
        "nodes": nodes,
        "edges": edges,
        "cron": cron,
        # ⭐ 分类标签顶层镜像（后台筛选/台账统计直接用，不用抠 provenance）
        "scope": _scope_fields["scope"],
        "industry_tag": _scope_fields["industry_tag"],
        "scope_note": _scope_fields["scope_note"],
        "provenance": {
            "type": prov_type,
            "type_name": ("开源社区导入" if prov_type == "community_import"
                          else "模板预制兜底"),
            "source": source,
            "url": url,
            "community_ref": prov_ref or "",
            # ⭐⭐⭐ **区分「整体来自」vs「结构参考」**（2026-11-26 阶段三）
            #   community_import → url = 该轮子**整体**来自这个链接
            #   preset_template → url = **结构与提示词范式参考**这个仓库
            #   ⛔ 两者含义不同，不能混用同一个字段
            "url_kind": ("source" if prov_type == "community_import"
                         else "structure_reference"),
            "imported_at": "2026-11-26 00:00:00",
            # ⭐⭐⭐ **入库强制分类标签**（2026-11-27 决策层裁决）
            #   scope        public（公共池）/ industry（行业包）
            #   industry_tag 通用/美业/餐饮/零售/教培/汽修/宠物/母婴/健身/家政/其他
            #   scope_note   【公共池】全商家可用；【行业包】行业专属，锦上添花
            #   ⛔ 用 scope_note 不用 note（note 是存量模板备注语义）
            "scope": _scope_fields["scope"],
            "industry_tag": _scope_fields["industry_tag"],
            "scope_note": _scope_fields["scope_note"],
        },
        # ⭐ 输出溯源标记（守卫 E082/E083 要求）
        "output_provenance": (
            f"【来源：{name}｜{source}】"),
    })


# ─────────────────────────────────────────────────────────────────────
#  ① 营销获客类（7 套）
# ─────────────────────────────────────────────────────────────────────
_w("mkt_moments_timed_post", "朋友圈图文定时工作流", "marketing",
   [ALL],
   [_slot("product", "推广商品/服务", "请告诉我这次要推广的商品或服务名称"),
    _slot("selling_point", "核心卖点", "这个商品最打动客人的一点是什么？"),
    _slot("publish_time", "发布时间", "打算几点发朋友圈？（如 19:30）")],
   [_n("c1", "collect", "参数采集", slots=["product", "selling_point",
                                         "publish_time"]),
    _n("l1", "llm", "朋友圈文案生成",
       prompt="# 角色\n你是门店朋友圈运营，擅长把卖点写成让人想点赞的生活化文案。\n"
              "# 要求\n1. 3~5 行口语化正文，不堆形容词，像熟人推荐\n"
              "2. 结尾带 1 个行动号召（到店/私信/咨询）\n"
              "3. 给出 3 个emoji 位置建议\n"
              "# 输入\n商品：{{product}}\n卖点：{{selling_point}}"),
    _n("cr1", "cron", "定时发布", cron="0 19 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["文案", "配图提示词"])],
   _e(("c1", "l1"), ("l1", "a1"), ("a1", "r1"), ("r1", "cr1")),
   prov_ref="flowise_content_creation",
   tags=["朋友圈", "定时", "获客"], desc="朋友圈图文定时生成与排期"),

_w("mkt_xhs_seed_note", "小红书种草笔记生成+配图prompt链", "marketing",
   [ALL],
   [_slot("product", "产品名称", "想推什么产品？"),
    _slot("audience", "目标人群", "主要卖给谁？（如 25-35 岁职场女性）"),
    _slot("pain_point", "用户痛点", "她们最常抱怨的问题是什么？"),
    _slot("style", "笔记风格", "想要什么调性？（真实测评 / 干货科普 / 探店vlog）",
          typ="select")],
   [_n("c1", "collect", "参数采集",
       slots=["product", "audience", "pain_point", "style"]),
    _n("l1", "llm", "标题生成",
       prompt="为小红书笔记生成 5 个候选标题。\n产品：{{product}}\n"
              "人群：{{audience}}\n痛点：{{pain_point}}\n风格：{{style}}\n"
              "要求：15 字内、带数字或对比、有钩子、不用违规词。"),
    _n("l2", "llm", "正文生成",
       prompt="写一篇小红书种草笔记正文。\n产品：{{product}}\n人群：{{audience}}\n"
              "痛点：{{pain_point}}\n风格：{{style}}\n"
              "结构：真实体验开场→痛点共鸣→产品细节→使用感受→轻引导。"
              "口语化、有细节、像真人写的，禁止夸大宣传用语。"),
    _n("i1", "image", "配图生成", slot="image_xhs", save_to_assets=True),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["标题", "正文", "配图"])],
   _e(("c1", "l1"), ("c1", "l2"), ("l1", "i1"), ("l2", "i1"), ("l2", "a1"),
      ("i1", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["小红书", "种草", "配图"], desc="小红书笔记标题正文与配图一次生成"),

_w("mkt_douyin_groupbuy_script", "抖音团购口播脚本+字幕生成", "marketing",
   [ALL],
   [_slot("store_name", "门店名称", "门店叫什么名字？"),
    _slot("product", "团购商品", "这次推哪个团购套餐？"),
    _slot("price", "团购价", "团购价多少钱？"),
    _slot("duration", "视频时长", "想做多长的视频？（15秒/30秒/60秒）")],
   [_n("c1", "collect", "参数采集",
       slots=["store_name", "product", "price", "duration"]),
    _n("l1", "llm", "口播脚本",
       prompt="写一条抖音团购口播脚本。\n门店：{{store_name}}\n"
              "商品：{{product}}\n价格：{{price}}\n时长：{{duration}}\n"
              "要求：前3 秒必须有钩子（价格或反差），中间讲清值不值，"
              "结尾给到店指引。口语化，按口播节奏断句。"),
    _n("l2", "llm", "字幕生成",
       prompt="把上面口播脚本转成逐句字幕，每行不超过 12 字，标注时间点。"
              "突出价格数字。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["口播脚本", "字幕"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["抖音", "团购", "口播"], desc="团购短视频口播脚本与字幕"),

_w("mkt_poster_price_copy", "活动海报/价目表文案生成", "marketing",
   [ALL],
   [_slot("activity", "活动主题", "这次活动的主题是什么？"),
    _slot("items", "活动内容", "有哪些项目/商品？（可用顿号分隔）"),
    _slot("price_info", "价格信息", "原价多少？现在多少？"),
    _slot("deadline", "截止时间", "活动到什么时候截止？")],
   [_n("c1", "collect", "参数采集",
       slots=["activity", "items", "price_info", "deadline"]),
    _n("l1", "llm", "主文案",
       prompt="为活动海报写主文案。\n主题：{{activity}}\n内容：{{items}}\n"
              "价格：{{price_info}}\n截止：{{deadline}}\n"
              "要求：一句话主标题（8字内）+ 一句副标题 + 利益点3 条。"),
    _n("l2", "llm", "价目表整理",
       prompt="把活动内容整理成清晰价目表文案。\n内容：{{items}}\n"
              "价格：{{price_info}}\n要求：每个项目一行，名称简洁，"
              "价格醒目，标注原价与现价。"),
    _n("i1", "image", "海报底图", slot="image_poster", save_to_assets=True),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["主文案", "价目表", "海报"])],
   _e(("c1", "l1"), ("c1", "l2"), ("l1", "i1"), ("l2", "a1"), ("i1", "a1"),
      ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["海报", "价目表", "活动"], desc="活动海报主副标题与价目表"),

_w("mkt_group_welcome", "社群分层欢迎语（新客/老客/会员）", "marketing",
   [ALL],
   [_slot("customer_type", "客户类型", "这位是新客、老客还是会员？"),
    _slot("customer_name", "客户称呼", "怎么称呼他/她？"),
    _slot("store_name", "门店名称", "我们门店叫什么？")],
   [_n("c1", "collect", "参数采集",
       slots=["customer_type", "customer_name", "store_name"]),
    _n("br1", "branch", "分层分支",
       branches=[{"name": "新客", "condition": "customer_type == 新客",
                  "value": "l_new"},
                 {"name": "老客", "condition": "customer_type == 老客",
                  "value": "l_old"},
                 {"name": "会员", "condition": "customer_type == 会员",
                  "value": "l_vip"}]),
    _n("l_new", "llm", "新客欢迎语",
       prompt="写一条社群新客欢迎语。称呼：{{customer_name}}，"
              "门店：{{store_name}}。要求：友好不过度热情，"
              "给出1 个自然引导（问需求或给福利）。"),
    _n("l_old", "llm", "老客欢迎语",
       prompt="写一条社群老客欢迎语。称呼：{{customer_name}}，"
              "门店：{{store_name}}。要求：有熟人感，"
              "表达记得上次消费，带1 个回店理由。"),
    _n("l_vip", "llm", "会员欢迎语",
       prompt="写一条社群会员欢迎语。称呼：{{customer_name}}，"
              "门店：{{store_name}}。要求：体现专属感，"
              "点出会员权益1 项，克制不推销。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["欢迎语"])],
   _e(("c1", "br1"), ("br1", "l_new"), ("br1", "l_old"), ("br1", "l_vip"),
      ("l_new", "a1"), ("l_old", "a1"), ("l_vip", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["社群", "欢迎语", "分层"], desc="按客户分层自动生成欢迎语"),

_w("mkt_campaign_sequence", "活动预热-追单-收尾催单序列定时推送", "marketing",
   [ALL],
   [_slot("activity", "活动名称", "这次活动叫什么？"),
    _slot("product", "主推商品", "主推哪个商品？"),
    _slot("deadline", "截止日期", "活动哪天截止？")],
   [_n("c1", "collect", "参数采集", slots=["activity", "product", "deadline"]),
    _n("br1", "branch", "阶段分支",
       branches=[{"name": "预热", "condition": "阶段 == 预热", "value": "l1"},
                 {"name": "追单", "condition": "阶段 == 追单", "value": "l2"},
                 {"name": "收尾", "condition": "阶段 == 收尾", "value": "l3"}]),
    _n("l1", "llm", "预热文案",
       prompt="写活动预热推送文案。活动：{{activity}}，商品：{{product}}，"
              "截止：{{deadline}}。要求：制造期待，暗示有活动但不露底。"),
    _n("l2", "llm", "追单文案",
       prompt="写活动追单推送文案。活动：{{activity}}，商品：{{product}}，"
              "截止：{{deadline}}。要求：强调时间紧迫，给一个下单理由。"),
    _n("l3", "llm", "收尾催单",
       prompt="写活动收尾催单文案。活动：{{activity}}，商品：{{product}}，"
              "截止：{{deadline}}。要求：最后期限提醒，简洁有力。"),
    _n("cr1", "cron", "序列调度", cron="0 10 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["推送文案"])],
   _e(("c1", "br1"), ("br1", "l1"), ("br1", "l2"), ("br1", "l3"),
      ("l1", "a1"), ("l2", "a1"), ("l3", "a1"), ("a1", "r1"), ("r1", "cr1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["活动", "序列", "定时"], desc="活动全周期三段式定时推送"),

_w("mkt_coupon_notice", "优惠券发放通知文案生成", "marketing",
   [ALL],
   [_slot("coupon", "优惠券面额/内容", "发什么券？（如 满200减50）"),
    _slot("validity", "有效期", "券什么时候到期？"),
    _slot("scope", "适用范围", "哪些项目能用？")],
   [_n("c1", "collect", "参数采集", slots=["coupon", "validity", "scope"]),
    _n("l1", "llm", "通知文案",
       prompt="写一条优惠券发放通知文案。券：{{coupon}}，"
              "有效期：{{validity}}，范围：{{scope}}。"
              "要求：简洁突出「省多少钱」，含领取动作引导。"),
    _n("l2", "llm", "私聊版文案",
       prompt="把上面的优惠券通知改写成一对一私聊口吻，更口语、更短。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["群发文案", "私聊文案"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="dify_seo_slug",
   tags=["优惠券", "通知"], desc="优惠券发放的群发与私聊两版文案"),


# ─────────────────────────────────────────────────────────────────────
#  ② 客诉 & 回访 SOP 类（5 套）
# ─────────────────────────────────────────────────────────────────────
_w("cs_bad_review_reply", "差评回复智能工作流", "aftersale",
   [ALL],
   [_slot("review_content", "差评内容", "把顾客的评价原文发给我"),
    _slot("rating", "评分", "几星？（1-5）"),
    _slot("issue_type", "问题类型", "主要是服务/效果/价格/等待？")],
   [_n("c1", "collect", "参数采集",
       slots=["review_content", "rating", "issue_type"]),
    _n("l1", "llm", "问题归因",
       prompt="分析这条差评的核心诉求与真实不满点。\n评价：{{review_content}}\n"
              "评分：{{rating}}\n类型：{{issue_type}}\n"
              "输出：1) 顾客真正不满的是什么 2) 需要避免的辩解词 3) "
              "补救动作建议。"),
    _n("br1", "branch", "严重度分支",
       branches=[{"name": "轻度", "condition": "rating >= 4",
                  "value": "l2"},
                 {"name": "中度", "condition": "rating == 3", "value": "l3"},
                 {"name": "重度", "condition": "rating <= 2", "value": "l4"}]),
    _n("l2", "llm", "轻度回复",
       prompt="写一条针对轻微不满的公开回复。评价：{{review_content}}。"
              "要求：真诚不模板化，先认同再说明改进。"),
    _n("l3", "llm", "中度回复",
       prompt="写一条针对中度不满的公开回复。评价：{{review_content}}。"
              "要求：先道歉再给出具体改进措施，邀约私信沟通。"),
    _n("l4", "llm", "重度回复",
       prompt="写一条针对严重差评的公开回复。评价：{{review_content}}。"
              "要求：郑重道歉，说明已上报处理，给出负责人联系方式引导私信。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["归因", "回复"])],
   _e(("c1", "l1"), ("l1", "br1"), ("br1", "l2"), ("br1", "l3"),
      ("br1", "l4"), ("l2", "a1"), ("l3", "a1"), ("l4", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["差评", "客诉", "回复"], desc="差评归因与分级回复生成"),

_w("cs_visit_sop", "客户回访SOP（新客/项目后/流失召回）", "aftersale",
   [ALL],
   [_slot("customer_name", "客户称呼", "怎么称呼？"),
    _slot("stage", "回访阶段", "属于新客回访、项目后回访还是流失召回？"),
    _slot("last_service", "上次服务", "上次做了什么项目/买了什么？")],
   [_n("c1", "collect", "参数采集",
       slots=["customer_name", "stage", "last_service"]),
    _n("br1", "branch", "阶段分支",
       branches=[{"name": "新客", "condition": "stage == 新客回访",
                  "value": "l1"},
                 {"name": "项目后", "condition": "stage == 项目后回访",
                  "value": "l2"},
                 {"name": "召回", "condition": "stage == 流失召回",
                  "value": "l3"}]),
    _n("l1", "llm", "新客回访",
       prompt="写新客首次回访话术。客户：{{customer_name}}，"
              "上次：{{last_service}}。要求：确认体验、收集反馈、"
               "自然带出复购理由。"),
    _n("l2", "llm", "项目后回访",
       prompt="写项目后回访话术。客户：{{customer_name}}，"
              "项目：{{last_service}}。要求：关心恢复/效果、提醒注意事项、"
               "邀约下次。"),
    _n("l3", "llm", "流失召回",
       prompt="写流失客户召回话术。客户：{{customer_name}}，"
              "历史：{{last_service}}。要求：不提旧伤疤，"
               "给一个回来的理由，语气真诚不纠缠。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["回访话术"])],
   _e(("c1", "br1"), ("br1", "l1"), ("br1", "l2"), ("br1", "l3"),
      ("l1", "a1"), ("l2", "a1"), ("l3", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["回访", "SOP", "召回"], desc="三阶段客户回访标准话术"),

_w("cs_store_faq", "门店FAQ自动应答链路", "aftersale",
   [ALL],
   [_slot("question", "顾客问题", "顾客问了什么？"),
    _slot("faq_items", "门店FAQ", "门店常见问题与答案（可多条）")],
   [_n("c1", "collect", "参数采集", slots=["question", "faq_items"]),
    _n("l1", "llm", "问题归类",
       prompt="判断顾客问题属于哪个类别，并从FAQ 中找出最相关的条目。\n"
              "问题：{{question}}\nFAQ：{{faq_items}}\n"
              "输出：类别 + 命中的FAQ 条目 + 置信度（高/中/低）。"),
    _n("br1", "branch", "命中分支",
       branches=[{"name": "命中", "condition": "置信度 == 高", "value": "l2"},
                 {"name": "未命中", "condition": "其他", "value": "l3"}]),
    _n("l2", "llm", "命中应答",
       prompt="基于命中的FAQ 条目生成顾客应答。\n问题：{{question}}\n"
              "FAQ命中：{{命中条目}}\n要求：直接给答案，"
               "口吻符合门店身份，简洁。"),
    _n("l3", "llm", "未命中应答",
       prompt="顾客问题在FAQ 中没有答案。问题：{{question}}。"
               "生成一句礼貌的「这个我帮您确认一下」应答，"
               "并给出需要转人工确认的信息清单。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["应答"])],
   _e(("c1", "l1"), ("l1", "br1"), ("br1", "l2"), ("br1", "l3"),
      ("l2", "a1"), ("l3", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["FAQ", "自动应答"], desc="门店FAQ检索与自动应答"),

_w("cs_booking_change", "预约改期/取消安抚话术", "aftersale",
   [ALL],
   [_slot("customer_name", "客户称呼", "怎么称呼？"),
    _slot("booking_time", "原预约时间", "原本约的几点？"),
    _slot("reason", "变更原因", "为什么要改期/取消？"),
    _slot("new_time", "新预约时间", "改到什么时候？（取消可留空）")],
   [_n("c1", "collect", "参数采集",
       slots=["customer_name", "booking_time", "reason", "new_time"]),
    _n("l1", "llm", "共情回应",
       prompt="写一段针对预约变更的共情回应。客户：{{customer_name}}，"
              "原时间：{{booking_time}}，原因：{{reason}}。"
              "要求：先理解对方处境，避免推诿式表述。"),
    _n("l2", "llm", "解决方案",
       prompt="基于以下信息给出改期/取消的解决方案与话术。\n"
              "客户：{{customer_name}}\n原时间：{{booking_time}}\n"
              "原因：{{reason}}\n新时间：{{new_time}}\n"
              "要求：给2 个可选方案 + 明确的确认请求。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["安抚话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["预约", "改期", "安抚"], desc="预约变更的共情与解决方案话术"),

_w("cs_birthday_benefit", "会员生日祝福+福利定时推送", "aftersale",
   [ALL],
   [_slot("customer_name", "会员姓名", "会员叫什么？"),
    _slot("vip_level", "会员等级", "什么等级？（普通/银卡/金卡/黑卡）"),
    _slot("benefit", "生日福利", "送什么福利？")],
   [_n("c1", "collect", "参数采集",
       slots=["customer_name", "vip_level", "benefit"]),
    _n("l1", "llm", "生日祝福",
       prompt="写一条会员生日祝福。会员：{{customer_name}}，"
              "等级：{{vip_level}}，福利：{{benefit}}。"
              "要求：按等级体现专属感，真诚不油腻。"),
    _n("l2", "llm", "福利说明",
       prompt="把生日福利说明写成一段可单独发送的话。福利：{{benefit}}。"
               "要求：讲清怎么用、有效期、需不需要预约。"),
    _n("cr1", "cron", "生日定时推送", cron="0 9 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["祝福", "福利说明"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["会员", "生日", "定时"], desc="会员生日祝福与福利推送"),


# ─────────────────────────────────────────────────────────────────────
#  ③ 门店内部运营类（5 套）
# ─────────────────────────────────────────────────────────────────────
_w("ops_shift_handover", "交接班日志生成", "store_ops",
   [ALL],
   [_slot("shift", "班次", "哪个班次？（早班/晚班/通班）"),
    _slot("today_work", "今日工作", "今天做了什么？"),
    _slot("pending", "遗留事项", "有什么没做完的？"),
    _slot("tomorrow", "明日安排", "明天要重点做什么？")],
   [_n("c1", "collect", "参数采集",
       slots=["shift", "today_work", "pending", "tomorrow"]),
    _n("l1", "llm", "交接班日志",
       prompt="整理一份门店交接班日志。\n班次：{{shift}}\n"
              "今日完成：{{today_work}}\n遗留：{{pending}}\n"
              "明日重点：{{tomorrow}}\n"
              "结构：值班要点 / 完成事项 / 待处理（标优先级）/ "
              "明日安排。要求清晰可执行，不写空话。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["交接班日志"])],
   _e(("c1", "l1"), ("l1", "a1"), ("a1", "r1")),
   prov_ref="dify_artifact",
   tags=["交接班", "日志"], desc="门店交接班日志自动整理"),

_w("ops_shift_notify", "员工排班通知文案", "store_ops",
   [ALL],
   [_slot("period", "排班周期", "排的是哪一周/哪几天？"),
    _slot("shifts", "班次安排", "各人班次怎么排？"),
    _slot("notes", "特别说明", "有没有请假/调班等特殊情况？")],
   [_n("c1", "collect", "参数采集", slots=["period", "shifts", "notes"]),
    _n("l1", "llm", "排班通知",
       prompt="写一条员工排班通知。周期：{{period}}\n安排：{{shifts}}\n"
              "备注：{{notes}}\n要求：表格化清晰，注明确认截止时间，"
               "语气不官方但明确。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["排班通知"])],
   _e(("c1", "l1"), ("l1", "a1"), ("a1", "r1")),
   prov_ref="dify_artifact",
   tags=["排班", "通知"], desc="员工排班表与通知文案"),

_w("ops_stock_alert", "库存预警通知", "store_ops",
   [ALL],
   [_slot("items", "库存项目", "哪些商品库存低了？（含当前量与安全量）"),
    _slot("threshold", "预警阈值", "低于多少需要预警？")],
   [_n("c1", "collect", "参数采集", slots=["items", "threshold"]),
    _n("l1", "llm", "预警通知",
       prompt="生成库存预警通知。\n项目：{{items}}\n阈值：{{threshold}}\n"
              "要求：按紧迫度排序，标明建议补货量，给出行动项。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["预警通知"])],
   _e(("c1", "l1"), ("l1", "a1"), ("a1", "r1")),
   prov_ref="dify_artifact",
   tags=["库存", "预警"], desc="低库存预警与补货建议"),

_w("ops_daily_review", "每日营业复盘简报", "store_ops",
   [ALL],
   [_slot("date", "日期", "复盘哪一天？"),
    _slot("revenue", "营业额", "今天营业额多少？"),
    _slot("traffic", "客流量", "今天进店多少人？"),
    _slot("highlights", "亮点/问题", "今天有什么做得好的或卡住的？")],
   [_n("c1", "collect", "参数采集",
       slots=["date", "revenue", "traffic", "highlights"]),
    _n("l1", "llm", "数据解读",
       prompt="解读这组门店经营数据。日期：{{date}}，营业额：{{revenue}}，"
              "客流：{{traffic}}，亮点/问题：{{highlights}}。"
              "输出：客单价、转化判断、1 个最大问题、1 个可执行改进动作。"),
    _n("l2", "llm", "简报成稿",
       prompt="把解读写成给店长看的每日复盘简报。\n"
              "日期：{{date}}\n营业额：{{revenue}}\n客流：{{traffic}}\n"
              "亮点问题：{{highlights}}\n"
              "结构：今日概况 / 数据解读 / 问题定位 / 明日动作（3条）。"
              "简洁、有判断、不说套话。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["复盘简报"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_research_agent",
   tags=["复盘", "简报", "经营"], desc="门店每日经营复盘简报生成"),

_w("ops_training_quiz", "员工培训&考核提问清单生成", "store_ops",
   [ALL],
   [_slot("topic", "培训主题", "这次培训讲什么？"),
    _slot("role", "岗位", "面向什么岗位？（如 美容师/服务员）"),
    _slot("points", "培训要点", "必须讲到的几个点？")],
   [_n("c1", "collect", "参数采集", slots=["topic", "role", "points"]),
    _n("l1", "llm", "培训大纲",
       prompt="为门店培训生成大纲。主题：{{topic}}，岗位：{{role}}，"
              "要点：{{points}}。输出：分点大纲，每点一句话讲清。"),
    _n("l2", "llm", "考核题目",
       prompt="基于培训大纲生成 10 道考核题（5 选择 + 5 简答），"
              "每题附参考答案。主题：{{topic}}，岗位：{{role}}。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["大纲", "考核题"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="dify_artifact",
   tags=["培训", "考核"], desc="门店培训大纲与考核提问清单"),


# ─────────────────────────────────────────────────────────────────────
#  ④ 美业专项（5 套）
# ─────────────────────────────────────────────────────────────────────
_w("beauty_pre_op_notice", "皮肤管理术前告知文案", "store_ops",
   [BEAUTY],
   [_slot("project", "项目名称", "做什么项目？"),
    _slot("customer_name", "顾客称呼", "怎么称呼她？"),
    _slot("skin_issue", "肤质问题", "她目前的皮肤问题是什么？")],
   [_n("c1", "collect", "参数采集",
       slots=["project", "customer_name", "skin_issue"]),
    _n("l1", "llm", "术前告知",
       prompt="写皮肤管理术前告知文案。项目：{{project}}，"
              "顾客：{{customer_name}}，肤质问题：{{skin_issue}}。"
              "要求：专业但不说教，讲清预期效果、过程感受、"
               "术后护理要点；不说绝对化用语。"),
    _n("l2", "llm", "知情确认要点",
       prompt="整理该项目的知情确认要点清单（5-8 条），"
              "供顾客签字前逐条确认。项目：{{project}}。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["术前告知", "确认要点"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["美业", "术前", "告知"], desc="皮肤管理术前告知与知情确认"),

_w("beauty_nail_seed_talk", "美甲美睫项目种草话术", "marketing",
   [BEAUTY],
   [_slot("project", "项目", "美甲还是美睫？具体款式？"),
    _slot("style", "风格偏好", "什么风格？（如 日系/法式/自然款）"),
    _slot("occasion", "使用场合", "什么场合用？")],
   [_n("c1", "collect", "参数采集", slots=["project", "style", "occasion"]),
    _n("l1", "llm", "种草话术",
       prompt="写美甲/美睫项目的种草话术。项目：{{project}}，"
              "风格：{{style}}，场合：{{occasion}}。"
              "要求：像真实顾客分享，突出上手效果和维持时间，"
               "避免绝对化承诺。"),
    _n("l2", "llm", "朋友圈短版",
       prompt="把上面的种草话术压缩成一条 60 字内的朋友圈短文案。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["完整话术", "短版"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["美业", "种草", "美甲美睫"], desc="美甲美睫项目种草话术"),

_w("beauty_post_care_reminder", "项目术后分阶段养护提醒（多时间节点定时）", "aftersale",
   [BEAUTY],
   [_slot("project", "项目名称", "做了什么项目？"),
    _slot("customer_name", "顾客称呼", "怎么称呼她？"),
    _slot("stages", "阶段节点", "分几个阶段？（如 3天/7天/30天）")],
   [_n("c1", "collect", "参数采集", slots=["project", "customer_name", "stages"]),
    _n("l1", "llm", "养护提醒生成",
       prompt="为{{project}} 项目生成分阶段养护提醒文案，"
              "分{{stages}} 个阶段，每个阶段说明：护理重点 + 禁忌 + "
              "常见正常现象。顾客：{{customer_name}}。"
              "语气专业温和，不制造焦虑。"),
    _n("cr1", "cron", "多节点调度", cron="0 9 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["分阶段提醒"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["美业", "术后", "定时"], desc="术后分阶段养护提醒序列"),

_w("beauty_card_soft_plant", "卡项温和种草沟通话术", "marketing",
   [BEAUTY],
   [_slot("card_name", "卡项名称", "卡叫什么？"),
    _slot("card_content", "卡项内容", "包含哪些项目？"),
    _slot("customer_profile", "顾客画像", "她平时的需求和顾虑？")],
   [_n("c1", "collect", "参数采集",
       slots=["card_name", "card_content", "customer_profile"]),
    _n("l1", "llm", "顾虑识别",
       prompt="根据顾客画像推断她对卡项可能的顾虑。\n卡项：{{card_name}}\n"
              "内容：{{card_content}}\n画像：{{customer_profile}}\n"
              "输出：最可能的 2 个顾虑 + 应对方向。"),
    _n("l2", "llm", "温和种草话术",
       prompt="写一段温和不推销的卡项沟通话术。\n卡项：{{card_name}}\n"
              "内容：{{card_content}}\n顾客顾虑：{{顾虑}}\n"
              "要求：先回应顾虑，再自然说明卡项适合她，"
               "给建议不逼单，不提「最划算/必须办」。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["顾虑分析", "沟通话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["美业", "卡项", "种草"], desc="卡项温和种草与顾虑化解"),

_w("beauty_case_copy", "客照案例种草文案", "marketing",
   [BEAUTY],
   [_slot("before_after", "前后对比", "客人的前后对比描述"),
    _slot("project", "项目", "做的什么项目？"),
    _slot("customer_story", "顾客反馈", "客人说了什么/反馈如何？")],
   [_n("c1", "collect", "参数采集",
       slots=["before_after", "project", "customer_story"]),
    _n("l1", "llm", "案例文案",
       prompt="写一条客照案例种草文案。\n前后：{{before_after}}\n"
              "项目：{{project}}\n反馈：{{customer_story}}\n"
              "要求：突出变化但不过度夸张，以客人原话佐证，"
               "给一个到店引导；不使用绝对化疗效表述。"),
    _n("i1", "image", "案例配图", slot="image_case", save_to_assets=True),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["案例文案", "配图"])],
   _e(("c1", "l1"), ("l1", "i1"), ("i1", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["美业", "案例", "客照"], desc="客照案例种草文案与配图"),


# ─────────────────────────────────────────────────────────────────────
#  ⑤ 餐饮专项（5 套）
# ─────────────────────────────────────────────────────────────────────
_w("food_dish_intro", "菜品种草介绍文案", "marketing",
   [CATERING],
   [_slot("dish_name", "菜品名称", "菜品叫什么？"),
    _slot("ingredients", "主要食材", "主要食材是什么？"),
    _slot("flavor", "口味特点", "什么口味？"),
    _slot("price", "价格", "售价多少？")],
   [_n("c1", "collect", "参数采集",
       slots=["dish_name", "ingredients", "flavor", "price"]),
    _n("l1", "llm", "菜品文案",
       prompt="写菜品种草文案。菜名：{{dish_name}}，"
              "食材：{{ingredients}}，口味：{{flavor}}，价格：{{price}}。"
              "要求：突出食材新鲜与口感层次，给出点单场景，"
               "像菜单上最想试的那一道。"),
    _n("l2", "llm", "短视频口播版",
       prompt="把菜品文案改写成 20 秒短视频口播稿，突出食欲画面。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["文案", "口播稿"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["餐饮", "菜品", "种草"], desc="菜品介绍文案与短视频口播"),

_w("food_takeout_review", "外卖差评回复、店铺公告", "aftersale",
   [CATERING],
   [_slot("review_content", "差评内容", "把外卖评价原文发给我"),
    _slot("issue_type", "问题类型", "口味/分量/包装/配送/服务？"),
    _slot("store_name", "门店名称", "门店叫什么？")],
   [_n("c1", "collect", "参数采集",
       slots=["review_content", "issue_type", "store_name"]),
    _n("l1", "llm", "外卖差评回复",
       prompt="写一条外卖平台差评回复。评价：{{review_content}}，"
              "类型：{{issue_type}}，门店：{{store_name}}。"
              "要求：针对外卖场景（不能电话沟通），"
               "给出可执行的补救动作。"),
    _n("l2", "llm", "店铺公告",
       prompt="基于差评类型写一条店铺公告。类型：{{issue_type}}，"
              "门店：{{store_name}}。要求：主动致歉 + 具体改进 + "
               "给补偿方案，100 字内。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["差评回复", "店铺公告"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["餐饮", "差评", "公告"], desc="外卖差评回复与店铺公告"),

_w("food_combo_recommend", "套餐搭配推荐话术", "marketing",
   [CATERING],
   [_slot("people_count", "用餐人数", "几个人吃？"),
    _slot("preference", "口味偏好", "有什么偏好或忌口？"),
    _slot("budget", "人均预算", "人均想花多少？"),
    _slot("main_dishes", "招牌菜", "店里有哪些招牌菜？")],
   [_n("c1", "collect", "参数采集",
       slots=["people_count", "preference", "budget", "main_dishes"]),
    _n("l1", "llm", "套餐搭配",
       prompt="为{{people_count}} 人用餐搭配套餐。偏好：{{preference}}，"
              "人均预算：{{budget}}，招牌菜：{{main_dishes}}。"
              "输出：荤素搭配、数量建议、性价比说明。"),
    _n("l2", "llm", "推荐话术",
       prompt="把套餐搭配写成向顾客推荐的当面话术，"
               "口语化，能直接照着说。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["套餐方案", "推荐话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["餐饮", "套餐", "推荐"], desc="按人数预算搭配套餐与推荐话术"),

_w("food_seasonal_new", "季节上新宣传文案", "marketing",
   [CATERING],
   [_slot("season", "季节/节气", "什么季节或节气？"),
    _slot("new_dishes", "新品", "上了哪些新品？"),
    _slot("ingredients", "食材特点", "用了什么当季食材？")],
   [_n("c1", "collect", "参数采集", slots=["season", "new_dishes", "ingredients"]),
    _n("l1", "llm", "上新文案",
       prompt="写季节新品宣传文案。季节：{{season}}，"
              "新品：{{new_dishes}}，食材：{{ingredients}}。"
              "要求：应季感强，把食材讲成时令的鲜，"
               "给一个到店理由。"),
    _n("i1", "image", "上新海报", slot="image_food_new", save_to_assets=True),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["文案", "海报"])],
   _e(("c1", "l1"), ("l1", "i1"), ("i1", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["餐饮", "上新", "季节"], desc="季节新品宣传文案与海报"),

_w("food_room_booking", "包间预定确认&到店提醒", "store_ops",
   [CATERING],
   [_slot("guest_name", "客人称呼", "怎么称呼？"),
    _slot("booking_date", "预定日期", "哪天来？"),
    _slot("booking_time", "预定时间", "几点？"),
    _slot("guest_count", "人数", "几位客人？")],
   [_n("c1", "collect", "参数采集",
       slots=["guest_name", "booking_date", "booking_time", "guest_count"]),
    _n("l1", "llm", "预定确认",
       prompt="写一条包间预定确认消息。客人：{{guest_name}}，"
              "日期：{{booking_date}}，时间：{{booking_time}}，"
              "{{guest_count}} 位。列出确认信息 + 一句到店提示。"),
    _n("l2", "llm", "到店提醒",
       prompt="写一条到店提醒。客人：{{guest_name}}，"
              "预约：{{booking_date}} {{booking_time}}。"
              "要求：含路线提示、是否需要提前点菜、停车信息占位。"),
    _n("cr1", "cron", "到店前提醒", cron="0 18 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["确认消息", "到店提醒"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["餐饮", "包间", "预订"], desc="包间预定确认与到店提醒"),


# ─────────────────────────────────────────────────────────────────────
#  ⑥ 零售专项（4 套）
# ─────────────────────────────────────────────────────────────────────
_w("retail_product_seed", "商品种草短文案", "marketing",
   [RETAIL],
   [_slot("product_name", "商品名称", "商品叫什么？"),
    _slot("feature", "核心特征", "最值得说的一点是什么？"),
    _slot("scene", "使用场景", "什么场景用得上？"),
    _slot("price", "价格", "多少钱？")],
   [_n("c1", "collect", "参数采集",
       slots=["product_name", "feature", "scene", "price"]),
    _n("l1", "llm", "种草短文案",
       prompt="写一条商品种草短文案（60字内）。商品：{{product_name}}，"
              "特征：{{feature}}，场景：{{scene}}，价格：{{price}}。"
              "要求：一句话说清为什么值这个价。"),
    _n("l2", "llm", "场景化文案",
       prompt="针对使用场景{{scene}}，写一条场景化商品文案，"
               "让人对号入座。商品：{{product_name}}。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["短文案", "场景文案"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["零售", "种草", "短文案"], desc="零售商品种草短文案"),

_w("retail_season_clearance", "换季上新/清仓文案", "marketing",
   [RETAIL],
   [_slot("action", "动作类型", "上新还是清仓？"),
    _slot("items", "商品范围", "涉及哪些商品？"),
    _slot("discount", "折扣/优惠", "怎么优惠？")],
   [_n("c1", "collect", "参数采集", slots=["action", "items", "discount"]),
    _n("br1", "branch", "上新/清仓分支",
       branches=[{"name": "上新", "condition": "action == 上新", "value": "l1"},
                 {"name": "清仓", "condition": "action == 清仓", "value": "l2"}]),
    _n("l1", "llm", "上新文案",
       prompt="写换季上新文案。商品：{{items}}，优惠：{{discount}}。"
              "要求：讲清为什么值得现在买，突出上新而非清仓。"),
    _n("l2", "llm", "清仓文案",
       prompt="写清仓文案。商品：{{items}}，优惠：{{discount}}。"
              "要求：给出明确的价格吸引力与时限，坦率不遮掩。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["文案"])],
   _e(("c1", "br1"), ("br1", "l1"), ("br1", "l2"), ("l1", "a1"),
      ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["零售", "换季", "清仓"], desc="换季上新与清仓两类文案"),

_w("retail_size_guide", "规格尺码答疑话术", "aftersale",
   [RETAIL],
   [_slot("product_type", "商品类型", "什么类型的商品？（服装/鞋/家居）"),
    _slot("size_chart", "尺码表", "尺码数据（如 胸围/肩宽）"),
    _slot("customer_info", "顾客信息", "顾客的身高体重/常穿尺码")],
   [_n("c1", "collect", "参数采集",
       slots=["product_type", "size_chart", "customer_info"]),
    _n("l1", "llm", "尺码判断",
       prompt="根据尺码表给顾客推荐尺码。类型：{{product_type}}，"
              "尺码表：{{size_chart}}，顾客信息：{{customer_info}}。"
              "输出：推荐码 + 依据 + 上下两个备选。"),
    _n("l2", "llm", "答疑话术",
       prompt="把尺码建议写成顾客答疑话术，口语、"
               "带一句「拿不准可以先拍大一码/退换无忧」安抚。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["推荐尺码", "答疑话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["零售", "尺码", "答疑"], desc="规格尺码推荐与答疑话术"),

_w("retail_repurchase_wake", "老客复购唤醒消息", "marketing",
   [RETAIL],
   [_slot("customer_name", "客户称呼", "怎么称呼？"),
    _slot("last_product", "上次购买", "上次买了什么？"),
    _slot("cycle_days", "复购周期", "一般多久会回购？"),
    _slot("current_promo", "当前活动", "现在有什么活动？")],
   [_n("c1", "collect", "参数采集",
       slots=["customer_name", "last_product", "cycle_days", "current_promo"]),
    _n("l1", "llm", "唤醒文案",
       prompt="写一条老客复购唤醒消息。客户：{{customer_name}}，"
              "上次买：{{last_product}}，复购周期：{{cycle_days}}，"
              "活动：{{current_promo}}。"
              "要求：像朋友提醒（补货/换季），自然带出活动，不生硬推销。"),
    _n("cr1", "cron", "唤醒调度", cron="0 10 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["唤醒文案"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["零售", "复购", "唤醒"], desc="老客复购周期唤醒消息"),


# ═════════════════════════════════════════════════════════════════════
#  ⑧ 新增行业包（阶段三 · 2026-11-27）
# ═════════════════════════════════════════════════════════════════════
# ⭐⭐⭐ **为什么自建**
#   决策层裁决的行业包示例覆盖到：教培课时消课 / 汽修工单定损 /
#   母婴建档 / 药店处方提醒 / 宠物洗护寄养 / 健身体测私教 / 家政深度保洁
#   → 实测开源社区**几乎没有真正的行业专属工作流**（n8n/Dify 全是通用工具）
#   → ⛔ 行业包**只能平台自建**（结构与提示词范式参考社区仓库）
#   → 定位：**锦上添花的增值能力**，叠在公共池之上
#
# ⚠️ **每个行业 4 套**，覆盖该行业的核心闭环：
#   获客种草 → 成交/排单 → 服务交付 → 复购/售后
# ═════════════════════════════════════════════════════════════════════

# ─────────────────────────────────────────────────────────────────────
#  ⑧-A 教培行业包（4 套）
# ─────────────────────────────────────────────────────────────────────
_w("edu_course_consult", "课程咨询转化话术", "marketing",
   [EDU],
   [_slot("course", "课程名称", "什么课程？"),
    _slot("student_profile", "学员情况", "学员什么基础/年级？"),
    _slot("concern", "主要顾虑", "家长最担心什么？")],
   [_n("c1", "collect", "参数采集",
       slots=["course", "student_profile", "concern"]),
    _n("l1", "llm", "咨询话术",
       prompt="写课程咨询转化话术。课程：{{course}}，"
              "学员情况：{{student_profile}}，家长顾虑：{{concern}}。"
              "要求：先接住顾虑再讲课程价值，给具体可感知的教学安排，"
              "不夸大提分/效果，不承诺录取。"),
    _n("l2", "llm", "试听邀约",
       prompt="把上面的咨询话术压缩成一条邀请试听的短消息，"
               "带一个具体行动。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["完整话术", "试听邀约"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["教培", "咨询", "转化"], desc="教培课程咨询与试听邀约话术"),

_w("edu_class_hours_deduct", "课时消课与剩余课时核对", "store_ops",
   [EDU],
   [_slot("student_name", "学员姓名", "学员叫什么？"),
    _slot("package", "课程包", "买的什么课包？多少课时？"),
    _slot("used_hours", "已用课时", "已经上了多少节？")],
   [_n("c1", "collect", "参数采集",
       slots=["student_name", "package", "used_hours"]),
    _n("l1", "llm", "消课核对",
       prompt="核对课时消课情况。学员：{{student_name}}，"
              "课包：{{package}}，已用：{{used_hours}}。\n"
              "输出：已用/剩余课时、是否超出、下次建议。"
              "**只按给的数据算**，不确定就标注「需核对」。"),
    _n("l2", "llm", "家长同步话术",
       prompt="把消课情况写成一条给家长的同步消息，客观、简洁，"
               "带上下次安排建议。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["消课核对", "家长同步"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["教培", "消课", "课时"], desc="教培课时消课与剩余核对"),

_w("edu_exam_review", "考试成绩分析与提升建议", "aftersale",
   [EDU],
   [_slot("exam_info", "考试情况", "考了什么？多少分？"),
    _slot("wrong_topics", "错题分布", "主要错在哪几类题？"),
    _slot("next_exam", "下次考试", "下次什么时候考？")],
   [_n("c1", "collect", "参数采集",
       slots=["exam_info", "wrong_topics", "next_exam"]),
    _n("l1", "llm", "成绩分析",
       prompt="分析这次考试情况：{{exam_info}}，错题分布：{{wrong_topics}}。"
              "输出：失分原因归类（知识遗漏/审题/时间分配/计算失误）、"
              "占比判断、可改进项。不要给孩子贴标签。"),
    _n("l2", "llm", "提升计划",
       prompt="根据分析生成下次考试前的复习计划，"
               "下次考试时间：{{next_exam}}。计划要具体到每周做什么。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["成绩分析", "复习计划"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_research_agent",
   tags=["教培", "考试", "分析"], desc="教培考试成绩分析与提升计划"),

_w("edu_renewal_notify", "续费提醒与到期预警话术", "store_ops",
   [EDU],
   [_slot("student_name", "学员姓名", "学员叫什么？"),
    _slot("remain_hours", "剩余课时", "还剩多少课时？"),
    _slot("expire_date", "到期时间", "什么时候到期？")],
   [_n("c1", "collect", "参数采集",
       slots=["student_name", "remain_hours", "expire_date"]),
    _n("l1", "llm", "到期提醒文案",
       prompt="写课时到期提醒文案。学员：{{student_name}}，"
              "剩余课时：{{remain_hours}}，到期：{{expire_date}}。"
              "要求：给足信息+给行动建议，不制造焦虑，不强行推销。"),
    _n("cr1", "cron", "到期提醒调度", cron="0 9 * * *",
       timezone="Asia/Shanghai", inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["提醒文案"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["教培", "续费", "到期"], desc="教培课时到期提醒与续费沟通"),

# ─────────────────────────────────────────────────────────────────────
#  ⑧-B 汽修行业包（4 套）
# ─────────────────────────────────────────────────────────────────────
_w("auto_repair_order_intake", "进厂维修工单登记话术", "store_ops",
   [AUTO],
   [_slot("vehicle", "车辆信息", "什么车？品牌型号年份？"),
    _slot("symptom", "故障现象", "车主描述了什么问题？"),
    _slot("mileage", "行驶里程", "多少公里？")],
   [_n("c1", "collect", "参数采集", slots=["vehicle", "symptom", "mileage"]),
    _n("l1", "llm", "工单登记",
       prompt="整理一份汽修进厂工单。车辆：{{vehicle}}，"
              "故障：{{symptom}}，里程：{{mileage}}。\n"
              "输出：故障描述（客观复述）、初步检查方向（不下结论）、"
              "需车主确认项、预计交付时间说明方式。"
              "**不擅自报价，不承诺一定能修好**。"),
    _n("l2", "llm", "车主确认话术",
       prompt="把待确认项写成一段给车主的口播话术，"
               "口语、便于电话里逐条确认。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["工单内容", "确认话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["汽修", "工单", "进厂"], desc="汽修进厂工单登记与车主确认"),

_w("auto_repair_inspection_photo", "车辆检测拍照与故障描述对照", "document",
   [AUTO],
   [_slot("part", "检测部位", "拍的是哪个部位？"),
    _slot("photo_desc", "照片情况", "照片里看到了什么？"),
    _slot("symptom", "车主反映", "车主说有什么问题？")],
   [_n("c1", "collect", "参数采集",
       slots=["part", "photo_desc", "symptom"]),
    _n("l1", "llm", "检测记录",
       prompt="写车辆检测记录。部位：{{part}}，照片情况：{{photo_desc}}，"
              "车主反映：{{symptom}}。\n"
              "输出：客观描述所见（区分「看到的」和「推测的」）、"
              "与车主反映是否一致、建议进一步检查项。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["检测记录"])],
   _e(("c1", "l1"), ("l1", "a1"), ("a1", "r1")),
   prov_ref="flowise_invoice_analyzer",
   tags=["汽修", "检测", "记录"], desc="汽修车辆检测拍照与故障描述对照"),

_w("auto_repair_quote_notify", "维修报价说明与车主确认", "aftersale",
   [AUTO],
   [_slot("items", "维修项目", "要修哪些项目？"),
    _slot("parts_cost", "配件费用", "配件大概多少钱？"),
    _slot("labor_cost", "工时费用", "工时大概多少钱？")],
   [_n("c1", "collect", "参数采集",
       slots=["items", "parts_cost", "labor_cost"]),
    _n("l1", "llm", "报价说明",
       prompt="写维修报价说明。维修项目：{{items}}，"
              "配件费：{{parts_cost}}，工时费：{{labor_cost}}。\n"
              "要求：逐项列清，说明哪些是必做/可选/建议，"
              "讲清「不修的后果」，但不夸大风险。"),
    _n("l2", "llm", "确认与授权话术",
       prompt="把报价写成一段请车主确认授权的话术，"
               "说明「确认后我们才开工」。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["报价说明", "授权话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["汽修", "报价", "确认"], desc="汽修维修报价说明与车主授权确认"),

_w("auto_repair_delivery_notice", "取车通知与养护提醒", "store_ops",
   [AUTO],
   [_slot("vehicle", "车辆", "什么车？"),
    _slot("items", "维修内容", "修了什么？"),
    _slot("next_maintain", "下次保养", "建议什么时候保养？多少公里？")],
   [_n("c1", "collect", "参数采集",
       slots=["vehicle", "items", "next_maintain"]),
    _n("l1", "llm", "取车通知",
       prompt="写取车通知。车辆：{{vehicle}}，维修内容：{{items}}，"
              "下次保养建议：{{next_maintain}}。\n"
              "输出：维修项目小结、验收建议（车主可自己确认的点）、"
              "保养提醒、售后联系方式。"),
    _n("cr1", "cron", "保养提醒调度", cron="0 9 1 * *",
       timezone="Asia/Shanghai", inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["取车通知", "保养提醒"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["汽修", "取车", "保养"], desc="汽修取车通知与后续保养提醒"),

# ─────────────────────────────────────────────────────────────────────
#  ⑧-C 宠物行业包（4 套）
# ─────────────────────────────────────────────────────────────────────
_w("pet_service_consult", "宠物洗护美容咨询话术", "marketing",
   [PET],
   [_slot("pet_type", "宠物类型", "什么宠物？品种？"),
    _slot("service", "服务项目", "要做什么项目？"),
    _slot("condition", "宠物情况", "皮肤/毛发/情绪有什么状况？")],
   [_n("c1", "collect", "参数采集",
       slots=["pet_type", "service", "condition"]),
    _n("l1", "llm", "咨询话术",
       prompt="写宠物洗护美容咨询话术。宠物：{{pet_type}}，"
              "服务：{{service}}，情况：{{condition}}。"
              "要求：讲清服务流程和宠物舒适度，提示主人注意事项"
              "（如怕剪/应激），不承诺效果。"),
    _n("l2", "llm", "到店提醒",
       prompt="把服务要点写成一条到店前的提醒消息，"
               "包含需要主人准备的事项。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["咨询话术", "到店提醒"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["宠物", "洗护", "咨询"], desc="宠物洗护美容咨询与到店提醒"),

_w("pet_boarding_checkin", "宠物寄养入店交接单", "store_ops",
   [PET],
   [_slot("pet_info", "宠物信息", "什么宠物？名字体重年龄？"),
    _slot("feeding", "喂养要求", "平时怎么喂？喂多少？"),
    _slot("health", "健康情况", "有什么病史/过敏/注意事项？")],
   [_n("c1", "collect", "参数采集",
       slots=["pet_info", "feeding", "health"]),
    _n("l1", "llm", "交接单",
       prompt="写宠物寄养入店交接单。宠物：{{pet_info}}，"
              "喂养：{{feeding}}，健康：{{health}}。\n"
              "输出：基础信息表、喂养执行标准、健康观察要点、"
              "紧急联系流程。**健康项要写清「发现什么情况要立刻联系主人」**。"),
    _n("l2", "llm", "主人确认话术",
       prompt="把交接单要点写成一段跟主人当面确认的话术。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["交接单", "确认话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["宠物", "寄养", "交接"], desc="宠物寄养入店交接与健康观察"),

_w("pet_vaccine_remind", "疫苗驱虫周期提醒", "store_ops",
   [PET],
   [_slot("pet_info", "宠物信息", "什么宠物？"),
    _slot("last_vaccine", "上次免疫", "上次打疫苗是什么时候？"),
    _slot("next_vaccine", "下次免疫", "下次该什么时候打？")],
   [_n("c1", "collect", "参数采集",
       slots=["pet_info", "last_vaccine", "next_vaccine"]),
    _n("l1", "llm", "免疫提醒文案",
       prompt="写宠物疫苗/驱虫周期提醒。宠物：{{pet_info}}，"
              "上次免疫：{{last_vaccine}}，下次免疫：{{next_vaccine}}。"
              "要求：讲清为什么这个时间需要打、打了有什么好处，"
              "**不替代兽医诊断**，出现异常先就医。"),
    _n("cr1", "cron", "免疫提醒调度", cron="0 9 1 * *",
       timezone="Asia/Shanghai", inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["免疫提醒"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["宠物", "疫苗", "提醒"], desc="宠物疫苗驱虫周期提醒"),

_w("pet_pickup_review", "宠物服务满意度回访与差评处理", "aftersale",
   [PET],
   [_slot("service", "服务项目", "做了什么项目？"),
    _slot("feedback", "主人反馈", "主人说了什么？"),
    _slot("issue", "问题点", "有什么不满的地方？")],
   [_n("c1", "collect", "参数采集",
       slots=["service", "feedback", "issue"]),
    _n("l1", "llm", "回访话术",
       prompt="写宠物服务后的满意度回访话术。服务：{{service}}，"
              "主人反馈：{{feedback}}，问题点：{{issue}}。"
              "要求：先关心宠物状态再问满意度，"
              "有不满要先接住情绪、给出具体补救方案。"),
    _n("l2", "llm", "补救方案",
       prompt="根据问题点给出 2-3 个具体可执行的补救方案，"
               "含成本与时效，供店内选择。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["回访话术", "补救方案"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["宠物", "回访", "差评"], desc="宠物服务满意度回访与差评补救"),

# ─────────────────────────────────────────────────────────────────────
#  ⑧-D 母婴行业包（4 套）
# ─────────────────────────────────────────────────────────────────────
_w("baby_profile_create", "母婴顾客建档与需求梳理", "store_ops",
   [BABY],
   [_slot("baby_info", "宝宝信息", "宝宝多大？性别？"),
    _slot("stage", "当前阶段", "在哪个阶段？（孕期/新生儿/辅食期）"),
    _slot("needs", "家长需求", "家长最想解决什么？")],
   [_n("c1", "collect", "参数采集", slots=["baby_info", "stage", "needs"]),
    _n("l1", "llm", "建档梳理",
       prompt="写母婴顾客建档内容。宝宝：{{baby_info}}，"
              "阶段：{{stage}}，需求：{{needs}}。\n"
              "输出：宝宝基本信息、阶段关注点、建议关注方向、"
              "下次跟进时间建议。**不针对疾病给医疗建议**。"),
    _n("l2", "llm", "建档确认话术",
       prompt="把建档要点写成一段跟家长确认的话术，"
               "问清忌口/过敏/使用习惯。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["建档内容", "确认话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["母婴", "建档", "需求"], desc="母婴顾客建档与需求梳理"),

_w("baby_stage_guide", "育儿阶段知识科普文案", "marketing",
   [BABY],
   [_slot("stage", "育儿阶段", "什么阶段？（如 6月龄辅食期）"),
    _slot("topic", "想讲的主题", "想讲什么？"),
    _slot("channel", "发布渠道", "发在哪？（朋友圈/社群/公众号）")],
   [_n("c1", "collect", "参数采集", slots=["stage", "topic", "channel"]),
    _n("l1", "llm", "科普文案",
       prompt="写育儿科普文案。阶段：{{stage}}，主题：{{topic}}，"
              "渠道：{{channel}}。\n"
              "要求：内容准确、来源可查、不制造焦虑，"
              "**涉及疾病/用药一律建议就医**。"),
    _n("l2", "llm", "渠道适配版",
       prompt="把科普文案改写成适合{{channel}}的版本，"
               "长度和语气按渠道调整。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["科普文案", "渠道版"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["母婴", "科普", "内容"], desc="母婴育儿阶段知识科普文案"),

_w("baby_product_recommend", "母婴商品选购推荐话术", "marketing",
   [BABY],
   [_slot("baby_stage", "宝宝情况", "宝宝多大？"),
    _slot("category", "商品类目", "想买什么？（奶瓶/纸尿裤/辅食）"),
    _slot("budget", "预算", "预算多少？")],
   [_n("c1", "collect", "参数采集",
       slots=["baby_stage", "category", "budget"]),
    _n("l1", "llm", "选购推荐",
       prompt="写母婴商品选购推荐话术。宝宝：{{baby_stage}}，"
              "类目：{{category}}，预算：{{budget}}。\n"
              "输出：选购要点（按年龄阶段）、推荐理由（讲适用场景而非吹品牌）、"
              "需要避开的坑、替代方案。"),
    _n("l2", "llm", "对比说明",
       prompt="把选购要点写成一段给家长的对比说明话术，"
               "便于店员口头讲解。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["选购推荐", "对比话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["母婴", "选购", "推荐"], desc="母婴商品选购推荐与对比说明"),

_w("baby_member_repurchase", "母婴顾客复购与周期提醒", "store_ops",
   [BABY],
   [_slot("baby_stage", "宝宝阶段", "宝宝多大了？"),
    _slot("last_buy", "上次购买", "上次买了什么？什么时候？"),
    _slot("cycle", "消耗周期", "大概多久用完？")],
   [_n("c1", "collect", "参数采集",
       slots=["baby_stage", "last_buy", "cycle"]),
    _n("l1", "llm", "复购提醒文案",
       prompt="写母婴商品复购提醒。宝宝阶段：{{baby_stage}}，"
              "上次购买：{{last_buy}}，消耗周期：{{cycle}}。\n"
              "要求：按成长阶段提醒该补什么、为什么现在合适，"
              "不夸大功效、不强推新品。"),
    _n("cr1", "cron", "复购提醒调度", cron="0 10 * * *",
       timezone="Asia/Shanghai", inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["复购提醒"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["母婴", "复购", "提醒"], desc="母婴顾客复购与周期提醒"),

# ─────────────────────────────────────────────────────────────────────
#  ⑧-E 健身行业包（4 套）
# ─────────────────────────────────────────────────────────────────────
_w("fit_assessment_consult", "体测评估结果解读话术", "aftersale",
   [FITNESS],
   [_slot("test_data", "体测数据", "体测结果怎么样？"),
    _slot("goal", "训练目标", "想达到什么目标？"),
    _slot("history", "训练经历", "之前练过吗？多久没动了？")],
   [_n("c1", "collect", "参数采集",
       slots=["test_data", "goal", "history"]),
    _n("l1", "llm", "体测解读",
       prompt="解读体测评估结果。数据：{{test_data}}，"
              "目标：{{goal}}，训练经历：{{history}}。\n"
              "输出：身体状况客观解读（不诊断疾病）、"
              "目标可达性判断、建议训练方向、需注意的事项。"
              "**不承诺减重斤数，不做医疗判断**。"),
    _n("l2", "llm", "教练讲解话术",
       prompt="把体测解读写成一段教练给会员当面讲解的话术，"
               "专业但听得懂。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["体测解读", "讲解话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_research_agent",
   tags=["健身", "体测", "评估"], desc="健身体测评估结果解读与讲解"),

_w("fit_class_package_expire", "私教课包到期与剩余课时提醒", "store_ops",
   [FITNESS],
   [_slot("member", "会员", "会员叫什么？"),
    _slot("package", "课包", "买的什么课包？"),
    _slot("remain", "剩余课时", "还剩多少节？")],
   [_n("c1", "collect", "参数采集", slots=["member", "package", "remain"]),
    _n("l1", "llm", "课时提醒",
       prompt="写私教课包到期提醒。会员：{{member}}，课包：{{package}}，"
              "剩余课时：{{remain}}。\n"
              "输出：剩余情况核对、建议排课节奏、续课沟通要点。"),
    _n("cr1", "cron", "到期提醒调度", cron="0 9 * * *",
       timezone="Asia/Shanghai", inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["课时提醒"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["健身", "课时", "到期"], desc="健身私教课包到期与剩余课时提醒"),

_w("fit_train_plan_explain", "训练计划制定与动作要领", "store_ops",
   [FITNESS],
   [_slot("goal", "训练目标", "想练什么？"),
    _slot("condition", "身体状况", "有没有旧伤/基础疾病？"),
    _slot("equip", "可用器械", "店里有什么器械？")],
   [_n("c1", "collect", "参数采集", slots=["goal", "condition", "equip"]),
    _n("l1", "llm", "训练计划",
       prompt="制定训练计划。目标：{{goal}}，身体状况：{{condition}}，"
              "器械：{{equip}}。\n"
              "输出：周计划（训练日/动作组数次数/组间休息）、"
              "动作要领与常见错误、强度递进原则、需规避的动作。"
              "**有伤病/基础疾病必须建议先就医评估**。"),
    _n("l2", "llm", "计划讲解话术",
       prompt="把训练计划写成一段教练给会员讲解的话术。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["训练计划", "讲解话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_research_agent",
   tags=["健身", "训练", "计划"], desc="健身训练计划制定与动作要领"),

_w("fit_member_renewal", "会员续卡与流失挽回话术", "marketing",
   [FITNESS],
   [_slot("member", "会员", "会员情况"),
    _slot("reason", "不续原因", "为什么没续？"),
    _slot("record", "训练记录", "练得怎么样？")],
   [_n("c1", "collect", "参数采集", slots=["member", "reason", "record"]),
    _n("l1", "llm", "挽回话术",
       prompt="写会员续卡沟通话术。会员：{{member}}，"
              "不续原因：{{reason}}，训练记录：{{record}}。\n"
              "要求：先接住原因不辩解，再给具体方案（调整课程/时间/教练），"
              "不逼单、不打折绑架。"),
    _n("l2", "llm", "回访话术",
       prompt="把挽回话术写成一段回访电话话术，简短、留白多，"
               "给对方表达空间。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["挽回话术", "回访话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["健身", "续卡", "回访"], desc="健身会员续卡与流失挽回沟通"),

# ─────────────────────────────────────────────────────────────────────
#  ⑧-F 家政行业包（4 套）
# ─────────────────────────────────────────────────────────────────────
_w("home_service_order", "家政服务下单信息确认单", "store_ops",
   [HOME],
   [_slot("service_type", "服务类型", "做什么服务？（保洁/除螨/家电清洗）"),
    _slot("area", "服务区域", "多大面积？"),
    _slot("special", "特别要求", "有什么特别要求？")],
   [_n("c1", "collect", "参数采集",
       slots=["service_type", "area", "special"]),
    _n("l1", "llm", "下单确认单",
       prompt="写家政服务下单确认单。服务：{{service_type}}，"
              "区域：{{area}}，特别要求：{{special}}。\n"
              "输出：服务内容清单、预计时长与到场时间、"
              "需客户准备的事项（断电/挪物/贵重物品）、特殊要求确认。"),
    _n("l2", "llm", "客户确认话术",
       prompt="把确认单要点写成一段跟客户逐条确认的话术。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["确认单", "确认话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["家政", "下单", "确认"], desc="家政服务下单信息确认"),

_w("home_cleaning_report", "保洁完成验收与卫生反馈单", "aftersale",
   [HOME],
   [_slot("service_type", "服务类型", "做了什么服务？"),
    _slot("area", "服务区域", "服务了哪些区域？"),
    _slot("issue", "客户反馈", "客户有什么意见？")],
   [_n("c1", "collect", "参数采集",
       slots=["service_type", "area", "issue"]),
    _n("l1", "llm", "验收反馈单",
       prompt="写保洁完成后的验收反馈单。服务：{{service_type}}，"
              "区域：{{area}}，客户反馈：{{issue}}。\n"
              "输出：已清洁项目清单、验收自查要点、"
              "客户意见的处理方案（能改的/需说明的）、后续建议。"),
    _n("l2", "llm", "客户回访话术",
       prompt="把反馈单写成一段售后回访话术。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["验收反馈单", "回访话术"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_customer_support",
   tags=["家政", "验收", "回访"], desc="家政保洁验收与卫生反馈"),

_w("home_regular_booking", "周期保洁排期与提醒", "store_ops",
   [HOME],
   [_slot("customer", "客户", "客户称呼"),
    _slot("service_type", "服务类型", "做什么服务？"),
    _slot("cycle", "周期", "多久做一次？")],
   [_n("c1", "collect", "参数采集",
       slots=["customer", "service_type", "cycle"]),
    _n("l1", "llm", "排期提醒文案",
       prompt="写周期保洁排期提醒。客户：{{customer}}，"
              "服务：{{service_type}}，周期：{{cycle}}。\n"
              "要求：告知下次时间、可调整时段、需提前准备事项。"),
    _n("cr1", "cron", "排期提醒调度", cron="0 9 * * *",
       timezone="Asia/Shanghai", inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["排期提醒"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["家政", "排期", "周期"], desc="家政周期保洁排期与提醒"),

_w("home_staff_assign", "阿姨排班与客户偏好匹配", "store_ops",
   [HOME],
   [_slot("customer_pref", "客户偏好", "客户有什么偏好？（性别/习惯）"),
    _slot("staff", "阿姨情况", "有哪些阿姨可用？"),
    _slot("schedule", "时间安排", "客户什么时候方便？")],
   [_n("c1", "collect", "参数采集",
       slots=["customer_pref", "staff", "schedule"]),
    _n("l1", "llm", "排班建议",
       prompt="做家政阿姨排班建议。客户偏好：{{customer_pref}}，"
              "阿姨情况：{{staff}}，时间：{{schedule}}。\n"
              "输出：推荐人选与理由、备选、交接要点、"
              "客户敏感偏好提示（用于现场配合）。"
              "**不做人身评价，只做偏好匹配**。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["排班建议"])],
   _e(("c1", "l1"), ("l1", "a1"), ("a1", "r1")),
   prov_ref="flowise_research_agent",
   tags=["家政", "排班", "匹配"], desc="家政阿姨排班与客户偏好匹配"),


# ─────────────────────────────────────────────────────────────────────
#  ⑦ 文档 & 结构化提取通用类（5 套）
# ─────────────────────────────────────────────────────────────────────
_w("doc_chat_extract", "聊天记录提取客户结构化信息", "document",
   [ALL],
   [_slot("chat_log", "聊天记录", "把聊天记录粘贴过来"),
    _slot("fields", "要提取的字段", "需要提取哪些信息？（如 需求/预算/时间）")],
   [_n("c1", "collect", "参数采集", slots=["chat_log", "fields"]),
    _n("l1", "llm", "结构化提取",
       prompt="从聊天记录中提取客户结构化信息。\n聊天记录：{{chat_log}}\n"
              "字段：{{fields}}\n"
              "输出：结构化表格（字段/值/原文依据）。"
              "**只输出记录里明确出现的信息**，缺失就写「未提及」，"
              "不要推测。"),
    _n("l2", "llm", "缺项追问",
       prompt="根据提取结果，生成向客户补问缺失信息的问句列表，"
               "一次问全，语气自然。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["结构化信息", "追问清单"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="flowise_invoice_analyzer",
   tags=["文档", "提取", "客户信息"], desc="聊天记录转客户结构化档案"),

_w("doc_long_summary", "长文本摘要（录音转写/聊天记录）", "document",
   [ALL],
   [_slot("content", "长文本", "粘贴录音转写或聊天记录"),
    _slot("length", "摘要长度", "想要多长？（短/中/长）")],
   [_n("c1", "collect", "参数采集", slots=["content", "length"]),
    _n("l1", "llm", "分段提炼",
       prompt="把长文本分段提炼要点。文本：{{content}}\n"
              "输出：每段的要点 + 关键数据/人名/时间。"),
    _n("l2", "llm", "汇总摘要",
       prompt="基于分段要点写{{length}}版摘要。\n要点：{{分段要点}}\n"
              "要求：保留关键结论与待办事项，删掉寒暄与重复。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["摘要"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="dify_asr",
   tags=["文档", "摘要", "转写"], desc="录音转写与聊天记录长摘要"),

_w("doc_polish_multi", "文本润色多版本输出", "document",
   [ALL],
   [_slot("content", "原文", "要润色的原文"),
    _slot("style", "目标风格", "想要什么风格？（专业/亲和/简洁/活泼）")],
   [_n("c1", "collect", "参数采集", slots=["content", "style"]),
    _n("l1", "llm", "润色",
       prompt="把原文润色成{{style}}风格。原文：{{content}}\n"
              "要求：保留原意与全部信息，只改表达。"),
    _n("l2", "llm", "多版本输出",
       prompt="基于润色结果再输出 2 个差异化版本：\n"
              "① 更简洁版（砍掉 30% 字数）② 更有说服力版（加强结构与节奏）。\n"
              "润色稿：{{润色稿}}"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["版本A", "版本B", "版本C"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="dify_seo_slug",
   tags=["文档", "润色", "多版本"], desc="文本润色与多版本对照输出"),

_w("doc_excel_bulk_msg", "Excel名单批量生成个性化消息", "document",
   [ALL],
   [_slot("name_column", "姓名列名", "表格里姓名列叫什么？"),
    _slot("detail_column", "信息列名", "还有个能体现差异的列叫什么？"),
    _slot("message_template", "消息模板", "模板长什么样？（可用 {{姓名}} 占位）")],
   [_n("c1", "collect", "参数采集",
       slots=["name_column", "detail_column", "message_template"]),
    _n("ap1", "api", "读取Excel名单",
       url="local://knowledge/spreadsheet", method="GET",
       note="从知识库表格读取名单"),
    _n("l1", "llm", "个性化生成",
       prompt="按模板给每条记录生成个性化消息。\n"
              "模板：{{message_template}}\n"
              "记录字段：{{姓名列}}={{name_column}}，"
              "{{信息列}}={{detail_column}}\n"
              "要求：替换占位符，并依据差异信息调整语气；"
              "**每条单独一条**，用分隔行隔开。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["批量消息"])],
   _e(("c1", "ap1"), ("ap1", "l1"), ("l1", "a1"), ("a1", "r1")),
   prov_ref="flowise_invoice_analyzer",
   tags=["文档", "Excel", "批量"], desc="Excel名单批量个性化消息"),

_w("doc_notice_agreement", "简易告知文书、预约协议生成", "document",
   [ALL],
   [_slot("doc_type", "文书类型", "什么文书？（告知书/预约协议/温馨提示）"),
    _slot("parties", "双方信息", "涉及哪些当事方/主体？"),
    _slot("key_terms", "关键条款", "核心条款内容有哪些？")],
   [_n("c1", "collect", "参数采集", slots=["doc_type", "parties", "key_terms"]),
    _n("l1", "llm", "文书生成",
       prompt="生成一份{{doc_type}}。\n当事方：{{parties}}\n"
              "条款：{{key_terms}}\n"
              "要求：结构规范（标题/主体/条款/落款），"
               "语言严谨但不生硬。"),
    _n("l2", "llm", "风险提示",
       prompt="审阅这份文书，列出可能的风险点与需要人工确认的条款。\n"
              "文书：{{文书}}\n输出：风险点清单 + 建议补充项。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["文书", "风险提示"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l2", "a1"), ("a1", "r1")),
   prov_ref="dify_lang_check",
   tags=["文档", "文书", "协议"], desc="简易告知文书与预约协议生成"),


# ─────────────────────────────────────────────────────────────────────
#  ⑧ 多媒体配套链路（3 套）
# ─────────────────────────────────────────────────────────────────────
_w("media_video_script", "短视频脚本+分镜+配音提示词", "media",
   [ALL],
   [_slot("topic", "主题", "视频讲什么？"),
    _slot("duration", "时长", "多长？（15/30/60秒）"),
    _slot("platform", "平台", "发哪个平台？（抖音/视频号/小红书）")],
   [_n("c1", "collect", "参数采集", slots=["topic", "duration", "platform"]),
    _n("l1", "llm", "脚本",
       prompt="写一条短视频脚本。主题：{{topic}}，时长：{{duration}}，"
              "平台：{{platform}}。要求：钩子-冲突-转折-收尾，"
               "时长内说得完。"),
    _n("l2", "llm", "分镜表",
       prompt="把脚本拆成分镜表。\n脚本：{{脚本}}\n"
              "输出：镜号 / 时长 / 画面 / 运镜 / 字幕 / 音效。"),
    _n("l3", "llm", "配音提示词",
       prompt="为这条视频写配音提示词（给 TTS 用）。\n"
              "脚本：{{脚本}}\n输出：音色 / 语速 / 情绪曲线 / 停顿标记。"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["脚本", "分镜表", "配音提示词"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l1", "l3"), ("l2", "a1"), ("l3", "a1"),
      ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["多媒体", "短视频", "分镜"], desc="短视频脚本分镜与配音提示词"),

_w("media_batch_case_img", "批量客照配图文案", "media",
   [ALL],
   [_slot("case_desc", "客照说明", "这批客照分别是什么项目/效果？"),
    _slot("copy_style", "文案风格", "想要什么调性？"),
    _slot("count", "数量", "要生成几条？")],
   [_n("c1", "collect", "参数采集", slots=["case_desc", "copy_style", "count"]),
    _n("l1", "llm", "批量文案",
       prompt="为{{count}} 张客照分别生成配图文案。\n"
              "客照说明：{{case_desc}}\n风格：{{copy_style}}\n"
              "输出：编号 + 对应文案，每条独立。"),
    _n("i1", "image", "客照配图", slot="image_case_batch",
       save_to_assets=True),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["配图文案", "配图"])],
   _e(("c1", "l1"), ("l1", "i1"), ("i1", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["多媒体", "客照", "批量"], desc="批量客照配图文案与出图"),

_w("media_store_vi_poster", "固定门店VI风格海报生成链", "media",
   [ALL],
   [_slot("poster_topic", "海报主题", "海报讲什么？"),
    _slot("vi_style", "VI风格描述", "门店的视觉风格（主色/调性）"),
    _slot("key_elements", "必备元素", "海报必须包含什么？（logo/地址/二维码位）")],
   [_n("c1", "collect", "参数采集",
       slots=["poster_topic", "vi_style", "key_elements"]),
    _n("l1", "llm", "海报文案",
       prompt="写门店 VI 风格海报文案。主题：{{poster_topic}}，"
              "风格：{{vi_style}}，必备元素：{{key_elements}}。"
              "要求：主标题/副标题/行动点三层，风格与 VI 一致。"),
    _n("i1", "image", "VI海报生成", slot="image_vi_poster",
       save_to_assets=True,
       prompt_prefix="按门店 VI 风格生成海报：{{vi_style}}，"
                     "主题：{{poster_topic}}，包含：{{key_elements}}"),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["文案", "海报"])],
   _e(("c1", "l1"), ("l1", "i1"), ("i1", "a1"), ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["多媒体", "VI", "海报"], desc="固定门店VI风格海报生成"),


# ─────────────────────────────────────────────────────────────────────
#  ⑨ 定时自动化通用链路（3 套）
# ─────────────────────────────────────────────────────────────────────
_w("auto_daily_brief_feishu", "每日营业简报飞书定时推送", "automation",
   [ALL],
   [_slot("store_name", "门店名称", "哪家门店？"),
    _slot("feishu_webhook", "飞书机器人", "飞书群机器人的 Webhook 地址"),
    _slot("data_source", "数据来源", "营业数据从哪取？（如台账/表格路径）")],
   [_n("c1", "collect", "参数采集",
       slots=["store_name", "feishu_webhook", "data_source"]),
    _n("ap1", "api", "拉取营业数据", url="local://knowledge/ledger",
       method="GET", note="从台账读取当日营业数据"),
    _n("l1", "llm", "简报生成",
       prompt="根据当日营业数据生成简报。门店：{{store_name}}，"
              "数据：{{data_source}}\n"
              "结构：营业额/客流/客单价/异动提醒/明日建议，简洁。"),
    _n("ap2", "api", "推送飞书", url="{{feishu_webhook}}", method="POST",
       note="发到飞书群"),
    _n("cr1", "cron", "每日调度", cron="0 21 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["简报"])],
   _e(("c1", "ap1"), ("ap1", "l1"), ("l1", "ap2"), ("ap2", "cr1"),
      ("cr1", "a1"), ("a1", "r1")),
   prov_ref="dify_artifact",
   tags=["定时", "飞书", "简报"], desc="每日营业简报定时推送飞书"),

_w("auto_multistage_care", "客户养护多阶段定时提醒序列", "automation",
   [ALL],
   [_slot("customer_name", "客户称呼", "怎么称呼？"),
    _slot("service_item", "服务项目", "做了什么项目？"),
    _slot("stages", "阶段与时间", "几个阶段？分别几天后？（如 3/7/30）")],
   [_n("c1", "collect", "参数采集",
       slots=["customer_name", "service_item", "stages"]),
    _n("l1", "llm", "阶段提醒生成",
       prompt="为客户养护生成多阶段提醒文案。客户：{{customer_name}}，"
              "项目：{{service_item}}，阶段：{{stages}}。"
              "每阶段：关心重点 + 建议动作 + 邀约提示。"),
    _n("cr1", "cron", "多阶段调度", cron="0 9 * * *", timezone="Asia/Shanghai",
       inline=False),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["提醒序列"])],
   _e(("c1", "l1"), ("l1", "cr1"), ("cr1", "a1"), ("a1", "r1")),
   prov_ref="flowise_chatgpt_clone",
   tags=["定时", "养护", "序列"], desc="客户养护多阶段定时提醒序列"),

_w("auto_festival_marketing", "节日整套营销方案一键生成", "automation",
   [ALL],
   [_slot("festival", "节日", "哪个节日？（如 春节/中秋/双11）"),
    _slot("store_type", "门店类型", "美业/餐饮/零售/其他"),
    _slot("budget", "预算档位", "投入档位？（小/中/大）")],
   [_n("c1", "collect", "参数采集", slots=["festival", "store_type", "budget"]),
    _n("l1", "llm", "方案规划",
       prompt="为{{festival}} 生成{{store_type}}门店整套营销方案。\n"
              "预算档位：{{budget}}\n"
              "输出：活动主题 / 预热节奏 / 引流品 / 转化设计 / "
              "会员权益 / 复购钩子 / 物料清单 / 效果预估。"),
    _n("l2", "llm", "文案套件",
       prompt="基于方案生成可直接用的文案套件：朋友圈 3 条、"
               "社群推文 2 条、短信 1 条、海报主标 1 条。"
               "方案：{{方案}}"),
    _n("i1", "image", "节日海报", slot="image_festival", save_to_assets=True),
    _n("a1", "audit", "审计留痕"),
    _n("r1", "assemble", "结果组装", outputs=["营销方案", "文案套件", "海报"])],
   _e(("c1", "l1"), ("l1", "l2"), ("l1", "i1"), ("l2", "a1"), ("i1", "a1"),
      ("a1", "r1")),
   prov_ref="flowise_content_creation",
   tags=["定时", "节日", "营销"], desc="节日整套营销方案一键生成"),


# ═════════════════════════════════════════════════════════════════════
#  统计与自检
# ═════════════════════════════════════════════════════════════════════
def summary() -> dict:
    by_scene: dict[str, int] = {}
    by_industry: dict[str, int] = {}
    by_prov: dict[str, int] = {}
    by_scope: dict[str, int] = {}
    by_tag: dict[str, int] = {}
    for w in WHEELS:
        by_scene[w["scene"]] = by_scene.get(w["scene"], 0) + 1
        by_prov[w["provenance"]["type"]] = by_prov.get(
            w["provenance"]["type"], 0) + 1
        for i in w["industries"]:
            by_industry[i] = by_industry.get(i, 0) + 1
        # ⭐ 分类统计（公共池 / 行业包 / 各行业标签）
        _sc = w.get("scope") or (w.get("provenance") or {}).get("scope") or ""
        _tg = w.get("industry_tag") or (w.get("provenance") or {}).get("industry_tag") or ""
        by_scope[_sc] = by_scope.get(_sc, 0) + 1
        by_tag[_tg] = by_tag.get(_tg, 0) + 1
    return {"total": len(WHEELS), "by_scene": by_scene,
            "by_industry": by_industry, "by_provenance": by_prov,
            "by_scope": by_scope, "by_industry_tag": by_tag}


if __name__ == "__main__":
    s = summary()
    print(f"轮子规格：{s['total']} 套")
    print(f"按场景：{s['by_scene']}")
    print(f"按行业：{s['by_industry']}")
    print(f"按溯源：{s['by_provenance']}")
    ids = [w["id"] for w in WHEELS]
    assert len(ids) == len(set(ids)), "id 重复"
    print("id 唯一 ✅")
